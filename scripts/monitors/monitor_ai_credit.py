#!/usr/bin/env python3
"""
Daily AI Credit Stress Monitor (ORCL, CRWV & Hyperscaler 5Y CDS + Cash Bond Spreads)

Fetches daily 5-year CDS settlement spreads for Oracle (ORCL), CoreWeave (CRWV),
and AI/Tech credit peers from Gloom Data public credit pages, fetches daily
corporate cash bond EOD yields for CRWV, ORCL, META, AMZN, GOOG, and MSFT from
FINRA TRACE and computes G-spreads against the official interpolated U.S.
Treasury daily par yield curve, appends to a historical CSV, generates a
dual-panel SVG trend chart, pulls recent AI credit news headlines via Google
News RSS, and writes a Markdown briefing.

Uses locked Python 3.12 runtime dependencies via `scripts/common/` (`httpx`, `tenacity`, `pydantic`, `beautifulsoup4`, `jinja2`).
"""

from __future__ import annotations

import argparse
import bisect
import csv
import datetime as dt
import io
import json
import math
import os
import re
import statistics
import sys
import time
import urllib.error
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts.common.adapters.finviz import fetch_finviz_screener_views
from scripts.common.adapters.gloom import GloomCdsSnapshot
from scripts.common.adapters.html_parsers import (
    extract_html_tables,
    extract_jsonld_scripts,
)
from scripts.common.adapters.rss import build_google_news_rss_url, parse_rss_feed
from scripts.common.core_analysis.credit_oas import compute_ladder_spreads
from scripts.common.core_analysis.hysteresis import HysteresisPolicy, replay_hysteresis_note
from scripts.common.core_analysis.macro_plumbing import evaluate_software_private_credit_spillover
from scripts.common.core_analysis.move import summarize_move
from scripts.common.core_analysis.parsing import clean_text as _clean_text
from scripts.common.core_analysis.parsing import parse_float as _common_parse_float
from scripts.common.core_analysis.thresholds import (
    CROSS_CONTEXT_MAX_AGE_DAYS,
    CRWV_CDS_ACUTE_BP,
    CRWV_CDS_ELEVATED_BP,
    ORCL_CDS_ACUTE_BP,
    ORCL_CDS_ELEVATED_BP,
    REAL_10Y_STRESS_PCT,
    US10Y_SQUEEZE_PCT,
)
from scripts.common.core_analysis.time_utils import HKT, iso_date_age_days, us_market_date
from scripts.common.io.csv_history import (
    find_prior_csv_value,
    load_csv_by_date,
    load_dated_csv_rows,
    write_csv_rows,
)
from scripts.common.io.monitor_io import emit_report_output
from scripts.common.tauric.client import TAURIC_MAX_BYTES
from scripts.common.tauric.client import parse_tauric_http_error as _common_parse_tauric_http_error
from scripts.common.tauric.client import tauric_http_get as _common_tauric_http_get
from scripts.common.tauric.feeds import (
    TAURIC_OAS_HISTORY_COLS as _TAURIC_OAS_HISTORY_COLS,
)
from scripts.common.tauric.feeds import (
    fetch_tauric_credit_ladder as _common_fetch_tauric_credit_ladder,
)
from scripts.common.tauric.feeds import (
    fetch_tauric_ohlcv_tape,
    tauric_credit_ladder,
    tauric_move_observations,
)
from scripts.common.tauric.feeds import (
    parse_tauric_oas_observations as parse_tauric_oas_observations,
)
from scripts.common.tauric.feeds import (
    series_calendar_delta as _series_calendar_delta,  # noqa: F401  # retained for test seam
)
from scripts.common.transport.concurrency import collect_feeds_parallel
from scripts.common.transport.errors import is_http_auth_or_blocked
from scripts.common.transport.feed_state import classify_fetch_error as _common_classify_fetch_error
from scripts.common.transport.feed_state import make_feed_state
from scripts.common.transport.http import http_get_bytes as _common_http_get_bytes
from scripts.common.transport.http import http_get_text as _common_http_get_text
from scripts.monitors.ai_credit.render import (
    AiCreditRenderDeps,
    AiCreditReportContext,
    fmt_bp,
    fmt_chg,
    generate_svg_chart,
    render_ai_credit_markdown,
)

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
)
SEC_DEFAULT_USER_AGENT = "IbkrPortfolioAnalyzer contact@ibkr-analyzer.local"
SEC_DEBT_ISSUERS: Tuple[Tuple[str, str, str], ...] = (
    ("ORCL", "Oracle", "0001341439"),
    ("CRWV", "CoreWeave", "0001769628"),
)

TAURIC_API_KEY = os.getenv("TAURIC_API_KEY", "").strip()
TAURIC_CREDIT_THESIS_TICKERS = ("CRWV", "ORCL")
CREDIT_OAS_RATINGS = ("AAA", "AA", "A", "BBB", "BB", "B", "CCC")
TAURIC_OAS_MAX_AGE_DAYS = 7
TAURIC_THESIS_MAX_AGE_DAYS = 30
CDS_STALE_MAX_AGE_DAYS = 5
UST_STALE_MAX_AGE_DAYS = 5

FEED_PROVENANCE_ORDER = (
    "gloom_cds",
    "finra_trace",
    "ust_curve",
    "finviz_proxies",
    "sec_edgar_debt",
    "sec_xbrl_fundamentals",
    "fedwatch_csv",
    "gpu_rent_csv",
    "tauric_credit_oas",
    "tauric_thesis_crwv",
    "tauric_thesis_orcl",
    "news_rss",
)


@dataclass(frozen=True)
class AiCreditConfig:
    """Immutable per-run AI Credit monitor configuration (spec: docs/specs/ai-credit/architecture-provenance.md)."""

    tauric_api_key: str = ""
    sec_user_agent: str = SEC_DEFAULT_USER_AGENT
    history_path: Path = Path("data/ai-credit-history.csv")
    chart_path: Path = Path("data/ai-credit-trend.svg")
    fedwatch_csv_path: Path = Path("data/fedwatch-history.csv")
    gpu_csv_path: Path = Path("data/gpu-rent-history.csv")
    gpu_index_csv_path: Path = Path("data/gpu-market-index.csv")


def config_from_env(
    *,
    tauric_api_key: Optional[str] = None,
    sec_user_agent: Optional[str] = None,
    history_path: Optional[Path] = None,
    chart_path: Optional[Path] = None,
    fedwatch_csv_path: Optional[Path] = None,
    gpu_csv_path: Optional[Path] = None,
    gpu_index_csv_path: Optional[Path] = None,
) -> AiCreditConfig:
    """Build an immutable AiCreditConfig reading live env vars (never freezing import-time globals)."""
    t_key = (
        tauric_api_key.strip()
        if tauric_api_key is not None
        else os.getenv("TAURIC_API_KEY", TAURIC_API_KEY).strip()
    )
    sec_ua = (
        sec_user_agent.strip()
        if sec_user_agent is not None
        else os.getenv("SEC_USER_AGENT", SEC_DEFAULT_USER_AGENT).strip() or SEC_DEFAULT_USER_AGENT
    )
    return AiCreditConfig(
        tauric_api_key=t_key,
        sec_user_agent=sec_ua,
        history_path=history_path or Path("data/ai-credit-history.csv"),
        chart_path=chart_path or Path("data/ai-credit-trend.svg"),
        fedwatch_csv_path=fedwatch_csv_path or Path("data/fedwatch-history.csv"),
        gpu_csv_path=gpu_csv_path or Path("data/gpu-rent-history.csv"),
        gpu_index_csv_path=gpu_index_csv_path or Path("data/gpu-market-index.csv"),
    )


GLOOM_URLS = {
    "ORCL": "https://gloom.sh/credit/oracle-cds",
    "CRWV": "https://gloom.sh/credit/coreweave-cds",
    "META": "https://gloom.sh/credit/meta-cds",
    "GOOG": "https://gloom.sh/credit/alphabet-cds",
    "AMZN": "https://gloom.sh/credit/amazon-cds",
    "MSFT": "https://gloom.sh/credit/microsoft-cds",
    "F": "https://gloom.sh/credit/ford-cds",
    "SFTBY": "https://gloom.sh/credit/softbank-cds",
    "NVDA": "https://gloom.sh/credit/nvidia-cds",
    "AVGO": "https://gloom.sh/credit/broadcom-cds",
}

FINRA_TRACE_URL = (
    "https://services-dynarep.ddwa.finra.org/public/reporting/v2/data/group/"
    "FixedIncomeMarket/name"
)
FINRA_ORIGIN = "https://www.finra.org"
FINRA_REFERER = "https://www.finra.org/finra-data/fixed-income/corp-and-agency/trade"

UST_TENORS: List[Tuple[float, str]] = [
    (1 / 12, "1 Mo"),
    (2 / 12, "2 Mo"),
    (3 / 12, "3 Mo"),
    (6 / 12, "6 Mo"),
    (1.0, "1 Yr"),
    (2.0, "2 Yr"),
    (3.0, "3 Yr"),
    (5.0, "5 Yr"),
    (7.0, "7 Yr"),
    (10.0, "10 Yr"),
    (20.0, "20 Yr"),
    (30.0, "30 Yr"),
]

HYPERSCALER_TICKERS = ("META", "AMZN", "GOOG", "MSFT")
CDS_ISSUERS = ("ORCL", "CRWV", "META", "GOOG", "AMZN", "MSFT", "F")
EXTENDED_CDS_ISSUERS = ("SFTBY", "NVDA", "AVGO")
ALL_CDS_ISSUERS = CDS_ISSUERS + EXTENDED_CDS_ISSUERS

BENCHMARK_BONDS_FRONT: Dict[str, Dict[str, str]] = {
    "CRWV": {"cusip": "21873SAB4", "label": "9.25% Jun '30", "maturity": "2030-06-01", "name": "CoreWeave", "note": "144A ~3.5Y"},
    "ORCL": {"cusip": "68389XCY9", "label": "4.80% Aug '28", "maturity": "2028-08-03", "name": "Oracle", "note": "~2Y"},
}

BENCHMARK_BONDS_CONVERT: Dict[str, Dict[str, str]] = {
    "CRWV_CV": {"cusip": "21873SAE8", "label": "1.75% Dec '31 Conv", "maturity": "2031-12-01", "name": "CoreWeave Conv", "note": "Convertible"},
}

BENCHMARK_BONDS_5Y: Dict[str, Dict[str, str]] = {
    "CRWV": {"cusip": "21873SAG3", "label": "9.75% Oct '31", "maturity": "2031-10-01", "name": "CoreWeave", "note": "144A HoldCo Unsec"},
    "ORCL": {"cusip": "68389XED3", "label": "7.45% Nov '31", "maturity": "2031-11-04", "name": "Oracle", "note": "Sr Unsec"},
    "META": {"cusip": "30303MAM4", "label": "5.85% Nov '31", "maturity": "2031-11-15", "name": "Meta", "note": ""},
    "AMZN": {"cusip": "023135EC6", "label": "4.80% Jul '31", "maturity": "2031-07-09", "name": "Amazon", "note": ""},
    "GOOG": {"cusip": "02079KCQ8", "label": "4.875% Aug '31", "maturity": "2031-08-15", "name": "Alphabet", "note": ""},
    "MSFT": {"cusip": "594918DB7", "label": "5.20% Nov '31", "maturity": "2031-11-03", "name": "Microsoft", "note": ""},
}

BENCHMARK_BONDS_10Y: Dict[str, Dict[str, str]] = {
    "ORCL": {"cusip": "68389XEF8", "label": "8.00% Feb '37", "maturity": "2037-02-04", "name": "Oracle"},
    "META": {"cusip": "30303MAP7", "label": "6.55% Nov '36", "maturity": "2036-11-15", "name": "Meta"},
    "AMZN": {"cusip": "023135EE2", "label": "5.30% Jul '36", "maturity": "2036-07-09", "name": "Amazon"},
    "GOOG": {"cusip": "02079KCS4", "label": "5.45% Aug '36", "maturity": "2036-08-15", "name": "Alphabet"},
    "MSFT": {"cusip": "594918DD3", "label": "5.55% Nov '36", "maturity": "2036-11-03", "name": "Microsoft"},
}

BENCHMARK_BONDS_ECOSYSTEM: Dict[str, Dict[str, str]] = {
    "GEV": {"cusip": "36828AAA9", "label": "4.25% Feb '31", "maturity": "2031-02-04", "name": "GE Vernova", "segment": "AI Power Equip", "note": "Grid/Turbines"},
    "CEG": {"cusip": "210385AK6", "label": "5.00% Feb '31", "maturity": "2031-02-01", "name": "Constellation Energy", "segment": "AI Nuclear IPP", "note": "Baseload Power"},
    "VST": {"cusip": "92840VBA9", "label": "5.00% Apr '31", "maturity": "2031-04-30", "name": "Vistra", "segment": "AI Power IPP", "note": "Nuclear/Gas IPP"},
    "TLN": {"cusip": "87422VAQ1", "label": "6.125% May '31", "maturity": "2031-05-01", "name": "Talen Energy", "segment": "AI Nuclear HY", "note": "AWS Nuclear PPA"},
    "EQIX": {"cusip": "29444UBU9", "label": "3.90% Apr '32", "maturity": "2032-04-15", "name": "Equinix", "segment": "IG DC REIT", "note": "Colocation REIT"},
    "DLR": {"cusip": "25389JAU0", "label": "3.60% Jul '29", "maturity": "2029-07-01", "name": "Digital Realty", "segment": "IG DC REIT", "note": "Hyperscale REIT"},
    "OBDC": {"cusip": "69121KAL8", "label": "6.30% Aug '31", "maturity": "2031-08-15", "name": "Blue Owl Cap Corp", "segment": "Private Credit BDC", "note": "AI SPV Lender"},
    "ARCC": {"cusip": "04010LBK8", "label": "5.50% Sep '30", "maturity": "2030-09-01", "name": "Ares Capital", "segment": "Private Credit BDC", "note": "Broad BDC Peer"},
}

CREDIT_EQUITY_STOCKS: List[Tuple[str, str, str]] = [
    ("CRWV", "CoreWeave", "Neocloud Issuer (vs. 5Y CDS/Bond)"),
    ("ORCL", "Oracle", "AI Cloud Issuer (vs. 5Y CDS/Bond)"),
    ("NBIS", "Nebius", "Watchlist Neocloud Read-Through"),
    ("BE", "Bloom Energy", "Watchlist AI Power Offtaker"),
    ("EROC", "ERock, Inc.", "Watchlist AI Power Offtaker"),
    ("OWL", "Blue Owl Capital", "Private Credit AI DC SPV Lender"),
    ("OBDC", "Blue Owl Cap Corp", "Private Credit BDC"),
    ("EQIX", "Equinix", "IG Data-Center REIT Funding"),
    ("DLR", "Digital Realty", "IG Data-Center REIT Funding"),
    ("CEG", "Constellation Energy", "AI Nuclear IPP"),
    ("VST", "Vistra", "AI Power IPP"),
    ("TLN", "Talen Energy", "AI Nuclear DC PPA"),
]

CREDIT_MARKET_ETFS: List[Tuple[str, str, str]] = [
    ("LQD", "US IG Corporate", "Broad IG Credit Beta"),
    ("HYG", "US High Yield", "Broad HY Credit Beta"),
    ("BKLN", "Senior Lev Loans", "Floating-Rate Leveraged Loan Market"),
    ("BIZD", "Private Credit BDCs", "Private Credit / Direct Lending Health"),
    ("IGV", "iShares Software", "Software → Private-Credit Spillover Proxy"),
]

# Backward-compatible 46-column CSV schema (first 38 columns unchanged for downstream consumers)
HISTORY_FIELDS = [
    "date",
    "orcl_5y_bp",
    "crwv_5y_bp",
    "sftby_5y_bp",
    "nvda_5y_bp",
    "avgo_5y_bp",
    "meta_5y_bp",
    "goog_5y_bp",
    "msft_5y_bp",
    "amzn_5y_bp",
    "crwv_bond_5y_bp",
    "orcl_bond_5y_bp",
    "meta_bond_5y_bp",
    "amzn_bond_5y_bp",
    "goog_bond_5y_bp",
    "msft_bond_5y_bp",
    "hyperscaler_bond_5y_bp",
    "orcl_bond_10y_bp",
    "meta_bond_10y_bp",
    "amzn_bond_10y_bp",
    "goog_bond_10y_bp",
    "msft_bond_10y_bp",
    "hyperscaler_bond_10y_bp",
    "ford_5y_bp",
    "orcl_bond_2y_bp",
    "crwv_bond_3y_bp",
    # Append-safe v3 columns (27..38)
    "crwv_bond_5y_px",
    "orcl_bond_5y_px",
    "crwv_conv_px",
    "orcl_5s10s_bp",
    "crwv_excess_basis_bp",
    "orcl_ford_prem_bp",
    "tauric_bbb_oas_bp",
    "tauric_b_oas_bp",
    "tauric_ccc_oas_bp",
    "stress_regime",
    "credit_stress_score",
    "desk_directive",
    # Append-safe v4 columns (39..47)
    "eqix_bond_5y_bp",
    "dlr_bond_5y_bp",
    "ceg_bond_5y_bp",
    "vst_bond_5y_bp",
    "tln_bond_5y_bp",
    "obdc_bond_5y_bp",
    "arcc_bond_5y_bp",
    "tauric_aa_oas_bp",
    "transmission_stage",
]

PEER_NAME_MAP = {
    "coreweave": ("CRWV", "CoreWeave", "Neocloud"),
    "softbank": ("SFTBY", "SoftBank", "AI HoldCo"),
    "oracle": ("ORCL", "Oracle", "AI Cloud / DB"),
    "ford": ("F", "Ford (Non-AI BBB-/BB+)", "Non-AI Benchmark"),
    "broadcom": ("AVGO", "Broadcom", "AI Semis"),
    "intel": ("INTC", "Intel", "Semis"),
    "nvidia": ("NVDA", "NVIDIA", "AI Semis"),
    "meta": ("META", "Meta", "Hyperscaler"),
    "alphabet": ("GOOGL", "Alphabet", "Hyperscaler"),
    "amazon": ("AMZN", "Amazon", "Hyperscaler"),
    "apple": ("AAPL", "Apple", "Big Tech"),
    "microsoft": ("MSFT", "Microsoft", "Hyperscaler"),
}


def http_get(url: str, timeout: int = 20) -> str:
    return _common_http_get_text(url, timeout=timeout, user_agent=USER_AGENT, errors="ignore")


def parse_float(val: object) -> Optional[float]:
    return _common_parse_float(val, strip_tokens=(",", "bp", "%"), regex_extract=True)


