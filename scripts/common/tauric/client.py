"""Shared Tauric API HTTP client with injectable rate limiting, canonical caching, and telemetry."""

from __future__ import annotations

import json
import random
import sys
import time
import urllib.error
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from scripts.common.tauric.cache import (
    TAURIC_DEFAULT_CACHE_TTL_SEC,
    TAURIC_NEG_CACHE_MAX_BYTES,
    FileTauricCache,
    canonicalize_tauric_cache_key,
    default_cache_dir,
    default_cache_ttl,
    extract_tauric_error_envelope,
)
from scripts.common.tauric.ports import TauricRateLimiter, TauricResponseCache
from scripts.common.tauric.rate_limit import (
    TAURIC_RATE_LIMIT_MAX_CALLS,
    TAURIC_RATE_LIMIT_WINDOW_SEC,
    FileBackedTauricRateLimiter,
    default_rate_state_path,
    format_tauric_run_stats,
    get_tauric_run_stats,
    reset_tauric_rate_state,
    reset_tauric_run_stats,
)
from scripts.common.transport.errors import classify_fetch_error
from scripts.common.transport.http import get_http_client, read_bounded

TAURIC_BASE_URL = "https://api.tauric.ai"
TAURIC_MAX_BYTES = 1_500_000
TAURIC_RETRYABLE_STATUS_CODES = frozenset({408, 429, 500, 502, 503, 504})

__all__ = [
    "TAURIC_BASE_URL",
    "TAURIC_DEFAULT_CACHE_TTL_SEC",
    "TAURIC_MAX_BYTES",
    "TAURIC_NEG_CACHE_MAX_BYTES",
    "TAURIC_RATE_LIMIT_MAX_CALLS",
    "TAURIC_RATE_LIMIT_WINDOW_SEC",
    "TAURIC_RETRYABLE_STATUS_CODES",
    "TauricClient",
    "TauricRequestConfig",
    "canonicalize_tauric_cache_key",
    "fetch_tauric_move_series",
    "format_tauric_run_stats",
    "get_tauric_run_stats",
    "parse_tauric_http_error",
    "reset_tauric_rate_state",
    "reset_tauric_run_stats",
    "tauric_http_get",
    "tauric_http_post",
]


@dataclass(frozen=True)
class TauricRequestConfig:
    """Immutable request parameters for one Tauric API HTTP call."""

    method: str
    path: str
    api_key: str
    json_body: Any = None
    timeout: int | float = 18
    max_bytes: int = TAURIC_MAX_BYTES
    user_agent: str = "DailyMarketMonitors/1.0"
    retries: int = 3
    wait_min: float = 0.5
    wait_max: float = 4.0
    rate_limit_max_calls: int = TAURIC_RATE_LIMIT_MAX_CALLS
    rate_limit_window_sec: float = TAURIC_RATE_LIMIT_WINDOW_SEC
    cache_ttl_sec: float | None = None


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
        parsed = extract_tauric_error_envelope(raw) if raw else None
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


