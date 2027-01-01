"""Structured feed provenance and Jinja2 provenance table rendering."""

from __future__ import annotations

from typing import Any

from scripts.common.core_analysis.models import FeedState
from scripts.common.core_analysis.parsing import clean_text
from scripts.common.io.templates import render_template
from scripts.common.transport.errors import classify_fetch_error

__all__ = [
    "classify_fetch_error",
    "clean_text",
    "format_feed_provenance_rows",
    "format_feed_status_badge",
    "make_feed_state",
    "render_feed_provenance_markdown",
]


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
