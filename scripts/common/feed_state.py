"""Structured feed provenance, error classification, and Jinja2 provenance table rendering."""

from __future__ import annotations

import json
import re
import socket
import urllib.error
import xml.etree.ElementTree as ET
from typing import Any

import httpx

from scripts.common.models import FeedState
from scripts.common.templates import render_template


def clean_text(val: Any) -> str:
    """Collapse internal whitespace and strip text."""
    if val is None:
        return ""
    return re.sub(r"\s+", " ", str(val)).strip()


def make_feed_state(
    source: str,
    status: str,
    *,
    as_of: str = "",
    reason: str = "",
    retryable: bool = False,
    detail: str = "",
) -> dict[str, Any]:
    """Build a Pydantic-validated feed provenance record ({source, status, as_of, reason, retryable, detail})."""
    return FeedState(
        source=source,
        status=status,
        as_of=as_of,
        reason=reason,
        retryable=bool(retryable),
        detail=detail,
    ).model_dump()


def format_feed_status_badge(status: str) -> str:
    """Render standardized Markdown badge for feed provenance status."""
    if status == "ok":
        return "`OK`"
    if status == "degraded":
        return "`DEGRADED`"
    return "`UNAVAILABLE`"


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


def format_feed_provenance_rows(
    feed_states: dict[str, dict[str, Any]],
    keys: list[str] | None = None,
) -> list[dict[str, str]]:
    """Normalize feed state records into rows matching the Feed Provenance Markdown table."""
    ordered_keys = keys if keys is not None else list(feed_states.keys())
    rows: list[dict[str, str]] = []
    for k in ordered_keys:
        st = feed_states.get(k)
        if not st:
            continue
        status = str(st.get("status") or "unavailable")
        as_of = str(st.get("as_of") or "").strip() or "—"
        detail_bits = [str(p).strip() for p in (st.get("detail"), st.get("reason")) if p]
        detail = " · ".join(b for b in detail_bits if b) or "—"
        retryable = "—" if status == "ok" else ("yes" if st.get("retryable") else "no")
        rows.append(
            {
                "source": str(st.get("source") or k),
                "status": status,
                "badge": format_feed_status_badge(status),
                "as_of": as_of,
                "detail": detail,
                "retryable": retryable,
            }
        )
    return rows


def render_feed_provenance_markdown(
    feed_states: dict[str, dict[str, Any]],
    *,
    preferred_order: tuple[str, ...] | list[str] = (),
    heading: str = "### Feed Provenance & Health",
) -> str:
    """Render the standardized Markdown Feed Provenance table via Jinja2."""
    ordered_keys = [k for k in preferred_order if k in feed_states] + [
        k for k in feed_states if k not in preferred_order
    ]
    rows = format_feed_provenance_rows(feed_states, keys=ordered_keys)
    return render_template("feed_provenance.md.j2", heading=heading, rows=rows)