class TauricClient:
    """DIP-compliant Tauric transport accepting injectable HTTP client, rate limiter, and cache."""

    def __init__(
        self,
        *,
        client: httpx.Client | None = None,
        rate_limiter: TauricRateLimiter | None = None,
        response_cache: TauricResponseCache | None = None,
        now_fn: Callable[[], float] = time.time,
        sleep_fn: Callable[[float], None] = time.sleep,
        stats_enabled: bool = True,
        pacing_enabled: bool = True,
    ) -> None:
        self._client = client
        self._rate_limiter = rate_limiter
        self._response_cache = response_cache
        self._now_fn = now_fn
        self._sleep_fn = sleep_fn
        self._stats_enabled = stats_enabled
        self._pacing_enabled = pacing_enabled

    def request(self, cfg: TauricRequestConfig) -> bytes:
        """Execute a Tauric API request honoring cache, rate limiter, retries, and byte bounds."""
        method_upper = cfg.method.upper()
        is_get = method_upper == "GET"
        resolved_ttl = default_cache_ttl() if cfg.cache_ttl_sec is None else max(0.0, float(cfg.cache_ttl_sec))
        cache = self._response_cache if is_get else None
        limiter = self._rate_limiter
        stats_enabled = self._stats_enabled and limiter is not None
        pacing_enabled = (
            self._pacing_enabled
            and limiter is not None
            and cfg.rate_limit_max_calls > 0
            and cfg.rate_limit_window_sec > 0
            and stats_enabled
        )

        if cache is not None:
            cached = cache.get_positive(
                cfg.path,
                ttl_sec=resolved_ttl,
                max_bytes=cfg.max_bytes,
                now_fn=self._now_fn,
            )
            if cached is not None:
                if stats_enabled and limiter is not None:
                    limiter.record_stat(
                        counter="cache_hits",
                        now_fn=self._now_fn,
                        window_sec=cfg.rate_limit_window_sec,
                    )
                return cached

            neg_cached = cache.get_negative(cfg.path, ttl_sec=resolved_ttl, now_fn=self._now_fn)
            if neg_cached is not None:
                neg_status, neg_body = neg_cached
                if stats_enabled and limiter is not None:
                    limiter.record_stat(
                        counter="neg_cache_hits",
                        now_fn=self._now_fn,
                        window_sec=cfg.rate_limit_window_sec,
                    )
                req = httpx.Request("GET", f"{TAURIC_BASE_URL}{cfg.path}")
                resp_obj = httpx.Response(neg_status, content=neg_body, request=req)
                raise httpx.HTTPStatusError(
                    f"Cached terminal HTTP {neg_status} for {cfg.path}",
                    request=req,
                    response=resp_obj,
                )

        url = f"{TAURIC_BASE_URL}{cfg.path}"
        headers = {
            "User-Agent": cfg.user_agent,
            "Authorization": f"Bearer {cfg.api_key}",
            "Accept": "application/json",
        }
        content_bytes: bytes | None = None
        if not is_get and cfg.json_body is not None:
            headers["Content-Type"] = "application/json"
            content_bytes = json.dumps(cfg.json_body).encode("utf-8")

        active_client = self._client if self._client is not None else get_http_client()
        attempts = max(1, int(cfg.retries))
        mem_fallback_limiter = FileBackedTauricRateLimiter(None)

        for attempt in range(1, attempts + 1):
            if pacing_enabled and limiter is not None:
                limiter.acquire(
                    max_calls=cfg.rate_limit_max_calls,
                    window_sec=cfg.rate_limit_window_sec,
                    now_fn=self._now_fn,
                    sleep_fn=self._sleep_fn,
                )
            try:
                with active_client.stream(
                    method_upper,
                    url,
                    content=content_bytes,
                    headers=headers,
                    timeout=float(cfg.timeout),
                ) as resp:
                    status = int(resp.status_code)
                    if status == 429:
                        resp.read()
                        feedback_sink: TauricRateLimiter = (
                            limiter if (pacing_enabled and limiter is not None) else mem_fallback_limiter
                        )
                        wait_sec = feedback_sink.record_feedback(
                            resp.headers,
                            status_code=429,
                            attempt=attempt,
                            max_calls=cfg.rate_limit_max_calls,
                            window_sec=cfg.rate_limit_window_sec,
                            now_fn=self._now_fn,
                            record_stats=stats_enabled,
                        )
                        if attempt < attempts:
                            print(
                                f"[info] Tauric HTTP 429 on {cfg.path}; cooling down {wait_sec:.1f}s "
                                f"before retry {attempt + 1}/{attempts}",
                                file=sys.stderr,
                            )
                            if not pacing_enabled and wait_sec > 0 and (cfg.wait_max > 0 or self._sleep_fn is not time.sleep):
                                self._sleep_fn(wait_sec)
                            continue
                        resp.raise_for_status()

                    if (pacing_enabled or stats_enabled) and limiter is not None:
                        limiter.record_feedback(
                            resp.headers,
                            status_code=status,
                            attempt=attempt,
                            max_calls=cfg.rate_limit_max_calls,
                            window_sec=cfg.rate_limit_window_sec,
                            now_fn=self._now_fn,
                            record_stats=stats_enabled,
                        )

                    if status in TAURIC_RETRYABLE_STATUS_CODES and attempt < attempts:
                        resp.read()
                        if cfg.wait_max > 0:
                            backoff = min(cfg.wait_max, cfg.wait_min * (2 ** (attempt - 1))) + random.uniform(
                                0.0, max(0.0, cfg.wait_min)
                            )
                            self._sleep_fn(min(cfg.wait_max, backoff))
                        continue

                    if resp.is_error:
                        err_body = resp.read()
                        if cache is not None and status == 404:
                            cache.set_negative(cfg.path, status, err_body, ttl_sec=resolved_ttl)
                        resp.raise_for_status()

                    data = read_bounded(resp, cfg.max_bytes)
                    if cache is not None:
                        cache.set_positive(cfg.path, data, ttl_sec=resolved_ttl)
                    return data
            except ValueError as exc:
                if "exceeded" in str(exc):
                    raise ValueError(f"Tauric response exceeded {cfg.max_bytes} bytes") from exc
                raise
            except (httpx.TimeoutException, httpx.TransportError):
                if attempt >= attempts:
                    raise
                if cfg.wait_max > 0:
                    backoff = min(cfg.wait_max, cfg.wait_min * (2 ** (attempt - 1))) + random.uniform(
                        0.0, max(0.0, cfg.wait_min)
                    )
                    self._sleep_fn(min(cfg.wait_max, backoff))

        raise RuntimeError("unreachable Tauric retry termination")

    def get(
        self,
        path: str,
        api_key: str,
        *,
        timeout: int | float = 18,
        max_bytes: int = TAURIC_MAX_BYTES,
        user_agent: str = "DailyMarketMonitors/1.0",
        retries: int = 3,
        wait_min: float = 0.5,
        wait_max: float = 4.0,
        rate_limit_max_calls: int = TAURIC_RATE_LIMIT_MAX_CALLS,
        rate_limit_window_sec: float = TAURIC_RATE_LIMIT_WINDOW_SEC,
        cache_ttl_sec: float | None = None,
    ) -> bytes:
        """Issue a GET request via this TauricClient."""
        return self.request(
            TauricRequestConfig(
                method="GET",
                path=path,
                api_key=api_key,
                timeout=timeout,
                max_bytes=max_bytes,
                user_agent=user_agent,
                retries=retries,
                wait_min=wait_min,
                wait_max=wait_max,
                rate_limit_max_calls=rate_limit_max_calls,
                rate_limit_window_sec=rate_limit_window_sec,
                cache_ttl_sec=cache_ttl_sec,
            )
        )

    def post(
        self,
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
        rate_limit_max_calls: int = TAURIC_RATE_LIMIT_MAX_CALLS,
        rate_limit_window_sec: float = TAURIC_RATE_LIMIT_WINDOW_SEC,
    ) -> bytes:
        """Issue a POST request via this TauricClient (never cached)."""
        return self.request(
            TauricRequestConfig(
                method="POST",
                path=path,
                api_key=api_key,
                json_body=json_body,
                timeout=timeout,
                max_bytes=max_bytes,
                user_agent=user_agent,
                retries=retries,
                wait_min=wait_min,
                wait_max=wait_max,
                rate_limit_max_calls=rate_limit_max_calls,
                rate_limit_window_sec=rate_limit_window_sec,
            )
        )


