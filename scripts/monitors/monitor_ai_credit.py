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
import html as html_lib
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
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts.common.analytics import evaluate_hysteresis, parse_tauric_credit_ladder, parse_tauric_move_bars
from scripts.common.csv_history import load_csv_by_date, write_csv_rows
from scripts.common.errors import is_http_auth_or_blocked
from scripts.common.feed_state import classify_fetch_error as _common_classify_fetch_error
from scripts.common.feed_state import make_feed_state, render_feed_provenance_markdown
from scripts.common.html_parsers import (
    extract_html_tables,
    extract_jsonld_scripts,
)
from scripts.common.html_parsers import parse_finviz_screener_html as _common_parse_finviz_screener_html
from scripts.common.http import http_get_bytes as _common_http_get_bytes
from scripts.common.http import http_get_text as _common_http_get_text
from scripts.common.http import run_parallel
from scripts.common.models import GloomCdsSnapshot
from scripts.common.parsing import clean_text as _clean_text
from scripts.common.parsing import parse_float as _common_parse_float
from scripts.common.svg import render_svg_document
from scripts.common.svg import svg_escape as _common_svg_escape
from scripts.common.tauric import TAURIC_MAX_BYTES
from scripts.common.tauric import parse_tauric_http_error as _common_parse_tauric_http_error
from scripts.common.tauric import tauric_http_get as _common_tauric_http_get
from scripts.common.time_utils import HKT, iso_date_age_days, us_market_date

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
CROSS_CONTEXT_MAX_AGE_DAYS = 7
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


def fmt_bp(val: Optional[float]) -> str:
    if val is None:
        return "—"
    return f"{val:,.1f} bp"


def fmt_chg(val: Optional[float]) -> str:
    if val is None:
        return "—"
    sign = "+" if val > 0 else ""
    return f"{sign}{val:,.1f} bp"


def fmt_pct(val: Optional[float]) -> str:
    if val is None:
        return "—"
    return f"{val:.2f}%"


def fmt_px(val: Optional[float]) -> str:
    if val is None:
        return "—"
    return f"{val:.2f}"


def svg_escape(text: str) -> str:
    return _common_svg_escape(text)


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
    out: Dict[str, Dict[str, str]] = {}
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
    for idx, view in enumerate(views):
        if idx > 0:
            time.sleep(0.35)
        url = f"https://finviz.com/screener.ashx?v={view}&t={','.join(tickers)}"
        html = http_get(url, timeout=16)
        parsed = _common_parse_finviz_screener_html(html, tickers)
        for tk, cleaned in parsed.items():
            rec = out.setdefault(tk, {})
            for k in keep_keys:
                if cleaned.get(k) and cleaned[k] != "-":
                    rec[k] = cleaned[k]
    return out


