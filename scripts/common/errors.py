"""Layer 1 HTTP, network, and payload exception classification with OCP style handlers."""

from __future__ import annotations

import json
import socket
import urllib.error
import xml.etree.ElementTree as ET
from collections.abc import Callable
from typing import Literal

import httpx

ErrorStyle = Literal["standard", "compact"]


def _extract_http_code(exc: Exception) -> int | None:
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code
    return None


def _classify_standard(exc: Exception) -> tuple[str, bool]:
    code = _extract_http_code(exc)
    if code is not None:
        if code == 429:
            return ("rate_limited (HTTP 429)", True)
        if code >= 500:
            return (f"upstream_5xx (HTTP {code})", True)
        if code in (401, 403):
            return (f"auth_error (HTTP {code})", False)
        return (f"http_error (HTTP {code})", False)
    if isinstance(exc, (httpx.TimeoutException, TimeoutError, socket.timeout)):
        return ("timeout", True)
    if isinstance(exc, httpx.RequestError):
        return (f"network_error ({exc})", True)
    if isinstance(exc, urllib.error.URLError):
        return (f"network_error ({exc.reason})", True)
    if isinstance(exc, (json.JSONDecodeError, ET.ParseError, ValueError)):
        return (f"malformed_payload ({type(exc).__name__})", True)
    return (f"fetch_error ({type(exc).__name__})", True)


def _classify_compact(exc: Exception) -> tuple[str, bool]:
    code = _extract_http_code(exc)
    if code is not None:
        retryable = code in (408, 429) or 500 <= code < 600
        return (f"http_{code}", retryable)
    if isinstance(exc, (httpx.TimeoutException, TimeoutError, socket.timeout)):
        return ("timeout", True)
    if isinstance(exc, httpx.RequestError):
        return ("network_error", True)
    if isinstance(exc, urllib.error.URLError):
        if isinstance(exc.reason, (TimeoutError, socket.timeout)):
            return ("timeout", True)
        return ("network_error", True)
    if isinstance(exc, (json.JSONDecodeError, ValueError, KeyError)):
        return (f"parse_error ({exc.__class__.__name__})", False)
    return (f"error ({exc.__class__.__name__})", True)


_STYLE_HANDLERS: dict[str, Callable[[Exception], tuple[str, bool]]] = {
    "standard": _classify_standard,
    "compact": _classify_compact,
}


def classify_fetch_error(exc: Exception, *, style: ErrorStyle | str = "standard") -> tuple[str, bool]:
    """Classify an upstream httpx/urllib/parse exception into (reason, retryable)."""
    handler = _STYLE_HANDLERS.get(style, _classify_standard)
    return handler(exc)


def is_http_auth_or_blocked(exc: BaseException) -> bool:
    """Return True for HTTP 401/403 responses from httpx or urllib (fail-fast signal)."""
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in (401, 403)
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code in (401, 403)
    return False
