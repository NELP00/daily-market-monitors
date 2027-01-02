#!/usr/bin/env python3
"""Daily stock positioning, options flow, sentiment, SEC EDGAR filings, and news monitor.

Uses locked Python 3.12 runtime dependencies via `scripts/common/` (`httpx`, `tenacity`, `pydantic`, `beautifulsoup4`, `jinja2`).
Configurable via env vars (MONITOR_TICKER, COMPANY_NAME, SEC_CIK, NEWS_LOOKBACK_HOURS).
Optional env vars:
  FINNHUB_API_KEY   - Free Finnhub API key for reliable SEC filings, analyst/insider sentiment & company news
  TAURIC_API_KEY    - Optional Tauric API key for daily AI security digest & live institutional thesis
  ALERT_WEBHOOK_URL - Optional Discord/Slack webhook URL for push alerts
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import math
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts.common.adapters.html_parsers import extract_finviz_snapshot_cells as _common_extract_finviz_snapshot_cells
from scripts.common.adapters.html_parsers import parse_finviz_screener_html as _common_parse_finviz_screener_html
from scripts.common.adapters.ohlcv import coerce_ohlcv_bars
from scripts.common.core_analysis.hysteresis import HysteresisPolicy, replay_hysteresis_note
from scripts.common.core_analysis.ohlcv import compute_ohlcv_core
from scripts.common.core_analysis.parsing import parse_float as _common_parse_float
from scripts.common.core_analysis.parsing import safe_median
from scripts.common.core_analysis.thresholds import (
    CROSS_CONTEXT_MAX_AGE_DAYS,
    CRWV_CDS_ACUTE_BP,
    CRWV_CDS_ELEVATED_BP,
    HYPERSCALER_BOND_CONTAGION_BP,
    ORCL_CDS_ACUTE_BP,
    ORCL_CDS_WATCH_BP,
    REAL_10Y_STRESS_PCT,
    US10Y_SQUEEZE_PCT,
)
from scripts.common.core_analysis.time_utils import HKT, iso_date_age_days, us_market_date
from scripts.common.core_analysis.timeseries import compute_percentile
from scripts.common.core_analysis.valuation_earnings import (
    classify_eps_pe_quadrant,
    compute_post_earnings_asymmetry,
    strip_baseline_straddle_variance,
)
from scripts.common.io.csv_history import load_latest_csv_snapshot, write_csv_rows
from scripts.common.io.monitor_io import dispatch_webhook_safe, emit_report_output
from scripts.common.tauric.client import TAURIC_MAX_BYTES
from scripts.common.tauric.client import tauric_http_get as _common_tauric_http_get
from scripts.common.tauric.feeds import (
    TAURIC_DEFAULT_OHLCV_LIMIT,
    fetch_tauric_ohlcv_series,
)
from scripts.common.transport.concurrency import collect_feeds_parallel
from scripts.common.transport.errors import is_http_auth_or_blocked
from scripts.common.transport.feed_state import classify_fetch_error as _common_classify_fetch_error
from scripts.common.transport.feed_state import make_feed_state
from scripts.common.transport.http import http_get_bytes as _common_http_get_bytes
from scripts.common.transport.http import send_webhook as _common_send_webhook
from scripts.monitors.stock.news import CATALYST_RULES as CATALYST_RULES
from scripts.monitors.stock.news import NOISE_PATTERN as NOISE_PATTERN
from scripts.monitors.stock.news import TICKER_EXCLUDE_PATTERNS as TICKER_EXCLUDE_PATTERNS
from scripts.monitors.stock.news import (
    StockNewsFetchDeps,
    prioritize_catalyst_headlines,
)
from scripts.monitors.stock.news import _has_non_latin_script as _has_non_latin_script
from scripts.monitors.stock.news import _token_jaccard as _token_jaccard
from scripts.monitors.stock.news import fetch_news as _news_fetch_news
from scripts.monitors.stock.news import is_headline_relevant as is_headline_relevant
from scripts.monitors.stock.news import normalize_headline_key as normalize_headline_key
from scripts.monitors.stock.render import (
    StockRenderDeps,
    StockSnapshotContext,
    render_stock_markdown,
)
from scripts.monitors.stock.sec import (
    StockSecFetchDeps,
    extract_insider_signals,
)
from scripts.monitors.stock.sec import _strip_sec_xsl_prefix as _strip_sec_xsl_prefix
from scripts.monitors.stock.sec import fetch_sec_filings as _sec_fetch_sec_filings
from scripts.monitors.stock.sec import fetch_sec_filings_edgar as _sec_fetch_sec_filings_edgar
from scripts.monitors.stock.sec import fetch_sec_filings_finnhub as _sec_fetch_sec_filings_finnhub
from scripts.monitors.stock.sec import fetch_sec_xbrl_fundamentals as _sec_fetch_sec_xbrl_fundamentals
from scripts.monitors.stock.sec import parse_form4_xml as parse_form4_xml
from scripts.monitors.stock.sec import parse_sec_xbrl_fundamentals as parse_sec_xbrl_fundamentals
from scripts.monitors.stock.sec import summarize_13g_xml as summarize_13g_xml
from scripts.monitors.stock.sec import summarize_form4_xml as summarize_form4_xml
from scripts.monitors.stock.sec import summarize_html_filing as summarize_html_filing
from scripts.monitors.stock.sec import summarize_sec_filing_detailed as _sec_summarize_sec_filing_detailed
from scripts.monitors.stock.tauric import (
    StockTauricFetchDeps,
    _clean_text,
    _parse_tauric_http_error,
)
from scripts.monitors.stock.tauric import fetch_tauric_analyst as _tauric_fetch_tauric_analyst
from scripts.monitors.stock.tauric import fetch_tauric_calendar as _tauric_fetch_tauric_calendar
from scripts.monitors.stock.tauric import fetch_tauric_digest as _tauric_fetch_tauric_digest
from scripts.monitors.stock.tauric import fetch_tauric_options as _tauric_fetch_tauric_options
from scripts.monitors.stock.tauric import fetch_tauric_research as _tauric_fetch_tauric_research
from scripts.monitors.stock.tauric import fetch_tauric_thesis as _tauric_fetch_tauric_thesis
from scripts.monitors.stock.tauric import parse_tauric_analyst as parse_tauric_analyst
from scripts.monitors.stock.tauric import parse_tauric_calendar as parse_tauric_calendar
from scripts.monitors.stock.tauric import parse_tauric_digest as parse_tauric_digest
from scripts.monitors.stock.tauric import parse_tauric_options_chain_greeks as parse_tauric_options_chain_greeks
from scripts.monitors.stock.tauric import parse_tauric_options_positioning as parse_tauric_options_positioning
from scripts.monitors.stock.tauric import parse_tauric_research as parse_tauric_research
from scripts.monitors.stock.tauric import parse_tauric_thesis as parse_tauric_thesis

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
SEC_USER_AGENT = os.getenv(
    "SEC_USER_AGENT",
    "IbkrPortfolioAnalyzer contact@ibkr-analyzer.local",
)


def normalize_sec_cik(raw_cik: str | None) -> str:
    """Validate and zero-pad an SEC CIK to 10 digits; return '' if blank, zero, or non-numeric."""
    cleaned = str(raw_cik or "").strip()
    if not cleaned or not cleaned.isdigit():
        return ""
    if int(cleaned) <= 0:
        return ""
    return cleaned.zfill(10)


TICKER = os.getenv("MONITOR_TICKER", "NBIS").strip().upper() or "NBIS"
COMPANY_NAME = os.getenv("COMPANY_NAME", "Nebius Group").strip()
SEC_CIK = normalize_sec_cik(os.getenv("SEC_CIK", "0001513845"))
LOOKBACK_HOURS = int(os.getenv("NEWS_LOOKBACK_HOURS", "36"))
FINNHUB_API_KEY = os.getenv("FINNHUB_API_KEY", "").strip()
TAURIC_API_KEY = os.getenv("TAURIC_API_KEY", "").strip()

DEFAULT_TICKER_PROFILE: dict[str, Any] = {
    "theme": "us_equity",
    "sector_type": "general",
    "macro_links": ("fedwatch", "positioning"),
    "rate_sensitivity": "real_10y",
    "credit_exposure": "none",
    "benchmarks": ("SPY", "QQQ"),
}

TICKER_PROFILES: dict[str, dict[str, Any]] = {
    "NBIS": {
        "theme": "ai_neocloud",
        "sector_type": "general",
        "macro_links": ("gpu", "credit", "fedwatch", "positioning"),
        "rate_sensitivity": "real_10y",
        "credit_exposure": "neocloud_crwv",
        "benchmarks": ("SMH", "QQQ", "GRID", "SPY"),
        "factor_benchmark": "SMH",
    },
    "BE": {
        "theme": "ai_power_grid",
        "sector_type": "general",
        "macro_links": ("gpu", "credit", "fedwatch", "positioning", "energy"),
        "rate_sensitivity": "real_10y",
        "credit_exposure": "dc_offtaker",
        "benchmarks": ("SMH", "GRID", "XLU", "SPY"),
        "factor_benchmark": "GRID",
    },
    "EROC": {
        "theme": "ai_power_grid",
        "sector_type": "general",
        "macro_links": ("gpu", "credit", "fedwatch", "positioning", "energy"),
        "rate_sensitivity": "real_10y",
        "credit_exposure": "dc_offtaker",
        "benchmarks": ("GRID", "SMH", "XLU", "SPY"),
        "factor_benchmark": "GRID",
    },
    "RKT": {
        "theme": "mortgage_fintech",
        "sector_type": "financials",
        "macro_links": ("fedwatch", "positioning"),
        "rate_sensitivity": "nominal_10y_mortgage",
        "credit_exposure": "none",
        "benchmarks": ("SPY", "XLF"),
        "factor_benchmark": "XLF",
    },
    "NVDA": {
        "theme": "ai_semis",
        "sector_type": "general",
        "macro_links": ("gpu", "credit", "fedwatch", "positioning"),
        "rate_sensitivity": "real_10y",
        "credit_exposure": "ai_hyperscaler",
        "benchmarks": ("SMH", "QQQ", "SPY"),
        "factor_benchmark": "SMH",
    },
    "AVGO": {
        "theme": "ai_semis",
        "sector_type": "general",
        "macro_links": ("gpu", "credit", "fedwatch", "positioning"),
        "rate_sensitivity": "real_10y",
        "credit_exposure": "ai_hyperscaler",
        "benchmarks": ("SMH", "QQQ", "SPY"),
        "factor_benchmark": "SMH",
    },
}


def load_watchlist_entry(ticker: str, repo_root: Path | None = None) -> dict[str, Any] | None:
    """Look up a ticker's optional metadata/overrides from data/watchlist.json (safe read-only)."""
    tk = str(ticker or "").strip().upper()
    if not tk:
        return None
    root = repo_root or _REPO_ROOT
    wl_path = root / "data" / "watchlist.json"
    if not wl_path.exists():
        return None
    try:
        entries = json.loads(wl_path.read_text(encoding="utf-8"))
        if isinstance(entries, list):
            for entry in entries:
                if isinstance(entry, dict) and str(entry.get("ticker") or "").strip().upper() == tk:
                    return entry
    except Exception:
        return None
    return None