def fetch_credit_equity_proxies(
    *,
    feed_states: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Dict[str, str]]:
    """Fetch equity/private-credit/DC-REIT/broad-credit ETF tape via 2 separated Finviz batch calls."""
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
    if feed_states is not None:
        total = len(stock_tks) + len(etf_tks)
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
                as_of="live",
                reason="; ".join(f"{g}: {r}" for g, r, _ in errors),
                retryable=any(rt for _, _, rt in errors),
                detail=f"{len(merged)}/{total} tickers",
            )
        else:
            feed_states["finviz_proxies"] = make_feed_state(
                "Finviz (`Credit-Equity Tape`)",
                "ok",
                as_of="live",
                detail=f"{len(merged)}/{total} tickers",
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
    url = (
        "https://news.google.com/rss/search?"
        + urllib.parse.urlencode({"q": f"{query} when:7d", "hl": "en-US", "gl": "US", "ceid": "US:en"})
    )
    candidates: List[Tuple[int, int, int, Dict[str, str]]] = []
    seen_prefix: set[str] = set()
    seen_tokens: List[set[str]] = []
    err_info: Optional[Tuple[str, bool]] = None
    try:
        xml_text = http_get(url, timeout=15)
        root = ET.fromstring(xml_text)
        for idx, item in enumerate(root.findall(".//item")):
            title = html_lib.unescape((item.findtext("title") or "").strip())
            link = (item.findtext("link") or "").strip()
            pub = (item.findtext("pubDate") or "").strip()
            source_el = item.find("source")
            source = html_lib.unescape((source_el.text or "").strip()) if source_el is not None else ""
            if not title or not link:
                continue
            if source and title.endswith(f" - {source}"):
                title = title[: -(len(source) + 3)].strip()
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
    if not csv_path.exists():
        return [], "missing"
    dated: List[Tuple[dt.date, str, Dict[str, str]]] = []
    try:
        with csv_path.open("r", encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                d_raw = (row.get("date") or "").strip()[:10]
                if not d_raw:
                    continue
                try:
                    d_obj = dt.date.fromisoformat(d_raw)
                except ValueError:
                    continue
                clean = {
                    k.strip(): v.strip()
                    for k, v in row.items()
                    if k and v is not None and v.strip()
                }
                dated.append((d_obj, d_raw, clean))
    except Exception as exc:
        print(f"[warn] Failed to read {csv_path}: {exc}", file=sys.stderr)
        return [], f"read_error ({exc.__class__.__name__})"
    dated.sort(key=lambda x: x[0])
    return dated, "" if dated else "empty_csv"


def _find_prior_csv_value(
    dated_rows: List[Tuple[dt.date, str, Dict[str, str]]],
    latest_d: dt.date,
    col: str,
    min_days: int = 5,
    max_days: int = 10,
    target_days: int = 7,
) -> Optional[float]:
    cands: List[Tuple[int, float]] = []
    for d_obj, _iso, row in dated_rows:
        delta = (latest_d - d_obj).days
        if min_days <= delta <= max_days:
            val = parse_float(row.get(col))
            if val is not None:
                cands.append((abs(delta - target_days), val))
    if not cands:
        return None
    cands.sort(key=lambda x: x[0])
    return cands[0][1]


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
                real_squeeze = bool((real10 is not None and real10 >= 2.50) or (us10y is not None and us10y >= 4.75))
                ctx["fedwatch"] = {
                    "date": lat_iso,
                    "us5y": us5y,
                    "us10y": us10y,
                    "real_10y": real10,
                    "be_10y": be10,
                    "effr": parse_float(lat_row.get("effr")),
                    "sofr": parse_float(lat_row.get("sofr")),
                    "regime": lat_row.get("regime", ""),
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


def _render_dual_axis_panel(
    pts: List[Dict],
    *,
    W: int,
    ml: int,
    pw: int,
    mt: int,
    ph: int,
    title: str,
    subtitle: str,
    title_y: int,
    subtitle_y: int,
    left_axis_label: str,
    right_axis_label: str,
    left_series: List[Tuple[str, str, str, float, str]],
    legend_title: str,
    legend_row_step: int = 25,
    x_label_y: int,
    l_min_floor: float = 0.0,
    threshold_guides: Optional[List[Tuple[float, str, str]]] = None,
) -> List[str]:
    """Render one dual-axis SVG chart panel (CRWV on right axis, ORCL & peers on left)."""
    plot_right = ml + pw
    left_keys = [s[0] for s in left_series]
    left_vals = [p[k] for p in pts for k in left_keys if p.get(k) is not None]
    crwv_vals = [p["crwv"] for p in pts if p.get("crwv") is not None]

    l_min = l_min_floor
    if left_vals and min(left_vals) < 0:
        l_min = math.floor(min(left_vals) / 50.0) * 50.0
    l_max = math.ceil((max(left_vals) + 35) / 50.0) * 50.0 if left_vals else 450.0
    if l_max < 200.0:
        l_max = 200.0

    c_min = max(0.0, math.floor((min(crwv_vals) - 50) / 50.0) * 50.0) if crwv_vals else 900.0
    c_max = math.ceil((max(crwv_vals) + 60) / 50.0) * 50.0 if crwv_vals else 1500.0
    if c_max <= c_min:
        c_max = c_min + 100.0

    def x_at(i: int) -> float:
        return ml + (i / max(1, len(pts) - 1)) * pw

    def y_left(v: float) -> float:
        return mt + ph - ((v - l_min) / (l_max - l_min)) * ph

    def y_crwv(v: float) -> float:
        return mt + ph - ((v - c_min) / (c_max - c_min)) * ph

    def build_path(key: str, y_fn) -> str:
        segs = []
        for i, p in enumerate(pts):
            val = p.get(key)
            if val is None:
                continue
            cmd = "M" if not segs else "L"
            segs.append(f"{cmd}{x_at(i):.1f},{y_fn(val):.1f}")
        return " ".join(segs)

    lines: List[str] = [
        f'<text x="24" y="{title_y}" fill="#f8fafc" font-family="-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif" font-size="14.5" font-weight="700">{svg_escape(title)}</text>',
        f'<text x="24" y="{subtitle_y}" fill="#94a3b8" font-family="-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif" font-size="11">{svg_escape(subtitle)}</text>',
    ]

    ticks = 4
    for t in range(ticks + 1):
        frac = t / ticks
        y = mt + ph - frac * ph
        lv = l_min + frac * (l_max - l_min)
        cv = c_min + frac * (c_max - c_min)
        dash = "" if t == 0 else ' stroke-dasharray="3,4"'
        lines.append(f'<line x1="{ml}" y1="{y:.1f}" x2="{plot_right}" y2="{y:.1f}" stroke="#1e293b" stroke-width="1"{dash}/>')
        lines.append(f'<text x="{ml - 8}" y="{y + 4:.1f}" text-anchor="end" fill="#94a3b8" font-family="ui-monospace,SFMono-Regular,monospace" font-size="11">{lv:,.0f}</text>')
        lines.append(f'<text x="{plot_right + 8}" y="{y + 4:.1f}" text-anchor="start" fill="#f97316" font-family="ui-monospace,SFMono-Regular,monospace" font-size="11">{cv:,.0f}</text>')

    # Optional regime threshold horizontal guides on left axis
    if threshold_guides:
        for t_val, t_lbl, t_col in threshold_guides:
            if l_min < t_val <= l_max:
                ty = y_left(t_val)
                lbl_y = ty + 11.0 if (ty - mt) < 12.0 else ty - 3.0
                lines.append(
                    f'<line x1="{ml}" y1="{ty:.1f}" x2="{plot_right}" y2="{ty:.1f}" stroke="{t_col}" stroke-width="1" stroke-dasharray="4,4" opacity="0.55"/>'
                )
                lines.append(
                    f'<text x="{ml + 4}" y="{lbl_y:.1f}" text-anchor="start" fill="{t_col}" font-family="ui-monospace,monospace" font-size="9" opacity="0.85">{svg_escape(t_lbl)}</text>'
                )

    lines.append(f'<text x="{ml}" y="{mt - 10}" text-anchor="start" fill="#94a3b8" font-family="sans-serif" font-size="10" font-weight="600">{svg_escape(left_axis_label)}</text>')
    lines.append(f'<text x="{plot_right}" y="{mt - 10}" text-anchor="end" fill="#f97316" font-family="sans-serif" font-size="10" font-weight="600">{svg_escape(right_axis_label)}</text>')

    step = max(1, len(pts) // 5)
    for i, p in enumerate(pts):
        if i % step == 0 or i == len(pts) - 1:
            lbl = dt.datetime.strptime(p["date"], "%Y-%m-%d").strftime("%b %d")
            lines.append(f'<text x="{x_at(i):.1f}" y="{x_label_y}" text-anchor="middle" fill="#94a3b8" font-family="sans-serif" font-size="11">{svg_escape(lbl)}</text>')

    # Left-axis paths
    for key, _lbl, color, sw, dash in left_series:
        dpath = build_path(key, y_left)
        if dpath:
            dash_attr = f' stroke-dasharray="{dash}"' if dash else ""
            lines.append(f'<path d="{dpath}" fill="none" stroke="{color}" stroke-width="{sw}"{dash_attr} stroke-linejoin="round" stroke-linecap="round"/>')
            last_pt = next((p for p in reversed(pts) if p.get(key) is not None), None)
            if last_pt:
                idx = pts.index(last_pt)
                lines.append(f'<circle cx="{x_at(idx):.1f}" cy="{y_left(last_pt[key]):.1f}" r="3.4" fill="{color}" stroke="#f8fafc" stroke-width="1.1"/>')

    # Right-axis path (CRWV)
    crwv_path = build_path("crwv", y_crwv)
    if crwv_path:
        lines.append(f'<path d="{crwv_path}" fill="none" stroke="#f97316" stroke-width="2.6" stroke-dasharray="6,3" stroke-linejoin="round" stroke-linecap="round"/>')
        last_c = next((p for p in reversed(pts) if p.get("crwv") is not None), None)
        if last_c:
            idx = pts.index(last_c)
            lines.append(f'<circle cx="{x_at(idx):.1f}" cy="{y_crwv(last_c["crwv"]):.1f}" r="4.0" fill="#f97316" stroke="#f8fafc" stroke-width="1.2"/>')

    # Peak callouts clamped inside plot bounds with collision avoidance
    peak_orcl = max((p for p in pts if p.get("orcl") is not None), key=lambda x: x["orcl"], default=None)
    peak_crwv = max((p for p in pts if p.get("crwv") is not None), key=lambda x: x["crwv"], default=None)

    def clamp_x(x: float) -> float:
        return max(ml + 46.0, min(plot_right - 46.0, x))

    def clamp_y(y: float) -> float:
        return max(mt + 14.0, min(mt + ph - 10.0, y))

    orcl_lbl_pos: Optional[Tuple[float, float]] = None
    crwv_lbl_pos: Optional[Tuple[float, float]] = None
    orcl_dot: Optional[Tuple[float, float, float]] = None
    crwv_dot: Optional[Tuple[float, float, float]] = None

    for i, p in enumerate(pts):
        if peak_orcl and p["date"] == peak_orcl["date"] and p.get("orcl") is not None:
            xo, yo = x_at(i), y_left(p["orcl"])
            orcl_dot = (xo, yo, p["orcl"])
            orcl_lbl_pos = (clamp_x(xo), clamp_y(yo - 9.0))
        if peak_crwv and p["date"] == peak_crwv["date"] and p.get("crwv") is not None:
            xc, yc = x_at(i), y_crwv(p["crwv"])
            crwv_dot = (xc, yc, p["crwv"])
            crwv_lbl_pos = (clamp_x(xc), clamp_y(yc - 9.0))

    if orcl_lbl_pos and crwv_lbl_pos:
        ox, oy = orcl_lbl_pos
        cx, cy = crwv_lbl_pos
        if abs(ox - cx) < 92.0 and abs(oy - cy) < 16.0:
            if oy <= cy:
                cy = clamp_y(oy + 18.0)
                crwv_lbl_pos = (cx, cy)
            else:
                oy = clamp_y(cy + 18.0)
                orcl_lbl_pos = (ox, oy)

    if orcl_dot and orcl_lbl_pos:
        xo, yo, val = orcl_dot
        ox, oy = orcl_lbl_pos
        lines.append(f'<circle cx="{xo:.1f}" cy="{yo:.1f}" r="4.0" fill="#38bdf8" stroke="#0f172a" stroke-width="1.4"/>')
        lines.append(f'<text x="{ox:.1f}" y="{oy:.1f}" text-anchor="middle" fill="#7dd3fc" font-family="ui-monospace,monospace" font-size="10" font-weight="700">ORCL {val:,.1f}</text>')
    if crwv_dot and crwv_lbl_pos:
        xc, yc, val = crwv_dot
        cx, cy = crwv_lbl_pos
        lines.append(f'<circle cx="{xc:.1f}" cy="{yc:.1f}" r="4.0" fill="#f97316" stroke="#0f172a" stroke-width="1.4"/>')
        lines.append(f'<text x="{cx:.1f}" y="{cy:.1f}" text-anchor="middle" fill="#fdba74" font-family="ui-monospace,monospace" font-size="10" font-weight="700">CRWV {val:,.1f}</text>')

    # Legend panel
    latest_val = {
        k: next((p[k] for p in reversed(pts) if p.get(k) is not None), None)
        for k in ["crwv"] + left_keys
    }
    lx = plot_right + 62
    ly = mt + 12
    lines.append(f'<text x="{lx}" y="{ly}" fill="#f97316" font-family="sans-serif" font-size="10" font-weight="700">NEOCLOUD (RIGHT AXIS)</text>')
    lines.append(f'<line x1="{lx}" y1="{ly + 18}" x2="{lx + 18}" y2="{ly + 18}" stroke="#f97316" stroke-width="2.6" stroke-dasharray="5,3"/>')
    lines.append(f'<text x="{lx + 24}" y="{ly + 22}" fill="#f8fafc" font-family="sans-serif" font-size="11.5" font-weight="700">CRWV</text>')
    lines.append(f'<text x="{W - 18}" y="{ly + 22}" text-anchor="end" fill="#fdba74" font-family="ui-monospace,monospace" font-size="11.5" font-weight="700">{svg_escape(fmt_bp(latest_val["crwv"]))}</text>')

    ly2 = ly + 50
    lines.append(f'<text x="{lx}" y="{ly2}" fill="#94a3b8" font-family="sans-serif" font-size="10" font-weight="700">{svg_escape(legend_title)}</text>')
    for idx, (key, lbl, color, _sw, dash) in enumerate(left_series):
        row_y = ly2 + 20 + idx * legend_row_step
        dash_attr = f' stroke-dasharray="{dash}"' if dash else ""
        fw = "700" if lbl in ("ORCL", "HYP AVG") else "600"
        lines.append(f'<line x1="{lx}" y1="{row_y}" x2="{lx + 18}" y2="{row_y}" stroke="{color}" stroke-width="2.4"{dash_attr}/>')
        lines.append(f'<text x="{lx + 24}" y="{row_y + 4}" fill="#f8fafc" font-family="sans-serif" font-size="11.5" font-weight="{fw}">{svg_escape(lbl)}</text>')
        lines.append(f'<text x="{W - 18}" y="{row_y + 4}" text-anchor="end" fill="#cbd5e1" font-family="ui-monospace,monospace" font-size="11.5">{svg_escape(fmt_bp(latest_val[key]))}</text>')

    return lines


def generate_svg_chart(history: List[Dict[str, str]], out_path: Path) -> None:
    """Render a stacked dual-panel SVG chart: Panel 1 (5Y CDS + Ford + guides), Panel 2 (5Y Cash Bond G-Spread)."""
    cds_pts = []
    for r in history:
        pt = {
            "date": r["date"],
            "orcl": parse_float(r.get("orcl_5y_bp", "")),
            "crwv": parse_float(r.get("crwv_5y_bp", "")),
            "ford": parse_float(r.get("ford_5y_bp", "")),
            "meta": parse_float(r.get("meta_5y_bp", "")),
            "goog": parse_float(r.get("goog_5y_bp", "")),
            "amzn": parse_float(r.get("amzn_5y_bp", "")),
            "msft": parse_float(r.get("msft_5y_bp", "")),
        }
        if any(pt[k] is not None for k in ("orcl", "crwv", "ford", "meta", "goog", "amzn", "msft")):
            cds_pts.append(pt)
    cds_pts = cds_pts[-60:]

    bond_pts = []
    for r in history:
        pt = {
            "date": r["date"],
            "crwv": parse_float(r.get("crwv_bond_5y_bp", "")),
            "orcl": parse_float(r.get("orcl_bond_5y_bp", "")),
            "hyp": parse_float(r.get("hyperscaler_bond_5y_bp", "")),
            "meta": parse_float(r.get("meta_bond_5y_bp", "")),
            "amzn": parse_float(r.get("amzn_bond_5y_bp", "")),
            "goog": parse_float(r.get("goog_bond_5y_bp", "")),
            "msft": parse_float(r.get("msft_bond_5y_bp", "")),
        }
        if any(pt[k] is not None for k in ("crwv", "orcl", "hyp", "meta", "amzn", "goog", "msft")):
            bond_pts.append(pt)
    bond_pts = bond_pts[-60:]

    out_path.parent.mkdir(parents=True, exist_ok=True)
    has_cds = len(cds_pts) >= 2
    has_bonds = len(bond_pts) >= 2
    if not has_cds and not has_bonds:
        out_path.write_text(
            render_svg_document(
                880,
                220,
                [
                    '<text x="440" y="115" text-anchor="middle" fill="#94a3b8" font-family="sans-serif" font-size="14">'
                    'Collecting AI Credit CDS &amp; bond spread history (need &gt;= 2 data points)</text>'
                ],
                background="#0f172a",
                radius=12,
            ),
            encoding="utf-8",
        )
        return

    W = 900
    H = 770 if (has_cds and has_bonds) else 405
    ml, mr = 60, 225
    pw = W - ml - mr

    lines: List[str] = [
        "<defs>",
        '  <linearGradient id="bgGrad" x1="0" y1="0" x2="0" y2="1">',
        '    <stop offset="0%" stop-color="#0f172a"/>',
        '    <stop offset="100%" stop-color="#0b1220"/>',
        "  </linearGradient>",
        "</defs>",
        f'<rect width="{W}" height="{H}" rx="12" fill="url(#bgGrad)" stroke="#1e293b" stroke-width="1"/>',
    ]

    if has_cds:
        cds_left_series = [
            ("orcl", "ORCL", "#38bdf8", 2.5, ""),
            ("ford", "FORD", "#94a3b8", 1.7, "3,3"),
            ("meta", "META", "#a78bfa", 2.0, ""),
            ("goog", "GOOG", "#34d399", 2.0, ""),
            ("amzn", "AMZN", "#f472b6", 2.0, ""),
            ("msft", "MSFT", "#fbbf24", 2.0, ""),
        ]
        lines += _render_dual_axis_panel(
            cds_pts,
            W=W,
            ml=ml,
            pw=pw,
            mt=74,
            ph=270 if has_bonds else 283,
            title="AI Credit Stress — 5-Year CDS: Neocloud vs. ORCL, Ford & Hyperscalers",
            subtitle=f"Window: {cds_pts[0]['date']} to {cds_pts[-1]['date']} ({len(cds_pts)} sessions) · Dual Axis (bp) · Source: Gloom Data",
            title_y=26,
            subtitle_y=43,
            left_axis_label="LEFT AXIS: ORCL / FORD / META / GOOG / AMZN / MSFT (bp)",
            right_axis_label="RIGHT AXIS: CRWV (bp)",
            left_series=cds_left_series,
            legend_title="ORCL, FORD & HYPERSCALERS",
            legend_row_step=23 if has_bonds else 25,
            x_label_y=362 if has_bonds else H - 18,
            threshold_guides=[
                (300.0, "ORCL 300bp Elevated", "#f59e0b"),
                (400.0, "ORCL 400bp Stress", "#ef4444"),
            ],
        )

    if has_bonds:
        if has_cds:
            lines.append('<line x1="24" y1="382" x2="876" y2="382" stroke="#1e293b" stroke-width="1"/>')
        bond_left_series = [
            ("orcl", "ORCL", "#38bdf8", 2.5, ""),
            ("hyp", "HYP AVG", "#e2e8f0", 2.2, "4,2"),
            ("meta", "META", "#a78bfa", 1.8, ""),
            ("amzn", "AMZN", "#f472b6", 1.8, ""),
            ("goog", "GOOG", "#34d399", 1.8, ""),
            ("msft", "MSFT", "#fbbf24", 1.8, ""),
        ]
        b_mt = 458 if has_cds else 74
        b_ph = 260 if has_cds else 283
        b_title_y = 408 if has_cds else 26
        b_sub_y = 425 if has_cds else 43
        b_xlabel_y = 738 if has_cds else H - 18
        lines += _render_dual_axis_panel(
            bond_pts,
            W=W,
            ml=ml,
            pw=pw,
            mt=b_mt,
            ph=b_ph,
            title="5-Year Cash Corporate Bond G-Spread over UST: CRWV vs. ORCL & Hyperscalers",
            subtitle=f"Window: {bond_pts[0]['date']} to {bond_pts[-1]['date']} ({len(bond_pts)} sessions) · 2031 Benchmarks vs. UST Curve · FINRA TRACE",
            title_y=b_title_y,
            subtitle_y=b_sub_y,
            left_axis_label="LEFT AXIS: ORCL / HYP AVG / META / AMZN / GOOG / MSFT (bp)",
            right_axis_label="RIGHT AXIS: CRWV (bp)",
            left_series=bond_left_series,
            legend_title="ORCL & HYPERSCALERS (LEFT)",
            legend_row_step=23 if has_cds else 25,
            x_label_y=b_xlabel_y,
        )

    out_path.write_text(render_svg_document(W, H, lines, background=None), encoding="utf-8")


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
    if o >= 400 or c >= 1300 or (orcl_5s10s is not None and orcl_5s10s <= 0.0):
        return (
            "ACUTE STRESS",
            "Acute AI debt-stress territory (ORCL >= 400 bp, CRWV >= 1,300 bp, or ORCL 5s10s credit curve inverted). Expect severe neocloud multiple compression.",
        )
    if o >= 300 or c >= 1000:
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
        if cds_bp >= 400.0:
            return f"**FALLEN-ANGEL RISK:** 5Y CDS at **{cds_bp:.1f} bp** pricing sub-IG risk."
        if eq_1m >= 8.0 and cds_bp >= 340.0:
            return f"**WATCH:** Equity bounced `{eq_1m:+.1f}%` 1M, but 5Y CDS still wide at **{cds_bp:.1f} bp** — credit not yet confirming."
    if cds_bp is not None:
        return f"Aligned with 5Y CDS ({cds_bp:.1f} bp)"
    return "Watchlist / Funding Read-Through"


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
    components: List[Tuple[str, int, str]] = []
    alerts: List[str] = []
    active = 0

    # 1. Core 5Y CDS Regime & Momentum (-3..+2)
    if orcl_bp is not None or crwv_bp is not None:
        active += 1
        if (
            (orcl_bp is not None and orcl_bp >= 400.0)
            or (crwv_bp is not None and crwv_bp >= 1300.0)
            or regime in ("ACUTE STRESS", "HYPERSCALER CONTAGION")
        ):
            d1 = -3
            desc1 = f"Acute CDS / contagion stress ({regime}; ORCL {fmt_bp(orcl_bp)} / CRWV {fmt_bp(crwv_bp)})"
            alerts.append(f"**ACUTE CDS STRESS:** `ORCL` {fmt_bp(orcl_bp)} / `CRWV` {fmt_bp(crwv_bp)} ({regime}).")
        elif regime == "ELEVATED (WIDENING)":
            d1 = -2
            desc1 = f"Elevated & widening WoW (ORCL {fmt_bp(orcl_bp)} / CRWV {fmt_bp(crwv_bp)})"
            alerts.append("**WIDENING AI CDS:** Spreads remain elevated and moving wider WoW.")
        elif regime == "ELEVATED":
            d1 = -1
            desc1 = f"Structurally elevated (ORCL {fmt_bp(orcl_bp)} / CRWV {fmt_bp(crwv_bp)})"
        elif regime == "ELEVATED (TIGHTENING)":
            d1 = 0
            desc1 = f"Elevated but tightening WoW (ORCL {fmt_bp(orcl_bp)} / CRWV {fmt_bp(crwv_bp)})"
        elif regime == "PARTIAL DATA / VERIFY CDS" or orcl_bp is None or crwv_bp is None:
            d1 = 0
            desc1 = f"Partial CDS coverage — neutral pending missing barometer (ORCL {fmt_bp(orcl_bp)} / CRWV {fmt_bp(crwv_bp)})"
        else:
            d1 = 2
            desc1 = f"Normalized below stress thresholds (ORCL {fmt_bp(orcl_bp)} / CRWV {fmt_bp(crwv_bp)})"
        components.append(("1. Core 5Y CDS Regime", d1, desc1))

    # 2. Hyperscaler IG Contagion (-2..+1)
    if hyp_5y_bp is not None:
        active += 1
        if hyp_5y_bp >= 85.0:
            d2 = -2
            desc2 = f"Hyperscaler 5Y avg {hyp_5y_bp:.1f} bp (>= 85 bp contagion)"
            alerts.append(f"**HYPERSCALER CONTAGION:** Big Tech 5Y cash spreads hit {hyp_5y_bp:.1f} bp (>= 85 bp).")
        elif hyp_5y_bp >= 70.0:
            d2 = -1
            desc2 = f"Hyperscaler 5Y avg {hyp_5y_bp:.1f} bp (watch 70–85 bp)"
        elif hyp_5y_bp < 60.0:
            d2 = 1
            desc2 = f"Hyperscaler 5Y avg {hyp_5y_bp:.1f} bp (contained < 60 bp)"
        else:
            d2 = 0
            desc2 = f"Hyperscaler 5Y avg {hyp_5y_bp:.1f} bp (neutral 60–70 bp)"
        components.append(("2. Hyperscaler IG Contagion", d2, desc2))

    # 3. Idiosyncratic AI Premium (-1..+1) — ignores stale Tauric OAS
    eff_bbb_prem = None if tauric_oas_stale else orcl_bbb_prem
    if orcl_ford_prem is not None or eff_bbb_prem is not None:
        active += 1
        if (orcl_ford_prem is not None and orcl_ford_prem >= 175.0) or (eff_bbb_prem is not None and eff_bbb_prem >= 200.0):
            d3 = -1
            desc3 = f"Wide idiosyncratic AI premium (ORCL−F {fmt_chg(orcl_ford_prem)}; ORCL−BBB {fmt_chg(eff_bbb_prem)})"
        elif orcl_ford_prem is not None and orcl_ford_prem <= 80.0:
            d3 = 1
            desc3 = f"Contained AI premium (ORCL−F {fmt_chg(orcl_ford_prem)})"
        else:
            d3 = 0
            desc3 = f"Moderate AI premium (ORCL−F {fmt_chg(orcl_ford_prem)})"
        components.append(("3. Idiosyncratic AI Premium", d3, desc3))

    # 4. Credit Curve & Audited 12M Refi Wall (-2..+1)
    crwv_xbrl = (xbrl_fundamentals or {}).get("CRWV") or {}
    crwv_wall_squeeze = bool(crwv_xbrl.get("near_term_wall_squeeze"))
    has_curve = any(v is not None for v in (orcl_5s10s, orcl_front_slope, crwv_front_slope, crwv_conv_px)) or bool(crwv_xbrl.get("debt_due_12m_bn"))
    if has_curve:
        active += 1
        inv_5s10s = orcl_5s10s is not None and orcl_5s10s <= 0.0
        inv_front = (orcl_front_slope is not None and orcl_front_slope < 0.0) or (crwv_front_slope is not None and crwv_front_slope < 0.0)
        deep_busted_cv = crwv_conv_px is not None and crwv_conv_px < 65.0
        if inv_5s10s or inv_front:
            d4 = -2
            desc4 = f"Curve inversion / near-term refi wall (ORCL 5s10s {fmt_chg(orcl_5s10s)})"
            alerts.append(f"**CREDIT CURVE INVERSION:** Near-term maturity wall stress detected (ORCL 5s10s {fmt_chg(orcl_5s10s)}).")
        elif crwv_wall_squeeze:
            d4 = -1
            due_s = f"${crwv_xbrl.get('debt_due_12m_bn', 0):.1f}B"
            cash_s = f"${crwv_xbrl.get('cash_bn', 0):.1f}B"
            cov_s = f"{crwv_xbrl.get('cash_to_12m_wall', 0):.2f}x"
            desc4 = f"CRWV 12M debt wall {due_s} vs cash {cash_s} ({cov_s} XBRL coverage); cash curves sloped (ORCL 5s10s {fmt_chg(orcl_5s10s)})"
            alerts.append(f"**AUDITED 12M DEBT WALL:** `CRWV` has {due_s} debt due in 12M vs {cash_s} unrestricted cash ({cov_s} cov).")
        elif deep_busted_cv:
            d4 = -1
            desc4 = f"CRWV conv deeply distressed ({crwv_conv_px:.2f} < 65 credit floor)"
        elif (orcl_5s10s is not None and orcl_5s10s >= 25.0) and (orcl_front_slope is None or orcl_front_slope >= 40.0):
            d4 = 1
            desc4 = f"Steep curve, no near-term refi wall (ORCL 5s10s {fmt_chg(orcl_5s10s)})"
        else:
            d4 = 0
            cv_note = f"; CRWV conv {crwv_conv_px:.2f} (low-coupon — see floor)" if (crwv_conv_px is not None and crwv_conv_px < 85.0) else ""
            desc4 = f"Flat/normal curve (ORCL 5s10s {fmt_chg(orcl_5s10s)}{cv_note})"
        components.append(("4. Curve & Refi Wall", d4, desc4))

    # 5. CDS-vs-Bond Excess Basis (-1..0)
    if crwv_excess_basis is not None or orcl_excess_basis is not None:
        active += 1
        if (crwv_excess_basis is not None and crwv_excess_basis >= 100.0) or (orcl_excess_basis is not None and orcl_excess_basis >= 50.0):
            d5 = -1
            desc5 = f"Heavy synthetic hedging demand (CRWV basis {fmt_chg(crwv_excess_basis)}, ORCL {fmt_chg(orcl_excess_basis)})"
        else:
            d5 = 0
            desc5 = f"Aligned CDS–bond basis (CRWV {fmt_chg(crwv_excess_basis)}, ORCL {fmt_chg(orcl_excess_basis)})"
        components.append(("5. CDS–Bond Excess Basis", d5, desc5))

    # 6. Private-Credit SPV & Equity Divergence (-2..0) — calendar-invariant via 52W DD + OBDC cash bond
    has_spv_eq = (
        (owl_ytd is not None)
        or (owl_dd_52w is not None)
        or bizd_stressed
        or (obdc_5y_bp is not None)
        or (obdc_arcc_spread is not None)
        or (crwv_eq_1m is not None and crwv_bond_px is not None)
    )
    if has_spv_eq:
        active += 1
        d6 = 0
        notes6: List[str] = []
        owl_hit = (owl_ytd is not None and owl_ytd <= -20.0) or (owl_dd_52w is not None and owl_dd_52w <= -25.0)
        obdc_hit = (obdc_5y_bp is not None and obdc_5y_bp >= 210.0) or (obdc_arcc_spread is not None and obdc_arcc_spread >= 50.0)
        if owl_hit or bizd_stressed or obdc_hit:
            d6 -= 1
            spv_bits: List[str] = []
            if obdc_5y_bp is not None:
                spv_bits.append(f"OBDC {obdc_5y_bp:.0f}bp")
            if obdc_arcc_spread is not None:
                spv_bits.append(f"OBDC−ARCC {obdc_arcc_spread:+.0f}bp")
            if owl_dd_52w is not None:
                spv_bits.append(f"OWL 52W DD {owl_dd_52w:+.1f}%")
            elif owl_ytd is not None:
                spv_bits.append(f"OWL YTD {owl_ytd:+.1f}%")
            elif bizd_stressed:
                spv_bits.append("BIZD/BDC drawdown")
            notes6.append(f"Private-credit SPV stress ({', '.join(spv_bits)})")
            alerts.append("**PRIVATE-CREDIT SPV STRESS:** `OWL`/`OBDC`/`BIZD` signaling tighter non-bank AI DC funding capacity.")
        if crwv_eq_1m is not None and crwv_bond_px is not None and crwv_eq_1m >= 15.0 and crwv_bond_px < 85.0:
            d6 -= 1
            notes6.append(f"CRWV equity bounce ({crwv_eq_1m:+.1f}% 1M) vs distressed bond ({crwv_bond_px:.2f})")
            alerts.append(f"**CREDIT–EQUITY DIVERGENCE:** `CRWV` equity `{crwv_eq_1m:+.1f}%` 1M while 5Y HoldCo bond stays at **{crwv_bond_px:.2f}**.")
        if not notes6:
            notes6.append("SPV proxies & credit-equity pricing aligned")
        components.append(("6. SPV & Equity Divergence", d6, "; ".join(notes6)))

    # 7. Upstream Macro Rates & GPU Collateral (-2..+1) — strictly fresh (<= 7d) + honest has_drift check
    uctx = upstream_context or {}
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

    # 8. SEC EDGAR Debt / Issuance / Distress Radar (-1..0)
    # Distinguish Item 2.04 acceleration, 424B2/424B5 supply & IG ORCL 2.03 debt expansion from CRWV liquidity 1.01/2.03 extensions.
    if sec_filings is not None:
        active += 1
        distress_or_supply = [
            f for f in sec_filings
            if f.get("is_distress")
            or f.get("form") in ("424B2", "424B5")
            or (f.get("ticker") == "ORCL" and f.get("is_supply_or_distress"))
        ]
        liq_extensions = [
            f for f in sec_filings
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

    # Tiered AI DC & Power transmission classification
    infra_stress = (power_ipp_avg_bp is not None and power_ipp_avg_bp >= 175.0) or (dc_reit_avg_bp is not None and dc_reit_avg_bp >= 165.0)
    if regime == "HYPERSCALER CONTAGION" or (hyp_5y_bp is not None and hyp_5y_bp >= 85.0):
        transmission_stage = "SYSTEMIC HYPERSCALER CONTAGION"
    elif infra_stress:
        transmission_stage = "INFRASTRUCTURE CONTAGION WATCH"
    else:
        transmission_stage = "CONTAINED TO NEOCLOUD / SPV"

    raw_score = sum(c[1] for c in components)
    score = max(-10, min(5, raw_score))

    if regime in ("DATA UNAVAILABLE", "PARTIAL DATA / VERIFY CDS") or active < 2:
        directive = "HOLD / VERIFY CREDIT FEEDS"
    elif score <= -6 or regime in ("HYPERSCALER CONTAGION", "ACUTE STRESS"):
        directive = "DEFENSIVE / CUT LEVERAGED AI BETA"
    elif score <= -3:
        directive = "CAUTIOUS / NO NEW NEOCLOUD ADDS"
    elif score <= 0:
        directive = "SELECTIVE / HEDGE SPV & DURATION"
    elif score <= 2:
        directive = "CONSTRUCTIVE / QUALITY AI INFRA ONLY"
    else:
        directive = "RISK-ON / FUNDING NORMALIZING"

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


def parse_tauric_oas_observations(payload: Any) -> Dict[str, float]:
    """Parse Tauric /v1/series/{slug}/observations into date -> OAS (bp)."""
    if not isinstance(payload, dict):
        return {}
    rows = payload.get("data")
    if not isinstance(rows, list):
        return {}
    out: Dict[str, float] = {}
    for item in rows:
        if not isinstance(item, dict):
            continue
        period = item.get("period")
        end_s = _clean_text(period.get("end")) if isinstance(period, dict) else ""
        val = item.get("value")
        if end_s and isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val):
            out[end_s[:10]] = round(float(val) * 100.0, 1)
    return out


def parse_tauric_credit_spreads(payload: Any) -> Dict[str, Any]:
    """Validate and normalize Tauric /v1/markets/credit/spreads (AAA-CCC OAS in bps)."""
    tiers_bp, series_keys, latest_date = parse_tauric_credit_ladder(
        payload,
        allowed_ratings=CREDIT_OAS_RATINGS,
        decimals=1,
    )
    ccc_bb_bp = (
        round(tiers_bp["CCC"] - tiers_bp["BB"], 1)
        if ("CCC" in tiers_bp and "BB" in tiers_bp)
        else None
    )
    hy_ig_bp = (
        round(tiers_bp["BB"] - tiers_bp["BBB"], 1)
        if ("BB" in tiers_bp and "BBB" in tiers_bp)
        else None
    )
    return {
        "tiers_bp": tiers_bp,
        "series_keys": series_keys,
        "date": latest_date,
        "ccc_bb_bp": ccc_bb_bp,
        "hy_ig_bp": hy_ig_bp,
    }


def _series_calendar_delta(series_bp: Dict[str, float], ref_iso: str, min_days: int, max_days: int, target_days: int) -> Optional[float]:
    if not series_bp or not ref_iso or ref_iso[:10] not in series_bp:
        return None
    cur_v = series_bp[ref_iso[:10]]
    try:
        ref_d = dt.date.fromisoformat(ref_iso[:10])
    except ValueError:
        return None
    cands: List[Tuple[int, float]] = []
    for d_s, v in series_bp.items():
        try:
            delta = (ref_d - dt.date.fromisoformat(d_s[:10])).days
        except ValueError:
            continue
        if min_days <= delta <= max_days:
            cands.append((abs(delta - target_days), v))
    if not cands:
        return None
    cands.sort(key=lambda x: x[0])
    return round(cur_v - cands[0][1], 1)


_TAURIC_OAS_HISTORY_COLS: Tuple[Tuple[str, str], ...] = (
    ("AA", "tauric_aa_oas_bp"),
    ("BBB", "tauric_bbb_oas_bp"),
    ("B", "tauric_b_oas_bp"),
    ("CCC", "tauric_ccc_oas_bp"),
)


def _history_has_recent_oas(
    existing_history: Optional[Dict[str, Dict[str, str]]],
    oas_date: str,
    *,
    max_gap_days: int = 4,
) -> bool:
    """Return True if local CSV history already covers all 4 tracked OAS tiers with a 5-10d 1W anchor and no >4d gap."""
    if not existing_history or not oas_date:
        return False
    try:
        lat_d = dt.date.fromisoformat(oas_date[:10])
    except ValueError:
        return False
    for _, col in _TAURIC_OAS_HISTORY_COLS:
        valid_dates: List[dt.date] = []
        for d_s, row in existing_history.items():
            if not isinstance(row, dict) or parse_float(row.get(col)) is None:
                continue
            try:
                d_obj = dt.date.fromisoformat(d_s[:10])
            except ValueError:
                continue
            if d_obj <= lat_d:
                valid_dates.append(d_obj)
        if not valid_dates:
            return False
        has_wow_anchor = any(5 <= (lat_d - d_obj).days <= 10 for d_obj in valid_dates)
        latest_gap = (lat_d - max(valid_dates)).days
        if not has_wow_anchor or latest_gap > max_gap_days:
            return False
    return True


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
        payload = json.loads(tauric_http_get("/v1/markets/credit/spreads", api_key).decode("utf-8"))
        parsed = parse_tauric_credit_spreads(payload)
        age = _csv_row_age_days(parsed.get("date", ""), ref_date)
        stale = bool(age is not None and age > TAURIC_OAS_MAX_AGE_DAYS)
        parsed["age_days"] = age
        parsed["stale"] = stale

        # Backfill-only 35-day daily OAS history (AA/BBB/B/CCC); skipped when local CSV already has fresh 1W anchors
        history_bp: Dict[str, Dict[str, float]] = {}
        chg_1w_bp: Dict[str, Optional[float]] = {}
        chg_1m_bp: Dict[str, Optional[float]] = {}
        oas_d = parsed.get("date", "")
        csv_covered = bool(fetch_history and _history_has_recent_oas(existing_history, oas_d))
        if fetch_history and not csv_covered:
            s_keys = parsed.get("series_keys") or {}

            def _fetch_one_obs(lbl: str, slug: str) -> Optional[Dict[str, float]]:
                try:
                    obs_raw = tauric_http_get(
                        f"/v1/series/{urllib.parse.quote(slug)}/observations?limit=35",
                        api_key,
                        timeout=10,
                    )
                    return parse_tauric_oas_observations(json.loads(obs_raw.decode("utf-8")))
                except Exception as exc:
                    print(f"[warn] Tauric OAS history fetch failed for {lbl} ({slug}): {exc}", file=sys.stderr)
                    return None

            obs_tasks = {
                lbl: (lambda l_val=lbl, s_val=s_keys[lbl]: _fetch_one_obs(l_val, s_val))
                for lbl, _ in _TAURIC_OAS_HISTORY_COLS
                if s_keys.get(lbl)
            }
            if obs_tasks:
                obs_results = run_parallel(obs_tasks, max_workers=min(4, len(obs_tasks)))
                for lbl, obs_map in obs_results.items():
                    if obs_map:
                        history_bp[lbl] = obs_map
                        latest_obs_d = max(obs_map.keys())
                        ref_obs_d = oas_d if oas_d in obs_map else latest_obs_d
                        chg_1w_bp[lbl] = _series_calendar_delta(obs_map, ref_obs_d, 5, 10, 7)
                        chg_1m_bp[lbl] = _series_calendar_delta(obs_map, ref_obs_d, 22, 36, 30)
        parsed["history_bp"] = history_bp
        parsed["chg_1w_bp"] = chg_1w_bp
        parsed["chg_1m_bp"] = chg_1m_bp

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
        parsed = parse_tauric_move_bars(json.loads(raw.decode("utf-8")))
        pts = [(d[:10], v) for d, v in parsed["pts"]]
        lat_d, lat_v = pts[-1]
        age = _csv_row_age_days(lat_d, ref_date)
        chg_1w = _series_calendar_delta(dict(pts), lat_d, 5, 10, 7)
        return {
            "date": lat_d,
            "move": round(lat_v, 2),
            "chg_1w": chg_1w,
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


def _bond_flags_str(entry: Dict[str, Any]) -> str:
    tags: List[str] = []
    if entry.get("stale_bond"):
        age = entry.get("print_age_days")
        tags.append(f"[STALE {age}d]" if age is not None else "[STALE]")
    if entry.get("short_tenor_flag"):
        tags.append("[ROLL <1.5Y]")
    return (" " + " ".join(tags)) if tags else ""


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


def _render_aic_scorecard_and_barometers(
    *,
    now_hkt: dt.datetime,
    regime: str,
    regime_note: str,
    excess_orcl_ford: Optional[float],
    crwv_orcl_prem: Optional[float],
    obdc_arcc_spread: Optional[float],
    f_bp: Optional[float],
    o_bp: Optional[float],
    c_bp: Optional[float],
    scorecard: Dict[str, Any],
    hyp5_bp: Optional[float],
    gev_5y_bp: Optional[float],
    power_ipp_avg_bp: Optional[float],
    dc_reit_avg_bp: Optional[float],
    o_latest: Dict[str, Any],
    c_latest: Dict[str, Any],
    f_latest: Dict[str, Any],
    o_met: Dict[str, Any],
    c_met: Dict[str, Any],
    f_met: Dict[str, Any],
    disc_rate: float,
    hysteresis_note: str = "",
) -> List[str]:
    def _stale_cds_badge(met: Dict[str, Any]) -> str:
        if met.get("stale_cds"):
            age = met.get("cds_age_days")
            return f" `[STALE {age}d]`" if age is not None else " `[STALE]`"
        return ""

    def _print_cell(dt_str: str, met: Dict[str, Any]) -> str:
        tier = met["liquidity_tier"]
        if tier == "UNAVAILABLE":
            return "—"
        stale_s = _stale_cds_badge(met)
        if tier == "UNREPORTED":
            return f"{dt_str}{stale_s} · EOD Settle _(trades unrep.)_"
        lat_t = met["latest_trades"]
        sum_5d = met["sum_5d_trades"]
        if met["is_dealer_mark"]:
            return f"{dt_str}{stale_s} · _Mark ({sum_5d} trd 5D · {tier})_"
        return f"{dt_str}{stale_s} · {lat_t}d / {sum_5d} (5D · {tier})"

    def _fmt_1m_pctl(met: Dict[str, Any]) -> str:
        base = fmt_chg(met.get("chg_1m"))
        p60 = met.get("pct_60d")
        obs = met.get("obs_60d", 0)
        if p60 is not None:
            samp = f" [{obs}d]" if obs and obs < 50 else ""
            return f"{base} ({p60:.0f}%ile){samp}"
        return base

    o_pd = f"{implied_5y_default_prob(o_bp):.1f}%" if o_bp is not None else "—"
    c_pd = f"{implied_5y_default_prob(c_bp):.1f}%" if c_bp is not None else "—"
    c_pd_20 = f"{implied_5y_default_prob(c_bp, recovery=0.20):.1f}%" if c_bp is not None else "—"
    f_pd = f"{implied_5y_default_prob(f_bp):.1f}%" if f_bp is not None else "—"
    c_upf = c_met.get("upfront_500c_pts")
    c_upf_20 = c_met.get("upfront_500c_20r_pts")
    if c_bp is not None and c_upf is not None:
        upf_20_s = f" / 20%r ~{c_upf_20:.1f}" if c_upf_20 is not None else ""
        c_pd_cell = f"**{c_pd}** (20% rec: {c_pd_20}; ~{c_upf:.1f}{upf_20_s} pts upf)"
    else:
        c_pd_cell = f"**{c_pd}** (20% rec: {c_pd_20})"

    decomp_bits: List[str] = []
    if excess_orcl_ford is not None:
        decomp_bits.append(f"`ORCL − Ford` **{fmt_chg(excess_orcl_ford)}** (vs. non-AI BBB-/BB+ {fmt_bp(f_bp)})")
    if crwv_orcl_prem is not None:
        decomp_bits.append(f"`CRWV − ORCL` **{fmt_chg(crwv_orcl_prem)}**")
    if obdc_arcc_spread is not None:
        decomp_bits.append(f"`OBDC − ARCC` **{fmt_chg(obdc_arcc_spread)}**")
    excess_note = f" **Idiosyncratic AI Premium:** {' · '.join(decomp_bits)}." if decomp_bits else ""

    lines: List[str] = [
        f"## AI Credit Stress Daily Monitor — {now_hkt.strftime('%Y-%m-%d %H:%M HKT')}",
        "",
        f"> **Stress Regime: `{regime}`** — {regime_note}{excess_note}",
        "",
        "### AI Credit Stress Scorecard & PM Desk Directive",
        "",
        f"> **Credit Scorecard: `{scorecard['score']:+d}` (`{scorecard['active_signals']}/{scorecard['max_signals']}` signals) · PM Directive: `{scorecard['directive']}`**",
        f"> **Transmission Stage:** `{scorecard['transmission_stage']}`",
    ]
    if hysteresis_note:
        lines.append(f"> **Hysteresis / Confirmation:** {hysteresis_note}")
    lines.append("")
    if scorecard["alerts"]:
        lines.append("**Desk Alerts:**")
        for al in scorecard["alerts"][:6]:
            lines.append(f"- {al}")
        lines.append("")
    if scorecard["components"]:
        lines += [
            "| Signal Pillar | Score | Telemetry Read |",
            "| :--- | ---: | :--- |",
        ]
        for cname, cdelta, cdesc in scorecard["components"]:
            lines.append(f"| {cname} | `{cdelta:+d}` | {cdesc} |")
        lines.append("")

    # 3-Tier AI Datacenter & Power Desk Transmission Matrix
    t1_status = "STRESSED" if (hyp5_bp is not None and hyp5_bp >= 85.0) else ("WATCH" if (hyp5_bp is not None and hyp5_bp >= 70.0) else "CONTAINED")
    t2_status = "WATCH" if ((power_ipp_avg_bp is not None and power_ipp_avg_bp >= 175.0) or (dc_reit_avg_bp is not None and dc_reit_avg_bp >= 165.0)) else "CONTAINED"
    t3_status = "ACUTE" if regime == "ACUTE STRESS" else ("ELEVATED" if (o_bp is not None and o_bp >= 300.0) or (c_bp is not None and c_bp >= 1000.0) or (obdc_arcc_spread is not None and obdc_arcc_spread >= 50.0) else "NORMALIZING")
    t2_bits = []
    if power_ipp_avg_bp is not None:
        t2_bits.append(f"Power IPP Avg {power_ipp_avg_bp:.0f} bp")
    if dc_reit_avg_bp is not None:
        t2_bits.append(f"DC REIT Avg {dc_reit_avg_bp:.0f} bp")
    t3_bits = []
    if o_bp is not None:
        t3_bits.append(f"ORCL {o_bp:.0f} bp")
    if c_bp is not None:
        t3_bits.append(f"CRWV {c_bp:.0f} bp")
    if obdc_arcc_spread is not None:
        t3_bits.append(f"OBDC−ARCC {obdc_arcc_spread:+.0f} bp")
    lines += [
        "**Tiered AI Datacenter & Power Transmission:**",
        "| Credit Tier | Representative Names | Live Anchor | Status | Sizing Implication |",
        "| :--- | :--- | :--- | :--- | :--- |",
        f"| **Tier 1 · Hyperscalers & Grid Equip** | `MSFT`, `GOOG`, `AMZN`, `META`, `GEV` | Hyp 5Y Avg **{fmt_bp(hyp5_bp)}** · GEV **{fmt_bp(gev_5y_bp)}** | `{t1_status}` | Core funding intact (< 70 bp); maintain quality infra weights |",
        f"| **Tier 2 · AI Power IPPs & IG DC REITs** | `CEG`, `VST`, `TLN`, `EQIX`, `DLR` (`BE`/`EROC`) | {' · '.join(t2_bits) if t2_bits else '—'} | `{t2_status}` | Upgrade watch if IPPs > 175 bp or DC REITs > 165 bp |",
        f"| **Tier 3 · Fallen-Angel, SPV & Neoclouds** | `ORCL`, `CRWV`, `OWL`/`OBDC` (`NBIS`) | {' · '.join(t3_bits) if t3_bits else '—'} | `{t3_status}` | Cap levered adds until `CRWV` < 1,000 bp (px > 88) & `ORCL` < 300 bp |",
        "",
    ]

    lines += [
        "### Core AI Credit Barometers (5-Year CDS)",
        "",
        "| Issuer | Latest 5Y CDS | 1D Change | 1W Change | 1M / 60D Pctl | Implied 5Y Default* | Latest Print & Liquidity |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | :--- |",
        f"| **Oracle (`ORCL`)** | **{fmt_bp(o_bp)}** | {fmt_chg(o_met.get('chg_1d'))} | **{fmt_chg(o_met.get('chg_1w'))}** | {_fmt_1m_pctl(o_met)} | **{o_pd}** | {_print_cell(o_latest.get('date', '—'), o_met)} |",
        f"| **CoreWeave (`CRWV`)** | **{fmt_bp(c_bp)}** | {fmt_chg(c_met.get('chg_1d'))} | **{fmt_chg(c_met.get('chg_1w'))}** | {_fmt_1m_pctl(c_met)} | {c_pd_cell} | {_print_cell(c_latest.get('date', '—'), c_met)} |",
    ]
    if f_bp is not None:
        lines.append(
            f"| **Ford (`F` — Non-AI BBB-/BB+)** | **{fmt_bp(f_bp)}** | {fmt_chg(f_met.get('chg_1d'))} | **{fmt_chg(f_met.get('chg_1w'))}** | {_fmt_1m_pctl(f_met)} | {f_pd} | {_print_cell(f_latest.get('date', '—'), f_met)} |"
        )
    lines += [
        "",
        f"_*Implied 5Y default assumes 40% recovery (IG convention); `CRWV` HoldCo 144A notes sit structurally subordinated behind GPU-SPV project debt, so 20% recovery and an analytical ISDA `500 bp`-coupon upfront points approximation (live 5Y UST disc `{disc_rate*100:.2f}%`, showing 40%r / 20%r; not an executable dealer quote) are also shown. `1D`/`1W`/`1M` & `60D Pctl` are computed deterministically from daily CDS history (`[Nd]` shown when sample < 50 sessions). Liquidity tiers: `LIQUID` (`>=10` 5D trades), `THIN` (`1–9`), `ILLIQUID` (`0`); `Mark` flags `0` DTCC/SDR trades on the latest session._",
        "",
    ]
    return lines


def _render_aic_trace_bonds(
    *,
    bond_data: Optional[Dict[str, Any]],
    series_map: Dict[str, Dict[str, Any]],
    hyp_basis: Optional[float],
    hyp_basis_n: int,
    max_basis_lag: int,
    xbrl_fundamentals: Optional[Dict[str, Dict[str, Any]]],
    bonds_eco: Dict[str, Any],
    power_ipp_avg_bp: Optional[float],
    dc_reit_avg_bp: Optional[float],
    obdc_arcc_spread: Optional[float],
) -> List[str]:
    # Cash Corporate Bond Spreads table (FINRA TRACE vs. U.S. Treasury)
    lines: List[str] = ["### Cash Corporate Bond Spreads & Credit Curve (FINRA TRACE vs. U.S. Treasury)", ""]
    suppressed_basis_tickers: List[str] = []
    if bond_data and bond_data.get("bonds_5y"):
        bonds_5y = bond_data["bonds_5y"]
        bonds_10y = bond_data.get("bonds_10y", {})
        bonds_front = bond_data.get("bonds_front", {})
        bonds_convert = bond_data.get("bonds_convert", {})
        bond_print_date = bond_data.get("latest_date") or "—"
        ust_date = bond_data.get("ust_latest_date") or "—"
        hyp5 = bond_data.get("hyp_5y_latest")
        hyp10 = bond_data.get("hyp_10y_latest")

        lines += [
            "| Issuer | Rating | ~5Y Benchmark | Price | YTM | 5Y G-Spread (3D Med) | 1W Chg | Excess Basis* | 10Y G-Spread | 5s10s Slope |",
            "| :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
        for tkr in ("CRWV", "ORCL", "META", "AMZN", "GOOG", "MSFT"):
            b5 = bonds_5y.get(tkr)
            if not b5 or not b5.get("latest"):
                continue
            lat5 = b5["latest"]
            b5_dt = lat5["date"]
            b5_raw = lat5["g_spread_bp"]
            b5_eff = bond_effective_spread(b5)
            cds_val, _cds_dt, cds_lag = _lookup_cds_for_date_strict(series_map, tkr, b5_dt, max_lag_days=2)
            if cds_val is not None and cds_lag is not None:
                max_basis_lag = max(max_basis_lag, cds_lag)
            elif cds_lag is not None and cds_lag > 2:
                suppressed_basis_tickers.append(f"{tkr}({cds_lag}d)")
            raw_basis = (cds_val - b5_eff) if (cds_val is not None and b5_eff is not None) else None
            excess_basis = (raw_basis - hyp_basis) if (raw_basis is not None and hyp_basis is not None) else raw_basis
            b10 = bonds_10y.get(tkr)
            b10_raw = b10["latest"]["g_spread_bp"] if b10 and b10.get("latest") else None
            b10_eff = bond_effective_spread(b10)
            slope_5s10s = (b10_eff - b5_eff) if (b10_eff is not None and b5_eff is not None) else None
            bench_lbl = f"{b5['label']}" + (f" ({b5['note']})" if b5.get("note") else "") + _bond_flags_str(b5)
            med_s = f" ({b5['med_3d_bp']:,.0f})" if b5.get("med_3d_bp") is not None else ""
            noise_tag = " ⚠️" if b5.get("odd_lot_flag") else ""
            b10_cell = fmt_bp(b10_raw)
            if b10 and b10.get("odd_lot_flag") and b10.get("med_3d_bp") is not None:
                b10_cell = f"{fmt_bp(b10_raw)} ({b10['med_3d_bp']:,.0f}) ⚠️"
            lines.append(
                f"| **{b5['name']}** (`{tkr}`) | {b5['rating']} | {bench_lbl} | {fmt_px(lat5.get('price'))} | {fmt_pct(lat5.get('ytm_pct'))} | **{fmt_bp(b5_raw)}**{med_s}{noise_tag} | {fmt_chg(b5.get('chg_1w'))} | {fmt_chg(excess_basis)} | {b10_cell} | {fmt_chg(slope_5s10s)} |"
            )

        if hyp5:
            hyp_slope = (hyp10["g_spread_bp"] - hyp5["g_spread_bp"]) if hyp10 else None
            lines.append(
                f"| **Hyperscaler Avg (4)** | Aa/AA | META/AMZN/GOOG/MSFT | — | {fmt_pct(hyp5.get('ytm_pct'))} | **{fmt_bp(hyp5['g_spread_bp'])}** | {fmt_chg(bond_data.get('hyp_5y_chg_1w'))} | 0.0 bp (raw {fmt_chg(hyp_basis)}) | {fmt_bp(hyp10['g_spread_bp'] if hyp10 else None)} | {fmt_chg(hyp_slope)} |"
            )

        # Front-End Maturity Wall & CoreWeave Convertible Watch (with XBRL 12M override & straight-bond floor)
        front_lines: List[str] = []
        crwv_xbrl_map = (xbrl_fundamentals or {}).get("CRWV") or {}
        for tkr in ("ORCL", "CRWV"):
            bf = bonds_front.get(tkr)
            b5 = bonds_5y.get(tkr)
            if bf and bf.get("latest") and b5 and b5.get("latest"):
                fl = bf["latest"]
                f_raw = fl["g_spread_bp"]
                f_eff = bond_effective_spread(bf)
                b5_eff = bond_effective_spread(b5)
                front_slope = (b5_eff - f_eff) if (b5_eff is not None and f_eff is not None) else None
                if front_slope is None:
                    shape = "N/A"
                elif front_slope >= 40:
                    if tkr == "CRWV" and crwv_xbrl_map.get("near_term_wall_squeeze"):
                        due_s = f"${crwv_xbrl_map.get('debt_due_12m_bn', 0):.2f}B"
                        cash_s = f"${crwv_xbrl_map.get('cash_bn', 0):.2f}B"
                        shape = f"Steep bond curve — **BUT {due_s} 12M debt wall vs {cash_s} cash (XBRL)**"
                    else:
                        shape = "Steep / No near-term wall"
                elif front_slope >= 0:
                    shape = "Flat / Watch"
                else:
                    shape = "**INVERTED / Refi stress**"
                f_med = f" ({bf['med_3d_bp']:,.0f}) ⚠️" if (bf.get("odd_lot_flag") and bf.get("med_3d_bp") is not None) else ""
                f_issue = f"{bf['label']} ({bf['note']}){_bond_flags_str(bf)}"
                front_lines.append(
                    f"| **`{tkr}` Front-End** | {f_issue} | **{fmt_px(fl.get('price'))}** | {fmt_pct(fl.get('ytm_pct'))} | **{fmt_bp(f_raw)}**{f_med} | {fmt_chg(front_slope)} to 5Y ({shape}) |"
                )
        cv = bonds_convert.get("CRWV_CV")
        if cv and cv.get("latest"):
            cl = cv["latest"]
            cv_px = cl.get("price")
            crwv_5y_lat = bonds_5y.get("CRWV", {}).get("latest") or {}
            crwv_str_px = crwv_5y_lat.get("price")
            crwv_str_ytm = crwv_5y_lat.get("ytm_pct")
            cv_cpn = cv.get("coupon_pct") if cv.get("coupon_pct") is not None else 1.75
            cv_rem_y = cl.get("rem_years")
            if cv_rem_y is None and cv.get("maturity") and cl.get("date"):
                try:
                    cv_rem_y = (dt.date.fromisoformat(cv["maturity"][:10]) - dt.date.fromisoformat(cl["date"][:10])).days / 365.25
                except ValueError:
                    cv_rem_y = None
            str_floor = convertible_straight_bond_floor(cv_cpn, cv_rem_y, crwv_str_ytm)
            floor_s = ""
            if str_floor is not None and cv_px is not None:
                opt_val = cv_px - str_floor
                floor_s = f"; straight-bond floor ~{str_floor:.1f} (+{opt_val:.1f} pts eq-opt)" if opt_val >= 0 else f"; below straight-bond floor ~{str_floor:.1f}"
            px_cmp = (
                f"; {cv_px - crwv_str_px:+.2f} pts vs 9.75% straight"
                if (cv_px is not None and crwv_str_px is not None)
                else ""
            )
            if cv_px is not None and cv_px < 85.0:
                cv_read = f"Busted / credit-sensitive convert (<85{px_cmp}{floor_s}) — embedded equity option distorts raw G-spread"
            elif cv_px is not None and cv_px <= 100.0:
                cv_read = f"Balanced / credit-capped convert (85–100{px_cmp}{floor_s})"
            else:
                cv_read = f"Equity-linked convert (>100{px_cmp}{floor_s})"
            cv_issue = f"{cv['label']}{_bond_flags_str(cv)}"
            front_lines.append(
                f"| **`CRWV` Convertible** | {cv_issue} | **{fmt_px(cv_px)}** | {fmt_pct(cl.get('ytm_pct'))} | Option-adj* | {cv_read} |"
            )

        if front_lines:
            lines += [
                "",
                "**Front-End Maturity Wall (`2Y–3.5Y`) & CoreWeave Convertible Check:**",
                "| Instrument | Issue | Price | YTM | G-Spread | Curve / Distress Read |",
                "| :--- | :--- | ---: | ---: | ---: | :--- |",
                *front_lines,
            ]

        ten_yr_desc = ", ".join(
            f"`{t}` {BENCHMARK_BONDS_10Y[t]['label']}" for t in ("ORCL", "META", "AMZN", "GOOG", "MSFT")
        )
        basis_align_note = ""
        if suppressed_basis_tickers:
            basis_align_note += f" Strict `<=2d` CDS–bond alignment suppressed mismatched basis for {', '.join(suppressed_basis_tickers)}."
        elif max_basis_lag > 0:
            basis_align_note += f" CDS–bond alignment lag: `{max_basis_lag}d` (`<=2d` tolerance)."
        if hyp_basis_n:
            basis_align_note += f" Raw basis matched on `{hyp_basis_n}/4` hyperscalers."
        lines += [
            "",
            f"_TRACE EOD print: **{bond_print_date}** (UST curve: {ust_date}). *Excess Basis = issuer `(5Y CDS − Winsorized 5Y G-Spread)` minus Hyperscaler Avg raw basis ({fmt_chg(hyp_basis)}), stripping out the ~25–30 bp UST–SOFR swap-spread offset.{basis_align_note} `⚠️` flags single-day TRACE odd-lot spikes (`>20 bp` IG / `>75 bp` HY) across all tenors; `1W Chg`, `5s10s`, front-end slopes, Hyperscaler Avg, and regime checks use the Winsorized `(3D Med)` when flagged. `CRWV` 1.75% Conv raw G-spread is marked `Option-adj*` because low coupon + equity-call value are not comparable to straight HoldCo spreads. 10Y benchmarks: {ten_yr_desc}._",
            "",
        ]

        # AI Power, Data-Center REIT & Private-Credit BDC Cash Spreads (FINRA TRACE)
        eco_rows = [t for t in ("GEV", "CEG", "VST", "TLN", "EQIX", "DLR", "OBDC", "ARCC") if bonds_eco.get(t, {}).get("latest")]
        if eco_rows:
            lines += [
                "### AI Power, Data-Center REIT & Private-Credit BDC Cash Spreads (FINRA TRACE)",
                "",
                "| Issuer | Segment | Rating | Benchmark | Price | YTM | G-Spread (3D Med) | 1W Chg | Last Print |",
                "| :--- | :--- | :--- | :--- | ---: | ---: | ---: | ---: | :--- |",
            ]
            for tkr in eco_rows:
                be = bonds_eco[tkr]
                bl = be["latest"]
                med_s = f" ({be['med_3d_bp']:,.0f})" if be.get("med_3d_bp") is not None else ""
                ntag = " ⚠️" if be.get("odd_lot_flag") else ""
                lbl = f"{be['label']}" + _bond_flags_str(be)
                lines.append(
                    f"| **{be['name']}** (`{tkr}`) | {be.get('segment', '')} | {be['rating']} | {lbl} | {fmt_px(bl.get('price'))} | {fmt_pct(bl.get('ytm_pct'))} | **{fmt_bp(bl.get('g_spread_bp'))}**{med_s}{ntag} | {fmt_chg(be.get('chg_1w'))} | {bl['date']} |"
                )
            eco_sum_bits: List[str] = []
            if power_ipp_avg_bp is not None:
                eco_sum_bits.append(f"**AI Power IPP Avg (`CEG`/`VST`/`TLN`):** {fmt_bp(power_ipp_avg_bp)}")
            if dc_reit_avg_bp is not None:
                eco_sum_bits.append(f"**IG DC REIT Avg (`EQIX`/`DLR`):** {fmt_bp(dc_reit_avg_bp)}")
            if obdc_arcc_spread is not None:
                tag = " (**private-credit AI SPV stress premium**)" if obdc_arcc_spread >= 50.0 else ""
                eco_sum_bits.append(f"**`OBDC − ARCC` (Blue Owl vs. Ares BDC):** **{fmt_chg(obdc_arcc_spread)}**{tag}")
            if eco_sum_bits:
                lines += ["", "- " + " · ".join(eco_sum_bits)]
            lines.append("")
    else:
        lines += ["_Cash corporate bond spread feed temporarily unavailable._", ""]
    return lines


def _render_aic_oas_and_chart(
    *,
    tauric_credit: Optional[Dict[str, Any]],
    hist_by_col: Dict[str, Dict[str, float]],
    o_bp: Optional[float],
    c_bp: Optional[float],
    orcl_5y_eff: Optional[float],
    crwv_5y_eff: Optional[float],
    o_met: Dict[str, Any],
    c_met: Dict[str, Any],
    hyp5_bp: Optional[float],
    chart_url: str,
) -> List[str]:
    lines: List[str] = []
    # Broad Corporate OAS Ladder & AI Credit Premium (optional via TAURIC_API_KEY)
    if tauric_credit and tauric_credit.get("tiers_bp"):
        tiers = tauric_credit["tiers_bp"]
        oas_dt = tauric_credit.get("date") or "latest"
        oas_stale_tag = f" `[STALE {tauric_credit.get('age_days', '?')}d]`" if tauric_credit.get("stale") else ""
        ccc_bb = tauric_credit.get("ccc_bb_bp")
        t_chg_1w = tauric_credit.get("chg_1w_bp") or {}

        def _oas_wow_val(label: str, col: str, cur: Optional[float]) -> Optional[float]:
            if t_chg_1w.get(label) is not None:
                return float(t_chg_1w[label])
            if cur is None or not oas_dt or not hist_by_col.get(col):
                return None
            try:
                lat_d = dt.date.fromisoformat(oas_dt[:10])
            except ValueError:
                return None
            cands: List[Tuple[int, float]] = []
            for d_s, val in hist_by_col[col].items():
                try:
                    delta = (lat_d - dt.date.fromisoformat(d_s)).days
                except ValueError:
                    continue
                if 5 <= delta <= 10:
                    cands.append((abs(delta - 7), val))
            if not cands:
                return None
            cands.sort()
            return round(cur - cands[0][1], 1)

        def _oas_wow_str(val: Optional[float]) -> str:
            return f" (1W: {fmt_chg(val)})" if val is not None else ""

        aa_1w = _oas_wow_val("AA", "tauric_aa_oas_bp", tiers.get("AA"))
        bbb_1w = _oas_wow_val("BBB", "tauric_bbb_oas_bp", tiers.get("BBB"))
        b_1w = _oas_wow_val("B", "tauric_b_oas_bp", tiers.get("B"))
        ccc_1w = _oas_wow_val("CCC", "tauric_ccc_oas_bp", tiers.get("CCC"))

        lines += [
            "### Broad Corporate OAS Ladder & AI Credit Premium (Tauric)",
            "",
            "| Index | AAA | AA | A | BBB | BB | B | CCC | CCC − BB Decomp |",
            "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            (
                f"| **US Corp OAS (`{oas_dt}`)**{oas_stale_tag} | "
                f"{fmt_bp(tiers.get('AAA'))} | {fmt_bp(tiers.get('AA'))}{_oas_wow_str(aa_1w)} | {fmt_bp(tiers.get('A'))} | "
                f"**{fmt_bp(tiers.get('BBB'))}**{_oas_wow_str(bbb_1w)} | {fmt_bp(tiers.get('BB'))} | "
                f"**{fmt_bp(tiers.get('B'))}**{_oas_wow_str(b_1w)} | **{fmt_bp(tiers.get('CCC'))}**{_oas_wow_str(ccc_1w)} | "
                f"**{fmt_chg(ccc_bb)}** |"
            ),
            "",
        ]
        bbb_bp = tiers.get("BBB")
        b_bp = tiers.get("B")
        ccc_bp = tiers.get("CCC")
        aa_bp = tiers.get("AA")
        if bbb_bp is not None and (o_bp is not None or orcl_5y_eff is not None):
            orcl_bits: List[str] = []
            if o_bp is not None:
                orcl_cds_prem = o_bp - bbb_bp
                tag = (
                    "pure idiosyncratic AI CapEx / downgrade premium"
                    if orcl_cds_prem >= 120.0
                    else "modest AI spread premium over IG beta"
                )
                orcl_bits.append(
                    f"5Y CDS **{fmt_bp(o_bp)}** vs. broad `BBB` OAS **{fmt_bp(bbb_bp)}** (**{fmt_chg(orcl_cds_prem)}** — {tag})"
                )
            if orcl_5y_eff is not None:
                orcl_bits.append(
                    f"5Y Cash Bond **{fmt_bp(orcl_5y_eff)}** (**{fmt_chg(orcl_5y_eff - bbb_bp)}** vs. `BBB`)"
                )
            if o_met.get("chg_1w") is not None and bbb_1w is not None:
                orcl_bits.append(f"1W Idio Δ: **{fmt_chg(o_met['chg_1w'] - bbb_1w)}** (CDS {fmt_chg(o_met['chg_1w'])} vs BBB {fmt_chg(bbb_1w)})")
            lines.append("- **Oracle (`ORCL`) AI Credit Premium vs. Broad `BBB`:** " + " · ".join(orcl_bits))

        if (b_bp is not None or ccc_bp is not None) and (c_bp is not None or crwv_5y_eff is not None):
            crwv_bits: List[str] = []
            if c_bp is not None:
                cmp_parts: List[str] = []
                if b_bp is not None:
                    cmp_parts.append(f"**{fmt_chg(c_bp - b_bp)}** vs. `B` ({fmt_bp(b_bp)})")
                if ccc_bp is not None:
                    cmp_parts.append(f"**{fmt_chg(c_bp - ccc_bp)}** vs. `CCC` ({fmt_bp(ccc_bp)})")
                tier_read = (
                    "**distressed (> CCC index)**"
                    if (ccc_bp is not None and c_bp >= ccc_bp)
                    else ("**deep sub-IG (between B & CCC)**" if (b_bp is not None and c_bp > b_bp) else "tracking Single-B beta")
                )
                crwv_bits.append(f"5Y CDS **{fmt_bp(c_bp)}** ({' / '.join(cmp_parts)} — {tier_read})")
            if crwv_5y_eff is not None and b_bp is not None:
                crwv_bits.append(f"5Y HoldCo Bond **{fmt_bp(crwv_5y_eff)}** (**{fmt_chg(crwv_5y_eff - b_bp)}** vs. `B`)")
            if c_met.get("chg_1w") is not None and b_1w is not None:
                crwv_bits.append(f"1W Idio Δ: **{fmt_chg(c_met['chg_1w'] - b_1w)}** (CDS {fmt_chg(c_met['chg_1w'])} vs B {fmt_chg(b_1w)})")
            lines.append("- **CoreWeave (`CRWV`) Rating-Equivalent Check vs. Broad `B` / `CCC`:** " + " · ".join(crwv_bits))

        if hyp5_bp is not None and aa_bp is not None:
            lines.append(
                f"- **Hyperscaler Cash Bond vs. Broad `AA`:** Hyperscaler 5Y Avg **{fmt_bp(hyp5_bp)}** vs. `AA` OAS **{fmt_bp(aa_bp)}** (**{fmt_chg(hyp5_bp - aa_bp)}**) — confirms whether Big Tech funding tracks broad AA corporate beta."
            )
        lines.append("")

    if chart_url:
        lines += [
            "### Credit Spread Trends — 5Y CDS & 5Y Cash Bond G-Spreads",
            "",
            f"![AI Credit Stress CDS & Bond Spread Trend]({chart_url})",
            "",
        ]
    return lines


def _render_aic_equity_xbrl_sec(
    *,
    market_proxies: Dict[str, Dict[str, str]],
    o_bp: Optional[float],
    c_bp: Optional[float],
    crwv_bond_px: Optional[float],
    o_met: Dict[str, Any],
    c_met: Dict[str, Any],
    obdc_5y_bp: Optional[float],
    obdc_arcc_spread: Optional[float],
    bonds_eco: Dict[str, Any],
    xbrl_fundamentals: Optional[Dict[str, Dict[str, Any]]],
    sec_filings: Optional[List[Dict[str, Any]]],
) -> List[str]:
    lines: List[str] = []

    def _eco_eff(tk: str) -> Optional[float]:
        ent = bonds_eco.get(tk)
        if not ent or ent.get("stale_bond"):
            return None
        return bond_effective_spread(ent)

    # Credit-vs-Equity Divergence & Private-Credit / DC-REIT / Power Funding Panel
    if market_proxies:
        lines += [
            "### Credit-vs-Equity Divergence & Private-Credit / DC-REIT / Power Funding Tape",
            "",
            "| Ticker | Role / Funding Channel | Price | 1W Equity | 1M Equity | YTD / 52W DD | vs 200-DMA | Short / RV | Credit / Funding Read |",
            "| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | :--- |",
        ]
        for tk, name, role in CREDIT_EQUITY_STOCKS:
            m = market_proxies.get(tk)
            if not m:
                continue
            eq_1m = parse_float(m.get("perf4w"))
            ytd_v = parse_float(m.get("perfYtd"))
            dd52_v = parse_float(m.get("high52w"))
            sma200_v = parse_float(m.get("sma200"))
            si_v = parse_float(m.get("shortInterestShare"))
            rv_v = parse_float(m.get("relativeVolume"))
            si_str = m.get("shortInterestShare", "—")
            rv_str = f"{rv_v:.1f}x" if rv_v is not None else "—"
            sh_rv_cell = f"{si_str} / {rv_str}" if (si_v is not None or rv_v is not None) else "—"
            ytd_dd_cell = f"{m.get('perfYtd', '—')} / {m.get('high52w', '—')}" if m.get("high52w") else m.get("perfYtd", "—")
            if tk == "CRWV":
                read = evaluate_credit_equity_divergence(
                    "CRWV", eq_1m, c_bp, crwv_bond_px, c_met.get("chg_1w"), short_float=si_v, rel_vol=rv_v
                )
            elif tk == "ORCL":
                read = evaluate_credit_equity_divergence(
                    "ORCL", eq_1m, o_bp, None, o_met.get("chg_1w"), short_float=si_v, rel_vol=rv_v
                )
            elif tk == "OWL":
                if (ytd_v is not None and ytd_v <= -20.0) or (dd52_v is not None and dd52_v <= -25.0):
                    dd_txt = f"52W DD `{dd52_v:+.1f}%`" if dd52_v is not None else f"YTD `{ytd_v:+.1f}%`"
                    read = f"**Private-credit AI SPV stress** ({dd_txt})"
                elif sma200_v is not None and sma200_v <= -10.0:
                    read = f"**SPV funding pressure** ({sma200_v:+.1f}% vs 200D)"
                else:
                    read = "Private-credit SPV funding channel constructive"
            elif tk == "OBDC":
                if obdc_5y_bp is not None:
                    prem_txt = f", {obdc_arcc_spread:+.0f} bp vs ARCC" if obdc_arcc_spread is not None else ""
                    lbl = "**BDC credit wide**" if (obdc_5y_bp >= 210.0 or (obdc_arcc_spread is not None and obdc_arcc_spread >= 50.0)) else "BDC credit aligned"
                    read = f"{lbl} (5Y {obdc_5y_bp:.0f} bp{prem_txt})"
                else:
                    read = f"Private-credit BDC proxy (vs 200D {m.get('sma200', '—')})"
            elif tk in ("NBIS", "BE", "EROC"):
                if eq_1m is not None and eq_1m >= 15.0 and (c_bp is not None and c_bp >= 1000.0):
                    read = f"Equity outperforming ({eq_1m:+.1f}% 1M) despite wide neocloud CDS"
                elif sma200_v is not None and sma200_v <= -10.0:
                    read = f"**Funding multiple compression** ({sma200_v:+.1f}% vs 200D)"
                else:
                    si_note = f" (SI {si_v:.1f}%)" if si_v is not None else ""
                    read = f"Tracking AI infra beta{si_note}"
            elif tk in ("EQIX", "DLR"):
                d_sp = _eco_eff(tk)
                if (sma200_v is not None and sma200_v <= -5.0) or (ytd_v is not None and ytd_v <= -10.0) or (dd52_v is not None and dd52_v <= -20.0):
                    read = f"**IG DC-REIT rate/funding drag** (YTD {m.get('perfYtd', '—')})"
                elif d_sp is not None:
                    read = f"IG DC-REIT cash bond tight ({d_sp:.0f} bp; vs 200D {m.get('sma200', '—')})"
                else:
                    read = f"IG DC-REIT funding stable (vs 200D {m.get('sma200', '—')})"
            elif tk in ("CEG", "VST", "TLN"):
                p_sp = _eco_eff(tk)
                if p_sp is not None:
                    read = f"{'Cash bond tight' if p_sp < 175.0 else '**Power credit widening**'} ({p_sp:.0f} bp vs 200D {m.get('sma200', '—')})"
                else:
                    read = f"AI power peer (vs 200D {m.get('sma200', '—')})"
            else:
                read = role
            lines.append(
                f"| **`{tk}`** | {name} ({role.split(' (')[0]}) | ${m.get('price', '—')} | {m.get('perf1w', '—')} | **{m.get('perf4w', '—')}** | {ytd_dd_cell} | {m.get('sma200', '—')} | {sh_rv_cell} | {read} |"
            )
        for tk, name, role in CREDIT_MARKET_ETFS:
            m = market_proxies.get(tk)
            if not m:
                continue
            sma200 = parse_float(m.get("sma200"))
            ytd_v = parse_float(m.get("perfYtd"))
            dd52_v = parse_float(m.get("high52w"))
            rv_v = parse_float(m.get("relativeVolume"))
            rv_cell = f"— / {rv_v:.1f}x" if rv_v is not None else "—"
            ytd_dd_cell = f"{m.get('perfYtd', '—')} / {m.get('high52w', '—')}" if m.get("high52w") else m.get("perfYtd", "—")
            is_sma_bad = sma200 is not None and sma200 <= -3.0
            is_ytd_bad = ytd_v is not None and ytd_v <= -10.0
            is_dd_bad = dd52_v is not None and dd52_v <= -15.0
            if is_sma_bad and (is_ytd_bad or is_dd_bad):
                dd_lbl = f"52W DD {dd52_v:+.1f}%" if dd52_v is not None else f"YTD {ytd_v:+.1f}%"
                read = f"{role} — **Stress ({dd_lbl} / {sma200:+.1f}% vs 200D)**"
            elif is_ytd_bad or is_dd_bad:
                prefix = "SPV/Direct-Lending Stress" if tk == "BIZD" else "Credit Drawdown"
                dd_lbl = f"52W DD {dd52_v:+.1f}%" if (is_dd_bad and not is_ytd_bad) else f"YTD {ytd_v:+.1f}%"
                read = f"{role} — **{prefix} ({dd_lbl})**"
            elif is_sma_bad:
                read = f"{role} — **Below 200D ({sma200:+.1f}%)**"
            else:
                read = f"{role} — Stable"
            lines.append(
                f"| **`{tk}`** | {name} | ${m.get('price', '—')} | {m.get('perf1w', '—')} | {m.get('perf4w', '—')} | {ytd_dd_cell} | {m.get('sma200', '—')} | {rv_cell} | {read} |"
            )
        lines.append("")

    # Audited Balance-Sheet Leverage, Cash Burn & 12M Maturity Wall (SEC XBRL)
    if xbrl_fundamentals:
        lines += [
            "### Audited Balance-Sheet Leverage, Cash Burn & 12M Maturity Wall (SEC XBRL)",
            "",
            "| Issuer (Filing) | Cash (Restr.) | Debt + Leases | 12M Debt Wall (Cash Cov) | Unrec. Purch. / RPO | YTD OCF / CapEx / Ann. FCF | EBIT / EBITDA Int. Cov |",
            "| :--- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
        for tkr in ("CRWV", "ORCL"):
            xb = xbrl_fundamentals.get(tkr)
            if not xb:
                continue

            def _bn(val: Optional[float], signed: bool = False) -> str:
                if val is None:
                    return "—"
                return f"{val:+.2f}B" if signed else f"${val:.2f}B"

            cash_s = _bn(xb.get("cash_bn"))
            if xb.get("restricted_cash_bn") is not None:
                cash_s += f" (${xb['restricted_cash_bn']:.2f}B)"
            d_tot = _bn(xb.get("total_debt_leases_bn"))
            if xb.get("funded_debt_bn") is not None and xb.get("leases_bn") is not None:
                d_tot += f" ({xb['funded_debt_bn']:.1f}D+{xb['leases_bn']:.1f}L)"
            wall_s = _bn(xb.get("debt_due_12m_bn"))
            if xb.get("cash_to_12m_wall") is not None:
                flag = " ⚠️" if xb.get("near_term_wall_squeeze") else ""
                wall_s += f" (**{xb['cash_to_12m_wall']:.2f}x**{flag})"
            ob_s = f"{_bn(xb.get('unrec_purchase_bn'))} / {_bn(xb.get('rpo_bn'))}"
            m_lbl = f"{xb['flow_months']}M " if xb.get("flow_months") else ""
            fcf_s = f"{m_lbl}{_bn(xb.get('ocf_bn'))} / {_bn(xb.get('capex_bn'))} / **{_bn(xb.get('fcf_ann_bn'), signed=True)}**"
            cov_s = f"{xb['ebit_interest_cov']:.2f}x" if xb.get("ebit_interest_cov") is not None else "—"
            if xb.get("ebitda_interest_cov") is not None:
                cov_s += f" / {xb['ebitda_interest_cov']:.2f}x"
            lines.append(
                f"| **{xb['issuer']}** (`{tkr}` {xb['form']} {xb['period_end']}) | {cash_s} | {d_tot} | {wall_s} | {ob_s} | {fcf_s} | {cov_s} |"
            )
        lines.append("")

    # Free T+0 SEC EDGAR Debt & Financing Radar (ORCL / CRWV)
    if sec_filings is not None:
        lines += ["### Recent SEC Debt & Financing Filings (ORCL / CRWV — 30d)", ""]
        if sec_filings:
            lines += [
                "| Date | Issuer | Form | Severity | Filing / Debt Signal |",
                "| :--- | :--- | :--- | :--- | :--- |",
            ]
            for f in sec_filings[:10]:
                sev = f"**`{f['severity']}`**" if f.get("severity") == "HIGH" else f"`{f.get('severity', 'INFO')}`"
                sig_safe = str(f.get("signal", "")).replace("|", "/")
                lines.append(
                    f"| {f['date']} | **{f['issuer']}** (`{f['ticker']}`) | [{f['form']}]({f['url']}) | {sev} | {sig_safe} |"
                )
        else:
            lines.append("- _No material debt, credit-facility (`8-K` Item 1.01/2.03/2.04/3.02), or shelf-takedown (`424B2`/`424B5`/`S-3`) filings on EDGAR for `ORCL` or `CRWV` in the last 30 days._")
        lines.append("")
    return lines


def _render_aic_peers_and_tapes(
    *,
    peers: List[Dict[str, Any]],
    peer_by_tkr: Dict[str, Dict[str, Any]],
    series_map: Dict[str, Dict[str, Any]],
    cds_by_tkr: Dict[str, Dict[str, Any]],
    hist_by_col: Dict[str, Dict[str, float]],
    ref_date: dt.date,
    f_met: Dict[str, Any],
    bond_data: Optional[Dict[str, Any]],
) -> List[str]:
    orcl_data = cds_by_tkr["ORCL"]
    crwv_data = cds_by_tkr["CRWV"]
    meta_data = cds_by_tkr["META"]
    goog_data = cds_by_tkr["GOOG"]
    amzn_data = cds_by_tkr["AMZN"]
    msft_data = cds_by_tkr["MSFT"]
    ford_data = cds_by_tkr["F"]
    sftby_data = cds_by_tkr["SFTBY"]
    nvda_data = cds_by_tkr["NVDA"]
    avgo_data = cds_by_tkr["AVGO"]

    lines: List[str] = []
    # Peer comparison table (uses Gloom peer widget if present, else synthesizes from live 10-issuer CDS + history)
    peer_list = list(peers)
    if not peer_list:
        synth_meta = (
            ("CRWV", "CoreWeave", "Neocloud", crwv_data, "crwv_5y_bp"),
            ("SFTBY", "SoftBank", "Stargate / AI HoldCo", sftby_data, "sftby_5y_bp"),
            ("ORCL", "Oracle", "AI Cloud / DB", orcl_data, "orcl_5y_bp"),
            ("F", "Ford (Non-AI BBB-/BB+)", "Non-AI Benchmark", ford_data, "ford_5y_bp"),
            ("AVGO", "Broadcom", "AI Semis", avgo_data, "avgo_5y_bp"),
            ("NVDA", "NVIDIA", "AI Semis", nvda_data, "nvda_5y_bp"),
            ("META", "Meta", "Hyperscaler", meta_data, "meta_5y_bp"),
            ("GOOG", "Alphabet", "Hyperscaler", goog_data, "goog_5y_bp"),
            ("AMZN", "Amazon", "Hyperscaler", amzn_data, "amzn_5y_bp"),
            ("MSFT", "Microsoft", "Hyperscaler", msft_data, "msft_5y_bp"),
        )
        for tkr, nm, sec_lbl, ds_obj, hcol in synth_meta:
            sp_val = (ds_obj.get("latest") or {}).get("spread_bp")
            if sp_val is None:
                continue
            pm = compute_cds_series_metrics(ds_obj, history_series=hist_by_col.get(hcol), ref_date=ref_date)
            peer_list.append(
                {
                    "ticker": tkr,
                    "name": nm,
                    "sector": sec_lbl,
                    "spread_bp": sp_val,
                    "chg_1w": pm.get("chg_1w"),
                    "chg_1m": pm.get("chg_1m"),
                    "stale_cds": pm.get("stale_cds", False),
                    "cds_age_days": pm.get("cds_age_days"),
                }
            )
        peer_list.sort(key=lambda x: x["spread_bp"] or 0.0, reverse=True)
    else:
        ext_adds = [
            ("F", "Ford (Non-AI BBB-/BB+)", "Non-AI Benchmark", ford_data, f_met),
            ("SFTBY", "SoftBank", "Stargate / AI HoldCo", sftby_data, compute_cds_series_metrics(sftby_data, history_series=hist_by_col.get("sftby_5y_bp"), ref_date=ref_date)),
            ("AVGO", "Broadcom", "AI Semis", avgo_data, compute_cds_series_metrics(avgo_data, history_series=hist_by_col.get("avgo_5y_bp"), ref_date=ref_date)),
            ("NVDA", "NVIDIA", "AI Semis", nvda_data, compute_cds_series_metrics(nvda_data, history_series=hist_by_col.get("nvda_5y_bp"), ref_date=ref_date)),
        ]
        added = False
        for tkr, nm, sec_lbl, ds_obj, met_obj in ext_adds:
            sp_v = (ds_obj.get("latest") or {}).get("spread_bp")
            if sp_v is not None and tkr not in peer_by_tkr:
                peer_list.append(
                    {
                        "ticker": tkr,
                        "name": nm,
                        "sector": sec_lbl,
                        "spread_bp": sp_v,
                        "chg_1w": met_obj.get("chg_1w"),
                        "chg_1m": met_obj.get("chg_1m"),
                        "stale_cds": met_obj.get("stale_cds", False),
                        "cds_age_days": met_obj.get("cds_age_days"),
                    }
                )
                added = True
        if added:
            peer_list.sort(key=lambda x: x["spread_bp"] or 0.0, reverse=True)

    if peer_list:
        lines += [
            "### AI & Tech Credit Peer Comparison (5Y CDS)",
            "",
            "| Issuer | Sector | 5Y CDS | 1W Change | 1M Change | Implied 5Y Default |",
            "| :--- | :--- | ---: | ---: | ---: | ---: |",
        ]
        for p in peer_list:
            pd_str = f"{implied_5y_default_prob(p['spread_bp']):.1f}%" if p["spread_bp"] is not None else "—"
            st_b = f" `[STALE {p.get('cds_age_days', '?')}d]`" if p.get("stale_cds") else ""
            lines.append(
                f"| **{p['name']}** (`{p['ticker']}`){st_b} | {p['sector']} | **{fmt_bp(p['spread_bp'])}** | {fmt_chg(p['chg_1w'])} | {fmt_chg(p['chg_1m'])} | {pd_str} |"
            )
        lines.append("")

    # Last 7 trading sessions — Cash Bond 5Y G-Spread tape (with ⚠️ odd-lot reconciliation markers)
    if bond_data and bond_data.get("all_dates"):
        b_dates = sorted(bond_data["all_dates"], reverse=True)[:7]
        b5_map = bond_data["bonds_5y"]
        hyp_map = bond_data.get("hyp_5y_daily", {})
        any_flag = False
        lines += [
            "### Recent 7-Session Cash Bond Spread Tape (5Y G-Spread, bp)",
            "",
            "| Date | CRWV | ORCL | META | AMZN | GOOG | MSFT | Hyperscaler Avg |",
            "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
        for d in b_dates:
            vals = []
            for t in ("CRWV", "ORCL", "META", "AMZN", "GOOG", "MSFT"):
                row = b5_map[t]["daily"].get(d) if t in b5_map else None
                if row:
                    if row.get("odd_lot_flag"):
                        any_flag = True
                        vals.append(f"{fmt_bp(row['g_spread_bp'])} ⚠️")
                    else:
                        vals.append(fmt_bp(row["g_spread_bp"]))
                else:
                    vals.append("—")
            h_row = hyp_map.get(d)
            vals.append(fmt_bp(h_row["g_spread_bp"]) if h_row else "—")
            lines.append(
                f"| {d} | {vals[0]} | {vals[1]} | {vals[2]} | {vals[3]} | {vals[4]} | {vals[5]} | {vals[6]} |"
            )
        if any_flag:
            lines.append("_`⚠️` marks raw prints flagged as odd-lot spikes; `Hyperscaler Avg` averages the Winsorized 3D-median values on those dates._")
        lines.append("")

    # Last 7 trading sessions — 5Y CDS tape across tracked issuers (live overlay on history_rows)
    cds_tape_cols = (
        (crwv_data, "crwv_5y_bp"),
        (orcl_data, "orcl_5y_bp"),
        (ford_data, "ford_5y_bp"),
        (meta_data, "meta_5y_bp"),
        (goog_data, "goog_5y_bp"),
        (amzn_data, "amzn_5y_bp"),
        (msft_data, "msft_5y_bp"),
    )
    cds_tape_dates_set = set().union(*(ds.get("sorted_dates", []) for ds in series_map.values() if ds))
    for _ds, hcol in cds_tape_cols:
        cds_tape_dates_set.update(hist_by_col.get(hcol, {}).keys())
    all_dates = sorted(cds_tape_dates_set, reverse=True)[:7]
    if all_dates:
        lines += [
            "### Recent 7-Session 5Y CDS Tape (bp)",
            "",
            "| Date | CRWV | ORCL | Ford (Non-AI) | META | GOOG | AMZN | MSFT |",
            "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
        for d in all_dates:
            vals = []
            for ds, hcol in cds_tape_cols:
                row = ds.get("daily", {}).get(d)
                sp = row["spread_bp"] if row else hist_by_col.get(hcol, {}).get(d)
                vals.append(fmt_bp(sp) if sp is not None else "—")
            lines.append(f"| {d} | {vals[0]} | {vals[1]} | {vals[2]} | {vals[3]} | {vals[4]} | {vals[5]} | {vals[6]} |")
        lines.append("")
    return lines


def _render_aic_upstream_and_tail(
    *,
    now_utc: dt.datetime,
    uctx: Dict[str, Any],
    fw_snap: Dict[str, Any],
    rates_vol: Optional[Dict[str, Any]],
    bond_data: Optional[Dict[str, Any]],
    cds_by_tkr: Dict[str, Dict[str, Any]],
    o_bp: Optional[float],
    c_bp: Optional[float],
    crwv_5y_eff: Optional[float],
    orcl_5y_eff: Optional[float],
    orcl_10y_eff: Optional[float],
    orcl_5s10s: Optional[float],
    excess_orcl_ford: Optional[float],
    power_ipp_avg_bp: Optional[float],
    dc_reit_avg_bp: Optional[float],
    obdc_arcc_spread: Optional[float],
    tauric_credit: Optional[Dict[str, Any]],
    tauric_theses: Dict[str, Dict[str, Any]],
    news: List[Dict[str, str]],
    resolved_states: Dict[str, Dict[str, Any]],
    sec_filings: Optional[List[Dict[str, Any]]],
    xbrl_fundamentals: Optional[Dict[str, Dict[str, Any]]],
    bonds_eco: Dict[str, Any],
) -> List[str]:
    lines: List[str] = []
    # Cross-Monitor Upstream Macro & GPU Collateral Backdrop (FedWatch + MOVE + GPU Rent / Market Index CSVs)
    gpu_snap = uctx.get("gpu") or {}
    fw_meta = fw_snap.get("_meta") or {}
    gpu_meta = gpu_snap.get("_meta") or {}
    has_upstream = (
        fw_meta.get("stale")
        or gpu_meta.get("stale")
        or fw_snap.get("us10y") is not None
        or fw_snap.get("us5y") is not None
        or gpu_snap.get("settle_h100") is not None
        or gpu_snap.get("settle_b200") is not None
        or bool(rates_vol and rates_vol.get("move") is not None)
    )
    if has_upstream:
        lines += ["### Cross-Monitor Macro & Collateral Backdrop", ""]
        if fw_meta.get("stale"):
            lines.append(
                f"- **Rates Funding Backdrop (`fedwatch-history.csv`):** _Stale (>{CROSS_CONTEXT_MAX_AGE_DAYS}d, last {fw_meta.get('date', '?')}) — excluded from active score_"
            )
        elif fw_snap.get("us10y") is not None or fw_snap.get("us5y") is not None:
            r_bits: List[str] = []
            if fw_snap.get("us5y") is not None:
                d5 = f" ({fmt_chg(fw_snap['us5y_1w_bp'])} 1W)" if fw_snap.get("us5y_1w_bp") is not None else ""
                r_bits.append(f"5Y UST **{fw_snap['us5y']:.2f}%**{d5}")
            if fw_snap.get("us10y") is not None:
                d10 = f" ({fmt_chg(fw_snap['us10y_1w_bp'])} 1W)" if fw_snap.get("us10y_1w_bp") is not None else ""
                r_bits.append(f"10Y UST **{fw_snap['us10y']:.2f}%**{d10}")
            if fw_snap.get("real_10y") is not None:
                r_bits.append(f"10Y Real **{fw_snap['real_10y']:.2f}%**")
            if rates_vol and rates_vol.get("move") is not None and not rates_vol.get("stale"):
                mv_d = f" ({rates_vol['chg_1w']:+.2f} 1W)" if rates_vol.get("chg_1w") is not None else ""
                r_bits.append(f"MOVE **{rates_vol['move']:.2f}**{mv_d}")
            if fw_snap.get("regime"):
                r_bits.append(f"Regime `{fw_snap['regime']}`")
            if fw_snap.get("real_rate_squeeze"):
                r_bits.append("⚠️ **REAL-RATE REFI SQUEEZE**")
            lines.append(f"- **All-In Funding Rate Decomposition ({fw_snap.get('date', 'latest')}):** " + " · ".join(r_bits))
        elif rates_vol and rates_vol.get("move") is not None:
            mv_d = f" ({rates_vol['chg_1w']:+.2f} 1W)" if rates_vol.get("chg_1w") is not None else ""
            lines.append(f"- **Rates Volatility (`MOVE`, {rates_vol.get('date', 'latest')}):** **{rates_vol['move']:.2f}**{mv_d}")

        if gpu_meta.get("stale"):
            lines.append(
                f"- **GPU Collateral Clearing (`gpu-rent-history.csv`):** _Stale (>{CROSS_CONTEXT_MAX_AGE_DAYS}d, last {gpu_meta.get('date', '?')}) — excluded from active score_"
            )
        elif gpu_snap.get("settle_h100") is not None or gpu_snap.get("settle_b200") is not None:
            g_bits: List[str] = []
            d_src = gpu_snap.get("drift_source", "daily_settle" if (gpu_snap.get("settle_h100_drift_pct") is not None or gpu_snap.get("settle_b200_drift_pct") is not None) else "none")
            has_dr = bool(gpu_snap.get("has_drift", d_src != "none"))
            b200_dr = gpu_snap.get("settle_b200_drift_pct")
            h100_dr = gpu_snap.get("settle_h100_drift_pct")
            if gpu_snap.get("settle_b200") is not None:
                if b200_dr is not None:
                    dr = f" ({b200_dr:+.1f}% settle)"
                elif gpu_snap.get("index_b200_drift_pct") is not None:
                    dr = f" ({gpu_snap['index_b200_drift_pct']:+.1f}% idx MoM)"
                else:
                    dr = ""
                g_bits.append(f"Settle B200 **${gpu_snap['settle_b200']:.2f}/hr**{dr}")
            if gpu_snap.get("settle_h100") is not None:
                if h100_dr is not None:
                    dr = f" ({h100_dr:+.1f}% settle)"
                elif gpu_snap.get("index_h100_drift_pct") is not None:
                    dr = f" ({gpu_snap['index_h100_drift_pct']:+.1f}% idx MoM)"
                else:
                    dr = ""
                g_bits.append(f"Settle H100 **${gpu_snap['settle_h100']:.2f}/hr**{dr}")
            if gpu_snap.get("coreweave_h100") is not None and gpu_snap.get("crwv_h100_prem_pct") is not None:
                g_bits.append(f"CRWV H100 **${gpu_snap['coreweave_h100']:.2f}** ({gpu_snap['crwv_h100_prem_pct']:+.0f}% vs settle)")
            if gpu_snap.get("list_to_settle_impairment"):
                worst_lts = gpu_snap.get("worst_list_to_settle_pct")
                lts_s = f"{worst_lts:+.1f}%" if worst_lts is not None else "<=-30%"
                g_bits.append(f"⚠️ **COLLATERAL IMPAIRMENT RISK (List→Settle {lts_s} <= -30%)**")
            elif not has_dr:
                g_bits.append("Drift N/A (<5d settle history) — collateral trend unconfirmed")
            elif gpu_snap.get("collateral_impairment"):
                g_bits.append("⚠️ **COLLATERAL IMPAIRMENT RISK (rental drift <= -8%)**")
            elif d_src == "market_index":
                g_bits.append("Market index trend constructive (settle history <5d; using `gpu-market-index.csv` fallback)")
            else:
                g_bits.append("Unit economics stable — spread moves reflect balance-sheet/hedging rather than GPU-rate collapse")
            lines.append(f"- **Neocloud GPU Collateral Coverage ({gpu_snap.get('date', 'latest')}):** " + " · ".join(g_bits))
        lines.append("")

    # Dynamic portfolio read-across
    crwv_b5_str = fmt_bp(crwv_5y_eff)
    orcl_b5_str = fmt_bp(orcl_5y_eff)
    orcl_b10_str = fmt_bp(orcl_10y_eff)
    hyp_b5_str = fmt_bp(bond_data["hyp_5y_latest"]["g_spread_bp"]) if bond_data and bond_data.get("hyp_5y_latest") else "—"
    hyp_b10_str = fmt_bp(bond_data["hyp_10y_latest"]["g_spread_bp"]) if bond_data and bond_data.get("hyp_10y_latest") else "—"

    hyp_cds_latest_vals = [
        ds["latest"]["spread_bp"]
        for ds in (cds_by_tkr["META"], cds_by_tkr["GOOG"], cds_by_tkr["AMZN"], cds_by_tkr["MSFT"])
        if ds.get("latest") and ds["latest"].get("spread_bp") is not None
    ]
    hyp_cds_range = (
        f"{min(hyp_cds_latest_vals):.0f}–{max(hyp_cds_latest_vals):.0f} bp"
        if hyp_cds_latest_vals
        else "—"
    )
    slope_note = (
        f" (`5s10s` slope **{fmt_chg(orcl_5s10s)}** — {'positively sloped, multi-year CapEx overhang rather than immediate refi crisis' if orcl_5s10s > 0 else '**inverted — acute near-term refi stress**'})"
        if orcl_5s10s is not None
        else ""
    )
    ford_comp = f" (and **{fmt_chg(excess_orcl_ford)}** wider than non-AI BBB-/BB+ benchmark `Ford`)" if excess_orcl_ford is not None else ""
    eco_read = f" · Power IPP Avg **{fmt_bp(power_ipp_avg_bp)}** · DC REIT Avg **{fmt_bp(dc_reit_avg_bp)}**" if (power_ipp_avg_bp is not None or dc_reit_avg_bp is not None) else ""
    bdc_read = f" (`OBDC − ARCC` **{fmt_chg(obdc_arcc_spread)}**)" if obdc_arcc_spread is not None else ""

    lines += [
        "### Portfolio Read-Across (`NBIS`, `EROC`, `BE`)",
        "",
        f"- **Neocloud vs. Hyperscaler Spread (`NBIS`):** `CRWV` trades at **{fmt_bp(c_bp)}** in 5Y CDS and **{crwv_b5_str}** in 5Y HoldCo cash bonds vs. hyperscalers at **{hyp_cds_range}** CDS (**{hyp_b5_str}** 5Y / **{hyp_b10_str}** 10Y bond avg). Stress remains concentrated in leveraged neocloud/private-credit balance sheets rather than core hyperscaler demand. Tightening in `CRWV` below **1,000 bp** and bond price > **88–90** removes neocloud multiple overhang.",
        f"- **AI Data Center & Power Offtakers (`BE`, `EROC`):** `ORCL` trades at **{fmt_bp(o_bp)}** in 5Y CDS{ford_comp} and **{orcl_b5_str}** 5Y / **{orcl_b10_str}** 10Y in cash bonds{slope_note}{eco_read}. Watch **300 bp** (normalization) vs. **400 bp** (acute fallen-angel stress) and track `OWL`/`OBDC`/`BIZD`{bdc_read} for private-credit SPV funding capacity.",
        "",
    ]

    # Tauric Credit & Financing Risk Radar for CRWV & ORCL (optional via TAURIC_API_KEY)
    issuer_labels = {"CRWV": "CoreWeave", "ORCL": "Oracle"}
    active_theses = [(t, tauric_theses[t]) for t in TAURIC_CREDIT_THESIS_TICKERS if tauric_theses.get(t)]
    if active_theses:
        lines += [
            "### Tauric Credit & Financing Risk Radar (`CRWV` & `ORCL`)",
            "",
        ]
        for tkr, th in active_theses:
            t_dt = th.get("generated_at", "")[:10] or "latest"
            stale_th = f" `[STALE {th.get('age_days', '?')}d]`" if th.get("stale") else ""
            name = issuer_labels.get(tkr, tkr)
            if th.get("narrative"):
                lines.append(f"**{name} (`{tkr}`) Live Thesis ({t_dt}){stale_th}:** {th['narrative']}")
            else:
                lines.append(f"**{name} (`{tkr}`) Risk Radar ({t_dt}){stale_th}:**")
            risks = th.get("risks") or []
            if risks:
                lines.append("")
                lines.append(f"**{tkr} Key Credit & Execution Risks:**")
                for r in risks[:3]:
                    lines.append(f"- {r}")
            catalysts = th.get("catalysts") or []
            if catalysts:
                lines.append("")
                lines.append(f"**{tkr} Upcoming Catalysts:**")
                for c in catalysts[:2]:
                    lines.append(f"- {c}")
            lines.append("")

    # Credit News & Catalysts
    lines += ["### Recent AI Credit & Debt Headlines (<=30d)", ""]
    if news:
        for item in news:
            title_safe = item["title"].replace("[", "(").replace("]", ")")
            date_prefix = f"`{item['date']}` " if item.get("date") else ""
            tag_prefix = f"`{item['tag']}` " if item.get("tag") else ""
            lines.append(f"- {date_prefix}{tag_prefix}[{title_safe}]({item['link']}) — _{item['source']}_")
    else:
        lines.append("- _No new AI credit headlines fetched in the last 30 days._")

    lines += [""]
    lines += (
        render_feed_provenance_markdown(
            resolved_states,
            preferred_order=FEED_PROVENANCE_ORDER,
            heading="### Feed Provenance & Health",
        )
        .rstrip("\n")
        .splitlines()
    )
    lines += [""]
    lines += build_coverage_boundary(
        tauric_oas_active=bool(tauric_credit and tauric_credit.get("tiers_bp")),
        tauric_thesis_active=bool(active_theses),
        sec_debt_active=bool(sec_filings is not None and resolved_states.get("sec_edgar_debt", {}).get("status") != "unavailable"),
        xbrl_active=bool(xbrl_fundamentals),
        ecosystem_bonds_active=bool(bonds_eco and any(b.get("latest") for b in bonds_eco.values())),
    )
    lines += [
        "",
        "---",
        f"_Generated at {now_utc.strftime('%Y-%m-%d %H:%M UTC')} · Sources: [Gloom Data]({GLOOM_URLS['ORCL']}) (5Y CDS: ORCL, CRWV, F, META, GOOG, AMZN, MSFT, SFTBY, NVDA, AVGO), [FINRA TRACE](https://www.finra.org/finra-data/fixed-income/corp-and-agency) (2Y/3.5Y/5Y/10Y, Conv, Power IPP, DC REIT & BDC cash bonds), [U.S. Treasury](https://home.treasury.gov/resource-center/data-chart-center/interest-rates/TextView?type=daily_treasury_yield_curve) (par yield curve), Finviz (Credit-Equity & Short-Float/SPV/Power tape), [SEC EDGAR](https://www.sec.gov/edgar) (T+0 debt/shelf filings & audited XBRL balance sheets), Local FedWatch/GPU CSVs, Tauric API (optional corporate OAS ladder/history, MOVE & issuer theses), Google News RSS._",
    ]
    return lines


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
    bizd_sma200, bizd_ytd, bizd_dd_52w = parse_float(bizd_m.get("sma200")), parse_float(bizd_m.get("perfYtd")), parse_float(bizd_m.get("high52w"))
    bizd_stressed = bool(
        (bizd_sma200 is not None and bizd_sma200 <= -3.0)
        or (bizd_ytd is not None and bizd_ytd <= -10.0)
        or (bizd_dd_52w is not None and bizd_dd_52w <= -15.0)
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
    hysteresis_note = ""
    if history_rows:
        hy_entries: List[Tuple[str, int, Optional[float]]] = []
        for r in sorted(history_rows, key=lambda x: str(x.get("date") or "")):
            rd = str(r.get("date") or "").strip()[:10]
            if not rd or rd >= latest_date:
                continue
            rk = _credit_directive_rank(str(r.get("desk_directive") or ""))
            if rk is None:
                continue
            hy_entries.append((rd, rk, parse_float(r.get("credit_stress_score"))))
        cur_rk = _credit_directive_rank(scorecard["directive"])
        fast_dr = (
            regime in ("ACUTE STRESS", "HYPERSCALER CONTAGION", "DATA UNAVAILABLE", "PARTIAL DATA / VERIFY CDS")
            or scorecard.get("transmission_stage") == "SYSTEMIC HYPERSCALER CONTAGION"
        )
        if cur_rk is not None:
            band_cutoffs = {4: 3.0, 3: 1.0, 2: -2.0, 1: -5.0}
            hy = evaluate_hysteresis(
                hy_entries,
                cur_rk,
                float(scorecard["score"]),
                band_cutoff=band_cutoffs.get(cur_rk),
                band_cutoffs=band_cutoffs,
                fast_derisk=fast_dr,
                confirm_sessions=2,
            )
            hysteresis_note = f"`{hy['status']}`"
            if hy.get("freeze_adds") and not fast_dr:
                hysteresis_note += " (no net-new AI credit/neocloud adds until confirmed)"
        elif regime in ("DATA UNAVAILABLE", "PARTIAL DATA / VERIFY CDS") or "HOLD / VERIFY" in scorecard["directive"].upper():
            hysteresis_note = "`FAST DE-RISK (T+0)` (credit feeds incomplete — hold prior cap, freeze adds)"

    lines: List[str] = []
    lines.extend(
        _render_aic_scorecard_and_barometers(
            now_hkt=now_hkt, regime=regime, regime_note=regime_note,
            excess_orcl_ford=excess_orcl_ford, crwv_orcl_prem=crwv_orcl_prem,
            obdc_arcc_spread=obdc_arcc_spread, f_bp=f_bp, o_bp=o_bp, c_bp=c_bp,
            scorecard=scorecard, hyp5_bp=hyp5_bp, gev_5y_bp=gev_5y_bp,
            power_ipp_avg_bp=power_ipp_avg_bp, dc_reit_avg_bp=dc_reit_avg_bp,
            o_latest=o_latest, c_latest=c_latest, f_latest=f_latest,
            o_met=o_met, c_met=c_met, f_met=f_met, disc_rate=disc_rate,
            hysteresis_note=hysteresis_note,
        )
    )
    lines.extend(
        _render_aic_trace_bonds(
            bond_data=bond_data, series_map=series_map, hyp_basis=hyp_basis,
            hyp_basis_n=hyp_basis_n, max_basis_lag=max_basis_lag,
            xbrl_fundamentals=xbrl_fundamentals, bonds_eco=bonds_eco,
            power_ipp_avg_bp=power_ipp_avg_bp, dc_reit_avg_bp=dc_reit_avg_bp,
            obdc_arcc_spread=obdc_arcc_spread,
        )
    )
    lines.extend(
        _render_aic_oas_and_chart(
            tauric_credit=tauric_credit, hist_by_col=hist_by_col,
            o_bp=o_bp, c_bp=c_bp, orcl_5y_eff=orcl_5y_eff, crwv_5y_eff=crwv_5y_eff,
            o_met=o_met, c_met=c_met, hyp5_bp=hyp5_bp, chart_url=chart_url,
        )
    )
    lines.extend(
        _render_aic_equity_xbrl_sec(
            market_proxies=market_proxies, o_bp=o_bp, c_bp=c_bp, crwv_bond_px=crwv_bond_px,
            o_met=o_met, c_met=c_met, obdc_5y_bp=obdc_5y_bp, obdc_arcc_spread=obdc_arcc_spread,
            bonds_eco=bonds_eco, xbrl_fundamentals=xbrl_fundamentals, sec_filings=sec_filings,
        )
    )
    lines.extend(
        _render_aic_peers_and_tapes(
            peers=peers, peer_by_tkr=peer_by_tkr, series_map=series_map,
            cds_by_tkr=cds_by_tkr, hist_by_col=hist_by_col, ref_date=ref_date,
            f_met=f_met, bond_data=bond_data,
        )
    )
    lines.extend(
        _render_aic_upstream_and_tail(
            now_utc=now_utc, uctx=uctx, fw_snap=fw_snap, rates_vol=rates_vol,
            bond_data=bond_data, cds_by_tkr=cds_by_tkr, o_bp=o_bp, c_bp=c_bp,
            crwv_5y_eff=crwv_5y_eff, orcl_5y_eff=orcl_5y_eff, orcl_10y_eff=orcl_10y_eff,
            orcl_5s10s=orcl_5s10s, excess_orcl_ford=excess_orcl_ford,
            power_ipp_avg_bp=power_ipp_avg_bp, dc_reit_avg_bp=dc_reit_avg_bp,
            obdc_arcc_spread=obdc_arcc_spread, tauric_credit=tauric_credit,
            tauric_theses=tauric_theses, news=news, resolved_states=resolved_states,
            sec_filings=sec_filings, xbrl_fundamentals=xbrl_fundamentals, bonds_eco=bonds_eco,
        )
    )
    return "\n".join(lines) + "\n"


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
    def _fetch_gloom_group() -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]]]:
        fs: Dict[str, Dict[str, Any]] = {}
        return fetch_all_gloom_cds(ALL_CDS_ISSUERS, ref_date=mkt_date, feed_states=fs), fs

    def _fetch_finra_group() -> Tuple[Optional[Dict], Dict[str, Dict[str, Any]]]:
        fs: Dict[str, Dict[str, Any]] = {}
        bond_data: Optional[Dict] = None
        try:
            bond_data = fetch_finra_bond_spreads(now_utc, feed_states=fs)
        except Exception as exc:
            reason, retryable = _classify_fetch_error(exc)
            fs["finra_trace"] = make_feed_state(
                "FINRA TRACE (`Cash Bonds`)",
                "unavailable",
                reason=reason,
                retryable=retryable,
            )
            print(f"[warn] FINRA TRACE / Treasury bond spread fetch failed: {exc}", file=sys.stderr)
        return bond_data, fs

    def _fetch_finviz_group() -> Tuple[Dict[str, Dict[str, str]], Dict[str, Dict[str, Any]]]:
        fs: Dict[str, Dict[str, Any]] = {}
        return fetch_credit_equity_proxies(feed_states=fs), fs

    def _fetch_sec_group() -> Tuple[Any, Any, Dict[str, Dict[str, Any]]]:
        fs: Dict[str, Dict[str, Any]] = {}
        sec_filings = fetch_sec_debt_filings(mkt_date, user_agent=cfg.sec_user_agent, feed_states=fs)
        sec_xbrl = fetch_sec_xbrl_fundamentals(SEC_DEBT_ISSUERS, user_agent=cfg.sec_user_agent, feed_states=fs)
        return sec_filings, sec_xbrl, fs

    def _fetch_tauric_group() -> Dict[str, Tuple[Any, Dict[str, Dict[str, Any]]]]:
        tasks: Dict[str, Any] = {
            "credit": lambda: _run_with_fs(
                fetch_tauric_credit_spreads,
                cfg.tauric_api_key,
                ref_date=mkt_date,
                existing_history=existing_history,
            ),
            "move": lambda: (fetch_tauric_move(cfg.tauric_api_key, ref_date=mkt_date), {}),
        }
        for tkr in TAURIC_CREDIT_THESIS_TICKERS:
            tasks[f"thesis:{tkr}"] = (
                lambda t=tkr: _run_with_fs(fetch_tauric_credit_thesis, t, cfg.tauric_api_key, ref_date=mkt_date)
            )
        return run_parallel(tasks, max_workers=4)

    def _run_with_fs(fn: Any, *args: Any, **kwargs: Any) -> Tuple[Any, Dict[str, Dict[str, Any]]]:
        fs: Dict[str, Dict[str, Any]] = {}
        return fn(*args, feed_states=fs, **kwargs), fs

    def _fetch_news_group() -> Tuple[Any, Dict[str, Dict[str, Any]]]:
        fs: Dict[str, Dict[str, Any]] = {}
        return fetch_credit_news(limit=8, ref_date=mkt_date, max_age_days=30, feed_states=fs), fs

    fetched = run_parallel(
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
    series_map, fs_gloom = fetched["gloom"]
    peers = (
        series_map.get("CRWV", {}).get("peers")
        or series_map.get("ORCL", {}).get("peers")
        or []
    )
    bond_data, fs_finra = fetched["finra"]
    market_proxies, fs_finviz = fetched["finviz"]
    sec_filings, sec_xbrl, fs_sec = fetched["sec"]
    tauric_res = fetched["tauric"]
    tauric_credit, fs_t_credit = tauric_res["credit"]
    rates_vol, fs_t_move = tauric_res["move"]
    tauric_theses: Dict[str, Dict[str, Any]] = {}
    fs_t_theses: List[Dict[str, Dict[str, Any]]] = []
    for tkr in TAURIC_CREDIT_THESIS_TICKERS:
        th, fs_th = tauric_res[f"thesis:{tkr}"]
        fs_t_theses.append(fs_th)
        if th:
            tauric_theses[tkr] = th
    news, fs_news = fetched["news"]

    fs_upstream: Dict[str, Dict[str, Any]] = {}
    upstream_context = load_upstream_macro_context(
        cfg.fedwatch_csv_path,
        cfg.gpu_csv_path,
        gpu_index_csv=cfg.gpu_index_csv_path,
        ref_date=mkt_date,
        feed_states=fs_upstream,
    )

    for sub_fs in (fs_gloom, fs_finra, fs_finviz, fs_sec, fs_upstream, fs_t_credit, fs_t_move, *fs_t_theses, fs_news):
        feed_states.update(sub_fs)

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
    Path(args.output).write_text(md, encoding="utf-8")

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
