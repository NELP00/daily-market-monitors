"""Shared pure domain helpers and HTTP, parsing, provenance, CSV, Tauric, and SVG adapters."""

from __future__ import annotations

from scripts.common.analytics import (
    compute_ohlcv_core,
    compute_percentile,
    evaluate_hysteresis,
    parse_tauric_credit_ladder,
    parse_tauric_move_bars,
)
from scripts.common.csv_history import load_csv_by_date, parse_float, upsert_csv_rows, write_csv_rows
from scripts.common.errors import classify_fetch_error, is_http_auth_or_blocked
from scripts.common.feed_state import (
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
    read_bounded,
    run_parallel,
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
from scripts.common.parsing import clean_text, fmt_num, safe_median
from scripts.common.svg import render_svg_document, svg_escape
from scripts.common.tauric import (
    TAURIC_BASE_URL,
    TAURIC_DEFAULT_CACHE_TTL_SEC,
    TAURIC_MAX_BYTES,
    TAURIC_RATE_LIMIT_MAX_CALLS,
    TAURIC_RATE_LIMIT_WINDOW_SEC,
    canonicalize_tauric_cache_key,
    fetch_tauric_move_series,
    format_tauric_run_stats,
    get_tauric_run_stats,
    parse_tauric_http_error,
    reset_tauric_rate_state,
    reset_tauric_run_stats,
    tauric_http_get,
    tauric_http_post,
)
from scripts.common.templates import render_template
from scripts.common.time_utils import HKT, US_EASTERN_TZ_NAME, format_hkt_timestamp, iso_date_age_days, us_market_date

__all__ = [
    "DEFAULT_USER_AGENT",
    "HKT",
    "TAURIC_BASE_URL",
    "TAURIC_DEFAULT_CACHE_TTL_SEC",
    "TAURIC_MAX_BYTES",
    "TAURIC_RATE_LIMIT_MAX_CALLS",
    "TAURIC_RATE_LIMIT_WINDOW_SEC",
    "US_EASTERN_TZ_NAME",
    "FeedState",
    "GloomCdsSnapshot",
    "ReportIndexEntry",
    "TauricErrorDetail",
    "TauricErrorEnvelope",
    "WatchlistItem",
    "canonicalize_tauric_cache_key",
    "classify_fetch_error",
    "clean_text",
    "close_http_client",
    "compute_ohlcv_core",
    "compute_percentile",
    "evaluate_hysteresis",
    "extract_finviz_snapshot_cells",
    "extract_html_tables",
    "extract_jsonld_scripts",
    "extract_visible_text",
    "fetch_tauric_move_series",
    "fmt_num",
    "format_feed_provenance_rows",
    "format_feed_status_badge",
    "format_hkt_timestamp",
    "format_tauric_run_stats",
    "get_http_client",
    "get_tauric_run_stats",
    "http_get_bytes",
    "http_get_text",
    "http_request",
    "is_http_auth_or_blocked",
    "iso_date_age_days",
    "load_csv_by_date",
    "make_feed_state",
    "parse_finviz_screener_html",
    "parse_float",
    "parse_tauric_credit_ladder",
    "parse_tauric_http_error",
    "parse_tauric_move_bars",
    "read_bounded",
    "render_feed_provenance_markdown",
    "render_svg_document",
    "render_template",
    "reset_tauric_rate_state",
    "reset_tauric_run_stats",
    "run_parallel",
    "safe_median",
    "send_webhook",
    "svg_escape",
    "tauric_http_get",
    "tauric_http_post",
    "upsert_csv_rows",
    "us_market_date",
    "write_csv_rows",
]