def resolve_ticker_profile(
    ticker: str,
    watchlist_entry: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Resolve config-driven theme, sector_type, macro_links, rate/credit exposure, peers & ETF benchmarks."""
    tk = str(ticker or "").strip().upper()
    prof = dict(DEFAULT_TICKER_PROFILE)
    if tk in TICKER_PROFILES:
        prof.update(TICKER_PROFILES[tk])
    if isinstance(watchlist_entry, dict):
        for key in ("theme", "sector_type", "rate_sensitivity", "credit_exposure", "factor_benchmark"):
            val = watchlist_entry.get(key)
            if isinstance(val, str) and val.strip():
                prof[key] = val.strip()
        for key in ("macro_links", "benchmarks", "peers"):
            val = watchlist_entry.get(key)
            if isinstance(val, (list, tuple)) and val:
                prof[key] = tuple(str(x).strip() for x in val if str(x).strip())
    if not prof.get("factor_benchmark"):
        bms = prof.get("benchmarks") or ("SPY",)
        non_spy = [b for b in bms if str(b).upper() != "SPY"]
        prof["factor_benchmark"] = non_spy[0] if non_spy else str(bms[0])
    return prof


@dataclass(frozen=True)
class StockConfig:
    """Immutable per-run stock configuration (spec: docs/specs/stock/architecture-provenance.md)."""

    ticker: str
    company_name: str = ""
    sec_cik: str = ""
    lookback_hours: int = 36
    finnhub_api_key: str = ""
    tauric_api_key: str = ""
    news_query: str = ""
    watchlist_entry: dict[str, Any] | None = None

    def resolved_profile(self) -> dict[str, Any]:
        return resolve_ticker_profile(self.ticker, self.watchlist_entry)


def config_from_env(
    *,
    ticker: str | None = None,
    company_name: str | None = None,
    sec_cik: str | None = None,
    lookback_hours: int | None = None,
    watchlist_entry: dict[str, Any] | None = None,
    repo_root: Path | None = None,
) -> StockConfig:
    """Build an immutable StockConfig from CLI overrides + environment variables + data/watchlist.json."""
    raw_ticker = ticker if ticker is not None else os.getenv("MONITOR_TICKER", TICKER)
    tk = str(raw_ticker or "NBIS").strip().upper() or "NBIS"
    wl_entry = watchlist_entry if watchlist_entry is not None else load_watchlist_entry(tk, repo_root=repo_root)
    raw_company = (
        company_name
        if company_name is not None
        else (os.getenv("COMPANY_NAME") or (wl_entry.get("companyName") if isinstance(wl_entry, dict) else "") or COMPANY_NAME)
    )
    if sec_cik is not None:
        cik = normalize_sec_cik(sec_cik)
    elif "SEC_CIK" in os.environ:
        cik = normalize_sec_cik(os.environ.get("SEC_CIK", ""))
    elif isinstance(wl_entry, dict) and wl_entry.get("cik"):
        cik = normalize_sec_cik(wl_entry.get("cik"))
    else:
        cik = normalize_sec_cik(SEC_CIK)
    lb = int(lookback_hours) if lookback_hours is not None else int(os.getenv("NEWS_LOOKBACK_HOURS", str(LOOKBACK_HOURS)))
    return StockConfig(
        ticker=tk,
        company_name=str(raw_company or "").strip(),
        sec_cik=cik,
        lookback_hours=lb,
        finnhub_api_key=os.getenv("FINNHUB_API_KEY", FINNHUB_API_KEY).strip(),
        tauric_api_key=os.getenv("TAURIC_API_KEY", TAURIC_API_KEY).strip(),
        news_query=os.getenv("NEWS_QUERY", "").strip(),
        watchlist_entry=wl_entry,
    )


def _default_config() -> StockConfig:
    """Backward-compatible fallback config reading module-level defaults when config arg is omitted."""
    return StockConfig(
        ticker=TICKER,
        company_name=COMPANY_NAME,
        sec_cik=normalize_sec_cik(SEC_CIK),
        lookback_hours=LOOKBACK_HOURS,
        finnhub_api_key=FINNHUB_API_KEY,
        tauric_api_key=TAURIC_API_KEY,
        news_query=os.getenv("NEWS_QUERY", "").strip(),
    )


FEED_PROVENANCE_ORDER = (
    "finnhub_quote",
    "finviz_positioning",
    "tauric_ohlcv",
    "factor_benchmarks",
    "optioncharts_flow",
    "tauric_options",
    "sec_xbrl",
    "sec_filings",
    "finnhub_sentiment",
    "peer_comps",
    "cross_monitor_csvs",
    "energy_fuel",
    "tauric_analyst",
    "tauric_calendar",
    "tauric_digest",
    "tauric_thesis",
    "tauric_research",
    "news_feed",
)

STOCK_HISTORY_COLUMNS: list[str] = [
    "date",
    "ticker",
    "price",
    "change_pct",
    "mkt_cap_bn",
    "ev_bn",
    "ev_sales",
    "fwd_pe",
    "pb",
    "sales_qoq_pct",
    "gross_margin_pct",
    "short_float_pct",
    "short_ratio",
    "rel_vol",
    "iv_30d_pct",
    "iv_rank",
    "rv_1m_pct",
    "vrp_pct",
    "pc_vol",
    "pc_oi",
    "target_mean",
    "target_upside_pct",
    "fwd_eps",
    "setup_trend",
    "sizing_directive",
    "alert_count",
    "beta_60d_spy",
    "beta_60d_theme",
    "r2_theme",
    "idio_z_1d",
    "skew_25d_pts",
    "oi_gex_m",
    "xbrl_cash_m",
    "xbrl_rpo_m",
    "xbrl_fcf_m",
    "sizing_score",
    # Phase 4 (P1.3): variance-stripped earnings move & 63D valuation-vs-revision quadrant (append-only)
    "front_straddle_pct",
    "front_dte",
    "earnings_implied_pct",
    "eps_pe_quadrant",
]


def _classify_fetch_error(exc: Exception) -> tuple[str, bool]:
    """Classify an upstream fetch/parse exception into (reason, retryable)."""
    return _common_classify_fetch_error(exc, style="standard")

MATERIAL_CORP_FORMS = {
    "6-K", "6-K/A", "20-F", "20-F/A", "10-Q", "10-Q/A", "10-K", "10-K/A",
    "8-K", "8-K/A", "F-3", "F-3ASR", "S-3", "S-3ASR", "424B4", "424B5",
    "SC 13D", "SC 13D/A", "SCHEDULE 13D", "SCHEDULE 13D/A",
    "SC 13G", "SC 13G/A", "SCHEDULE 13G", "SCHEDULE 13G/A",
}

PEER_GROUPS: dict[str, list[tuple[str, str]]] = {
    "NBIS": [
        ("CRWV", "CoreWeave"),
        ("IREN", "IREN Ltd"),
        ("APLD", "Applied Digital"),
    ],
    "BE": [
        ("GEV", "GE Vernova"),
        ("VST", "Vistra"),
        ("CEG", "Constellation Energy"),
        ("VRT", "Vertiv"),
    ],
    "EROC": [
        ("BE", "Bloom Energy"),
        ("GNRC", "Generac"),
        ("GEV", "GE Vernova"),
        ("VRT", "Vertiv"),
        ("PWR", "Quanta Services"),
    ],
    "RKT": [
        ("UWMC", "UWM Holdings"),
        ("PFSI", "PennyMac"),
        ("Z", "Zillow Group"),
    ],
    "NVDA": [
        ("AVGO", "Broadcom"),
        ("AMD", "AMD"),
        ("TSM", "TSMC"),
        ("MRVL", "Marvell"),
    ],
    "AVGO": [
        ("NVDA", "NVIDIA"),
        ("MRVL", "Marvell"),
        ("AMD", "AMD"),
        ("ANET", "Arista Networks"),
    ],
}



def http_get(url: str, timeout: int = 12, user_agent: str = USER_AGENT) -> bytes:
    return _common_http_get_bytes(
        url,
        timeout=timeout,
        user_agent=user_agent,
        accept="application/json, application/xml, text/xml, text/html, text/csv, */*",
    )


def _parse_float(val: Any) -> float | None:
    return _common_parse_float(val, strip_tokens=(",", "$", "%"))


def _make_sec_deps() -> StockSecFetchDeps:
    """Bind transport and monitor helpers at call time so test mocks on monitor_stock intercept calls."""
    return StockSecFetchDeps(
        http_get=http_get,
        sec_user_agent=SEC_USER_AGENT,
        normalize_sec_cik=normalize_sec_cik,
        classify_fetch_error=_classify_fetch_error,
        fmt_usd_short=_fmt_usd_short,
        material_corp_forms=MATERIAL_CORP_FORMS,
        sleep_fn=time.sleep,
    )


def fetch_sec_xbrl_fundamentals(
    cik: str,
    *,
    ref_date: dt.date | None = None,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Fetch $0 audited SEC EDGAR XBRL Company Facts (Cash, Debt, RPO Backlog, Prepayments, CapEx, FCF)."""
    return _sec_fetch_sec_xbrl_fundamentals(
        cik, deps=_make_sec_deps(), ref_date=ref_date, feed_states=feed_states
    )


def summarize_sec_filing_detailed(
    form: str,
    report_url: str,
    *,
    items: list[str] | None = None,
    pace_sec: bool = False,
) -> tuple[str, dict[str, Any]]:
    """Download and extract (plain-English summary, structured metadata) for an SEC filing."""
    return _sec_summarize_sec_filing_detailed(
        form, report_url, deps=_make_sec_deps(), items=items, pace_sec=pace_sec
    )


def fetch_sec_filings_finnhub(
    ticker: str,
    api_key: str,
    limit: int = 5,
    material_extra: int = 3,
    extra_form4: int = 12,
    *,
    ref_date: dt.date | None = None,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Fetch official SEC filings via Finnhub free API (avoids SEC cloud-IP 403 blocks)."""
    return _sec_fetch_sec_filings_finnhub(
        ticker,
        api_key,
        limit=limit,
        material_extra=material_extra,
        extra_form4=extra_form4,
        deps=_make_sec_deps(),
        ref_date=ref_date,
        feed_states=feed_states,
    )


def fetch_sec_filings_edgar(
    cik: str,
    limit: int = 5,
    material_extra: int = 3,
    extra_form4: int = 12,
    *,
    ref_date: dt.date | None = None,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Fallback: fetch recent SEC EDGAR filings directly from data.sec.gov."""
    return _sec_fetch_sec_filings_edgar(
        cik,
        limit=limit,
        material_extra=material_extra,
        extra_form4=extra_form4,
        deps=_make_sec_deps(),
        ref_date=ref_date,
        feed_states=feed_states,
    )


def fetch_sec_filings(
    ticker: str,
    cik: str,
    limit: int = 5,
    *,
    api_key: str | None = None,
    ref_date: dt.date | None = None,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    fh_key = FINNHUB_API_KEY if api_key is None else api_key
    return _sec_fetch_sec_filings(
        ticker,
        cik,
        limit=limit,
        deps=_make_sec_deps(),
        api_key=fh_key,
        ref_date=ref_date,
        feed_states=feed_states,
    )


def _make_news_deps() -> StockNewsFetchDeps:
    """Bind transport at call time so test mocks on monitor_stock.http_get intercept calls."""
    return StockNewsFetchDeps(
        http_get=http_get,
        classify_fetch_error=_classify_fetch_error,
        peer_groups=PEER_GROUPS,
    )


def fetch_news(
    ticker: str,
    now_utc: dt.datetime,
    *,
    company_name: str | None = None,
    api_key: str | None = None,
    custom_query: str | None = None,
    lookback_hours: int | None = None,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Fetch, disambiguate, deduplicate & classify stock news from Finnhub + Google News RSS (zero Yahoo RSS)."""
    return _news_fetch_news(
        ticker,
        now_utc,
        deps=_make_news_deps(),
        company_name=COMPANY_NAME if company_name is None else company_name,
        api_key=FINNHUB_API_KEY if api_key is None else api_key,
        custom_query=os.getenv("NEWS_QUERY", "") if custom_query is None else custom_query,
        lookback_hours=LOOKBACK_HOURS if lookback_hours is None else lookback_hours,
        feed_states=feed_states,
    )


BULLISH_WORDS = re.compile(
    r"\b(buy|strong\s+buy|upgrade|outperform|overweight|beat|beats|surge|surging|rally|double|undervalued|fair\s+value|bull|bullish|deal|contract|partnership|breakeven|prepayment|funding|growth|soar|breakout|breaks?\s+above|expansion|expands|ramp|ramping|backlog|accelerating|raises?\s+guidance|record\s+revenue)\b",
    re.IGNORECASE,
)
BEARISH_WORDS = re.compile(
    r"\b(sell|downgrade|underperform|underweight|miss|misses|cut|cuts|delay|delays|crater|cratered|tumble|retreat|slump|bear|bearish|lose\s+confidence|dilution|risk|concern|warning|headwind|selloff|sell-off|drop|drops|struggle|struggling|burst|bubble|puts|short|shorts|breaks?\s+below|plunge|plunges|lawsuit|probe|investigation|overvalued|cash\s+burn|insolven\w*|default|bankrupt\w*|layoffs?|caution)\b",
    re.IGNORECASE,
)


def fetch_quote_finnhub(
    ticker: str,
    api_key: str,
    *,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Fetch last price, daily change, day range, prev close & quote timestamp from Finnhub free API."""
    if not api_key:
        if feed_states is not None:
            feed_states["finnhub_quote"] = make_feed_state(
                "Finnhub (`Quote`)",
                "unavailable",
                reason="not_configured (FINNHUB_API_KEY unset)",
                retryable=False,
            )
        return None
    url = (
        f"https://finnhub.io/api/v1/quote?symbol={urllib.parse.quote(ticker)}"
        f"&token={urllib.parse.quote(api_key)}"
    )
    try:
        data = json.loads(http_get(url, timeout=12).decode("utf-8"))
        price = data.get("c")
        if not price or float(price) <= 0:
            if feed_states is not None:
                feed_states["finnhub_quote"] = make_feed_state(
                    "Finnhub (`Quote`)",
                    "unavailable",
                    reason="no_quote_returned",
                    retryable=True,
                )
            return None
        ts_raw = data.get("t")
        quote_date = ""
        if ts_raw and int(ts_raw) > 0:
            quote_date = us_market_date(dt.datetime.fromtimestamp(int(ts_raw), tz=dt.timezone.utc)).isoformat()
        res = {
            "price": float(price),
            "change": float(data["d"]) if data.get("d") is not None else None,
            "change_pct": float(data["dp"]) if data.get("dp") is not None else None,
            "day_high": float(data["h"]) if data.get("h") else None,
            "day_low": float(data["l"]) if data.get("l") else None,
            "prev_close": float(data["pc"]) if data.get("pc") else None,
            "timestamp": int(ts_raw) if (ts_raw and int(ts_raw) > 0) else None,
            "as_of": quote_date,
        }
        if feed_states is not None:
            feed_states["finnhub_quote"] = make_feed_state(
                "Finnhub (`Quote`)",
                "ok",
                as_of=quote_date or "live",
                detail=f"last ${res['price']:.2f}",
            )
        return res
    except Exception as exc:
        reason, retryable = _classify_fetch_error(exc)
        print(f"[warn] Finnhub quote unavailable: {exc}", file=sys.stderr)
        if feed_states is not None:
            feed_states["finnhub_quote"] = make_feed_state(
                "Finnhub (`Quote`)",
                "unavailable",
                reason=reason,
                retryable=retryable,
            )
        return None


def _parse_human_number(val: str | None) -> float | None:
    """Parse Finviz compact numbers like '36.41B', '259.60M', '690.71K', or '$25.35'."""
    if not val:
        return None
    s = val.strip().replace(",", "").replace("$", "").replace("%", "")
    if not s or s == "-":
        return None
    mult = 1.0
    if s[-1] in ("T", "B", "M", "K"):
        mult = {"T": 1e12, "B": 1e9, "M": 1e6, "K": 1e3}[s[-1]]
        s = s[:-1]
    try:
        return float(s) * mult
    except ValueError:
        return None


def _fmt_usd_short(amount: float | None) -> str:
    if amount is None:
        return "n/a"
    sign = "-" if amount < 0 else ""
    a = abs(amount)
    if a >= 1e9:
        return f"{sign}${a / 1e9:.2f}B"
    if a >= 1e6:
        return f"{sign}${a / 1e6:.0f}M"
    return f"{sign}${a:,.0f}"


def compute_ev_sales(pos: dict[str, str]) -> str | None:
    ev = _parse_human_number(pos.get("Enterprise Value"))
    sales = _parse_human_number(pos.get("Sales"))
    if ev and sales and sales > 0:
        return f"{ev / sales:.1f}x"
    return None


def format_earnings_label(raw_earnings: str | None, ref_date: dt.date) -> tuple[str, bool]:
    """Annotate Finviz earnings strings (e.g. 'Nov 12 BMO', 'Jan 07 AMC') as past vs upcoming binary event.

    Normative spec: docs/specs/stock/execution-vol-options.md §4.1.
    """
    if not raw_earnings:
        return "", False
    cleaned = raw_earnings.strip()
    m = re.match(r"([A-Za-z]{3})\s+(\d{1,2})", cleaned)
    if not m:
        return f"**{cleaned}**", False
    mon_map = {
        "JAN": 1, "FEB": 2, "MAR": 3, "APR": 4, "MAY": 5, "JUN": 6,
        "JUL": 7, "AUG": 8, "SEP": 9, "OCT": 10, "NOV": 11, "DEC": 12,
    }
    mon = mon_map.get(m.group(1).upper())
    day = int(m.group(2))
    if not mon:
        return f"**{cleaned}**", False
    # Choose the closest calendar occurrence within [-180d, +185d] of ref_date
    candidates: list[dt.date] = []
    for yr in (ref_date.year - 1, ref_date.year, ref_date.year + 1):
        try:
            candidates.append(dt.date(yr, mon, day))
        except ValueError:
            pass
    if not candidates:
        return f"**{cleaned}**", False
    best = min(candidates, key=lambda d: abs((d - ref_date).days))
    delta = (best - ref_date).days
    if delta < -1:
        return f"{cleaned} _(past — awaiting next date)_", False
    if delta == -1:
        return f"**{cleaned}** _(reported yesterday — post-earnings reaction)_", False
    if delta == 0:
        return f"**{cleaned}** ⚠️ _(earnings today)_", True
    if 0 < delta <= 14:
        return f"**{cleaned}** ⚠️ _(upcoming binary event in {delta}d)_", True
    return f"**{cleaned}** _(in {delta}d)_", False


def _fmt_signed_usd(val: float) -> str:
    """Format a signed dollar-per-share figure cleanly (e.g. -$0.86, $2.15)."""
    return f"-${abs(val):.2f}" if val < 0 else f"${val:.2f}"


def format_tauric_calendar_label(cal: dict[str, Any], ref_date: dt.date) -> tuple[str, bool]:
    """Format Tauric /calendar next earnings date and EPS/revenue consensus estimates.

    Normative spec: docs/specs/stock/execution-vol-options.md §4.1.
    """
    parts: list[str] = []
    upcoming_binary = False
    e_date = cal.get("earnings_date") or ""
    if e_date:
        try:
            edate = dt.date.fromisoformat(e_date[:10])
            delta = (edate - ref_date).days
            if delta < -1:
                parts.append(f"{e_date[:10]} _(past — awaiting next date)_")
            elif delta == -1:
                parts.append(f"**{e_date[:10]}** _(reported yesterday — post-earnings reaction)_")
            elif delta == 0:
                parts.append(f"**{e_date[:10]}** ⚠️ _(earnings today)_")
                upcoming_binary = True
            elif 0 < delta <= 14:
                parts.append(f"**{e_date[:10]}** ⚠️ _(upcoming binary event in {delta}d)_")
                upcoming_binary = True
            else:
                parts.append(f"**{e_date[:10]}** _(in {delta}d)_")
        except ValueError:
            parts.append(f"**{e_date}**")
    eps_est = cal.get("eps_estimate")
    if eps_est is not None:
        parts.append(f"Est. EPS **{_fmt_signed_usd(eps_est)}**")
    rev_est = cal.get("revenue_estimate")
    if rev_est is not None:
        ccy = cal.get("currency") or "USD"
        ccy_suffix = "" if ccy == "USD" else f" {ccy}"
        parts.append(f"Est. Rev **{_fmt_usd_short(rev_est)}**{ccy_suffix}")
    if not parts:
        return "", False
    return " · ".join(parts) + " _(Tauric)_", upcoming_binary


def resolve_earnings_event(
    tauric_calendar: dict[str, Any] | None,
    positioning: dict[str, str],
    ref_date: dt.date,
) -> dict[str, Any]:
    """Resolve canonical US-Eastern earnings countdown, binary flag & source (never discarded)."""
    if tauric_calendar:
        lbl, is_bin = format_tauric_calendar_label(tauric_calendar, ref_date)
        days_to: int | None = None
        e_date = (tauric_calendar.get("earnings_date") or "")[:10]
        if e_date:
            try:
                days_to = (dt.date.fromisoformat(e_date) - ref_date).days
            except ValueError:
                days_to = None
        if lbl:
            return {
                "label": lbl,
                "upcoming_binary": is_bin,
                "days_to_earnings": days_to,
                "date": e_date,
                "source": "tauric",
            }
    raw_ea = positioning.get("Earnings")
    if raw_ea:
        lbl, is_bin = format_earnings_label(raw_ea, ref_date)
        days_to = None
        m = re.match(r"([A-Za-z]{3})\s+(\d{1,2})", raw_ea.strip())
        if m:
            mon_map = {
                "JAN": 1, "FEB": 2, "MAR": 3, "APR": 4, "MAY": 5, "JUN": 6,
                "JUL": 7, "AUG": 8, "SEP": 9, "OCT": 10, "NOV": 11, "DEC": 12,
            }
            mon = mon_map.get(m.group(1).upper())
            if mon:
                cands = []
                for yr in (ref_date.year - 1, ref_date.year, ref_date.year + 1):
                    try:
                        cands.append(dt.date(yr, mon, int(m.group(2))))
                    except ValueError:
                        pass
                if cands:
                    best = min(cands, key=lambda d: abs((d - ref_date).days))
                    days_to = (best - ref_date).days
        return {
            "label": lbl,
            "upcoming_binary": is_bin,
            "days_to_earnings": days_to,
            "date": raw_ea.strip(),
            "source": "finviz",
        }
    return {"label": "", "upcoming_binary": False, "days_to_earnings": None, "date": "", "source": ""}


def compute_ohlcv_analytics(bars: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute true close-to-close RMS RV, overnight gap share, exact DMAs, ATR(14), and trailing returns.

    Normative spec: docs/specs/stock/execution-vol-options.md §2.
    """
    core = compute_ohlcv_core(coerce_ohlcv_bars(bars), rv_decimals=1)
    if not core:
        return {}

    cleaned = core["cleaned"]
    closes = core["closes"]
    rv_5d = core["rv_5d"]
    rv_10d = core["rv_10d"]
    rv_21d = core["rv_21d"]
    rv_63d = core["rv_63d"]
    gap_vol_ratio = core["gap_vol_ratio"]

    true_ranges: list[float] = []
    for i in range(1, len(cleaned)):
        _, _c1, _o1, h1, lo1, _ = cleaned[i]
        c0 = cleaned[i - 1][1]
        if h1 is not None and lo1 is not None and h1 >= lo1:
            true_ranges.append(max(h1 - lo1, abs(h1 - c0), abs(lo1 - c0)))

    dma20 = round(sum(closes[-20:]) / 20.0, 4) if len(closes) >= 20 else None
    dma50 = round(sum(closes[-50:]) / 50.0, 4) if len(closes) >= 50 else None
    dma200 = round(sum(closes[-200:]) / 200.0, 4) if len(closes) >= 200 else None
    atr_14 = round(sum(true_ranges[-14:]) / 14.0, 4) if len(true_ranges) >= 14 else None

    perf_1w = round(((closes[-1] / closes[-6]) - 1.0) * 100.0, 2) if len(closes) >= 6 else None
    perf_1m = round(((closes[-1] / closes[-22]) - 1.0) * 100.0, 2) if len(closes) >= 22 else None
    cur_year = cleaned[-1][0][:4]
    prev_yr_closes = [c for d, c, *_ in cleaned if d[:4] < cur_year]
    perf_ytd = round(((closes[-1] / prev_yr_closes[-1]) - 1.0) * 100.0, 2) if prev_yr_closes else None

    vols = [x[5] for x in cleaned if x[5] > 0]
    rel_vol_ohlcv: float | None = None
    avg_vol_20d: float | None = None
    if len(vols) >= 21:
        avg20 = sum(vols[-21:-1]) / 20.0
        if avg20 > 0:
            avg_vol_20d = round(avg20, 0)
            if cleaned[-1][5] > 0:
                rel_vol_ohlcv = round(cleaned[-1][5] / avg20, 2)

    return {
        "as_of": cleaned[-1][0],
        "bars": len(cleaned),
        "close": round(closes[-1], 4),
        "rv_5d": rv_5d,
        "rv_10d": rv_10d,
        "rv_21d": rv_21d,
        "rv_63d": rv_63d,
        "gap_vol_ratio": gap_vol_ratio,
        "dma20": dma20,
        "dma50": dma50,
        "dma200": dma200,
        "atr_14": atr_14,
        "perf_1w": perf_1w,
        "perf_1m": perf_1m,
        "perf_ytd": perf_ytd,
        "rel_vol": rel_vol_ohlcv,
        "avg_vol_20d": avg_vol_20d,
        "close_series": [(x[0], round(x[1], 4)) for x in cleaned],
    }


def parse_tauric_ohlcv_history(payload: Any) -> dict[str, Any]:
    """Validate and parse Tauric /v1/securities/{symbol}/history daily OHLCV payload."""
    if not isinstance(payload, dict):
        raise ValueError("Tauric OHLCV payload not a dict")
    bars = payload.get("data") or payload.get("bars") or payload.get("prices")
    if not isinstance(bars, list) or len(bars) < 2:
        raise ValueError("Tauric OHLCV payload missing bar array")
    analytics = compute_ohlcv_analytics(bars)
    if not analytics:
        raise ValueError("Tauric OHLCV bars produced no analytics")
    analytics["price_basis"] = _clean_text(payload.get("price_basis"))
    analytics["source"] = "Tauric"
    return analytics


def parse_yahoo_chart_ohlcv(payload: Any) -> dict[str, Any]:
    """Parse Yahoo Finance v8 chart JSON into the same schema as compute_ohlcv_analytics ($0 fallback)."""
    if not isinstance(payload, dict):
        raise ValueError("Yahoo chart payload not a dict")
    results = (payload.get("chart") or {}).get("result") or []
    if not results or not isinstance(results[0], dict):
        raise ValueError("Yahoo chart missing result array")
    r0 = results[0]
    ts_list = r0.get("timestamp") or []
    ind = r0.get("indicators") or {}
    q0 = ((ind.get("quote") or [{}])[0]) if isinstance(ind.get("quote"), list) else {}
    adj0 = ((ind.get("adjclose") or [{}])[0]) if isinstance(ind.get("adjclose"), list) else {}
    opens = q0.get("open") or []
    highs = q0.get("high") or []
    lows = q0.get("low") or []
    closes = q0.get("close") or []
    adjcloses = adj0.get("adjclose") or []
    vols = q0.get("volume") or []
    bars: list[dict[str, Any]] = []
    for i, ts in enumerate(ts_list):
        if ts is None:
            continue
        c_val = adjcloses[i] if (i < len(adjcloses) and adjcloses[i] is not None) else (closes[i] if i < len(closes) else None)
        if c_val is None or c_val <= 0:
            continue
        d_iso = dt.datetime.fromtimestamp(int(ts), tz=dt.timezone.utc).date().isoformat()
        # Scale OHLC by adjclose/close ratio when splits/dividends occurred
        raw_c = closes[i] if (i < len(closes) and closes[i] is not None and closes[i] > 0) else c_val
        ratio = float(c_val) / float(raw_c) if raw_c else 1.0
        o_val = (float(opens[i]) * ratio) if (i < len(opens) and opens[i] is not None) else None
        h_val = (float(highs[i]) * ratio) if (i < len(highs) and highs[i] is not None) else None
        l_val = (float(lows[i]) * ratio) if (i < len(lows) and lows[i] is not None) else None
        v_val = int(vols[i]) if (i < len(vols) and vols[i] is not None) else 0
        bars.append({"date": d_iso, "open": o_val, "high": h_val, "low": l_val, "close": float(c_val), "volume": v_val})
    analytics = compute_ohlcv_analytics(bars)
    if not analytics:
        raise ValueError("Yahoo chart bars produced no analytics")
    analytics["price_basis"] = "split_dividend_adjusted"
    analytics["source"] = "YahooChart"
    return analytics


_DAILY_CACHE_LOCK = threading.Lock()


def _read_daily_cache(cache_key: str, ref_date: dt.date | None) -> Any | None:
    if ref_date is None:
        return None
    cache_path = Path(f"/tmp/dmm_stock_cache_{ref_date.isoformat()}.json")
    with _DAILY_CACHE_LOCK:
        if not cache_path.exists():
            return None
        try:
            blob = json.loads(cache_path.read_text(encoding="utf-8"))
            return blob.get(cache_key) if isinstance(blob, dict) else None
        except Exception:
            return None


def _write_daily_cache(cache_key: str, value: Any, ref_date: dt.date | None) -> None:
    if ref_date is None:
        return
    cache_path = Path(f"/tmp/dmm_stock_cache_{ref_date.isoformat()}.json")
    tmp_path = cache_path.with_name(f".{cache_path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    with _DAILY_CACHE_LOCK:
        try:
            blob: dict[str, Any] = {}
            if cache_path.exists():
                raw = json.loads(cache_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    blob = raw
            blob[cache_key] = value
            tmp_path.write_text(json.dumps(blob), encoding="utf-8")
            os.replace(tmp_path, cache_path)
        except Exception:
            try:
                if tmp_path.exists():
                    tmp_path.unlink()
            except Exception:
                pass


YAHOO_BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def fetch_yahoo_chart_ohlcv(symbol: str, *, range_str: str = "1y") -> dict[str, Any] | None:
    """Fetch $0 daily split-adjusted OHLCV via Yahoo Finance chart JSON (fallback when Tauric unset/unavailable)."""
    sym = urllib.parse.quote(symbol.strip().upper())
    rng = urllib.parse.quote(range_str)
    last_exc: Exception | None = None
    for host in ("query1.finance.yahoo.com", "query2.finance.yahoo.com"):
        url = f"https://{host}/v8/finance/chart/{sym}?range={rng}&interval=1d"
        try:
            raw = http_get(url, timeout=12, user_agent=YAHOO_BROWSER_UA)
            return parse_yahoo_chart_ohlcv(json.loads(raw.decode("utf-8")))
        except Exception as exc:
            last_exc = exc
    if last_exc is not None:
        raise last_exc
    return None


def fetch_tauric_ohlcv(
    ticker: str,
    api_key: str,
    *,
    limit: int = 260,
    allow_yahoo_fallback: bool = True,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Fetch 260D split/dividend-adjusted daily OHLCV bars from Tauric API (with optional $0 Yahoo chart fallback)."""
    tauric_err: tuple[str, bool] | None = None
    if api_key:
        try:
            res = fetch_tauric_ohlcv_series(
                ticker,
                api_key,
                limit=limit,
                parse_fn=parse_tauric_ohlcv_history,
                tauric_get=tauric_http_get,
            )
            if feed_states is not None:
                rv_s = f" · C2C 21D RV {res['rv_21d']:.1f}%" if res.get("rv_21d") is not None else ""
                feed_states["tauric_ohlcv"] = make_feed_state(
                    "Tauric (`Daily OHLCV 260D`)",
                    "ok",
                    as_of=res.get("as_of") or "live",
                    detail=f"{res.get('bars', 0)} bars{rv_s}",
                )
            return res
        except (httpx.HTTPStatusError, urllib.error.HTTPError) as exc:
            tauric_err = _parse_tauric_http_error(exc)
            print(f"[warn] Tauric OHLCV unavailable for {ticker}: {tauric_err[0]}", file=sys.stderr)
        except Exception as exc:
            tauric_err = _classify_fetch_error(exc)
            print(f"[warn] Tauric OHLCV unavailable for {ticker}: {exc}", file=sys.stderr)

    # Zero-key / fallback path: Yahoo Chart JSON (free, zero API key; degrades cleanly if 429 on shared CI IPs)
    if allow_yahoo_fallback:
        try:
            yres = fetch_yahoo_chart_ohlcv(ticker, range_str="1y")
            if yres:
                if feed_states is not None:
                    rv_s = f" · C2C 21D RV {yres['rv_21d']:.1f}%" if yres.get("rv_21d") is not None else ""
                    fb_s = f" · fallback after Tauric {tauric_err[0]}" if tauric_err else ""
                    feed_states["tauric_ohlcv"] = make_feed_state(
                        "Daily OHLCV (`Yahoo Chart $0`)",
                        "ok",
                        as_of=yres.get("as_of") or "live",
                        detail=f"{yres.get('bars', 0)} bars{rv_s}{fb_s}",
                    )
                return yres
        except Exception as exc:
            if not api_key and feed_states is not None:
                yr, yret = _classify_fetch_error(exc)
                feed_states["tauric_ohlcv"] = make_feed_state(
                    "Tauric / Yahoo (`Daily OHLCV 260D`)",
                    "unavailable",
                    reason=f"not_configured (TAURIC_API_KEY unset); yahoo_fallback: {yr}",
                    retryable=yret,
                )
                return None

    if feed_states is not None:
        if not api_key:
            feed_states["tauric_ohlcv"] = make_feed_state(
                "Tauric (`Daily OHLCV 260D`)",
                "unavailable",
                reason="not_configured (TAURIC_API_KEY unset)",
                retryable=False,
            )
        elif tauric_err:
            feed_states["tauric_ohlcv"] = make_feed_state(
                "Tauric (`Daily OHLCV 260D`)",
                "unavailable",
                reason=tauric_err[0],
                retryable=tauric_err[1],
            )
    return None


def fetch_benchmark_ohlcv_series(
    symbols: tuple[str, ...] | list[str],
    api_key: str = "",
    *,
    ref_date: dt.date | None = None,
    limit: int = TAURIC_DEFAULT_OHLCV_LIMIT,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, list[tuple[str, float]]]:
    """Fetch daily close series for factor-beta benchmarks (SPY + primary theme ETF), cached per day in /tmp."""
    uniq = []
    for s in symbols:
        su = str(s or "").strip().upper()
        if su and su not in uniq:
            uniq.append(su)
    out: dict[str, list[tuple[str, float]]] = {}
    errors: list[tuple[str, bool]] = []
    for sym in uniq:
        cache_key = f"bench_ohlcv_{sym}"
        cached = _read_daily_cache(cache_key, ref_date)
        if isinstance(cached, list) and len(cached) >= 20:
            out[sym] = [(str(x[0]), float(x[1])) for x in cached if isinstance(x, list) and len(x) == 2]
            continue
        series: list[tuple[str, float]] = []
        if api_key:
            try:
                parsed = fetch_tauric_ohlcv_series(
                    sym,
                    api_key,
                    limit=limit,
                    parse_fn=parse_tauric_ohlcv_history,
                    tauric_get=tauric_http_get,
                )
                series = parsed.get("close_series") or []
            except Exception as exc:
                errors.append(_classify_fetch_error(exc))
        if not series:
            try:
                yres = fetch_yahoo_chart_ohlcv(sym, range_str="6mo")
                series = (yres or {}).get("close_series") or []
            except Exception as exc:
                errors.append(_classify_fetch_error(exc))
        if len(series) >= 20:
            out[sym] = series
            _write_daily_cache(cache_key, [[d, c] for d, c in series], ref_date)

    if feed_states is not None and uniq:
        if out:
            as_of = max((s[-1][0] for s in out.values() if s), default="")
            status = "ok" if len(out) == len(uniq) else "degraded"
            feed_states["factor_benchmarks"] = make_feed_state(
                "Factor Benchmarks (`OLS Beta/R²`)",
                status,
                as_of=as_of,
                reason="" if status == "ok" else "partial_benchmark_history",
                retryable=status != "ok",
                detail=", ".join(sorted(out.keys())),
            )
        else:
            feed_states["factor_benchmarks"] = make_feed_state(
                "Factor Benchmarks (`OLS Beta/R²`)",
                "unavailable",
                reason=errors[0][0] if errors else "no_benchmark_history",
                retryable=any(rt for _, rt in errors) if errors else True,
            )
    return out


def _ols_beta_regression(
    stock_series: list[tuple[str, float]],
    bench_series: list[tuple[str, float]],
    *,
    window: int = 60,
) -> dict[str, Any] | None:
    """Compute trailing 60D OLS beta, R^2, residual vol & 1D/5D idiosyncratic alpha z-scores."""
    if not stock_series or not bench_series:
        return None
    s_map = {d: c for d, c in stock_series if c > 0}
    b_map = {d: c for d, c in bench_series if c > 0}
    common = sorted(set(s_map.keys()) & set(b_map.keys()))
    if len(common) < 21:
        return None
    # Keep at most window + 1 dates -> window daily return pairs
    common = common[-(window + 1) :]
    rs: list[float] = []
    rb: list[float] = []
    for i in range(1, len(common)):
        d0, d1 = common[i - 1], common[i]
        rs.append((s_map[d1] / s_map[d0]) - 1.0)
        rb.append((b_map[d1] / b_map[d0]) - 1.0)
    n = len(rs)
    if n < 20:
        return None
    ms_r = sum(rs) / n
    mb_r = sum(rb) / n
    var_b = sum((x - mb_r) ** 2 for x in rb)
    var_s = sum((y - ms_r) ** 2 for y in rs)
    if var_b <= 1e-12:
        return None
    cov = sum((rb[i] - mb_r) * (rs[i] - ms_r) for i in range(n))
    beta = cov / var_b
    alpha = ms_r - beta * mb_r
    r2 = (cov * cov) / (var_b * var_s) if var_s > 1e-12 else 0.0
    r2 = max(0.0, min(1.0, r2))
    resids = [rs[i] - (alpha + beta * rb[i]) for i in range(n)]
    sse = sum(e * e for e in resids)
    sigma_idio = math.sqrt(sse / max(1, n - 2))
    idio_1d_pct = round(resids[-1] * 100.0, 2)
    idio_z_1d = round(resids[-1] / sigma_idio, 2) if sigma_idio > 1e-9 else None
    idio_5d_sum = sum(resids[-5:]) if len(resids) >= 5 else None
    idio_5d_pct = round(idio_5d_sum * 100.0, 2) if idio_5d_sum is not None else None
    idio_z_5d = (
        round(idio_5d_sum / (sigma_idio * math.sqrt(5.0)), 2)
        if (idio_5d_sum is not None and sigma_idio > 1e-9)
        else None
    )
    max_hedge_per_100 = 150
    hedge_raw = round(beta * 100.0) if (r2 >= 0.25 and beta > 0) else None
    hedge_capped = bool(hedge_raw is not None and hedge_raw > max_hedge_per_100)
    hedge_per_100 = min(max_hedge_per_100, hedge_raw) if hedge_raw is not None else None
    return {
        "n_obs": n,
        "as_of": common[-1],
        "beta": round(beta, 2),
        "r2": round(r2, 2),
        "r2_pct": round(r2 * 100.0, 0),
        "idio_vol_ann_pct": round(sigma_idio * math.sqrt(252.0) * 100.0, 1),
        "idio_1d_pct": idio_1d_pct,
        "idio_z_1d": idio_z_1d,
        "idio_5d_pct": idio_5d_pct,
        "idio_z_5d": idio_z_5d,
        "hedge_per_100": hedge_per_100,
        "hedge_per_100_raw": hedge_raw,
        "hedge_capped": hedge_capped,
    }


def compute_factor_beta_alpha(
    stock_ohlcv: dict[str, Any] | None,
    benchmark_ohlcv: dict[str, list[tuple[str, float]]] | None,
    profile: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Decompose single-stock risk into SPY & primary AI-DC/Power theme factor beta, R^2, idio z-score & hedge ratio.

    Normative spec: docs/specs/stock/execution-vol-options.md §3.5.
    """
    if not isinstance(stock_ohlcv, dict) or not stock_ohlcv.get("close_series") or not benchmark_ohlcv:
        return {}
    s_series = stock_ohlcv["close_series"]
    prof = profile or DEFAULT_TICKER_PROFILE
    theme_bm = str(prof.get("factor_benchmark") or "QQQ").strip().upper()
    out: dict[str, Any] = {"theme_etf": theme_bm}
    if "SPY" in benchmark_ohlcv:
        spy_reg = _ols_beta_regression(s_series, benchmark_ohlcv["SPY"])
        if spy_reg:
            out["spy"] = spy_reg
    if theme_bm in benchmark_ohlcv:
        th_reg = _ols_beta_regression(s_series, benchmark_ohlcv[theme_bm])
        if th_reg:
            out["theme"] = th_reg
    # Select primary regression for idiosyncratic shock attribution (prefer theme ETF if R^2 >= SPY R^2 - 0.05)
    primary = out.get("theme") or out.get("spy")
    if out.get("theme") and out.get("spy"):
        if out["spy"]["r2"] > out["theme"]["r2"] + 0.10:
            primary = out["spy"]
            out["primary_etf"] = "SPY"
        else:
            out["primary_etf"] = theme_bm
    elif out.get("theme"):
        out["primary_etf"] = theme_bm
    elif out.get("spy"):
        out["primary_etf"] = "SPY"
    if primary:
        out["primary"] = primary
    return out


def fetch_natgas_fuel_context(
    api_key: str = "",
    *,
    benchmark_etfs: dict[str, dict[str, str]] | None = None,
    ref_date: dt.date | None = None,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Fetch Henry Hub Natural Gas futures (Tauric continuous NG, cached/day) + UNG ETF proxy for ai_power_grid fuel economics."""
    out: dict[str, Any] = {}
    cached = _read_daily_cache("natgas_ng", ref_date) if api_key else None
    if isinstance(cached, dict) and cached.get("ng_price") is not None:
        out.update(cached)
    elif api_key:
        try:
            q = json.loads(tauric_http_get("/v1/futures/NG/continuous/quote", api_key).decode("utf-8"))
            px = _parse_float(q.get("price"))
            prev_obj = q.get("previous_close") if isinstance(q.get("previous_close"), dict) else {}
            prev_c = _parse_float(prev_obj.get("value"))
            chg_1d = round(((px / prev_c) - 1.0) * 100.0, 2) if (px and prev_c and prev_c > 0) else _parse_float(q.get("change_pct"))
            chg_1m: float | None = None
            try:
                hist = json.loads(tauric_http_get("/v1/futures/NG/continuous/history?limit=25", api_key).decode("utf-8"))
                hrows = [r for r in (hist.get("data") or []) if isinstance(r, dict) and _parse_float(r.get("close"))]
                hrows.sort(key=lambda r: str(r.get("date") or ""))
                if len(hrows) >= 15 and px:
                    c_old = _parse_float(hrows[0].get("close"))
                    if c_old and c_old > 0:
                        chg_1m = round(((px / c_old) - 1.0) * 100.0, 2)
            except Exception:
                pass
            if px is not None:
                ng_blob = {
                    "ng_price": round(px, 3),
                    "ng_contract": _clean_text(q.get("contract")),
                    "ng_chg_1d_pct": chg_1d,
                    "ng_chg_1m_pct": chg_1m,
                    "as_of": _clean_text(q.get("price_time"))[:10] or _clean_text(prev_obj.get("date")),
                }
                out.update(ng_blob)
                _write_daily_cache("natgas_ng", ng_blob, ref_date)
        except Exception as exc:
            print(f"[warn] Tauric Henry Hub NG quote unavailable: {exc}", file=sys.stderr)

    # Always attach $0 UNG proxy if available in benchmark_etfs or fetchable
    ung = (benchmark_etfs or {}).get("UNG")
    if not ung:
        try:
            ung_map = fetch_benchmark_etfs(("UNG",), ref_date=ref_date)
            ung = ung_map.get("UNG")
        except Exception:
            ung = None
    if isinstance(ung, dict) and ung:
        out["ung_price"] = ung.get("Price")
        out["ung_1w"] = ung.get("Perf Week")
        out["ung_1m"] = ung.get("Perf Month")
        out["ung_ytd"] = ung.get("Perf YTD")

    if feed_states is not None:
        if out.get("ng_price") is not None:
            m_bit = f" ({out['ng_chg_1m_pct']:+.1f}% 1M)" if out.get("ng_chg_1m_pct") is not None else ""
            feed_states["energy_fuel"] = make_feed_state(
                "Fuel Input (`Henry Hub NG / UNG`)",
                "ok",
                as_of=out.get("as_of") or "live",
                detail=f"NG ${out['ng_price']:.2f}/MMBtu{m_bit}",
            )
        elif out.get("ung_price"):
            feed_states["energy_fuel"] = make_feed_state(
                "Fuel Input (`UNG $0 Proxy`)",
                "ok",
                as_of="session",
                detail=f"UNG ${out['ung_price']} ({out.get('ung_1m', '—')} 1M)",
            )
        else:
            feed_states["energy_fuel"] = make_feed_state(
                "Fuel Input (`Henry Hub NG / UNG`)",
                "unavailable",
                reason="no_energy_data",
                retryable=True,
            )
    return out or None


def compute_execution_metrics(
    price: float | None,
    pos: dict[str, str],
    options_flow: dict[str, str],
    *,
    tauric_ohlcv: dict[str, Any] | None = None,
    tauric_options: dict[str, Any] | None = None,
    earnings_info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute exact 20/50/200-DMA triggers & cliffs, C2C/Parkinson 1M RV vs 30d IV (VRP),
    1-sigma weekly move, ATR stop framing, target upside & thin-tape liquidity guard.

    Normative spec: docs/specs/stock/execution-vol-options.md §3.
    """
    out: dict[str, Any] = {}
    finviz_px = _parse_float(pos.get("Price", ""))
    ohlcv_px = tauric_ohlcv.get("close") if isinstance(tauric_ohlcv, dict) else None
    px = price if (price and price > 0) else (finviz_px if (finviz_px and finviz_px > 0) else ohlcv_px)
    if not px or px <= 0:
        return out
    out["price"] = px

    # INV-EX-1 / INV-EX-2: Prefer exact OHLCV DMAs; when inverting Finviz SMA%, use Finviz Price (not Finnhub live price)
    inv_ref_px = finviz_px if (finviz_px and finviz_px > 0) else px
    for sma_key, key_out in (("SMA20", "dma20"), ("SMA50", "dma50"), ("SMA200", "dma200")):
        ohlcv_dma = tauric_ohlcv.get(key_out) if isinstance(tauric_ohlcv, dict) else None
        if ohlcv_dma is not None and ohlcv_dma > 0:
            out[key_out] = float(ohlcv_dma)
            out["dma_source"] = "OHLCV"
        else:
            pct = _parse_float(pos.get(sma_key, ""))
            if pct is not None and (1.0 + pct / 100.0) > 0:
                out[key_out] = inv_ref_px / (1.0 + pct / 100.0)
                out.setdefault("dma_source", "Finviz")

    # Consistent distance from live spot_px to each DMA + Trigger-Cliff (±2.0% of 50D/200D)
    cliffs_support: list[str] = []
    cliffs_breach: list[str] = []
    for lbl, key_dma, key_dist in (
        ("20D", "dma20", "dist_dma20_pct"),
        ("50D", "dma50", "dist_dma50_pct"),
        ("200D", "dma200", "dist_dma200_pct"),
    ):
        dma_val = out.get(key_dma)
        if dma_val and dma_val > 0:
            dist = round(((px / dma_val) - 1.0) * 100.0, 2)
            out[key_dist] = dist
            if lbl in ("50D", "200D"):
                if 0.0 <= dist <= 2.0:
                    cliffs_support.append(f"{lbl} (+{dist:.1f}%)")
                elif -2.0 <= dist < 0.0:
                    cliffs_breach.append(f"{lbl} ({dist:.1f}%)")
    out["cliff_support"] = cliffs_support
    out["cliff_breach"] = cliffs_breach
    out["has_trigger_cliff"] = bool(cliffs_support or cliffs_breach)

    # Realized Volatility: prefer true Close-to-Close 21D RMS RV from OHLCV, else Finviz Parkinson range fallback
    if isinstance(tauric_ohlcv, dict) and tauric_ohlcv.get("rv_21d") is not None:
        out["rv_1m"] = round(float(tauric_ohlcv["rv_21d"]), 1)
        out["rv_source"] = "C2C 21D"
        if tauric_ohlcv.get("rv_5d") is not None:
            out["rv_1w"] = round(float(tauric_ohlcv["rv_5d"]), 1)
        if tauric_ohlcv.get("gap_vol_ratio") is not None:
            out["gap_vol_ratio"] = float(tauric_ohlcv["gap_vol_ratio"])
    else:
        # Finviz Volatility is "weekly_range% monthly_range%" -> Parkinson range-to-RV proxy
        vol_parts = (pos.get("Volatility") or "").split()
        if len(vol_parts) >= 2:
            v_m = _parse_float(vol_parts[1])
            if v_m is not None:
                out["rv_1m"] = round(v_m * 0.60 * math.sqrt(252), 1)
                out["rv_source"] = "Parkinson est."
            v_w = _parse_float(vol_parts[0])
            if v_w is not None:
                out["rv_1w"] = round(v_w * 0.60 * math.sqrt(252), 1)
        elif len(vol_parts) == 1:
            v_w = _parse_float(vol_parts[0])
            if v_w is not None:
                out["rv_1m"] = round(v_w * 0.60 * math.sqrt(252), 1)
                out["rv_source"] = "Parkinson est."

    # 30D IV: prefer fresh OptionCharts 30d IV; fall back to Tauric ATM IV if OptionCharts missing or stale (>5d)
    oc_stale = options_flow.get("opt_stale") == "true"
    iv_30d = None if oc_stale else _parse_float(options_flow.get("iv_30d", ""))
    iv_src = "OptionCharts" if iv_30d is not None else ""
    if iv_30d is None and isinstance(tauric_options, dict):
        t_iv = tauric_options.get("next_atm_iv_pct") or tauric_options.get("front_atm_iv_pct")
        if t_iv is not None and t_iv > 0:
            iv_30d = round(float(t_iv), 1)
            iv_src = "Tauric ATM"
    if iv_30d is None:
        iv_30d = _parse_float(options_flow.get("iv_30d", ""))
        if iv_30d is not None:
            iv_src = "OptionCharts (stale)"

    if iv_30d is not None:
        out["iv_30d"] = iv_30d
        out["iv_source"] = iv_src
    out["iv_stale"] = (iv_src == "OptionCharts (stale)")
    if iv_30d is not None and out.get("rv_1m") is not None:
        vrp = round(iv_30d - out["rv_1m"], 1)
        out["vrp"] = vrp
        out["iv_read"] = (
            "Options cheap vs RV"
            if vrp <= -5.0
            else ("Options rich vs RV" if vrp >= 10.0 else "Fairly priced vs RV")
        )

    rv_1m_val = out.get("rv_1m")
    eff_vol_cands = [v for v in (iv_30d, rv_1m_val) if v is not None and v > 0]
    eff_vol = max(eff_vol_cands) if eff_vol_cands else None
    if eff_vol is not None and eff_vol > 0:
        wk_pct = eff_vol / math.sqrt(52.0)
        out["wk_move_pct"] = round(wk_pct, 1)
        out["wk_move_usd"] = round(px * (wk_pct / 100.0), 2)
        out["wk_move_basis"] = "RV" if (rv_1m_val is not None and eff_vol == rv_1m_val and (iv_30d is None or rv_1m_val > iv_30d)) else "IV"

    out["earnings_inside_window"] = bool(earnings_info and earnings_info.get("upcoming_binary"))

    tgt = _parse_float(pos.get("Target Price", ""))
    if tgt is not None and tgt > 0:
        out["target_upside_pct"] = round(((tgt / px) - 1.0) * 100.0, 1)

    atr = _parse_float(pos.get("ATR (14)", ""))
    if atr is None and isinstance(tauric_ohlcv, dict) and tauric_ohlcv.get("atr_14") is not None:
        atr = float(tauric_ohlcv["atr_14"])
    if atr is not None and atr > 0:
        out["atr_14"] = round(atr, 2)
        if out.get("dma50"):
            out["dist_dma50_atr"] = round((px - out["dma50"]) / atr, 1)
        if out.get("dma200"):
            out["dist_dma200_atr"] = round((px - out["dma200"]) / atr, 1)

    rel_vol = _parse_float(pos.get("Rel Volume", ""))
    if rel_vol is None and isinstance(tauric_ohlcv, dict) and tauric_ohlcv.get("rel_vol") is not None:
        rel_vol = float(tauric_ohlcv["rel_vol"])
    avg_vol = _parse_human_number(pos.get("Avg Volume"))
    if avg_vol is None and isinstance(tauric_ohlcv, dict) and tauric_ohlcv.get("avg_vol_20d") is not None:
        avg_vol = float(tauric_ohlcv["avg_vol_20d"])
    if rel_vol is not None:
        out["rel_vol"] = rel_vol
        out["low_rel_vol"] = rel_vol < 0.65
        est_dv: float | None = None
        if avg_vol is not None and avg_vol > 0 and rel_vol > 0:
            est_dv = px * avg_vol * rel_vol
            out["est_dollar_vol"] = round(est_dv, 0)
        if rel_vol < 0.65:
            if est_dv is not None and est_dv >= 1e9:
                out["tape_regime"] = "light_session_megacap"
                out["thin_tape"] = False
            elif est_dv is not None and est_dv >= 250e6:
                out["tape_regime"] = "light_tape"
                out["thin_tape"] = False
            else:
                out["tape_regime"] = "thin_tape"
                out["thin_tape"] = True
        else:
            out["tape_regime"] = "normal"
            out["thin_tape"] = False
    else:
        out["low_rel_vol"] = False
        out["tape_regime"] = "normal"
        out["thin_tape"] = False
    return out


ETF_SELF_WEIGHT_NOTES: dict[tuple[str, str], str] = {
    ("NVDA", "SMH"): "~20% self-weight",
    ("AVGO", "SMH"): "~10% self-weight",
}


def recommend_stock_trade_expression(
    scorecard: dict[str, Any],
    exec_m: dict[str, Any],
    options_flow: dict[str, str],
    tauric_options: dict[str, Any] | None = None,
    factor_beta: dict[str, Any] | None = None,
    positioning: dict[str, str] | None = None,
    *,
    ticker: str | None = None,
) -> str:
    """Deterministic PM trade & options/hedge expression based on sizing directive, VRP, skew, liquidity & factor R^2.

    Normative spec: docs/specs/stock/execution-vol-options.md §6.
    """
    directive = scorecard.get("sizing_directive") or ""
    setup_trend = scorecard.get("setup_trend") or ""
    iv30 = exec_m.get("iv_30d")
    vrp = exec_m.get("vrp")
    iv_stale = bool(exec_m.get("iv_stale"))
    iv_rank = _parse_float(options_flow.get("iv_rank", ""))
    opt_illiquid = options_flow.get("opt_illiquid") == "true"
    opt_unverified = options_flow.get("opt_unverified") == "true"
    t_opt = tauric_options or {}
    ba_pct = t_opt.get("exec_atm_ba_pct") if t_opt.get("exec_atm_ba_pct") is not None else t_opt.get("front_atm_ba_pct")
    skew = t_opt.get("skew_25d_pts")
    si = _parse_float((positioning or {}).get("Short Float", ""))
    binary = bool(exec_m.get("earnings_inside_window"))

    # Pair-hedge snippet if factor R^2 >= 0.25 (capped at 1.50x notional)
    hedge_bit = ""
    if isinstance(factor_beta, dict) and factor_beta.get("primary"):
        p = factor_beta["primary"]
        p_etf = factor_beta.get("primary_etf") or "SPY"
        if p.get("hedge_per_100") is not None:
            raw_h = p.get("hedge_per_100_raw")
            cap_h = min(150, int(p["hedge_per_100"]))
            is_capped = bool(p.get("hedge_capped") or (raw_h is not None and raw_h > 150) or p["hedge_per_100"] > 150)
            cap_tag = ", capped 1.5x" if is_capped else ""
            sw_note = ETF_SELF_WEIGHT_NOTES.get(((ticker or "").strip().upper(), str(p_etf).strip().upper()), "")
            sw_tag = f", {sw_note}" if sw_note else ""
            hedge_bit = f" · Pair hedge: ~${cap_h} `{p_etf}` per $100 notional (β={p['beta']:.2f}, R²={p['r2_pct']:.0f}%{cap_tag}{sw_tag})"

    # Liquidity / unverified options veto on multi-leg options execution
    if opt_illiquid or (ba_pct is not None and ba_pct >= 12.0):
        why = f"wide ATM spread {ba_pct:.0f}%" if (ba_pct is not None and ba_pct >= 12.0) else "thin options tape <1k"
        return f"Cash delta only ({why} — avoid multi-leg options slippage){hedge_bit}"
    if (opt_unverified or iv_stale) and ba_pct is None:
        why = "options liquidity unverified" if opt_unverified else "stale options IV (>5d)"
        return f"Cash delta only ({why} — verify live chain before options execution){hedge_bit}"

    if "NO NEW ADDS" in directive:
        if vrp is not None and vrp <= -5.0 and (iv_rank is None or iv_rank <= 30.0) and (iv30 is None or iv30 < 100.0):
            return f"No new cash adds; if holding core, protective puts / put spreads are cheap (VRP {vrp:+.1f}%){hedge_bit}"
        if vrp is not None and vrp <= -5.0 and (iv30 is not None and iv30 >= 100.0):
            return f"No new cash adds; extreme vol ({iv30:.0f}% IV) — use defined-risk put spreads if hedging core, avoid naked high-IV options{hedge_bit}"
        if vrp is not None and vrp >= 10.0:
            return f"No new cash adds; collar existing longs or overwrite OTM calls into rich vol (VRP {vrp:+.1f}%){hedge_bit}"
        return f"No new cash adds; hold reduced/hedged exposure until macro/trend veto clears{hedge_bit}"

    is_defensive = ("QUARTER WEIGHT" in directive) or ("DOWNTREND" in setup_trend) or ("COUNTER-TREND" in setup_trend)
    if is_defensive:
        if iv30 is not None and iv30 >= 100.0:
            return f"Defensive posture ({setup_trend or directive}) + extreme vol ({iv30:.0f}% IV) — reduced cash delta or defined-risk put spreads/collars only; no speculative calls{hedge_bit}"
        if vrp is not None and vrp >= 10.0:
            return f"Defensive posture — collar longs or overwrite OTM calls into rich vol (VRP {vrp:+.1f}%); no breakout calls{hedge_bit}"
        return f"Defensive posture — reduced cash delta, protective put spreads or collar; avoid naked call-spread chasing against trend{hedge_bit}"

    if binary:
        return f"Binary earnings (<14d) — defined-risk vertical spreads only; avoid naked short vol or oversized cash delta{hedge_bit}"

    if si is not None and si >= 25.0 and skew is not None and skew <= -3.0:
        return f"Upside call-skew bid ({skew:+.1f} pts) + {si:.0f}% SI — avoid naked short calls; use defined-risk call spreads{hedge_bit}"

    if vrp is not None and vrp <= -5.0 and (iv_rank is None or iv_rank <= 30.0) and (iv30 is None or iv30 < 100.0):
        return f"Options cheap vs RV (VRP {vrp:+.1f}%" + (f", IVR {iv_rank:.0f}" if iv_rank is not None else "") + f") — favor defined-risk call spreads / stock-replacement calls over cash sizing{hedge_bit}"

    if vrp is not None and vrp >= 10.0:
        return f"Vol rich vs RV (VRP {vrp:+.1f}%) — finance longs via call spreads or covered-call overwrites{hedge_bit}"

    if iv30 is not None and iv30 >= 100.0:
        return f"Extreme vol ({iv30:.0f}% IV) — vol-budget half-weight cash or capped vertical spreads; no unhedged leverage{hedge_bit}"

    return f"Balanced vol — execute scaled cash delta against DMA triggers{hedge_bit}"


FINVIZ_STOCK_PEER_COLUMNS = "1,6,8,10,11,13,23,30,38,39,42,43,44,47,65,66,144,146"
FINVIZ_LEGACY_STOCK_VIEWS = ("121", "161", "131", "141")
FINVIZ_ETF_VIEWS = ("141", "171")


def parse_52w_field(raw: str | None) -> tuple[float | None, str]:
    """Split Finviz compound 52W High/Low string (e.g. '299.86 -68.26%' or '73.52 29.45%') into (price, signed_pct_str)."""
    if not raw:
        return None, ""
    parts = raw.strip().split()
    px = _parse_float(parts[0]) if parts else None
    pct_str = ""
    if len(parts) >= 2:
        pct_val = _parse_float(parts[1])
        if pct_val is not None:
            sign = "+" if pct_val > 0 else ""
            pct_str = f"{sign}{pct_val:.2f}%"
    return px, pct_str


def parse_finviz_quote_html(html: str) -> dict[str, str]:
    """Parse Finviz quote.ashx snapshot table with table isolation and duplicate 'EPS next Y' disambiguation.

    Normative spec: docs/specs/stock/fundamentals-peers.md §2.
    """
    fields = [
        "Price",
        "Change",
        "Market Cap",
        "Enterprise Value",
        "Sales",
        "P/S",
        "P/B",
        "Forward P/E",
        "P/FCF",
        "Sales Q/Q",
        "EPS next Y",
        "Gross Margin",
        "Oper. Margin",
        "Profit Margin",
        "Current Ratio",
        "Quick Ratio",
        "Cash/sh",
        "Debt/Eq",
        "Shs Outstand",
        "Shs Float",
        "52W High",
        "52W Low",
        "SMA20",
        "SMA50",
        "SMA200",
        "Perf Week",
        "Perf Month",
        "Perf YTD",
        "Earnings",
        "Short Float",
        "Short Ratio",
        "Short Interest",
        "Inst Own",
        "Insider Own",
        "Target Price",
        "Rel Volume",
        "Avg Volume",
        "RSI (14)",
        "Beta",
        "ATR (14)",
        "Volatility",
    ]
    # Isolate all snapshot-table2 tables when present (Finviz renders 6 per-column snapshot tables)
    clean = _common_extract_finviz_snapshot_cells(html, table_class="snapshot-table2")

    wanted = set(fields) | {"Change %"}
    out: dict[str, str] = {}
    i = 0
    while i + 1 < len(clean):
        label = clean[i]
        val = clean[i + 1]
        if label in wanted:
            if val and val != "-":
                if label == "Change %":
                    out.setdefault("Change", val)
                elif label == "EPS next Y":
                    if "%" in val and "EPS next Y %" not in out:
                        out["EPS next Y %"] = val
                    elif "EPS next Y" not in out:
                        out["EPS next Y"] = val
                    elif "EPS next Y %" not in out:
                        out["EPS next Y %"] = val
                elif label not in out:
                    out[label] = val
            i += 2
        else:
            i += 1
    return out


def fetch_finviz_positioning(
    ticker: str,
    *,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, str]:
    """Fetch price, valuation, growth/margins, balance sheet, technicals, short interest, and ownership from Finviz."""
    url = f"https://finviz.com/quote.ashx?t={urllib.parse.quote(ticker)}"
    out: dict[str, str] = {}
    try:
        html = http_get(url, timeout=12).decode("utf-8", errors="replace")
        out = parse_finviz_quote_html(html)
        if feed_states is not None:
            if out:
                feed_states["finviz_positioning"] = make_feed_state(
                    "Finviz (`Valuation & Positioning`)",
                    "ok",
                    as_of="session",
                    detail=f"{len(out)} fields",
                )
            else:
                feed_states["finviz_positioning"] = make_feed_state(
                    "Finviz (`Valuation & Positioning`)",
                    "unavailable",
                    reason="empty_snapshot_table",
                    retryable=True,
                )
    except Exception as exc:
        reason, retryable = _classify_fetch_error(exc)
        print(f"[warn] Finviz positioning unavailable ({ticker}): {exc}", file=sys.stderr)
        if feed_states is not None:
            feed_states["finviz_positioning"] = make_feed_state(
                "Finviz (`Valuation & Positioning`)",
                "unavailable",
                reason=reason,
                retryable=retryable,
            )
    return out


def compute_fundamental_health(
    spot_px: float | None,
    positioning: dict[str, str],
    profile: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Audit share-count consistency (Up-C/multi-class guard) and sector-aware net-debt framing.

    Normative spec: docs/specs/stock/fundamentals-peers.md §3.
    """
    prof = profile or DEFAULT_TICKER_PROFILE
    sector_type = prof.get("sector_type", "general")
    px = spot_px if (spot_px and spot_px > 0) else _parse_float(positioning.get("Price", ""))
    cash_sh = _parse_human_number(positioning.get("Cash/sh"))
    shs_out = _parse_human_number(positioning.get("Shs Outstand"))
    mkt_cap = _parse_human_number(positioning.get("Market Cap"))
    ev_val = _parse_human_number(positioning.get("Enterprise Value"))

    implied_mkt_cap: float | None = None
    share_ratio: float | None = None
    multi_class_mismatch = False
    if px and px > 0 and shs_out and shs_out > 0 and mkt_cap and mkt_cap > 0:
        implied_mkt_cap = px * shs_out
        share_ratio = round(mkt_cap / implied_mkt_cap, 2)
        multi_class_mismatch = abs(share_ratio - 1.0) > 0.10

    est_cash: float | None = None
    if cash_sh is not None and shs_out is not None and not multi_class_mismatch:
        est_cash = cash_sh * shs_out

    net_debt: float | None = None
    if ev_val is not None and mkt_cap is not None:
        net_debt = ev_val - mkt_cap

    hi_px, hi_pct = parse_52w_field(positioning.get("52W High"))
    lo_px, lo_pct = parse_52w_field(positioning.get("52W Low"))
    range_52w_pos_pct: float | None = None
    if px and hi_px and lo_px and hi_px > lo_px:
        range_52w_pos_pct = round(max(0.0, min(100.0, ((px - lo_px) / (hi_px - lo_px)) * 100.0)), 1)

    return {
        "sector_type": sector_type,
        "implied_mkt_cap": implied_mkt_cap,
        "share_ratio": share_ratio,
        "multi_class_mismatch": multi_class_mismatch,
        "cash_sh": cash_sh,
        "est_cash": est_cash,
        "net_debt": net_debt,
        "is_financials": sector_type == "financials",
        "hi_52w_px": hi_px,
        "hi_52w_pct": hi_pct,
        "lo_52w_px": lo_px,
        "lo_52w_pct": lo_pct,
        "range_52w_pos_pct": range_52w_pos_pct,
    }


def _parse_finviz_screener_html(html: str, tickers: list[str]) -> dict[str, dict[str, str]]:
    """Parse Finviz screener.ashx HTML rows keyed by data-column-id for a homogeneous ticker list."""
    return _common_parse_finviz_screener_html(html, tickers, strip_dashes=True)


def _fetch_finviz_screener_view(view: str, tickers: list[str], columns: str = "") -> dict[str, dict[str, str]]:
    """Fetch one Finviz screener view for a homogeneous list (all stocks OR all ETFs — never mixed)."""
    if not tickers:
        return {}
    url = f"https://finviz.com/screener.ashx?v={view}&t={','.join(tickers)}"
    if columns:
        url += f"&c={columns}"
    html = http_get(url, timeout=16).decode("utf-8", errors="replace")
    return _parse_finviz_screener_html(html, tickers)


def _normalize_screener_row_to_pos(rec: dict[str, str]) -> dict[str, str]:
    """Map Finviz screener data-column-id keys into canonical quote.ashx positioning keys."""
    mapping = (
        ("price", "Price"),
        ("change", "Change"),
        ("marketCap", "Market Cap"),
        ("enterpriseValue", "Enterprise Value"),
        ("evSales", "EV/Sales"),
        ("PS", "P/S"),
        ("PB", "P/B"),
        ("pB", "P/B"),
        ("forwardPE", "Forward P/E"),
        ("salesQoQ", "Sales Q/Q"),
        ("grossMargin", "Gross Margin"),
        ("operMargin", "Oper. Margin"),
        ("debtEq", "Debt/Eq"),
        ("debtEquity", "Debt/Eq"),
        ("shortInterestShare", "Short Float"),
        ("shortFloat", "Short Float"),
        ("perf1w", "Perf Week"),
        ("perf4w", "Perf Month"),
        ("perfYtd", "Perf YTD"),
        ("sma20", "SMA20"),
        ("sma50", "SMA50"),
        ("sma200", "SMA200"),
        ("rsi", "RSI (14)"),
        ("relativeVolume", "Rel Volume"),
    )
    pos: dict[str, str] = {}
    for src_k, dst_k in mapping:
        val = rec.get(src_k)
        if val and val != "-" and dst_k not in pos:
            pos[dst_k] = val
    return pos


def fetch_finviz_batch_peers(
    peers: list[tuple[str, str]],
    *,
    ref_date: dt.date | None = None,
) -> list[dict[str, Any]]:
    """Fetch homogeneous stock peer comps via Finviz batch screener (1 call primary, quote.ashx fallback)."""
    if not peers:
        return []
    cached_by_ticker: dict[str, dict[str, str]] = {}
    missing_tickers: list[str] = []
    seen_missing: set[str] = set()
    for peer_ticker, _peer_name in peers:
        tk = peer_ticker.upper()
        if ref_date is not None:
            cached = _read_daily_cache(f"finviz_peer:{tk}", ref_date)
            if isinstance(cached, dict) and cached:
                cached_by_ticker[tk] = cached
                continue
        if tk not in seen_missing:
            seen_missing.add(tk)
            missing_tickers.append(tk)

    fetched_pos: dict[str, dict[str, str]] = {}
    if missing_tickers:
        merged: dict[str, dict[str, str]] = {}
        screener_blocked = False
        try:
            merged = _fetch_finviz_screener_view("152", missing_tickers, FINVIZ_STOCK_PEER_COLUMNS)
        except Exception as exc:
            print(f"[warn] Finviz custom peer batch failed: {exc}", file=sys.stderr)
            if is_http_auth_or_blocked(exc):
                screener_blocked = True

        # Check if critical peer columns are missing and supplement via legacy views if needed
        need_legacy = (not screener_blocked) and (
            len(merged) < max(1, len(missing_tickers) // 2)
            or not any(
                r.get("perf1w") and (r.get("shortInterestShare") or r.get("shortFloat")) for r in merged.values()
            )
        )
        if need_legacy:
            for view in FINVIZ_LEGACY_STOCK_VIEWS:
                time.sleep(0.4)
                try:
                    for tk, rec in _fetch_finviz_screener_view(view, missing_tickers).items():
                        merged.setdefault(tk, {}).update(rec)
                except Exception as exc:
                    print(f"[warn] Finviz legacy peer batch v={view} failed: {exc}", file=sys.stderr)
                    if is_http_auth_or_blocked(exc):
                        screener_blocked = True
                        break

        fallback_calls = 0
        fallback_blocked = False
        for tk in missing_tickers:
            rec = merged.get(tk)
            pos = _normalize_screener_row_to_pos(rec) if rec else {}
            if not pos and not fallback_blocked:
                # Final fallback to quote.ashx with safe >=0.55s pacing
                if fallback_calls > 0 or not screener_blocked:
                    time.sleep(0.55)
                fallback_calls += 1
                peer_fs: dict[str, dict[str, Any]] = {}
                pos = fetch_finviz_positioning(tk, feed_states=peer_fs)
                if peer_fs.get("finviz_positioning", {}).get("reason", "").startswith("auth_error"):
                    fallback_blocked = True
            if pos:
                fetched_pos[tk] = pos
                if ref_date is not None:
                    _write_daily_cache(f"finviz_peer:{tk}", pos, ref_date)

    rows: list[dict[str, Any]] = []
    for peer_ticker, peer_name in peers:
        tk = peer_ticker.upper()
        pos = cached_by_ticker.get(tk) or fetched_pos.get(tk) or {}
        if pos:
            rows.append({"ticker": peer_ticker, "name": peer_name, "pos": pos})
    return rows


def fetch_benchmark_etfs(
    etf_tickers: tuple[str, ...] | list[str],
    *,
    ref_date: dt.date | None = None,
) -> dict[str, dict[str, str]]:
    """Fetch homogeneous ETF benchmark returns via Finviz screener (strictly separate from stocks)."""
    tickers = [t.strip().upper() for t in etf_tickers if str(t).strip()]
    if not tickers:
        return {}
    out: dict[str, dict[str, str]] = {}
    missing_tickers: list[str] = []
    seen_missing: set[str] = set()
    for tk in tickers:
        if ref_date is not None:
            cached = _read_daily_cache(f"finviz_etf:{tk}", ref_date)
            if isinstance(cached, dict) and cached:
                out[tk] = cached
                continue
        if tk not in seen_missing:
            seen_missing.add(tk)
            missing_tickers.append(tk)

    if missing_tickers:
        merged: dict[str, dict[str, str]] = {}
        for idx, view in enumerate(FINVIZ_ETF_VIEWS):
            if idx > 0:
                time.sleep(0.45)
            try:
                for tk, rec in _fetch_finviz_screener_view(view, missing_tickers).items():
                    merged.setdefault(tk, {}).update(rec)
            except Exception as exc:
                print(f"[warn] Finviz ETF benchmark batch v={view} failed: {exc}", file=sys.stderr)
                if is_http_auth_or_blocked(exc):
                    break
        for tk, rec in merged.items():
            if rec:
                pos = _normalize_screener_row_to_pos(rec)
                if pos:
                    out[tk] = pos
                    if ref_date is not None:
                        _write_daily_cache(f"finviz_etf:{tk}", pos, ref_date)
    return {tk: out[tk] for tk in tickers if tk in out}


def fetch_peer_comps(
    ticker: str,
    *,
    profile: dict[str, Any] | None = None,
    ref_date: dt.date | None = None,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Fetch institutional relative-value peer comps via anti-429 Finviz batch screener."""
    raw_override = (profile or {}).get("peers") if isinstance(profile, dict) else None
    if isinstance(raw_override, (list, tuple)) and raw_override:
        peers: list[tuple[str, str]] = [(str(p).strip().upper(), str(p).strip().upper()) for p in raw_override if str(p).strip()]
    else:
        peers = PEER_GROUPS.get(ticker.upper(), [])
    rows = fetch_finviz_batch_peers(peers, ref_date=ref_date) if peers else []
    if feed_states is not None:
        if not peers:
            feed_states["peer_comps"] = make_feed_state(
                "Finviz Batch (`Peers & Benchmarks`)",
                "degraded",
                reason="no_peer_group_configured",
                retryable=False,
            )
        elif len(rows) == len(peers):
            feed_states["peer_comps"] = make_feed_state(
                "Finviz Batch (`Peers & Benchmarks`)",
                "ok",
                as_of="session",
                detail=f"{len(rows)}/{len(peers)} peers",
            )
        elif rows:
            feed_states["peer_comps"] = make_feed_state(
                "Finviz Batch (`Peers & Benchmarks`)",
                "degraded",
                as_of="session",
                reason="partial_peer_fetch",
                retryable=True,
                detail=f"{len(rows)}/{len(peers)} peers",
            )
        else:
            feed_states["peer_comps"] = make_feed_state(
                "Finviz Batch (`Peers & Benchmarks`)",
                "unavailable",
                reason="all_peer_fetches_failed",
                retryable=True,
            )
    return rows


def _median(vals: list[float]) -> float | None:
    return safe_median(vals)


def _peer_ev_sales_val(pos: dict[str, str], *, allow_ps_fallback: bool = False) -> float | None:
    """Return strict EV/Sales multiple; never silently contaminate EV/Sales peer medians with equity P/S."""
    if pos.get("EV/Sales"):
        return _parse_float(pos["EV/Sales"])
    evs_str = compute_ev_sales(pos)
    if evs_str:
        return _parse_float(evs_str.rstrip("x"))
    if allow_ps_fallback and pos.get("P/S"):
        return _parse_float(pos["P/S"])
    return None


def compute_relative_value(
    ticker: str,
    spot_px: float | None,
    positioning: dict[str, str],
    peer_comps: list[dict[str, Any]] | None,
    benchmark_etfs: dict[str, dict[str, str]] | None = None,
    profile: dict[str, Any] | None = None,
    *,
    sec_xbrl: dict[str, Any] | None = None,
    tauric_analyst: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute peer medians (strict EV/Sales — no silent P/S contamination), subject-vs-peer multiple spreads,
    and excess alpha vs ETF benchmarks.

    Normative spec: docs/specs/stock/fundamentals-peers.md §5.
    """
    peers = peer_comps or []
    med: dict[str, float | None] = {}
    if peers:
        def _collect(extractor) -> list[float]:
            vals: list[float] = []
            for p in peers:
                v = extractor(p.get("pos") or {})
                if v is not None:
                    vals.append(v)
            return vals

        med["perf_1w"] = _median(_collect(lambda d: _parse_float(d.get("Perf Week", ""))))
        med["perf_1m"] = _median(_collect(lambda d: _parse_float(d.get("Perf Month", ""))))
        med["perf_ytd"] = _median(_collect(lambda d: _parse_float(d.get("Perf YTD", ""))))
        med["ev_sales"] = _median(_collect(lambda d: _peer_ev_sales_val(d, allow_ps_fallback=False)))
        med["fwd_pe"] = _median(_collect(lambda d: _parse_float(d.get("Forward P/E", ""))))
        med["pb"] = _median(_collect(lambda d: _parse_float(d.get("P/B", ""))))
        med["sales_qoq"] = _median(_collect(lambda d: _parse_float(d.get("Sales Q/Q", ""))))
        med["gm"] = _median(_collect(lambda d: _parse_float(d.get("Gross Margin", ""))))
        med["debt_eq"] = _median(_collect(lambda d: _parse_float(d.get("Debt/Eq", ""))))
        med["short_float"] = _median(_collect(lambda d: _parse_float(d.get("Short Float", ""))))

    subj_evs = _peer_ev_sales_val(positioning, allow_ps_fallback=False)
    subj_evs_basis = "EV/Sales"
    if subj_evs is None and isinstance(sec_xbrl, dict) and not sec_xbrl.get("fpi_annual_lag"):
        ev_num = _parse_human_number(positioning.get("Enterprise Value"))
        rev_ann = sec_xbrl.get("revenue_ann")
        if ev_num and ev_num > 0 and rev_ann and rev_ann > 0:
            subj_evs = round(ev_num / rev_ann, 2)
            subj_evs_basis = "EV/Ann.Sales (XBRL)"

    evs_prem_pct: float | None = None
    if subj_evs is not None and med.get("ev_sales") and med["ev_sales"] > 0:
        evs_prem_pct = round(((subj_evs / med["ev_sales"]) - 1.0) * 100.0, 1)

    subj_fpe = _parse_float(positioning.get("Forward P/E", ""))
    if subj_fpe is None and spot_px and spot_px > 0 and isinstance(tauric_analyst, dict):
        f_eps = tauric_analyst.get("forward_eps")
        if f_eps is not None and f_eps > 0:
            subj_fpe = round(spot_px / f_eps, 2)
    fpe_prem_pct: float | None = None
    if subj_fpe is not None and med.get("fwd_pe") and med["fwd_pe"] > 0:
        fpe_prem_pct = round(((subj_fpe / med["fwd_pe"]) - 1.0) * 100.0, 1)

    subj_pb = _parse_float(positioning.get("P/B", ""))
    pb_prem_pct: float | None = None
    if subj_pb is not None and med.get("pb") and med["pb"] > 0:
        pb_prem_pct = round(((subj_pb / med["pb"]) - 1.0) * 100.0, 1)

    # Benchmark excess alpha (stock return minus ETF return)
    s_1w = _parse_float(positioning.get("Perf Week", ""))
    s_1m = _parse_float(positioning.get("Perf Month", ""))
    s_ytd = _parse_float(positioning.get("Perf YTD", ""))
    bench_alpha: list[dict[str, Any]] = []
    for etf_tk, etf_pos in (benchmark_etfs or {}).items():
        b_1w = _parse_float(etf_pos.get("Perf Week", ""))
        b_1m = _parse_float(etf_pos.get("Perf Month", ""))
        b_ytd = _parse_float(etf_pos.get("Perf YTD", ""))
        ex_1w = round(s_1w - b_1w, 2) if (s_1w is not None and b_1w is not None) else None
        ex_1m = round(s_1m - b_1m, 2) if (s_1m is not None and b_1m is not None) else None
        ex_ytd = round(s_ytd - b_ytd, 2) if (s_ytd is not None and b_ytd is not None) else None
        if any(v is not None for v in (ex_1w, ex_1m, ex_ytd)):
            bench_alpha.append(
                {
                    "etf": etf_tk,
                    "excess_1w": ex_1w,
                    "excess_1m": ex_1m,
                    "excess_ytd": ex_ytd,
                    "etf_1m": b_1m,
                }
            )

    return {
        "peer_count": len(peers),
        "medians": med,
        "subj_evs": subj_evs,
        "subj_evs_basis": subj_evs_basis,
        "subj_fpe": subj_fpe,
        "evs_prem_pct": evs_prem_pct,
        "fpe_prem_pct": fpe_prem_pct,
        "pb_prem_pct": pb_prem_pct,
        "benchmark_alpha": bench_alpha,
    }


def _fmt_pctl_ord(val: float) -> str:
    """Format empirical percentile (0..100) as ordinal string (handling <1st and 11th–13th)."""
    if 0.0 < val < 1.0:
        return "<1st"
    n = int(round(val))
    if 10 <= (n % 100) <= 20:
        sfx = "th"
    else:
        sfx = {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{sfx}"


def compute_own_valuation_context(
    ev_sales: float | None,
    fwd_pe: float | None,
    pb: float | None,
    history_stats: dict[str, Any] | None,
    *,
    min_obs: int = 15,
) -> dict[str, Any]:
    """Compute own-history trailing-365d valuation percentiles & min/max ranges from stocks-history.csv.

    Returns {} when no metric meets min_obs.
    """
    if not isinstance(history_stats, dict):
        return {}
    out: dict[str, Any] = {}
    for key, cur_val in (("ev_sales", ev_sales), ("fwd_pe", fwd_pe), ("pb", pb)):
        if cur_val is None or not math.isfinite(cur_val) or cur_val <= 0:
            continue
        raw_series = history_stats.get(f"{key}_series") or []
        series = [float(x) for x in raw_series if isinstance(x, (int, float)) and math.isfinite(x) and x > 0]
        if len(series) < min_obs:
            continue
        full = series + [float(cur_val)]
        pctl = compute_percentile(float(cur_val), full)
        if pctl is None:
            continue
        out[f"{key}_pctl"] = pctl
        out[f"{key}_min"] = round(min(full), 2)
        out[f"{key}_max"] = round(max(full), 2)
        out[f"{key}_n"] = len(full)
    return out


def reconcile_analyst_consensus(
    spot_px: float | None,
    positioning: dict[str, str],
    sentiment: dict[str, Any],
    tauric_analyst: dict[str, Any] | None,
    prior_snapshot: dict[str, dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Reconcile Tauric vs Finnhub/Finviz targets, flag >=15% cross-source divergence & compute 1W/1M/3M drift.

    Normative spec: docs/specs/stock/fundamentals-peers.md §6.
    """
    fv_tgt = _parse_float(positioning.get("Target Price", ""))
    t_tgt = tauric_analyst.get("target_mean") if tauric_analyst else None
    primary_tgt = t_tgt if t_tgt is not None else fv_tgt

    divergence_pct: float | None = None
    has_divergence = False
    if t_tgt is not None and fv_tgt is not None and fv_tgt > 0:
        divergence_pct = round(((t_tgt / fv_tgt) - 1.0) * 100.0, 1)
        has_divergence = abs(divergence_pct) >= 15.0

    # Prior WoW or prev-session target & short-interest deltas from stocks-history.csv
    prior_map = prior_snapshot or {}
    ref_row = prior_map.get("wow") or prior_map.get("prev") or {}
    ref_label = "WoW" if prior_map.get("wow") else "vs prev"
    tgt_delta_usd: float | None = None
    tgt_delta_pct: float | None = None
    si_delta_pts: float | None = None
    cur_si = _parse_float(positioning.get("Short Float", ""))
    if ref_row:
        prev_tgt = _parse_float(ref_row.get("target_mean", ""))
        if primary_tgt is not None and prev_tgt is not None and prev_tgt > 0:
            diff = round(primary_tgt - prev_tgt, 2)
            if abs(diff) >= 0.01:
                tgt_delta_usd = diff
                tgt_delta_pct = round((diff / prev_tgt) * 100.0, 1)
        prev_si = _parse_float(ref_row.get("short_float_pct", ""))
        if cur_si is not None and prev_si is not None:
            si_diff = round(cur_si - prev_si, 2)
            if abs(si_diff) >= 0.05:
                si_delta_pts = si_diff

    # Multi-horizon (1W / 1M / 3M) target, forward EPS & short-interest revision momentum
    cur_fwd_eps: float | None = (
        tauric_analyst.get("forward_eps")
        if (tauric_analyst and tauric_analyst.get("forward_eps") is not None)
        else (
            None
            if "%" in (positioning.get("EPS next Y") or "")
            else _parse_float(positioning.get("EPS next Y", ""))
        )
    )
    revisions: dict[str, dict[str, Any]] = {}
    for h_key, snap_key in (("1w", "wow"), ("1m", "m1"), ("3m", "m3")):
        h_row = prior_map.get(snap_key)
        if not isinstance(h_row, dict) or not h_row:
            continue
        rec: dict[str, Any] = {
            "tgt_pct": None,
            "eps_delta_usd": None,
            "fwd_eps_pct": None,
            "eps_turnaround": False,
            "si_pts": None,
        }
        p_tgt = _parse_float(h_row.get("target_mean", ""))
        if primary_tgt is not None and p_tgt is not None and p_tgt > 0:
            rec["tgt_pct"] = round(((primary_tgt / p_tgt) - 1.0) * 100.0, 1)
        p_eps = _parse_float(h_row.get("fwd_eps", ""))
        if cur_fwd_eps is not None and p_eps is not None:
            rec["eps_delta_usd"] = round(cur_fwd_eps - p_eps, 4)
            if p_eps > 0.10:
                rec["fwd_eps_pct"] = round(((cur_fwd_eps / p_eps) - 1.0) * 100.0, 1)
            elif p_eps <= 0.0 and cur_fwd_eps > 0.0:
                rec["eps_turnaround"] = True
        p_si = _parse_float(h_row.get("short_float_pct", ""))
        if cur_si is not None and p_si is not None:
            rec["si_pts"] = round(cur_si - p_si, 2)
        if (
            rec["tgt_pct"] is not None
            or rec["eps_delta_usd"] is not None
            or rec["si_pts"] is not None
        ):
            revisions[h_key] = rec

    return {
        "primary_target": primary_tgt,
        "finviz_target": fv_tgt,
        "divergence_pct": divergence_pct,
        "has_divergence": has_divergence,
        "ref_label": ref_label,
        "tgt_delta_usd": tgt_delta_usd,
        "tgt_delta_pct": tgt_delta_pct,
        "si_delta_pts": si_delta_pts,
        "revisions": revisions,
    }


def _csv_row_age_days(date_str: str, ref_date: dt.date | None) -> int | None:
    """Return calendar-day age of an ISO date string relative to ref_date (clamped >= 0 for HKT/UTC offset)."""
    return iso_date_age_days(date_str, ref_date, clamp_non_negative=True)


def _load_csv_snapshot(
    csv_path: Path,
    *,
    ref_date: dt.date | None = None,
    max_age_days: int = CROSS_CONTEXT_MAX_AGE_DAYS,
    fallback_cols: tuple[str, ...] = (),
    wow_cols: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Load the latest date-coherent row from a repo history CSV with staleness guard & WoW velocity deltas.

    Spec: docs/specs/stock/cross-monitor.md.
    Never stitches columns across different dates silently: sparse fallback columns (when declared)
    carry their true effective date in `_meta["col_dates"][col]` and are omitted if older than `max_age_days`.
    When the latest row itself is older than `max_age_days`, returns only `_meta` with `stale=True`.
    """
    return load_latest_csv_snapshot(
        csv_path,
        ref_date=ref_date,
        max_age_days=max_age_days,
        fallback_cols=fallback_cols,
        wow_cols=wow_cols,
        clamp_non_negative=True,
    )


def load_cross_monitor_context(
    ticker: str,
    repo_root: Path | None = None,
    *,
    ref_date: dt.date | None = None,
    max_age_days: int = CROSS_CONTEXT_MAX_AGE_DAYS,
    profile: dict[str, Any] | None = None,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Load relevant macro/sector CSV context with row coherence, <=7d staleness TTL, WoW velocity & v4 column mapping.

    Normative spec: docs/specs/stock/cross-monitor.md.
    """
    root = repo_root or _REPO_ROOT
    eff_profile = profile or resolve_ticker_profile(ticker)
    links = eff_profile.get("macro_links") or ("fedwatch", "positioning")
    csv_map: dict[str, tuple[str, tuple[str, ...], tuple[str, ...]]] = {
        "gpu": (
            "gpu-rent-history.csv",
            (),
            ("nebius_b300", "settle_b300", "settle_b200", "settle_h200", "ornn_b300", "ornn_h100", "otpi_closed", "otpi_open"),
        ),
        "credit": (
            "ai-credit-history.csv",
            ("crwv_5y_bp", "orcl_5y_bp", "crwv_bond_5y_bp", "hyperscaler_bond_5y_bp"),
            ("crwv_5y_bp", "orcl_5y_bp", "crwv_bond_5y_bp"),
        ),
        "fedwatch": ("fedwatch-history.csv", (), ("us10y", "real_10y")),
        "positioning": ("positioning-history.csv", (), ("vix", "skew")),
    }
    csv_links = [lnk for lnk in links if lnk in csv_map]

    ctx: dict[str, Any] = {"_profile": eff_profile}
    fresh_names: list[str] = []
    stale_names: list[str] = []
    missing_names: list[str] = []
    latest_dates: list[str] = []

    for link in csv_links:
        fname, fb_cols, wow_cols = csv_map[link]
        snap = _load_csv_snapshot(
            root / "data" / fname,
            ref_date=ref_date,
            max_age_days=max_age_days,
            fallback_cols=fb_cols,
            wow_cols=wow_cols,
        )
        meta = snap.get("_meta") or {}
        if link == "positioning" and not meta.get("stale") and not meta.get("missing"):
            # Canonical v4 positioning CTA score prefers notional-weighted cta_weighted_score
            eff_cta = snap.get("cta_weighted_score") or snap.get("cta_score") or ""
            if eff_cta:
                snap["cta_score_effective"] = eff_cta
        elif link == "gpu" and not meta.get("stale") and not meta.get("missing"):
            gpu_csv = root / "data" / "gpu-rent-history.csv"
            gpu_idx_csv = root / "data" / "gpu-market-index.csv"
            gpu_drifts: list[float] = []
            lts_vals: list[float] = []
            try:
                g_rows: list[tuple[dt.date, dict[str, str]]] = []
                if gpu_csv.exists():
                    with gpu_csv.open("r", encoding="utf-8", newline="") as f:
                        for rec in csv.DictReader(f):
                            ds = (rec.get("date") or "").strip()[:10]
                            try:
                                g_rows.append((dt.date.fromisoformat(ds), rec))
                            except ValueError:
                                continue
                g_rows.sort(key=lambda x: x[0])
                if g_rows:
                    lat_d, lat_r = g_rows[-1]
                    for col in ("settle_h100", "settle_b200", "settle_b300"):
                        cur_v = _parse_float(lat_r.get(col, ""))
                        if cur_v is None or cur_v <= 0:
                            continue
                        priors = [(abs((lat_d - d0).days - 28), _parse_float(r0.get(col, ""))) for d0, r0 in g_rows[:-1] if 5 <= (lat_d - d0).days <= 35]
                        priors = [(gap, pv) for gap, pv in priors if pv is not None and pv > 0]
                        if priors:
                            prev_v = min(priors, key=lambda x: x[0])[1]
                            if prev_v is not None and prev_v > 0:
                                gpu_drifts.append(round(((cur_v / prev_v) - 1.0) * 100.0, 1))
                idx_rows: list[tuple[dt.date, dict[str, str]]] = []
                if gpu_idx_csv.exists():
                    with gpu_idx_csv.open("r", encoding="utf-8", newline="") as f:
                        for rec in csv.DictReader(f):
                            ds = (rec.get("date") or "").strip()[:10]
                            try:
                                idx_rows.append((dt.date.fromisoformat(ds), rec))
                            except ValueError:
                                continue
                idx_rows.sort(key=lambda x: x[0])
                if idx_rows:
                    id_d, id_r = idx_rows[-1]
                    id_age = iso_date_age_days(id_d.isoformat(), ref_date) if ref_date else 0
                    if id_age is None or id_age <= 45:
                        if not gpu_drifts and len(idx_rows) >= 2:
                            for icol in ("h100_idx", "b200_idx", "b300_idx"):
                                cur_i = _parse_float(id_r.get(icol, ""))
                                if cur_i is None or cur_i <= 0:
                                    continue
                                priors_i = [(abs((id_d - d0).days - 30), _parse_float(r0.get(icol, ""))) for d0, r0 in idx_rows[:-1] if 14 <= (id_d - d0).days <= 65]
                                priors_i = [(gap, pv) for gap, pv in priors_i if pv is not None and pv > 0]
                                if priors_i:
                                    prev_i = min(priors_i, key=lambda x: x[0])[1]
                                    if prev_i is not None and prev_i > 0:
                                        gpu_drifts.append(round(((cur_i / prev_i) - 1.0) * 100.0, 1))
                        for scol, icol in (("settle_b300", "b300_idx"), ("settle_b200", "b200_idx"), ("settle_h100", "h100_idx")):
                            sv = _parse_float(snap.get(scol, ""))
                            iv = _parse_float(id_r.get(icol, ""))
                            if sv is not None and sv > 0 and iv is not None and iv > 0:
                                lts_vals.append(round(((sv / iv) - 1.0) * 100.0, 1))
            except Exception:
                pass
            if gpu_drifts:
                snap["worst_gpu_drift_pct"] = f"{min(gpu_drifts):.1f}"
            if lts_vals:
                snap["worst_list_to_settle_pct"] = f"{min(lts_vals):.1f}"
            snap["collateral_impairment"] = any(d <= -8.0 for d in gpu_drifts) or any(d <= -30.0 for d in lts_vals)
        ctx[link] = snap
        if meta.get("stale"):
            stale_names.append(f"{link} ({meta.get('date', '?')}, {meta.get('age_days')}d)")
        elif meta.get("missing") or meta.get("error"):
            missing_names.append(link)
        else:
            fresh_names.append(link)
            if meta.get("date"):
                latest_dates.append(meta["date"])

    if feed_states is not None:
        as_of = max(latest_dates) if latest_dates else ""
        total_csvs = max(1, len(csv_links))
        if stale_names or missing_names:
            reasons: list[str] = []
            if stale_names:
                reasons.append("stale >7d: " + ", ".join(stale_names))
            if missing_names:
                reasons.append("missing: " + ", ".join(missing_names))
            status = "degraded" if fresh_names else "unavailable"
            feed_states["cross_monitor_csvs"] = make_feed_state(
                "Local Repo CSVs (`Macro Read-Across`)",
                status,
                as_of=as_of,
                reason="; ".join(reasons),
                retryable=False,
                detail=f"{len(fresh_names)}/{total_csvs} fresh",
            )
        else:
            feed_states["cross_monitor_csvs"] = make_feed_state(
                "Local Repo CSVs (`Macro Read-Across`)",
                "ok",
                as_of=as_of or "live",
                detail=f"{len(fresh_names)}/{total_csvs} fresh ({', '.join(fresh_names)})",
            )
    return ctx


def evaluate_stock_scorecard(
    ticker: str,
    positioning: dict[str, str],
    options_flow: dict[str, str],
    filings: list[dict[str, Any]],
    cross_context: dict[str, Any] | None,
    now_date: dt.date,
    *,
    exec_m: dict[str, Any] | None = None,
    earnings_info: dict[str, Any] | None = None,
    insider_signals: dict[str, Any] | None = None,
    profile: dict[str, Any] | None = None,
    sec_xbrl: dict[str, Any] | None = None,
    factor_beta: dict[str, Any] | None = None,
    consensus: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Pure zero-I/O 8-signal setup classification, bounded PM Sizing Directive (-12..+7),
    prioritized Desk Alerts & decoupled Execution Timing Flags.

    Normative spec: docs/specs/stock/scorecard.md.
    """
    ctx = cross_context or {}
    eff_profile = profile or ctx.get("_profile") or resolve_ticker_profile(ticker)
    em = exec_m if exec_m is not None else {}
    ea = earnings_info if earnings_info is not None else {}
    ins = (
        insider_signals
        if insider_signals is not None
        else extract_insider_signals(filings, now_date, shs_float=_parse_human_number(positioning.get("Shs Float")))
    )

    sma50 = em.get("dist_dma50_pct") if em.get("dist_dma50_pct") is not None else _parse_float(positioning.get("SMA50", ""))
    sma200 = em.get("dist_dma200_pct") if em.get("dist_dma200_pct") is not None else _parse_float(positioning.get("SMA200", ""))
    si = _parse_float(positioning.get("Short Float", ""))
    iv30 = em.get("iv_30d") if em.get("iv_30d") is not None else _parse_float(options_flow.get("iv_30d", ""))
    vrp = em.get("vrp")
    rel_vol = em.get("rel_vol") if em.get("rel_vol") is not None else _parse_float(positioning.get("Rel Volume", ""))
    thin_tape = bool(em.get("thin_tape")) if "thin_tape" in em else (rel_vol is not None and rel_vol < 0.65)
    est_dv: float | None = em.get("est_dollar_vol")
    if est_dv is None and rel_vol is not None and rel_vol > 0:
        px_sc = em.get("price") if em.get("price") is not None else _parse_float(positioning.get("Price", ""))
        av_sc = _parse_human_number(positioning.get("Avg Volume"))
        if px_sc is not None and px_sc > 0 and av_sc is not None and av_sc > 0:
            est_dv = px_sc * av_sc * rel_vol
    raw_regime = em.get("tape_regime")
    if isinstance(raw_regime, str) and raw_regime:
        tape_regime = raw_regime
    elif thin_tape or (rel_vol is not None and rel_vol < 0.65):
        if est_dv is not None and est_dv >= 1e9:
            tape_regime = "light_session_megacap"
        elif est_dv is not None and est_dv >= 250e6:
            tape_regime = "light_tape"
        else:
            tape_regime = "thin_tape"
    else:
        tape_regime = "normal"

    score = 0
    risk_flags: list[str] = []
    info_notes: list[str] = []
    execution_flags: list[str] = []
    cap_quarter = False
    cap_half = False
    cap_veto = False
    has_any_signal = False

    # Signal 1: Trend regime (+2 / +1 / -1 / -2 / 0)
    if sma50 is not None and sma200 is not None:
        has_any_signal = True
        if sma50 > 0 and sma200 > 0:
            trend = "UPTREND (>50D & >200D)"
            score += 2
        elif sma50 < 0 and sma200 < 0:
            trend = "DOWNTREND (<50D & <200D)"
            score -= 2
        elif sma50 > 0 and sma200 < 0:
            trend = "COUNTER-TREND BOUNCE (>50D, <200D)"
            score -= 1
        else:
            trend = "PULLBACK IN UPTREND (<50D, >200D)"
            score += 1
    else:
        trend = "UNCLASSIFIED TREND"

    # Signal 2: Volatility & VRP (never award +1 constructive VRP carry during extreme >=85% IV chaos or stale IV)
    if iv30 is not None:
        has_any_signal = True
    if iv30 is not None and iv30 >= 100.0:
        score -= 2
        cap_half = True
        risk_flags.append(f"**EXTREME VOL (`30d IV {iv30:.0f}%`) — size half-weight**")
    if vrp is not None:
        has_any_signal = True
        if vrp <= -5.0 and (iv30 is None or iv30 < 85.0) and not em.get("iv_stale"):
            score += 1
        elif vrp >= 15.0:
            score -= 1

    # Signal 3: Binary earnings event (0 <= delta <= 14d)
    if ea.get("upcoming_binary"):
        has_any_signal = True
        score -= 2
        cap_half = True
        d_to = ea.get("days_to_earnings")
        if d_to == 0:
            risk_flags.append("**BINARY EARNINGS TODAY — size for gap risk**")
        elif d_to is not None:
            risk_flags.append(f"**BINARY EARNINGS IN {d_to}d — size for gap risk**")
        else:
            risk_flags.append("**BINARY EARNINGS (<14d) — size for gap risk**")

    # Signal 4: Short crowding
    if si is not None:
        has_any_signal = True
    if si is not None and si >= 30.0:
        score -= 2
        risk_flags.append(f"**EXTREME SHORT CROWDING ({si:.1f}% SI)** — high squeeze/gap risk")
    elif si is not None and si >= 18.0:
        score -= 1
        risk_flags.append(f"**HEAVY SHORT INTEREST ({si:.1f}% SI)** — elevated battleground tape")

    # Signal 5: SEC insider activity (14d + 90d), debt default 8-K Item 2.04, tiered dilution, XBRL trajectory & 1M/3M revisions
    # (INV-SC-1: routine S-8 never penalized)
    if filings:
        has_any_signal = True
    if ins.get("debt_default_8k_30d"):
        has_any_signal = True
        score -= 3
        cap_veto = True
        defs = ", ".join(ins.get("debt_default_filings") or ["8-K Item 2.04"])
        risk_flags.append(f"**DEBT ACCELERATION / DEFAULT TRIGGER (`{defs}`)**")

    if ins.get("cluster_discretionary"):
        score -= 2
        n_sales = ins.get("sale_filings_count", 0)
        n_disc = len(ins.get("discretionary_sellers") or [])
        usd_s = f", ~{_fmt_usd_short(ins['total_sale_usd'])}" if (ins.get("total_sale_usd") or 0) > 0 else ""
        risk_flags.append(f"**CLUSTER INSIDER SELLING ({n_sales} Form 4 sales, {n_disc} discretionary{usd_s} in 14d)**")
    elif ins.get("sustained_discretionary_selling_90d"):
        score -= 1
        n_90 = ins.get("sale_filings_90d", 0)
        d_90 = len(ins.get("discretionary_sellers_90d") or [])
        usd_90 = f", ~{_fmt_usd_short(ins['total_sale_usd_90d'])}" if (ins.get("total_sale_usd_90d") or 0) > 0 else ""
        flt_90 = f", {ins['sale_pct_of_float_90d']:.2f}% float" if ins.get("sale_pct_of_float_90d") is not None else ""
        risk_flags.append(f"**SUSTAINED 90D INSIDER SELLING ({n_90} Form 4 sales, {d_90} discretionary{usd_90}{flt_90})**")
    elif ins.get("cluster_10b5_1_only"):
        n_sales = ins.get("sale_filings_count", 0)
        info_notes.append(f"10b5-1 scheduled insider selling ({n_sales} Form 4s in 14d)")

    mat_dil = ins.get("material_dilution_forms") or []
    if mat_dil:
        has_any_signal = True
        score -= 2
        cap_veto = True
        risk_flags.append(f"**MATERIAL DILUTION / OFFERING (`{', '.join(mat_dil)}` in 30d)**")

    buy_14d = ins.get("buy_insiders") or []
    buy_90d = ins.get("buy_insiders_90d") or []
    if buy_14d or len(buy_90d) >= 2:
        score += 1
        if buy_14d:
            info_notes.append(f"Insider open-market buying ({len(buy_14d)} buyer(s) in 14d)")
        else:
            info_notes.append(f"Insider open-market buying ({len(buy_90d)} buyer(s) in 90d)")

    if isinstance(sec_xbrl, dict) and not sec_xbrl.get("fpi_annual_lag"):
        has_any_signal = True
        runway_q = sec_xbrl.get("cash_runway_q")
        if runway_q is not None and runway_q < 6.0:
            score -= 2
            cap_veto = True
            risk_flags.append(f"**SHORT CASH RUNWAY ({runway_q:.1f}Q at XBRL FCF burn)** — financing risk")
        cc_pct = sec_xbrl.get("cash_conversion_pct")
        ni_val = sec_xbrl.get("net_income") or 0.0
        if cc_pct is not None and cc_pct < 60.0 and ni_val >= 10e6:
            info_notes.append(f"Working-capital drag (XBRL OCF/NI {cc_pct:.0f}% — cash conversion lags GAAP)")
        sh_yoy = sec_xbrl.get("shares_yoy_pct")
        if sh_yoy is not None and sh_yoy >= 12.0:
            score -= 1
            risk_flags.append(f"**HEAVY SHARE DILUTION ({sh_yoy:+.1f}% YoY XBRL)**")
        rpo_yoy = sec_xbrl.get("rpo_yoy_pct")
        gm_bps = sec_xbrl.get("gm_yoy_bps")
        rev_yoy = sec_xbrl.get("rev_yoy_pct")
        inflection_bits: list[str] = []
        if rpo_yoy is not None and rpo_yoy >= 25.0:
            inflection_bits.append(f"RPO {rpo_yoy:+.1f}% YoY")
        if gm_bps is not None and gm_bps >= 200 and rev_yoy is not None and rev_yoy >= 15.0:
            inflection_bits.append(f"GM {gm_bps:+d} bp / Rev {rev_yoy:+.1f}% YoY")
        if inflection_bits:
            score += 1
            info_notes.append(f"XBRL fundamental inflection ({', '.join(inflection_bits)})")

    # 1M / 3M consensus revision momentum (prefer 1M, fallback 3M)
    revs = (consensus or {}).get("revisions") or {}
    rev_h_key = "1m" if isinstance(revs.get("1m"), dict) else ("3m" if isinstance(revs.get("3m"), dict) else "")
    if rev_h_key:
        has_any_signal = True
        r_data = revs[rev_h_key]
        t_pct = r_data.get("tgt_pct")
        e_pct = r_data.get("fwd_eps_pct")
        h_lbl = rev_h_key.upper()
        if (t_pct is not None and t_pct <= -8.0) or (e_pct is not None and e_pct <= -5.0):
            score -= 1
            rev_bits = []
            if t_pct is not None:
                rev_bits.append(f"Tgt {t_pct:+.1f}%")
            if e_pct is not None:
                rev_bits.append(f"Fwd EPS {e_pct:+.1f}%")
            risk_flags.append(f"**NEGATIVE {h_lbl} REVISIONS ({' / '.join(rev_bits)})**")
        elif (t_pct is not None and t_pct >= 5.0) or (e_pct is not None and e_pct >= 3.0):
            score += 1
            rev_bits = []
            if t_pct is not None:
                rev_bits.append(f"Tgt {t_pct:+.1f}%")
            if e_pct is not None:
                rev_bits.append(f"Fwd EPS {e_pct:+.1f}%")
            info_notes.append(f"Positive {h_lbl} revisions ({' / '.join(rev_bits)})")

    # Signal 6: Execution trigger cliffs & decoupled tactical timing flags (0 pt penalty on thin tape)
    if em.get("cliff_breach"):
        has_any_signal = True
        score -= 1
        risk_flags.append(f"**TRIGGER CLIFF BREACH ({', '.join(em['cliff_breach'])})**")
    elif em.get("cliff_support"):
        msg = f"SUPPORT CLIFF WATCH ({', '.join(em['cliff_support'])})"
        execution_flags.append(msg)
        info_notes.append(msg)
    if tape_regime == "thin_tape":
        rv_s = f"{rel_vol:.2f}x" if rel_vol is not None else "<0.65x"
        msg = f"**THIN TAPE (`Rel Vol {rv_s}`) — limit orders only, avoid chasing illiquid moves**"
        execution_flags.append(msg)
        info_notes.append(msg)
    elif tape_regime == "light_session_megacap":
        rv_s = f"{rel_vol:.2f}x" if rel_vol is not None else "<0.65x"
        dv_s = f"~${est_dv / 1e9:.1f}B/d" if est_dv is not None else "liquid"
        msg = f"LIGHT SESSION VOLUME (`Rel Vol {rv_s}`, {dv_s}) — liquid tape, weaker breakout confirmation"
        execution_flags.append(msg)
        info_notes.append(msg)
    elif tape_regime == "light_tape":
        rv_s = f"{rel_vol:.2f}x" if rel_vol is not None else "<0.65x"
        dv_s = f"~${est_dv / 1e6:.0f}M/d" if est_dv is not None else "moderate"
        msg = f"LIGHT TAPE (`Rel Vol {rv_s}`, {dv_s}) — weaker breakout confirmation"
        execution_flags.append(msg)
        info_notes.append(msg)
    if isinstance(factor_beta, dict) and factor_beta.get("primary"):
        p_reg = factor_beta["primary"]
        z1d = p_reg.get("idio_z_1d")
        if z1d is not None and abs(z1d) >= 2.2:
            etf_p = factor_beta.get("primary_etf") or "SPY"
            r1d = p_reg.get("idio_1d_pct", 0.0)
            msg = f"IDIOSYNCRATIC SHOCK (1D resid {r1d:+.1f}%, {z1d:+.1f}σ vs `{etf_p}`)"
            execution_flags.append(msg)
            info_notes.append(msg)

    # Signal 7: Rates, GPU collateral & sector credit cross-winds (fresh <=7d CSVs only; stale CSV fails closed)
    s7_deducted = 0
    stale_links: list[str] = []
    for lnk_name in ("fedwatch", "credit", "positioning", "gpu"):
        lnk_obj = ctx.get(lnk_name)
        if isinstance(lnk_obj, dict) and (lnk_obj.get("_meta") or {}).get("stale"):
            stale_links.append(lnk_name)
    if stale_links:
        has_any_signal = True
        cap_veto = True
        risk_flags.append(f"**STALE UPSTREAM CSV (>7d: `{', '.join(stale_links)}`) — fail-closed no new adds**")

    fw = ctx.get("fedwatch") or {}
    if not (fw.get("_meta") or {}).get("stale"):
        us10y = _parse_float(fw.get("us10y", ""))
        real10 = _parse_float(fw.get("real_10y", ""))
        fw_reg = str(fw.get("regime") or "").upper()
        shock_reg = ("REAL-RATE SHOCK" in fw_reg) or ("INFLATION UNANCHORING" in fw_reg)
        if us10y is not None or real10 is not None or fw_reg:
            has_any_signal = True
        rate_sens = eff_profile.get("rate_sensitivity", "real_10y")
        if rate_sens == "nominal_10y_mortgage" and (
            (us10y is not None and us10y >= US10Y_SQUEEZE_PCT)
            or (real10 is not None and real10 >= REAL_10Y_STRESS_PCT)
            or shock_reg
        ):
            score -= 2
            s7_deducted += 2
            cap_half = True
            if us10y is not None and us10y >= US10Y_SQUEEZE_PCT:
                reason_s = f"10Y UST {us10y:.2f}%"
            elif real10 is not None and real10 >= REAL_10Y_STRESS_PCT:
                reason_s = f"10Y Real {real10:.2f}%"
            else:
                reason_s = str(fw.get("regime") or fw_reg)
            risk_flags.append(f"**REFI FREEZE HEADWIND (`{reason_s}`) — half-weight cap**")
        elif rate_sens == "real_10y" and real10 is not None and real10 >= REAL_10Y_STRESS_PCT:
            score -= 1
            s7_deducted += 1
            risk_flags.append(f"**REAL-RATE HEADWIND (`10Y Real {real10:.2f}%`)**")

    credit = ctx.get("credit") or {}
    if not (credit.get("_meta") or {}).get("stale"):
        credit_exp = eff_profile.get("credit_exposure", "none")
        hyp5 = _parse_float(credit.get("hyperscaler_bond_5y_bp", ""))
        trans_stage = (credit.get("transmission_stage") or "").upper()
        st_reg = (credit.get("stress_regime") or "").upper()
        c_dir = (credit.get("desk_directive") or "").upper()
        if any(credit.get(k) for k in ("crwv_5y_bp", "orcl_5y_bp", "hyperscaler_bond_5y_bp", "stress_regime", "desk_directive")):
            has_any_signal = True
        cred_ded = 0
        if credit_exp == "neocloud_crwv":
            crwv_cds = _parse_float(credit.get("crwv_5y_bp", ""))
            if crwv_cds is not None and crwv_cds >= CRWV_CDS_ACUTE_BP:
                cred_ded = max(cred_ded, 2)
                risk_flags.append(f"**NEOCLOUD CREDIT ACUTE STRESS (`CRWV CDS {crwv_cds:,.0f} bp`)**")
            elif crwv_cds is not None and crwv_cds >= CRWV_CDS_ELEVATED_BP:
                cred_ded = max(cred_ded, 1)
                risk_flags.append(f"**NEOCLOUD CREDIT OVERHANG (`CRWV CDS {crwv_cds:,.0f} bp`)**")
            if "CAUTIOUS / NO NEW NEOCLOUD ADDS" in c_dir:
                cap_veto = True
                risk_flags.append("**CREDIT DIRECTIVE: `CAUTIOUS / NO NEW NEOCLOUD ADDS`**")
        elif credit_exp == "dc_offtaker":
            orcl_cds = _parse_float(credit.get("orcl_5y_bp", ""))
            if orcl_cds is not None and orcl_cds >= ORCL_CDS_ACUTE_BP:
                cred_ded = max(cred_ded, 2)
                risk_flags.append(f"**OFFTAKER CREDIT ACUTE STRESS (`ORCL CDS {orcl_cds:,.0f} bp`)**")
            elif orcl_cds is not None and orcl_cds >= ORCL_CDS_WATCH_BP:
                cred_ded = max(cred_ded, 1)
                risk_flags.append(f"**OFFTAKER CREDIT OVERHANG (`ORCL CDS {orcl_cds:,.0f} bp`)**")

        if credit_exp != "none" and (
            (hyp5 is not None and hyp5 >= HYPERSCALER_BOND_CONTAGION_BP)
            or "SYSTEMIC HYPERSCALER CONTAGION" in trans_stage
            or st_reg == "HYPERSCALER CONTAGION"
            or "DEFENSIVE / CUT" in c_dir
        ):
            cred_ded = max(cred_ded, 2)
            cap_quarter = True
            risk_flags.append("**SYSTEMIC AI CREDIT CONTAGION / DEFENSIVE DIRECTIVE — quarter-weight cap**")
        if cred_ded > 0:
            score -= cred_ded
            s7_deducted += cred_ded

    gpu = ctx.get("gpu") or {}
    if not (gpu.get("_meta") or {}).get("stale") and eff_profile.get("theme") == "ai_neocloud":
        if gpu.get("collateral_impairment"):
            has_any_signal = True
            score -= 1
            s7_deducted += 1
            cap_half = True
            g_det = []
            if gpu.get("worst_gpu_drift_pct"):
                g_det.append(f"drift {gpu['worst_gpu_drift_pct']}%")
            if gpu.get("worst_list_to_settle_pct"):
                g_det.append(f"List→Settle {gpu['worst_list_to_settle_pct']}%")
            suffix = f" ({', '.join(g_det)})" if g_det else ""
            risk_flags.append(f"**GPU COLLATERAL IMPAIRMENT{suffix} — half-weight cap**")

    # Signal 8: Systematic macro positioning gate (fresh <=7d CSV only; de-duplicated vs Signal 7)
    pos_m = ctx.get("positioning") or {}
    if not (pos_m.get("_meta") or {}).get("stale"):
        pm_reg = pos_m.get("regime") or ""
        pm_sc = _parse_float(pos_m.get("pm_score", ""))
        pm_call = str(pos_m.get("pm_call") or "")
        if pm_reg or pm_sc is not None or pm_call:
            has_any_signal = True
        pm_suffix = f" · PM {int(pm_sc)}" if pm_sc is not None else ""
        is_max_def = (pm_sc is not None and pm_sc <= -10.0) or "MAX DEFENSIVE" in pm_call.upper()
        if pm_reg == "MECHANICAL FLUSH":
            score -= 2
            cap_veto = True
            risk_flags.append(f"**MACRO FLOWS: `MECHANICAL FLUSH`{pm_suffix}**")
        elif pm_reg in ("FRAGILE / TRIGGER CLIFF", "CROWDED / AIR-POCKET"):
            score -= 1
            if is_max_def:
                cap_veto = True
                risk_flags.append(f"**MACRO FLOWS: `{pm_reg}` / `MAX DEFENSIVE`{pm_suffix} — no new adds**")
            else:
                risk_flags.append(f"**MACRO FLOWS: `{pm_reg}`{pm_suffix}**")
        elif pm_reg in ("ASYMMETRIC LONG", "SYSTEMATIC RE-RISKING"):
            score += 1
        if is_max_def:
            cap_veto = True
            if pm_reg not in ("MECHANICAL FLUSH", "FRAGILE / TRIGGER CLIFF", "CROWDED / AIR-POCKET"):
                risk_flags.append(f"**MACRO FLOWS: `MAX DEFENSIVE`{pm_suffix} — no new adds**")
        if pm_sc is not None and pm_sc <= -8.0 and s7_deducted == 0 and pm_reg != "MECHANICAL FLUSH":
            score -= 1

    score = max(-12, min(7, score))
    data_unavailable = not has_any_signal

    # 5 Canonical PM Sizing Directive bands (with hard vetoes & fail-closed guard)
    if data_unavailable:
        directive = "NO NEW ADDS / DATA UNAVAILABLE"
    elif score <= -7 or cap_veto:
        directive = "NO NEW ADDS / MACRO & EVENT VETO"
    elif score <= -4 or cap_quarter:
        directive = "QUARTER WEIGHT / DEFENSIVE (0.25x)"
    elif score <= -1 or cap_half:
        directive = "HALF WEIGHT / TACTICAL ONLY (0.5x)"
    elif score >= 3:
        directive = "FULL WEIGHT / CORE ADD (1.0x)"
    else:
        directive = "STANDARD WEIGHT (0.75x–1.0x)"

    desk_alerts = list(risk_flags) + list(info_notes)
    if data_unavailable:
        desk_alerts = ["Primary technical, options, filing, and macro signals unavailable — fail-closed no new adds"]
    elif not desk_alerts:
        desk_alerts = ["No acute filing, short-crowding, liquidity, or macro-veto flags triggered"]

    return {
        "setup_trend": trend,
        "sizing_directive": directive,
        "sizing_score": score,
        "cap_veto": cap_veto,
        "data_unavailable": data_unavailable,
        "risk_flags": risk_flags,
        "info_notes": info_notes,
        "execution_flags": execution_flags,
        "desk_alerts": desk_alerts,
        "alert_count": len(risk_flags),
    }


def synthesize_stock_scorecard(
    ticker: str,
    positioning: dict[str, str],
    options_flow: dict[str, str],
    filings: list[dict[str, Any]],
    cross_context: dict[str, Any] | None,
    now_date: dt.date,
    *,
    exec_m: dict[str, Any] | None = None,
    earnings_info: dict[str, Any] | None = None,
    insider_signals: dict[str, Any] | None = None,
    profile: dict[str, Any] | None = None,
) -> tuple[str, list[str]]:
    """Backward-compatible wrapper returning (setup_trend, desk_alerts) from evaluate_stock_scorecard."""
    res = evaluate_stock_scorecard(
        ticker,
        positioning,
        options_flow,
        filings,
        cross_context,
        now_date,
        exec_m=exec_m,
        earnings_info=earnings_info,
        insider_signals=insider_signals,
        profile=profile,
    )
    return res["setup_trend"], res["desk_alerts"]


def _parse_optioncharts_date(raw_date: str) -> dt.date | None:
    """Parse OptionCharts dates like 'Dec 24, 2026' or ISO '2026-12-24' into a date object."""
    s = (raw_date or "").strip()
    if not s:
        return None
    for fmt in ("%b %d, %Y", "%B %d, %Y", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    return None


def annotate_options_flow(
    options_flow: dict[str, str],
    ref_date: dt.date | None = None,
) -> dict[str, str]:
    """Derive opt_date_iso, opt_stale (>5d), opt_illiquid (<1,000 contracts), and oi_vs_30d_ratio."""
    out = dict(options_flow)
    opt_d = _parse_optioncharts_date(out.get("opt_date", ""))
    if opt_d is not None:
        out["opt_date_iso"] = opt_d.isoformat()
        if ref_date is not None:
            age = max(0, (ref_date - opt_d).days)
            out["opt_age_days"] = str(age)
            if age > 5:
                out["opt_stale"] = "true"
    vol_n = _parse_human_number(out.get("opt_volume"))
    if vol_n is not None and vol_n < 1000.0:
        out["opt_illiquid"] = "true"
    tot_oi = _parse_human_number(out.get("total_oi"))
    avg_oi = _parse_human_number(out.get("avg_oi_30d"))
    if tot_oi is not None and avg_oi is not None and avg_oi > 0:
        out["oi_vs_30d_ratio"] = f"{tot_oi / avg_oi:.2f}"
    return out


def fetch_options_flow(
    ticker: str,
    *,
    ref_date: dt.date | None = None,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, str]:
    """Fetch daily options volume, put/call ratio, IV, IV rank, and total OI from OptionCharts."""
    out: dict[str, str] = {}
    errors: list[tuple[str, bool]] = []
    try:
        ov_html = http_get(
            f"https://optioncharts.io/options/{urllib.parse.quote(ticker)}", timeout=12
        ).decode("utf-8", errors="replace")
        ov_txt = " ".join(re.sub(r"<[^>]+>", " ", ov_html).split())

        m_vol = re.search(
            r"options\s+(?:have\s+)?traded\s+([\d.,]+[KMB]?)\s+contracts\s+(?:on\s+([A-Za-z]+\s+\d+,\s+\d{4})|so far today),\s+with a put-call ratio of\s+([\d.]+)",
            ov_txt,
            re.IGNORECASE,
        )
        if m_vol:
            out["opt_volume"] = m_vol.group(1)
            out["opt_date"] = m_vol.group(2) or (ref_date.isoformat() if ref_date else "today")
            out["pc_vol_ratio"] = m_vol.group(3)

        m_iv = re.search(
            r"30-day implied volatility is\s+([\d.]+%)\s+with an IV rank of\s+([\d.]+)",
            ov_txt,
            re.IGNORECASE,
        )
        if m_iv:
            out["iv_30d"] = m_iv.group(1)
            out["iv_rank"] = m_iv.group(2)
    except Exception as exc:
        reason, retryable = _classify_fetch_error(exc)
        errors.append((f"overview: {reason}", retryable))
        print(f"[warn] OptionCharts overview unavailable: {exc}", file=sys.stderr)

    try:
        oi_html = http_get(
            f"https://optioncharts.io/open-interest/{urllib.parse.quote(ticker)}", timeout=12
        ).decode("utf-8", errors="replace")
        oi_txt = " ".join(re.sub(r"<[^>]+>", " ", oi_html).split())

        m_oi = re.search(
            r"has\s+([\d.,]+[KMB]?)\s+open option contracts\.\s+Over the past 30 days,\s+open interest averaged\s+([\d.,]+[KMB]?)\s+contracts",
            oi_txt,
            re.IGNORECASE,
        )
        if m_oi:
            out["total_oi"] = m_oi.group(1)
            out["avg_oi_30d"] = m_oi.group(2)

        m_pcoi = re.search(r"put-call open interest ratio was\s+(\d+(?:\.\d+)?)", oi_txt, re.IGNORECASE)
        if m_pcoi:
            out["pc_oi_ratio"] = m_pcoi.group(1)
    except Exception as exc:
        reason, retryable = _classify_fetch_error(exc)
        errors.append((f"open_interest: {reason}", retryable))
        print(f"[warn] OptionCharts open interest unavailable: {exc}", file=sys.stderr)

    if out:
        out = annotate_options_flow(out, ref_date=ref_date)

    if feed_states is not None:
        if out:
            warn_reasons = [r for r, _ in errors]
            if out.get("opt_stale") == "true":
                warn_reasons.append(f"stale_options_date ({out.get('opt_age_days', '?')}d >5d)")
            if out.get("opt_illiquid") == "true":
                warn_reasons.append(f"illiquid_options ({out.get('opt_volume', '?')} contracts <1,000)")
            feed_states["optioncharts_flow"] = make_feed_state(
                "OptionCharts (`IV & OI Flow`)",
                "ok" if not warn_reasons else "degraded",
                as_of=out.get("opt_date_iso") or out.get("opt_date") or "session",
                reason="; ".join(warn_reasons),
                retryable=any(rt for _, rt in errors),
                detail=f"{len(out)} metrics",
            )
        else:
            feed_states["optioncharts_flow"] = make_feed_state(
                "OptionCharts (`IV & OI Flow`)",
                "unavailable",
                reason="; ".join(r for r, _ in errors) if errors else "no_options_data",
                retryable=any(rt for _, rt in errors) if errors else True,
            )
    return out


def fetch_tauric_options(
    ticker: str,
    api_key: str,
    *,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Fetch unsigned options OI walls, Max Pain, 25D Skew & near-expiry unsigned OI-GEX from Tauric API (optional)."""
    return _tauric_fetch_tauric_options(
        ticker, api_key, deps=_make_tauric_deps(), feed_states=feed_states
    )


def check_mspr_staleness(period: str, ref_date: dt.date, max_age_days: int = 60) -> tuple[bool, int | None]:
    """Check whether a Finnhub MSPR 'YYYY-MM' period is older than max_age_days."""
    m = re.match(r"^(\d{4})-(\d{2})$", (period or "").strip())
    if not m:
        return False, None
    yr, mo = int(m.group(1)), int(m.group(2))
    if not (1 <= mo <= 12):
        return False, None
    # Approximate period end as last day of that month
    if mo == 12:
        period_end = dt.date(yr, 12, 31)
    else:
        period_end = dt.date(yr, mo + 1, 1) - dt.timedelta(days=1)
    age = max(0, (ref_date - period_end).days)
    return age > max_age_days, age


def fetch_finnhub_sentiment(
    ticker: str,
    api_key: str,
    now_utc: dt.datetime,
    *,
    skip_analyst: bool = False,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Fetch Wall Street analyst consensus & insider MSPR sentiment from Finnhub free API."""
    out: dict[str, Any] = {}
    if not api_key:
        if feed_states is not None:
            feed_states["finnhub_sentiment"] = make_feed_state(
                "Finnhub (`Analyst & Insider MSPR`)",
                "unavailable",
                reason="not_configured (FINNHUB_API_KEY unset)",
                retryable=False,
            )
        return out

    ref_d = us_market_date(now_utc)
    errors: list[tuple[str, bool]] = []
    if not skip_analyst:
        try:
            rec_url = (
                f"https://finnhub.io/api/v1/stock/recommendation?symbol={urllib.parse.quote(ticker)}"
                f"&token={urllib.parse.quote(api_key)}"
            )
            recs = json.loads(http_get(rec_url, timeout=12).decode("utf-8"))
            if isinstance(recs, list) and recs:
                latest = recs[0]
                out["analyst"] = {
                    "period": latest.get("period", ""),
                    "strong_buy": int(latest.get("strongBuy", 0)),
                    "buy": int(latest.get("buy", 0)),
                    "hold": int(latest.get("hold", 0)),
                    "sell": int(latest.get("sell", 0)),
                    "strong_sell": int(latest.get("strongSell", 0)),
                }
        except Exception as exc:
            reason, retryable = _classify_fetch_error(exc)
            errors.append((f"analyst: {reason}", retryable))
            print(f"[warn] Finnhub analyst recommendations unavailable: {exc}", file=sys.stderr)

    try:
        from_date = (ref_d - dt.timedelta(days=120)).isoformat()
        to_date = ref_d.isoformat()
        ins_url = (
            f"https://finnhub.io/api/v1/stock/insider-sentiment?symbol={urllib.parse.quote(ticker)}"
            f"&from={from_date}&to={to_date}&token={urllib.parse.quote(api_key)}"
        )
        ins = json.loads(http_get(ins_url, timeout=12).decode("utf-8"))
        rows = ins.get("data", []) if isinstance(ins, dict) else []
        if rows:
            latest_ins = sorted(rows, key=lambda r: (r.get("year", 0), r.get("month", 0)))[-1]
            period_s = f"{latest_ins.get('year')}-{int(latest_ins.get('month', 0)):02d}"
            is_stale, age_d = check_mspr_staleness(period_s, ref_d)
            out["insider"] = {
                "period": period_s,
                "mspr": float(latest_ins.get("mspr", 0.0)),
                "change": int(latest_ins.get("change", 0)),
                "stale": is_stale,
                "age_days": age_d,
            }
    except Exception as exc:
        reason, retryable = _classify_fetch_error(exc)
        errors.append((f"insider: {reason}", retryable))
        print(f"[warn] Finnhub insider sentiment unavailable: {exc}", file=sys.stderr)

    if feed_states is not None:
        if out:
            bits = []
            warn_reasons = [r for r, _ in errors]
            if out.get("analyst"):
                bits.append(f"analyst {out['analyst'].get('period', '')}")
            if out.get("insider"):
                bits.append(f"MSPR {out['insider'].get('period', '')}")
                if out["insider"].get("stale"):
                    warn_reasons.append(f"mspr_stale ({out['insider'].get('age_days', '?')}d >60d)")
            feed_states["finnhub_sentiment"] = make_feed_state(
                "Finnhub (`Analyst & Insider MSPR`)",
                "ok" if not warn_reasons else "degraded",
                as_of=(out.get("analyst") or out.get("insider") or {}).get("period", "session"),
                reason="; ".join(warn_reasons),
                retryable=any(rt for _, rt in errors),
                detail=" · ".join(bits),
            )
        else:
            feed_states["finnhub_sentiment"] = make_feed_state(
                "Finnhub (`Analyst & Insider MSPR`)",
                "unavailable",
                reason="; ".join(r for r, _ in errors) if errors else "no_sentiment_returned",
                retryable=any(rt for _, rt in errors) if errors else True,
            )
    return out


def compute_headline_sentiment(items: list[dict[str, Any]]) -> dict[str, Any]:
    """Score direct subject headlines (excluding peer read-throughs) into calibrated bull/bear/neutral counts."""
    bull = bear = neutral = 0
    for item in items:
        if item.get("is_peer_readthrough"):
            continue
        title = item.get("title", "")
        b_hits = len(BULLISH_WORDS.findall(title))
        s_hits = len(BEARISH_WORDS.findall(title))
        if b_hits > s_hits:
            bull += 1
        elif s_hits > b_hits:
            bear += 1
        else:
            neutral += 1
    total = bull + bear + neutral
    if total == 0:
        label = "Neutral"
    elif bull >= bear + 2:
        label = "Bullish"
    elif bear >= bull + 2:
        label = "Bearish"
    elif bull > bear:
        label = "Slightly Bullish"
    elif bear > bull:
        label = "Slightly Bearish"
    else:
        label = "Mixed / Neutral"
    return {"bull": bull, "bear": bear, "neutral": neutral, "label": label}


def _is_iso_date_stale(date_str: str, ref_date: dt.date | None, max_days: int) -> tuple[bool, int | None]:
    if not date_str or ref_date is None:
        return False, None
    age = _csv_row_age_days(date_str, ref_date)
    if age is None:
        return False, None
    return age > max_days, age


def tauric_http_get(path: str, api_key: str, timeout: int = 18) -> bytes:
    """Fetch JSON bytes from api.tauric.ai using Bearer auth with a strict byte bound."""
    return _common_tauric_http_get(path, api_key, timeout=timeout, max_bytes=TAURIC_MAX_BYTES)


def _make_tauric_deps() -> StockTauricFetchDeps:
    """Bind transport at call time so test mocks on monitor_stock.tauric_http_get intercept calls."""
    return StockTauricFetchDeps(
        tauric_http_get=tauric_http_get,
        classify_fetch_error=_classify_fetch_error,
    )


def fetch_tauric_digest(
    ticker: str,
    api_key: str,
    *,
    ref_date: dt.date | None = None,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Fetch Tauric daily security digest (optional; requires TAURIC_API_KEY)."""
    return _tauric_fetch_tauric_digest(
        ticker, api_key, deps=_make_tauric_deps(), ref_date=ref_date, feed_states=feed_states
    )


def fetch_tauric_thesis(
    ticker: str,
    api_key: str,
    *,
    ref_date: dt.date | None = None,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Fetch Tauric live investment thesis (optional; requires TAURIC_API_KEY)."""
    return _tauric_fetch_tauric_thesis(
        ticker, api_key, deps=_make_tauric_deps(), ref_date=ref_date, feed_states=feed_states
    )


def fetch_tauric_analyst(
    ticker: str,
    api_key: str,
    *,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Fetch Tauric analyst consensus & targets (optional; requires TAURIC_API_KEY)."""
    return _tauric_fetch_tauric_analyst(
        ticker, api_key, deps=_make_tauric_deps(), feed_states=feed_states
    )


def fetch_tauric_calendar(
    ticker: str,
    api_key: str,
    *,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Fetch Tauric earnings calendar (optional; requires TAURIC_API_KEY)."""
    return _tauric_fetch_tauric_calendar(
        ticker, api_key, deps=_make_tauric_deps(), feed_states=feed_states
    )


def fetch_tauric_research(
    ticker: str,
    api_key: str,
    *,
    ref_date: dt.date | None = None,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Fetch Tauric research stance (optional; requires TAURIC_API_KEY)."""
    return _tauric_fetch_tauric_research(
        ticker, api_key, deps=_make_tauric_deps(), ref_date=ref_date, feed_states=feed_states
    )


def update_stocks_history_csv(csv_path: Path, row: dict[str, Any]) -> None:
    """Idempotently upsert a (date, ticker) snapshot row into data/stocks-history.csv (sorted by date, ticker)."""
    row_date = str(row.get("date") or "").strip()[:10]
    row_ticker = str(row.get("ticker") or "").strip().upper()
    if not row_date or not row_ticker:
        return

    existing: dict[tuple[str, str], dict[str, str]] = {}
    if csv_path.exists():
        try:
            with csv_path.open("r", encoding="utf-8", newline="") as f:
                for rec in csv.DictReader(f):
                    d_k = (rec.get("date") or "").strip()[:10]
                    t_k = (rec.get("ticker") or "").strip().upper()
                    if d_k and t_k:
                        existing[(d_k, t_k)] = {col: (rec.get(col) or "").strip() for col in STOCK_HISTORY_COLUMNS}
        except Exception as exc:
            print(f"[warn] Could not read existing {csv_path}: {exc}", file=sys.stderr)

    normalized: dict[str, str] = {}
    for col in STOCK_HISTORY_COLUMNS:
        val = row.get(col)
        if val is None or val == "":
            normalized[col] = ""
        elif isinstance(val, float):
            normalized[col] = f"{val:.4f}".rstrip("0").rstrip(".")
        else:
            normalized[col] = str(val).strip()
    normalized["date"] = row_date
    normalized["ticker"] = row_ticker
    existing[(row_date, row_ticker)] = normalized

    ordered = [existing[key] for key in sorted(existing.keys())]
    write_csv_rows(csv_path, STOCK_HISTORY_COLUMNS, ordered)


def load_prior_stock_snapshot(
    csv_path: Path,
    ticker: str,
    current_date: str,
) -> dict[str, Any]:
    """Load prior (< current_date), ~1W (>=5d), ~1M (20-45d/<=60d), ~3M (65-120d/<=150d) snapshots
    plus trailing-365d own-history valuation series for ticker.
    """
    out: dict[str, Any] = {}
    if not csv_path.exists() or not ticker or not current_date:
        return out
    tk = ticker.strip().upper()
    try:
        cur_d = dt.date.fromisoformat(current_date[:10])
    except ValueError:
        return out
    rows: list[tuple[dt.date, dict[str, str]]] = []
    try:
        with csv_path.open("r", encoding="utf-8", newline="") as f:
            for rec in csv.DictReader(f):
                if (rec.get("ticker") or "").strip().upper() != tk:
                    continue
                d_s = (rec.get("date") or "").strip()[:10]
                try:
                    d_obj = dt.date.fromisoformat(d_s)
                except ValueError:
                    continue
                if d_obj < cur_d:
                    rows.append((d_obj, {k: (v or "").strip() for k, v in rec.items() if k}))
    except Exception as exc:
        print(f"[warn] Could not read prior snapshot from {csv_path}: {exc}", file=sys.stderr)
        return out
    if not rows:
        return out
    rows.sort(key=lambda x: x[0])
    out["prev"] = rows[-1][1]
    out["recent_rows"] = [r for _, r in rows[-15:]]
    wow_cands = [r for d_obj, r in rows if (cur_d - d_obj).days >= 5]
    if wow_cands:
        out["wow"] = wow_cands[-1]
    m1_cands = [(d_obj, r) for d_obj, r in rows if 20 <= (cur_d - d_obj).days <= 45]
    if not m1_cands:
        m1_cands = [(d_obj, r) for d_obj, r in rows if 20 <= (cur_d - d_obj).days <= 60]
    if m1_cands:
        out["m1"] = min(m1_cands, key=lambda x: (abs((cur_d - x[0]).days - 30), -x[0].toordinal()))[1]
    m3_cands = [(d_obj, r) for d_obj, r in rows if 65 <= (cur_d - d_obj).days <= 120]
    if not m3_cands:
        m3_cands = [(d_obj, r) for d_obj, r in rows if 65 <= (cur_d - d_obj).days <= 150]
    if m3_cands:
        out["m3"] = min(m3_cands, key=lambda x: (abs((cur_d - x[0]).days - 90), -x[0].toordinal()))[1]

    rows_365 = [r for d_obj, r in rows if (cur_d - d_obj).days <= 365]

    def _pos_series(col: str) -> list[float]:
        vals: list[float] = []
        for r in rows_365:
            v = _parse_float(r.get(col, ""))
            if v is not None and math.isfinite(v) and v > 0:
                vals.append(v)
        return vals

    valuation_rows: list[tuple[str, float | None, float | None, float | None]] = []
    for r in rows_365:
        d_k = (r.get("date") or "").strip()[:10]
        if not d_k:
            continue
        valuation_rows.append(
            (
                d_k,
                _parse_float(r.get("price", "")),
                _parse_float(r.get("fwd_eps", "")),
                _parse_float(r.get("fwd_pe", "")),
            )
        )

    out["history_stats"] = {
        "obs_count": len(rows_365),
        "ev_sales_series": _pos_series("ev_sales"),
        "fwd_pe_series": _pos_series("fwd_pe"),
        "pb_series": _pos_series("pb"),
        "valuation_rows": valuation_rows,
    }
    return out


def compute_earnings_move_diagnostics(
    *,
    mkt_date: dt.date,
    spot_chg_pct: float | None,
    earnings_info: dict[str, Any] | None,
    tauric_options: dict[str, Any] | None,
    exec_m: dict[str, Any],
    prior_snapshot: dict[str, Any] | None,
) -> dict[str, Any]:
    """Compute variance-stripped pre-earnings implied move & post-earnings realized/implied asymmetry.

    Normative spec: docs/specs/stock/execution-vol-options.md §5.4.
    """
    ea = earnings_info or {}
    t_opt = tauric_options or {}
    days_to = ea.get("days_to_earnings")
    label_low = str(ea.get("label") or "").lower()

    front_straddle = t_opt.get("front_straddle_pct")
    front_dte = t_opt.get("front_dte")
    baseline_rv = exec_m.get("rv_1m")

    stripped_live = strip_baseline_straddle_variance(
        front_straddle,
        front_dte,
        baseline_rv,
        earnings_days=1.0,
    )
    pre_earnings_active = (
        isinstance(days_to, int)
        and 0 <= days_to <= 14
        and front_straddle is not None
        and (front_dte is None or front_dte >= days_to)
    )

    post_asym: dict[str, Any] = {"available": False}
    is_post_window = (
        (isinstance(days_to, int) and -3 <= days_to <= 0)
        or "reported yesterday" in label_low
    )
    recent_rows = (
        prior_snapshot.get("recent_rows")
        if isinstance(prior_snapshot, dict)
        else None
    )
    if is_post_window and spot_chg_pct is not None and isinstance(recent_rows, list):
        for prev_r in reversed(recent_rows):
            if not isinstance(prev_r, dict):
                continue
            p_date_s = str(prev_r.get("date") or "")[:10]
            try:
                p_date = dt.date.fromisoformat(p_date_s)
            except ValueError:
                continue
            age = (mkt_date - p_date).days
            if age < 1 or age > 5:
                continue
            p_straddle = _parse_float(prev_r.get("front_straddle_pct", ""))
            if p_straddle is None or p_straddle <= 0:
                continue
            p_dte = _parse_float(prev_r.get("front_dte", ""))
            p_rv = _parse_float(prev_r.get("rv_1m_pct", ""))
            if p_rv is None:
                p_rv = baseline_rv
            post_asym = compute_post_earnings_asymmetry(
                spot_chg_pct,
                p_straddle,
                pre_event_dte=p_dte,
                baseline_rv_ann_pct=p_rv,
                pre_event_date=p_date_s,
            )
            if post_asym.get("available"):
                break

    return {
        "live_stripped": stripped_live,
        "pre_earnings_active": pre_earnings_active,
        "post_asymmetry": post_asym,
    }


def build_stock_history_row(
    *,
    market_date: dt.date,
    ticker: str,
    quote: dict[str, Any] | None,
    positioning: dict[str, str],
    options_flow: dict[str, str],
    exec_m: dict[str, Any],
    tauric_analyst: dict[str, Any] | None,
    setup_trend: str,
    sizing_directive: str = "",
    alert_count: int = 0,
    factor_beta: dict[str, Any] | None = None,
    tauric_options: dict[str, Any] | None = None,
    sec_xbrl: dict[str, Any] | None = None,
    sizing_score: int | None = None,
    earnings_diag: dict[str, Any] | None = None,
    eps_pe_quadrant: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a normalized STOCK_HISTORY_COLUMNS dict for daily snapshot persistence."""
    spot_px = exec_m.get("price") or (quote.get("price") if quote else None) or _parse_float(positioning.get("Price", ""))
    chg_pct = quote.get("change_pct") if (quote and quote.get("change_pct") is not None) else _parse_float(positioning.get("Change", ""))
    mkt_cap = _parse_human_number(positioning.get("Market Cap"))
    ev_val = _parse_human_number(positioning.get("Enterprise Value"))
    sales = _parse_human_number(positioning.get("Sales"))
    ev_sales = round(ev_val / sales, 2) if (ev_val and sales and sales > 0) else None
    if ev_sales is None and ev_val and isinstance(sec_xbrl, dict) and not sec_xbrl.get("fpi_annual_lag"):
        rev_ann = sec_xbrl.get("revenue_ann")
        if rev_ann and rev_ann > 0:
            ev_sales = round(ev_val / rev_ann, 2)
    t_mean = (
        tauric_analyst.get("target_mean")
        if (tauric_analyst and tauric_analyst.get("target_mean") is not None)
        else _parse_float(positioning.get("Target Price", ""))
    )
    t_upside = round(((t_mean / spot_px) - 1.0) * 100.0, 1) if (t_mean and spot_px and spot_px > 0) else None
    fwd_eps = (
        tauric_analyst.get("forward_eps")
        if (tauric_analyst and tauric_analyst.get("forward_eps") is not None)
        else _parse_float(positioning.get("EPS next Y", ""))
    )
    fwd_pe = _parse_float(positioning.get("Forward P/E", ""))
    if fwd_pe is None and spot_px and spot_px > 0 and fwd_eps is not None and fwd_eps > 0:
        fwd_pe = round(spot_px / fwd_eps, 2)

    fb = factor_beta or {}
    fb_spy = fb.get("spy") or {}
    fb_th = fb.get("theme") or {}
    fb_prim = fb.get("primary") or {}
    t_opt = tauric_options or {}
    xb = sec_xbrl or {}

    front_straddle = t_opt.get("front_straddle_pct")
    front_dte = t_opt.get("front_dte")
    if isinstance(earnings_diag, dict) and isinstance(earnings_diag.get("live_stripped"), dict):
        live_stripped = earnings_diag["live_stripped"]
    else:
        live_stripped = strip_baseline_straddle_variance(
            front_straddle,
            front_dte,
            exec_m.get("rv_1m"),
            earnings_days=1.0,
        )
    earn_imp = live_stripped.get("earnings_implied_pct")
    if live_stripped.get("baseline_dominates"):
        earn_imp = None

    quad_val = ""
    if isinstance(eps_pe_quadrant, dict) and eps_pe_quadrant.get("status") in ("OK", "FY_ROLLOVER_GUARD"):
        quad_val = str(eps_pe_quadrant.get("quadrant") or "")

    return {
        "date": market_date.isoformat(),
        "ticker": ticker.upper(),
        "price": round(spot_px, 2) if spot_px is not None else "",
        "change_pct": round(chg_pct, 2) if chg_pct is not None else "",
        "mkt_cap_bn": round(mkt_cap / 1e9, 3) if mkt_cap is not None else "",
        "ev_bn": round(ev_val / 1e9, 3) if ev_val is not None else "",
        "ev_sales": ev_sales if ev_sales is not None else "",
        "fwd_pe": fwd_pe if fwd_pe is not None else "",
        "pb": _parse_float(positioning.get("P/B", "")),
        "sales_qoq_pct": _parse_float(positioning.get("Sales Q/Q", "")),
        "gross_margin_pct": _parse_float(positioning.get("Gross Margin", "")),
        "short_float_pct": _parse_float(positioning.get("Short Float", "")),
        "short_ratio": _parse_float(positioning.get("Short Ratio", "")),
        "rel_vol": exec_m.get("rel_vol") if exec_m.get("rel_vol") is not None else _parse_float(positioning.get("Rel Volume", "")),
        "iv_30d_pct": exec_m.get("iv_30d"),
        "iv_rank": _parse_float(options_flow.get("iv_rank", "")),
        "rv_1m_pct": exec_m.get("rv_1m"),
        "vrp_pct": exec_m.get("vrp"),
        "pc_vol": _parse_float(options_flow.get("pc_vol_ratio", "")),
        "pc_oi": _parse_float(options_flow.get("pc_oi_ratio", "")),
        "target_mean": round(t_mean, 2) if t_mean is not None else "",
        "target_upside_pct": t_upside if t_upside is not None else "",
        "fwd_eps": round(fwd_eps, 4) if fwd_eps is not None else "",
        "setup_trend": setup_trend,
        "sizing_directive": sizing_directive,
        "alert_count": alert_count,
        "beta_60d_spy": fb_spy.get("beta") if fb_spy.get("beta") is not None else "",
        "beta_60d_theme": fb_th.get("beta") if fb_th.get("beta") is not None else "",
        "r2_theme": fb_th.get("r2") if fb_th.get("r2") is not None else "",
        "idio_z_1d": fb_prim.get("idio_z_1d") if fb_prim.get("idio_z_1d") is not None else "",
        "skew_25d_pts": t_opt.get("skew_25d_pts") if t_opt.get("skew_25d_pts") is not None else "",
        "oi_gex_m": t_opt.get("oi_gex_m") if t_opt.get("oi_gex_m") is not None else "",
        "xbrl_cash_m": round(xb["cash"] / 1e6, 1) if xb.get("cash") is not None else "",
        "xbrl_rpo_m": round(xb["rpo"] / 1e6, 1) if xb.get("rpo") is not None else "",
        "xbrl_fcf_m": round(xb["fcf"] / 1e6, 1) if xb.get("fcf") is not None else "",
        "sizing_score": sizing_score if sizing_score is not None else "",
        "front_straddle_pct": round(front_straddle, 2) if isinstance(front_straddle, (int, float)) else "",
        "front_dte": int(front_dte) if isinstance(front_dte, (int, float)) else "",
        "earnings_implied_pct": round(earn_imp, 2) if isinstance(earn_imp, (int, float)) else "",
        "eps_pe_quadrant": quad_val,
    }


def _build_stock_feed_states(
    quote: dict[str, Any] | None,
    positioning: dict[str, str],
    options_flow: dict[str, str],
    filings: list[dict[str, Any]],
    news_items: list[dict[str, Any]],
    tauric_digest: dict[str, Any] | None,
    tauric_thesis: dict[str, Any] | None,
    explicit: dict[str, dict[str, Any]] | None = None,
    *,
    tauric_analyst: dict[str, Any] | None = None,
    tauric_calendar: dict[str, Any] | None = None,
    tauric_research: dict[str, Any] | None = None,
    tauric_ohlcv: dict[str, Any] | None = None,
    tauric_options: dict[str, Any] | None = None,
    sec_xbrl: dict[str, Any] | None = None,
    factor_beta: dict[str, Any] | None = None,
    energy_fuel: dict[str, Any] | None = None,
    sentiment: dict[str, Any] | None = None,
    peer_comps: list[dict[str, Any]] | None = None,
    cross_context: dict[str, Any] | None = None,
    config: StockConfig | None = None,
) -> dict[str, dict[str, Any]]:
    """Merge explicit feed provenance records with baseline derived states for all stock feeds."""
    cfg = config or _default_config()
    fh_key = cfg.finnhub_api_key
    t_key = cfg.tauric_api_key
    lb_hours = cfg.lookback_hours

    states: dict[str, dict[str, Any]] = {}
    if quote:
        states["finnhub_quote"] = make_feed_state(
            "Finnhub (`Quote`)",
            "ok",
            as_of=quote.get("as_of") or "session",
            detail=f"last ${quote['price']:.2f}" if quote.get("price") else "real-time quote",
        )
    else:
        states["finnhub_quote"] = make_feed_state(
            "Finnhub (`Quote`)",
            "unavailable",
            reason="not_configured (FINNHUB_API_KEY unset)" if not fh_key else "no_quote_returned",
            retryable=bool(fh_key),
        )
    states["finviz_positioning"] = make_feed_state(
        "Finviz (`Valuation & Positioning`)",
        "ok" if positioning else "unavailable",
        as_of="session" if positioning else "",
        reason="" if positioning else "empty_or_blocked",
        retryable=not bool(positioning),
        detail=f"{len(positioning)} fields" if positioning else "",
    )
    ohlcv_src_lbl = (
        "Daily OHLCV (`Yahoo Chart $0`)"
        if (isinstance(tauric_ohlcv, dict) and tauric_ohlcv.get("source") == "YahooChart")
        else "Tauric (`Daily OHLCV 260D`)"
    )
    states["tauric_ohlcv"] = make_feed_state(
        ohlcv_src_lbl,
        "ok" if tauric_ohlcv else "unavailable",
        as_of=(tauric_ohlcv.get("as_of") or "live") if tauric_ohlcv else "",
        reason="" if tauric_ohlcv else ("not_configured (TAURIC_API_KEY unset)" if not t_key else "unavailable"),
        retryable=bool(t_key) and not bool(tauric_ohlcv),
        detail=f"{tauric_ohlcv.get('bars', 0)} bars" if tauric_ohlcv else "",
    )
    if factor_beta and factor_beta.get("primary"):
        fb_etfs = [k for k in ("SPY", factor_beta.get("theme_etf")) if k]
        states["factor_benchmarks"] = make_feed_state(
            "Factor Benchmarks (`OLS Beta/R²`)",
            "ok",
            as_of=factor_beta["primary"].get("as_of") or "live",
            detail=", ".join(dict.fromkeys(fb_etfs)),
        )
    states["optioncharts_flow"] = make_feed_state(
        "OptionCharts (`IV & OI Flow`)",
        "ok" if options_flow else "unavailable",
        as_of=options_flow.get("opt_date") or ("session" if options_flow else ""),
        reason="" if options_flow else "no_options_data",
        retryable=not bool(options_flow),
        detail=f"{len(options_flow)} metrics" if options_flow else "",
    )
    states["tauric_options"] = make_feed_state(
        "Tauric (`Options Breakdown & Walls`)",
        "ok" if tauric_options else "unavailable",
        as_of=(tauric_options.get("session_date") or "live") if tauric_options else "",
        reason="" if tauric_options else ("not_configured (TAURIC_API_KEY unset)" if not t_key else "unavailable"),
        retryable=bool(t_key) and not bool(tauric_options),
        detail=f"expiry {tauric_options.get('nearest_expiry', '')}" if tauric_options else "",
    )
    if sec_xbrl:
        states["sec_xbrl"] = make_feed_state(
            "SEC EDGAR (`XBRL Financials`)",
            "degraded" if sec_xbrl.get("fpi_annual_lag") else "ok",
            as_of=sec_xbrl.get("as_of") or "",
            reason="fpi_20f_annual_lag (>180d)" if sec_xbrl.get("fpi_annual_lag") else "",
            retryable=False,
            detail=f"{sec_xbrl.get('form', '')} {sec_xbrl.get('period_label', '')}".strip(),
        )
    states["sec_filings"] = make_feed_state(
        "SEC EDGAR / Finnhub (`Filings`)",
        "ok" if filings else "unavailable",
        as_of=filings[0].get("date", "") if filings else "",
        reason="" if filings else ("cik_unconfigured" if (not cfg.sec_cik and not fh_key) else "no_filings_returned"),
        retryable=not bool(filings) and bool(cfg.sec_cik or fh_key),
        detail=f"{len(filings)} filings" if filings else "",
    )
    sent = sentiment or {}
    if sent.get("analyst") or sent.get("insider"):
        s_bits = []
        if sent.get("analyst"):
            s_bits.append(f"analyst {sent['analyst'].get('period', '')}")
        if sent.get("insider"):
            s_bits.append(f"MSPR {sent['insider'].get('period', '')}")
        states["finnhub_sentiment"] = make_feed_state(
            "Finnhub (`Analyst & Insider MSPR`)",
            "ok",
            as_of=(sent.get("analyst") or sent.get("insider") or {}).get("period", "session"),
            detail=" · ".join(s_bits),
        )
    else:
        states["finnhub_sentiment"] = make_feed_state(
            "Finnhub (`Analyst & Insider MSPR`)",
            "unavailable",
            reason="not_configured (FINNHUB_API_KEY unset)" if not fh_key else "no_sentiment_returned",
            retryable=bool(fh_key),
        )
    if peer_comps:
        states["peer_comps"] = make_feed_state(
            "Finviz Batch (`Peers & Benchmarks`)",
            "ok",
            as_of="session",
            detail=f"{len(peer_comps)} peers",
        )
    else:
        states["peer_comps"] = make_feed_state(
            "Finviz Batch (`Peers & Benchmarks`)",
            "degraded" if not PEER_GROUPS.get(cfg.ticker.upper()) else "unavailable",
            reason="no_peer_group_configured" if not PEER_GROUPS.get(cfg.ticker.upper()) else "no_peer_data",
            retryable=bool(PEER_GROUPS.get(cfg.ticker.upper())),
        )
    ctx = cross_context or {}
    ctx_fresh = [
        k for k in ("gpu", "credit", "fedwatch", "positioning")
        if isinstance(ctx.get(k), dict)
        and not (ctx[k].get("_meta") or {}).get("stale")
        and any(f for f in ctx[k] if f != "_meta")
    ]
    ctx_stale = [
        k for k in ("gpu", "credit", "fedwatch", "positioning")
        if isinstance(ctx.get(k), dict) and (ctx[k].get("_meta") or {}).get("stale")
    ]
    ctx_dates = [
        str((ctx[k].get("_meta") or {}).get("date") or ctx[k].get("date") or "")
        for k in ctx_fresh
    ]
    if ctx_stale:
        states["cross_monitor_csvs"] = make_feed_state(
            "Local Repo CSVs (`Macro Read-Across`)",
            "degraded" if ctx_fresh else "unavailable",
            as_of=max((d for d in ctx_dates if d), default=""),
            reason="stale >7d: " + ", ".join(ctx_stale),
            retryable=False,
            detail=f"{len(ctx_fresh)} fresh" if ctx_fresh else "",
        )
    else:
        states["cross_monitor_csvs"] = make_feed_state(
            "Local Repo CSVs (`Macro Read-Across`)",
            "ok" if ctx_fresh else "unavailable",
            as_of=max((d for d in ctx_dates if d), default=""),
            reason="" if ctx_fresh else "no_fresh_macro_csvs",
            retryable=False,
            detail=f"{len(ctx_fresh)} fresh ({', '.join(ctx_fresh)})" if ctx_fresh else "",
        )
    if energy_fuel:
        states["energy_fuel"] = make_feed_state(
            "Fuel Input (`Henry Hub NG / UNG`)",
            "ok",
            as_of=energy_fuel.get("as_of") or "session",
            detail=(
                f"NG ${energy_fuel['ng_price']:.2f}/MMBtu"
                if energy_fuel.get("ng_price") is not None
                else f"UNG ${energy_fuel.get('ung_price', '—')}"
            ),
        )
    states["tauric_analyst"] = make_feed_state(
        "Tauric (`Analyst Consensus`)",
        "ok" if tauric_analyst else "unavailable",
        as_of="live" if tauric_analyst else "",
        reason="" if tauric_analyst else ("not_configured (TAURIC_API_KEY unset)" if not t_key else "unavailable"),
        retryable=bool(t_key) and not bool(tauric_analyst),
        detail=f"{tauric_analyst.get('num_analysts') or '?'} analysts" if tauric_analyst else "",
    )
    states["tauric_calendar"] = make_feed_state(
        "Tauric (`Earnings Calendar`)",
        "ok" if tauric_calendar else "unavailable",
        as_of="live" if tauric_calendar else "",
        reason="" if tauric_calendar else ("not_configured (TAURIC_API_KEY unset)" if not t_key else "unavailable"),
        retryable=bool(t_key) and not bool(tauric_calendar),
        detail=f"next earnings {tauric_calendar.get('earnings_date', '')}" if tauric_calendar else "",
    )
    if tauric_digest:
        states["tauric_digest"] = make_feed_state(
            "Tauric (`Security Digest`)",
            "ok",
            as_of=tauric_digest.get("digest_date") or tauric_digest.get("generated_at", "")[:10] or "live",
            detail=f"{len(tauric_digest.get('bullets', []))} bullets",
        )
    else:
        states["tauric_digest"] = make_feed_state(
            "Tauric (`Security Digest`)",
            "unavailable",
            reason="not_configured (TAURIC_API_KEY unset)" if not t_key else "unavailable",
            retryable=bool(t_key),
        )
    if tauric_thesis:
        states["tauric_thesis"] = make_feed_state(
            "Tauric (`Live Thesis`)",
            "ok",
            as_of=tauric_thesis.get("generated_at", "")[:10] or "live",
            detail=f"{len(tauric_thesis.get('drivers', []))} drivers · {len(tauric_thesis.get('risks', []))} risks",
        )
    else:
        states["tauric_thesis"] = make_feed_state(
            "Tauric (`Live Thesis`)",
            "unavailable",
            reason="not_configured (TAURIC_API_KEY unset)" if not t_key else "unavailable",
            retryable=bool(t_key),
        )
    states["tauric_research"] = make_feed_state(
        "Tauric (`Research Stance`)",
        "ok" if tauric_research else "unavailable",
        as_of=(tauric_research.get("prepared_for") or tauric_research.get("generated_at", "")[:10] or "live") if tauric_research else "",
        reason="" if tauric_research else ("not_configured (TAURIC_API_KEY unset)" if not t_key else "unavailable"),
        retryable=bool(t_key) and not bool(tauric_research),
        detail=f"stance: {tauric_research['stance'].upper()}" if tauric_research else "",
    )
    states["news_feed"] = make_feed_state(
        "News (`Finnhub / Google RSS`)",
        "ok" if news_items else "degraded",
        as_of=f"{lb_hours}h window",
        reason="" if news_items else "no_matching_headlines",
        retryable=False,
        detail=f"{len(news_items)} headlines" if news_items else "0 headlines",
    )
    if explicit:
        states.update(explicit)
    return states


def _stock_directive_rank(directive: str) -> int | None:
    """Map canonical stock PM Sizing Directive strings to ordinal risk-on ranks for hysteresis."""
    d = (directive or "").upper()
    if "DATA UNAVAILABLE" in d:
        return None
    if "NO NEW ADDS" in d:
        return 0
    if "QUARTER WEIGHT" in d:
        return 1
    if "HALF WEIGHT" in d:
        return 2
    if "STANDARD WEIGHT" in d:
        return 3
    if "FULL WEIGHT" in d:
        return 4
    return None


def compute_pm_weight_guidance(
    scorecard: dict[str, Any],
    exec_m: dict[str, Any],
) -> dict[str, Any]:
    """Compute pre-L1/L2 vol-budgeted single-stock weight guidance and drift deadband."""
    wk_mv = exec_m.get("wk_move_pct")
    iv_30d = exec_m.get("iv_30d")
    rv_1m = exec_m.get("rv_1m")
    ann_floor = 25.0
    sqrt52 = math.sqrt(52.0)

    if isinstance(wk_mv, (int, float)) and wk_mv > 0:
        wk_sigma_pct: float | None = max(float(wk_mv), ann_floor / sqrt52)
    elif (isinstance(iv_30d, (int, float)) and iv_30d > 0) or (
        isinstance(rv_1m, (int, float)) and rv_1m > 0
    ):
        wk_sigma_pct = max(float(iv_30d or 0.0), float(rv_1m or 0.0), ann_floor) / sqrt52
    else:
        wk_sigma_pct = None

    if wk_sigma_pct is None:
        return {
            "available": False,
            "summary_line": "Vol data unavailable — verify RV/IV before sizing (max 10.0% entry / 12.0% trim)",
        }

    w_vol_pct = round(min(100.0 / wk_sigma_pct, 10.0), 1)
    w_starter_pct = round(min(50.0 / wk_sigma_pct, 5.0), 1)
    d = str(scorecard.get("sizing_directive") or "").upper()
    trend = str(scorecard.get("setup_trend") or "").upper()
    core_hold_cap_pct: float | None = None
    if "NO NEW ADDS" in d:
        m_stock = 0.0
        core_hold_cap_pct = round(0.25 * w_vol_pct, 1)
    elif "QUARTER WEIGHT" in d:
        m_stock = 0.25
    elif "HALF WEIGHT" in d:
        m_stock = 0.50
    elif "STANDARD WEIGHT" in d:
        m_stock = 0.75 if ("PULLBACK" in trend or "UNCLASSIFIED" in trend) else 0.85
    elif "FULL WEIGHT" in d:
        m_stock = 1.00
    else:
        m_stock = 0.0

    w_target_pct = round(m_stock * w_vol_pct, 1)
    drift_deadband_pct = round(max(1.0, 0.20 * w_target_pct), 1)
    if core_hold_cap_pct is not None:
        summary_line = (
            f"W_vol **{w_vol_pct:.1f}%** (1σ 1W {wk_sigma_pct:.1f}%) · Target **{w_target_pct:.1f}%** "
            f"(0.00x; core hold cap **{core_hold_cap_pct:.1f}%**) · Starter ≤**{w_starter_pct:.1f}%** · "
            f"Drift band ±**{drift_deadband_pct:.1f}%**"
        )
    else:
        summary_line = (
            f"W_vol **{w_vol_pct:.1f}%** (1σ 1W {wk_sigma_pct:.1f}%) · Target **{w_target_pct:.1f}%** "
            f"({m_stock:.2f}x) · Starter ≤**{w_starter_pct:.1f}%** · Drift band ±**{drift_deadband_pct:.1f}%**"
        )
    return {
        "available": True,
        "wk_sigma_pct": round(wk_sigma_pct, 2),
        "w_vol_pct": w_vol_pct,
        "w_starter_pct": w_starter_pct,
        "m_stock": m_stock,
        "w_target_pct": w_target_pct,
        "core_hold_cap_pct": core_hold_cap_pct,
        "drift_deadband_pct": drift_deadband_pct,
        "summary_line": summary_line,
    }


_STOCK_HYSTERESIS_POLICY = HysteresisPolicy(
    directive_col="sizing_directive",
    score_col="sizing_score",
    band_cutoffs={4: 3.0, 3: 0.0, 2: -3.0, 1: -6.0},
    date_cols=("date", "market_date"),
    confirm_sessions=2,
    freeze_suffix=" (no net-new adds until confirmed)",
    unavailable_note="`FAST DE-RISK (T+0)` (feeds unavailable — freeze adds)",
)


def _compute_stock_analytics_bundle(
    quote: dict[str, Any] | None,
    positioning: dict[str, str],
    options_flow: dict[str, str],
    sentiment: dict[str, Any],
    filings: list[dict[str, Any]],
    now_utc: dt.datetime,
    peer_comps: list[dict[str, Any]] | None = None,
    cross_context: dict[str, Any] | None = None,
    *,
    config: StockConfig | None = None,
    benchmark_etfs: dict[str, dict[str, str]] | None = None,
    tauric_analyst: dict[str, Any] | None = None,
    tauric_calendar: dict[str, Any] | None = None,
    tauric_ohlcv: dict[str, Any] | None = None,
    tauric_options: dict[str, Any] | None = None,
    sec_xbrl: dict[str, Any] | None = None,
    factor_beta: dict[str, Any] | None = None,
    prior_snapshot: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Single-pass computation of all stock execution, fundamental, relative-value, factor & scorecard analytics."""
    cfg = config or _default_config()
    ticker = cfg.ticker
    profile = (cross_context or {}).get("_profile") or cfg.resolved_profile()
    mkt_date = us_market_date(now_utc)

    opt_flow = annotate_options_flow(options_flow, ref_date=mkt_date) if options_flow else {}
    has_verified_opt = bool(opt_flow.get("opt_volume")) or bool(
        isinstance(tauric_options, dict)
        and (
            tauric_options.get("exec_atm_ba_pct") is not None
            or tauric_options.get("front_atm_ba_pct") is not None
            or (tauric_options.get("total_vol") or 0) >= 1000
        )
    )
    if not has_verified_opt:
        opt_flow = {**opt_flow, "opt_unverified": "true"}
    earnings_info = resolve_earnings_event(tauric_calendar, positioning, mkt_date)
    spot_px = quote["price"] if (quote and quote.get("price")) else _parse_float(positioning.get("Price", ""))
    if spot_px is None and isinstance(tauric_ohlcv, dict):
        spot_px = tauric_ohlcv.get("close")

    exec_m = compute_execution_metrics(
        spot_px,
        positioning,
        opt_flow,
        tauric_ohlcv=tauric_ohlcv,
        tauric_options=tauric_options,
        earnings_info=earnings_info,
    )
    insider_signals = extract_insider_signals(
        filings, mkt_date, shs_float=_parse_human_number(positioning.get("Shs Float"))
    )
    fund_health = compute_fundamental_health(spot_px, positioning, profile)
    rel_val = compute_relative_value(
        ticker,
        spot_px,
        positioning,
        peer_comps,
        benchmark_etfs,
        profile,
        sec_xbrl=sec_xbrl,
        tauric_analyst=tauric_analyst,
    )
    ev_sales_raw = compute_ev_sales(positioning)
    cur_ev_sales = _parse_float(ev_sales_raw.rstrip("x")) if ev_sales_raw else rel_val.get("subj_evs")
    cur_fwd_pe = _parse_float(positioning.get("Forward P/E", ""))
    if cur_fwd_pe is None:
        cur_fwd_pe = rel_val.get("subj_fpe")
    cur_fwd_eps = (
        tauric_analyst.get("forward_eps")
        if (tauric_analyst and tauric_analyst.get("forward_eps") is not None)
        else (
            None
            if "%" in (positioning.get("EPS next Y") or "")
            else _parse_float(positioning.get("EPS next Y", ""))
        )
    )
    cur_pb = _parse_float(positioning.get("P/B", ""))
    hist_stats = (prior_snapshot or {}).get("history_stats") if isinstance(prior_snapshot, dict) else None
    own_val = compute_own_valuation_context(
        cur_ev_sales,
        cur_fwd_pe,
        cur_pb,
        hist_stats,
    )
    eps_pe_quadrant = classify_eps_pe_quadrant(
        (hist_stats or {}).get("valuation_rows") or (),
        cur_date=mkt_date.isoformat(),
        cur_price=spot_px,
        cur_fwd_eps=cur_fwd_eps,
        cur_fwd_pe=cur_fwd_pe,
        min_sessions=63,
    )
    spot_chg_pct = (
        quote.get("change_pct")
        if (quote and quote.get("change_pct") is not None)
        else _parse_float(positioning.get("Change", ""))
    )
    earnings_diag = compute_earnings_move_diagnostics(
        mkt_date=mkt_date,
        spot_chg_pct=spot_chg_pct,
        earnings_info=earnings_info,
        tauric_options=tauric_options,
        exec_m=exec_m,
        prior_snapshot=prior_snapshot,
    )
    consensus = reconcile_analyst_consensus(spot_px, positioning, sentiment, tauric_analyst, prior_snapshot)
    scorecard = evaluate_stock_scorecard(
        ticker,
        positioning,
        opt_flow,
        filings,
        cross_context,
        mkt_date,
        exec_m=exec_m,
        earnings_info=earnings_info,
        insider_signals=insider_signals,
        profile=profile,
        sec_xbrl=sec_xbrl,
        factor_beta=factor_beta,
        consensus=consensus,
    )
    trade_expr = recommend_stock_trade_expression(
        scorecard,
        exec_m,
        opt_flow,
        tauric_options=tauric_options,
        factor_beta=factor_beta,
        positioning=positioning,
        ticker=ticker,
    )
    weight_guidance = compute_pm_weight_guidance(scorecard, exec_m)
    prior_rows = prior_snapshot.get("recent_rows") if isinstance(prior_snapshot, dict) else None
    hysteresis_note = replay_hysteresis_note(
        prior_rows,
        session_date=mkt_date.isoformat(),
        current_directive=str(scorecard["sizing_directive"]),
        current_score=float(scorecard["sizing_score"]),
        rank_fn=_stock_directive_rank,
        policy=_STOCK_HYSTERESIS_POLICY,
        fast_derisk=bool(scorecard.get("cap_veto") or scorecard.get("data_unavailable")),
        suppress_freeze_suffix=bool(scorecard.get("cap_veto")),
        unavailable=bool(scorecard.get("data_unavailable")),
    )
    return {
        "cfg": cfg,
        "profile": profile,
        "mkt_date": mkt_date,
        "spot_px": spot_px,
        "opt_flow": opt_flow,
        "earnings_info": earnings_info,
        "exec_m": exec_m,
        "insider_signals": insider_signals,
        "fund_health": fund_health,
        "rel_val": rel_val,
        "own_val": own_val,
        "eps_pe_quadrant": eps_pe_quadrant,
        "earnings_diag": earnings_diag,
        "consensus": consensus,
        "scorecard": scorecard,
        "trade_expression": trade_expr,
        "weight_guidance": weight_guidance,
        "hysteresis_note": hysteresis_note,
    }


def _make_render_deps() -> StockRenderDeps:
    """Bind monitor domain helpers, constants, and Coverage Boundary for rendering."""
    return StockRenderDeps(
        fmt_usd_short=_fmt_usd_short,
        fmt_signed_usd=_fmt_signed_usd,
        fmt_pctl_ord=_fmt_pctl_ord,
        parse_float=_parse_float,
        compute_ev_sales=compute_ev_sales,
        check_mspr_staleness=check_mspr_staleness,
        is_iso_date_stale=_is_iso_date_stale,
        prioritize_catalyst_headlines=prioritize_catalyst_headlines,
        build_coverage_boundary=build_coverage_boundary,
        cross_context_max_age_days=CROSS_CONTEXT_MAX_AGE_DAYS,
        feed_provenance_order=FEED_PROVENANCE_ORDER,
    )


def build_markdown(
    quote: dict[str, Any] | None,
    positioning: dict[str, str],
    options_flow: dict[str, str],
    sentiment: dict[str, Any],
    filings: list[dict[str, Any]],
    news_items: list[dict[str, Any]],
    now_utc: dt.datetime,
    peer_comps: list[dict[str, Any]] | None = None,
    cross_context: dict[str, Any] | None = None,
    *,
    config: StockConfig | None = None,
    benchmark_etfs: dict[str, dict[str, str]] | None = None,
    tauric_digest: dict[str, Any] | None = None,
    tauric_thesis: dict[str, Any] | None = None,
    tauric_analyst: dict[str, Any] | None = None,
    tauric_calendar: dict[str, Any] | None = None,
    tauric_research: dict[str, Any] | None = None,
    tauric_ohlcv: dict[str, Any] | None = None,
    tauric_options: dict[str, Any] | None = None,
    sec_xbrl: dict[str, Any] | None = None,
    factor_beta: dict[str, Any] | None = None,
    energy_fuel: dict[str, Any] | None = None,
    prior_snapshot: dict[str, dict[str, str]] | None = None,
    feed_states: dict[str, dict[str, Any]] | None = None,
    _analytics: dict[str, Any] | None = None,
) -> str:
    bundle = _analytics or _compute_stock_analytics_bundle(
        quote,
        positioning,
        options_flow,
        sentiment,
        filings,
        now_utc,
        peer_comps=peer_comps,
        cross_context=cross_context,
        config=config,
        benchmark_etfs=benchmark_etfs,
        tauric_analyst=tauric_analyst,
        tauric_calendar=tauric_calendar,
        tauric_ohlcv=tauric_ohlcv,
        tauric_options=tauric_options,
        sec_xbrl=sec_xbrl,
        factor_beta=factor_beta,
        prior_snapshot=prior_snapshot,
    )
    cfg = bundle["cfg"]
    ticker, sec_cik, lookback_hours = cfg.ticker, cfg.sec_cik, cfg.lookback_hours
    profile, mkt_date, spot_px = bundle["profile"], bundle["mkt_date"], bundle["spot_px"]
    scorecard, trade_expr = bundle["scorecard"], bundle["trade_expression"]

    now_hkt = now_utc.astimezone(HKT)
    cutoff = now_utc - dt.timedelta(hours=lookback_hours)
    recent = [n for n in news_items if n["published"] and n["published"] >= cutoff]
    showing_fallback = False
    if not recent and news_items:
        recent = news_items[:6]
        showing_fallback = True
    headline_sent = compute_headline_sentiment(recent)

    resolved_states = _build_stock_feed_states(
        quote, positioning, options_flow, filings, news_items, tauric_digest, tauric_thesis,
        explicit=feed_states, tauric_analyst=tauric_analyst, tauric_calendar=tauric_calendar,
        tauric_research=tauric_research, tauric_ohlcv=tauric_ohlcv, tauric_options=tauric_options,
        sec_xbrl=sec_xbrl, factor_beta=factor_beta, energy_fuel=energy_fuel, sentiment=sentiment,
        peer_comps=peer_comps, cross_context=cross_context, config=cfg,
    )

    snapshot_ctx = StockSnapshotContext(
        quote=quote,
        positioning=positioning,
        sentiment=sentiment,
        sec_xbrl=sec_xbrl,
        rel_val=bundle["rel_val"],
        fund_health=bundle["fund_health"],
        exec_m=bundle["exec_m"],
        earnings_info=bundle["earnings_info"],
        opt_flow=bundle["opt_flow"],
        consensus=bundle["consensus"],
        tauric_options=tauric_options,
        factor_beta=factor_beta,
        tauric_analyst=tauric_analyst,
        tauric_digest=tauric_digest,
        spot_px=spot_px,
        mkt_date=mkt_date,
        headline_sent=headline_sent,
        own_val=bundle.get("own_val"),
        insider_signals=bundle.get("insider_signals"),
        profile=profile,
        earnings_diag=bundle.get("earnings_diag"),
        eps_pe_quadrant=bundle.get("eps_pe_quadrant"),
    )
    return render_stock_markdown(
        ticker=ticker,
        sec_cik=sec_cik,
        lookback_hours=lookback_hours,
        company_name=cfg.company_name,
        has_finnhub_key=bool(cfg.finnhub_api_key),
        now_hkt=now_hkt,
        scorecard=scorecard,
        trade_expr=trade_expr,
        weight_guidance=bundle.get("weight_guidance"),
        hysteresis_note=bundle.get("hysteresis_note") or "",
        snapshot_ctx=snapshot_ctx,
        peer_comps=peer_comps,
        cross_context=cross_context,
        energy_fuel=energy_fuel,
        tauric_thesis=tauric_thesis,
        tauric_research=tauric_research,
        filings=filings,
        recent=recent,
        showing_fallback=showing_fallback,
        resolved_states=resolved_states,
        tauric_ohlcv=tauric_ohlcv,
        tauric_calendar=tauric_calendar,
        deps=_make_render_deps(),
    )


def build_coverage_boundary(
    profile: dict[str, Any] | None = None,
    *,
    tauric_ohlcv_active: bool = False,
    ohlcv_source: str = "",
    tauric_options_active: bool = False,
    tauric_analyst_active: bool = False,
    xbrl_fpi_lag: bool = False,
) -> list[str]:
    """Build mode- and sector-aware Coverage Boundary bullets (spec: docs/specs/stock/data-audit-and-paid-roadmap.md)."""
    prof = profile or DEFAULT_TICKER_PROFILE
    theme = prof.get("theme", "general")

    out = [
        "### Coverage Boundary — What Free Public Data Cannot Observe",
        "- **Real-Time Short Borrow Utilization & Cost-to-Borrow (`CTB`) (Lagged):** Public Short Interest updates twice monthly with a ~10–14d settlement lag; live shares-on-loan, borrow-fee spikes, and prime-broker recall squeeze risk require IBKR SLB, ORTEX, or S3 Partners.",
    ]

    if tauric_options_active:
        out.append(
            "- **Signed Options Flow & Dealer Gamma (`GEX`) (Unsigned OI Only):** OptionCharts IV/OI and Tauric Call/Put OI Walls & Max Pain are unsigned (as are near-expiry OI-GEX & 25Δ skew) — they cannot separate customer buy-to-open from sell-to-open direction or confirm true signed dealer gamma-flip strikes (requires paid OPRA / CBOE Open-Close data)."
        )
    else:
        out.append(
            "- **Signed Options Flow & Strike-Level Dealer Gamma (`GEX`) (Unsigned):** OptionCharts volume, IV, and OI do not separate customer buy-to-open from sell-to-open direction or map exact strike-level OI walls / dealer gamma-flip strikes (requires optional Tauric OI breakdown for unsigned walls, or paid OPRA / CBOE Open-Close data for signed GEX)."
        )

    if tauric_ohlcv_active:
        ohlcv_label = "Yahoo Chart (`$0`) 260D split-adjusted OHLCV" if ohlcv_source == "YahooChart" else "Tauric 260D split-adjusted OHLCV"
        out.append(
            f"- **Intraday Microstructure & Order-Book Liquidity (EOD Bars Only):** {ohlcv_label} resolves true close-to-close `21D RV`, overnight gap share, and 60D OLS factor beta/idiosyncratic alpha, but intraday order-book depth, dark-pool institutional block direction, and 15:50 ET MOC auction imbalances remain invisible."
        )
    else:
        out.append(
            "- **Overnight Gap Realized Vol & Dark-Pool Blocks (Range Proxy Only):** In pure `$0` mode, Finviz Parkinson range RV misses overnight earnings/macro gap risk (enable optional `TAURIC_API_KEY` for 260D close-to-close RV), and off-exchange institutional block direction / prime-brokerage pod crowding remain invisible."
        )

    if tauric_analyst_active:
        out.append(
            "- **Daily Estimate Revision Velocity & Buy-Side Whispers (Snapshot Only):** Tauric supplies consensus target dispersion and next-quarter EPS/revenue estimates, but daily FactSet/Visible Alpha NTM revision trajectories, segment KPI consensus, and buy-side whisper expectations are not observable (and third-party AI thesis narratives should always be verified against primary SEC filings)."
        )
    else:
        out.append(
            "- **Consensus Estimate Revision Velocity & Buy-Side Whispers (Snapshot Only):** Finviz/Finnhub report point-in-time consensus ratings and targets rather than daily FactSet/Visible Alpha NTM revision trajectories, segment KPI consensus, or buy-side whisper expectations."
        )

    if xbrl_fpi_lag:
        out.append(
            "- **Foreign Private Issuer (`20-F`) XBRL Cadence (Annual Lag):** Foreign Private Issuers file audited XBRL on annual Form `20-F` rather than quarterly `10-Q` — intra-year quarterly cash burn, debt draws, and backlog updates reside in Form `6-K` exhibits until the next `20-F`."
        )

    sector_bullets = {
        "ai_neocloud": "- **Neocloud Cluster Delivery & Private Credit Covenants (Private):** Hyperscaler GPU cluster delivery milestones, committed MW utilization rates, and private neocloud ABS/warehouse debt covenants remain unobservable between quarterly `6-K`/`10-Q` filings.",
        "ai_power_grid": "- **Interconnection Queues & Behind-the-Meter PPA Terms (Private):** Utility grid-interconnection approvals, factory MW backlog conversion rates, and private hyperscaler PPA pricing terms remain unobservable until formally announced or filed.",
        "ai_semis": "- **Foundry CoWoS Allocation, Custom XPU Tape-Outs & Export Licensing (Private):** TSMC CoWoS wafer allocation shifts, hyperscaler custom ASIC/XPU production ramps, rack-level NVLink/Ethernet attach rates, and sovereign/China export-control licensing volumes are unobservable in free public feeds between quarterly filings and supply-chain checks.",
        "mortgage_fintech": "- **Daily Lock Volumes, Gain-on-Sale (`GOS`) & MSR Marks (Intra-Quarter Lag):** Daily mortgage origination lock run-rates, GOS margin bps, warehouse line utilization, and MSR fair-value mark-to-market shifts are unobservable between quarterly filings.",
    }
    out.append(
        sector_bullets.get(
            theme,
            "- **Private Channel Checks & Intra-Quarter Bookings (Invisible):** Customer channel checks, intra-quarter bookings/churn velocity, and supply-chain lead-time shifts are not observable in free public feeds until quarterly filings.",
        )
    )
    return out


def format_webhook_summary(markdown: str, max_chars: int = 1900) -> str:
    """Build a compact, line-aligned Discord/Slack summary without splitting Markdown tables mid-row."""
    keep_table_keys = (
        "**Last Price**",
        "**Audited XBRL & Cash Quality**",
        "**XBRL Multi-Q Trajectory**",
        "**Execution & Risk Sizing**",
        "**Earnings Calendar**",
        "**Short Interest**",
        "**Options OI & IV**",
        "**Analyst Consensus**",
        "**Analyst Target**",
    )
    out_lines: list[str] = []
    in_sec = False
    in_cat = False
    sec_count = 0
    cat_count = 0

    for raw in markdown.splitlines():
        line = raw.rstrip()
        if line.startswith("## ") or line.startswith("**Setup Trend:") or line.startswith("**PM Sizing Directive:") or line.startswith("> **Desk Alerts:") or line.startswith("> **Trade Expression:") or line.startswith("> **Vol-Budget Weight Guide") or line.startswith("> **Execution Timing Flags:") or line.startswith("> **Tauric Research Stance:") or line.startswith("> **Daily Digest"):
            out_lines.append(line)
            continue
        if line.startswith("| "):
            for key in keep_table_keys:
                if key in line:
                    cells = [c.strip() for c in line.strip("|").split("|")]
                    if len(cells) >= 2:
                        out_lines.append(f"- {cells[0]}: {cells[1]}")
                    break
            continue
        if line.startswith("### SEC EDGAR Filings"):
            in_sec, in_cat = True, False
            continue
        if line.startswith("### News & Catalysts") or line.startswith("### Latest Headlines"):
            in_sec, in_cat = False, True
            continue
        if line.startswith("### "):
            in_sec = in_cat = False
            continue
        if in_sec and line.startswith("- ") and sec_count < 3:
            if sec_count == 0:
                out_lines.append("\n**Recent SEC Filings:**")
            out_lines.append(line)
            sec_count += 1
        elif in_cat and line.startswith("- ") and cat_count < 3:
            if cat_count == 0:
                out_lines.append("\n**Top Headlines:**")
            out_lines.append(line)
            cat_count += 1

    if not out_lines:
        out_lines = [line for line in markdown.splitlines() if line.strip()][:20]

    # Join cleanly on line boundaries within max_chars
    buf: list[str] = []
    used = 0
    suffix = "\n...(trimmed)"
    budget = max(80, max_chars - len(suffix))
    truncated = False
    for ln in out_lines:
        add_len = len(ln) + (1 if buf else 0)
        if used + add_len > budget:
            truncated = True
            break
        buf.append(ln)
        used += add_len
    text = "\n".join(buf)
    if truncated:
        text += suffix
    return text[:max_chars]


def send_webhook(webhook_url: str, markdown: str) -> None:
    """Optionally post a structured, line-clean summary to a Discord or Slack webhook."""
    content = format_webhook_summary(markdown, max_chars=1900)
    _common_send_webhook(webhook_url, content, user_agent=USER_AGENT, timeout=15, max_chars=None)


def _collect_stock_feeds(
    cfg: StockConfig,
    now_utc: dt.datetime,
    mkt_date: dt.date,
    profile: dict[str, Any],
    feed_states: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    def _fetch_finviz_group(
        fs: dict[str, dict[str, Any]],
    ) -> tuple[dict[str, str], list[dict[str, Any]], dict[str, dict[str, str]]]:
        fs_pos: dict[str, dict[str, Any]] = {}
        fs_peers: dict[str, dict[str, Any]] = {}
        positioning = fetch_finviz_positioning(cfg.ticker, feed_states=fs_pos)
        peer_comps = fetch_peer_comps(cfg.ticker, profile=profile, ref_date=mkt_date, feed_states=fs_peers)
        benchmark_etfs = fetch_benchmark_etfs(profile.get("benchmarks") or (), ref_date=mkt_date)
        if benchmark_etfs and "peer_comps" in fs_peers:
            b_list = ", ".join(sorted(benchmark_etfs.keys()))
            prev_det = fs_peers["peer_comps"].get("detail") or ""
            fs_peers["peer_comps"]["detail"] = (
                f"{prev_det} · {len(benchmark_etfs)} benchmarks ({b_list})"
                if prev_det
                else f"{len(benchmark_etfs)} benchmarks ({b_list})"
            )
        fs.update(fs_pos)
        fs.update(fs_peers)
        return positioning, peer_comps, benchmark_etfs

    def _fetch_quote_group(fs: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
        return fetch_quote_finnhub(cfg.ticker, cfg.finnhub_api_key, feed_states=fs)

    def _fetch_options_group(fs: dict[str, dict[str, Any]]) -> dict[str, str]:
        return fetch_options_flow(cfg.ticker, ref_date=mkt_date, feed_states=fs)

    def _fetch_tauric_group(fs: dict[str, dict[str, Any]]) -> dict[str, Any]:
        vals, tauric_fs = collect_feeds_parallel(
            {
                "tauric_ohlcv": lambda sub_fs: fetch_tauric_ohlcv(cfg.ticker, cfg.tauric_api_key, feed_states=sub_fs),
                "tauric_options": lambda sub_fs: fetch_tauric_options(cfg.ticker, cfg.tauric_api_key, feed_states=sub_fs),
                "tauric_digest": lambda sub_fs: fetch_tauric_digest(
                    cfg.ticker, cfg.tauric_api_key, ref_date=mkt_date, feed_states=sub_fs
                ),
                "tauric_thesis": lambda sub_fs: fetch_tauric_thesis(
                    cfg.ticker, cfg.tauric_api_key, ref_date=mkt_date, feed_states=sub_fs
                ),
                "tauric_analyst": lambda sub_fs: fetch_tauric_analyst(cfg.ticker, cfg.tauric_api_key, feed_states=sub_fs),
                "tauric_calendar": lambda sub_fs: fetch_tauric_calendar(cfg.ticker, cfg.tauric_api_key, feed_states=sub_fs),
                "tauric_research": lambda sub_fs: fetch_tauric_research(
                    cfg.ticker, cfg.tauric_api_key, ref_date=mkt_date, feed_states=sub_fs
                ),
            },
            max_workers=4,
        )
        fs.update(tauric_fs)
        return vals

    def _fetch_sec_group(fs: dict[str, dict[str, Any]]) -> tuple[dict[str, Any] | None, list[dict[str, str]]]:
        sec_xbrl = fetch_sec_xbrl_fundamentals(cfg.sec_cik, ref_date=mkt_date, feed_states=fs)
        filings = fetch_sec_filings(
            cfg.ticker,
            cfg.sec_cik,
            limit=5,
            api_key=cfg.finnhub_api_key,
            ref_date=mkt_date,
            feed_states=fs,
        )
        return sec_xbrl, filings

    def _fetch_news_group(fs: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
        return fetch_news(
            cfg.ticker,
            now_utc,
            company_name=cfg.company_name,
            api_key=cfg.finnhub_api_key,
            custom_query=cfg.news_query,
            lookback_hours=cfg.lookback_hours,
            feed_states=fs,
        )

    # Wave 1: 6 distinct host groups (Finviz and SEC stay strictly serialized within their worker)
    w1, w1_fs = collect_feeds_parallel(
        {
            "quote": _fetch_quote_group,
            "finviz": _fetch_finviz_group,
            "options_flow": _fetch_options_group,
            "tauric": _fetch_tauric_group,
            "sec": _fetch_sec_group,
            "news": _fetch_news_group,
        },
        max_workers=6,
    )
    quote = w1["quote"]
    positioning, peer_comps, benchmark_etfs = w1["finviz"]
    options_flow = w1["options_flow"]
    tauric_res = w1["tauric"]
    tauric_ohlcv = tauric_res["tauric_ohlcv"]
    tauric_options = tauric_res["tauric_options"]
    tauric_digest = tauric_res["tauric_digest"]
    tauric_thesis = tauric_res["tauric_thesis"]
    tauric_analyst = tauric_res["tauric_analyst"]
    tauric_calendar = tauric_res["tauric_calendar"]
    tauric_research = tauric_res["tauric_research"]
    sec_xbrl, filings = w1["sec"]
    news = w1["news"]

    # Wave 2: dependent tail tasks (sentiment depends on tauric_analyst; factor_beta on tauric_ohlcv; energy on benchmark_etfs)
    def _fetch_sentiment_group(fs: dict[str, dict[str, Any]]) -> dict[str, Any]:
        return fetch_finnhub_sentiment(
            cfg.ticker,
            cfg.finnhub_api_key,
            now_utc,
            skip_analyst=bool(tauric_analyst),
            feed_states=fs,
        )

    def _fetch_factor_beta_group(fs: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
        if isinstance(tauric_ohlcv, dict) and tauric_ohlcv.get("close_series"):
            fb_syms = ("SPY", str(profile.get("factor_benchmark") or "QQQ"))
            bench_ohlcv = fetch_benchmark_ohlcv_series(
                fb_syms,
                cfg.tauric_api_key,
                ref_date=mkt_date,
                feed_states=fs,
            )
            return compute_factor_beta_alpha(tauric_ohlcv, bench_ohlcv, profile)
        return None

    def _fetch_energy_group(fs: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
        if "energy" in (profile.get("macro_links") or ()):
            return fetch_natgas_fuel_context(
                cfg.tauric_api_key,
                benchmark_etfs=benchmark_etfs,
                ref_date=mkt_date,
                feed_states=fs,
            )
        return None

    w2, w2_fs = collect_feeds_parallel(
        {
            "sentiment": _fetch_sentiment_group,
            "factor_beta": _fetch_factor_beta_group,
            "energy_fuel": _fetch_energy_group,
        },
        max_workers=3,
    )
    sentiment = w2["sentiment"]
    factor_beta = w2["factor_beta"]
    energy_fuel = w2["energy_fuel"]

    fs_cross: dict[str, dict[str, Any]] = {}
    cross_context = load_cross_monitor_context(
        cfg.ticker,
        ref_date=mkt_date,
        profile=profile,
        feed_states=fs_cross,
    )

    feed_states.update(w1_fs)
    feed_states.update(w2_fs)
    feed_states.update(fs_cross)

    return {
        "quote": quote,
        "positioning": positioning,
        "options_flow": options_flow,
        "tauric_ohlcv": tauric_ohlcv,
        "tauric_options": tauric_options,
        "tauric_digest": tauric_digest,
        "tauric_thesis": tauric_thesis,
        "tauric_analyst": tauric_analyst,
        "tauric_calendar": tauric_calendar,
        "tauric_research": tauric_research,
        "sentiment": sentiment,
        "sec_xbrl": sec_xbrl,
        "filings": filings,
        "news": news,
        "peer_comps": peer_comps,
        "benchmark_etfs": benchmark_etfs,
        "factor_beta": factor_beta,
        "energy_fuel": energy_fuel,
        "cross_context": cross_context,
    }


def run_stock_monitor(
    cfg: StockConfig,
    *,
    output_path: Path | str | None = None,
    history_csv: Path | str | None = None,
    now_utc: dt.datetime | None = None,
    webhook_url: str = "",
) -> str:
    """Execute one stock monitor run in-process (reusable by watchlist orchestrator) and return Markdown."""
    ts_utc = now_utc if now_utc is not None else dt.datetime.now(dt.timezone.utc)
    mkt_date = us_market_date(ts_utc)
    feed_states: dict[str, dict[str, Any]] = {}
    profile = cfg.resolved_profile()
    feeds = _collect_stock_feeds(cfg, ts_utc, mkt_date, profile, feed_states)

    prior_snapshot = (
        load_prior_stock_snapshot(Path(history_csv), cfg.ticker, mkt_date.isoformat())
        if history_csv
        else None
    )

    # Single-pass analytics computation shared by Markdown rendering & history CSV persistence
    analytics = _compute_stock_analytics_bundle(
        feeds["quote"],
        feeds["positioning"],
        feeds["options_flow"],
        feeds["sentiment"],
        feeds["filings"],
        ts_utc,
        peer_comps=feeds["peer_comps"],
        cross_context=feeds["cross_context"],
        config=cfg,
        benchmark_etfs=feeds["benchmark_etfs"],
        tauric_analyst=feeds["tauric_analyst"],
        tauric_calendar=feeds["tauric_calendar"],
        tauric_ohlcv=feeds["tauric_ohlcv"],
        tauric_options=feeds["tauric_options"],
        sec_xbrl=feeds["sec_xbrl"],
        factor_beta=feeds["factor_beta"],
        prior_snapshot=prior_snapshot,
    )

    md = build_markdown(
        feeds["quote"],
        feeds["positioning"],
        feeds["options_flow"],
        feeds["sentiment"],
        feeds["filings"],
        feeds["news"],
        ts_utc,
        peer_comps=feeds["peer_comps"],
        cross_context=feeds["cross_context"],
        config=cfg,
        benchmark_etfs=feeds["benchmark_etfs"],
        tauric_digest=feeds["tauric_digest"],
        tauric_thesis=feeds["tauric_thesis"],
        tauric_analyst=feeds["tauric_analyst"],
        tauric_calendar=feeds["tauric_calendar"],
        tauric_research=feeds["tauric_research"],
        tauric_ohlcv=feeds["tauric_ohlcv"],
        tauric_options=feeds["tauric_options"],
        sec_xbrl=feeds["sec_xbrl"],
        factor_beta=feeds["factor_beta"],
        energy_fuel=feeds["energy_fuel"],
        prior_snapshot=prior_snapshot,
        feed_states=feed_states,
        _analytics=analytics,
    )

    if history_csv:
        hist_row = build_stock_history_row(
            market_date=mkt_date,
            ticker=cfg.ticker,
            quote=feeds["quote"],
            positioning=feeds["positioning"],
            options_flow=analytics["opt_flow"],
            exec_m=analytics["exec_m"],
            tauric_analyst=feeds["tauric_analyst"],
            setup_trend=analytics["scorecard"]["setup_trend"],
            sizing_directive=analytics["scorecard"]["sizing_directive"],
            alert_count=analytics["scorecard"]["alert_count"],
            factor_beta=feeds["factor_beta"],
            tauric_options=feeds["tauric_options"],
            sec_xbrl=feeds["sec_xbrl"],
            sizing_score=analytics["scorecard"]["sizing_score"],
            earnings_diag=analytics.get("earnings_diag"),
            eps_pe_quadrant=analytics.get("eps_pe_quadrant"),
        )
        update_stocks_history_csv(Path(history_csv), hist_row)

    if output_path:
        emit_report_output(md, output_path)

    dispatch_webhook_safe(webhook_url, md, sender=send_webhook)

    return md


def main() -> int:
    parser = argparse.ArgumentParser(description="Daily stock positioning, flow, sentiment, SEC & news monitor")
    parser.add_argument("--output", "-o", help="Write markdown report to file")
    parser.add_argument("--history-csv", help="Upsert daily snapshot row into CSV (e.g. data/stocks-history.csv)")
    parser.add_argument("--ticker", help="Override MONITOR_TICKER")
    parser.add_argument("--company", help="Override COMPANY_NAME")
    parser.add_argument("--cik", help="Override SEC_CIK")
    args = parser.parse_args()

    cfg = config_from_env(ticker=args.ticker, company_name=args.company, sec_cik=args.cik)
    md = run_stock_monitor(
        cfg,
        output_path=None,
        history_csv=args.history_csv,
        webhook_url=os.getenv("ALERT_WEBHOOK_URL", "").strip(),
    )
    emit_report_output(md, args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