def parse_gloom_date(raw: str) -> Optional[str]:
    raw = raw.strip()
    for fmt in ("%d %b %Y", "%d %B %Y", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(raw, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def implied_5y_default_prob(spread_bp: float, recovery: float = 0.40) -> float:
    """Standard reduced-form 5Y cumulative default probability (40% recovery)."""
    if spread_bp <= 0:
        return 0.0
    hazard = (spread_bp / 10000.0) / (1.0 - recovery)
    return (1.0 - math.exp(-5.0 * hazard)) * 100.0


def implied_hy_upfront_points(
    spread_bp: Optional[float],
    *,
    running_cpn_bp: float = 500.0,
    recovery: float = 0.40,
    years: float = 5.0,
    disc_rate: float = 0.045,
) -> Optional[float]:
    """Analytical ISDA 500 bp-coupon HY CDS upfront points-of-par approximation for credits > 500 bp.

    Normative spec: docs/specs/ai-credit/cds-hygiene.md (INV-AC-CDS-3).
    """
    if spread_bp is None or spread_bp <= running_cpn_bp:
        return None
    hazard = (spread_bp / 10000.0) / (1.0 - recovery)
    rate = disc_rate + hazard
    rpv01 = (1.0 - math.exp(-rate * years)) / rate if rate > 0 else years
    upf = ((spread_bp - running_cpn_bp) / 10000.0) * rpv01 * 100.0
    max_upf = (1.0 - recovery) * 100.0
    return round(max(0.0, min(upf, max_upf)), 1)


def convertible_straight_bond_floor(
    coupon_pct: Optional[float],
    rem_years: Optional[float],
    straight_ytm_pct: Optional[float],
) -> Optional[float]:
    """Analytical semi-annual straight-bond floor (par=100) for a convertible note.

    Discounts the cash coupon stream and principal at the issuer's comparable straight-bond
    YTM so embedded equity-call option value can be separated from credit distress.
    """
    if (
        coupon_pct is None
        or rem_years is None
        or straight_ytm_pct is None
        or rem_years <= 0
        or straight_ytm_pct <= 0
    ):
        return None
    n = rem_years * 2.0
    r = straight_ytm_pct / 200.0
    cpn = coupon_pct / 2.0
    pv_cpn = cpn * ((1.0 - math.pow(1.0 + r, -n)) / r)
    pv_par = 100.0 / math.pow(1.0 + r, n)
    return round(pv_cpn + pv_par, 2)


def cds_liquidity_profile(ds: Optional[Dict[str, Any]]) -> Tuple[Optional[int], Optional[int], str, bool]:
    """Return (latest_trades, sum_5d_trades, tier, is_dealer_mark) for a Gloom CDS series.

    Distinguishes explicitly reported 0-trade dealer marks (trades == 0) from public single-day
    snapshots where Gloom does not publish trade counts (trades is None).
    Normative spec: docs/specs/ai-credit/cds-hygiene.md (INV-AC-CDS-2).
    """
    if not ds:
        return None, None, "UNAVAILABLE", False
    dates = ds.get("sorted_dates") or []
    daily = ds.get("daily") or {}
    if not dates:
        return None, None, "UNAVAILABLE", False
    raw_lat = daily.get(dates[-1], {}).get("trades")
    if raw_lat is None:
        return None, None, "UNREPORTED", False
    lat_t = int(raw_lat)
    win_trades = [daily.get(d, {}).get("trades") for d in dates[-5:]]
    sum_5d = sum(int(t) for t in win_trades if t is not None)
    is_mark = lat_t == 0
    if lat_t >= 1 and sum_5d >= 10:
        tier = "LIQUID"
    elif sum_5d >= 1:
        tier = "THIN"
    else:
        tier = "ILLIQUID"
    return lat_t, sum_5d, tier, is_mark


def compute_cds_series_metrics(
    ds: Optional[Dict[str, Any]],
    *,
    history_series: Optional[Dict[str, float]] = None,
    peer_fallback: Optional[Dict[str, Any]] = None,
    ref_date: Optional[dt.date] = None,
    disc_rate: Optional[float] = None,
) -> Dict[str, Any]:
    """Compute deterministic 1D/1W/1M changes, 60D percentile rank, staleness, liquidity tier, and HY upfront points.

    Peer comparison table values are used only as fallback when the issuer's daily series lacks lookback.
    When the live Gloom CDS print is missing (latest spread_bp is None), refuses to emit stale CSV deltas.
    Normative spec: docs/specs/ai-credit/cds-hygiene.md (INV-AC-CDS-1..4).
    """
    lat_t, sum_5d, liq_tier, is_mark = cds_liquidity_profile(ds)
    pf = peer_fallback or {}
    has_live = bool(ds and ds.get("latest") and ds["latest"].get("spread_bp") is not None)
    if not has_live:
        return {
            "latest_date": "",
            "latest_bp": None,
            "chg_1d": None,
            "chg_1w": None,
            "chg_1m": None,
            "pct_60d": None,
            "obs_60d": 0,
            "upfront_500c_pts": None,
            "upfront_500c_20r_pts": None,
            "cds_age_days": None,
            "stale_cds": False,
            "latest_trades": lat_t,
            "sum_5d_trades": sum_5d,
            "liquidity_tier": liq_tier,
            "is_dealer_mark": is_mark,
        }

    live_lat_d = str((ds.get("latest") or {}).get("date") or "")[:10] if ds else ""
    merged: Dict[str, float] = {}
    if history_series:
        for d, val in history_series.items():
            if d and val is not None:
                if live_lat_d and d > live_lat_d:
                    continue
                merged[d] = float(val)
    if ds and ds.get("daily"):
        for d, rec in ds["daily"].items():
            sp = rec.get("spread_bp")
            if d and sp is not None:
                merged[d] = float(sp)

    dates = sorted(merged.keys())
    lat_d = dates[-1]
    lat_bp = merged[lat_d]
    lat_dt = dt.date.fromisoformat(lat_d)
    cds_age_days = _csv_row_age_days(live_lat_d or lat_d, ref_date)
    stale_cds = bool(cds_age_days is not None and cds_age_days > CDS_STALE_MAX_AGE_DAYS)
    eff_disc = disc_rate if (disc_rate is not None and disc_rate > 0) else 0.045

    # 1D change from consecutive sessions (fallback to Gloom row change_bp)
    chg_1d: Optional[float] = None
    if len(dates) >= 2:
        chg_1d = round(lat_bp - merged[dates[-2]], 1)
    elif ds and ds.get("latest") and ds["latest"].get("change_bp") is not None:
        chg_1d = round(float(ds["latest"]["change_bp"]), 1)

    def _prior_delta(min_days: int, max_days: int, target_days: int) -> Optional[float]:
        cands: List[Tuple[int, str]] = []
        for d in dates[:-1]:
            try:
                delta = (lat_dt - dt.date.fromisoformat(d)).days
            except ValueError:
                continue
            if min_days <= delta <= max_days:
                cands.append((abs(delta - target_days), d))
        if not cands:
            return None
        cands.sort()
        return round(lat_bp - merged[cands[0][1]], 1)

    chg_1w = _prior_delta(5, 9, 7)
    if chg_1w is None and len(dates) >= 6:
        try:
            if (lat_dt - dt.date.fromisoformat(dates[-6])).days <= 11:
                chg_1w = round(lat_bp - merged[dates[-6]], 1)
        except ValueError:
            pass
    if chg_1w is None:
        chg_1w = pf.get("chg_1w")

    chg_1m = _prior_delta(25, 35, 30)
    if chg_1m is None:
        chg_1m = pf.get("chg_1m")

    win = [merged[d] for d in dates[-60:]]
    pct_60d: Optional[float] = None
    if len(win) >= 10:
        below = sum(1 for v in win if v < lat_bp)
        equal = sum(1 for v in win if v == lat_bp)
        pct_60d = round(((below + 0.5 * (equal - 1)) / (len(win) - 1)) * 100.0, 1)

    return {
        "latest_date": lat_d,
        "latest_bp": lat_bp,
        "chg_1d": chg_1d,
        "chg_1w": chg_1w,
        "chg_1m": chg_1m,
        "pct_60d": pct_60d,
        "obs_60d": len(win),
        "upfront_500c_pts": implied_hy_upfront_points(lat_bp, disc_rate=eff_disc),
        "upfront_500c_20r_pts": implied_hy_upfront_points(lat_bp, recovery=0.20, disc_rate=eff_disc),
        "cds_age_days": cds_age_days,
        "stale_cds": stale_cds,
        "latest_trades": lat_t,
        "sum_5d_trades": sum_5d,
        "liquidity_tier": liq_tier,
        "is_dealer_mark": is_mark,
    }


def parse_gloom_jsonld_latest(raw_html: str) -> Optional[Dict[str, Any]]:
    """Extract Gloom's publicly published latest 5Y CDS settlement print from Schema.org JSON-LD or title.

    Gloom Data moved multi-day history and trade counts to Gloom Pro while publishing each issuer's
    latest daily 5Y CDS spread and dateModified in public Schema.org Dataset JSON-LD.
    """
    for obj in extract_jsonld_scripts(raw_html):
        nodes = obj.get("@graph", [obj]) if isinstance(obj, dict) else (obj if isinstance(obj, list) else [])
        for node in nodes:
            if not isinstance(node, dict) or node.get("@type") != "Dataset":
                continue
            vm = node.get("variableMeasured")
            if not isinstance(vm, dict):
                continue
            sp = parse_float(vm.get("value"))
            iso = parse_gloom_date(str(node.get("dateModified") or ""))
            if iso and sp is not None:
                return GloomCdsSnapshot(
                    date=iso,
                    spread_bp=sp,
                    change_bp=None,
                    trades=None,
                ).model_dump()
    # Fallback to public <title> pattern: "Oracle CDS spread: 356.6 bp (28 Dec 2026)"
    m = re.search(r"CDS spread:\s*([\d.,]+)\s*bp\s*\(([^)]+)\)", raw_html, re.I)
    if m:
        sp = parse_float(m.group(1))
        iso = parse_gloom_date(m.group(2))
        if iso and sp is not None:
            return GloomCdsSnapshot(
                date=iso,
                spread_bp=sp,
                change_bp=None,
                trades=None,
            ).model_dump()
    return None


def fetch_gloom_cds(ticker: str) -> Dict:
    """Fetch and parse daily 5Y CDS data (HTML table if present, else public Schema.org JSON-LD latest print)."""
    url = GLOOM_URLS[ticker]
    raw_html = http_get(url)
    tables = extract_html_tables(raw_html)

    daily: Dict[str, Dict] = {}
    peers: List[Dict] = []

    for table in tables:
        if not table or len(table) < 2:
            continue
        header = [h.lower() for h in table[0]]
        if len(header) >= 3 and "date" in header[0] and "spread" in header[1]:
            for row in table[1:]:
                if len(row) < 3:
                    continue
                iso = parse_gloom_date(row[0])
                spread = parse_float(row[1])
                chg = parse_float(row[2])
                trades = int(parse_float(row[3]) or 0) if len(row) > 3 else 0
                if iso and spread is not None:
                    daily[iso] = GloomCdsSnapshot(
                        date=iso,
                        spread_bp=spread,
                        change_bp=chg,
                        trades=trades,
                    ).model_dump()
        elif len(header) >= 4 and "company" in header[0] and "5y cds" in header[1]:
            for row in table[1:]:
                if len(row) < 4:
                    continue
                name_raw = re.sub(r"\s+CDS\s*$", "", row[0], flags=re.I).strip()
                key = name_raw.lower().split("(")[0].strip()
                meta = PEER_NAME_MAP.get(key)
                if not meta:
                    continue
                tkr, display_name, sector = meta
                peers.append(
                    {
                        "ticker": tkr,
                        "name": display_name,
                        "sector": sector,
                        "spread_bp": parse_float(row[1]),
                        "chg_1w": parse_float(row[2]),
                        "chg_1m": parse_float(row[3]),
                    }
                )

    if not daily:
        snap = parse_gloom_jsonld_latest(raw_html)
        if snap:
            daily[snap["date"]] = snap

    sorted_dates = sorted(daily.keys())
    latest = daily[sorted_dates[-1]] if sorted_dates else None
    return {
        "ticker": ticker,
        "url": url,
        "daily": daily,
        "sorted_dates": sorted_dates,
        "latest": latest,
        "peers": peers,
    }


def _empty_cds_entry(ticker: str, error: str = "") -> Dict[str, Any]:
    return {
        "ticker": ticker,
        "url": GLOOM_URLS.get(ticker, ""),
        "daily": {},
        "sorted_dates": [],
        "latest": None,
        "peers": [],
        "error": error,
    }


def fetch_all_gloom_cds(
    issuers: Tuple[str, ...] = ALL_CDS_ISSUERS,
    *,
    ref_date: Optional[dt.date] = None,
    feed_states: Optional[Dict[str, Dict[str, Any]]] = None,
    pace_sec: float = 0.25,
) -> Dict[str, Dict[str, Any]]:
    """Fetch all tracked Gloom 5Y CDS issuers with per-issuer fault isolation, staleness guard, and provenance."""
    series_map: Dict[str, Dict[str, Any]] = {}
    errors: List[Tuple[str, str, bool]] = []
    for idx, tkr in enumerate(issuers):
        if idx > 0 and pace_sec > 0:
            time.sleep(pace_sec)
        try:
            ds = fetch_gloom_cds(tkr)
            series_map[tkr] = ds
            if not ds.get("latest"):
                errors.append((tkr, "no_cds_rows", True))
        except Exception as exc:
            reason, retryable = _classify_fetch_error(exc)
            print(f"[warn] Gloom 5Y CDS fetch failed for {tkr}: {exc}", file=sys.stderr)
            series_map[tkr] = _empty_cds_entry(tkr, error=reason)
            errors.append((tkr, reason, retryable))

    if feed_states is not None:
        live = [
            t for t in issuers
            if series_map.get(t, {}).get("latest") and series_map[t]["latest"].get("spread_bp") is not None
        ]
        core_set = [t for t in issuers if t in CDS_ISSUERS]
        core_live = [t for t in live if t in CDS_ISSUERS]
        as_of = max((series_map[t]["latest"].get("date", "") for t in live), default="")
        zero_core = [
            t for t in ("ORCL", "CRWV")
            if t in live and series_map[t]["latest"].get("trades") == 0
        ]
        stale_core: List[str] = []
        stale_ext: List[str] = []
        if ref_date is not None:
            for t in live:
                age = _csv_row_age_days(series_map[t]["latest"].get("date", ""), ref_date)
                if age is not None and age > CDS_STALE_MAX_AGE_DAYS:
                    if t in ("ORCL", "CRWV", "F"):
                        stale_core.append(f"{t}:{age}d")
                    else:
                        stale_ext.append(f"{t}:{age}d")
        unrep_trades = bool(live) and all(series_map[t]["latest"].get("trades") is None for t in live)
        detail_s = f"{len(live)}/{len(issuers)} issuers"
        if core_set:
            detail_s = f"{len(core_live)}/{len(core_set)} core, {len(live)}/{len(issuers)} total"
        if unrep_trades:
            detail_s += " (EOD JSON-LD; trades unrep.)"
        if stale_ext:
            detail_s += f" [ext stale: {', '.join(stale_ext)}]"
        if not live:
            feed_states["gloom_cds"] = make_feed_state(
                "Gloom Data (`5Y CDS`)",
                "unavailable",
                reason="; ".join(f"{t}: {r}" for t, r, _ in errors[:3]) or "no_cds_prints",
                retryable=any(rt for _, _, rt in errors) if errors else True,
            )
        elif errors or zero_core or stale_core:
            warn_bits = [f"{t}: {r}" for t, r, _ in errors[:3]]
            if zero_core:
                warn_bits.append(f"0-trade dealer mark ({'/'.join(zero_core)})")
            if stale_core:
                warn_bits.append(f"stale >{CDS_STALE_MAX_AGE_DAYS}d ({'/'.join(stale_core)})")
            feed_states["gloom_cds"] = make_feed_state(
                "Gloom Data (`5Y CDS`)",
                "degraded",
                as_of=as_of or "live",
                reason="; ".join(warn_bits),
                retryable=any(rt for _, _, rt in errors),
                detail=detail_s,
            )
        else:
            feed_states["gloom_cds"] = make_feed_state(
                "Gloom Data (`5Y CDS`)",
                "ok",
                as_of=as_of or "live",
                detail=detail_s,
            )
    return series_map


def fetch_treasury_curve(now_utc: dt.datetime) -> Tuple[Dict[str, Dict[str, str]], List[str]]:
    """Fetch official U.S. Treasury daily par yield curve CSV (current + prior year)."""
    ust_by_date: Dict[str, Dict[str, str]] = {}
    for yr in (now_utc.year, now_utc.year - 1):
        url = (
            "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"
            f"daily-treasury-rates.csv/{yr}/all?type=daily_treasury_yield_curve"
            f"&field_tdr_date_value={yr}&page&_format=csv"
        )
        try:
            text = http_get(url, timeout=20).lstrip("\ufeff").strip()
            for row in csv.DictReader(io.StringIO(text)):
                raw_date = (row.get("Date") or "").strip()
                if not raw_date:
                    continue
                try:
                    iso = dt.datetime.strptime(raw_date, "%m/%d/%Y").strftime("%Y-%m-%d")
                except ValueError:
                    continue
                ust_by_date[iso] = row
        except Exception as exc:
            print(f"[warn] U.S. Treasury CSV ({yr}) fetch failed: {exc}", file=sys.stderr)
    return ust_by_date, sorted(ust_by_date.keys())


def interp_ust_yield(row: Dict[str, str], years: float) -> Optional[float]:
    """Linearly interpolate par Treasury yield (%) to remaining years to maturity."""
    pts: List[Tuple[float, float]] = []
    for yr, col in UST_TENORS:
        v = parse_float(row.get(col))
        if v is not None:
            pts.append((yr, v))
    if not pts:
        return None
    if years <= pts[0][0]:
        return pts[0][1]
    if years >= pts[-1][0]:
        return pts[-1][1]
    for (x0, y0), (x1, y1) in zip(pts, pts[1:], strict=False):
        if x0 <= years <= x1:
            return y0 + (y1 - y0) * (years - x0) / (x1 - x0)
    return pts[-1][1]


def get_ust_row_for_date(
    ust_by_date: Dict[str, Dict[str, str]], sorted_dates: List[str], iso_date: str
) -> Tuple[Optional[str], Optional[Dict[str, str]]]:
    """Return exact UST row for iso_date, or latest available row <= iso_date."""
    if not sorted_dates:
        return None, None
    if iso_date in ust_by_date:
        return iso_date, ust_by_date[iso_date]
    idx = bisect.bisect_right(sorted_dates, iso_date) - 1
    chosen = sorted_dates[idx] if idx >= 0 else sorted_dates[0]
    return chosen, ust_by_date[chosen]


def _compute_spread_changes(
    daily: Dict[str, Dict], value_key: str = "effective_g_spread_bp"
) -> Tuple[Optional[float], Optional[float]]:
    dates = sorted(daily.keys())
    if not dates:
        return None, None

    def _val(d_str: str) -> Optional[float]:
        rec = daily[d_str]
        v = rec.get(value_key)
        if v is None and value_key != "g_spread_bp":
            v = rec.get("g_spread_bp")
        return v

    latest_d = dates[-1]
    latest_v = _val(latest_d)
    if latest_v is None:
        return None, None

    chg_1d: Optional[float] = None
    if len(dates) >= 2:
        prev_v = _val(dates[-2])
        if prev_v is not None:
            chg_1d = latest_v - prev_v

    chg_1w: Optional[float] = None
    latest_dt = dt.date.fromisoformat(latest_d)
    candidates: List[Tuple[int, str, float]] = []
    for d in dates[:-1]:
        try:
            delta = (latest_dt - dt.date.fromisoformat(d)).days
        except ValueError:
            continue
        if 5 <= delta <= 10:
            v = _val(d)
            if v is not None:
                candidates.append((abs(delta - 7), d, v))
    if candidates:
        candidates.sort()
        chg_1w = latest_v - candidates[0][2]
    elif len(dates) >= 6:
        try:
            if (latest_dt - dt.date.fromisoformat(dates[-6])).days <= 11:
                v6 = _val(dates[-6])
                if v6 is not None:
                    chg_1w = latest_v - v6
        except ValueError:
            pass

    return chg_1d, chg_1w


def fetch_finra_bond_spreads(
    now_utc: dt.datetime,
    *,
    feed_states: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict:
    """Fetch FINRA TRACE EOD corporate bond yields and compute Winsorized G-spreads vs. UST curve.

    Normative spec: docs/specs/ai-credit/trace-bonds.md (INV-AC-TRACE-1..5).
    """
    ref_date = us_market_date(now_utc)
    ust_by_date, ust_sorted_dates = fetch_treasury_curve(now_utc)
    if not ust_sorted_dates:
        if feed_states is not None:
            feed_states["ust_curve"] = make_feed_state(
                "U.S. Treasury (`Par Curve`)",
                "unavailable",
                reason="no_treasury_curve",
                retryable=True,
            )
        raise RuntimeError("U.S. Treasury yield curve returned no rows")
    ust_age = _csv_row_age_days(ust_sorted_dates[-1], ref_date)
    ust_stale = bool(ust_age is not None and ust_age > UST_STALE_MAX_AGE_DAYS)
    if feed_states is not None:
        feed_states["ust_curve"] = make_feed_state(
            "U.S. Treasury (`Par Curve`)",
            "degraded" if ust_stale else "ok",
            as_of=ust_sorted_dates[-1],
            reason=f"stale >{UST_STALE_MAX_AGE_DAYS}d ({ust_age}d)" if ust_stale else "",
            detail="interpolated G-spreads",
        )

    with httpx.Client(follow_redirects=True, http2=False, timeout=30.0) as client:
        # Seed XSRF cookie; FINRA intentionally returns HTTP 400 on bare GET while setting XSRF-TOKEN.
        client.get(
            f"{FINRA_TRACE_URL}/CorporateAndAgencySecurities",
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
            timeout=20.0,
        )
        xsrf = client.cookies.get("XSRF-TOKEN", "")
        if not xsrf:
            raise RuntimeError("FINRA TRACE did not issue XSRF-TOKEN cookie")

        def trace_post(dataset: str, payload: Dict) -> List[Dict]:
            resp = client.post(
                f"{FINRA_TRACE_URL}/{dataset}",
                content=json.dumps(payload).encode("utf-8"),
                headers={
                    "User-Agent": USER_AGENT,
                    "Accept": "application/json, text/plain, */*",
                    "Content-Type": "application/json",
                    "Origin": FINRA_ORIGIN,
                    "Referer": FINRA_REFERER,
                    "X-XSRF-TOKEN": xsrf,
                },
                timeout=30.0,
            )
            resp.raise_for_status()
            body = resp.json()
            if body.get("status") != "success":
                raise RuntimeError(
                    f"FINRA TRACE {dataset} failed: {body.get('statusMessage') or body.get('status')}"
                )
            raw = (body.get("returnBody") or {}).get("data")
            if isinstance(raw, str):
                return json.loads(raw) if raw.strip() else []
            return raw if isinstance(raw, list) else []

        all_cusips = (
            [v["cusip"] for v in BENCHMARK_BONDS_5Y.values()]
            + [v["cusip"] for v in BENCHMARK_BONDS_10Y.values()]
            + [v["cusip"] for v in BENCHMARK_BONDS_FRONT.values()]
            + [v["cusip"] for v in BENCHMARK_BONDS_CONVERT.values()]
            + [v["cusip"] for v in BENCHMARK_BONDS_ECOSYSTEM.values()]
        )

        sec_rows = trace_post(
            "corporateAndAgencySecurities",
            {
                "fields": [
                    "cusip",
                    "issuerName",
                    "couponRate",
                    "maturityDate",
                    "moodysRating",
                    "standardAndPoorsRating",
                    "lastSalePrice",
                    "lastSaleYield",
                    "lastTradeDate",
                ],
                "domainFilters": [{"fieldName": "cusip", "values": all_cusips}],
                "offset": 0,
                "limit": 100,
            },
        )
        sec_by_cusip = {str(r.get("cusip") or "").strip(): r for r in sec_rows if r.get("cusip")}

        since_date = (now_utc.date() - dt.timedelta(days=75)).isoformat()
        eod_rows = trace_post(
            "endOfDayPriceYield",
            {
                "fields": ["tradeDate", "cusip", "lastSalePrice", "lastSaleYield"],
                "domainFilters": [{"fieldName": "cusip", "values": all_cusips}],
                "compareFilters": [{"fieldName": "tradeDate", "fieldValue": since_date, "compareType": "GTE"}],
                "offset": 0,
                "limit": 3000,
            },
        )

    eod_by_cusip: Dict[str, List[Dict]] = {}
    for r in eod_rows:
        c = str(r.get("cusip") or "").strip()
        if c:
            eod_by_cusip.setdefault(c, []).append(r)

    def build_bond_entry(ticker: str, cfg: Dict[str, str]) -> Dict:
        cusip = cfg["cusip"]
        sec = sec_by_cusip.get(cusip, {})
        mat_raw = str(sec.get("maturityDate") or cfg["maturity"])[:10]
        mat_dt = dt.date.fromisoformat(mat_raw)
        moodys = str(sec.get("moodysRating") or "").strip()
        sp = str(sec.get("standardAndPoorsRating") or "").strip()
        rating = " / ".join(x for x in (moodys, sp) if x and x != "-") or "—"
        cpn = parse_float(sec.get("couponRate"))

        daily: Dict[str, Dict] = {}
        for row in eod_by_cusip.get(cusip, []):
            td_raw = str(row.get("tradeDate") or "")[:10]
            ytm = parse_float(row.get("lastSaleYield"))
            px = parse_float(row.get("lastSalePrice"))
            if not td_raw or ytm is None:
                continue
            try:
                td_dt = dt.date.fromisoformat(td_raw)
            except ValueError:
                continue
            rem_years = (mat_dt - td_dt).days / 365.25
            ust_d, ust_row = get_ust_row_for_date(ust_by_date, ust_sorted_dates, td_raw)
            ust_y = interp_ust_yield(ust_row, rem_years) if ust_row else None
            if ust_y is None:
                continue
            daily[td_raw] = {
                "date": td_raw,
                "price": px,
                "ytm_pct": ytm,
                "ust_pct": ust_y,
                "ust_date": ust_d,
                "rem_years": rem_years,
                "g_spread_bp": (ytm - ust_y) * 100.0,
            }

        # Merge latest sale from reference snapshot if newer than EOD feed
        last_td = str(sec.get("lastTradeDate") or "")[:10]
        last_ytm = parse_float(sec.get("lastSaleYield"))
        last_px = parse_float(sec.get("lastSalePrice"))
        if last_td and last_ytm is not None:
            latest_eod = max(daily.keys()) if daily else ""
            if last_td > latest_eod or last_td not in daily:
                try:
                    td_dt = dt.date.fromisoformat(last_td)
                    rem_years = (mat_dt - td_dt).days / 365.25
                    ust_d, ust_row = get_ust_row_for_date(ust_by_date, ust_sorted_dates, last_td)
                    ust_y = interp_ust_yield(ust_row, rem_years) if ust_row else None
                    if ust_y is not None:
                        daily[last_td] = {
                            "date": last_td,
                            "price": last_px,
                            "ytm_pct": last_ytm,
                            "ust_pct": ust_y,
                            "ust_date": ust_d,
                            "rem_years": rem_years,
                            "g_spread_bp": (last_ytm - ust_y) * 100.0,
                        }
                except ValueError:
                    pass

        sorted_d = sorted(daily.keys())
        latest = daily[sorted_d[-1]] if sorted_d else None
        entry: Dict[str, Any] = {
            "ticker": ticker,
            "name": cfg["name"],
            "cusip": cusip,
            "label": cfg["label"],
            "note": cfg.get("note", ""),
            "segment": cfg.get("segment", ""),
            "coupon_pct": cpn,
            "maturity": mat_raw,
            "rating": rating,
            "daily": daily,
            "sorted_dates": sorted_d,
            "latest": latest,
            "chg_1d": None,
            "chg_1w": None,
        }
        # Winsorize all daily prints FIRST so 1D/1W spread deltas never inherit retail odd-lot spikes.
        entry = annotate_bond_hygiene(
            entry,
            ref_date=ref_date,
            is_hy=(ticker.startswith("CRWV") or ticker == "TLN"),
        )
        chg_1d, chg_1w = _compute_spread_changes(entry["daily"], value_key="effective_g_spread_bp")
        entry["chg_1d"] = chg_1d
        entry["chg_1w"] = chg_1w
        return entry

    bonds_5y = {t: build_bond_entry(t, cfg) for t, cfg in BENCHMARK_BONDS_5Y.items()}
    bonds_10y = {t: build_bond_entry(t, cfg) for t, cfg in BENCHMARK_BONDS_10Y.items()}
    bonds_front = {t: build_bond_entry(t, cfg) for t, cfg in BENCHMARK_BONDS_FRONT.items()}
    bonds_convert = {t: build_bond_entry(t, cfg) for t, cfg in BENCHMARK_BONDS_CONVERT.items()}
    bonds_ecosystem = {t: build_bond_entry(t, cfg) for t, cfg in BENCHMARK_BONDS_ECOSYSTEM.items()}

    all_dates = sorted(
        set().union(
            *(b["sorted_dates"] for b in bonds_5y.values()),
            *(b["sorted_dates"] for b in bonds_10y.values()),
            *(b["sorted_dates"] for b in bonds_ecosystem.values()),
        )
    )

    def _eff_for_date(bond: Dict[str, Any], d: str) -> Optional[Dict[str, Any]]:
        rec = bond["daily"].get(d)
        if not rec:
            return None
        sp = rec.get("effective_g_spread_bp")
        if sp is None:
            sp = rec.get("g_spread_bp")
        return {"g_spread_bp": sp, "ytm_pct": rec["ytm_pct"], "stale": bond.get("stale_bond", False)}

    hyp_5y_daily: Dict[str, Dict] = {}
    hyp_10y_daily: Dict[str, Dict] = {}
    latest_date = all_dates[-1] if all_dates else ""
    for d in all_dates:
        vals_5 = [x for t in HYPERSCALER_TICKERS if (x := _eff_for_date(bonds_5y[t], d)) is not None]
        if d == latest_date:
            fresh_5 = [x for x in vals_5 if not x["stale"]]
            if len(fresh_5) >= 3:
                vals_5 = fresh_5
        if len(vals_5) >= 3:
            hyp_5y_daily[d] = {
                "date": d,
                "g_spread_bp": sum(x["g_spread_bp"] for x in vals_5) / len(vals_5),
                "ytm_pct": sum(x["ytm_pct"] for x in vals_5) / len(vals_5),
                "count": len(vals_5),
            }
        vals_10 = [x for t in HYPERSCALER_TICKERS if (x := _eff_for_date(bonds_10y[t], d)) is not None]
        if d == latest_date:
            fresh_10 = [x for x in vals_10 if not x["stale"]]
            if len(fresh_10) >= 3:
                vals_10 = fresh_10
        if len(vals_10) >= 3:
            hyp_10y_daily[d] = {
                "date": d,
                "g_spread_bp": sum(x["g_spread_bp"] for x in vals_10) / len(vals_10),
                "ytm_pct": sum(x["ytm_pct"] for x in vals_10) / len(vals_10),
                "count": len(vals_10),
            }

    hyp_5y_dates = sorted(hyp_5y_daily.keys())
    hyp_10y_dates = sorted(hyp_10y_daily.keys())
    hyp_5y_latest = hyp_5y_daily[hyp_5y_dates[-1]] if hyp_5y_dates else None
    hyp_10y_latest = hyp_10y_daily[hyp_10y_dates[-1]] if hyp_10y_dates else None
    hyp_5y_chg_1d, hyp_5y_chg_1w = _compute_spread_changes(hyp_5y_daily, value_key="g_spread_bp")
    hyp_10y_chg_1d, hyp_10y_chg_1w = _compute_spread_changes(hyp_10y_daily, value_key="g_spread_bp")

    ust_latest_date = ust_sorted_dates[-1] if ust_sorted_dates else ""
    if feed_states is not None:
        all_entries = (
            list(bonds_5y.values())
            + list(bonds_10y.values())
            + list(bonds_front.values())
            + list(bonds_convert.values())
            + list(bonds_ecosystem.values())
        )
        b5_live = [b for b in bonds_5y.values() if b.get("latest")]
        eco_live = [b for b in bonds_ecosystem.values() if b.get("latest")]
        odd_cnt = sum(1 for b in all_entries if b.get("odd_lot_flag"))
        stale_cnt = sum(1 for b in all_entries if b.get("stale_bond"))
        if not b5_live:
            feed_states["finra_trace"] = make_feed_state(
                "FINRA TRACE (`Cash Bonds`)",
                "unavailable",
                reason="no_trace_bond_prints",
                retryable=True,
            )
        else:
            warn_bits = []
            if len(b5_live) < len(BENCHMARK_BONDS_5Y):
                warn_bits.append(f"partial_5y ({len(b5_live)}/{len(BENCHMARK_BONDS_5Y)})")
            if len(eco_live) < len(BENCHMARK_BONDS_ECOSYSTEM):
                warn_bits.append(f"partial_eco ({len(eco_live)}/{len(BENCHMARK_BONDS_ECOSYSTEM)})")
            if odd_cnt:
                warn_bits.append(f"{odd_cnt} odd-lot Winsorized")
            if stale_cnt:
                warn_bits.append(f"{stale_cnt} stale >5d")
            detail_s = f"{len(b5_live)}/{len(BENCHMARK_BONDS_5Y)} 5Y benchmarks + {len(eco_live)}/{len(BENCHMARK_BONDS_ECOSYSTEM)} ecosystem"
            feed_states["finra_trace"] = make_feed_state(
                "FINRA TRACE (`Cash Bonds`)",
                "degraded" if warn_bits else "ok",
                as_of=latest_date or "live",
                reason="; ".join(warn_bits),
                retryable=len(b5_live) < len(BENCHMARK_BONDS_5Y),
                detail=detail_s,
            )

    return {
        "bonds_5y": bonds_5y,
        "bonds_10y": bonds_10y,
        "bonds_front": bonds_front,
        "bonds_convert": bonds_convert,
        "bonds_ecosystem": bonds_ecosystem,
        "hyp_5y_daily": hyp_5y_daily,
        "hyp_5y_latest": hyp_5y_latest,
        "hyp_5y_chg_1d": hyp_5y_chg_1d,
        "hyp_5y_chg_1w": hyp_5y_chg_1w,
        "hyp_10y_daily": hyp_10y_daily,
        "hyp_10y_latest": hyp_10y_latest,
        "hyp_10y_chg_1d": hyp_10y_chg_1d,
        "hyp_10y_chg_1w": hyp_10y_chg_1w,
        "all_dates": all_dates,
        "latest_date": latest_date,
        "ust_latest_date": ust_latest_date,
        "ust_latest_5y_pct": interp_ust_yield(ust_by_date[ust_latest_date], 5.0) if ust_latest_date else None,
    }


def compute_trace_quality(
    daily: Dict[str, Dict], *, is_hy: bool = False
) -> Tuple[Optional[float], bool]:
    """Return (3-session median G-spread, odd_lot_spike_flag) to guard against retail TRACE EOD prints."""
    dates = sorted(daily.keys())
    if not dates:
        return None, False
    recent_vals = [daily[d]["g_spread_bp"] for d in dates[-3:] if daily[d].get("g_spread_bp") is not None]
    if not recent_vals:
        return None, False
    med_3d = statistics.median(recent_vals)
    latest_v = recent_vals[-1]
    threshold = 75.0 if is_hy else 20.0
    spike = False
    if len(dates) >= 2:
        prev_v = daily[dates[-2]].get("g_spread_bp")
        if prev_v is not None and abs(latest_v - prev_v) >= threshold:
            spike = True
    if abs(latest_v - med_3d) >= threshold:
        spike = True
    return med_3d, spike


def annotate_bond_hygiene(
    entry: Dict[str, Any],
    *,
    ref_date: Optional[dt.date] = None,
    is_hy: bool = False,
) -> Dict[str, Any]:
    """Annotate any benchmark bond entry with all-tenor odd-lot Winsorization, staleness, and roll-down flags.

    Normative spec: docs/specs/ai-credit/trace-bonds.md (INV-AC-TRACE-1, INV-AC-TRACE-3).
    """
    daily = entry.get("daily") or {}
    sorted_d = sorted(daily.keys())
    # Compute rolling 3-session Winsorized spread on every date in daily
    threshold = 75.0 if is_hy else 20.0
    for idx, d in enumerate(sorted_d):
        raw_sp = daily[d].get("g_spread_bp")
        if raw_sp is None:
            continue
        win_dates = sorted_d[max(0, idx - 2) : idx + 1]
        win_vals = [daily[wd]["g_spread_bp"] for wd in win_dates if daily[wd].get("g_spread_bp") is not None]
        med = statistics.median(win_vals) if win_vals else raw_sp
        prev_v = daily[sorted_d[idx - 1]].get("g_spread_bp") if idx >= 1 else None
        is_spike = (prev_v is not None and abs(raw_sp - prev_v) >= threshold) or (abs(raw_sp - med) >= threshold)
        daily[d]["effective_g_spread_bp"] = med if is_spike else raw_sp
        daily[d]["odd_lot_flag"] = is_spike

    med_3d, odd_lot_flag = compute_trace_quality(daily, is_hy=is_hy)
    latest = entry.get("latest") or (daily[sorted_d[-1]] if sorted_d else None)
    raw_latest = latest.get("g_spread_bp") if latest else None
    eff_bp = med_3d if (odd_lot_flag and med_3d is not None) else raw_latest

    print_age_days: Optional[int] = None
    stale_bond = False
    rem_years: Optional[float] = None
    short_tenor_flag = False
    if latest and latest.get("date"):
        print_age_days = _csv_row_age_days(latest["date"], ref_date)
        stale_bond = bool(print_age_days is not None and print_age_days > 5)
        rem_years = latest.get("rem_years")
        if rem_years is None and entry.get("maturity"):
            try:
                rem_years = (dt.date.fromisoformat(entry["maturity"][:10]) - dt.date.fromisoformat(latest["date"][:10])).days / 365.25
            except ValueError:
                rem_years = None
        short_tenor_flag = bool(rem_years is not None and rem_years < 1.5)

    entry["med_3d_bp"] = med_3d
    entry["odd_lot_flag"] = odd_lot_flag
    entry["effective_spread_bp"] = eff_bp
    entry["print_age_days"] = print_age_days
    entry["stale_bond"] = stale_bond
    entry["rem_years"] = rem_years
    entry["short_tenor_flag"] = short_tenor_flag
    return entry


def bond_effective_spread(bond_entry: Optional[Dict[str, Any]]) -> Optional[float]:
    """Return Winsorized effective G-spread (bp) for a bond entry, guarding raw retail odd-lot prints."""
    if not bond_entry or not bond_entry.get("latest"):
        return None
    if bond_entry.get("effective_spread_bp") is not None:
        return float(bond_entry["effective_spread_bp"])
    if bond_entry.get("odd_lot_flag") and bond_entry.get("med_3d_bp") is not None:
        return float(bond_entry["med_3d_bp"])
    daily = bond_entry.get("daily")
    if daily:
        is_hy = str(bond_entry.get("ticker", "")).startswith("CRWV")
        med, spike = compute_trace_quality(daily, is_hy=is_hy)
        if spike and med is not None:
            return float(med)
    sp = bond_entry["latest"].get("g_spread_bp")
    return float(sp) if sp is not None else None


def _fetch_finviz_screener_perf(
    tickers: List[str],
    *,
    include_ownership: bool = False,
) -> Dict[str, Dict[str, str]]:
    """Fetch performance, technicals, and (for stocks) ownership/short-float batch data from Finviz.

    Must keep stocks and ETFs in separate calls so Finviz renders matching columns cleanly.
    """
    views = ("131", "141", "171") if include_ownership else ("141", "171")
    keep_keys = (
        "price",
        "change",
        "perf1w",
        "perf4w",
        "perfYtd",
        "perf52w",
        "high52w",
        "sma200",
        "sma50",
        "relativeVolume",
        "shortInterestShare",
        "shortInterestRatio",
    )
    return fetch_finviz_screener_views(
        tickers,
        views,
        fetch_html=lambda url: http_get(url, timeout=16),
        keep_keys=keep_keys,
        delay_sec=0.35,
    )


def fetch_credit_equity_proxies(
    *,
    tauric_api_key: str = "",
    feed_states: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Dict[str, str]]:
    """Fetch equity/private-credit/DC-REIT/broad-credit ETF tape via separated Finviz batches with Tauric OHLCV ETF fallback."""
    merged: Dict[str, Dict[str, str]] = {}
    stock_tks = [t for t, _, _ in CREDIT_EQUITY_STOCKS]
    etf_tks = [t for t, _, _ in CREDIT_MARKET_ETFS]
    errors: List[Tuple[str, str, bool]] = []
    for group_name, tks, inc_own in (("stocks", stock_tks, True), ("etfs", etf_tks, False)):
        try:
            merged.update(_fetch_finviz_screener_perf(tks, include_ownership=inc_own))
        except Exception as exc:
            reason, retryable = _classify_fetch_error(exc)
            errors.append((group_name, reason, retryable))
            print(f"[warn] Finviz {group_name} credit proxy fetch failed: {exc}", file=sys.stderr)
            if is_http_auth_or_blocked(exc):
                break
    missing_etfs = [t for t in etf_tks if t not in merged]
    tauric_filled: List[str] = []
    if missing_etfs and (tauric_api_key or "").strip():
        t_tape, t_errs = fetch_tauric_ohlcv_tape(
            missing_etfs,
            tauric_api_key,
            tauric_get=tauric_http_get,
            classify_error=_parse_tauric_http_error,
        )
        for tk, row in t_tape.items():
            merged[tk] = row
            tauric_filled.append(tk)
        if t_errs:
            print(f"[warn] Tauric OHLCV credit ETF fallback gaps: {t_errs}", file=sys.stderr)
    if feed_states is not None:
        total = len(stock_tks) + len(etf_tks)
        fallback_note = f" (Tauric OHLCV ETF fallback: {','.join(tauric_filled)})" if tauric_filled else ""
        if not merged:
            feed_states["finviz_proxies"] = make_feed_state(
                "Finviz (`Credit-Equity Tape`)",
                "unavailable",
                reason="; ".join(f"{g}: {r}" for g, r, _ in errors) or "unavailable",
                retryable=any(rt for _, _, rt in errors) if errors else True,
            )
        elif errors:
            feed_states["finviz_proxies"] = make_feed_state(
                "Finviz (`Credit-Equity Tape`)",
                "degraded",
                as_of="live" if not tauric_filled else "mixed",
                reason="; ".join(f"{g}: {r}" for g, r, _ in errors),
                retryable=any(rt for _, _, rt in errors),
                detail=f"{len(merged)}/{total} tickers{fallback_note}",
            )
        else:
            feed_states["finviz_proxies"] = make_feed_state(
                "Finviz (`Credit-Equity Tape`)",
                "ok",
                as_of="live",
                detail=f"{len(merged)}/{total} tickers{fallback_note}",
            )
    return merged


SEC_8K_DEBT_ITEMS: Dict[str, Tuple[str, str]] = {
    "2.04": ("Triggering Event / Acceleration", "HIGH"),
    "2.03": ("Direct Financial Obligation / Debt", "HIGH"),
    "1.01": ("Material Credit / Financing Agreement", "HIGH"),
    "3.02": ("Unregistered Equity / Warrant Sale", "HIGH"),
    "1.02": ("Termination of Material Agreement", "MEDIUM"),
    "8.01": ("Other Material Event", "MEDIUM"),
}

SEC_DEBT_PROSPECTUS_FORMS: Dict[str, Tuple[str, str]] = {
    "424B2": ("Structured / Debt Prospectus Takedown", "HIGH"),
    "424B5": ("Debt / Equity Shelf Prospectus Supplement", "HIGH"),
    "424B3": ("Exchange / Resale Prospectus", "MEDIUM"),
    "S-3ASR": ("Automatic Shelf Registration (WKSI)", "HIGH"),
    "S-3": ("Shelf Registration Statement", "MEDIUM"),
    "FWP": ("Free Writing Prospectus (Debt/Deal Terms)", "MEDIUM"),
    "10-Q": ("Quarterly Report (Debt & Lease Footnotes)", "INFO"),
    "10-K": ("Annual Report (Debt Maturity Schedule)", "INFO"),
}


def parse_sec_debt_filings(
    ticker: str,
    issuer_name: str,
    cik: str,
    payload: Any,
    *,
    ref_date: dt.date,
    window_days: int = 30,
) -> List[Dict[str, Any]]:
    """Extract recent debt, credit-facility, shelf-takedown, and distress filings from SEC submissions JSON.

    Normative spec: docs/specs/ai-credit/equity-spv-filings.md (INV-AC-SEC-1).
    """
    if not isinstance(payload, dict):
        return []
    recent = (payload.get("filings") or {}).get("recent")
    if not isinstance(recent, dict):
        return []
    forms = recent.get("form") or []
    dates = recent.get("filingDate") or []
    accs = recent.get("accessionNumber") or []
    items_list = recent.get("items") or []
    descs = recent.get("primaryDocDescription") or []
    cik_int = int(str(cik).lstrip("0") or "0")

    cutoff = ref_date - dt.timedelta(days=window_days)
    out: List[Dict[str, Any]] = []
    n = min(len(forms), len(dates), len(accs))
    for i in range(n):
        form = str(forms[i] or "").strip().upper()
        fdate = str(dates[i] or "").strip()[:10]
        acc = str(accs[i] or "").strip()
        if not form or not fdate or not acc:
            continue
        try:
            fdt = dt.date.fromisoformat(fdate)
        except ValueError:
            continue
        if fdt < cutoff or fdt > ref_date + dt.timedelta(days=2):
            continue

        raw_items = items_list[i] if i < len(items_list) else []
        if isinstance(raw_items, str):
            norm_items = [x.strip() for x in re.split(r"[,;\s]+", raw_items) if x.strip()]
        elif isinstance(raw_items, list):
            norm_items = [str(x).strip() for x in raw_items if str(x).strip()]
        else:
            norm_items = []

        desc_raw = _clean_text(descs[i] if i < len(descs) else "")
        severity = ""
        signal = ""
        is_supply_or_distress = False
        is_distress = False

        if form in ("8-K", "8-K/A"):
            matched = [it for it in norm_items if it in SEC_8K_DEBT_ITEMS]
            if not matched:
                continue
            # Prioritize highest severity item
            matched.sort(key=lambda it: {"HIGH": 0, "MEDIUM": 1, "INFO": 2}[SEC_8K_DEBT_ITEMS[it][1]])
            top = matched[0]
            signal = "; ".join(f"Item {it} ({SEC_8K_DEBT_ITEMS[it][0]})" for it in matched[:2])
            severity = SEC_8K_DEBT_ITEMS[top][1]
            if any(it in ("2.04", "2.03") for it in matched):
                is_supply_or_distress = True
            if "2.04" in matched:
                is_distress = True
        elif form in SEC_DEBT_PROSPECTUS_FORMS:
            base_desc, severity = SEC_DEBT_PROSPECTUS_FORMS[form]
            signal = f"{base_desc} — {desc_raw}" if (desc_raw and desc_raw.upper() != form) else base_desc
            if form in ("424B2", "424B5"):
                is_supply_or_distress = True
        else:
            continue

        acc_nodash = acc.replace("-", "")
        url = f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{acc_nodash}/{acc}-index.htm"
        out.append(
            {
                "ticker": ticker,
                "issuer": issuer_name,
                "cik": cik,
                "date": fdate,
                "form": form,
                "items": norm_items,
                "signal": signal,
                "severity": severity,
                "is_supply_or_distress": is_supply_or_distress,
                "is_distress": is_distress,
                "url": url,
            }
        )
    out.sort(key=lambda r: (r["date"], {"HIGH": 2, "MEDIUM": 1, "INFO": 0}.get(r["severity"], 0)), reverse=True)
    return out


def fetch_sec_debt_filings(
    ref_date: dt.date,
    *,
    issuers: Tuple[Tuple[str, str, str], ...] = SEC_DEBT_ISSUERS,
    user_agent: str = SEC_DEFAULT_USER_AGENT,
    window_days: int = 30,
    pace_sec: float = 0.15,
    feed_states: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Optional[List[Dict[str, Any]]]:
    """Fetch free T+0 SEC EDGAR debt/financing filings for ORCL and CRWV with per-issuer fault isolation.

    Returns None (fail-closed) when every issuer request fails so Signal 8 does not score an outage as clean.
    """
    all_filings: List[Dict[str, Any]] = []
    errors: List[Tuple[str, str, bool]] = []
    ok_count = 0
    for idx, (tkr, name, cik) in enumerate(issuers):
        if idx > 0 and pace_sec > 0:
            time.sleep(pace_sec)
        url = f"https://data.sec.gov/submissions/CIK{cik}.json"
        try:
            raw = _common_http_get_bytes(
                url,
                timeout=15,
                max_bytes=4_000_000,
                user_agent=user_agent,
                accept="application/json",
            )
            payload = json.loads(raw.decode("utf-8"))
            all_filings.extend(
                parse_sec_debt_filings(tkr, name, cik, payload, ref_date=ref_date, window_days=window_days)
            )
            ok_count += 1
        except Exception as exc:
            reason, retryable = _classify_fetch_error(exc)
            errors.append((tkr, reason, retryable))
            print(f"[warn] SEC EDGAR debt filings fetch failed for {tkr}: {exc}", file=sys.stderr)

    all_filings.sort(
        key=lambda r: (r["date"], {"HIGH": 2, "MEDIUM": 1, "INFO": 0}.get(r["severity"], 0)),
        reverse=True,
    )
    if feed_states is not None:
        if ok_count == 0:
            feed_states["sec_edgar_debt"] = make_feed_state(
                "SEC EDGAR (`ORCL / CRWV Debt`)",
                "unavailable",
                reason="; ".join(f"{t}: {r}" for t, r, _ in errors) or "unavailable",
                retryable=any(rt for _, _, rt in errors) if errors else True,
            )
        elif errors:
            feed_states["sec_edgar_debt"] = make_feed_state(
                "SEC EDGAR (`ORCL / CRWV Debt`)",
                "degraded",
                as_of=all_filings[0]["date"] if all_filings else f"{window_days}d window",
                reason="; ".join(f"{t}: {r}" for t, r, _ in errors),
                retryable=any(rt for _, _, rt in errors),
                detail=f"{len(all_filings)} filings ({ok_count}/{len(issuers)} issuers)",
            )
        else:
            feed_states["sec_edgar_debt"] = make_feed_state(
                "SEC EDGAR (`ORCL / CRWV Debt`)",
                "ok",
                as_of=all_filings[0]["date"] if all_filings else f"{window_days}d window",
                detail=f"{len(all_filings)} debt/financing filings ({window_days}d)",
            )
    if ok_count == 0:
        return None
    return all_filings


def parse_sec_xbrl_fundamentals(
    ticker: str,
    issuer_name: str,
    cik: str,
    payload: Any,
) -> Dict[str, Any]:
    """Parse audited SEC EDGAR XBRL companyfacts into debt, leases, 12M maturity wall, cash burn & coverage.

    Normative spec: docs/specs/ai-credit/equity-spv-filings.md (INV-AC-XBRL-1).
    """
    if not isinstance(payload, dict):
        return {}
    gaap = (payload.get("facts") or {}).get("us-gaap")
    if not isinstance(gaap, dict):
        return {}

    def _latest_instant(tag: str, *, min_end: str = "") -> Tuple[Optional[float], str, str]:
        obj = gaap.get(tag)
        if not isinstance(obj, dict):
            return None, "", ""
        units = (obj.get("units") or {}).get("USD") or []
        cands = [
            u for u in units
            if isinstance(u, dict)
            and u.get("form") in ("10-Q", "10-K", "10-Q/A", "10-K/A")
            and not u.get("start")
            and isinstance(u.get("val"), (int, float))
            and not isinstance(u.get("val"), bool)
            and (not min_end or str(u.get("end") or "") >= min_end)
        ]
        if not cands:
            return None, "", ""
        best = max(cands, key=lambda u: (str(u.get("end") or ""), str(u.get("filed") or "")))
        return float(best["val"]), str(best.get("end") or "")[:10], str(best.get("form") or "")

    def _latest_duration(tag: str, *, target_end: str = "") -> Tuple[Optional[float], str, str, Optional[int]]:
        obj = gaap.get(tag)
        if not isinstance(obj, dict):
            return None, "", "", None
        units = (obj.get("units") or {}).get("USD") or []
        cands = [
            u for u in units
            if isinstance(u, dict)
            and u.get("form") in ("10-Q", "10-K", "10-Q/A", "10-K/A")
            and u.get("start")
            and u.get("end")
            and isinstance(u.get("val"), (int, float))
            and not isinstance(u.get("val"), bool)
        ]
        if not cands:
            return None, "", "", None
        if target_end:
            same_end = [u for u in cands if str(u.get("end") or "")[:10] == target_end]
            if same_end:
                cands = same_end

        def _dur_days(u: Dict[str, Any]) -> int:
            try:
                return max(1, (dt.date.fromisoformat(str(u["end"])[:10]) - dt.date.fromisoformat(str(u["start"])[:10])).days)
            except ValueError:
                return 0

        # Prefer latest period end, then longest YTD duration (6M/9M/12M) over single-quarter 3M
        best = max(cands, key=lambda u: (str(u.get("end") or ""), _dur_days(u), str(u.get("filed") or "")))
        days = _dur_days(best)
        months = max(1, round(days / 30.44)) if days > 0 else None
        return float(best["val"]), str(best.get("end") or "")[:10], str(best.get("fp") or ""), months

    # Anchor period_end from cash or RPO (most reliable current-quarter instant tags)
    cash, cash_end, cash_form = _latest_instant("CashAndCashEquivalentsAtCarryingValue")
    rpo, rpo_end, rpo_form = _latest_instant("RevenueRemainingPerformanceObligation")
    period_end = max(d for d in (cash_end, rpo_end) if d) if (cash_end or rpo_end) else ""
    form_label = cash_form if cash_end == period_end else (rpo_form or cash_form)
    if not period_end:
        return {}

    # Restricted cash (prefer total tag to avoid double-counting current + noncurrent)
    rc_total, _, _ = _latest_instant("RestrictedCash", min_end=period_end)
    if rc_total is None:
        rc_cur, _, _ = _latest_instant("RestrictedCashAndCashEquivalentsAtCarryingValue", min_end=period_end)
        rc_nc, _, _ = _latest_instant("RestrictedCashAndCashEquivalentsNoncurrent", min_end=period_end)
        if rc_cur is not None or rc_nc is not None:
            rc_total = (rc_cur or 0.0) + (rc_nc or 0.0)

    # Funded debt (strictly period-aligned; balance-sheet totals BEFORE DebtInstrumentCarryingAmount
    # because issuers like ORCL report a single footnote instrument on DebtInstrumentCarryingAmount [$10B vs $134.85B]).
    funded_debt: Optional[float] = None
    lt_notes, _, _ = _latest_instant("LongTermNotesAndLoans", min_end=period_end)
    np_cur, _, _ = _latest_instant("NotesPayableCurrent", min_end=period_end)
    if lt_notes is not None or np_cur is not None:
        funded_debt = (lt_notes or 0.0) + (np_cur or 0.0)
    if funded_debt is None:
        lt_nc, _, _ = _latest_instant("LongTermDebtNoncurrent", min_end=period_end)
        lt_cur, _, _ = _latest_instant("LongTermDebtCurrent", min_end=period_end)
        if lt_nc is not None or lt_cur is not None:
            funded_debt = (lt_nc or 0.0) + (lt_cur or 0.0)
    if funded_debt is None:
        funded_debt, _, _ = _latest_instant("DebtInstrumentCarryingAmount", min_end=period_end)
    if funded_debt is None:
        funded_debt, _, _ = _latest_instant("LongTermDebt", min_end=period_end)

    op_lease, _, _ = _latest_instant("OperatingLeaseLiability", min_end=period_end)
    fin_lease, _, _ = _latest_instant("FinanceLeaseLiability", min_end=period_end)
    total_leases = ((op_lease or 0.0) + (fin_lease or 0.0)) if (op_lease is not None or fin_lease is not None) else None
    total_debt_and_leases = (
        ((funded_debt or 0.0) + (total_leases or 0.0))
        if (funded_debt is not None or total_leases is not None)
        else None
    )

    unrec_purchase, _, _ = _latest_instant(
        "UnrecordedUnconditionalPurchaseObligationBalanceSheetAmount", min_end=period_end
    )

    # Audited 12-month debt principal & lease maturity wall
    debt_due_12m, _, _ = _latest_instant("LongTermDebtMaturitiesRepaymentsOfPrincipalInNextTwelveMonths", min_end=period_end)
    if debt_due_12m is None:
        debt_due_12m, _, _ = _latest_instant("NotesPayableCurrent", min_end=period_end)
    if debt_due_12m is None:
        debt_due_12m, _, _ = _latest_instant("LongTermDebtCurrent", min_end=period_end)
    if debt_due_12m is None:
        debt_due_12m, _, _ = _latest_instant("DebtCurrent", min_end=period_end)
    lease_due_12m, _, _ = _latest_instant("LesseeOperatingLeaseLiabilityPaymentsDueNextTwelveMonths", min_end=period_end)

    # Customer prepayments / deferred revenue
    cl_cur, _, _ = _latest_instant("ContractWithCustomerLiabilityCurrent", min_end=period_end)
    cl_nc, _, _ = _latest_instant("ContractWithCustomerLiabilityNoncurrent", min_end=period_end)
    cust_prepay = ((cl_cur or 0.0) + (cl_nc or 0.0)) if (cl_cur is not None or cl_nc is not None) else None

    # YTD Flow & Coverage Metrics
    ocf, _, fp_lbl, ocf_m = _latest_duration("NetCashProvidedByUsedInOperatingActivities", target_end=period_end)
    capex, _, _, capex_m = _latest_duration("PaymentsToAcquirePropertyPlantAndEquipment", target_end=period_end)
    ebit, _, _, ebit_m = _latest_duration("OperatingIncomeLoss", target_end=period_end)
    da, _, _, _ = _latest_duration("DepreciationDepletionAndAmortization", target_end=period_end)
    if da is None:
        da, _, _, _ = _latest_duration("Depreciation", target_end=period_end)
    interest_exp, _, _, int_m = _latest_duration("InterestExpense", target_end=period_end)
    if interest_exp is None:
        interest_exp, _, _, int_m = _latest_duration("InterestExpenseDebt", target_end=period_end)

    flow_months = ocf_m or capex_m or ebit_m or int_m
    fcf = (ocf - capex) if (ocf is not None and capex is not None) else None
    fcf_ann = (fcf * (12.0 / flow_months)) if (fcf is not None and flow_months and flow_months > 0) else None
    ebitda = (ebit + da) if (ebit is not None and da is not None) else None
    ebit_cov = (ebit / interest_exp) if (ebit is not None and interest_exp and interest_exp > 0) else None
    ebitda_cov = (ebitda / interest_exp) if (ebitda is not None and interest_exp and interest_exp > 0) else None
    cash_to_12m_wall = (cash / debt_due_12m) if (cash is not None and debt_due_12m and debt_due_12m > 0) else None
    near_term_wall_squeeze = bool(cash_to_12m_wall is not None and cash_to_12m_wall < 1.0)

    return {
        "ticker": ticker,
        "issuer": issuer_name,
        "cik": cik,
        "period_end": period_end,
        "form": form_label,
        "fp": fp_lbl,
        "flow_months": flow_months,
        "cash_bn": round(cash / 1e9, 2) if cash is not None else None,
        "restricted_cash_bn": round(rc_total / 1e9, 2) if rc_total is not None else None,
        "funded_debt_bn": round(funded_debt / 1e9, 2) if funded_debt is not None else None,
        "leases_bn": round(total_leases / 1e9, 2) if total_leases is not None else None,
        "total_debt_leases_bn": round(total_debt_and_leases / 1e9, 2) if total_debt_and_leases is not None else None,
        "unrec_purchase_bn": round(unrec_purchase / 1e9, 2) if unrec_purchase is not None else None,
        "debt_due_12m_bn": round(debt_due_12m / 1e9, 2) if debt_due_12m is not None else None,
        "lease_due_12m_bn": round(lease_due_12m / 1e9, 2) if lease_due_12m is not None else None,
        "cash_to_12m_wall": round(cash_to_12m_wall, 2) if cash_to_12m_wall is not None else None,
        "near_term_wall_squeeze": near_term_wall_squeeze,
        "ocf_bn": round(ocf / 1e9, 2) if ocf is not None else None,
        "capex_bn": round(capex / 1e9, 2) if capex is not None else None,
        "fcf_bn": round(fcf / 1e9, 2) if fcf is not None else None,
        "fcf_ann_bn": round(fcf_ann / 1e9, 2) if fcf_ann is not None else None,
        "ebit_bn": round(ebit / 1e9, 2) if ebit is not None else None,
        "ebitda_bn": round(ebitda / 1e9, 2) if ebitda is not None else None,
        "interest_exp_bn": round(interest_exp / 1e9, 2) if interest_exp is not None else None,
        "ebit_interest_cov": round(ebit_cov, 2) if ebit_cov is not None else None,
        "ebitda_interest_cov": round(ebitda_cov, 2) if ebitda_cov is not None else None,
        "rpo_bn": round(rpo / 1e9, 2) if rpo is not None else None,
        "cust_prepay_bn": round(cust_prepay / 1e9, 2) if cust_prepay is not None else None,
    }


def fetch_sec_xbrl_fundamentals(
    issuers: Tuple[Tuple[str, str, str], ...] = SEC_DEBT_ISSUERS,
    *,
    user_agent: str = SEC_DEFAULT_USER_AGENT,
    pace_sec: float = 0.15,
    feed_states: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Dict[str, Any]]:
    """Fetch audited SEC EDGAR XBRL companyfacts for ORCL and CRWV with per-issuer fault isolation."""
    out: Dict[str, Dict[str, Any]] = {}
    errors: List[Tuple[str, str, bool]] = []
    for idx, (tkr, name, cik) in enumerate(issuers):
        if idx > 0 and pace_sec > 0:
            time.sleep(pace_sec)
        url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"
        try:
            raw = _common_http_get_bytes(
                url,
                timeout=20,
                max_bytes=18_000_000,
                user_agent=user_agent,
                accept="application/json",
            )
            payload = json.loads(raw.decode("utf-8"))
            parsed = parse_sec_xbrl_fundamentals(tkr, name, cik, payload)
            if parsed:
                out[tkr] = parsed
            else:
                errors.append((tkr, "empty_xbrl", False))
        except Exception as exc:
            reason, retryable = _classify_fetch_error(exc)
            errors.append((tkr, reason, retryable))
            print(f"[warn] SEC XBRL companyfacts fetch failed for {tkr}: {exc}", file=sys.stderr)

    if feed_states is not None:
        as_of = max((v.get("period_end", "") for v in out.values()), default="")
        if not out:
            feed_states["sec_xbrl_fundamentals"] = make_feed_state(
                "SEC XBRL (`ORCL / CRWV Balance Sheet`)",
                "unavailable",
                reason="; ".join(f"{t}: {r}" for t, r, _ in errors) or "unavailable",
                retryable=any(rt for _, _, rt in errors) if errors else True,
            )
        elif errors:
            feed_states["sec_xbrl_fundamentals"] = make_feed_state(
                "SEC XBRL (`ORCL / CRWV Balance Sheet`)",
                "degraded",
                as_of=as_of,
                reason="; ".join(f"{t}: {r}" for t, r, _ in errors),
                retryable=any(rt for _, _, rt in errors),
                detail=f"{len(out)}/{len(issuers)} issuers",
            )
        else:
            bits = []
            for t in ("CRWV", "ORCL"):
                v = out.get(t)
                if v and v.get("total_debt_leases_bn") is not None:
                    bits.append(f"{t} ${v['total_debt_leases_bn']:.0f}B")
            feed_states["sec_xbrl_fundamentals"] = make_feed_state(
                "SEC XBRL (`ORCL / CRWV Balance Sheet`)",
                "ok",
                as_of=as_of,
                detail=" / ".join(bits) if bits else f"{len(out)}/{len(issuers)} issuers",
            )
    return out


CREDIT_NEWS_NOISE_PATTERNS = (
    r"\bnet worth\b",
    r"\bbillionaire(?:s)?\b",
    r"\brichest (?:people|person|men|man)\b",
    r"\bfortune\b",
    r"\blarry ellison.{0,25}(?:wealth|fortune|rich)\b",
    r"\bstock price today\b",
    r"\bshould you buy\b",
    r"\bmotley fool\b",
    r"\bbeincrypto\b",
    r"\bcoinpedia\b",
    r"\bcryptorank\b",
    r"\bbenzinga\b",
    r"24/7 wall st",
    r"\bjust made a .{0,30} bet\b",
    r"\bit isn.?t on the stock\b",
    r"\bhere.?s why\b",
    r"\bwhat to know about\b",
    r"\bwhy .* stock (?:is |was )?(?:up|down|moving)\b",
)


def is_credit_news_noise(title: str, source: str = "") -> bool:
    """Return True for non-credit clickbait/wealth/crypto/quote-spam headlines."""
    low = f"{title} {source}".lower()
    for pat in CREDIT_NEWS_NOISE_PATTERNS:
        if re.search(pat, low):
            return True
    return False


def classify_credit_news_tag(title: str) -> str:
    """Assign a concise institutional credit catalyst tag to a headline."""
    low = title.lower()
    if any(k in low for k in ("moody", "fitch", "s&p", "downgrade", "upgrade", "junk", "fallen angel", "rating")):
        return "[RATING]"
    if any(k in low for k in ("blue owl", "private credit", "spv", "bdc", "direct lending", "blackstone", "apollo", "ares", "stargate")):
        return "[SPV / PRIVATE CREDIT]"
    if any(k in low for k in ("cds", "credit default", "debt insurance", "spread", "swap", "hedging")):
        return "[CDS / SPREADS]"
    if any(k in low for k in ("bond", "notes", "offering", "issuance", "shelf", "convertible", "billion debt", "debt sale", "debt deluge")):
        return "[ISSUANCE]"
    if any(k in low for k in ("refinanc", "covenant", "default", "maturity", "debt wall", "liquidity", "credit facility", "loan", "financing squeeze", "fully funded", "term loan")):
        return "[REFI / COVENANT]"
    if any(k in low for k in ("openai", "backlog", "rpo", "hyperscaler capex", "nuclear ppa", "data center power")):
        return "[COUNTERPARTY / RPO]"
    return "[CREDIT]"


def _title_tokens(title: str) -> set[str]:
    stops = {"the", "and", "for", "with", "that", "from", "into", "over", "amid", "says", "after", "more", "than"}
    return {t for t in re.findall(r"[a-z0-9]{3,}", title.lower()) if t not in stops}


def _is_jaccard_duplicate(tokens: set[str], seen_sets: List[set[str]], threshold: float = 0.75) -> bool:
    if not tokens:
        return False
    for prev in seen_sets:
        union = tokens | prev
        if union and (len(tokens & prev) / len(union)) >= threshold:
            return True
    return False


def fetch_credit_news(
    limit: int = 8,
    *,
    ref_date: Optional[dt.date] = None,
    max_age_days: int = 30,
    feed_states: Optional[Dict[str, Dict[str, Any]]] = None,
) -> List[Dict[str, str]]:
    """Fetch noise-filtered, recency-gated (<=30d), Jaccard-deduplicated, catalyst-tagged AI credit headlines from Google News RSS.

    Normative spec: docs/specs/ai-credit/equity-spv-filings.md (INV-AC-NEWS-1).
    """
    query = (
        '("Oracle" OR "CoreWeave" OR "Blue Owl" OR "SoftBank" OR "Stargate" OR "Equinix" OR "Vistra" OR "hyperscaler") '
        '(CDS OR "credit default" OR bond OR debt OR Moody OR "S&P" OR Fitch OR SPV OR "private credit" OR financing)'
    )
    url = build_google_news_rss_url(f"{query} when:7d")
    candidates: List[Tuple[int, int, int, Dict[str, str]]] = []
    seen_prefix: set[str] = set()
    seen_tokens: List[set[str]] = []
    err_info: Optional[Tuple[str, bool]] = None
    try:
        xml_text = http_get(url, timeout=15)
        entries = parse_rss_feed(
            xml_text,
            default_source="",
            strip_source_suffix=True,
            unescape_html=True,
        )
        for idx, entry in enumerate(entries):
            title, link, source, pub = entry.title, entry.link, entry.source, entry.raw_pub_date
            if not title or not link:
                continue
            if is_credit_news_noise(title, source):
                continue
            pub_short = ""
            dt_obj: Optional[dt.datetime] = None
            if pub:
                try:
                    dt_obj = dt.datetime.strptime(pub[:25].strip(), "%a, %d %b %Y %H:%M:%S")
                    pub_short = dt_obj.strftime("%b %d")
                except ValueError:
                    pub_short = pub[:16]
            if dt_obj is not None and ref_date is not None:
                if (ref_date - dt_obj.date()).days > max_age_days:
                    continue
            norm = re.sub(r"[^a-z0-9]+", "", title.lower())[:50]
            toks = _title_tokens(title)
            if norm in seen_prefix or _is_jaccard_duplicate(toks, seen_tokens, threshold=0.75):
                continue
            seen_prefix.add(norm)
            seen_tokens.append(toks)
            # Sort dated items newest-first; keep undated items (e.g., fixture XML) after dated items in original order
            sort_key = (0, -int(dt_obj.replace(tzinfo=dt.timezone.utc).timestamp()), idx) if dt_obj is not None else (1, idx, idx)
            candidates.append(
                (
                    sort_key[0],
                    sort_key[1],
                    sort_key[2],
                    {
                        "title": title,
                        "link": link,
                        "source": source or "News",
                        "date": pub_short,
                        "tag": classify_credit_news_tag(title),
                    },
                )
            )
    except Exception as exc:
        err_info = _classify_fetch_error(exc)
        print(f"[warn] Google News RSS fetch failed: {exc}", file=sys.stderr)
    candidates.sort(key=lambda c: (c[0], c[1], c[2]))
    items = [c[3] for c in candidates[:limit]]
    if feed_states is not None:
        if err_info:
            feed_states["news_rss"] = make_feed_state(
                "Google News (`Credit RSS`)",
                "unavailable",
                reason=err_info[0],
                retryable=err_info[1],
            )
        else:
            feed_states["news_rss"] = make_feed_state(
                "Google News (`Credit RSS`)",
                "ok" if items else "degraded",
                as_of=f"<={max_age_days}d window",
                reason="" if items else "no_matching_headlines",
                retryable=False,
                detail=f"{len(items)} headlines" if items else "0 headlines",
            )
    return items


def load_history(path: Path) -> Dict[str, Dict[str, str]]:
    return load_csv_by_date(path, columns=HISTORY_FIELDS, strip_values=True)


def save_history(path: Path, rows: Dict[str, Dict[str, str]]) -> List[Dict[str, str]]:
    ordered = [rows[d] for d in sorted(rows.keys())]
    return write_csv_rows(path, HISTORY_FIELDS, ordered)


def _csv_row_age_days(date_str: str, ref_date: Optional[dt.date]) -> Optional[int]:
    """Return non-negative calendar-day age of an ISO date relative to ref_date."""
    return iso_date_age_days(date_str, ref_date, clamp_non_negative=True)


def _load_dated_csv_rows(csv_path: Path) -> Tuple[List[Tuple[dt.date, str, Dict[str, str]]], str]:
    """Read chronologically sorted (date_obj, iso_str, clean_row) tuples from a repo history CSV."""
    return load_dated_csv_rows(csv_path)


def _find_prior_csv_value(
    dated_rows: List[Tuple[dt.date, str, Dict[str, str]]],
    latest_d: dt.date,
    col: str,
    min_days: int = 5,
    max_days: int = 10,
    target_days: int = 7,
) -> Optional[float]:
    return find_prior_csv_value(
        dated_rows,
        latest_d,
        col,
        min_days=min_days,
        max_days=max_days,
        target_days=target_days,
    )


def load_upstream_macro_context(
    fedwatch_csv: Optional[Path],
    gpu_csv: Optional[Path],
    *,
    gpu_index_csv: Optional[Path] = None,
    ref_date: Optional[dt.date] = None,
    max_age_days: int = CROSS_CONTEXT_MAX_AGE_DAYS,
    feed_states: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Load row-coherent upstream FedWatch rates & GPU rental clearing CSVs with <=7d staleness TTL.

    Falls back to gpu-market-index.csv for 30d/MoM GPU drift when gpu-rent-history.csv has <5d settle history.
    Normative spec: docs/specs/ai-credit/cross-monitor.md.
    """
    ctx: Dict[str, Any] = {"fedwatch": {"_meta": {"missing": True, "stale": False}}, "gpu": {"_meta": {"missing": True, "stale": False}}}

    # 1. FedWatch & US Rates CSV (06:25 HKT)
    if fedwatch_csv:
        rows, err = _load_dated_csv_rows(fedwatch_csv)
        if not rows:
            ctx["fedwatch"] = {"_meta": {"missing": True, "stale": False, "error": err}}
            if feed_states is not None:
                feed_states["fedwatch_csv"] = make_feed_state(
                    "Local CSV (`fedwatch-history.csv`)",
                    "unavailable",
                    reason=err or "missing",
                    retryable=False,
                )
        else:
            lat_d, lat_iso, lat_row = rows[-1]
            age = _csv_row_age_days(lat_iso, ref_date)
            if age is not None and age > max_age_days:
                ctx["fedwatch"] = {"_meta": {"date": lat_iso, "age_days": age, "stale": True, "missing": False}}
                if feed_states is not None:
                    feed_states["fedwatch_csv"] = make_feed_state(
                        "Local CSV (`fedwatch-history.csv`)",
                        "degraded",
                        as_of=lat_iso,
                        reason=f"stale >{max_age_days}d ({age}d old — excluded from active score)",
                        retryable=False,
                    )
            else:
                us5y = parse_float(lat_row.get("us5y"))
                us10y = parse_float(lat_row.get("us10y"))
                real10 = parse_float(lat_row.get("real_10y"))
                be10 = parse_float(lat_row.get("be_10y"))
                p5 = _find_prior_csv_value(rows[:-1], lat_d, "us5y")
                p10 = _find_prior_csv_value(rows[:-1], lat_d, "us10y")
                us5y_1w_bp = round((us5y - p5) * 100.0, 1) if (us5y is not None and p5 is not None) else None
                us10y_1w_bp = round((us10y - p10) * 100.0, 1) if (us10y is not None and p10 is not None) else None
                real_squeeze = bool(
                    (real10 is not None and real10 >= REAL_10Y_STRESS_PCT)
                    or (us10y is not None and us10y >= US10Y_SQUEEZE_PCT)
                )
                ctx["fedwatch"] = {
                    "date": lat_iso,
                    "us5y": us5y,
                    "us10y": us10y,
                    "real_10y": real10,
                    "be_10y": be10,
                    "effr": parse_float(lat_row.get("effr")),
                    "sofr": parse_float(lat_row.get("sofr")),
                    "regime": lat_row.get("regime", ""),
                    "recession_prob_pct": parse_float(lat_row.get("recession_prob_pct")),
                    "cpi_yoy_implied": parse_float(lat_row.get("cpi_yoy_implied")),
                    "nfp_implied_k": parse_float(lat_row.get("nfp_implied_k")),
                    "us5y_1w_bp": us5y_1w_bp,
                    "us10y_1w_bp": us10y_1w_bp,
                    "real_rate_squeeze": real_squeeze,
                    "_meta": {"date": lat_iso, "age_days": age, "stale": False, "missing": False},
                }
                if feed_states is not None:
                    bits = []
                    if us5y is not None:
                        bits.append(f"5Y {us5y:.2f}%")
                    if us10y is not None:
                        bits.append(f"10Y {us10y:.2f}%")
                    if real10 is not None:
                        bits.append(f"Real {real10:.2f}%")
                    feed_states["fedwatch_csv"] = make_feed_state(
                        "Local CSV (`fedwatch-history.csv`)",
                        "ok",
                        as_of=lat_iso,
                        detail=" / ".join(bits) if bits else "loaded",
                    )

    # 2. GPU Rental Pricing CSV (06:20 HKT) + optional gpu-market-index.csv drift fallback
    if gpu_csv:
        rows, err = _load_dated_csv_rows(gpu_csv)
        if not rows:
            ctx["gpu"] = {"_meta": {"missing": True, "stale": False, "error": err}}
            if feed_states is not None:
                feed_states["gpu_rent_csv"] = make_feed_state(
                    "Local CSV (`gpu-rent-history.csv`)",
                    "unavailable",
                    reason=err or "missing",
                    retryable=False,
                )
        else:
            lat_d, lat_iso, lat_row = rows[-1]
            age = _csv_row_age_days(lat_iso, ref_date)
            if age is not None and age > max_age_days:
                ctx["gpu"] = {"_meta": {"date": lat_iso, "age_days": age, "stale": True, "missing": False}}
                if feed_states is not None:
                    feed_states["gpu_rent_csv"] = make_feed_state(
                        "Local CSV (`gpu-rent-history.csv`)",
                        "degraded",
                        as_of=lat_iso,
                        reason=f"stale >{max_age_days}d ({age}d old — excluded from active score)",
                        retryable=False,
                    )
            else:
                s_h100 = parse_float(lat_row.get("settle_h100"))
                s_b200 = parse_float(lat_row.get("settle_b200"))
                s_b300 = parse_float(lat_row.get("settle_b300"))
                c_h100 = parse_float(lat_row.get("coreweave_h100"))
                c_b200 = parse_float(lat_row.get("coreweave_b200"))
                n_h100 = parse_float(lat_row.get("nebius_h100"))
                n_b200 = parse_float(lat_row.get("nebius_b200"))

                # Compute <=35d clearing-rate drift (prefer ~28d lookback, else >=5d)
                def _pct_drift(src_rows: List[Tuple[dt.date, str, Dict[str, str]]], ref_dt: dt.date, col: str, cur_v: Optional[float], *, min_d: int = 5, max_d: int = 35, target_d: int = 28) -> Optional[float]:
                    if cur_v is None or cur_v <= 0:
                        return None
                    prev = _find_prior_csv_value(src_rows, ref_dt, col, min_days=min_d, max_days=max_d, target_days=target_d)
                    if prev is None or prev <= 0:
                        return None
                    return round(((cur_v / prev) - 1.0) * 100.0, 1)

                h100_drift = _pct_drift(rows[:-1], lat_d, "settle_h100", s_h100)
                b200_drift = _pct_drift(rows[:-1], lat_d, "settle_b200", s_b200)
                b300_drift = _pct_drift(rows[:-1], lat_d, "settle_b300", s_b300)

                idx_rows: List[Tuple[dt.date, str, Dict[str, str]]] = []
                idx_h100_drift: Optional[float] = None
                idx_b200_drift: Optional[float] = None
                idx_b300_drift: Optional[float] = None
                idx_date = ""
                idx_row_latest: Optional[Dict[str, str]] = None
                if gpu_index_csv:
                    idx_rows, _idx_err = _load_dated_csv_rows(gpu_index_csv)
                    if idx_rows:
                        id_d, idx_date, id_row = idx_rows[-1]
                        idx_age = _csv_row_age_days(idx_date, ref_date)
                        if idx_age is None or idx_age <= 45:
                            idx_row_latest = id_row
                            if h100_drift is None and b200_drift is None and b300_drift is None and len(idx_rows) >= 2:
                                idx_h100_drift = _pct_drift(idx_rows[:-1], id_d, "h100_idx", parse_float(id_row.get("h100_idx")), min_d=14, max_d=65, target_d=30)
                                idx_b200_drift = _pct_drift(idx_rows[:-1], id_d, "b200_idx", parse_float(id_row.get("b200_idx")), min_d=14, max_d=65, target_d=30)
                                idx_b300_drift = _pct_drift(idx_rows[:-1], id_d, "b300_idx", parse_float(id_row.get("b300_idx")), min_d=14, max_d=65, target_d=30)

                if any(v is not None for v in (h100_drift, b200_drift, b300_drift)):
                    drift_source = "daily_settle"
                elif any(v is not None for v in (idx_h100_drift, idx_b200_drift, idx_b300_drift)):
                    drift_source = "market_index"
                else:
                    drift_source = "none"
                has_drift = drift_source != "none"

                lts_vals: List[float] = []
                if idx_row_latest is not None:
                    for s_val, i_col in ((s_b300, "b300_idx"), (s_b200, "b200_idx"), (s_h100, "h100_idx")):
                        i_val = parse_float(idx_row_latest.get(i_col))
                        if s_val is not None and s_val > 0 and i_val is not None and i_val > 0:
                            lts_vals.append(round(((s_val / i_val) - 1.0) * 100.0, 1))
                worst_lts_pct: Optional[float] = min(lts_vals) if lts_vals else None
                list_to_settle_impairment = any(d <= -30.0 for d in lts_vals)

                crwv_h100_prem = (
                    round(((c_h100 / s_h100) - 1.0) * 100.0, 1)
                    if (c_h100 is not None and s_h100 and s_h100 > 0)
                    else None
                )
                active_drifts = (
                    (h100_drift, b200_drift, b300_drift)
                    if drift_source == "daily_settle"
                    else (idx_h100_drift, idx_b200_drift, idx_b300_drift)
                )
                impairment = bool(
                    any(d is not None and d <= -8.0 for d in active_drifts)
                    or list_to_settle_impairment
                )
                ctx["gpu"] = {
                    "date": lat_iso,
                    "settle_h100": s_h100,
                    "settle_b200": s_b200,
                    "settle_b300": s_b300,
                    "coreweave_h100": c_h100,
                    "coreweave_b200": c_b200,
                    "nebius_h100": n_h100,
                    "nebius_b200": n_b200,
                    "settle_h100_drift_pct": h100_drift,
                    "settle_b200_drift_pct": b200_drift,
                    "settle_b300_drift_pct": b300_drift,
                    "index_h100_drift_pct": idx_h100_drift,
                    "index_b200_drift_pct": idx_b200_drift,
                    "index_b300_drift_pct": idx_b300_drift,
                    "index_date": idx_date,
                    "drift_source": drift_source,
                    "has_drift": has_drift,
                    "worst_list_to_settle_pct": worst_lts_pct,
                    "list_to_settle_impairment": list_to_settle_impairment,
                    "crwv_h100_prem_pct": crwv_h100_prem,
                    "collateral_impairment": impairment,
                    "_meta": {"date": lat_iso, "age_days": age, "stale": False, "missing": False},
                }
                if feed_states is not None:
                    bits = []
                    if s_b200 is not None:
                        bits.append(f"B200 ${s_b200:.2f}")
                    if s_h100 is not None:
                        bits.append(f"H100 ${s_h100:.2f}")
                    if drift_source == "market_index":
                        bits.append("drift: idx fallback")
                    elif drift_source == "none":
                        bits.append("drift N/A (<5d)")
                    feed_states["gpu_rent_csv"] = make_feed_state(
                        "Local CSV (`gpu-rent-history.csv`)",
                        "ok",
                        as_of=lat_iso,
                        detail=" / ".join(bits) if bits else "loaded",
                    )

    return ctx


def classify_regime(
    orcl_bp: Optional[float],
    crwv_bp: Optional[float],
    *,
    orcl_1w: Optional[float] = None,
    crwv_1w: Optional[float] = None,
    hyp_5y_bp: Optional[float] = None,
    orcl_5s10s: Optional[float] = None,
) -> Tuple[str, str]:
    """Classify AI credit stress regime with fail-closed DATA UNAVAILABLE guard and velocity tie-break.

    Normative spec: docs/specs/ai-credit/regime-scorecard.md (INV-AC-REGIME-1).
    """
    if hyp_5y_bp is not None and hyp_5y_bp >= 85.0:
        return (
            "HYPERSCALER CONTAGION",
            f"Core IG hyperscaler 5Y cash spreads widened to {hyp_5y_bp:.1f} bp (>= 85 bp) — AI credit stress is spilling beyond leveraged neoclouds into Big Tech funding.",
        )
    if orcl_bp is None and crwv_bp is None:
        if orcl_5s10s is not None and orcl_5s10s <= 0.0:
            return (
                "ACUTE STRESS",
                "ORCL 5s10s cash credit curve inverted while primary 5Y CDS feeds were unavailable — verify funding stress.",
            )
        return (
            "DATA UNAVAILABLE",
            "Primary single-name 5Y CDS barometers (`ORCL`, `CRWV`) were unavailable — refusing to infer calm credit conditions.",
        )
    o = orcl_bp or 0.0
    c = crwv_bp or 0.0
    if o >= ORCL_CDS_ACUTE_BP or c >= CRWV_CDS_ACUTE_BP or (orcl_5s10s is not None and orcl_5s10s <= 0.0):
        return (
            "ACUTE STRESS",
            "Acute AI debt-stress territory (ORCL >= 400 bp, CRWV >= 1,300 bp, or ORCL 5s10s credit curve inverted). Expect severe neocloud multiple compression.",
        )
    if o >= ORCL_CDS_ELEVATED_BP or c >= CRWV_CDS_ELEVATED_BP:
        is_widening = (orcl_1w is not None and orcl_1w > 5.0) or (crwv_1w is not None and crwv_1w > 25.0)
        is_tightening = (orcl_1w is not None and orcl_1w <= -5.0) or (crwv_1w is not None and crwv_1w <= -20.0)
        if is_widening and is_tightening:
            net_vel = ((orcl_1w or 0.0) / 10.0) + ((crwv_1w or 0.0) / 50.0)
            is_widening = net_vel >= 0.0
            is_tightening = not is_widening
        if is_widening:
            return (
                "ELEVATED (WIDENING)",
                "Spreads remain elevated (ORCL 300–400 bp / CRWV 1,000–1,300 bp) and are actively widening WoW — caution on adding leveraged AI beta (`NBIS`, `BE`).",
            )
        if is_tightening:
            return (
                "ELEVATED (TIGHTENING)",
                "Spreads remain structurally elevated (ORCL 300–400 bp / CRWV 1,000–1,300 bp) vs. 2025 norms, but 1W tightening signals easing acute pressure.",
            )
        return (
            "ELEVATED",
            "Credit spreads remain elevated vs. 2025 norms (ORCL 300–400 bp / CRWV 1,000–1,300 bp); watch for break < 300 / < 1,000 bp.",
        )
    if orcl_bp is None or crwv_bp is None:
        return (
            "PARTIAL DATA / VERIFY CDS",
            "One primary 5Y CDS barometer (`ORCL` or `CRWV`) was unavailable — refusing to infer normalizing credit conditions.",
        )
    return (
        "NORMALIZING",
        "AI credit spreads have cooled below key stress thresholds (ORCL < 300 bp and CRWV < 1,000 bp) — constructive for AI infrastructure multiples.",
    )


def _lookup_cds_for_date_strict(
    series_map: Dict[str, Dict],
    ticker: str,
    target_date: str,
    *,
    max_lag_days: int = 2,
) -> Tuple[Optional[float], str, Optional[int]]:
    """Return (spread_bp, matched_cds_date, lag_days) strictly within <= max_lag_days of target_date.

    Prevents silent cross-week CDS-vs-bond basis mismatches (spec: docs/specs/ai-credit/trace-bonds.md).
    """
    ds = series_map.get(ticker)
    if not ds:
        return None, "", None
    daily = ds.get("daily") or {}
    if not daily:
        return None, "", None
    if target_date and target_date in daily:
        return daily[target_date].get("spread_bp"), target_date, 0
    if not target_date:
        lat = ds.get("latest")
        if lat:
            return lat.get("spread_bp"), lat.get("date", ""), 0
        return None, "", None
    try:
        tgt_dt = dt.date.fromisoformat(target_date[:10])
    except ValueError:
        return None, "", None
    best: Optional[Tuple[int, str, Optional[float]]] = None
    for d, rec in daily.items():
        try:
            lag = abs((tgt_dt - dt.date.fromisoformat(d[:10])).days)
        except ValueError:
            continue
        if best is None or lag < best[0]:
            best = (lag, d, rec.get("spread_bp"))
    if best is None:
        return None, "", None
    lag, best_d, sp = best
    if lag <= max_lag_days:
        return sp, best_d, lag
    return None, best_d, lag


def evaluate_credit_equity_divergence(
    ticker: str,
    eq_1m: Optional[float],
    cds_bp: Optional[float],
    bond_px: Optional[float],
    cds_1w: Optional[float],
    *,
    short_float: Optional[float] = None,
    rel_vol: Optional[float] = None,
) -> str:
    """Flag institutional credit-vs-equity divergences (verifying short squeeze via Finviz short float)."""
    rv_tag = f", RV {rel_vol:.1f}x" if (rel_vol is not None and rel_vol >= 1.5) else ""
    if ticker == "CRWV" and eq_1m is not None and bond_px is not None:
        if eq_1m >= 15.0 and bond_px < 85.0:
            if short_float is not None and short_float >= 15.0:
                return (
                    f"**SHORT-SQUEEZE DIVERGENCE:** Equity `{eq_1m:+.1f}%` 1M (SI `{short_float:.1f}%`{rv_tag}) "
                    f"while HoldCo bond stays distressed at **{bond_px:.2f}** — fade until bond clears 88–90."
                )
            return (
                f"**DIVERGENCE:** Equity `{eq_1m:+.1f}%` 1M while HoldCo bond stays distressed at **{bond_px:.2f}** "
                f"— equity bounce unconfirmed until bond clears 88–90."
            )
        if eq_1m <= -15.0 and cds_1w is not None and cds_1w <= -30.0:
            return f"**BULLISH CREDIT LEAD:** CDS tightened `{cds_1w:+.1f} bp` 1W despite weak equity (`{eq_1m:+.1f}%` 1M)."
    if ticker == "ORCL" and eq_1m is not None and cds_bp is not None:
        if cds_bp >= ORCL_CDS_ACUTE_BP:
            return f"**FALLEN-ANGEL RISK:** 5Y CDS at **{cds_bp:.1f} bp** pricing sub-IG risk."
        if eq_1m >= 8.0 and cds_bp >= 340.0:
            return f"**WATCH:** Equity bounced `{eq_1m:+.1f}%` 1M, but 5Y CDS still wide at **{cds_bp:.1f} bp** — credit not yet confirming."
    if cds_bp is not None:
        return f"Aligned with 5Y CDS ({cds_bp:.1f} bp)"
    return "Watchlist / Funding Read-Through"


@dataclass(frozen=True)
class CreditScorecardInputs:
    """Bundled pure inputs for the 8-signal AI Credit Stress Scorecard."""

    regime: str
    orcl_bp: Optional[float] = None
    crwv_bp: Optional[float] = None
    hyp_5y_bp: Optional[float] = None
    orcl_ford_prem: Optional[float] = None
    orcl_bbb_prem: Optional[float] = None
    orcl_5s10s: Optional[float] = None
    orcl_front_slope: Optional[float] = None
    crwv_front_slope: Optional[float] = None
    crwv_conv_px: Optional[float] = None
    crwv_excess_basis: Optional[float] = None
    orcl_excess_basis: Optional[float] = None
    crwv_eq_1m: Optional[float] = None
    crwv_bond_px: Optional[float] = None
    owl_ytd: Optional[float] = None
    owl_dd_52w: Optional[float] = None
    bizd_stressed: bool = False
    obdc_5y_bp: Optional[float] = None
    obdc_arcc_spread: Optional[float] = None
    power_ipp_avg_bp: Optional[float] = None
    dc_reit_avg_bp: Optional[float] = None
    xbrl_fundamentals: Optional[Dict[str, Dict[str, Any]]] = None
    tauric_oas_stale: bool = False
    upstream_context: Optional[Dict[str, Any]] = None
    sec_filings: Optional[List[Dict[str, Any]]] = None


def _score_cds_and_contagion_pillars(
    inp: CreditScorecardInputs,
    components: List[Tuple[str, int, str]],
    alerts: List[str],
) -> int:
    active = 0
    # 1. Core 5Y CDS Regime & Momentum (-3..+2)
    if inp.orcl_bp is not None or inp.crwv_bp is not None:
        active += 1
        if (
            (inp.orcl_bp is not None and inp.orcl_bp >= ORCL_CDS_ACUTE_BP)
            or (inp.crwv_bp is not None and inp.crwv_bp >= CRWV_CDS_ACUTE_BP)
            or inp.regime in ("ACUTE STRESS", "HYPERSCALER CONTAGION")
        ):
            d1 = -3
            desc1 = f"Acute CDS / contagion stress ({inp.regime}; ORCL {fmt_bp(inp.orcl_bp)} / CRWV {fmt_bp(inp.crwv_bp)})"
            alerts.append(f"**ACUTE CDS STRESS:** `ORCL` {fmt_bp(inp.orcl_bp)} / `CRWV` {fmt_bp(inp.crwv_bp)} ({inp.regime}).")
        elif inp.regime == "ELEVATED (WIDENING)":
            d1 = -2
            desc1 = f"Elevated & widening WoW (ORCL {fmt_bp(inp.orcl_bp)} / CRWV {fmt_bp(inp.crwv_bp)})"
            alerts.append("**WIDENING AI CDS:** Spreads remain elevated and moving wider WoW.")
        elif inp.regime == "ELEVATED":
            d1 = -1
            desc1 = f"Structurally elevated (ORCL {fmt_bp(inp.orcl_bp)} / CRWV {fmt_bp(inp.crwv_bp)})"
        elif inp.regime == "ELEVATED (TIGHTENING)":
            d1 = 0
            desc1 = f"Elevated but tightening WoW (ORCL {fmt_bp(inp.orcl_bp)} / CRWV {fmt_bp(inp.crwv_bp)})"
        elif inp.regime == "PARTIAL DATA / VERIFY CDS" or inp.orcl_bp is None or inp.crwv_bp is None:
            d1 = 0
            desc1 = f"Partial CDS coverage — neutral pending missing barometer (ORCL {fmt_bp(inp.orcl_bp)} / CRWV {fmt_bp(inp.crwv_bp)})"
        else:
            d1 = 2
            desc1 = f"Normalized below stress thresholds (ORCL {fmt_bp(inp.orcl_bp)} / CRWV {fmt_bp(inp.crwv_bp)})"
        components.append(("1. Core 5Y CDS Regime", d1, desc1))

    # 2. Hyperscaler IG Contagion (-2..+1)
    if inp.hyp_5y_bp is not None:
        active += 1
        if inp.hyp_5y_bp >= 85.0:
            d2 = -2
            desc2 = f"Hyperscaler 5Y avg {inp.hyp_5y_bp:.1f} bp (>= 85 bp contagion)"
            alerts.append(f"**HYPERSCALER CONTAGION:** Big Tech 5Y cash spreads hit {inp.hyp_5y_bp:.1f} bp (>= 85 bp).")
        elif inp.hyp_5y_bp >= 70.0:
            d2 = -1
            desc2 = f"Hyperscaler 5Y avg {inp.hyp_5y_bp:.1f} bp (watch 70–85 bp)"
        elif inp.hyp_5y_bp < 60.0:
            d2 = 1
            desc2 = f"Hyperscaler 5Y avg {inp.hyp_5y_bp:.1f} bp (contained < 60 bp)"
        else:
            d2 = 0
            desc2 = f"Hyperscaler 5Y avg {inp.hyp_5y_bp:.1f} bp (neutral 60–70 bp)"
        components.append(("2. Hyperscaler IG Contagion", d2, desc2))

    # 3. Idiosyncratic AI Premium (-1..+1) — ignores stale Tauric OAS
    eff_bbb_prem = None if inp.tauric_oas_stale else inp.orcl_bbb_prem
    if inp.orcl_ford_prem is not None or eff_bbb_prem is not None:
        active += 1
        if (inp.orcl_ford_prem is not None and inp.orcl_ford_prem >= 175.0) or (eff_bbb_prem is not None and eff_bbb_prem >= 200.0):
            d3 = -1
            desc3 = f"Wide idiosyncratic AI premium (ORCL−F {fmt_chg(inp.orcl_ford_prem)}; ORCL−BBB {fmt_chg(eff_bbb_prem)})"
        elif inp.orcl_ford_prem is not None and inp.orcl_ford_prem <= 80.0:
            d3 = 1
            desc3 = f"Contained AI premium (ORCL−F {fmt_chg(inp.orcl_ford_prem)})"
        else:
            d3 = 0
            desc3 = f"Moderate AI premium (ORCL−F {fmt_chg(inp.orcl_ford_prem)})"
        components.append(("3. Idiosyncratic AI Premium", d3, desc3))
    return active


def _score_curve_and_basis_pillars(
    inp: CreditScorecardInputs,
    components: List[Tuple[str, int, str]],
    alerts: List[str],
) -> int:
    active = 0
    # 4. Credit Curve & Audited 12M Refi Wall (-2..+1)
    crwv_xbrl = (inp.xbrl_fundamentals or {}).get("CRWV") or {}
    crwv_wall_squeeze = bool(crwv_xbrl.get("near_term_wall_squeeze"))
    has_curve = any(v is not None for v in (inp.orcl_5s10s, inp.orcl_front_slope, inp.crwv_front_slope, inp.crwv_conv_px)) or bool(crwv_xbrl.get("debt_due_12m_bn"))
    if has_curve:
        active += 1
        inv_5s10s = inp.orcl_5s10s is not None and inp.orcl_5s10s <= 0.0
        inv_front = (inp.orcl_front_slope is not None and inp.orcl_front_slope < 0.0) or (inp.crwv_front_slope is not None and inp.crwv_front_slope < 0.0)
        deep_busted_cv = inp.crwv_conv_px is not None and inp.crwv_conv_px < 65.0
        if inv_5s10s or inv_front:
            d4 = -2
            desc4 = f"Curve inversion / near-term refi wall (ORCL 5s10s {fmt_chg(inp.orcl_5s10s)})"
            alerts.append(f"**CREDIT CURVE INVERSION:** Near-term maturity wall stress detected (ORCL 5s10s {fmt_chg(inp.orcl_5s10s)}).")
        elif crwv_wall_squeeze:
            d4 = -1
            due_s = f"${crwv_xbrl.get('debt_due_12m_bn', 0):.1f}B"
            cash_s = f"${crwv_xbrl.get('cash_bn', 0):.1f}B"
            cov_s = f"{crwv_xbrl.get('cash_to_12m_wall', 0):.2f}x"
            desc4 = f"CRWV 12M debt wall {due_s} vs cash {cash_s} ({cov_s} XBRL coverage); cash curves sloped (ORCL 5s10s {fmt_chg(inp.orcl_5s10s)})"
            alerts.append(f"**AUDITED 12M DEBT WALL:** `CRWV` has {due_s} debt due in 12M vs {cash_s} unrestricted cash ({cov_s} cov).")
        elif deep_busted_cv:
            d4 = -1
            desc4 = f"CRWV conv deeply distressed ({inp.crwv_conv_px:.2f} < 65 credit floor)"
        elif (inp.orcl_5s10s is not None and inp.orcl_5s10s >= 25.0) and (inp.orcl_front_slope is None or inp.orcl_front_slope >= 40.0):
            d4 = 1
            desc4 = f"Steep curve, no near-term refi wall (ORCL 5s10s {fmt_chg(inp.orcl_5s10s)})"
        else:
            d4 = 0
            cv_note = f"; CRWV conv {inp.crwv_conv_px:.2f} (low-coupon — see floor)" if (inp.crwv_conv_px is not None and inp.crwv_conv_px < 85.0) else ""
            desc4 = f"Flat/normal curve (ORCL 5s10s {fmt_chg(inp.orcl_5s10s)}{cv_note})"
        components.append(("4. Curve & Refi Wall", d4, desc4))

    # 5. CDS-vs-Bond Excess Basis (-1..0)
    if inp.crwv_excess_basis is not None or inp.orcl_excess_basis is not None:
        active += 1
        if (inp.crwv_excess_basis is not None and inp.crwv_excess_basis >= 100.0) or (inp.orcl_excess_basis is not None and inp.orcl_excess_basis >= 50.0):
            d5 = -1
            desc5 = f"Heavy synthetic hedging demand (CRWV basis {fmt_chg(inp.crwv_excess_basis)}, ORCL {fmt_chg(inp.orcl_excess_basis)})"
        else:
            d5 = 0
            desc5 = f"Aligned CDS–bond basis (CRWV {fmt_chg(inp.crwv_excess_basis)}, ORCL {fmt_chg(inp.orcl_excess_basis)})"
        components.append(("5. CDS–Bond Excess Basis", d5, desc5))
    return active


def _score_spv_and_upstream_pillars(
    inp: CreditScorecardInputs,
    components: List[Tuple[str, int, str]],
    alerts: List[str],
) -> int:
    active = 0
    # 6. Private-Credit SPV & Equity Divergence (-2..0) — calendar-invariant via 52W DD + OBDC cash bond
    has_spv_eq = (
        (inp.owl_ytd is not None)
        or (inp.owl_dd_52w is not None)
        or inp.bizd_stressed
        or (inp.obdc_5y_bp is not None)
        or (inp.obdc_arcc_spread is not None)
        or (inp.crwv_eq_1m is not None and inp.crwv_bond_px is not None)
    )
    if has_spv_eq:
        active += 1
        d6 = 0
        notes6: List[str] = []
        owl_hit = (inp.owl_ytd is not None and inp.owl_ytd <= -20.0) or (inp.owl_dd_52w is not None and inp.owl_dd_52w <= -25.0)
        obdc_hit = (inp.obdc_5y_bp is not None and inp.obdc_5y_bp >= 210.0) or (inp.obdc_arcc_spread is not None and inp.obdc_arcc_spread >= 50.0)
        if owl_hit or inp.bizd_stressed or obdc_hit:
            d6 -= 1
            spv_bits: List[str] = []
            if inp.obdc_5y_bp is not None:
                spv_bits.append(f"OBDC {inp.obdc_5y_bp:.0f}bp")
            if inp.obdc_arcc_spread is not None:
                spv_bits.append(f"OBDC−ARCC {inp.obdc_arcc_spread:+.0f}bp")
            if inp.owl_dd_52w is not None:
                spv_bits.append(f"OWL 52W DD {inp.owl_dd_52w:+.1f}%")
            elif inp.owl_ytd is not None:
                spv_bits.append(f"OWL YTD {inp.owl_ytd:+.1f}%")
            elif inp.bizd_stressed:
                spv_bits.append("BIZD/BDC drawdown")
            notes6.append(f"Private-credit SPV stress ({', '.join(spv_bits)})")
            alerts.append("**PRIVATE-CREDIT SPV STRESS:** `OWL`/`OBDC`/`BIZD` signaling tighter non-bank AI DC funding capacity.")
        if inp.crwv_eq_1m is not None and inp.crwv_bond_px is not None and inp.crwv_eq_1m >= 15.0 and inp.crwv_bond_px < 85.0:
            d6 -= 1
            notes6.append(f"CRWV equity bounce ({inp.crwv_eq_1m:+.1f}% 1M) vs distressed bond ({inp.crwv_bond_px:.2f})")
            alerts.append(f"**CREDIT–EQUITY DIVERGENCE:** `CRWV` equity `{inp.crwv_eq_1m:+.1f}%` 1M while 5Y HoldCo bond stays at **{inp.crwv_bond_px:.2f}**.")
        if not notes6:
            notes6.append("SPV proxies & credit-equity pricing aligned")
        components.append(("6. SPV & Equity Divergence", d6, "; ".join(notes6)))

    # 7. Upstream Macro Rates & GPU Collateral (-2..+1) — strictly fresh (<= 7d) + honest has_drift check
    uctx = inp.upstream_context or {}
    fw = uctx.get("fedwatch") or {}
    gpu = uctx.get("gpu") or {}
    fw_fresh = not (fw.get("_meta") or {}).get("stale") and (fw.get("us10y") is not None or fw.get("real_10y") is not None)
    gpu_fresh = not (gpu.get("_meta") or {}).get("stale") and (gpu.get("settle_h100") is not None or gpu.get("settle_b200") is not None or gpu.get("settle_b300") is not None)
    gpu_has_drift = bool(gpu.get("has_drift", True))
    gpu_lts_impair = bool(gpu.get("list_to_settle_impairment"))
    if fw_fresh or gpu_fresh:
        active += 1
        d7 = 0
        notes7: List[str] = []
        if fw_fresh and fw.get("real_rate_squeeze"):
            d7 -= 1
            notes7.append(f"Real-rate squeeze (10Y {fw.get('us10y', 0):.2f}% / Real {fw.get('real_10y', 0):.2f}%)")
            alerts.append("**ALL-IN REFI SQUEEZE:** Elevated UST/real yields compounding AI credit spreads.")
        if gpu_fresh and ((gpu_has_drift and gpu.get("collateral_impairment")) or gpu_lts_impair):
            d7 -= 1
            if gpu_lts_impair:
                worst_lts = gpu.get("worst_list_to_settle_pct")
                lts_s = f"{worst_lts:+.1f}%" if worst_lts is not None else "<=-30%"
                notes7.append(f"GPU List→Settle discount {lts_s} (collateral impairment)")
                alerts.append(f"**GPU COLLATERAL IMPAIRMENT:** List→Settle discount hit {lts_s} (<= -30%).")
            else:
                notes7.append("GPU rental drift <= -8% (collateral impairment)")
                alerts.append("**GPU COLLATERAL IMPAIRMENT:** Clearing/index rental rate dropped >= 8% over ~30d.")
        if gpu_fresh and not gpu_has_drift:
            notes7.append("GPU drift N/A (<5d history — no bonus/penalty)")
        drift_vals_7 = (
            gpu.get("settle_h100_drift_pct"), gpu.get("settle_b200_drift_pct"), gpu.get("settle_b300_drift_pct"),
            gpu.get("index_h100_drift_pct"), gpu.get("index_b200_drift_pct"), gpu.get("index_b300_drift_pct"),
        )
        soft_gpu_drift = any(v is not None and v <= -5.0 for v in drift_vals_7)
        if d7 == 0:
            if (
                fw_fresh
                and gpu_fresh
                and gpu_has_drift
                and not soft_gpu_drift
                and not gpu_lts_impair
                and (fw.get("us10y") is None or fw["us10y"] < 4.50)
                and (fw.get("real_10y") is None or fw["real_10y"] < 2.25)
            ):
                d7 = 1
                notes7.append("Rates contained & GPU rental trend stable")
            elif not notes7:
                notes7.append("Available upstream macro/collateral backdrop benign")
        components.append(("7. Rates & GPU Collateral", d7, "; ".join(notes7)))
    return active


def _score_sec_debt_pillar(
    inp: CreditScorecardInputs,
    components: List[Tuple[str, int, str]],
    alerts: List[str],
) -> int:
    # 8. SEC EDGAR Debt / Issuance / Distress Radar (-1..0)
    # Distinguish Item 2.04 acceleration, 424B2/424B5 supply & IG ORCL 2.03 debt expansion from CRWV liquidity 1.01/2.03 extensions.
    if inp.sec_filings is None:
        return 0
    distress_or_supply = [
        f for f in inp.sec_filings
        if f.get("is_distress")
        or f.get("form") in ("424B2", "424B5")
        or (f.get("ticker") == "ORCL" and f.get("is_supply_or_distress"))
    ]
    liq_extensions = [
        f for f in inp.sec_filings
        if f not in distress_or_supply and f.get("is_supply_or_distress")
    ]
    if distress_or_supply:
        d8 = -1
        top_f = distress_or_supply[0]
        desc8 = f"{len(distress_or_supply)} active 30d distress/supply filing(s) (latest: {top_f['ticker']} {top_f['form']} on {top_f['date']})"
        alerts.append(f"**SEC DEBT/SUPPLY RADAR:** `{top_f['ticker']}` filed `{top_f['form']}` ({top_f['signal']}) on {top_f['date']}.")
    elif liq_extensions:
        d8 = 0
        top_l = liq_extensions[0]
        desc8 = f"Runway/financing watch ({len(liq_extensions)} non-default {top_l['ticker']} {top_l['form']} on {top_l['date']} — neutral, verify covenants)"
    else:
        d8 = 0
        desc8 = "No active 8-K 2.04 distress or 424B2/424B5 debt takedowns (30d)"
    components.append(("8. SEC Debt & Supply Radar", d8, desc8))
    return 1


def _resolve_credit_directive(
    inp: CreditScorecardInputs,
    active: int,
    components: List[Tuple[str, int, str]],
) -> Tuple[int, str, str]:
    # Tiered AI DC & Power transmission classification
    infra_stress = (inp.power_ipp_avg_bp is not None and inp.power_ipp_avg_bp >= 175.0) or (
        inp.dc_reit_avg_bp is not None and inp.dc_reit_avg_bp >= 165.0
    )
    if inp.regime == "HYPERSCALER CONTAGION" or (inp.hyp_5y_bp is not None and inp.hyp_5y_bp >= 85.0):
        transmission_stage = "SYSTEMIC HYPERSCALER CONTAGION"
    elif infra_stress:
        transmission_stage = "INFRASTRUCTURE CONTAGION WATCH"
    else:
        transmission_stage = "CONTAINED TO NEOCLOUD / SPV"

    score = max(-10, min(5, sum(c[1] for c in components)))
    if inp.regime in ("DATA UNAVAILABLE", "PARTIAL DATA / VERIFY CDS") or active < 2:
        directive = "HOLD / VERIFY CREDIT FEEDS"
    elif score <= -6 or inp.regime in ("HYPERSCALER CONTAGION", "ACUTE STRESS"):
        directive = "DEFENSIVE / CUT LEVERAGED AI BETA"
    elif score <= -3:
        directive = "CAUTIOUS / NO NEW NEOCLOUD ADDS"
    elif score <= 0:
        directive = "SELECTIVE / HEDGE SPV & DURATION"
    elif score <= 2:
        directive = "CONSTRUCTIVE / QUALITY AI INFRA ONLY"
    else:
        directive = "RISK-ON / FUNDING NORMALIZING"
    return score, directive, transmission_stage


def evaluate_credit_scorecard(
    *,
    regime: str,
    orcl_bp: Optional[float] = None,
    crwv_bp: Optional[float] = None,
    hyp_5y_bp: Optional[float] = None,
    orcl_ford_prem: Optional[float] = None,
    orcl_bbb_prem: Optional[float] = None,
    orcl_5s10s: Optional[float] = None,
    orcl_front_slope: Optional[float] = None,
    crwv_front_slope: Optional[float] = None,
    crwv_conv_px: Optional[float] = None,
    crwv_excess_basis: Optional[float] = None,
    orcl_excess_basis: Optional[float] = None,
    crwv_eq_1m: Optional[float] = None,
    crwv_bond_px: Optional[float] = None,
    owl_ytd: Optional[float] = None,
    owl_dd_52w: Optional[float] = None,
    bizd_stressed: bool = False,
    obdc_5y_bp: Optional[float] = None,
    obdc_arcc_spread: Optional[float] = None,
    power_ipp_avg_bp: Optional[float] = None,
    dc_reit_avg_bp: Optional[float] = None,
    xbrl_fundamentals: Optional[Dict[str, Dict[str, Any]]] = None,
    tauric_oas_stale: bool = False,
    upstream_context: Optional[Dict[str, Any]] = None,
    sec_filings: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Pure, zero-I/O bounded 8-signal AI Credit Stress Scorecard (-10..+5) & PM Sizing Directive.

    Normative spec: docs/specs/ai-credit/regime-scorecard.md (INV-AC-SCORE-1).
    """
    inp = CreditScorecardInputs(
        regime=regime,
        orcl_bp=orcl_bp,
        crwv_bp=crwv_bp,
        hyp_5y_bp=hyp_5y_bp,
        orcl_ford_prem=orcl_ford_prem,
        orcl_bbb_prem=orcl_bbb_prem,
        orcl_5s10s=orcl_5s10s,
        orcl_front_slope=orcl_front_slope,
        crwv_front_slope=crwv_front_slope,
        crwv_conv_px=crwv_conv_px,
        crwv_excess_basis=crwv_excess_basis,
        orcl_excess_basis=orcl_excess_basis,
        crwv_eq_1m=crwv_eq_1m,
        crwv_bond_px=crwv_bond_px,
        owl_ytd=owl_ytd,
        owl_dd_52w=owl_dd_52w,
        bizd_stressed=bizd_stressed,
        obdc_5y_bp=obdc_5y_bp,
        obdc_arcc_spread=obdc_arcc_spread,
        power_ipp_avg_bp=power_ipp_avg_bp,
        dc_reit_avg_bp=dc_reit_avg_bp,
        xbrl_fundamentals=xbrl_fundamentals,
        tauric_oas_stale=tauric_oas_stale,
        upstream_context=upstream_context,
        sec_filings=sec_filings,
    )
    components: List[Tuple[str, int, str]] = []
    alerts: List[str] = []
    active = (
        _score_cds_and_contagion_pillars(inp, components, alerts)
        + _score_curve_and_basis_pillars(inp, components, alerts)
        + _score_spv_and_upstream_pillars(inp, components, alerts)
        + _score_sec_debt_pillar(inp, components, alerts)
    )
    score, directive, transmission_stage = _resolve_credit_directive(inp, active, components)
    return {
        "score": score,
        "active_signals": active,
        "max_signals": 8,
        "directive": directive,
        "transmission_stage": transmission_stage,
        "components": components,
        "alerts": alerts,
    }


def _classify_fetch_error(exc: Exception) -> Tuple[str, bool]:
    """Return (reason, retryable) for an HTTP/network/parse exception."""
    return _common_classify_fetch_error(exc, style="compact")


def _parse_tauric_http_error(exc: Exception) -> Tuple[str, bool]:
    """Extract Tauric error code + retryability from an HTTP error response."""
    return _common_parse_tauric_http_error(exc, style="compact")


def tauric_http_get(
    path: str,
    api_key: str,
    *,
    timeout: int = 12,
    max_bytes: int = TAURIC_MAX_BYTES,
) -> bytes:
    """Perform an authenticated GET against the Tauric API with bounded payload size."""
    return _common_tauric_http_get(
        path,
        api_key,
        timeout=timeout,
        max_bytes=max_bytes,
        user_agent=USER_AGENT,
    )


def parse_tauric_credit_spreads(payload: Any) -> Dict[str, Any]:
    """Validate and normalize Tauric /v1/markets/credit/spreads (AAA-CCC OAS in bps)."""
    ladder, series_keys = tauric_credit_ladder(
        payload,
        allowed_ratings=CREDIT_OAS_RATINGS,
        decimals=1,
    )
    spreads = compute_ladder_spreads(ladder, decimals=1)
    return {
        "tiers_bp": dict(ladder.tiers_bp),
        "series_keys": series_keys,
        "date": ladder.as_of,
        "ccc_bb_bp": spreads.ccc_bb_bp,
        "hy_ig_bp": spreads.hy_ig_bp,
    }


def fetch_tauric_credit_spreads(
    api_key: str,
    *,
    ref_date: Optional[dt.date] = None,
    feed_states: Optional[Dict[str, Dict[str, Any]]] = None,
    fetch_history: bool = True,
    existing_history: Optional[Dict[str, Dict[str, str]]] = None,
) -> Optional[Dict[str, Any]]:
    """Fetch broad US corporate OAS rating ladder (AAA-CCC) & backfill-only 35d observation history from Tauric API."""
    if not api_key:
        if feed_states is not None:
            feed_states["tauric_credit_oas"] = make_feed_state(
                "Tauric (`Corporate OAS Ladder`)",
                "unavailable",
                reason="not_configured (TAURIC_API_KEY unset)",
                retryable=False,
            )
        return None
    try:
        parsed = _common_fetch_tauric_credit_ladder(
            api_key,
            parse_fn=parse_tauric_credit_spreads,
            fetch_history=fetch_history,
            existing_history=existing_history,
            history_limit=35,
            history_cols=_TAURIC_OAS_HISTORY_COLS,
            obs_timeout=10,
            tauric_get=tauric_http_get,
            on_obs_error=lambda lbl, slug, exc: print(
                f"[warn] Tauric OAS history fetch failed for {lbl} ({slug}): {exc}",
                file=sys.stderr,
            ),
        )
        age = _csv_row_age_days(parsed.get("date", ""), ref_date)
        stale = bool(age is not None and age > TAURIC_OAS_MAX_AGE_DAYS)
        parsed["age_days"] = age
        parsed["stale"] = stale

        history_bp: Dict[str, Dict[str, float]] = parsed.setdefault("history_bp", {})
        parsed.setdefault("chg_1w_bp", {})
        parsed.setdefault("chg_1m_bp", {})
        csv_covered = bool(parsed.pop("csv_covered", False))

        if feed_states is not None:
            tiers = parsed["tiers_bp"]
            bbb = tiers.get("BBB")
            b_oas = tiers.get("B")
            ccc = tiers.get("CCC")
            bits = []
            if bbb is not None:
                bits.append(f"BBB {bbb:.0f}bp")
            if b_oas is not None:
                bits.append(f"B {b_oas:.0f}bp")
            if ccc is not None:
                bits.append(f"CCC {ccc:.0f}bp")
            if history_bp:
                bits.append(f"{len(history_bp)} hist")
            elif csv_covered:
                bits.append("csv hist")
            feed_states["tauric_credit_oas"] = make_feed_state(
                "Tauric (`Corporate OAS Ladder`)",
                "degraded" if stale else "ok",
                as_of=parsed.get("date") or "live",
                reason=f"stale >{TAURIC_OAS_MAX_AGE_DAYS}d ({age}d)" if stale else "",
                retryable=False,
                detail=" / ".join(bits) if bits else f"{len(tiers)} tiers",
            )
        return parsed
    except (httpx.HTTPStatusError, urllib.error.HTTPError) as exc:
        reason, retryable = _parse_tauric_http_error(exc)
        print(f"[warn] Tauric credit spreads unavailable: {reason}", file=sys.stderr)
        if feed_states is not None:
            feed_states["tauric_credit_oas"] = make_feed_state(
                "Tauric (`Corporate OAS Ladder`)",
                "unavailable",
                reason=reason,
                retryable=retryable,
            )
        return None
    except Exception as exc:
        reason, retryable = _classify_fetch_error(exc)
        print(f"[warn] Tauric credit spreads unavailable: {exc}", file=sys.stderr)
        if feed_states is not None:
            feed_states["tauric_credit_oas"] = make_feed_state(
                "Tauric (`Corporate OAS Ladder`)",
                "unavailable",
                reason=reason,
                retryable=retryable,
            )
        return None


def fetch_tauric_move(
    api_key: str,
    *,
    ref_date: Optional[dt.date] = None,
) -> Optional[Dict[str, Any]]:
    """Optional ICE BofA MOVE Treasury volatility index lookup via Tauric API."""
    if not api_key:
        return None
    try:
        raw = tauric_http_get("/v1/series/us.volatility_index.move/history?interval=1d&limit=60", api_key, timeout=10)
        summary = summarize_move(tauric_move_observations(json.loads(raw.decode("utf-8"))))
        lat_d = summary.date[:10]
        age = _csv_row_age_days(lat_d, ref_date)
        return {
            "date": lat_d,
            "move": summary.spot,
            "chg_1w": summary.chg_1w_calendar,
            "stale": bool(age is not None and age > TAURIC_OAS_MAX_AGE_DAYS),
        }
    except Exception as exc:
        print(f"[warn] Tauric MOVE fetch unavailable: {exc}", file=sys.stderr)
        return None


def parse_tauric_credit_thesis(payload: Any) -> Dict[str, Any]:
    """Validate and normalize Tauric /v1/securities/{symbol}/thesis for credit-risk context."""
    if not isinstance(payload, dict):
        raise ValueError("Tauric thesis payload not a dict")
    content = payload.get("content")
    if not isinstance(content, dict):
        raise ValueError("Tauric thesis payload missing content object")
    narrative = _clean_text(content.get("narrative"))

    def _extract_list(key: str) -> List[str]:
        raw = content.get(key)
        if not isinstance(raw, list):
            return []
        out: List[str] = []
        for item in raw:
            if isinstance(item, dict):
                txt = _clean_text(item.get("text") or item.get("summary") or item.get("title"))
            else:
                txt = _clean_text(item)
            if txt:
                out.append(txt)
        return out

    risks = _extract_list("risks")
    catalysts = _extract_list("catalysts")
    drivers = _extract_list("drivers")
    if not narrative and not risks and not catalysts and not drivers:
        raise ValueError("Tauric thesis content empty")
    return {
        "narrative": narrative,
        "risks": risks,
        "catalysts": catalysts,
        "drivers": drivers,
        "generated_at": _clean_text(payload.get("generated_at")),
    }


def fetch_tauric_credit_thesis(
    ticker: str,
    api_key: str,
    *,
    ref_date: Optional[dt.date] = None,
    feed_states: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Optional[Dict[str, Any]]:
    """Fetch issuer thesis & key financing risks for CRWV or ORCL from Tauric API with >30d staleness guard."""
    sym_upper = ticker.strip().upper()
    state_key = f"tauric_thesis_{sym_upper.lower()}"
    source_label = f"Tauric (`{sym_upper} Thesis`)"
    if not api_key:
        if feed_states is not None:
            feed_states[state_key] = make_feed_state(
                source_label,
                "unavailable",
                reason="not_configured (TAURIC_API_KEY unset)",
                retryable=False,
            )
        return None
    sym = urllib.parse.quote(sym_upper)
    try:
        payload = json.loads(tauric_http_get(f"/v1/securities/{sym}/thesis", api_key).decode("utf-8"))
        parsed = parse_tauric_credit_thesis(payload)
        as_of = parsed.get("generated_at", "")[:10]
        age = _csv_row_age_days(as_of, ref_date)
        stale = bool(age is not None and age > TAURIC_THESIS_MAX_AGE_DAYS)
        parsed["age_days"] = age
        parsed["stale"] = stale
        if feed_states is not None:
            feed_states[state_key] = make_feed_state(
                source_label,
                "degraded" if stale else "ok",
                as_of=as_of or "live",
                reason=f"stale >{TAURIC_THESIS_MAX_AGE_DAYS}d ({age}d)" if stale else "",
                retryable=False,
                detail=f"{len(parsed['risks'])} risks / {len(parsed['catalysts'])} catalysts",
            )
        return parsed
    except (httpx.HTTPStatusError, urllib.error.HTTPError) as exc:
        reason, retryable = _parse_tauric_http_error(exc)
        print(f"[warn] Tauric thesis unavailable for {sym_upper}: {reason}", file=sys.stderr)
        if feed_states is not None:
            feed_states[state_key] = make_feed_state(
                source_label,
                "unavailable",
                reason=reason,
                retryable=retryable,
            )
        return None
    except Exception as exc:
        reason, retryable = _classify_fetch_error(exc)
        print(f"[warn] Tauric thesis unavailable for {sym_upper}: {exc}", file=sys.stderr)
        if feed_states is not None:
            feed_states[state_key] = make_feed_state(
                source_label,
                "unavailable",
                reason=reason,
                retryable=retryable,
            )
        return None


def _build_ai_credit_feed_states(
    series_map: Dict[str, Dict],
    bond_data: Optional[Dict],
    market_proxies: Dict[str, Dict[str, str]],
    news: List[Dict[str, str]],
    tauric_credit: Optional[Dict[str, Any]],
    tauric_theses: Dict[str, Dict[str, Any]],
    explicit: Optional[Dict[str, Dict[str, Any]]] = None,
    *,
    config: Optional[AiCreditConfig] = None,
    upstream_context: Optional[Dict[str, Any]] = None,
    sec_filings: Optional[List[Dict[str, Any]]] = None,
    xbrl_fundamentals: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Dict[str, Any]]:
    """Merge explicit feed provenance records with baseline derived states for all 12 AI Credit feeds."""
    t_key = config.tauric_api_key if config is not None else os.getenv("TAURIC_API_KEY", TAURIC_API_KEY).strip()
    states: Dict[str, Dict[str, Any]] = {}
    live_cds = [t for t, ds in series_map.items() if ds and ds.get("latest") and ds["latest"].get("spread_bp") is not None]
    core_live = [t for t in live_cds if t in CDS_ISSUERS]
    cds_as_of = max((series_map[t]["latest"].get("date", "") for t in live_cds), default="")
    if len(core_live) >= len(CDS_ISSUERS):
        states["gloom_cds"] = make_feed_state(
            "Gloom Data (`5Y CDS`)",
            "ok",
            as_of=cds_as_of or "live",
            detail=f"{len(core_live)}/{len(CDS_ISSUERS)} core, {len(live_cds)}/{len(ALL_CDS_ISSUERS)} total",
        )
    elif live_cds:
        states["gloom_cds"] = make_feed_state(
            "Gloom Data (`5Y CDS`)",
            "degraded",
            as_of=cds_as_of or "live",
            reason="partial_issuer_coverage",
            retryable=True,
            detail=f"{len(core_live)}/{len(CDS_ISSUERS)} core, {len(live_cds)}/{len(ALL_CDS_ISSUERS)} total",
        )
    else:
        states["gloom_cds"] = make_feed_state(
            "Gloom Data (`5Y CDS`)",
            "unavailable",
            reason="no_cds_prints",
            retryable=True,
        )

    b5_live = (
        [t for t, b in bond_data.get("bonds_5y", {}).items() if b and b.get("latest")]
        if bond_data
        else []
    )
    eco_live = (
        [t for t, b in bond_data.get("bonds_ecosystem", {}).items() if b and b.get("latest")]
        if bond_data
        else []
    )
    trace_detail = f"{len(b5_live)}/6 5Y benchmarks" if b5_live else ""
    if eco_live:
        trace_detail += f" + {len(eco_live)}/{len(BENCHMARK_BONDS_ECOSYSTEM)} ecosystem"
    states["finra_trace"] = make_feed_state(
        "FINRA TRACE (`Cash Bonds`)",
        "ok" if b5_live else "unavailable",
        as_of=(bond_data.get("latest_date") or "live") if (bond_data and b5_live) else "",
        reason="" if b5_live else "no_trace_bond_prints",
        retryable=not bool(b5_live),
        detail=trace_detail,
    )
    ust_dt = (bond_data.get("ust_latest_date") or "") if bond_data else ""
    states["ust_curve"] = make_feed_state(
        "U.S. Treasury (`Par Curve`)",
        "ok" if ust_dt else "unavailable",
        as_of=ust_dt,
        reason="" if ust_dt else "no_treasury_curve",
        retryable=not bool(ust_dt),
        detail="interpolated G-spreads" if ust_dt else "",
    )
    states["finviz_proxies"] = make_feed_state(
        "Finviz (`Credit-Equity Tape`)",
        "ok" if market_proxies else "unavailable",
        as_of="live" if market_proxies else "",
        reason="" if market_proxies else "unavailable",
        retryable=not bool(market_proxies),
        detail=f"{len(market_proxies)} tickers" if market_proxies else "",
    )
    if sec_filings is not None:
        states["sec_edgar_debt"] = make_feed_state(
            "SEC EDGAR (`ORCL / CRWV Debt`)",
            "ok",
            as_of=sec_filings[0].get("date", "") if sec_filings else "30d window",
            detail=f"{len(sec_filings)} filings (30d)" if sec_filings else "0 debt filings (30d)",
        )
    if xbrl_fundamentals is not None:
        x_as_of = max((v.get("period_end", "") for v in xbrl_fundamentals.values()), default="")
        states["sec_xbrl_fundamentals"] = make_feed_state(
            "SEC XBRL (`ORCL / CRWV Balance Sheet`)",
            "ok" if len(xbrl_fundamentals) == len(SEC_DEBT_ISSUERS) else ("degraded" if xbrl_fundamentals else "unavailable"),
            as_of=x_as_of,
            reason="" if xbrl_fundamentals else "unavailable",
            detail=f"{len(xbrl_fundamentals)}/{len(SEC_DEBT_ISSUERS)} issuers",
        )

    uctx = upstream_context or {}
    for csv_key, feed_key, label in (
        ("fedwatch", "fedwatch_csv", "Local CSV (`fedwatch-history.csv`)"),
        ("gpu", "gpu_rent_csv", "Local CSV (`gpu-rent-history.csv`)"),
    ):
        snap = uctx.get(csv_key) or {}
        meta = snap.get("_meta") or {}
        if meta.get("stale"):
            states[feed_key] = make_feed_state(
                label,
                "degraded",
                as_of=meta.get("date", ""),
                reason=f"stale >{CROSS_CONTEXT_MAX_AGE_DAYS}d ({meta.get('age_days', '?')}d)",
                retryable=False,
            )
        elif any(k != "_meta" and v is not None and v != "" for k, v in snap.items()):
            states[feed_key] = make_feed_state(
                label,
                "ok",
                as_of=snap.get("date") or meta.get("date", "") or "live",
                detail="fresh",
            )
        elif csv_key in uctx:
            states[feed_key] = make_feed_state(
                label,
                "unavailable",
                reason=meta.get("error") or "missing",
                retryable=False,
            )

    if tauric_credit:
        tiers = tauric_credit.get("tiers_bp") or {}
        states["tauric_credit_oas"] = make_feed_state(
            "Tauric (`Corporate OAS Ladder`)",
            "degraded" if tauric_credit.get("stale") else "ok",
            as_of=tauric_credit.get("date") or "live",
            reason=f"stale >{TAURIC_OAS_MAX_AGE_DAYS}d" if tauric_credit.get("stale") else "",
            detail=f"{len(tiers)} rating tiers (AAA-CCC)",
        )
    else:
        states["tauric_credit_oas"] = make_feed_state(
            "Tauric (`Corporate OAS Ladder`)",
            "unavailable",
            reason="not_configured (TAURIC_API_KEY unset)" if not t_key else "unavailable",
            retryable=bool(t_key),
        )
    for tkr in TAURIC_CREDIT_THESIS_TICKERS:
        key = f"tauric_thesis_{tkr.lower()}"
        th = tauric_theses.get(tkr)
        if th:
            states[key] = make_feed_state(
                f"Tauric (`{tkr} Thesis`)",
                "degraded" if th.get("stale") else "ok",
                as_of=th.get("generated_at", "")[:10] or "live",
                reason=f"stale >{TAURIC_THESIS_MAX_AGE_DAYS}d" if th.get("stale") else "",
                detail=f"{len(th.get('risks') or [])} risks / {len(th.get('catalysts') or [])} catalysts",
            )
        else:
            states[key] = make_feed_state(
                f"Tauric (`{tkr} Thesis`)",
                "unavailable",
                reason="not_configured (TAURIC_API_KEY unset)" if not t_key else "unavailable",
                retryable=bool(t_key),
            )
    states["news_rss"] = make_feed_state(
        "Google News (`Credit RSS`)",
        "ok" if news else "degraded",
        as_of="<=30d window",
        reason="" if news else "no_matching_headlines",
        retryable=False,
        detail=f"{len(news)} headlines" if news else "0 headlines",
    )
    if explicit:
        states.update(explicit)
    return states


def _credit_directive_rank(directive: str) -> Optional[int]:
    """Map AI credit PM directive strings to ordinal risk-on ranks for hysteresis confirmation."""
    d = (directive or "").upper()
    if "HOLD / VERIFY" in d:
        return None
    if "DEFENSIVE / CUT" in d:
        return 0
    if "CAUTIOUS" in d:
        return 1
    if "SELECTIVE" in d:
        return 2
    if "CONSTRUCTIVE" in d:
        return 3
    if "RISK-ON" in d:
        return 4
    return None


_AI_CREDIT_HYSTERESIS_POLICY = HysteresisPolicy(
    directive_col="desk_directive",
    score_col="credit_stress_score",
    band_cutoffs={4: 3.0, 3: 1.0, 2: -2.0, 1: -5.0},
    date_cols=("date",),
    confirm_sessions=2,
    freeze_suffix=" (no net-new AI credit/neocloud adds until confirmed)",
    unavailable_note="`FAST DE-RISK (T+0)` (credit feeds incomplete — hold prior cap, freeze adds)",
)


def _make_render_deps() -> AiCreditRenderDeps:
    """Bind monitor domain helpers, constants, and Coverage Boundary for rendering."""
    return AiCreditRenderDeps(
        implied_5y_default_prob=implied_5y_default_prob,
        convertible_straight_bond_floor=convertible_straight_bond_floor,
        bond_effective_spread=bond_effective_spread,
        lookup_cds_for_date_strict=_lookup_cds_for_date_strict,
        evaluate_credit_equity_divergence=evaluate_credit_equity_divergence,
        compute_cds_series_metrics=compute_cds_series_metrics,
        build_coverage_boundary=build_coverage_boundary,
        benchmark_bonds_10y=BENCHMARK_BONDS_10Y,
        credit_equity_stocks=CREDIT_EQUITY_STOCKS,
        credit_market_etfs=CREDIT_MARKET_ETFS,
        cross_context_max_age_days=CROSS_CONTEXT_MAX_AGE_DAYS,
        tauric_credit_thesis_tickers=TAURIC_CREDIT_THESIS_TICKERS,
        feed_provenance_order=FEED_PROVENANCE_ORDER,
        gloom_urls=GLOOM_URLS,
    )


def build_markdown(
    series_map: Dict[str, Dict],
    peers: List[Dict],
    bond_data: Optional[Dict],
    news: List[Dict[str, str]],
    chart_url: str,
    market_proxies: Optional[Dict[str, Dict[str, str]]] = None,
    *,
    now_utc: Optional[dt.datetime] = None,
    config: Optional[AiCreditConfig] = None,
    history_rows: Optional[List[Dict[str, str]]] = None,
    upstream_context: Optional[Dict[str, Any]] = None,
    sec_filings: Optional[List[Dict[str, Any]]] = None,
    xbrl_fundamentals: Optional[Dict[str, Dict[str, Any]]] = None,
    rates_vol: Optional[Dict[str, Any]] = None,
    tauric_credit: Optional[Dict[str, Any]] = None,
    tauric_theses: Optional[Dict[str, Dict[str, Any]]] = None,
    feed_states: Optional[Dict[str, Dict[str, Any]]] = None,
    summary_out: Optional[Dict[str, Any]] = None,
) -> str:
    now_utc = now_utc or dt.datetime.now(dt.timezone.utc)
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=dt.timezone.utc)
    now_hkt = now_utc.astimezone(HKT)
    ref_date = us_market_date(now_utc)
    market_proxies = market_proxies or {}
    tauric_theses = tauric_theses or {}

    tracked = ("ORCL", "CRWV", "META", "GOOG", "AMZN", "MSFT", "F", "SFTBY", "NVDA", "AVGO")
    cds_by_tkr = {t: (series_map.get(t) or _empty_cds_entry(t)) for t in tracked}
    orcl_data, crwv_data, ford_data = cds_by_tkr["ORCL"], cds_by_tkr["CRWV"], cds_by_tkr["F"]

    # Live 5Y UST discount rate for ISDA 500c HY upfront points (FedWatch CSV or UST par curve)
    uctx = upstream_context or {}
    fw_snap = uctx.get("fedwatch") or {}
    live_ust_5y_pct: Optional[float] = None
    if bond_data and bond_data.get("ust_latest_5y_pct") is not None:
        live_ust_5y_pct = float(bond_data["ust_latest_5y_pct"])
    elif not (fw_snap.get("_meta") or {}).get("stale") and fw_snap.get("us5y") is not None:
        live_ust_5y_pct = float(fw_snap["us5y"])
    disc_rate = (live_ust_5y_pct / 100.0) if (live_ust_5y_pct is not None and live_ust_5y_pct > 0) else 0.045

    hist_by_col: Dict[str, Dict[str, float]] = {}
    if history_rows:
        for col in (
            "orcl_5y_bp", "crwv_5y_bp", "ford_5y_bp", "sftby_5y_bp", "nvda_5y_bp",
            "avgo_5y_bp", "meta_5y_bp", "goog_5y_bp", "amzn_5y_bp", "msft_5y_bp",
            "tauric_aa_oas_bp", "tauric_bbb_oas_bp", "tauric_b_oas_bp", "tauric_ccc_oas_bp",
        ):
            col_map: Dict[str, float] = {}
            for r in history_rows:
                d_s = (r.get("date") or "").strip()[:10]
                v = parse_float(r.get(col))
                if d_s and v is not None:
                    col_map[d_s] = v
            hist_by_col[col] = col_map

    peer_by_tkr = {p["ticker"]: p for p in peers}
    o_met = compute_cds_series_metrics(
        orcl_data, history_series=hist_by_col.get("orcl_5y_bp"), peer_fallback=peer_by_tkr.get("ORCL", {}), ref_date=ref_date, disc_rate=disc_rate
    )
    c_met = compute_cds_series_metrics(
        crwv_data, history_series=hist_by_col.get("crwv_5y_bp"), peer_fallback=peer_by_tkr.get("CRWV", {}), ref_date=ref_date, disc_rate=disc_rate
    )
    f_met = compute_cds_series_metrics(
        ford_data, history_series=hist_by_col.get("ford_5y_bp"), peer_fallback=peer_by_tkr.get("F", {}), ref_date=ref_date, disc_rate=disc_rate
    )
    o_latest, c_latest, f_latest = orcl_data.get("latest") or {}, crwv_data.get("latest") or {}, ford_data.get("latest") or {}
    o_bp, c_bp, f_bp = o_latest.get("spread_bp"), c_latest.get("spread_bp"), f_latest.get("spread_bp")

    hyp5_bp = bond_data["hyp_5y_latest"]["g_spread_bp"] if (bond_data and bond_data.get("hyp_5y_latest")) else None
    bonds_eco = (bond_data.get("bonds_ecosystem") or {}) if bond_data else {}
    orcl_5y_entry = bond_data.get("bonds_5y", {}).get("ORCL") if bond_data else None
    orcl_10y_entry = bond_data.get("bonds_10y", {}).get("ORCL") if bond_data else None
    crwv_5y_entry = bond_data.get("bonds_5y", {}).get("CRWV") if bond_data else None
    orcl_front_entry = bond_data.get("bonds_front", {}).get("ORCL") if bond_data else None
    crwv_front_entry = bond_data.get("bonds_front", {}).get("CRWV") if bond_data else None
    crwv_cv_entry = bond_data.get("bonds_convert", {}).get("CRWV_CV") if bond_data else None

    orcl_5y_eff = bond_effective_spread(orcl_5y_entry)
    orcl_10y_eff = bond_effective_spread(orcl_10y_entry)
    crwv_5y_eff = bond_effective_spread(crwv_5y_entry)
    orcl_front_eff = bond_effective_spread(orcl_front_entry)
    crwv_front_eff = bond_effective_spread(crwv_front_entry)
    orcl_5s10s = (orcl_10y_eff - orcl_5y_eff) if (orcl_10y_eff is not None and orcl_5y_eff is not None) else None
    orcl_front_slope = (orcl_5y_eff - orcl_front_eff) if (orcl_5y_eff is not None and orcl_front_eff is not None) else None
    crwv_front_slope = (crwv_5y_eff - crwv_front_eff) if (crwv_5y_eff is not None and crwv_front_eff is not None) else None
    crwv_conv_px = crwv_cv_entry["latest"].get("price") if (crwv_cv_entry and crwv_cv_entry.get("latest")) else None
    crwv_bond_px = crwv_5y_entry["latest"].get("price") if (crwv_5y_entry and crwv_5y_entry.get("latest")) else None

    def _eco_eff(tk: str) -> Optional[float]:
        ent = bonds_eco.get(tk)
        return None if (not ent or ent.get("stale_bond")) else bond_effective_spread(ent)

    power_vals = [v for t in ("CEG", "VST", "TLN") if (v := _eco_eff(t)) is not None]
    power_ipp_avg_bp = (sum(power_vals) / len(power_vals)) if power_vals else None
    reit_vals = [v for t in ("EQIX", "DLR") if (v := _eco_eff(t)) is not None]
    dc_reit_avg_bp = (sum(reit_vals) / len(reit_vals)) if reit_vals else None
    gev_5y_bp, obdc_5y_bp, arcc_5y_bp = _eco_eff("GEV"), _eco_eff("OBDC"), _eco_eff("ARCC")
    obdc_arcc_spread = (obdc_5y_bp - arcc_5y_bp) if (obdc_5y_bp is not None and arcc_5y_bp is not None) else None

    # Pre-compute strict date-aligned, MATCHED-INTERSECTION basis (only hyperscalers with both bond & CDS)
    hyp_basis: Optional[float] = None
    hyp_basis_n = 0
    max_basis_lag = 0
    if bond_data and bond_data.get("hyp_5y_latest"):
        hyp_dt = bond_data["hyp_5y_latest"]["date"]
        bonds_5y_map = bond_data.get("bonds_5y") or {}
        matched_pairs: List[Tuple[float, float]] = []
        for t in HYPERSCALER_TICKERS:
            b_ent = bonds_5y_map.get(t)
            if not b_ent or b_ent.get("stale_bond"):
                continue
            b_rec = (b_ent.get("daily") or {}).get(hyp_dt)
            b_sp = b_rec.get("effective_g_spread_bp", b_rec.get("g_spread_bp")) if b_rec else (
                bond_effective_spread(b_ent) if (b_ent.get("latest") and b_ent["latest"].get("date") == hyp_dt) else None
            )
            if b_sp is None:
                continue
            sp_v, _cd, lag = _lookup_cds_for_date_strict(series_map, t, hyp_dt, max_lag_days=2)
            if sp_v is not None:
                matched_pairs.append((sp_v, float(b_sp)))
                if lag is not None:
                    max_basis_lag = max(max_basis_lag, lag)
        if len(matched_pairs) >= 2:
            hyp_basis_n = len(matched_pairs)
            hyp_basis = (sum(p[0] for p in matched_pairs) / hyp_basis_n) - (sum(p[1] for p in matched_pairs) / hyp_basis_n)

    def _calc_excess_basis(tkr: str, entry: Optional[Dict[str, Any]]) -> Tuple[Optional[float], Optional[int]]:
        if not entry or not entry.get("latest"):
            return None, None
        eff = bond_effective_spread(entry)
        cds_v, _cd, lag = _lookup_cds_for_date_strict(series_map, tkr, entry["latest"]["date"], max_lag_days=2)
        if cds_v is None or eff is None:
            return None, lag
        raw_b = cds_v - eff
        return (raw_b - hyp_basis) if hyp_basis is not None else raw_b, lag

    crwv_excess_basis, _ = _calc_excess_basis("CRWV", crwv_5y_entry)
    orcl_excess_basis, _ = _calc_excess_basis("ORCL", orcl_5y_entry)

    regime, regime_note = classify_regime(
        o_bp, c_bp, orcl_1w=o_met.get("chg_1w"), crwv_1w=c_met.get("chg_1w"),
        hyp_5y_bp=hyp5_bp, orcl_5s10s=orcl_5s10s,
    )
    excess_orcl_ford = (o_bp - f_bp) if (o_bp is not None and f_bp is not None) else None
    crwv_orcl_prem = (c_bp - o_bp) if (c_bp is not None and o_bp is not None) else None
    oas_stale = bool(tauric_credit and tauric_credit.get("stale"))
    bbb_oas = (tauric_credit.get("tiers_bp") or {}).get("BBB") if tauric_credit else None
    orcl_bbb_prem = (o_bp - bbb_oas) if (o_bp is not None and bbb_oas is not None) else None

    owl_m, bizd_m, crwv_m = market_proxies.get("OWL") or {}, market_proxies.get("BIZD") or {}, market_proxies.get("CRWV") or {}
    igv_m, obdc_m = market_proxies.get("IGV") or {}, market_proxies.get("OBDC") or {}
    bizd_sma200, bizd_ytd, bizd_dd_52w = parse_float(bizd_m.get("sma200")), parse_float(bizd_m.get("perfYtd")), parse_float(bizd_m.get("high52w"))
    bizd_stressed = bool(
        (bizd_sma200 is not None and bizd_sma200 <= -3.0)
        or (bizd_ytd is not None and bizd_ytd <= -10.0)
        or (bizd_dd_52w is not None and bizd_dd_52w <= -15.0)
    )
    sw_credit_spillover = evaluate_software_private_credit_spillover(
        parse_float(igv_m.get("perf4w")),
        parse_float(bizd_m.get("perf4w")),
        parse_float(owl_m.get("perf4w")),
        parse_float(obdc_m.get("perf4w")),
        igv_sma200=parse_float(igv_m.get("sma200")),
        bizd_sma200=bizd_sma200,
        obdc_arcc_spread_bp=obdc_arcc_spread,
    )
    scorecard = evaluate_credit_scorecard(
        regime=regime, orcl_bp=o_bp, crwv_bp=c_bp, hyp_5y_bp=hyp5_bp,
        orcl_ford_prem=excess_orcl_ford, orcl_bbb_prem=orcl_bbb_prem, orcl_5s10s=orcl_5s10s,
        orcl_front_slope=orcl_front_slope, crwv_front_slope=crwv_front_slope,
        crwv_conv_px=crwv_conv_px, crwv_excess_basis=crwv_excess_basis,
        orcl_excess_basis=orcl_excess_basis, crwv_eq_1m=parse_float(crwv_m.get("perf4w")),
        crwv_bond_px=crwv_bond_px, owl_ytd=parse_float(owl_m.get("perfYtd")),
        owl_dd_52w=parse_float(owl_m.get("high52w")), bizd_stressed=bizd_stressed,
        obdc_5y_bp=obdc_5y_bp, obdc_arcc_spread=obdc_arcc_spread,
        power_ipp_avg_bp=power_ipp_avg_bp, dc_reit_avg_bp=dc_reit_avg_bp,
        xbrl_fundamentals=xbrl_fundamentals, tauric_oas_stale=oas_stale,
        upstream_context=upstream_context, sec_filings=sec_filings,
    )
    if summary_out is not None:
        summary_out["regime"] = regime
        summary_out["score"] = scorecard["score"]
        summary_out["directive"] = scorecard["directive"]
        summary_out["orcl_ford_prem"] = excess_orcl_ford
        summary_out["transmission_stage"] = scorecard.get("transmission_stage", "")

    resolved_states = _build_ai_credit_feed_states(
        series_map, bond_data, market_proxies, news, tauric_credit, tauric_theses,
        explicit=feed_states, config=config, upstream_context=upstream_context,
        sec_filings=sec_filings, xbrl_fundamentals=xbrl_fundamentals,
    )

    latest_date = (o_latest.get("date") or c_latest.get("date") or ref_date.isoformat())[:10]
    fast_dr = (
        regime in ("ACUTE STRESS", "HYPERSCALER CONTAGION", "DATA UNAVAILABLE", "PARTIAL DATA / VERIFY CDS")
        or scorecard.get("transmission_stage") == "SYSTEMIC HYPERSCALER CONTAGION"
    )
    hysteresis_note = replay_hysteresis_note(
        history_rows,
        session_date=latest_date,
        current_directive=scorecard["directive"],
        current_score=float(scorecard["score"]),
        rank_fn=_credit_directive_rank,
        policy=_AI_CREDIT_HYSTERESIS_POLICY,
        fast_derisk=fast_dr,
        suppress_freeze_suffix=fast_dr,
        unavailable=bool(
            regime in ("DATA UNAVAILABLE", "PARTIAL DATA / VERIFY CDS")
            or "HOLD / VERIFY" in scorecard["directive"].upper()
        ),
    )

    report_ctx = AiCreditReportContext(
        now_hkt=now_hkt, now_utc=now_utc, regime=regime, regime_note=regime_note,
        excess_orcl_ford=excess_orcl_ford, crwv_orcl_prem=crwv_orcl_prem,
        obdc_arcc_spread=obdc_arcc_spread, f_bp=f_bp, o_bp=o_bp, c_bp=c_bp,
        scorecard=scorecard, hyp5_bp=hyp5_bp, gev_5y_bp=gev_5y_bp,
        power_ipp_avg_bp=power_ipp_avg_bp, dc_reit_avg_bp=dc_reit_avg_bp,
        o_latest=o_latest, c_latest=c_latest, f_latest=f_latest,
        o_met=o_met, c_met=c_met, f_met=f_met, disc_rate=disc_rate,
        uctx=uctx, fw_snap=fw_snap, rates_vol=rates_vol, bond_data=bond_data,
        cds_by_tkr=cds_by_tkr, crwv_5y_eff=crwv_5y_eff, orcl_5y_eff=orcl_5y_eff,
        orcl_10y_eff=orcl_10y_eff, orcl_5s10s=orcl_5s10s,
        tauric_credit=tauric_credit, tauric_theses=tauric_theses, news=news,
        resolved_states=resolved_states, sec_filings=sec_filings,
        xbrl_fundamentals=xbrl_fundamentals, bonds_eco=bonds_eco,
        hysteresis_note=hysteresis_note,
        sw_credit_spillover=sw_credit_spillover,
    )

    return render_ai_credit_markdown(
        report_ctx,
        _make_render_deps(),
        series_map=series_map,
        hyp_basis=hyp_basis,
        hyp_basis_n=hyp_basis_n,
        max_basis_lag=max_basis_lag,
        hist_by_col=hist_by_col,
        chart_url=chart_url,
        market_proxies=market_proxies,
        crwv_bond_px=crwv_bond_px,
        obdc_5y_bp=obdc_5y_bp,
        peers=peers,
        peer_by_tkr=peer_by_tkr,
        ref_date=ref_date,
    )


def build_coverage_boundary(
    *,
    tauric_oas_active: bool = False,
    tauric_thesis_active: bool = False,
    sec_debt_active: bool = False,
    xbrl_active: bool = False,
    ecosystem_bonds_active: bool = False,
) -> List[str]:
    """Build dynamic mode-aware Coverage Boundary disclosure (spec: docs/specs/ai-credit/data-audit-and-paid-roadmap.md)."""
    out: List[str] = [
        "### Coverage Boundary — What Free Public Data Cannot Observe",
        "- **Bilateral Private-Credit / GPU-Backed SPV Debt & Covenants (Invisible):** A large share of neocloud and AI data-center financing sits in private direct-lending facilities, GPU-collateralized SPVs, and lease guarantees whose pricing, LTV triggers, and covenant waivers never print on FINRA TRACE or public CDS tapes" + (" (public BDC bonds `OBDC`/`ARCC` only proxy balance-sheet sentiment, not SPV loan-level marks)." if ecosystem_bonds_active else "."),
        "- **Single-Name CDS Dealer Depth, Executable Upfront Points & DTCC Net Notional (Proxied):** Gloom 5Y CDS marks are indicative composites and free JSON-LD pages omit trade counts / multi-day history; `CRWV` upfront points shown here are an analytical ISDA `500 bp`-coupon approximation rather than executable dealer quotes, and DTCC net notional positioning requires Markit/S&P Global or Bloomberg.",
        "- **TRACE Trade Direction, Block-Size Caps & Odd-Lot Noise (Partial):** Public FINRA TRACE caps reported block size (`$5M+` IG / `$1M+` HY), omits dealer-vs-customer buy/sell direction, and omits intraday new-issue concessions (mitigated here via all-tenor 3D-median Winsorization, not eliminated).",
    ]
    if sec_debt_active and xbrl_active:
        out.append(
            "- **Revolver Utilization, Off-Balance-Sheet Leases & Rating Triggers (Quarterly Lag; T+0 SEC + XBRL Active):** While T+0 SEC EDGAR `8-K` (Items `1.01`/`2.03`/`2.04`/`3.02`), `424B2`/`424B5` filings, and audited XBRL debt/leases/12M maturities are actively scanned in this run, intramonth revolver draws, private vendor-financing terms, and S&P/Moody's downgrade triggers still surface only in footnotes and private agency notes."
        )
    elif sec_debt_active:
        out.append(
            "- **Revolver Utilization, Off-Balance-Sheet Leases & Rating Triggers (Quarterly Lag; T+0 SEC Active):** While T+0 SEC EDGAR `8-K` (Items `1.01`/`2.03`/`2.04`/`3.02`) and `424B2`/`424B5` debt/shelf filings are actively scanned in this run, revolver draw cadence, lease commitments, and private S&P/Moody's downgrade triggers still surface only with quarterly `10-Q`/`10-K` lags."
        )
    else:
        out.append(
            "- **Revolver Utilization, Off-Balance-Sheet Leases & Rating Triggers (Quarterly Lag):** Liquidity runways, vendor financing, and S&P/Moody's downgrade thresholds surface primarily in quarterly `10-Q`/`10-K` footnotes and private rating-agency notes (T+0 SEC EDGAR debt scan unavailable in this run)."
        )
    if tauric_oas_active or tauric_thesis_active:
        active_parts = []
        if tauric_oas_active:
            active_parts.append("broad US Corporate OAS (`AAA`–`CCC`)")
        if tauric_thesis_active:
            active_parts.append("`CRWV`/`ORCL` issuer risk radars")
        out.append(
            f"- **Active Optional Enrichment (`TAURIC_API_KEY`):** This run includes {' & '.join(active_parts)} via Tauric API; private SPV pricing, executable CDS bid/ask, and uncapped institutional TRACE prints still require Markit/Bloomberg/PitchBook LCD."
        )
    else:
        out.append(
            "- **Broad Rating-Tier OAS Benchmarks (Optional Feed Unconfigured):** Broad US Corporate `AAA`–`CCC` OAS decomposition (`ORCL` vs. `BBB`, `CRWV` vs. `B`/`CCC`) and issuer risk radars require `TAURIC_API_KEY` (or a paid ICE BofA / Bloomberg index license)."
        )
    return out


def _collect_ai_credit_feeds(
    cfg: AiCreditConfig,
    now_utc: dt.datetime,
    mkt_date: dt.date,
    feed_states: Dict[str, Dict[str, Any]],
    *,
    existing_history: Optional[Dict[str, Dict[str, str]]] = None,
) -> Dict[str, Any]:
    def _fetch_gloom_group(fs: Dict[str, Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
        return fetch_all_gloom_cds(ALL_CDS_ISSUERS, ref_date=mkt_date, feed_states=fs)

    def _fetch_finra_group(fs: Dict[str, Dict[str, Any]]) -> Optional[Dict]:
        try:
            return fetch_finra_bond_spreads(now_utc, feed_states=fs)
        except Exception as exc:
            reason, retryable = _classify_fetch_error(exc)
            fs["finra_trace"] = make_feed_state(
                "FINRA TRACE (`Cash Bonds`)",
                "unavailable",
                reason=reason,
                retryable=retryable,
            )
            print(f"[warn] FINRA TRACE / Treasury bond spread fetch failed: {exc}", file=sys.stderr)
            return None

    def _fetch_finviz_group(fs: Dict[str, Dict[str, Any]]) -> Dict[str, Dict[str, str]]:
        return fetch_credit_equity_proxies(tauric_api_key=cfg.tauric_api_key, feed_states=fs)

    def _fetch_sec_group(fs: Dict[str, Dict[str, Any]]) -> Tuple[Any, Any]:
        sec_filings = fetch_sec_debt_filings(mkt_date, user_agent=cfg.sec_user_agent, feed_states=fs)
        sec_xbrl = fetch_sec_xbrl_fundamentals(SEC_DEBT_ISSUERS, user_agent=cfg.sec_user_agent, feed_states=fs)
        return sec_filings, sec_xbrl

    def _fetch_tauric_group(fs: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
        tasks: Dict[str, Any] = {
            "credit": lambda sub_fs: fetch_tauric_credit_spreads(
                cfg.tauric_api_key,
                ref_date=mkt_date,
                existing_history=existing_history,
                feed_states=sub_fs,
            ),
            "move": lambda _sub_fs: fetch_tauric_move(cfg.tauric_api_key, ref_date=mkt_date),
        }
        for tkr in TAURIC_CREDIT_THESIS_TICKERS:
            tasks[f"thesis:{tkr}"] = (
                lambda sub_fs, t=tkr: fetch_tauric_credit_thesis(
                    t, cfg.tauric_api_key, ref_date=mkt_date, feed_states=sub_fs
                )
            )
        vals, tauric_fs = collect_feeds_parallel(tasks, max_workers=4)
        fs.update(tauric_fs)
        return vals

    def _fetch_news_group(fs: Dict[str, Dict[str, Any]]) -> Any:
        return fetch_credit_news(limit=8, ref_date=mkt_date, max_age_days=30, feed_states=fs)

    fetched, merged_fs = collect_feeds_parallel(
        {
            "gloom": _fetch_gloom_group,
            "finra": _fetch_finra_group,
            "finviz": _fetch_finviz_group,
            "sec": _fetch_sec_group,
            "tauric": _fetch_tauric_group,
            "news": _fetch_news_group,
        },
        max_workers=6,
    )
    series_map = fetched["gloom"]
    peers = (
        series_map.get("CRWV", {}).get("peers")
        or series_map.get("ORCL", {}).get("peers")
        or []
    )
    bond_data = fetched["finra"]
    market_proxies = fetched["finviz"]
    sec_filings, sec_xbrl = fetched["sec"]
    tauric_res = fetched["tauric"]
    tauric_credit = tauric_res["credit"]
    rates_vol = tauric_res["move"]
    tauric_theses: Dict[str, Dict[str, Any]] = {}
    for tkr in TAURIC_CREDIT_THESIS_TICKERS:
        th = tauric_res[f"thesis:{tkr}"]
        if th:
            tauric_theses[tkr] = th
    news = fetched["news"]

    fs_upstream: Dict[str, Dict[str, Any]] = {}
    upstream_context = load_upstream_macro_context(
        cfg.fedwatch_csv_path,
        cfg.gpu_csv_path,
        gpu_index_csv=cfg.gpu_index_csv_path,
        ref_date=mkt_date,
        feed_states=fs_upstream,
    )

    feed_states.update(merged_fs)
    feed_states.update(fs_upstream)

    return {
        "series_map": series_map,
        "peers": peers,
        "bond_data": bond_data,
        "market_proxies": market_proxies,
        "sec_filings": sec_filings,
        "sec_xbrl": sec_xbrl,
        "upstream_context": upstream_context,
        "tauric_credit": tauric_credit,
        "rates_vol": rates_vol,
        "tauric_theses": tauric_theses,
        "news": news,
    }


def _merge_ai_credit_history(
    rows: Dict[str, Dict[str, str]],
    series_map: Dict[str, Dict],
    peers: List[Dict[str, Any]],
    bond_data: Optional[Dict],
    tauric_credit: Optional[Dict[str, Any]],
) -> None:
    """Merge daily CDS histories, cash bond G-spreads, and date-exact Tauric OAS into history rows."""
    peer_by_tkr = {p["ticker"]: p for p in peers}
    cds_dates = set().union(*(ds.get("sorted_dates", []) for ds in series_map.values() if ds))
    cds_field_map = {
        "ORCL": "orcl_5y_bp", "CRWV": "crwv_5y_bp", "SFTBY": "sftby_5y_bp",
        "NVDA": "nvda_5y_bp", "AVGO": "avgo_5y_bp", "META": "meta_5y_bp",
        "GOOG": "goog_5y_bp", "AMZN": "amzn_5y_bp", "MSFT": "msft_5y_bp",
        "F": "ford_5y_bp",
    }
    for d in sorted(cds_dates):
        rec = rows.get(d, {k: "" for k in HISTORY_FIELDS})
        rec["date"] = d
        for tkr, col in cds_field_map.items():
            if d in series_map.get(tkr, {}).get("daily", {}):
                rec[col] = f"{series_map[tkr]['daily'][d]['spread_bp']:.1f}"
        if rec.get("orcl_5y_bp") and rec.get("ford_5y_bp"):
            o_v = parse_float(rec["orcl_5y_bp"])
            f_v = parse_float(rec["ford_5y_bp"])
            if o_v is not None and f_v is not None:
                rec["orcl_ford_prem_bp"] = f"{o_v - f_v:.1f}"
        rows[d] = rec

    # Fallback peer snapshot only when direct Gloom page returned no print for that date
    if cds_dates and peer_by_tkr:
        latest_cds_d = max(cds_dates)
        rec = rows[latest_cds_d]
        for tkr, field in (("SFTBY", "sftby_5y_bp"), ("NVDA", "nvda_5y_bp"), ("AVGO", "avgo_5y_bp")):
            if not rec.get(field) and tkr in peer_by_tkr and peer_by_tkr[tkr]["spread_bp"] is not None:
                rec[field] = f"{peer_by_tkr[tkr]['spread_bp']:.1f}"
        rows[latest_cds_d] = rec

    if bond_data:
        bond_5y_col = {
            "CRWV": "crwv_bond_5y_bp", "ORCL": "orcl_bond_5y_bp", "META": "meta_bond_5y_bp",
            "AMZN": "amzn_bond_5y_bp", "GOOG": "goog_bond_5y_bp", "MSFT": "msft_bond_5y_bp",
        }
        bond_10y_col = {
            "ORCL": "orcl_bond_10y_bp", "META": "meta_bond_10y_bp",
            "AMZN": "amzn_bond_10y_bp", "GOOG": "goog_bond_10y_bp", "MSFT": "msft_bond_10y_bp",
        }
        eco_col = {
            "EQIX": "eqix_bond_5y_bp", "DLR": "dlr_bond_5y_bp", "CEG": "ceg_bond_5y_bp",
            "VST": "vst_bond_5y_bp", "TLN": "tln_bond_5y_bp", "OBDC": "obdc_bond_5y_bp",
            "ARCC": "arcc_bond_5y_bp",
        }
        eco_map = bond_data.get("bonds_ecosystem") or {}
        for d in bond_data.get("all_dates", []):
            rec = rows.get(d, {k: "" for k in HISTORY_FIELDS})
            rec["date"] = d
            for tkr, col in bond_5y_col.items():
                if d in bond_data["bonds_5y"][tkr]["daily"]:
                    rec[col] = f"{bond_data['bonds_5y'][tkr]['daily'][d]['g_spread_bp']:.1f}"
            if d in bond_data["bonds_5y"]["CRWV"]["daily"] and bond_data["bonds_5y"]["CRWV"]["daily"][d].get("price") is not None:
                rec["crwv_bond_5y_px"] = f"{bond_data['bonds_5y']['CRWV']['daily'][d]['price']:.2f}"
            if d in bond_data["bonds_5y"]["ORCL"]["daily"] and bond_data["bonds_5y"]["ORCL"]["daily"][d].get("price") is not None:
                rec["orcl_bond_5y_px"] = f"{bond_data['bonds_5y']['ORCL']['daily'][d]['price']:.2f}"
            cv_d = bond_data.get("bonds_convert", {}).get("CRWV_CV", {}).get("daily", {}).get(d)
            if cv_d and cv_d.get("price") is not None:
                rec["crwv_conv_px"] = f"{cv_d['price']:.2f}"
            if d in bond_data["hyp_5y_daily"]:
                rec["hyperscaler_bond_5y_bp"] = f"{bond_data['hyp_5y_daily'][d]['g_spread_bp']:.1f}"
            for tkr, col in bond_10y_col.items():
                if d in bond_data["bonds_10y"][tkr]["daily"]:
                    rec[col] = f"{bond_data['bonds_10y'][tkr]['daily'][d]['g_spread_bp']:.1f}"
            if d in bond_data["hyp_10y_daily"]:
                rec["hyperscaler_bond_10y_bp"] = f"{bond_data['hyp_10y_daily'][d]['g_spread_bp']:.1f}"
            for tkr, col in (("ORCL", "orcl_bond_2y_bp"), ("CRWV", "crwv_bond_3y_bp")):
                if d in bond_data.get("bonds_front", {}).get(tkr, {}).get("daily", {}):
                    rec[col] = f"{bond_data['bonds_front'][tkr]['daily'][d]['g_spread_bp']:.1f}"
            for tkr, col in eco_col.items():
                e_rec = eco_map.get(tkr, {}).get("daily", {}).get(d)
                if e_rec and e_rec.get("effective_g_spread_bp", e_rec.get("g_spread_bp")) is not None:
                    rec[col] = f"{e_rec.get('effective_g_spread_bp', e_rec['g_spread_bp']):.1f}"
            o10_row = bond_data["bonds_10y"]["ORCL"]["daily"].get(d)
            o5_row = bond_data["bonds_5y"]["ORCL"]["daily"].get(d)
            if o10_row and o5_row:
                b10_eff = o10_row.get("effective_g_spread_bp", o10_row.get("g_spread_bp"))
                b5_eff = o5_row.get("effective_g_spread_bp", o5_row.get("g_spread_bp"))
                if b10_eff is not None and b5_eff is not None:
                    rec["orcl_5s10s_bp"] = f"{b10_eff - b5_eff:.1f}"
            c5_row = bond_data["bonds_5y"]["CRWV"]["daily"].get(d)
            h5_row = bond_data["hyp_5y_daily"].get(d)
            if c5_row and h5_row:
                c_cds_d, _, _ = _lookup_cds_for_date_strict(series_map, "CRWV", d, max_lag_days=2)
                if c_cds_d is None:
                    c_cds_d = parse_float(rec.get("crwv_5y_bp"))
                matched_h: List[Tuple[float, float]] = []
                for t, hcol, bcol in (
                    ("META", "meta_5y_bp", "meta_bond_5y_bp"),
                    ("AMZN", "amzn_5y_bp", "amzn_bond_5y_bp"),
                    ("GOOG", "goog_5y_bp", "goog_bond_5y_bp"),
                    ("MSFT", "msft_5y_bp", "msft_bond_5y_bp"),
                ):
                    hv = _lookup_cds_for_date_strict(series_map, t, d, max_lag_days=2)[0]
                    if hv is None:
                        hv = parse_float(rec.get(hcol))
                    b_row = bond_data["bonds_5y"].get(t, {}).get("daily", {}).get(d)
                    bv = b_row.get("effective_g_spread_bp", b_row.get("g_spread_bp")) if b_row else parse_float(rec.get(bcol))
                    if hv is not None and bv is not None:
                        matched_h.append((hv, float(bv)))
                c_eff = c5_row.get("effective_g_spread_bp", c5_row.get("g_spread_bp"))
                if c_cds_d is not None and c_eff is not None and len(matched_h) >= 2:
                    h_basis = (sum(p[0] for p in matched_h) / len(matched_h)) - (sum(p[1] for p in matched_h) / len(matched_h))
                    rec["crwv_excess_basis_bp"] = f"{(c_cds_d - c_eff) - h_basis:.1f}"
            rows[d] = rec

    # Date-exact Tauric OAS persistence (no silent mis-stamping of holiday OAS onto a later trading session)
    if rows and tauric_credit and tauric_credit.get("tiers_bp"):
        oas_hist = tauric_credit.get("history_bp") or {}
        oas_col_map = {"AA": "tauric_aa_oas_bp", "BBB": "tauric_bbb_oas_bp", "B": "tauric_b_oas_bp", "CCC": "tauric_ccc_oas_bp"}
        stamped_any = False
        for lbl, col in oas_col_map.items():
            for d_s, val in (oas_hist.get(lbl) or {}).items():
                if d_s in rows:
                    rows[d_s][col] = f"{val:.1f}"
                    stamped_any = True
        oas_d = (tauric_credit.get("date") or "")[:10]
        tiers = tauric_credit["tiers_bp"]
        if oas_d and oas_d in rows:
            for lbl, col in oas_col_map.items():
                if tiers.get(lbl) is not None:
                    rows[oas_d][col] = f"{tiers[lbl]:.1f}"
        elif not stamped_any and oas_d:
            latest_row_d = max(rows.keys())
            try:
                gap = abs((dt.date.fromisoformat(latest_row_d) - dt.date.fromisoformat(oas_d)).days)
            except ValueError:
                gap = 999
            if gap <= 4:
                for lbl, col in oas_col_map.items():
                    if tiers.get(lbl) is not None and not rows[latest_row_d].get(col):
                        rows[latest_row_d][col] = f"{tiers[lbl]:.1f}"


def main() -> int:
    ap = argparse.ArgumentParser(description="Daily AI Credit Stress Monitor")
    ap.add_argument("--output", default="ai-credit-digest.md", help="Output markdown path")
    ap.add_argument("--history", default="data/ai-credit-history.csv", help="History CSV path")
    ap.add_argument("--chart", default="data/ai-credit-trend.svg", help="Output SVG chart path")
    ap.add_argument("--chart-url", default="", help="Public URL to embed SVG chart in markdown")
    ap.add_argument("--fedwatch-csv", default="data/fedwatch-history.csv", help="Upstream FedWatch history CSV")
    ap.add_argument("--gpu-csv", default="data/gpu-rent-history.csv", help="Upstream GPU rental history CSV")
    ap.add_argument("--gpu-index-csv", default="data/gpu-market-index.csv", help="Upstream GPU market index CSV fallback")
    args = ap.parse_args()

    cfg = config_from_env(
        history_path=Path(args.history),
        chart_path=Path(args.chart),
        fedwatch_csv_path=Path(args.fedwatch_csv),
        gpu_csv_path=Path(args.gpu_csv),
        gpu_index_csv_path=Path(args.gpu_index_csv),
    )
    now_utc = dt.datetime.now(dt.timezone.utc)
    mkt_date = us_market_date(now_utc)
    rows = load_history(cfg.history_path)
    feed_states: Dict[str, Dict[str, Any]] = {}
    feeds = _collect_ai_credit_feeds(cfg, now_utc, mkt_date, feed_states, existing_history=rows)

    _merge_ai_credit_history(rows, feeds["series_map"], feeds["peers"], feeds["bond_data"], feeds["tauric_credit"])
    ordered_preview = [rows[d] for d in sorted(rows.keys())]

    summary_meta: Dict[str, Any] = {}
    md = build_markdown(
        feeds["series_map"],
        feeds["peers"],
        feeds["bond_data"],
        feeds["news"],
        args.chart_url,
        market_proxies=feeds["market_proxies"],
        now_utc=now_utc,
        config=cfg,
        history_rows=ordered_preview,
        upstream_context=feeds["upstream_context"],
        sec_filings=feeds["sec_filings"],
        xbrl_fundamentals=feeds["sec_xbrl"],
        rates_vol=feeds["rates_vol"],
        tauric_credit=feeds["tauric_credit"],
        tauric_theses=feeds["tauric_theses"],
        feed_states=feed_states,
        summary_out=summary_meta,
    )
    if rows:
        latest_row_d = max(rows.keys())
        rows[latest_row_d]["stress_regime"] = str(summary_meta.get("regime") or "")
        if summary_meta.get("score") is not None:
            rows[latest_row_d]["credit_stress_score"] = str(summary_meta["score"])
        rows[latest_row_d]["desk_directive"] = str(summary_meta.get("directive") or "")
        rows[latest_row_d]["transmission_stage"] = str(summary_meta.get("transmission_stage") or "")

    ordered_history = save_history(cfg.history_path, rows)
    generate_svg_chart(ordered_history, cfg.chart_path)
    emit_report_output(md, args.output)

    series_map = feeds["series_map"]
    bond_data = feeds["bond_data"]
    cds_summary = " | ".join(
        f"{t}={fmt_bp(series_map[t]['latest']['spread_bp'] if series_map.get(t, {}).get('latest') else None)}"
        for t in ("CRWV", "ORCL", "F", "META", "GOOG", "AMZN", "MSFT", "SFTBY", "NVDA", "AVGO")
    )
    if bond_data:
        b5_summary = " | ".join(
            f"{t}={fmt_bp(bond_data['bonds_5y'][t]['latest']['g_spread_bp'] if bond_data['bonds_5y'][t].get('latest') else None)}"
            for t in ("CRWV", "ORCL", "META", "AMZN", "GOOG", "MSFT")
        )
        hyp_s = fmt_bp(bond_data["hyp_5y_latest"]["g_spread_bp"] if bond_data.get("hyp_5y_latest") else None)
        print(f"OK: CDS[{cds_summary}] | BOND_5Y[{b5_summary} | HYP={hyp_s}] | eco={sum(1 for b in (bond_data.get('bonds_ecosystem') or {}).values() if b.get('latest'))} | xbrl={len(feeds['sec_xbrl'])} | proxies={len(feeds['market_proxies'])} | history_rows={len(ordered_history)} | news={len(feeds['news'])}")
    else:
        print(f"OK: CDS[{cds_summary}] | BOND_5Y[UNAVAILABLE] | xbrl={len(feeds['sec_xbrl'])} | proxies={len(feeds['market_proxies'])} | history_rows={len(ordered_history)} | news={len(feeds['news'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
