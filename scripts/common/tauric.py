"""Shared Tauric API client helpers with Pydantic error envelope validation."""

from __future__ import annotations

import json
import urllib.error

import httpx
from pydantic import ValidationError

from scripts.common.feed_state import classify_fetch_error, clean_text
from scripts.common.http import http_get_bytes
from scripts.common.models import TauricErrorEnvelope

TAURIC_BASE_URL = "https://api.tauric.ai"
TAURIC_MAX_BYTES = 1_500_000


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
        raw = exc.response.content[:4096]
    elif isinstance(exc, urllib.error.HTTPError):
        code = exc.code
        try:
            raw = exc.read(4096)
        except Exception:
            raw = b""

    if code is not None:
        parsed = _extract_error_envelope(raw) if raw else None
        if parsed is not None:
            err_code, retry_hint = parsed
            if style == "compact":
                retryable = code in (408, 429) or 500 <= code < 600
                if retry_hint == "never":
                    retryable = False
                elif retry_hint in ("immediate", "backoff", "later"):
                    retryable = True
                reason = f"http_{code} ({err_code})" if err_code else f"http_{code}"
                return reason, retryable
            if err_code:
                if retry_hint == "never":
                    return (err_code, False)
                if retry_hint in ("later", "soon", "immediate", "always"):
                    return (f"{err_code} (HTTP {code})", True)
                return (f"{err_code} (HTTP {code})", code in (429, 500, 502, 503, 504))
        if style == "compact":
            retryable = code in (408, 429) or 500 <= code < 600
            return f"http_{code}", retryable
    return classify_fetch_error(exc, style=style)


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
) -> bytes:
    """Fetch JSON bytes from api.tauric.ai using Bearer auth with a strict byte bound."""
    url = f"{TAURIC_BASE_URL}{path}"
    try:
        return http_get_bytes(
            url,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Accept": "application/json",
            },
            timeout=timeout,
            max_bytes=max_bytes,
            user_agent=user_agent,
            retries=retries,
            wait_min=wait_min,
            wait_max=wait_max,
            client=client,
        )
    except ValueError as exc:
        if "exceeded" in str(exc):
            raise ValueError(f"Tauric response exceeded {max_bytes} bytes") from exc
        raise