def _resolve_client(
    *,
    is_get: bool,
    client: httpx.Client | None,
    rate_state_path: Path | None,
    cache_dir: Path | None,
    rate_limiter: TauricRateLimiter | None,
    response_cache: TauricResponseCache | None,
    rate_limit_max_calls: int,
    rate_limit_window_sec: float,
    now_fn: Callable[[], float],
    sleep_fn: Callable[[float], None],
) -> TauricClient:
    # When an explicit mock client is injected without explicit cache/rate paths or protocols, stay hermetic.
    if rate_limiter is not None:
        resolved_limiter: TauricRateLimiter | None = rate_limiter
        stats_enabled = True
    else:
        resolved_rate_path = (
            rate_state_path if rate_state_path is not None else (default_rate_state_path() if client is None else None)
        )
        stats_enabled = client is None or rate_state_path is not None
        resolved_limiter = FileBackedTauricRateLimiter(resolved_rate_path) if stats_enabled else None

    if response_cache is not None:
        resolved_cache: TauricResponseCache | None = response_cache if is_get else None
    else:
        resolved_cache_dir = cache_dir if cache_dir is not None else (default_cache_dir() if (is_get and client is None) else None)
        resolved_cache = FileTauricCache(resolved_cache_dir) if (is_get and resolved_cache_dir is not None) else None

    pacing_enabled = rate_limit_max_calls > 0 and rate_limit_window_sec > 0 and stats_enabled
    return TauricClient(
        client=client,
        rate_limiter=resolved_limiter,
        response_cache=resolved_cache,
        now_fn=now_fn,
        sleep_fn=sleep_fn,
        stats_enabled=stats_enabled,
        pacing_enabled=pacing_enabled,
    )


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
    rate_limiter: TauricRateLimiter | None = None,
    response_cache: TauricResponseCache | None = None,
    now_fn: Callable[[], float] = time.time,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> bytes:
    """Fetch JSON bytes from api.tauric.ai with cross-process rate limiting, canonical & negative caching."""
    tc = _resolve_client(
        is_get=True,
        client=client,
        rate_state_path=rate_state_path,
        cache_dir=cache_dir,
        rate_limiter=rate_limiter,
        response_cache=response_cache,
        rate_limit_max_calls=rate_limit_max_calls,
        rate_limit_window_sec=rate_limit_window_sec,
        now_fn=now_fn,
        sleep_fn=sleep_fn,
    )
    return tc.get(
        path,
        api_key,
        timeout=timeout,
        max_bytes=max_bytes,
        user_agent=user_agent,
        retries=retries,
        wait_min=wait_min,
        wait_max=wait_max,
        rate_limit_max_calls=rate_limit_max_calls,
        rate_limit_window_sec=rate_limit_window_sec,
        cache_ttl_sec=cache_ttl_sec,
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
    rate_limiter: TauricRateLimiter | None = None,
    now_fn: Callable[[], float] = time.time,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> bytes:
    """POST JSON payload to api.tauric.ai (e.g. /v1/quotes batch) sharing the cross-process rate limiter & telemetry."""
    tc = _resolve_client(
        is_get=False,
        client=client,
        rate_state_path=rate_state_path,
        cache_dir=None,
        rate_limiter=rate_limiter,
        response_cache=None,
        rate_limit_max_calls=rate_limit_max_calls,
        rate_limit_window_sec=rate_limit_window_sec,
        now_fn=now_fn,
        sleep_fn=sleep_fn,
    )
    return tc.post(
        path,
        api_key,
        json_body,
        timeout=timeout,
        max_bytes=max_bytes,
        user_agent=user_agent,
        retries=retries,
        wait_min=wait_min,
        wait_max=wait_max,
        rate_limit_max_calls=rate_limit_max_calls,
        rate_limit_window_sec=rate_limit_window_sec,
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
    """Backward-compatible forwarder to scripts.common.tauric.feeds.fetch_tauric_move_series."""
    from scripts.common.tauric.feeds import fetch_tauric_move_series as _impl

    return _impl(
        api_key,
        parse_fn=parse_fn,
        tauric_get=tauric_get,
        classify_error=classify_error,
        feed_states=feed_states,
        source_label=source_label,
        limit=limit,
    )
