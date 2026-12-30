"""Cross-thread / cross-process Tauric API sliding-window rate limiter and telemetry store."""

from __future__ import annotations

import datetime as dt
import email.utils
import json
import os
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any

_fcntl: Any = None
try:
    import fcntl as _fcntl
except ImportError:  # pragma: no cover - non-POSIX fallback
    _fcntl = None

TAURIC_RATE_LIMIT_MAX_CALLS = 55
TAURIC_RATE_LIMIT_WINDOW_SEC = 62.0

_TAURIC_RATE_LOCK = threading.Lock()


def empty_run_stats() -> dict[str, Any]:
    """Return a zeroed Tauric API run-telemetry counter dict."""
    return {
        "live_ok": 0,
        "live_404": 0,
        "live_429": 0,
        "cache_hits": 0,
        "neg_cache_hits": 0,
        "paced_sec": 0.0,
        "quota_remaining": None,
        "quota_limit": None,
    }


_MEM_RATE_STATE: dict[str, Any] = {
    "timestamps": [],
    "blocked_until": 0.0,
    "server_limit": None,
    "stats": empty_run_stats(),
}


def default_rate_state_path() -> Path:
    """Resolve the default cross-process Tauric rate-limiter JSON state path."""
    return Path(os.getenv("TAURIC_RATE_STATE_PATH", "/tmp/dmm_tauric_rate_state.json"))


def _parse_int_header(headers: Mapping[str, str], name: str) -> int | None:
    raw = headers.get(name)
    if raw is None:
        return None
    try:
        return int(str(raw).strip())
    except ValueError:
        return None


def _parse_retry_after_seconds(headers: Mapping[str, str], now: float) -> float | None:
    raw = headers.get("Retry-After")
    if not raw:
        return None
    text = str(raw).strip()
    try:
        return max(0.0, float(text))
    except ValueError:
        pass
    try:
        parsed_dt = email.utils.parsedate_to_datetime(text)
        if parsed_dt.tzinfo is None:
            parsed_dt = parsed_dt.replace(tzinfo=dt.timezone.utc)
        return max(0.0, parsed_dt.timestamp() - now)
    except (TypeError, ValueError, OverflowError):
        return None


def _effective_max_calls(max_calls: int, server_limit: int | None) -> int:
    cap = max(1, int(max_calls))
    if server_limit is not None and server_limit > 0:
        safe_server = max(1, server_limit - 5) if server_limit > 5 else server_limit
        cap = min(cap, safe_server)
    return cap


def normalize_run_stats(raw_stats: Any) -> dict[str, Any]:
    """Validate and normalize persisted Tauric API run telemetry counters."""
    out = empty_run_stats()
    if not isinstance(raw_stats, dict):
        return out
    for key in ("live_ok", "live_404", "live_429", "cache_hits", "neg_cache_hits"):
        val = raw_stats.get(key)
        if isinstance(val, int) and not isinstance(val, bool) and val >= 0:
            out[key] = val
    paced = raw_stats.get("paced_sec")
    if isinstance(paced, (int, float)) and not isinstance(paced, bool) and paced >= 0:
        out["paced_sec"] = float(paced)
    for key in ("quota_remaining", "quota_limit"):
        val = raw_stats.get(key)
        if isinstance(val, int) and not isinstance(val, bool) and val >= 0:
            out[key] = val
    return out


@contextmanager
def _rate_state_guard(state_path: Path | None) -> Iterator[None]:
    """Acquire both thread and POSIX cross-process lock around the Tauric rate state file."""
    with _TAURIC_RATE_LOCK:
        lock_file = None
        try:
            if state_path is not None and _fcntl is not None:
                state_path.parent.mkdir(parents=True, exist_ok=True)
                lock_path = state_path.with_name(f".{state_path.name}.lock")
                lock_file = open(lock_path, "a+", encoding="utf-8")
                _fcntl.flock(lock_file.fileno(), _fcntl.LOCK_EX)
        except OSError:
            if lock_file is not None:
                try:
                    lock_file.close()
                except OSError:
                    pass
                lock_file = None
        try:
            yield
        finally:
            if lock_file is not None:
                try:
                    if _fcntl is not None:
                        _fcntl.flock(lock_file.fileno(), _fcntl.LOCK_UN)
                except OSError:
                    pass
                try:
                    lock_file.close()
                except OSError:
                    pass


