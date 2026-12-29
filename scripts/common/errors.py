"""Layer 1 HTTP, network, and payload exception classification."""

from __future__ import annotations

import json
import socket
import urllib.error
import xml.etree.ElementTree as ET

import httpx


def _classify_http_code(code: int, *, style: str) -> tuple[str, bool]:
    if style == "compact":
        retryable = code in (408, 429) or 500 <= code < 600
        return f"http_{code}", retryable
    if code == 429:
        return ("rate_limited (HTTP 429)", True)
    if code >= 500:
        return (f"upstream_5xx (HTTP {code})", True)
    if code in (401, 403):
        return (f"auth_error (HTTP {code})", False)
    return (f"http_error (HTTP {code})", False)


def classify_fetch_error(exc: Exception, *, style: str = "standard") -> tuple[str, bool]:
    """Classify an upstream httpx/urllib/parse exception into (reason, retryable)."""
    if isinstance(exc, httpx.HTTPStatusError):
        return _classify_http_code(exc.response.status_code, style=style)
    if isinstance(exc, urllib.error.HTTPError):
        return _classify_http_code(exc.code, style=style)
    if isinstance(exc, (httpx.TimeoutException, TimeoutError, socket.timeout)):
        return ("timeout", True)
    if isinstance(exc, httpx.RequestError):
        if style == "compact":
            return ("network_error", True)
        return (f"network_error ({exc})", True)
    if isinstance(exc, urllib.error.URLError):
        if style == "compact":
            if isinstance(exc.reason, (TimeoutError, socket.timeout)):
                return ("timeout", True)
            return ("network_error", True)
        return (f"network_error ({exc.reason})", True)
    if style == "compact":
        if isinstance(exc, (json.JSONDecodeError, ValueError, KeyError)):
            return (f"parse_error ({exc.__class__.__name__})", False)
        return (f"error ({exc.__class__.__name__})", True)
    if isinstance(exc, (json.JSONDecodeError, ET.ParseError, ValueError)):
        return (f"malformed_payload ({type(exc).__name__})", True)
    return (f"fetch_error ({type(exc).__name__})", True)


def is_http_auth_or_blocked(exc: BaseException) -> bool:
    """Return True for HTTP 401/403 responses from httpx or urllib (fail-fast signal)."""
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in (401, 403)
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code in (401, 403)
    return False

