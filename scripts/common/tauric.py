"""Shared Tauric API client helpers with cross-process rate limiting, canonical caching, POST batching, and telemetry."""

from __future__ import annotations

import datetime as dt
import email.utils
import hashlib
import json
import os
import random
import sys
import threading
import time
import urllib.error
import urllib.parse
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx
from pydantic import ValidationError

from scripts.common.errors import classify_fetch_error
from scripts.common.feed_state import make_feed_state
from scripts.common.http import get_http_client, read_bounded
from scripts.common.models import TauricErrorEnvelope
from scripts.common.parsing import clean_text

_fcntl: Any = None
try:
    import fcntl as _fcntl
except ImportError:  # pragma: no cover - non-POSIX fallback
    _fcntl = None

TAURIC_BASE_URL = "https://api.tauric.ai"
TAURIC_MAX_BYTES = 1_500_000
TAURIC_RATE_LIMIT_MAX_CALLS = 55
TAURIC_RATE_LIMIT_WINDOW_SEC = 62.0
# 30m outlasts the 20m daily DAG workflow timeout so early wave cache entries never expire mid-run.
TAURIC_DEFAULT_CACHE_TTL_SEC = 1800.0
TAURIC_NEG_CACHE_MAX_BYTES = 4096
TAURIC_RETRYABLE_STATUS_CODES = frozenset({408, 429, 500, 502, 503, 504})

_TAURIC_RATE_LOCK = threading.Lock()
_TAURIC_CACHE_LOCK = threading.Lock()


def _empty_run_stats() -> dict[str, Any]:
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
    "stats": _empty_run_stats(),
}


def _default_rate_state_path() -> Path:
    return Path(os.getenv("TAURIC_RATE_STATE_PATH", "/tmp/dmm_tauric_rate_state.json"))


def _default_cache_dir() -> Path:
    return Path(os.getenv("TAURIC_CACHE_DIR", "/tmp/dmm_tauric_http_cache"))


def _default_cache_ttl() -> float:
    raw = os.getenv("TAURIC_CACHE_TTL_SEC", "").strip()
    if raw:
        try:
            return max(0.0, float(raw))
        except ValueError:
            pass
    return TAURIC_DEFAULT_CACHE_TTL_SEC


def canonicalize_tauric_cache_key(path: str) -> str:
    """Normalize a Tauric relative path by sorting query parameters for deterministic cache keys."""
    parts = urllib.parse.urlsplit(path)
    if not parts.query:
        return parts.path
    sorted_pairs = sorted(urllib.parse.parse_qsl(parts.query, keep_blank_values=True))
    query = urllib.parse.urlencode(sorted_pairs, doseq=True)
    return f"{parts.path}?{query}" if query else parts.path


def _extract_error_envelope(raw: bytes) -> tuple[str, str] | None:
    try:
        body = json.loads(raw.decode("utf-8", errors="replace"))
        env = TauricErrorEnvelope.model_validate(body)
        err_code = clean_text(env.error.code)
        retry_hint = clean_text(env.error.retry).lower()
        return err_code, retry_hint
    except (UnicodeDecodeError, json.JSONDecodeError, ValidationError, TypeError, ValueError):
        return None


def parse_tauric_http_error(exc: Exception, *, style: str = "standard") -> tuple[str, bool]:
    """Parse Tauric JSON error envelope ({error: {code, retry}}) into (reason, retryable)."""
    code: int | None = None
    raw = b""
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        try:
            raw = exc.response.content[:TAURIC_NEG_CACHE_MAX_BYTES]
        except httpx.ResponseNotRead:
            raw = b""
    elif isinstance(exc, urllib.error.HTTPError):
        code = exc.code
        try:
            raw = exc.read(TAURIC_NEG_CACHE_MAX_BYTES)
        except Exception:
            raw = b""

    if code is not None:
        parsed = _extract_error_envelope(raw) if raw else None
        if parsed is not None:
            err_code, retry_hint = parsed
            if style == "compact":
                retryable = code in (408, 429) or 500 <= code < 600
                if retry_hint in ("never", "change_request"):
                    retryable = False
                elif retry_hint in ("immediate", "backoff", "later"):
                    retryable = True
                reason = f"http_{code} ({err_code})" if err_code else f"http_{code}"
                return reason, retryable
            if err_code:
                if retry_hint in ("never", "change_request"):
                    return (err_code, False)
                if retry_hint in ("later", "soon", "immediate", "always", "backoff"):
                    return (f"{err_code} (HTTP {code})", True)
                return (f"{err_code} (HTTP {code})", code in (429, 500, 502, 503, 504))
        if style == "compact":
            retryable = code in (408, 429) or 500 <= code < 600
            return f"http_{code}", retryable
    return classify_fetch_error(exc, style=style)


