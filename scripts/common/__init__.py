"""Shared HTTP, parsing, provenance, models, templates, CSV history, Tauric, and SVG helpers."""

from __future__ import annotations

from scripts.common.csv_history import load_csv_by_date, parse_float, upsert_csv_rows
from scripts.common.feed_state import (
    classify_fetch_error,
    clean_text,
    format_feed_provenance_rows,
    format_feed_status_badge,
    make_feed_state,
    render_feed_provenance_markdown,
)
from scripts.common.html_parsers import (
    extract_finviz_snapshot_cells,
    extract_html_tables,
    extract_jsonld_scripts,
    extract_visible_text,
    parse_finviz_screener_html,
)
from scripts.common.http import (
    DEFAULT_USER_AGENT,
    close_http_client,
    get_http_client,
    http_get_bytes,
    http_get_text,
    http_request,
    send_webhook,
)
from scripts.common.models import (
    FeedState,
    GloomCdsSnapshot,
    ReportIndexEntry,
    TauricErrorDetail,
    TauricErrorEnvelope,
    WatchlistItem,
)
from scripts.common.svg import render_svg_document, svg_escape
from scripts.common.tauric import (
    TAURIC_BASE_URL,
    TAURIC_MAX_BYTES,
    parse_tauric_http_error,
    tauric_http_get,
)
from scripts.common.templates import render_template

__all__ = [
    "DEFAULT_USER_AGENT",
    "TAURIC_BASE_URL",
    "TAURIC_MAX_BYTES",
    "FeedState",
    "GloomCdsSnapshot",
    "ReportIndexEntry",
    "TauricErrorDetail",
    "TauricErrorEnvelope",
    "WatchlistItem",
    "classify_fetch_error",
    "clean_text",
    "close_http_client",
    "extract_finviz_snapshot_cells",
    "extract_html_tables",
    "extract_jsonld_scripts",
    "extract_visible_text",
    "format_feed_provenance_rows",
    "format_feed_status_badge",
    "get_http_client",
    "http_get_bytes",
    "http_get_text",
    "http_request",
    "load_csv_by_date",
    "make_feed_state",
    "parse_finviz_screener_html",
    "parse_float",
    "parse_tauric_http_error",
    "render_feed_provenance_markdown",
    "render_svg_document",
    "render_template",
    "send_webhook",
    "svg_escape",
    "tauric_http_get",
    "upsert_csv_rows",
]