def _load_rate_state(state_path: Path | None, now: float, window_sec: float) -> dict[str, Any]:
    raw_state: dict[str, Any] = {}
    if state_path is not None:
        try:
            if state_path.exists():
                loaded = json.loads(state_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    raw_state = loaded
        except (OSError, json.JSONDecodeError, ValueError):
            raw_state = {}
    else:
        raw_state = dict(_MEM_RATE_STATE)

    cutoff = now - window_sec
    ts_raw = raw_state.get("timestamps")
    timestamps: list[float] = []
    if isinstance(ts_raw, list):
        for item in ts_raw:
            if isinstance(item, (int, float)) and not isinstance(item, bool):
                fv = float(item)
                if cutoff < fv <= now + 5.0:
                    timestamps.append(fv)
    timestamps.sort()

    blocked_raw = raw_state.get("blocked_until", 0.0)
    blocked_until = float(blocked_raw) if isinstance(blocked_raw, (int, float)) and not isinstance(blocked_raw, bool) else 0.0
    if blocked_until < now:
        blocked_until = 0.0

    slim_raw = raw_state.get("server_limit")
    server_limit = int(slim_raw) if isinstance(slim_raw, int) and not isinstance(slim_raw, bool) and slim_raw > 0 else None

    return {
        "timestamps": timestamps,
        "blocked_until": blocked_until,
        "server_limit": server_limit,
        "stats": normalize_run_stats(raw_state.get("stats")),
    }


def _save_rate_state(state_path: Path | None, state: dict[str, Any]) -> None:
    if state_path is None:
        _MEM_RATE_STATE.clear()
        _MEM_RATE_STATE.update(state)
        return
    tmp_path = state_path.with_name(f".{state_path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path.write_text(json.dumps(state), encoding="utf-8")
        os.replace(tmp_path, state_path)
    except OSError:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        _MEM_RATE_STATE.clear()
        _MEM_RATE_STATE.update(state)


class FileBackedTauricRateLimiter:
    """Thread + POSIX flock sliding-window limiter implementing the TauricRateLimiter protocol."""

    def __init__(self, state_path: Path | None = None) -> None:
        self.state_path = state_path

    def acquire(
        self,
        *,
        max_calls: int,
        window_sec: float,
        now_fn: Callable[[], float],
        sleep_fn: Callable[[float], None],
    ) -> float:
        """Wait until a sliding-window slot is available across threads/subprocesses, then reserve it."""
        if max_calls <= 0 or window_sec <= 0:
            return 0.0
        slept_total = 0.0
        while True:
            wait_sec = 0.0
            with _rate_state_guard(self.state_path):
                now = float(now_fn())
                state = _load_rate_state(self.state_path, now, window_sec)
                timestamps: list[float] = state["timestamps"]
                blocked_until: float = state["blocked_until"]
                eff_max = _effective_max_calls(max_calls, state.get("server_limit"))

                if blocked_until > now:
                    wait_sec = max(wait_sec, blocked_until - now)
                if len(timestamps) >= eff_max:
                    oldest_expiry = timestamps[0] + window_sec
                    if oldest_expiry > now:
                        wait_sec = max(wait_sec, (oldest_expiry - now) + 0.05)

                if wait_sec <= 0.0:
                    timestamps.append(now)
                    state["timestamps"] = timestamps
                    if slept_total > 0.0:
                        state["stats"]["paced_sec"] = round(float(state["stats"]["paced_sec"]) + slept_total, 3)
                    _save_rate_state(self.state_path, state)
                    return slept_total

            sleep_fn(wait_sec)
            slept_total += wait_sec

    def record_feedback(
        self,
        headers: Mapping[str, str],
        *,
        status_code: int,
        attempt: int,
        max_calls: int,
        window_sec: float,
        now_fn: Callable[[], float],
        record_stats: bool = True,
    ) -> float:
        """Update shared rate-limit state & run telemetry from Tauric headers; return 429 cooldown seconds."""
        limit_hdr = _parse_int_header(headers, "X-Ratelimit-Limit")
        rem_hdr = _parse_int_header(headers, "X-Ratelimit-Remaining")
        reset_hdr = _parse_int_header(headers, "X-Ratelimit-Reset")
        quota_rem = _parse_int_header(headers, "X-Quota-Remaining")
        quota_lim = _parse_int_header(headers, "X-Quota-Limit")

        with _rate_state_guard(self.state_path):
            now = float(now_fn())
            state = _load_rate_state(self.state_path, now, window_sec)
            timestamps: list[float] = state["timestamps"]
            blocked_until: float = state["blocked_until"]
            stats: dict[str, Any] = state["stats"]
            dirty = False

            if limit_hdr is not None and limit_hdr > 0:
                state["server_limit"] = limit_hdr
                dirty = True
            eff_max = _effective_max_calls(max_calls, state.get("server_limit"))

            if record_stats:
                if 200 <= status_code < 300:
                    stats["live_ok"] = int(stats["live_ok"]) + 1
                    dirty = True
                elif status_code == 404:
                    stats["live_404"] = int(stats["live_404"]) + 1
                    dirty = True
                elif status_code == 429:
                    stats["live_429"] = int(stats["live_429"]) + 1
                    dirty = True
                if quota_rem is not None and quota_rem >= 0:
                    stats["quota_remaining"] = quota_rem
                    dirty = True
                if quota_lim is not None and quota_lim >= 0:
                    stats["quota_limit"] = quota_lim
                    dirty = True

            wait_sec = 0.0
            if status_code == 429:
                retry_after = _parse_retry_after_seconds(headers, now)
                if retry_after is not None:
                    wait_sec = min(max(1.0, retry_after) + 0.5, 65.0)
                elif timestamps and (timestamps[0] + window_sec) > now and len(timestamps) >= max(5, eff_max // 2):
                    wait_sec = max(2.0, min((timestamps[0] + window_sec) - now + 1.0, window_sec))
                else:
                    cap = float(reset_hdr) + 1.0 if (reset_hdr is not None and 0 < reset_hdr <= 120) else window_sec
                    wait_sec = min(cap, 15.0 * max(1, attempt))
                state["blocked_until"] = max(blocked_until, now + wait_sec)
                _save_rate_state(self.state_path, state)
                return wait_sec

            if rem_hdr is not None and rem_hdr <= 0:
                if timestamps and (timestamps[0] + window_sec) > now and len(timestamps) >= eff_max:
                    cooldown = (timestamps[0] + window_sec) - now + 0.1
                else:
                    cooldown = 5.0
                state["blocked_until"] = max(blocked_until, now + cooldown)
                dirty = True

            if dirty:
                _save_rate_state(self.state_path, state)

            return 0.0

    def record_stat(
        self,
        *,
        counter: str = "",
        delta: int = 1,
        add_paced_sec: float = 0.0,
        now_fn: Callable[[], float] = time.time,
        window_sec: float = TAURIC_RATE_LIMIT_WINDOW_SEC,
    ) -> None:
        """Increment a run telemetry counter or pacing total under lock."""
        if not counter and add_paced_sec <= 0.0:
            return
        with _rate_state_guard(self.state_path):
            state = _load_rate_state(self.state_path, float(now_fn()), window_sec)
            stats: dict[str, Any] = state["stats"]
            if counter in stats:
                stats[counter] = int(stats[counter]) + delta
            if add_paced_sec > 0.0:
                stats["paced_sec"] = round(float(stats["paced_sec"]) + float(add_paced_sec), 3)
            _save_rate_state(self.state_path, state)

    def get_stats(self) -> dict[str, Any]:
        """Read accumulated Tauric API telemetry counters."""
        with _rate_state_guard(self.state_path):
            state = _load_rate_state(self.state_path, time.time(), TAURIC_RATE_LIMIT_WINDOW_SEC)
            return dict(state["stats"])

    def reset_stats(self) -> None:
        """Reset only telemetry counters while preserving active rate-limit timestamps and cooldowns."""
        with _rate_state_guard(self.state_path):
            state = _load_rate_state(self.state_path, time.time(), TAURIC_RATE_LIMIT_WINDOW_SEC)
            state["stats"] = empty_run_stats()
            _save_rate_state(self.state_path, state)

    def reset_all(self) -> None:
        """Clear in-memory (and optional file-backed) rate-limiter state & telemetry."""
        with _rate_state_guard(self.state_path):
            _MEM_RATE_STATE.clear()
            _MEM_RATE_STATE.update(
                {"timestamps": [], "blocked_until": 0.0, "server_limit": None, "stats": empty_run_stats()}
            )
            if self.state_path is not None:
                try:
                    if self.state_path.exists():
                        self.state_path.unlink()
                except OSError:
                    pass


def reset_tauric_rate_state(state_path: Path | None = None) -> None:
    """Clear in-memory (and optional file-backed) Tauric rate-limiter state & telemetry (useful in tests)."""
    FileBackedTauricRateLimiter(state_path).reset_all()


def reset_tauric_run_stats(state_path: Path | None = None) -> None:
    """Reset only telemetry counters while preserving active rate-limit timestamps and cooldowns."""
    resolved = state_path if state_path is not None else default_rate_state_path()
    FileBackedTauricRateLimiter(resolved).reset_stats()


def get_tauric_run_stats(state_path: Path | None = None) -> dict[str, Any]:
    """Read cross-process Tauric API telemetry counters accumulated in the rate-state file."""
    resolved = state_path if state_path is not None else default_rate_state_path()
    return FileBackedTauricRateLimiter(resolved).get_stats()


def format_tauric_run_stats(stats: dict[str, Any] | None = None) -> str:
    """Format a compact single-line Tauric budget summary for DAG logs (empty string if unused)."""
    s = normalize_run_stats(stats if stats is not None else get_tauric_run_stats())
    total_events = (
        int(s["live_ok"]) + int(s["live_404"]) + int(s["live_429"]) + int(s["cache_hits"]) + int(s["neg_cache_hits"])
    )
    if total_events <= 0:
        return ""
    bits = [
        f"live_ok={s['live_ok']}",
        f"live_404={s['live_404']}",
        f"live_429={s['live_429']}",
        f"cache_hits={s['cache_hits']}",
        f"neg_cache_hits={s['neg_cache_hits']}",
        f"paced={s['paced_sec']:.1f}s",
    ]
    if s["quota_remaining"] is not None:
        if s["quota_limit"] is not None:
            bits.append(f"quota={s['quota_remaining']}/{s['quota_limit']}")
        else:
            bits.append(f"quota_rem={s['quota_remaining']}")
    return "Tauric API: " + " · ".join(bits)