def _parse_int_header(headers: httpx.Headers, name: str) -> int | None:
    raw = headers.get(name)
    if raw is None:
        return None
    try:
        return int(raw.strip())
    except ValueError:
        return None


def _parse_retry_after_seconds(headers: httpx.Headers, now: float) -> float | None:
    raw = headers.get("Retry-After")
    if not raw:
        return None
    text = raw.strip()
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


def _normalize_run_stats(raw_stats: Any) -> dict[str, Any]:
    out = _empty_run_stats()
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
        "stats": _normalize_run_stats(raw_state.get("stats")),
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


def _record_tauric_stat(
    state_path: Path | None,
    *,
    counter: str = "",
    delta: int = 1,
    add_paced_sec: float = 0.0,
    now_fn: Callable[[], float] = time.time,
    window_sec: float = TAURIC_RATE_LIMIT_WINDOW_SEC,
) -> None:
    if not counter and add_paced_sec <= 0.0:
        return
    with _rate_state_guard(state_path):
        state = _load_rate_state(state_path, float(now_fn()), window_sec)
        stats: dict[str, Any] = state["stats"]
        if counter in stats:
            stats[counter] = int(stats[counter]) + delta
        if add_paced_sec > 0.0:
            stats["paced_sec"] = round(float(stats["paced_sec"]) + float(add_paced_sec), 3)
        _save_rate_state(state_path, state)


def _acquire_tauric_rate_slot(
    *,
    state_path: Path | None,
    max_calls: int,
    window_sec: float,
    now_fn: Callable[[], float],
    sleep_fn: Callable[[float], None],
) -> float:
    """Wait until a sliding-window slot is available across threads and DAG subprocesses, then reserve it."""
    if max_calls <= 0 or window_sec <= 0:
        return 0.0
    slept_total = 0.0
    while True:
        wait_sec = 0.0
        with _rate_state_guard(state_path):
            now = float(now_fn())
            state = _load_rate_state(state_path, now, window_sec)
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
                _save_rate_state(state_path, state)
                return slept_total

        sleep_fn(wait_sec)
        slept_total += wait_sec


def _record_tauric_rate_feedback(
    headers: httpx.Headers,
    *,
    status_code: int,
    attempt: int,
    state_path: Path | None,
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

    with _rate_state_guard(state_path):
        now = float(now_fn())
        state = _load_rate_state(state_path, now, window_sec)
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
            _save_rate_state(state_path, state)
            return wait_sec

        # Proactive cooldown if server reports 0 remaining (e.g. another client shares the API key)
        if rem_hdr is not None and rem_hdr <= 0:
            if timestamps and (timestamps[0] + window_sec) > now and len(timestamps) >= eff_max:
                cooldown = (timestamps[0] + window_sec) - now + 0.1
            else:
                cooldown = 5.0
            state["blocked_until"] = max(blocked_until, now + cooldown)
            dirty = True

        if dirty:
            _save_rate_state(state_path, state)

        return 0.0


def _cache_digest(path: str) -> str:
    return hashlib.sha256(canonicalize_tauric_cache_key(path).encode("utf-8")).hexdigest()


def _read_tauric_cache(
    path: str,
    *,
    cache_dir: Path | None,
    cache_ttl_sec: float,
    max_bytes: int,
    now_fn: Callable[[], float],
) -> bytes | None:
    if cache_dir is None or cache_ttl_sec <= 0:
        return None
    digest = _cache_digest(path)
    target = cache_dir / f"{digest}.bin"
    with _TAURIC_CACHE_LOCK:
        try:
            st = target.stat()
            age = float(now_fn()) - st.st_mtime
            if age < 0 or age > cache_ttl_sec:
                return None
            data = target.read_bytes()
            return data if len(data) <= max_bytes else None
        except OSError:
            return None


def _write_tauric_cache(
    path: str,
    data: bytes,
    *,
    cache_dir: Path | None,
    cache_ttl_sec: float,
) -> None:
    if cache_dir is None or cache_ttl_sec <= 0:
        return
    digest = _cache_digest(path)
    target = cache_dir / f"{digest}.bin"
    tmp_path = cache_dir / f".{digest}.{os.getpid()}.{threading.get_ident()}.tmp"
    with _TAURIC_CACHE_LOCK:
        try:
            cache_dir.mkdir(parents=True, exist_ok=True)
            tmp_path.write_bytes(data)
            os.replace(tmp_path, target)
        except OSError:
            try:
                if tmp_path.exists():
                    tmp_path.unlink()
            except OSError:
                pass


def _read_tauric_neg_cache(
    path: str,
    *,
    cache_dir: Path | None,
    cache_ttl_sec: float,
    now_fn: Callable[[], float],
) -> tuple[int, bytes] | None:
    if cache_dir is None or cache_ttl_sec <= 0:
        return None
    digest = _cache_digest(path)
    target = cache_dir / f"{digest}.neg.json"
    with _TAURIC_CACHE_LOCK:
        try:
            st = target.stat()
            age = float(now_fn()) - st.st_mtime
            if age < 0 or age > cache_ttl_sec:
                return None
            blob = json.loads(target.read_text(encoding="utf-8"))
            if not isinstance(blob, dict):
                return None
            status = blob.get("status")
            body = blob.get("body")
            if status == 404 and isinstance(body, str):
                return (404, body.encode("utf-8"))
            return None
        except (OSError, json.JSONDecodeError, ValueError):
            return None


def _write_tauric_neg_cache(
    path: str,
    status_code: int,
    raw_body: bytes,
    *,
    cache_dir: Path | None,
    cache_ttl_sec: float,
) -> None:
    """Cache terminal 404 responses with retry=='never' (e.g. not_supported/not_published) for the current run."""
    if cache_dir is None or cache_ttl_sec <= 0 or status_code != 404:
        return
    bounded = raw_body[:TAURIC_NEG_CACHE_MAX_BYTES]
    parsed = _extract_error_envelope(bounded)
    if parsed is None or parsed[1] != "never":
        return
    digest = _cache_digest(path)
    target = cache_dir / f"{digest}.neg.json"
    tmp_path = cache_dir / f".{digest}.neg.{os.getpid()}.{threading.get_ident()}.tmp"
    payload = json.dumps({"status": 404, "body": bounded.decode("utf-8", errors="replace")})
    with _TAURIC_CACHE_LOCK:
        try:
            cache_dir.mkdir(parents=True, exist_ok=True)
            tmp_path.write_text(payload, encoding="utf-8")
            os.replace(tmp_path, target)
        except OSError:
            try:
                if tmp_path.exists():
                    tmp_path.unlink()
            except OSError:
                pass


def reset_tauric_rate_state(state_path: Path | None = None) -> None:
    """Clear in-memory (and optional file-backed) Tauric rate-limiter state & telemetry (useful in tests)."""
    with _rate_state_guard(state_path):
        _MEM_RATE_STATE.clear()
        _MEM_RATE_STATE.update(
            {"timestamps": [], "blocked_until": 0.0, "server_limit": None, "stats": _empty_run_stats()}
        )
        if state_path is not None:
            try:
                if state_path.exists():
                    state_path.unlink()
            except OSError:
                pass


def reset_tauric_run_stats(state_path: Path | None = None) -> None:
    """Reset only telemetry counters while preserving active rate-limit timestamps and cooldowns."""
    resolved = state_path if state_path is not None else _default_rate_state_path()
    with _rate_state_guard(resolved):
        state = _load_rate_state(resolved, time.time(), TAURIC_RATE_LIMIT_WINDOW_SEC)
        state["stats"] = _empty_run_stats()
        _save_rate_state(resolved, state)


def get_tauric_run_stats(state_path: Path | None = None) -> dict[str, Any]:
    """Read cross-process Tauric API telemetry counters accumulated in the rate-state file."""
    resolved = state_path if state_path is not None else _default_rate_state_path()
    with _rate_state_guard(resolved):
        state = _load_rate_state(resolved, time.time(), TAURIC_RATE_LIMIT_WINDOW_SEC)
        return dict(state["stats"])


def format_tauric_run_stats(stats: dict[str, Any] | None = None) -> str:
    """Format a compact single-line Tauric budget summary for DAG logs (empty string if unused)."""
    s = _normalize_run_stats(stats if stats is not None else get_tauric_run_stats())
    total_events = int(s["live_ok"]) + int(s["live_404"]) + int(s["live_429"]) + int(s["cache_hits"]) + int(s["neg_cache_hits"])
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


def _tauric_request(
    method: str,
    path: str,
    api_key: str,
    *,
    json_body: Any = None,
    timeout: int | float = 18,
    max_bytes: int = TAURIC_MAX_BYTES,
    user_agent: str = "DailyMarketMonitors/1.0",
    retries: int = 3,
    wait_min: float = 0.5,
    wait_max: float = 4.0,
    client: httpx.Client | None = None,
    rate_limit_max_calls: int = TAURIC_RATE_LIMIT_MAX_CALLS,
    rate_limit_window_sec: float = TAURIC_RATE_LIMIT_WINDOW_SEC,
    rate_state_path: Path | None = None,
    cache_dir: Path | None = None,
    cache_ttl_sec: float | None = None,
    now_fn: Callable[[], float] = time.time,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> bytes:
    is_get = method.upper() == "GET"
    # When an explicit mock client is injected without explicit cache/rate paths, stay hermetic to avoid /tmp leakage.
    resolved_rate_path = (
        rate_state_path if rate_state_path is not None else (_default_rate_state_path() if client is None else None)
    )
    resolved_cache_dir = (
        cache_dir if cache_dir is not None else (_default_cache_dir() if (is_get and client is None) else None)
    )
    resolved_cache_ttl = _default_cache_ttl() if cache_ttl_sec is None else max(0.0, float(cache_ttl_sec))
    stats_enabled = client is None or rate_state_path is not None

    if is_get:
        cached = _read_tauric_cache(
            path,
            cache_dir=resolved_cache_dir,
            cache_ttl_sec=resolved_cache_ttl,
            max_bytes=max_bytes,
            now_fn=now_fn,
        )
        if cached is not None:
            if stats_enabled:
                _record_tauric_stat(
                    resolved_rate_path,
                    counter="cache_hits",
                    now_fn=now_fn,
                    window_sec=rate_limit_window_sec,
                )
            return cached

        neg_cached = _read_tauric_neg_cache(
            path,
            cache_dir=resolved_cache_dir,
            cache_ttl_sec=resolved_cache_ttl,
            now_fn=now_fn,
        )
        if neg_cached is not None:
            neg_status, neg_body = neg_cached
            if stats_enabled:
                _record_tauric_stat(
                    resolved_rate_path,
                    counter="neg_cache_hits",
                    now_fn=now_fn,
                    window_sec=rate_limit_window_sec,
                )
            req = httpx.Request("GET", f"{TAURIC_BASE_URL}{path}")
            resp_obj = httpx.Response(neg_status, content=neg_body, request=req)
            raise httpx.HTTPStatusError(
                f"Cached terminal HTTP {neg_status} for {path}",
                request=req,
                response=resp_obj,
            )

    pacing_enabled = rate_limit_max_calls > 0 and rate_limit_window_sec > 0 and stats_enabled

    url = f"{TAURIC_BASE_URL}{path}"
    headers = {
        "User-Agent": user_agent,
        "Authorization": f"Bearer {api_key}",
        "Accept": "application/json",
    }
    content_bytes: bytes | None = None
    if not is_get and json_body is not None:
        headers["Content-Type"] = "application/json"
        content_bytes = json.dumps(json_body).encode("utf-8")

    active_client = client if client is not None else get_http_client()
    attempts = max(1, int(retries))

    for attempt in range(1, attempts + 1):
        if pacing_enabled:
            _acquire_tauric_rate_slot(
                state_path=resolved_rate_path,
                max_calls=rate_limit_max_calls,
                window_sec=rate_limit_window_sec,
                now_fn=now_fn,
                sleep_fn=sleep_fn,
            )
        try:
            with active_client.stream(
                method.upper(),
                url,
                content=content_bytes,
                headers=headers,
                timeout=float(timeout),
            ) as resp:
                status = int(resp.status_code)
                if status == 429:
                    resp.read()
                    wait_sec = _record_tauric_rate_feedback(
                        resp.headers,
                        status_code=429,
                        attempt=attempt,
                        state_path=resolved_rate_path if pacing_enabled else None,
                        max_calls=rate_limit_max_calls,
                        window_sec=rate_limit_window_sec,
                        now_fn=now_fn,
                        record_stats=stats_enabled,
                    )
                    if attempt < attempts:
                        print(
                            f"[info] Tauric HTTP 429 on {path}; cooling down {wait_sec:.1f}s before retry {attempt + 1}/{attempts}",
                            file=sys.stderr,
                        )
                        if not pacing_enabled and wait_sec > 0 and (wait_max > 0 or sleep_fn is not time.sleep):
                            sleep_fn(wait_sec)
                        continue
                    resp.raise_for_status()

                if pacing_enabled or stats_enabled:
                    _record_tauric_rate_feedback(
                        resp.headers,
                        status_code=status,
                        attempt=attempt,
                        state_path=resolved_rate_path,
                        max_calls=rate_limit_max_calls,
                        window_sec=rate_limit_window_sec,
                        now_fn=now_fn,
                        record_stats=stats_enabled,
                    )

                if status in TAURIC_RETRYABLE_STATUS_CODES and attempt < attempts:
                    resp.read()
                    if wait_max > 0:
                        backoff = min(wait_max, wait_min * (2 ** (attempt - 1))) + random.uniform(0.0, max(0.0, wait_min))
                        sleep_fn(min(wait_max, backoff))
                    continue

                if resp.is_error:
                    err_body = resp.read()
                    if is_get and status == 404:
                        _write_tauric_neg_cache(
                            path,
                            status,
                            err_body,
                            cache_dir=resolved_cache_dir,
                            cache_ttl_sec=resolved_cache_ttl,
                        )
                    resp.raise_for_status()

                data = read_bounded(resp, max_bytes)
                if is_get:
                    _write_tauric_cache(
                        path,
                        data,
                        cache_dir=resolved_cache_dir,
                        cache_ttl_sec=resolved_cache_ttl,
                    )
                return data
        except ValueError as exc:
            if "exceeded" in str(exc):
                raise ValueError(f"Tauric response exceeded {max_bytes} bytes") from exc
            raise
        except (httpx.TimeoutException, httpx.TransportError):
            if attempt >= attempts:
                raise
            if wait_max > 0:
                backoff = min(wait_max, wait_min * (2 ** (attempt - 1))) + random.uniform(0.0, max(0.0, wait_min))
                sleep_fn(min(wait_max, backoff))

    raise RuntimeError("unreachable Tauric retry termination")


def tauric_http_get(
    path: str,
    api_key: str,
    *,
    timeout: int | float = 18,
    max_bytes: int = TAURIC_MAX_BYTES,
    user_agent: str = "DailyMarketMonitors/1.0",
    retries: int = 3,
    wait_min: float = 0.5,
    wait_max: float = 4.0,
    client: httpx.Client | None = None,
    rate_limit_max_calls: int = TAURIC_RATE_LIMIT_MAX_CALLS,
    rate_limit_window_sec: float = TAURIC_RATE_LIMIT_WINDOW_SEC,
    rate_state_path: Path | None = None,
    cache_dir: Path | None = None,
    cache_ttl_sec: float | None = None,
    now_fn: Callable[[], float] = time.time,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> bytes:
    """Fetch JSON bytes from api.tauric.ai with cross-process rate limiting, canonical & negative caching."""
    return _tauric_request(
        "GET",
        path,
        api_key,
        timeout=timeout,
        max_bytes=max_bytes,
        user_agent=user_agent,
        retries=retries,
        wait_min=wait_min,
        wait_max=wait_max,
        client=client,
        rate_limit_max_calls=rate_limit_max_calls,
        rate_limit_window_sec=rate_limit_window_sec,
        rate_state_path=rate_state_path,
        cache_dir=cache_dir,
        cache_ttl_sec=cache_ttl_sec,
        now_fn=now_fn,
        sleep_fn=sleep_fn,
    )


def tauric_http_post(
    path: str,
    api_key: str,
    json_body: Any,
    *,
    timeout: int | float = 18,
    max_bytes: int = TAURIC_MAX_BYTES,
    user_agent: str = "DailyMarketMonitors/1.0",
    retries: int = 3,
    wait_min: float = 0.5,
    wait_max: float = 4.0,
    client: httpx.Client | None = None,
    rate_limit_max_calls: int = TAURIC_RATE_LIMIT_MAX_CALLS,
    rate_limit_window_sec: float = TAURIC_RATE_LIMIT_WINDOW_SEC,
    rate_state_path: Path | None = None,
    now_fn: Callable[[], float] = time.time,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> bytes:
    """POST JSON payload to api.tauric.ai (e.g. /v1/quotes batch) sharing the cross-process rate limiter & telemetry."""
    return _tauric_request(
        "POST",
        path,
        api_key,
        json_body=json_body,
        timeout=timeout,
        max_bytes=max_bytes,
        user_agent=user_agent,
        retries=retries,
        wait_min=wait_min,
        wait_max=wait_max,
        client=client,
        rate_limit_max_calls=rate_limit_max_calls,
        rate_limit_window_sec=rate_limit_window_sec,
        rate_state_path=rate_state_path,
        now_fn=now_fn,
        sleep_fn=sleep_fn,
    )


def fetch_tauric_move_series(
    api_key: str,
    *,
    parse_fn: Callable[[Any], dict[str, Any]],
    tauric_get: Callable[[str, str], bytes] = tauric_http_get,
    classify_error: Callable[[Exception], tuple[str, bool]] = parse_tauric_http_error,
    feed_states: dict[str, dict[str, Any]] | None = None,
    source_label: str = "Tauric (`ICE BofA MOVE`)",
    limit: int = 60,
) -> dict[str, Any] | None:
    """Fetch and parse ICE BofA MOVE history from Tauric API with injectable transport and provenance."""
    if not api_key:
        if feed_states is not None:
            feed_states["tauric_move"] = make_feed_state(
                source_label,
                "unavailable",
                reason="not_configured (TAURIC_API_KEY unset)",
                retryable=False,
            )
        return None
    try:
        path = f"/v1/series/us.volatility_index.move/history?interval=1d&limit={limit}"
        payload = json.loads(tauric_get(path, api_key).decode("utf-8"))
        move = parse_fn(payload)
        if feed_states is not None:
            feed_states["tauric_move"] = make_feed_state(
                source_label,
                "ok",
                as_of=move["date"],
                detail=f"MOVE {move['spot']:.2f} ({move['bars']}d bars)",
            )
        return move
    except Exception as exc:
        reason, retryable = classify_error(exc)
        print(f"[warn] Tauric MOVE index unavailable: {exc}", file=sys.stderr)
        if feed_states is not None:
            feed_states["tauric_move"] = make_feed_state(
                source_label,
                "unavailable",
                reason=reason,
                retryable=retryable,
            )
        return None
