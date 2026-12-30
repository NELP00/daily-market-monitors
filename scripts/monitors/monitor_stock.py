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
import email.utils
import html as html_lib
import json
import math
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts.common.analytics import compute_ohlcv_core, compute_percentile, evaluate_hysteresis
from scripts.common.csv_history import write_csv_rows
from scripts.common.errors import is_http_auth_or_blocked
from scripts.common.feed_state import classify_fetch_error as _common_classify_fetch_error
from scripts.common.feed_state import make_feed_state, render_feed_provenance_markdown
from scripts.common.html_parsers import extract_finviz_snapshot_cells as _common_extract_finviz_snapshot_cells
from scripts.common.html_parsers import parse_finviz_screener_html as _common_parse_finviz_screener_html
from scripts.common.http import http_get_bytes as _common_http_get_bytes
from scripts.common.http import run_parallel
from scripts.common.http import send_webhook as _common_send_webhook
from scripts.common.parsing import clean_text as _common_clean_text
from scripts.common.parsing import parse_float as _common_parse_float
from scripts.common.parsing import safe_median
from scripts.common.tauric import TAURIC_MAX_BYTES
from scripts.common.tauric import parse_tauric_http_error as _common_parse_tauric_http_error
from scripts.common.tauric import tauric_http_get as _common_tauric_http_get
from scripts.common.time_utils import HKT, iso_date_age_days, us_market_date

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
CROSS_CONTEXT_MAX_AGE_DAYS = 7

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

CATALYST_RULES: list[tuple[str, re.Pattern[str]]] = [
    (
        "EARNINGS",
        re.compile(
            r"\b(earnings|eps|revenue|guidance|quarter|q[1-4]|fy\d{2,4}|results|beat|miss|arr|run-rate)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "CAPACITY / DC",
        re.compile(
            r"\b(data\s*center|capacity|megawatt|gigawatt|\d+\s*(?:mw|gw)\b|\bmw\b|\bgw\b|vineland|missouri|alabama|finland|pennsylvania|west\s*texas|delay|buildout|capex|cluster|gpu|blackwell|rubin|gb200|gb300|b200|b300|h200|supercomput|microgrid|bridge\s*power|onsite\s*power|behind[\s-]the[\s-]meter|modular\s*power|natural\s*gas|generator|turbine|ercot|pjm|ferc|interconnection|substation|utility\s*tariff|air[\s-]quality|permit|grid|fuel\s*cell|solid\s*oxide|nuclear|smr|cowos|hbm\d?|asic|xpu|nvlink|tomahawk|tape[\s-]?out)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "CONTRACTS",
        re.compile(
            r"\b(contract|agreement|deal|partnership|backlog|rpo|sovereign|supply\s*agreement|offtake|ppa|power\s*purchase|hyperscaler|customer\s+win|purchase\s+order)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "SOTP / ASSETS",
        re.compile(
            r"\b(clickhouse|avride|toloka|tripleten|non-core|subsidiary|spin-?off|monetiz|stake\s+sale|autonomous\s+vehicle|robotaxi)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "ANALYST",
        re.compile(
            r"\b(upgrade|downgrade|price\s*target|rating|analyst|cantor|goldman|morgan|jpmorgan|jefferies|mizuho|outperform|overweight|underweight|neutral|buy\s*rating|sell\s*rating|top\s+(?:\d{4}\s+)?(?:long|short)\s+idea)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "FINANCING",
        re.compile(
            r"\b(financing|debt|bond|convertible|capped\s*call|prepayment|offering|dilution|credit\s*facility|asset-backed|abs|warehouse\s*facility|loan|doe\s*loan|48e|45y|tax\s*credit|capital\s*raise|ipo|shelf|atm|lock[\s-]?up)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "REGULATORY / EXPORT",
        re.compile(
            r"\b(export\s+control|export\s+ban|export\s+curb|export\s+restriction|commerce\s+department|\bbis\b|tariff|sanction|smuggl|diversion|\bdoj\b|antitrust|subpoena|megaspeed|location\s+verification|china\s+(?:ban|curb|restriction)|rare\s+earth|chip\s+(?:curb|ban|restriction)|blacklist|entity\s+list)\b",
            re.IGNORECASE,
        ),
    ),
]

NOISE_PATTERN = re.compile(
    r"([A-Z]{2,5}\d{6}[CP]\d{8}"
    r"|interactive\s+stock\s+chart"
    r"|stock\s+price,\s*news,\s*quote\s*(?:&|and)\s*history"
    r"|tokenized\s+stock\b|live\s+price,\s*market\s+cap\s*(?:&|and)\s*chart"
    r"|2x\s+(?:long|short)\s+[a-z0-9]+\s+daily\s+etf"
    r"|options\s+chain"
    r"|seasonal\s+returns\s+chart"
    r"|top\s+[a-z\s]+\s+competitors\s+\d{4}"
    r"|stock\s+analysis\s*-\s*simply\s+wall\s+st"
    r"|what\s+is\s+driving\s+fresh\s+attention\s+now\??\s*-\s*simply\s+wall\s+st"
    r"|stocks\s+to\s+(?:add\s+to\s+your\s+watchlist|research)\b.*-\s*marketbeat"
    r"|breaks?\s+below\s+\$[\d.]+\s+support\s*-\s*stock\s+traders\s+daily"
    r"|investigation\s+alert\b"
    r"|shareholder\s+(?:alert|notice|investigation|class\s+action)\b"
    r"|class\s+action\s+(?:lawsuit|alert|reminder|deadline)\b"
    r"|reminds\s+investors\s+of\s+(?:class\s+action|deadline|securities\s+fraud)\b"
    r"|encourages\s+investors\s+with\s+losses\b"
    r"|investors\s+who\s+lost\s+money\b"
    r"|loss\s+recovery\s+deadline\b"
    r"|\b(?:portnoy\s+law|pomerantz\s+law|rosen\s+law|glancy\s+prongay|schall\s+law|bronstein,\s+gewirtz|kahn\s+swick|levi\s*&\s*korsinsky|hagens\s+berman|robbins\s+geller|faruqi\s*&\s*faruqi)\b"
    r"|portnoy\s*-\s*(?:globenewswire|accesswire|pr\s+newswire|business\s+wire)\b)",
    re.IGNORECASE,
)

TICKER_EXCLUDE_PATTERNS: dict[str, re.Pattern[str]] = {
    "RKT": re.compile(
        r"\b(reckitt|benckiser|lse:\s*rkt|dettol|durex|lysol|enfamil|spacex|starship|blue\s+origin|nasa|amazon\s+leo|launch\s+vehicle|orbital|reusability|artemis|missile)\b",
        re.IGNORECASE,
    ),
    "EROC": re.compile(
        r"\b(race\s+of\s+champions|formula\s*1|\bf1\b|vettel|loeb|motorsport|esports|sim\s+racing)\b",
        re.IGNORECASE,
    ),
    "BE": re.compile(r"\b(be\.ne|belgium)\b", re.IGNORECASE),
}

TICKER_ENTITY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "NVDA": ("nvidia", "jensen huang", "blackwell", "rubin", "cuda", "hopper", "gb200", "gb300", "b200", "b300", "h200", "h100", "nvlink", "megaspeed"),
    "AVGO": ("broadcom", "hock tan", "vmware", "tomahawk", "jericho", "xpu"),
    "NBIS": ("nebius", "arkady volozh", "avride", "clickhouse", "toloka"),
    "BE": ("bloom energy", "kr sridhar", "solid oxide"),
    "EROC": ("enerock", "erock"),
    "RKT": ("rocket companies", "rocket mortgage", "redfin", "mr. cooper"),
}

ROUNDUP_HEADLINE_RE = re.compile(
    r"\b(magnificent\s+seven|mag\s*7|names?\s+\d+\s+(?:stock|ai|tech)\s+(?:trades?|picks?|stocks?)|top\s+\d+\s+(?:ai|tech|semiconductor|chip)?\s*stocks?|best\s+\d+\s+stocks?|\d+\s+stocks?\s+to\s+(?:buy|watch|avoid)|which\s+corners\s+of\s+tech|invesco\s+.*fund|fidelity\s+.*fund|mutual\s+fund\s+commentary|quarterly\s+commentary|portfolio\s+commentary|etf\s+spotlight)\b",
    re.IGNORECASE,
)


def http_get(url: str, timeout: int = 12, user_agent: str = USER_AGENT) -> bytes:
    return _common_http_get_bytes(
        url,
        timeout=timeout,
        user_agent=user_agent,
        accept="application/json, application/xml, text/xml, text/html, text/csv, */*",
    )


FORM_DESCRIPTIONS: dict[str, str] = {
    "8-K": "Current Report / Material Event (8-K)",
    "8-K/A": "Current Report Amendment (8-K/A)",
    "10-Q": "Quarterly Report (10-Q)",
    "10-Q/A": "Quarterly Report Amendment (10-Q/A)",
    "10-K": "Annual Report (10-K)",
    "10-K/A": "Annual Report Amendment (10-K/A)",
    "6-K": "Current Report / Material Event (6-K)",
    "20-F": "Annual Report (20-F)",
    "20-F/A": "Annual Report Amendment (20-F/A)",
    "4": "Insider Transaction (Form 4)",
    "4/A": "Insider Transaction Amendment (Form 4/A)",
    "3": "Initial Insider Ownership (Form 3)",
    "144": "Notice of Proposed Insider Sale (Form 144)",
    "144/A": "Proposed Insider Sale Amendment (Form 144/A)",
    "SC 13G": "Passive >=5% Shareholder Filing (13G)",
    "SC 13G/A": "Passive >=5% Shareholder Update (13G/A)",
    "SCHEDULE 13G": "Passive >=5% Shareholder Filing (13G)",
    "SCHEDULE 13G/A": "Passive >=5% Shareholder Update (13G/A)",
    "SC 13D": "Activist >=5% Shareholder Filing (13D)",
    "SC 13D/A": "Activist >=5% Shareholder Update (13D/A)",
    "SCHEDULE 13D": "Activist >=5% Shareholder Filing (13D)",
    "SCHEDULE 13D/A": "Activist >=5% Shareholder Update (13D/A)",
    "S-1": "Registration Statement (S-1)",
    "S-1/A": "Registration Statement Amendment (S-1/A)",
    "F-3": "Shelf Registration Statement (F-3)",
    "F-3ASR": "Automatic Shelf Registration (F-3ASR)",
    "424B4": "Final Prospectus (424B4)",
    "424B5": "Prospectus / Offering Supplement (424B5)",
    "S-8": "Employee Equity Plan Registration (S-8)",
}

FORM4_TX_VERBS: dict[str, str] = {
    "P": "bought",
    "S": "sold",
    "A": "acquired/granted",
    "D": "disposed to issuer",
    "F": "withheld for tax",
    "M": "exercised",
    "G": "gifted",
    "C": "converted",
    "J": "other transfer (J)",
    "K": "equity swap (K)",
    "W": "by will/descent (W)",
    "X": "exercised ITM (X)",
    "I": "discretionary plan (I)",
    "L": "small acquisition (L)",
}

SEC_8K_ITEMS: dict[str, str] = {
    "1.01": "Material Agreement",
    "1.02": "Termination of Material Agreement",
    "1.03": "Bankruptcy/Receivership",
    "1.05": "Cybersecurity Incident",
    "2.01": "Acquisition/Disposition of Assets",
    "2.02": "Results of Operations",
    "2.03": "Direct Financial Obligation",
    "2.04": "Triggering Debt Acceleration",
    "2.05": "Exit/Disposal Costs",
    "2.06": "Material Impairment",
    "3.01": "Delisting/Listing Notice",
    "3.02": "Unregistered Equity Sales",
    "3.03": "Material Security Rights Mod",
    "4.01": "Auditor Change",
    "4.02": "Non-Reliance on Financials",
    "5.01": "Change in Control",
    "5.02": "Officer/Director Change",
    "5.03": "Bylaws/Charter Amendment",
    "5.07": "Shareholder Vote Results",
    "7.01": "Reg FD Disclosure",
    "8.01": "Other Events",
    "9.01": "Financial Statements & Exhibits",
}

MATERIAL_DILUTION_FORMS: set[str] = {
    "S-3", "S-3ASR", "F-3", "F-3ASR", "424B4", "424B5", "S-1", "S-1/A", "F-1", "F-1/A",
}
ROUTINE_EQUITY_FORMS: set[str] = {"S-8", "S-8 POS"}


def describe_sec_form(form: str, fallback_desc: str = "") -> str:
    key = form.strip().upper()
    if key in FORM_DESCRIPTIONS:
        return FORM_DESCRIPTIONS[key]
    return fallback_desc.strip() or f"SEC Form {form}"


def _strip_sec_xsl_prefix(url: str) -> str:
    """Normalize SEC XSL-wrapped XML URLs (e.g. .../xslF345X05/form4.xml -> .../form4.xml)."""
    if not url:
        return url
    return re.sub(r"/xsl[^/]+/([^/]+\.xml)$", r"/\1", url, flags=re.IGNORECASE)


def pick_readable_sec_url(report_url: str, filing_url: str) -> str:
    """Prefer human-readable HTML pages over raw .xml files."""
    if report_url and not report_url.lower().endswith(".xml"):
        return report_url
    if filing_url:
        return filing_url
    return report_url


def _xml_find_text(root: ET.Element, local_name: str) -> str:
    for elem in root.iter():
        if elem.tag.split("}")[-1] == local_name and elem.text and elem.text.strip():
            return elem.text.strip()
    return ""


def _xml_find_first_text(root: ET.Element, local_names: tuple[str, ...]) -> str:
    for name in local_names:
        val = _xml_find_text(root, name)
        if val:
            return val
    return ""


def _xml_find_direct_text(parent: ET.Element, path_tags: list[str]) -> str:
    cur: ET.Element | None = parent
    for tag in path_tags:
        if cur is None:
            return ""
        nxt = None
        for child in cur:
            if child.tag.split("}")[-1] == tag:
                nxt = child
                break
        cur = nxt
    return (cur.text or "").strip() if cur is not None else ""


def _parse_float(val: Any) -> float | None:
    return _common_parse_float(val, strip_tokens=(",", "$", "%"))


def parse_form4_xml(xml_bytes: bytes) -> dict[str, Any]:
    """Parse SEC Form 4 XML into structured insider metrics + plain-English summary.

    Normative spec: docs/specs/stock/sec-filings.md §2.
    CRITICAL: `post_common_shares` is read EXCLUSIVELY from `<nonDerivativeTransaction>` /
    `<nonDerivativeHolding>` so derivative conversions (`0` remaining units) NEVER overwrite
    common stock holdings.
    """
    root = ET.fromstring(xml_bytes)
    owner = _xml_find_text(root, "rptOwnerName")
    role = _xml_find_text(root, "officerTitle")
    if not role:
        if _xml_find_text(root, "isDirector") in ("1", "true", "True"):
            role = "Director"
        elif _xml_find_text(root, "isTenPercentOwner") in ("1", "true", "True"):
            role = "10% Owner"
    actor = f"{owner} ({role})" if (owner and role) else (owner or "Insider")

    aff_10b5 = _xml_find_text(root, "aff10b5One").strip().lower()
    is_10b5_1 = aff_10b5 in ("1", "true", "yes")

    totals: dict[str, dict[str, float]] = {}
    non_deriv_post_shares: float | None = None
    non_deriv_holding_shares: float | None = None
    deriv_post_shares: float = 0.0
    open_market_sale_shares = 0.0
    open_market_sale_usd = 0.0
    open_market_buy_shares = 0.0
    open_market_buy_usd = 0.0
    tx_codes: list[str] = []

    for elem in root.iter():
        tag = elem.tag.split("}")[-1]
        if tag == "nonDerivativeHolding":
            h_post = _parse_float(
                _xml_find_direct_text(elem, ["postTransactionAmounts", "sharesOwnedFollowingTransaction", "value"])
            )
            if h_post is not None:
                non_deriv_holding_shares = h_post
            continue
        if tag == "derivativeHolding":
            dh_post = _parse_float(
                _xml_find_direct_text(elem, ["postTransactionAmounts", "sharesOwnedFollowingTransaction", "value"])
            )
            if dh_post is not None and dh_post > 0:
                deriv_post_shares += dh_post
            continue
        if tag not in ("nonDerivativeTransaction", "derivativeTransaction"):
            continue
        code = _xml_find_direct_text(elem, ["transactionCoding", "transactionCode"]).upper() or "T"
        ad_code = _xml_find_direct_text(
            elem, ["transactionAmounts", "transactionAcquiredDisposedCode", "value"]
        ).upper()
        shares = _parse_float(_xml_find_direct_text(elem, ["transactionAmounts", "transactionShares", "value"]))
        price = _parse_float(_xml_find_direct_text(elem, ["transactionAmounts", "transactionPricePerShare", "value"]))
        post = _parse_float(
            _xml_find_direct_text(elem, ["postTransactionAmounts", "sharesOwnedFollowingTransaction", "value"])
        )
        # INV-SEC-1: Only nonDerivativeTransaction updates post-transaction common stock holdings
        if tag == "nonDerivativeTransaction" and post is not None:
            non_deriv_post_shares = post
        elif tag == "derivativeTransaction" and post is not None and post > 0:
            deriv_post_shares += post

        if code not in tx_codes:
            tx_codes.append(code)

        if shares:
            bucket = totals.setdefault(code, {"shares": 0.0, "notional": 0.0, "priced_shares": 0.0})
            bucket["shares"] += shares
            notional = shares * price if (price is not None and price > 0) else 0.0
            if price is not None and price > 0:
                bucket["notional"] += notional
                bucket["priced_shares"] += shares
            if code == "S" and (not ad_code or ad_code == "D"):
                open_market_sale_shares += shares
                open_market_sale_usd += notional
            elif code == "P" and (not ad_code or ad_code == "A"):
                open_market_buy_shares += shares
                open_market_buy_usd += notional

    post_common = non_deriv_post_shares if non_deriv_post_shares is not None else non_deriv_holding_shares

    if not totals:
        summary = f"{actor} — ownership/equity report (no open-market share count listed)"
    else:
        parts: list[str] = []
        for code, stats in totals.items():
            verb = FORM4_TX_VERBS.get(code, f"transacted ({code})")
            sh_str = f"{stats['shares']:,.0f} shares"
            if stats["priced_shares"] > 0:
                avg_px = stats["notional"] / stats["priced_shares"]
                parts.append(f"{verb} {sh_str} @ ${avg_px:,.2f} (~${stats['notional']:,.0f})")
            else:
                parts.append(f"{verb} {sh_str}")
        summary = f"{actor} " + "; ".join(parts)
        if post_common is not None:
            if post_common == 0 and deriv_post_shares > 0:
                summary += f" (holds 0 Class A + {deriv_post_shares:,.0f} derivative/Up-C units after)"
            else:
                summary += f" (holds {post_common:,.0f} shares after)"
        if is_10b5_1:
            summary += " [10b5-1]"

    return {
        "owner": owner or "Insider",
        "role": role,
        "is_10b5_1": is_10b5_1,
        "open_market_sale_shares": open_market_sale_shares,
        "open_market_sale_usd": open_market_sale_usd,
        "open_market_buy_shares": open_market_buy_shares,
        "open_market_buy_usd": open_market_buy_usd,
        "post_common_shares": post_common,
        "post_derivative_shares": deriv_post_shares,
        "tx_codes": tx_codes,
        "summary": summary,
    }


def summarize_form4_xml(xml_bytes: bytes) -> str | None:
    return parse_form4_xml(xml_bytes).get("summary")


def summarize_13g_xml(xml_bytes: bytes, form: str = "13G") -> str | None:
    root = ET.fromstring(xml_bytes)
    holder = _xml_find_first_text(
        root, ("reportingPersonName", "filingPersonName", "nameOfReportingPerson")
    )
    if holder:
        holder = " ".join(holder.splitlines()[0].split()).rstrip(";")
    shares = _parse_float(
        _xml_find_first_text(
            root,
            (
                "reportingPersonBeneficiallyOwnedAggregateNumberOfShares",
                "aggregateAmountOwned",
                "amountBeneficiallyOwned",
                "aggregateAmount",
            ),
        )
    )
    pct = _parse_float(
        _xml_find_first_text(
            root,
            (
                "classPercent",
                "percentOfClass",
                "percentageOfClass",
                "percentOfClassRepresented",
            ),
        )
    )
    event_date = _xml_find_first_text(
        root, ("eventDateRequiresFilingThisStatement", "dateOfEvent", "eventDate")
    )

    if not holder and shares is None and pct is None:
        return None
    details: list[str] = []
    if shares is not None:
        details.append(f"{shares:,.0f} shares")
    if pct is not None:
        details.append(f"{pct:.1f}% stake")
    stake_str = " (" + ", ".join(details) + ")" if details else ""
    date_str = f" as of {event_date}" if event_date else ""
    stake_kind = "active/control stake" if "13D" in form.upper() else "passive stake"
    return f"{holder or 'Shareholder'} disclosed {stake_kind}{stake_str}{date_str}"


def summarize_form144_xml(xml_bytes: bytes) -> str | None:
    root = ET.fromstring(xml_bytes)
    seller = _xml_find_text(root, "nameOfPersonForWhoseAccountTheSecuritiesAreToBeSold")
    role = _xml_find_text(root, "relationshipToIssuer")
    units = _parse_float(_xml_find_text(root, "noOfUnitsSold"))
    mkt_val = _parse_float(_xml_find_text(root, "aggregateMarketValue"))
    sale_date = _xml_find_text(root, "approxSaleDate")
    plan_date = _xml_find_text(root, "planAdoptionDate")

    actor = f"{seller} ({role})" if (seller and role) else (seller or "Insider")
    parts: list[str] = []
    if units is not None:
        parts.append(f"{units:,.0f} shares")
    if mkt_val is not None:
        parts.append(f"~${mkt_val:,.0f}")
    amt_str = " (" + ", ".join(parts) + ")" if parts else ""
    date_str = f" around {sale_date}" if sale_date else ""
    plan_str = " [10b5-1 plan]" if plan_date else ""
    return f"{actor} filed notice to sell{amt_str}{date_str}{plan_str}"


def _extract_all_8k_item_codes(items: list[str] | None, text: str = "") -> list[str]:
    """Extract every unique SEC Form 8-K item code from metadata list and filing text (no truncation)."""
    codes: list[str] = []
    if items:
        for it in items:
            for part in str(it).split(","):
                c = part.strip()
                if c and c not in codes:
                    codes.append(c)
    if text:
        for m in re.finditer(r"\bItem\s+(\d\.\d\d)\b", text, re.IGNORECASE):
            c = m.group(1)
            if c not in codes:
                codes.append(c)
    return codes


def _decode_8k_items(items: list[str] | None, text: str = "") -> str:
    codes = _extract_all_8k_item_codes(items, text)
    display_codes = list(codes[:3])
    if "2.04" in codes and "2.04" not in display_codes:
        display_codes = ["2.04"] + [c for c in codes if c != "2.04"][:2]
    labels = [f"Item {c} ({SEC_8K_ITEMS[c]})" if c in SEC_8K_ITEMS else f"Item {c}" for c in display_codes]
    return ", ".join(labels)


SEC_FILING_EVENT_BADGES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("CONVERTIBLE / DEBT", re.compile(r"\b(convertible\s+(?:senior\s+)?notes?|capped\s+call|credit\s+agreement|revolving\s+credit|indenture|term\s+loan|warehouse\s+facility)\b", re.IGNORECASE)),
    ("ATM / OFFERING", re.compile(r"\b(at-the-market|equity\s+distribution\s+agreement|underwriting\s+agreement|sales\s+agreement\s+with|prospectus\s+supplement)\b", re.IGNORECASE)),
    ("PPA / CONTRACT", re.compile(r"\b(power\s+purchase\s+agreement|master\s+services\s+agreement|offtake\s+agreement|data\s+center\s+lease|capacity\s+agreement)\b", re.IGNORECASE)),
)


def summarize_html_filing(
    html_bytes: bytes,
    *,
    form: str = "",
    items: list[str] | None = None,
    codes_out: list[str] | None = None,
) -> str | None:
    """Extract clean non-boilerplate summary from HTML/iXBRL SEC filings (spec: docs/specs/stock/sec-filings.md §4)."""
    text = html_bytes[:250_000].decode("utf-8", errors="replace")
    # Strip iXBRL headers/hidden/resources metadata, scripts, styles, and HTML comments BEFORE tag removal
    text = re.sub(r"<ix:(?:header|hidden|resources)[^>]*>.*?</ix:(?:header|hidden|resources)>", " ", text, flags=re.IGNORECASE | re.DOTALL)
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", text, flags=re.IGNORECASE | re.DOTALL)
    text = re.sub(r"<!--.*?-->", " ", text, flags=re.DOTALL)
    text = re.sub(r"<[^>]+>", "\n", text)
    text = html_lib.unescape(text)
    text = text.replace("\xa0", " ")

    item_prefix = ""
    if form.strip().upper().startswith("8-K") or items:
        if codes_out is not None:
            for c in _extract_all_8k_item_codes(items, text):
                if c not in codes_out:
                    codes_out.append(c)
        decoded = _decode_8k_items(items, text)
        if decoded:
            item_prefix = decoded

    uri_or_xbrl = re.compile(
        r"(https?://|fasb\.org|xbrl\.sec\.gov|iso4217:|us-gaap:|srt:|dei:|\b[a-z][a-z0-9_-]{1,14}:[A-Z][A-Za-z0-9_]{4,}\b)",
        re.IGNORECASE,
    )
    postal_or_addr = re.compile(
        r"(\b\d{4}\s+[A-Z]{2}\s+[A-Za-z]+|\(address of principal executive|\(?former name(?:\s+or|,)\s*former address|zip code|telephone number|area code|exact name of registrant|commission file|irs employer|date of earliest event reported|state or other jurisdiction of incorporation|securities registered pursuant to section\s*12|indicate by check mark)",
        re.IGNORECASE,
    )
    boilerplate = re.compile(
        r"^(\(?exact name of registrant|\(?former name(?:\s+or|,)\s*former address|united states|securities and exchange commission|securities registered pursuant to|washington,\s*d\.?c\.?|form\s+[0-9a-z\-]+|(?:quarterly|annual|transition|current)\s+report\s+pursuant\s+to|report of foreign|pursuant to rule|pursuant to section|for the month of|for the (quarterly|annual|transition) period|commission file|nebius group|rocket companies|bloom energy|erock|burgerweeshuispad|amsterdam|netherlands|indicate by check|table of contents|exhibit\s+\d|signature|as filed with the securities|the securities exchange act|registration statement under|check the appropriate box|\(?address of principal executive|large accelerated filer|if an emerging growth company|emerging growth company|title of each class|trading symbol|name of each exchange|class\s+[a-z0-9]+\s+common\s+stock,\s*par\s+value|common\s+stock,\s*(?:\$[\d.]+\s+)?par\s+value|information contained in this report on form|reports under cover of form|date of report\b|written communications pursuant to rule|soliciting material pursuant to rule|pre-commencement communications pursuant to)",
        re.IGNORECASE,
    )
    snippet: str | None = None
    for raw_line in text.splitlines():
        line = " ".join(raw_line.split())
        if len(line) < 35 or len(line) > 300:
            continue
        if uri_or_xbrl.search(line) or postal_or_addr.search(line) or boilerplate.search(line):
            continue
        # Reject lines with low alphabetic density (pure numbers/codes/tables)
        alpha = sum(c.isalpha() for c in line)
        if alpha < 20 or (alpha / max(1, len(line))) < 0.45:
            continue
        if len(line) > 180:
            cut = line[:180].rsplit(" ", 1)[0].rstrip(" ,;:-(\"“‘")
            snippet = (cut or line[:180]) + "..."
        else:
            snippet = re.sub(r"\s*\((?:the\s*)?[“\"']?\s*$", "", line).rstrip(" ,;:-(\"“‘")
        break

    # Detect high-signal AI DC / capital-structure event badges in filing body
    badges = [lbl for lbl, pat in SEC_FILING_EVENT_BADGES if pat.search(text[:60_000])]
    badge_str = (" " + " ".join(f"[{b}]" for b in badges[:2])) if badges else ""

    if item_prefix and snippet:
        return f"{item_prefix}{badge_str} — {snippet}"
    if item_prefix:
        return f"{item_prefix}{badge_str}"
    if snippet:
        return f"{snippet}{badge_str}"
    return None


XBRL_VALID_FORMS = {"10-Q", "10-K", "20-F", "10-Q/A", "10-K/A", "20-F/A"}


def parse_sec_xbrl_fundamentals(
    payload: Any,
    *,
    ref_date: dt.date | None = None,
) -> dict[str, Any]:
    """Parse official SEC EDGAR XBRL companyfacts JSON into audited balance-sheet, RPO backlog,
    customer prepayments, CapEx intensity, FCF burn/runway & cash-conversion metrics.

    Normative spec: docs/specs/stock/fundamentals-peers.md §2.3 & docs/specs/stock/sec-filings.md §6.
    Enforces strict same-period balance-sheet coherence (never mixes zombie historical tags with current BS)
    and flags Foreign Private Issuer (20-F) annual lag when >180d old.
    """
    if not isinstance(payload, dict):
        return {}
    facts = payload.get("facts")
    if not isinstance(facts, dict):
        return {}
    gaap = facts.get("us-gaap") or facts.get("ifrs-full") or {}
    if not isinstance(gaap, dict) or not gaap:
        return {}

    dei = facts.get("dei") if isinstance(facts.get("dei"), dict) else {}

    def _collect_unit(
        ns_dict: dict[str, Any],
        tag: str,
        unit: str,
        *,
        require_start: bool | None = None,
    ) -> list[dict[str, Any]]:
        node = ns_dict.get(tag)
        if not isinstance(node, dict):
            return []
        raw_vals = (node.get("units") or {}).get(unit) or []
        out_v: list[dict[str, Any]] = []
        for row in raw_vals:
            if not isinstance(row, dict):
                continue
            form = str(row.get("form") or "").strip().upper()
            if form not in XBRL_VALID_FORMS:
                continue
            end_s = str(row.get("end") or "").strip()[:10]
            val = row.get("val")
            if not end_s or not isinstance(val, (int, float)):
                continue
            has_start = bool(str(row.get("start") or "").strip())
            if require_start is True and not has_start:
                continue
            if require_start is False and has_start:
                continue
            out_v.append(row)
        return out_v

    def _collect_usd(tag: str, *, require_start: bool | None = None) -> list[dict[str, Any]]:
        return _collect_unit(gaap, tag, "USD", require_start=require_start)

    def _latest_instant(tags: tuple[str, ...], anchor_end: str = "") -> tuple[float | None, str, str]:
        cands: list[tuple[str, str, int, float, str]] = []
        for idx, tag in enumerate(tags):
            for r in _collect_usd(tag, require_start=False):
                end_s = str(r.get("end") or "")[:10]
                if anchor_end and end_s != anchor_end:
                    continue
                filed_s = str(r.get("filed") or "")[:10]
                cands.append((end_s, filed_s, -idx, float(r["val"]), str(r.get("form") or "")))
        if not cands:
            return None, "", ""
        cands.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
        top = cands[0]
        return top[3], top[0], top[4]

    def _latest_flow(tags: tuple[str, ...], anchor_end: str = "") -> tuple[float | None, str, int, str]:
        cands: list[tuple[str, int, str, int, float, str]] = []
        for idx, tag in enumerate(tags):
            for r in _collect_usd(tag, require_start=True):
                end_s = str(r.get("end") or "")[:10]
                start_s = str(r.get("start") or "")[:10]
                if anchor_end and end_s != anchor_end:
                    continue
                try:
                    dur = (dt.date.fromisoformat(end_s) - dt.date.fromisoformat(start_s)).days
                except ValueError:
                    continue
                if dur < 60 or dur > 380:
                    continue
                filed_s = str(r.get("filed") or "")[:10]
                # Prefer latest end date, then longer YTD/FY duration (9M/FY smoother than 1Q for CapEx/OCF), then latest filed
                cands.append((end_s, dur, filed_s, -idx, float(r["val"]), str(r.get("form") or "")))
        if not cands:
            return None, "", 0, ""
        cands.sort(key=lambda x: (x[0], x[1], x[2], x[3]), reverse=True)
        top = cands[0]
        return top[4], top[0], top[1], top[5]

    def _prior_year_flow(
        tags: tuple[str, ...],
        target_end_date: dt.date | None,
        target_dur: int,
        *,
        ns_dict: dict[str, Any] = gaap,
        unit: str = "USD",
    ) -> float | None:
        if target_end_date is None or target_dur < 60:
            return None
        cands: list[tuple[str, int, int, float]] = []
        for idx, tag in enumerate(tags):
            for r in _collect_unit(ns_dict, tag, unit, require_start=True):
                end_s = str(r.get("end") or "")[:10]
                start_s = str(r.get("start") or "")[:10]
                try:
                    end_d = dt.date.fromisoformat(end_s)
                    dur = (end_d - dt.date.fromisoformat(start_s)).days
                except ValueError:
                    continue
                gap = (target_end_date - end_d).days
                if gap < 330 or gap > 400 or abs(dur - target_dur) > 35:
                    continue
                filed_s = str(r.get("filed") or "")[:10]
                cands.append((filed_s, -abs(dur - target_dur), -idx, float(r["val"])))
        if not cands:
            return None
        cands.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
        return cands[0][3]

    # 1. Establish latest Balance Sheet period anchor from Cash or Equity or Total Assets
    cash_val, bs_end, bs_form = _latest_instant(
        ("CashAndCashEquivalentsAtCarryingValue", "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents", "CashAndCashEquivalents")
    )
    if not bs_end:
        _, bs_end, bs_form = _latest_instant(("Assets", "StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"))
    if not bs_end:
        return {}

    try:
        bs_d: dt.date | None = dt.date.fromisoformat(bs_end)
    except ValueError:
        bs_d = None

    st_inv, _, _ = _latest_instant(
        ("ShortTermInvestments", "MarketableSecuritiesCurrent", "AvailableForSaleSecuritiesDebtSecuritiesCurrent", "DebtSecuritiesCurrent"),
        anchor_end=bs_end,
    )
    total_cash = (cash_val or 0.0) + (st_inv or 0.0) if cash_val is not None else None

    debt_lt, _, _ = _latest_instant(
        ("LongTermDebtNoncurrent", "LongTermDebt", "LongTermDebtAndCapitalLeaseObligations", "ConvertibleLongTermNotesPayable"),
        anchor_end=bs_end,
    )
    debt_st, _, _ = _latest_instant(
        ("LongTermDebtCurrent", "ShortTermBorrowings", "DebtCurrent", "ConvertibleDebtCurrent"),
        anchor_end=bs_end,
    )
    conv_debt, _, _ = _latest_instant(
        ("ConvertibleDebt", "ConvertibleDebtNoncurrent", "ConvertibleNotesPayable", "ConvertibleSeniorNotes"),
        anchor_end=bs_end,
    )
    total_debt: float | None = None
    if debt_lt is not None or debt_st is not None:
        total_debt = (debt_lt or 0.0) + (debt_st or 0.0)
    elif conv_debt is not None:
        total_debt = conv_debt

    net_debt = (total_debt - total_cash) if (total_debt is not None and total_cash is not None) else None

    rpo, _, _ = _latest_instant(("RevenueRemainingPerformanceObligation",), anchor_end=bs_end)
    rpo_qoq_pct: float | None = None
    rpo_yoy_pct: float | None = None
    if rpo is not None and rpo > 0 and bs_d is not None:
        rpo_by_end: dict[str, tuple[str, dt.date, float]] = {}
        for r in _collect_usd("RevenueRemainingPerformanceObligation", require_start=False):
            end_s = str(r.get("end") or "")[:10]
            try:
                end_d = dt.date.fromisoformat(end_s)
            except ValueError:
                continue
            val = float(r["val"])
            if end_d >= bs_d or val <= 0:
                continue
            filed_s = str(r.get("filed") or "")[:10]
            prev_rec = rpo_by_end.get(end_s)
            if prev_rec is None or filed_s >= prev_rec[0]:
                rpo_by_end[end_s] = (filed_s, end_d, val)
        qoq_cands = [(d, v) for _, d, v in rpo_by_end.values() if 60 <= (bs_d - d).days <= 125]
        if qoq_cands:
            qoq_cands.sort(key=lambda x: x[0], reverse=True)
            rpo_qoq_pct = round(((rpo / qoq_cands[0][1]) - 1.0) * 100.0, 1)
        yoy_cands = [(d, v) for _, d, v in rpo_by_end.values() if 330 <= (bs_d - d).days <= 400]
        if yoy_cands:
            yoy_cands.sort(key=lambda x: abs((bs_d - x[0]).days - 365))
            rpo_yoy_pct = round(((rpo / yoy_cands[0][1]) - 1.0) * 100.0, 1)

    # Customer prepayments / deferred revenue (current + noncurrent or total contract liability)
    cl_tot, _, _ = _latest_instant(("ContractWithCustomerLiability",), anchor_end=bs_end)
    cl_cur, _, _ = _latest_instant(("ContractWithCustomerLiabilityCurrent", "DeferredRevenueCurrent"), anchor_end=bs_end)
    cl_non, _, _ = _latest_instant(("ContractWithCustomerLiabilityNoncurrent", "DeferredRevenueNoncurrent"), anchor_end=bs_end)
    customer_prepay = cl_tot if cl_tot is not None else (
        ((cl_cur or 0.0) + (cl_non or 0.0)) if (cl_cur is not None or cl_non is not None) else None
    )
    lease_liab, _, _ = _latest_instant(
        ("LesseeOperatingLeaseLiabilityPaymentsDue", "OperatingLeaseLiability"),
        anchor_end=bs_end,
    )
    ar_val, _, _ = _latest_instant(("AccountsReceivableNetCurrent",), anchor_end=bs_end)
    inv_val, _, _ = _latest_instant(("InventoryNet",), anchor_end=bs_end)
    inv_raw: float | None = None
    inv_wip: float | None = None
    inv_fg: float | None = None
    inv_fg_pct: float | None = None
    inv_qoq_pct: float | None = None
    inv_yoy_pct: float | None = None
    if inv_val is not None and inv_val > 0:
        inv_raw, _, _ = _latest_instant(("InventoryRawMaterialsNetOfReserves", "InventoryRawMaterials"), anchor_end=bs_end)
        inv_wip, _, _ = _latest_instant(("InventoryWorkInProcessNetOfReserves", "InventoryWorkInProcess"), anchor_end=bs_end)
        inv_fg, _, _ = _latest_instant(("InventoryFinishedGoodsNetOfReserves", "InventoryFinishedGoods"), anchor_end=bs_end)
        if inv_fg is not None and 0.0 <= inv_fg <= inv_val * 1.01:
            inv_fg_pct = round(min(100.0, (inv_fg / inv_val) * 100.0), 1)
        if bs_d is not None:
            inv_by_end: dict[str, tuple[str, dt.date, float]] = {}
            for r in _collect_usd("InventoryNet", require_start=False):
                end_s = str(r.get("end") or "")[:10]
                try:
                    end_d = dt.date.fromisoformat(end_s)
                except ValueError:
                    continue
                val = float(r["val"])
                if end_d >= bs_d or val <= 0:
                    continue
                filed_s = str(r.get("filed") or "")[:10]
                prev_rec = inv_by_end.get(end_s)
                if prev_rec is None or filed_s >= prev_rec[0]:
                    inv_by_end[end_s] = (filed_s, end_d, val)
            qoq_cands = [(d, v) for _, d, v in inv_by_end.values() if 60 <= (bs_d - d).days <= 125]
            if qoq_cands:
                qoq_cands.sort(key=lambda x: x[0], reverse=True)
                inv_qoq_pct = round(((inv_val / qoq_cands[0][1]) - 1.0) * 100.0, 1)
            yoy_cands = [(d, v) for _, d, v in inv_by_end.values() if 330 <= (bs_d - d).days <= 400]
            if yoy_cands:
                yoy_cands.sort(key=lambda x: abs((bs_d - x[0]).days - 365))
                inv_yoy_pct = round(((inv_val / yoy_cands[0][1]) - 1.0) * 100.0, 1)

    # 2. Extract Flow statement metrics anchored to latest flow period (prefer matching bs_end)
    rev_tags = ("Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet", "Revenue")
    ocf_tags = ("NetCashProvidedByUsedInOperatingActivities", "CashFlowsFromUsedInOperatingActivities")
    capex_tags = (
        "PaymentsToAcquirePropertyPlantAndEquipment",
        "PaymentsToAcquireProductiveAssets",
        "PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities",
    )
    ni_tags = ("ProfitLoss", "NetIncomeLoss")
    gp_tags = ("GrossProfit",)

    rev, flow_end, flow_days, flow_form = _latest_flow(rev_tags, anchor_end=bs_end)
    if not flow_end:
        rev, flow_end, flow_days, flow_form = _latest_flow(rev_tags)
    flow_anchor = flow_end or bs_end
    ocf, ocf_end, ocf_days, ocf_form = _latest_flow(ocf_tags, anchor_end=flow_anchor)
    capex, _, _, _ = _latest_flow(capex_tags, anchor_end=flow_anchor)
    investing_cf, _, _, _ = _latest_flow(
        ("NetCashProvidedByUsedInInvestingActivities", "CashFlowsFromUsedInInvestingActivities"),
        anchor_end=flow_anchor,
    )
    ni, _, _, _ = _latest_flow(ni_tags, anchor_end=flow_anchor)
    gp, _, _, _ = _latest_flow(gp_tags, anchor_end=flow_anchor)
    opinc, _, _, _ = _latest_flow(("OperatingIncomeLoss",), anchor_end=flow_anchor)

    eff_days = flow_days or ocf_days
    period_label = (
        "FY" if eff_days >= 330 else ("9M" if eff_days >= 240 else ("6M" if eff_days >= 150 else ("Q" if eff_days >= 60 else "")))
    )
    eff_form = flow_form or ocf_form or bs_form

    # Never fabricate FCF = OCF when CapEx tag is undisclosed; compute FCF only when both OCF and CapEx are tagged
    fcf: float | None = (ocf - abs(capex)) if (ocf is not None and capex is not None) else None

    rev_ann = (rev * 365.0 / eff_days) if (rev is not None and rev > 0 and eff_days >= 60) else None
    gm_pct = round((gp / rev) * 100.0, 1) if (gp is not None and rev is not None and rev > 0) else None
    capex_intensity_pct = (
        round((abs(capex) / rev) * 100.0, 1)
        if (capex is not None and rev is not None and rev > 0)
        else None
    )
    cash_conversion_pct = (
        round((ocf / ni) * 100.0, 1)
        if (ocf is not None and ni is not None and ni > 0)
        else None
    )
    fcf_margin_pct = (
        round((fcf / rev) * 100.0, 1)
        if (fcf is not None and rev is not None and rev > 0)
        else None
    )

    # 3. Comparable prior-year flow trajectories (YoY revenue, GM bps, OCF/NI pp, CapEx intensity pp)
    try:
        flow_end_d: dt.date | None = dt.date.fromisoformat(flow_anchor)
    except ValueError:
        flow_end_d = None
    rev_prev = _prior_year_flow(rev_tags, flow_end_d, eff_days)
    gp_prev = _prior_year_flow(gp_tags, flow_end_d, eff_days)
    ocf_prev = _prior_year_flow(ocf_tags, flow_end_d, eff_days)
    ni_prev = _prior_year_flow(ni_tags, flow_end_d, eff_days)
    capex_prev = _prior_year_flow(capex_tags, flow_end_d, eff_days)

    rev_yoy_pct = (
        round(((rev / rev_prev) - 1.0) * 100.0, 1)
        if (rev is not None and rev_prev is not None and rev_prev > 0)
        else None
    )
    gm_prev_pct = (
        round((gp_prev / rev_prev) * 100.0, 1)
        if (gp_prev is not None and rev_prev is not None and rev_prev > 0)
        else None
    )
    gm_yoy_bps = round((gm_pct - gm_prev_pct) * 100.0) if (gm_pct is not None and gm_prev_pct is not None) else None
    prev_cc_pct = (
        round((ocf_prev / ni_prev) * 100.0, 1)
        if (ocf_prev is not None and ni_prev is not None and ni_prev > 0)
        else None
    )
    cash_conversion_yoy_pp = (
        round(cash_conversion_pct - prev_cc_pct, 1)
        if (cash_conversion_pct is not None and prev_cc_pct is not None)
        else None
    )
    prev_cx_pct = (
        round((abs(capex_prev) / rev_prev) * 100.0, 1)
        if (capex_prev is not None and rev_prev is not None and rev_prev > 0)
        else None
    )
    capex_intensity_yoy_pp = (
        round(capex_intensity_pct - prev_cx_pct, 1)
        if (capex_intensity_pct is not None and prev_cx_pct is not None)
        else None
    )

    # 4. Diluted share count & YoY dilution (primary: duration weighted-avg; fallback: instant gaap/dei)
    shares_diluted: float | None = None
    shares_yoy_pct: float | None = None
    sh_flow_tags = ("WeightedAverageNumberOfDilutedSharesOutstanding", "WeightedAverageNumberOfSharesOutstandingBasic")
    if flow_end_d is not None and eff_days >= 60:
        sh_cands: list[tuple[str, int, int, float]] = []
        for idx, tag in enumerate(sh_flow_tags):
            for r in _collect_unit(gaap, tag, "shares", require_start=True):
                end_s = str(r.get("end") or "")[:10]
                start_s = str(r.get("start") or "")[:10]
                if end_s != flow_anchor:
                    continue
                try:
                    dur = (dt.date.fromisoformat(end_s) - dt.date.fromisoformat(start_s)).days
                except ValueError:
                    continue
                if abs(dur - eff_days) > 35:
                    continue
                filed_s = str(r.get("filed") or "")[:10]
                sh_cands.append((filed_s, -abs(dur - eff_days), -idx, float(r["val"])))
        if sh_cands:
            sh_cands.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
            shares_diluted = sh_cands[0][3]
            prev_sh = _prior_year_flow(sh_flow_tags, flow_end_d, eff_days, ns_dict=gaap, unit="shares")
            if shares_diluted and shares_diluted > 0 and prev_sh is not None and prev_sh > 0:
                shares_yoy_pct = round(((shares_diluted / prev_sh) - 1.0) * 100.0, 1)

    if shares_diluted is None and bs_d is not None:
        inst_sources = (
            (gaap, ("CommonStockSharesOutstanding",)),
            (dei, ("EntityCommonStockSharesOutstanding",)),
        )
        for ns_dict, tags_i in inst_sources:
            if not ns_dict:
                continue
            pts_by_end: dict[str, tuple[str, dt.date, float]] = {}
            for tag in tags_i:
                for r in _collect_unit(ns_dict, tag, "shares", require_start=False):
                    end_s = str(r.get("end") or "")[:10]
                    try:
                        end_d = dt.date.fromisoformat(end_s)
                    except ValueError:
                        continue
                    val = float(r["val"])
                    if val <= 0:
                        continue
                    filed_s = str(r.get("filed") or "")[:10]
                    prev_rec = pts_by_end.get(end_s)
                    if prev_rec is None or filed_s >= prev_rec[0]:
                        pts_by_end[end_s] = (filed_s, end_d, val)
            cur_cands = [(d, f_s, v) for f_s, d, v in pts_by_end.values() if abs((bs_d - d).days) <= 45]
            if cur_cands:
                cur_cands.sort(key=lambda x: (x[0], x[1]), reverse=True)
                cur_sh_d, _, cur_sh_v = cur_cands[0]
                shares_diluted = cur_sh_v
                prev_cands = [(d, v) for _, d, v in pts_by_end.values() if 330 <= (cur_sh_d - d).days <= 400]
                if prev_cands:
                    prev_cands.sort(key=lambda x: abs((cur_sh_d - x[0]).days - 365))
                    if prev_cands[0][1] > 0:
                        shares_yoy_pct = round(((cur_sh_v / prev_cands[0][1]) - 1.0) * 100.0, 1)
                break

    cash_runway_q: float | None = None
    burn_basis = fcf if fcf is not None else ocf
    if burn_basis is not None and burn_basis < 0 and total_cash is not None and total_cash > 0 and eff_days >= 60:
        q_burn = abs(burn_basis) * (91.25 / eff_days)
        if q_burn > 0:
            cash_runway_q = round(total_cash / q_burn, 1)

    age_days: int | None = None
    fpi_annual_lag = False
    if ref_date is not None:
        try:
            age_days = max(0, (ref_date - dt.date.fromisoformat(bs_end)).days)
            fpi_annual_lag = age_days > 180
        except ValueError:
            pass

    return {
        "as_of": bs_end,
        "form": eff_form,
        "period_label": period_label,
        "period_days": eff_days,
        "age_days": age_days,
        "fpi_annual_lag": fpi_annual_lag,
        "is_fpi_20f": eff_form.startswith("20-F"),
        "cash": total_cash,
        "total_debt": total_debt,
        "conv_debt": conv_debt,
        "net_debt": net_debt,
        "rpo": rpo,
        "rpo_qoq_pct": rpo_qoq_pct,
        "rpo_yoy_pct": rpo_yoy_pct,
        "customer_prepay": customer_prepay,
        "lease_liab": lease_liab,
        "ar": ar_val,
        "inventory": inv_val,
        "inv_raw": inv_raw,
        "inv_wip": inv_wip,
        "inv_fg": inv_fg,
        "inv_fg_pct": inv_fg_pct,
        "inv_qoq_pct": inv_qoq_pct,
        "inv_yoy_pct": inv_yoy_pct,
        "revenue": rev,
        "revenue_ann": rev_ann,
        "rev_yoy_pct": rev_yoy_pct,
        "gross_profit": gp,
        "gm_pct": gm_pct,
        "gm_yoy_bps": gm_yoy_bps,
        "op_income": opinc,
        "net_income": ni,
        "ocf": ocf,
        "capex": abs(capex) if capex is not None else None,
        "investing_cf": investing_cf,
        "fcf": fcf,
        "capex_intensity_pct": capex_intensity_pct,
        "capex_intensity_yoy_pp": capex_intensity_yoy_pp,
        "cash_conversion_pct": cash_conversion_pct,
        "cash_conversion_yoy_pp": cash_conversion_yoy_pp,
        "fcf_margin_pct": fcf_margin_pct,
        "shares_diluted": shares_diluted,
        "shares_yoy_pct": shares_yoy_pct,
        "cash_runway_q": cash_runway_q,
    }


def fetch_sec_xbrl_fundamentals(
    cik: str,
    *,
    ref_date: dt.date | None = None,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Fetch $0 audited SEC EDGAR XBRL Company Facts (Cash, Debt, RPO Backlog, Prepayments, CapEx, FCF)."""
    norm_cik = normalize_sec_cik(cik)
    if not norm_cik:
        if feed_states is not None:
            feed_states["sec_xbrl"] = make_feed_state(
                "SEC EDGAR (`XBRL Financials`)",
                "unavailable",
                reason="cik_unconfigured",
                retryable=False,
            )
        return None
    url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{norm_cik}.json"
    try:
        raw = http_get(url, timeout=18, user_agent=SEC_USER_AGENT)
        parsed = parse_sec_xbrl_fundamentals(json.loads(raw.decode("utf-8")), ref_date=ref_date)
        if not parsed:
            if feed_states is not None:
                feed_states["sec_xbrl"] = make_feed_state(
                    "SEC EDGAR (`XBRL Financials`)",
                    "unavailable",
                    reason="no_xbrl_facts",
                    retryable=False,
                )
            return None
        if feed_states is not None:
            status = "degraded" if parsed.get("fpi_annual_lag") else "ok"
            bits = [f"{parsed.get('form', '')} {parsed.get('period_label', '')}".strip()]
            if parsed.get("cash") is not None:
                bits.append(f"Cash {_fmt_usd_short(parsed['cash'])}")
            if parsed.get("rpo") is not None:
                bits.append(f"RPO {_fmt_usd_short(parsed['rpo'])}")
            feed_states["sec_xbrl"] = make_feed_state(
                "SEC EDGAR (`XBRL Financials`)",
                status,
                as_of=parsed.get("as_of") or "",
                reason="fpi_20f_annual_lag (>180d)" if parsed.get("fpi_annual_lag") else "",
                retryable=False,
                detail=" · ".join(b for b in bits if b),
            )
        return parsed
    except Exception as exc:
        reason, retryable = _classify_fetch_error(exc)
        print(f"[warn] SEC EDGAR XBRL unavailable for CIK {norm_cik}: {exc}", file=sys.stderr)
        if feed_states is not None:
            feed_states["sec_xbrl"] = make_feed_state(
                "SEC EDGAR (`XBRL Financials`)",
                "unavailable",
                reason=reason,
                retryable=retryable,
            )
        return None


def summarize_sec_filing_detailed(
    form: str,
    report_url: str,
    *,
    items: list[str] | None = None,
    pace_sec: bool = False,
) -> tuple[str, dict[str, Any]]:
    """Download and extract (plain-English summary, structured metadata) for an SEC filing."""
    fallback = describe_sec_form(form)
    form_up = form.strip().upper()
    all_codes = _extract_all_8k_item_codes(items) if form_up.startswith("8-K") else []
    meta_8k: dict[str, Any] = {"items": all_codes} if all_codes else {}
    if form_up.startswith("8-K") and items:
        item_lbl = _decode_8k_items(items)
        if item_lbl:
            fallback = f"{fallback}: {item_lbl}"
    if not report_url:
        return fallback, meta_8k
    fetch_url = _strip_sec_xsl_prefix(report_url)
    try:
        if pace_sec and "sec.gov" in fetch_url.lower():
            time.sleep(0.15)
        raw = http_get(fetch_url, timeout=10, user_agent=SEC_USER_AGENT)
        if fetch_url.lower().endswith(".xml"):
            if form_up.startswith("4"):
                parsed = parse_form4_xml(raw)
                return (parsed.get("summary") or fallback), parsed
            if "13G" in form_up or "13D" in form_up:
                return (summarize_13g_xml(raw, form=form_up) or fallback), {}
            if form_up.startswith("144"):
                return (summarize_form144_xml(raw) or fallback), {}
        elif fetch_url.lower().endswith((".htm", ".html")):
            html_codes: list[str] = []
            snippet = summarize_html_filing(
                raw,
                form=form_up,
                items=items,
                codes_out=(html_codes if form_up.startswith("8-K") else None),
            )
            html_meta: dict[str, Any] = {"items": html_codes} if html_codes else meta_8k
            if snippet:
                base_lbl = describe_sec_form(form)
                return f"{base_lbl}: {snippet}", html_meta
            if html_meta:
                return fallback, html_meta
    except Exception as exc:
        print(f"[warn] Could not summarize SEC filing ({form}): {exc}", file=sys.stderr)
    return fallback, meta_8k


def summarize_sec_filing(form: str, report_url: str) -> str:
    """Download and extract a concise plain-English summary of an SEC filing."""
    summary, _ = summarize_sec_filing_detailed(form, report_url)
    return summary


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
    if not api_key:
        return []
    url = (
        f"https://finnhub.io/api/v1/stock/filings?symbol={urllib.parse.quote(ticker)}"
        f"&token={urllib.parse.quote(api_key)}"
    )
    cutoff_90d = ((ref_date or us_market_date(dt.datetime.now(dt.timezone.utc))) - dt.timedelta(days=90)).isoformat()
    try:
        data = json.loads(http_get(url, timeout=15).decode("utf-8"))
        if not isinstance(data, list):
            if feed_states is not None:
                feed_states["sec_filings"] = make_feed_state(
                    "SEC EDGAR / Finnhub (`Filings`)",
                    "unavailable",
                    reason="malformed_payload (Finnhub non-list)",
                    retryable=True,
                )
            return []
        filings: list[dict[str, Any]] = []
        seen_urls: set[str] = set()
        material_added = 0
        form4_added = 0
        sec_fetches = 0

        def _append_entry(entry: dict[str, Any]) -> bool:
            nonlocal sec_fetches
            form = (entry.get("form") or "").strip()
            filed = (entry.get("filedDate") or "").strip()[:10]
            report_url = (entry.get("reportUrl") or "").strip()
            filing_url = (entry.get("filingUrl") or "").strip()
            best_url = pick_readable_sec_url(report_url, filing_url)
            if not (form and best_url) or best_url in seen_urls:
                return False
            seen_urls.add(best_url)
            summary, meta = summarize_sec_filing_detailed(form, report_url, pace_sec=(sec_fetches > 0))
            sec_fetches += 1
            rec: dict[str, Any] = {
                "form": form,
                "date": filed,
                "description": summary,
                "url": best_url,
            }
            if meta:
                rec["meta"] = meta
            filings.append(rec)
            return True

        for entry in data[:limit]:
            _append_entry(entry)

        for entry in data[limit:60]:
            form_up = (entry.get("form") or "").strip().upper()
            filed = (entry.get("filedDate") or "").strip()[:10]
            if form_up.startswith("4") and filed >= cutoff_90d and form4_added < extra_form4:
                if _append_entry(entry):
                    form4_added += 1
            elif form_up in MATERIAL_CORP_FORMS and material_added < material_extra:
                if _append_entry(entry):
                    material_added += 1

        if filings and feed_states is not None:
            feed_states["sec_filings"] = make_feed_state(
                "SEC EDGAR / Finnhub (`Filings`)",
                "ok",
                as_of=filings[0].get("date", ""),
                detail=f"{len(filings)} filings via Finnhub",
            )
        return filings
    except Exception as exc:
        reason, retryable = _classify_fetch_error(exc)
        print(f"[warn] Finnhub SEC filings unavailable: {exc}", file=sys.stderr)
        if feed_states is not None:
            feed_states["sec_filings"] = make_feed_state(
                "SEC EDGAR / Finnhub (`Filings`)",
                "unavailable",
                reason=f"finnhub: {reason}",
                retryable=retryable,
            )
        return []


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
    norm_cik = normalize_sec_cik(cik)
    if not norm_cik:
        if feed_states is not None and "sec_filings" not in feed_states:
            feed_states["sec_filings"] = make_feed_state(
                "SEC EDGAR / Finnhub (`Filings`)",
                "unavailable",
                reason="cik_unconfigured",
                retryable=False,
            )
        return []
    url = f"https://data.sec.gov/submissions/CIK{norm_cik}.json"
    cutoff_90d = ((ref_date or us_market_date(dt.datetime.now(dt.timezone.utc))) - dt.timedelta(days=90)).isoformat()
    try:
        data = json.loads(http_get(url, timeout=15, user_agent=SEC_USER_AGENT).decode("utf-8"))
        recent = data.get("filings", {}).get("recent", {})
        forms = recent.get("form", [])
        filing_dates = recent.get("filingDate", [])
        accessions = recent.get("accessionNumber", [])
        primary_docs = recent.get("primaryDocument", [])
        descriptions = recent.get("primaryDocDescription", [])
        items_list = recent.get("items", [])

        cik_int = str(int(norm_cik))
        filings: list[dict[str, Any]] = []
        seen_urls: set[str] = set()
        material_added = 0
        form4_added = 0
        sec_fetches = 0

        def _append_idx(idx: int) -> bool:
            nonlocal sec_fetches
            acc = accessions[idx]
            acc_nodash = acc.replace("-", "")
            doc = primary_docs[idx] if idx < len(primary_docs) else ""
            raw_doc = doc.split("/")[-1] if doc else ""
            index_url = f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{acc_nodash}/{acc}-index.htm"
            report_url = f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{acc_nodash}/{raw_doc}" if raw_doc else ""
            best_url = pick_readable_sec_url(report_url, index_url)
            if not best_url or best_url in seen_urls:
                return False
            seen_urls.add(best_url)
            desc = (descriptions[idx] if idx < len(descriptions) else "").strip()
            raw_items = items_list[idx] if idx < len(items_list) else None
            entry_items = raw_items if isinstance(raw_items, list) else ([raw_items] if isinstance(raw_items, str) and raw_items else None)
            if report_url:
                summary, meta = summarize_sec_filing_detailed(
                    forms[idx], report_url, items=entry_items, pace_sec=(sec_fetches > 0)
                )
                sec_fetches += 1
            else:
                summary, meta = summarize_sec_filing_detailed(forms[idx], "", items=entry_items)
                if not meta and desc:
                    summary = describe_sec_form(forms[idx], desc)
            rec: dict[str, Any] = {
                "form": forms[idx],
                "date": filing_dates[idx],
                "description": summary,
                "url": best_url,
            }
            if meta:
                rec["meta"] = meta
            filings.append(rec)
            return True

        for idx in range(min(len(forms), limit)):
            _append_idx(idx)

        for idx in range(limit, min(len(forms), 60)):
            form_up = forms[idx].strip().upper()
            filed = filing_dates[idx] if idx < len(filing_dates) else ""
            if form_up.startswith("4") and filed >= cutoff_90d and form4_added < extra_form4:
                if _append_idx(idx):
                    form4_added += 1
            elif form_up in MATERIAL_CORP_FORMS and material_added < material_extra:
                if _append_idx(idx):
                    material_added += 1

        if filings and feed_states is not None:
            feed_states["sec_filings"] = make_feed_state(
                "SEC EDGAR / Finnhub (`Filings`)",
                "ok",
                as_of=filings[0].get("date", ""),
                detail=f"{len(filings)} filings via EDGAR",
            )
        return filings
    except Exception as exc:
        reason, retryable = _classify_fetch_error(exc)
        print(f"[warn] SEC EDGAR filings unavailable: {exc}", file=sys.stderr)
        if feed_states is not None:
            feed_states["sec_filings"] = make_feed_state(
                "SEC EDGAR / Finnhub (`Filings`)",
                "unavailable",
                reason=f"edgar: {reason}",
                retryable=retryable,
            )
        return []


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
    res = fetch_sec_filings_finnhub(ticker, fh_key, limit=limit, ref_date=ref_date, feed_states=feed_states)
    if res:
        return res
    return fetch_sec_filings_edgar(cik, limit=limit, ref_date=ref_date, feed_states=feed_states)


def extract_insider_signals(
    filings: list[dict[str, Any]],
    ref_date: dt.date,
    *,
    shs_float: float | None = None,
) -> dict[str, Any]:
    """Extract structured 14d + 90d insider selling (distinct insiders, 10b5-1 vs discretionary,
    notional, % float, max % stake sold) and 30d tiered dilution filings.

    Normative spec: docs/specs/stock/sec-filings.md §5.2.
    """
    cutoff_14d = (ref_date - dt.timedelta(days=14)).isoformat()
    cutoff_30d = (ref_date - dt.timedelta(days=30)).isoformat()
    cutoff_90d = (ref_date - dt.timedelta(days=90)).isoformat()

    discretionary_sellers: set[str] = set()
    plan_10b5_1_sellers: set[str] = set()
    sale_filings_count = 0
    total_sale_usd = 0.0
    buy_insiders: set[str] = set()
    total_buy_usd = 0.0

    # 90-day cumulative Form 4 accumulators (low-frequency pod horizon)
    discretionary_sellers_90d: set[str] = set()
    plan_10b5_1_sellers_90d: set[str] = set()
    sale_filings_90d = 0
    total_sale_usd_90d = 0.0
    total_sale_shares_90d = 0.0
    discretionary_sale_usd_90d = 0.0
    discretionary_sale_shares_90d = 0.0
    buy_insiders_90d: set[str] = set()
    total_buy_usd_90d = 0.0
    total_buy_shares_90d = 0.0
    seller_sold_sh_90d: dict[str, float] = {}
    seller_min_post_90d: dict[str, float] = {}

    material_dilution: list[str] = []
    routine_equity: list[str] = []
    debt_default_filings: list[str] = []

    for idx, f in enumerate(filings):
        form_up = (f.get("form") or "").strip().upper()
        f_date = (f.get("date") or "").strip()[:10]
        desc = f.get("description") or ""
        desc_lo = desc.lower()
        meta = f.get("meta") if isinstance(f.get("meta"), dict) else None

        if form_up.startswith("4") and f_date >= cutoff_90d:
            in_14d = f_date >= cutoff_14d
            if meta:
                actor_key = (meta.get("owner") or f"insider_{idx}").strip().lower()
                is_plan = bool(meta.get("is_10b5_1"))
                sold_sh = float(meta.get("open_market_sale_shares") or 0.0)
                sold_usd = float(meta.get("open_market_sale_usd") or 0.0)
                bought_sh = float(meta.get("open_market_buy_shares") or 0.0)
                bought_usd = float(meta.get("open_market_buy_usd") or 0.0)
                post_common = float(meta.get("post_common_shares") or 0.0)
                post_deriv = float(meta.get("post_derivative_shares") or 0.0)
                post_total = post_common + post_deriv
                if sold_sh > 0:
                    sale_filings_90d += 1
                    total_sale_usd_90d += sold_usd
                    total_sale_shares_90d += sold_sh
                    seller_sold_sh_90d[actor_key] = seller_sold_sh_90d.get(actor_key, 0.0) + sold_sh
                    if actor_key not in seller_min_post_90d or post_total < seller_min_post_90d[actor_key]:
                        seller_min_post_90d[actor_key] = post_total
                    if is_plan:
                        plan_10b5_1_sellers_90d.add(actor_key)
                    else:
                        discretionary_sellers_90d.add(actor_key)
                        discretionary_sale_usd_90d += sold_usd
                        discretionary_sale_shares_90d += sold_sh
                    if in_14d:
                        sale_filings_count += 1
                        total_sale_usd += sold_usd
                        if is_plan:
                            plan_10b5_1_sellers.add(actor_key)
                        else:
                            discretionary_sellers.add(actor_key)
                if bought_sh > 0:
                    buy_insiders_90d.add(actor_key)
                    total_buy_usd_90d += bought_usd
                    total_buy_shares_90d += bought_sh
                    if in_14d:
                        buy_insiders.add(actor_key)
                        total_buy_usd += bought_usd
            else:
                # Backward-compatible fixture/string fallback
                is_plan = "[10b5-1]" in desc_lo or "10b5-1" in desc_lo
                if "sold " in desc_lo or "disposed " in desc_lo:
                    sale_filings_90d += 1
                    actor_m = re.match(r"^([^;()]+)", desc)
                    actor_key = actor_m.group(1).strip().lower() if actor_m else f"insider_{idx}"
                    if is_plan:
                        plan_10b5_1_sellers_90d.add(actor_key)
                    else:
                        discretionary_sellers_90d.add(actor_key)
                    usd_m = re.search(r"~\$([\d,]+)", desc)
                    parsed_usd = 0.0
                    if usd_m:
                        val = _parse_float(usd_m.group(1))
                        if val:
                            parsed_usd = val
                            total_sale_usd_90d += val
                            if not is_plan:
                                discretionary_sale_usd_90d += val
                    if in_14d:
                        sale_filings_count += 1
                        total_sale_usd += parsed_usd
                        if is_plan:
                            plan_10b5_1_sellers.add(actor_key)
                        else:
                            discretionary_sellers.add(actor_key)
                if "bought " in desc_lo:
                    actor_m = re.match(r"^([^;()]+)", desc)
                    actor_key = actor_m.group(1).strip().lower() if actor_m else f"buyer_{idx}"
                    buy_insiders_90d.add(actor_key)
                    if in_14d:
                        buy_insiders.add(actor_key)

        if f_date >= cutoff_30d:
            if form_up in MATERIAL_DILUTION_FORMS:
                material_dilution.append(f.get("form", form_up))
            elif form_up in ROUTINE_EQUITY_FORMS:
                routine_equity.append(f.get("form", form_up))
            if form_up in ("8-K", "8-K/A"):
                raw_items = (meta.get("items") or []) if meta else []
                item_hit = any("2.04" in str(it) for it in raw_items)
                if item_hit or re.search(r"\bItem\s+2\.04\b|Triggering Debt Acceleration", desc, re.I):
                    debt_default_filings.append(f"{f.get('form', form_up)} ({f_date})")

    cluster_discretionary = (len(discretionary_sellers) >= 2) or (
        sale_filings_count >= 3 and len(discretionary_sellers) >= 1
    )
    cluster_10b5_1_only = (sale_filings_count >= 3 and len(discretionary_sellers) == 0)

    net_insider_usd_90d = round(total_buy_usd_90d - total_sale_usd_90d, 2)
    sale_pct_of_float_90d: float | None = (
        round((total_sale_shares_90d / shs_float) * 100.0, 3)
        if (shs_float is not None and shs_float > 0 and total_sale_shares_90d > 0)
        else None
    )
    discretionary_sale_pct_of_float_90d: float | None = (
        round((discretionary_sale_shares_90d / shs_float) * 100.0, 3)
        if (shs_float is not None and shs_float > 0 and discretionary_sale_shares_90d > 0)
        else None
    )
    max_seller_pct = 0.0
    for actor_k, cum_sold in seller_sold_sh_90d.items():
        if cum_sold <= 0:
            continue
        denom = cum_sold + max(0.0, seller_min_post_90d.get(actor_k, 0.0))
        if denom > 0:
            pct = (cum_sold / denom) * 100.0
            if pct > max_seller_pct:
                max_seller_pct = pct
    max_seller_pct_sold_90d: float | None = round(max_seller_pct, 1) if max_seller_pct > 0 else None
    sustained_discretionary_selling_90d = (
        (len(discretionary_sellers_90d) >= 3)
        or (len(discretionary_sellers_90d) >= 2 and discretionary_sale_usd_90d >= 5_000_000.0)
        or (discretionary_sale_pct_of_float_90d is not None and discretionary_sale_pct_of_float_90d >= 0.50)
    )

    return {
        "discretionary_sellers": sorted(discretionary_sellers),
        "plan_10b5_1_sellers": sorted(plan_10b5_1_sellers),
        "sale_filings_count": sale_filings_count,
        "total_sale_usd": total_sale_usd,
        "buy_insiders": sorted(buy_insiders),
        "total_buy_usd": total_buy_usd,
        "cluster_discretionary": cluster_discretionary,
        "cluster_10b5_1_only": cluster_10b5_1_only,
        "material_dilution_forms": sorted(set(material_dilution)),
        "routine_equity_forms": sorted(set(routine_equity)),
        "debt_default_8k_30d": bool(debt_default_filings),
        "debt_default_filings": sorted(set(debt_default_filings)),
        "sale_filings_90d": sale_filings_90d,
        "discretionary_sellers_90d": sorted(discretionary_sellers_90d),
        "plan_10b5_1_sellers_90d": sorted(plan_10b5_1_sellers_90d),
        "total_sale_usd_90d": total_sale_usd_90d,
        "total_sale_shares_90d": total_sale_shares_90d,
        "discretionary_sale_usd_90d": discretionary_sale_usd_90d,
        "discretionary_sale_shares_90d": discretionary_sale_shares_90d,
        "discretionary_sale_pct_of_float_90d": discretionary_sale_pct_of_float_90d,
        "buy_insiders_90d": sorted(buy_insiders_90d),
        "total_buy_usd_90d": total_buy_usd_90d,
        "total_buy_shares_90d": total_buy_shares_90d,
        "net_insider_usd_90d": net_insider_usd_90d,
        "sale_pct_of_float_90d": sale_pct_of_float_90d,
        "max_seller_pct_sold_90d": max_seller_pct_sold_90d,
        "sustained_discretionary_selling_90d": sustained_discretionary_selling_90d,
    }


def fetch_finnhub_news(
    ticker: str,
    api_key: str,
    now_utc: dt.datetime,
    *,
    errors: list[tuple[str, bool]] | None = None,
) -> list[dict[str, Any]]:
    """Fetch structured company news from Finnhub free API."""
    if not api_key:
        return []
    to_date = now_utc.date().isoformat()
    from_date = (now_utc.date() - dt.timedelta(days=3)).isoformat()
    url = (
        f"https://finnhub.io/api/v1/company-news?symbol={urllib.parse.quote(ticker)}"
        f"&from={from_date}&to={to_date}&token={urllib.parse.quote(api_key)}"
    )
    items: list[dict[str, Any]] = []
    try:
        data = json.loads(http_get(url).decode("utf-8"))
        if not isinstance(data, list):
            return []
        for entry in data:
            title = (entry.get("headline") or "").strip()
            link = (entry.get("url") or "").strip()
            source = (entry.get("source") or "Finnhub").strip()
            ts = entry.get("datetime")
            pub_dt = dt.datetime.fromtimestamp(int(ts), tz=dt.timezone.utc) if ts else None
            if title and link and not NOISE_PATTERN.search(title):
                items.append(
                    {
                        "title": title,
                        "link": link,
                        "source": source,
                        "published": pub_dt,
                    }
                )
    except Exception as exc:
        if errors is not None:
            reason, retryable = _classify_fetch_error(exc)
            errors.append((f"finnhub: {reason}", retryable))
        print(f"[warn] Finnhub company news unavailable: {exc}", file=sys.stderr)
    return items


def parse_rss_items(xml_bytes: bytes, source_fallback: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    root = ET.fromstring(xml_bytes)
    for item in root.findall(".//item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        pub_raw = (item.findtext("pubDate") or "").strip()
        source_el = item.find("source")
        source = (source_el.text.strip() if source_el is not None and source_el.text else source_fallback)
        pub_dt: dt.datetime | None = None
        if pub_raw:
            try:
                parsed = email.utils.parsedate_to_datetime(pub_raw)
                pub_dt = parsed.astimezone(dt.timezone.utc) if parsed.tzinfo else parsed.replace(tzinfo=dt.timezone.utc)
            except Exception:
                pub_dt = None
        if title and link and not NOISE_PATTERN.search(title):
            items.append(
                {
                    "title": title,
                    "link": link,
                    "source": source,
                    "published": pub_dt,
                }
            )
    return items


FINANCE_CONTEXT_RE = re.compile(
    r"\b(stock|shares|nyse|nasdaq|earnings|quarter|q[1-4]|guidance|analyst|price\s+target|target|ipo|sec|short|puts|calls|rally|selloff|sell-off|inc\.?|corp\.?|group|holdings|ceo|cfo|revenue|eps|dividend|downgrade|upgrade|wall\s+street|investors?|market\s+cap|valuation|filing|10-[kq]|8-k|6-k)\b",
    re.IGNORECASE,
)


def build_google_news_query(ticker: str, company_name: str = "", custom_query: str = "") -> str:
    """Build a strict entity-disambiguated Google News RSS query (never bare short tickers <=4 chars)."""
    q_override = (custom_query or "").strip()
    if q_override:
        return f"{q_override} when:3d"
    tk = ticker.strip().upper()
    comp = (company_name or "").strip()
    if comp:
        return f'"{comp}" OR "{tk} stock" OR "NYSE:{tk}" OR "NASDAQ:{tk}" when:3d'
    return f'"{tk} stock" OR "NYSE:{tk}" OR "NASDAQ:{tk}" when:3d'


def _company_core_phrases(company_name: str) -> list[str]:
    """Derive distinctive lowercase entity phrases from company_name (stripping legal suffixes)."""
    comp = (company_name or "").strip()
    if not comp:
        return []
    cleaned = re.sub(
        r",?\s*\b(inc\.?|corp\.?|corporation|ltd\.?|limited|plc|llc|n\.v\.|s\.a\.|co\.?)\b\.?",
        "",
        comp,
        flags=re.IGNORECASE,
    ).strip()
    phrases: list[str] = []
    if cleaned and len(cleaned) >= 4:
        phrases.append(cleaned.lower())
    # Drop trailing "Group" / "Holdings" if multi-word (e.g. "Nebius Group" -> "nebius")
    stripped_gh = re.sub(r"\s+\b(group|holdings)\b$", "", cleaned, flags=re.IGNORECASE).strip()
    if stripped_gh and len(stripped_gh) >= 5 and stripped_gh.lower() not in phrases:
        phrases.append(stripped_gh.lower())
    return phrases


def is_headline_relevant(
    title: str,
    ticker: str,
    company_name: str = "",
    *,
    is_finnhub: bool = False,
) -> bool:
    """Verify headline entity relevance and reject noise / cross-domain collisions (spec: docs/specs/stock/news-catalyst.md §3)."""
    if not title or NOISE_PATTERN.search(title):
        return False
    tk = ticker.strip().upper()
    exclude_pat = TICKER_EXCLUDE_PATTERNS.get(tk)
    if exclude_pat and exclude_pat.search(title):
        return False
    if is_finnhub:
        return True

    title_lo = title.lower()
    # 1. Explicit company phrase hit (e.g. "nebius", "rocket companies", "bloom energy", "erock")
    for phrase in _company_core_phrases(company_name):
        if re.search(rf"\b{re.escape(phrase)}\b", title_lo):
            return True

    # 2. Explicit parenthetical or exchange-qualified ticker: (EROC), NYSE:RKT, NASDAQ:NBIS
    if re.search(rf"(\({re.escape(tk)}\)|\b(?:NYSE|NASDAQ|AMEX):\s*{re.escape(tk)}\b|\${re.escape(tk)}\b)", title):
        return True

    # 3. Standalone ticker token accompanied by finance context
    if re.search(rf"\b{re.escape(tk)}\b", title) and FINANCE_CONTEXT_RE.search(title):
        return True

    return False


def normalize_headline_key(title: str) -> str:
    """Strip trailing ' - Publisher' / ' | Publisher' suffix and normalize to a deduplication stem."""
    s = (title or "").strip()
    # Strip trailing Google News / aggregator publisher suffix (" - The Motley Fool", " | Reuters")
    m = re.match(r"^(.{18,}?)\s+(?:-|—|\|)\s+([A-Za-z0-9&.,'’\s]{2,45})$", s)
    if m:
        s = m.group(1).strip()
    s = re.sub(r"['’]s\b", "", s)
    norm = re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()
    return norm


HEADLINE_STOPWORDS = frozenset({
    "the", "a", "an", "and", "or", "for", "to", "of", "in", "on", "at", "by", "as", "is", "are",
    "was", "were", "be", "its", "it", "this", "that", "with", "from", "stock", "shares", "inc",
    "corp", "group", "energy", "company", "why", "how", "what", "here", "heres", "after", "amid",
})


def _significant_tokens(stem: str) -> set[str]:
    return {t for t in stem.split() if len(t) >= 2 and t not in HEADLINE_STOPWORDS}


def _token_jaccard(a: str, b: str) -> float:
    ta = _significant_tokens(a) or set(a.split())
    tb = _significant_tokens(b) or set(b.split())
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def _has_non_latin_script(text: str) -> bool:
    """Return True if text contains CJK/Hangul/Cyrillic characters (e.g. Korean aggregator reprints in US RSS)."""
    return bool(re.search(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af\u0400-\u04ff]", text or ""))


def _is_peer_readthrough_headline(
    title: str,
    ticker: str,
    company_name: str,
    peers: list[tuple[str, str]],
) -> bool:
    """Return True when a headline focuses on a peer ticker/name without mentioning the subject entity."""
    if not peers:
        return False
    tk = ticker.strip().upper()
    title_lo = title.lower()
    if re.search(rf"\b{re.escape(tk)}\b", title):
        return False
    for phrase in _company_core_phrases(company_name):
        if re.search(rf"\b{re.escape(phrase)}\b", title_lo):
            return False
    for p_tk, p_name in peers:
        if re.search(rf"\b{re.escape(p_tk)}\b", title):
            return True
        for p_phrase in _company_core_phrases(p_name):
            if re.search(rf"\b{re.escape(p_phrase)}\b", title_lo):
                return True
    return False


def is_primary_entity_headline(title: str, ticker: str, company_name: str = "") -> bool:
    """Return True if headline explicitly names the ticker, company base name, or ticker core product/entity keywords."""
    if not title:
        return False
    tk = (ticker or "").strip().upper()
    if tk and re.search(rf"\b{re.escape(tk)}\b", title):
        return True
    title_lo = title.lower()
    for phrase in _company_core_phrases(company_name):
        if re.search(rf"\b{re.escape(phrase)}\b", title_lo):
            return True
    for kw in TICKER_ENTITY_KEYWORDS.get(tk, ()):
        if re.search(rf"\b{re.escape(kw)}\b", title_lo):
            return True
    return False


def prioritize_catalyst_headlines(
    recent: list[dict[str, Any]],
    ticker: str,
    company_name: str = "",
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Split recent news into (catalyst_hits, other_items), prioritizing primary-entity headlines on mega-cap news floods (>50 items)."""
    catalyst_hits = [n for n in recent if n.get("tags")]
    other_items = [n for n in recent if not n.get("tags")]
    if len(recent) <= 50:
        return catalyst_hits, other_items

    epoch = dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc)

    def _tier(item: dict[str, Any]) -> int:
        is_prim = (
            bool(item["is_primary_entity"])
            if "is_primary_entity" in item
            else is_primary_entity_headline(item.get("title") or "", ticker, company_name)
        )
        is_roundup = bool(ROUNDUP_HEADLINE_RE.search(item.get("title") or ""))
        is_peer = bool(item.get("is_peer_readthrough"))
        if is_prim and not is_roundup and not is_peer:
            return 3
        if is_prim and is_roundup:
            return 2
        if is_peer and not is_roundup:
            return 1
        return 0

    def _rank_bucket(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        scored = [(_tier(it), it.get("published") or epoch, it) for it in items]
        scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
        if sum(1 for t, _, _ in scored if t >= 2) >= 3:
            return [it for t, _, it in scored if t > 0]
        return [it for _, _, it in scored]

    return _rank_bucket(catalyst_hits), _rank_bucket(other_items)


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
    all_items: list[dict[str, Any]] = []
    errors: list[tuple[str, bool]] = []
    fh_key = FINNHUB_API_KEY if api_key is None else api_key
    comp = COMPANY_NAME if company_name is None else company_name
    lb_hours = LOOKBACK_HOURS if lookback_hours is None else lookback_hours
    sources_attempted = 0
    sources_succeeded = 0

    # 1. Finnhub structured company news (when API key is configured)
    if fh_key:
        sources_attempted += 1
        err_before = len(errors)
        fh_items = fetch_finnhub_news(ticker, fh_key, now_utc, errors=errors)
        for it in fh_items:
            it["_is_finnhub"] = True
        all_items.extend(fh_items)
        if len(errors) == err_before:
            sources_succeeded += 1

    # 2. Verified Free RSS: Google News only (Yahoo Finance RSS removed due to cloud-IP 429 blocks)
    q_override = (os.getenv("NEWS_QUERY", "") if custom_query is None else custom_query).strip()
    query = build_google_news_query(ticker, comp, q_override)
    gnews_url = f"https://news.google.com/rss/search?q={urllib.parse.quote(query)}&hl=en-US&gl=US&ceid=US:en"
    sources_attempted += 1
    try:
        raw = http_get(gnews_url)
        rss_items = parse_rss_items(raw, "Google News")
        for it in rss_items:
            it["_is_finnhub"] = False
        all_items.extend(rss_items)
        sources_succeeded += 1
    except Exception as exc:
        reason, retryable = _classify_fetch_error(exc)
        errors.append((f"Google News: {reason}", retryable))
        print(f"[warn] Failed to fetch RSS (Google News): {exc}", file=sys.stderr)

    peers = PEER_GROUPS.get(ticker.upper(), [])
    # Publisher-suffix-invariant & semantic token-Jaccard deduplication (prefer English Latin publishers)
    kept_stems: list[str] = []
    seen_prefix: set[str] = set()
    deduped: list[dict[str, Any]] = []
    # Prefer Finnhub over Google News, and English Latin publishers over non-Latin reprints when timestamps tie
    for item in sorted(
        all_items,
        key=lambda x: (
            0 if _has_non_latin_script(x.get("source") or "") else 1,
            x["published"] or dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc),
            1 if x.get("_is_finnhub") else 0,
        ),
        reverse=True,
    ):
        is_fh = bool(item.pop("_is_finnhub", False))
        if not is_headline_relevant(item["title"], ticker, comp, is_finnhub=is_fh):
            continue
        if _has_non_latin_script(item.get("source") or "") or _has_non_latin_script(item["title"]):
            # Suppress foreign-script aggregator reprints whenever at least 1 clean English headline exists
            if deduped:
                continue
        stem = normalize_headline_key(item["title"])
        prefix = stem[:70]
        if not stem or prefix in seen_prefix:
            continue
        if len(stem.split()) >= 4 and any(_token_jaccard(stem, prev) >= 0.55 for prev in kept_stems):
            continue
        seen_prefix.add(prefix)
        kept_stems.append(stem)
        tags = [label for label, pattern in CATALYST_RULES if pattern.search(item["title"])]
        item["tags"] = tags
        item["is_peer_readthrough"] = _is_peer_readthrough_headline(item["title"], ticker, comp, peers)
        item["is_primary_entity"] = is_primary_entity_headline(item["title"], ticker, comp)
        deduped.append(item)
    deduped.sort(
        key=lambda x: x["published"] or dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc),
        reverse=True,
    )

    if feed_states is not None:
        if deduped:
            feed_states["news_feed"] = make_feed_state(
                "News (`Finnhub / Google RSS`)",
                "ok",
                as_of=f"{lb_hours}h window",
                detail=f"{len(deduped)} headlines ({sources_succeeded}/{sources_attempted} feeds)",
            )
        elif sources_succeeded == 0 and errors:
            feed_states["news_feed"] = make_feed_state(
                "News (`Finnhub / Google RSS`)",
                "unavailable",
                as_of=f"{lb_hours}h window",
                reason="; ".join(r for r, _ in errors[:2]),
                retryable=any(rt for _, rt in errors),
            )
        else:
            feed_states["news_feed"] = make_feed_state(
                "News (`Finnhub / Google RSS`)",
                "degraded",
                as_of=f"{lb_hours}h window",
                reason="no_matching_headlines",
                retryable=False,
                detail=f"0 headlines ({sources_succeeded}/{sources_attempted} feeds)",
            )
    return deduped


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
    core = compute_ohlcv_core(bars, rv_decimals=1)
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
        sym = urllib.parse.quote(ticker.strip().upper())
        try:
            payload = json.loads(
                tauric_http_get(f"/v1/securities/{sym}/history?interval=1d&limit={int(limit)}", api_key).decode("utf-8")
            )
            res = parse_tauric_ohlcv_history(payload)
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
    limit: int = 260,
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
                payload = json.loads(
                    tauric_http_get(
                        f"/v1/securities/{urllib.parse.quote(sym)}/history?interval=1d&limit={int(limit)}",
                        api_key,
                    ).decode("utf-8")
                )
                parsed = parse_tauric_ohlcv_history(payload)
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
    if not csv_path.exists():
        return {"_meta": {"date": "", "age_days": None, "stale": False, "missing": True, "col_dates": {}, "wow_deltas": {}}}
    dated_rows: list[tuple[dt.date, str, dict[str, str]]] = []
    try:
        with csv_path.open("r", encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f)
            for row in reader:
                d_raw = (row.get("date") or "").strip()[:10]
                if not d_raw:
                    continue
                try:
                    d_obj = dt.date.fromisoformat(d_raw)
                except ValueError:
                    continue
                clean_row = {
                    k.strip(): v.strip()
                    for k, v in row.items()
                    if k and v is not None and v.strip()
                }
                dated_rows.append((d_obj, d_raw, clean_row))
    except Exception as exc:
        print(f"[warn] Could not read {csv_path}: {exc}", file=sys.stderr)
        return {"_meta": {"date": "", "age_days": None, "stale": False, "error": str(exc), "col_dates": {}, "wow_deltas": {}}}

    if not dated_rows:
        return {"_meta": {"date": "", "age_days": None, "stale": False, "missing": True, "col_dates": {}, "wow_deltas": {}}}

    dated_rows.sort(key=lambda x: x[0])
    latest_d, latest_str, latest_row = dated_rows[-1]
    age = _csv_row_age_days(latest_str, ref_date)
    if age is not None and age > max_age_days:
        return {
            "_meta": {
                "date": latest_str,
                "age_days": age,
                "stale": True,
                "missing": False,
                "col_dates": {},
                "wow_deltas": {},
            }
        }

    out: dict[str, Any] = dict(latest_row)
    col_dates: dict[str, str] = {k: latest_str for k in latest_row if k != "date"}

    # Optional explicit sparse-column lookback within TTL, tagged with its TRUE row date
    if fallback_cols:
        for col in fallback_cols:
            if out.get(col):
                continue
            for _prev_d, prev_str, prev_row in reversed(dated_rows[:-1]):
                val = prev_row.get(col)
                if not val:
                    continue
                prev_age = _csv_row_age_days(prev_str, ref_date)
                if prev_age is not None and prev_age > max_age_days:
                    break
                out[col] = val
                col_dates[col] = prev_str
                break

    # Optional ~WoW (5–12 calendar day lookback) trend velocity deltas on multi-row history CSVs
    wow_deltas: dict[str, float] = {}
    if wow_cols and len(dated_rows) >= 2:
        for col in wow_cols:
            cur_v = _parse_float(out.get(col, ""))
            if cur_v is None:
                continue
            ref_val: float | None = None
            for prev_d, _, prev_row in reversed(dated_rows[:-1]):
                gap = (latest_d - prev_d).days
                if gap < 4:
                    continue
                if gap > 14:
                    break
                pv = _parse_float(prev_row.get(col, ""))
                if pv is not None:
                    ref_val = pv
                    break
            if ref_val is not None:
                wow_deltas[col] = round(cur_v - ref_val, 3)

    out["_meta"] = {
        "date": latest_str,
        "age_days": age,
        "stale": False,
        "missing": False,
        "col_dates": col_dates,
        "wow_deltas": wow_deltas,
    }
    return out


def _latest_nonempty_csv_values(csv_path: Path) -> dict[str, str]:
    """Backward-compatible wrapper returning the latest date-coherent CSV row (no cross-row stitching)."""
    snap = _load_csv_snapshot(csv_path)
    return {k: v for k, v in snap.items() if k != "_meta" and isinstance(v, str)}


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


def load_nbis_cross_monitor_context(repo_root: Path | None = None) -> dict[str, Any]:
    """Backward-compatible wrapper for NBIS cross-monitor CSV loading."""
    return load_cross_monitor_context("NBIS", repo_root=repo_root)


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
            (us10y is not None and us10y >= 4.75)
            or (real10 is not None and real10 >= 2.50)
            or shock_reg
        ):
            score -= 2
            s7_deducted += 2
            cap_half = True
            if us10y is not None and us10y >= 4.75:
                reason_s = f"10Y UST {us10y:.2f}%"
            elif real10 is not None and real10 >= 2.50:
                reason_s = f"10Y Real {real10:.2f}%"
            else:
                reason_s = str(fw.get("regime") or fw_reg)
            risk_flags.append(f"**REFI FREEZE HEADWIND (`{reason_s}`) — half-weight cap**")
        elif rate_sens == "real_10y" and real10 is not None and real10 >= 2.50:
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
            if crwv_cds is not None and crwv_cds >= 1300.0:
                cred_ded = max(cred_ded, 2)
                risk_flags.append(f"**NEOCLOUD CREDIT ACUTE STRESS (`CRWV CDS {crwv_cds:,.0f} bp`)**")
            elif crwv_cds is not None and crwv_cds >= 1000.0:
                cred_ded = max(cred_ded, 1)
                risk_flags.append(f"**NEOCLOUD CREDIT OVERHANG (`CRWV CDS {crwv_cds:,.0f} bp`)**")
            if "CAUTIOUS / NO NEW NEOCLOUD ADDS" in c_dir:
                cap_veto = True
                risk_flags.append("**CREDIT DIRECTIVE: `CAUTIOUS / NO NEW NEOCLOUD ADDS`**")
        elif credit_exp == "dc_offtaker":
            orcl_cds = _parse_float(credit.get("orcl_5y_bp", ""))
            if orcl_cds is not None and orcl_cds >= 400.0:
                cred_ded = max(cred_ded, 2)
                risk_flags.append(f"**OFFTAKER CREDIT ACUTE STRESS (`ORCL CDS {orcl_cds:,.0f} bp`)**")
            elif orcl_cds is not None and orcl_cds >= 250.0:
                cred_ded = max(cred_ded, 1)
                risk_flags.append(f"**OFFTAKER CREDIT OVERHANG (`ORCL CDS {orcl_cds:,.0f} bp`)**")

        if credit_exp != "none" and (
            (hyp5 is not None and hyp5 >= 85.0)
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
        elif pm_reg == "ASYMMETRIC LONG":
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


def parse_tauric_options_chain_greeks(
    chain_payload: Any,
    *,
    spot_fallback: float | None = None,
) -> dict[str, Any]:
    """Parse single-expiry Tauric /v1/securities/{symbol}/options chain with Greeks into ATM IV,
    25-delta Put-Call IV skew, unsigned OI-GEX ($M per 1% move), ATM straddle move & bid-ask liquidity.

    Normative spec: docs/specs/stock/execution-vol-options.md §5.3.
    """
    if not isinstance(chain_payload, dict):
        return {}
    rows = [r for r in (chain_payload.get("data") or []) if isinstance(r, dict) and isinstance(r.get("contract"), dict)]
    if not rows:
        return {}
    underlying = chain_payload.get("underlying") if isinstance(chain_payload.get("underlying"), dict) else {}
    spot = _parse_float(underlying.get("close")) or spot_fallback
    if not spot or spot <= 0:
        return {}

    calls = [
        r for r in rows
        if str(r["contract"].get("right") or "").lower() == "call"
        and _parse_float(r.get("implied_volatility")) is not None
        and _parse_float(r.get("implied_volatility")) > 0
        and _parse_float(r["contract"].get("strike")) is not None
    ]
    puts = [
        r for r in rows
        if str(r["contract"].get("right") or "").lower() == "put"
        and _parse_float(r.get("implied_volatility")) is not None
        and _parse_float(r.get("implied_volatility")) > 0
        and _parse_float(r["contract"].get("strike")) is not None
    ]

    atm_iv_pct: float | None = None
    straddle_pct: float | None = None
    atm_ba_pct: float | None = None
    skew_25d_pts: float | None = None

    if calls and puts:
        atm_c = min(calls, key=lambda r: abs(float(r["contract"]["strike"]) - spot))
        atm_p = min(puts, key=lambda r: abs(float(r["contract"]["strike"]) - spot))
        iv_c = float(atm_c["implied_volatility"]) * 100.0
        iv_p = float(atm_p["implied_volatility"]) * 100.0
        atm_iv_pct = round(0.5 * (iv_c + iv_p), 1)

        def _mid_and_ba(r: dict[str, Any]) -> tuple[float | None, float | None]:
            bk = r.get("book") if isinstance(r.get("book"), dict) else {}
            bid = _parse_float(bk.get("bid"))
            ask = _parse_float(bk.get("ask"))
            if bid is not None and bid > 0 and ask is not None and ask > 0 and ask >= bid:
                mid = 0.5 * (bid + ask)
                ba = ((ask - bid) / mid) * 100.0 if mid > 0 else None
                return mid, ba
            lp = _parse_float(r.get("last_price"))
            return (lp if lp and lp > 0 else None), None

        c_mid, c_ba = _mid_and_ba(atm_c)
        p_mid, p_ba = _mid_and_ba(atm_p)
        if c_mid is not None and p_mid is not None:
            straddle_pct = round(((c_mid + p_mid) / spot) * 100.0, 1)
        ba_vals = [x for x in (c_ba, p_ba) if x is not None]
        if ba_vals:
            atm_ba_pct = round(sum(ba_vals) / len(ba_vals), 1)

        # 25-delta Put minus 25-delta Call IV skew (in vol points); guard delta proximity within ±0.15
        c_delta = [r for r in calls if _parse_float(r.get("delta")) is not None]
        p_delta = [r for r in puts if _parse_float(r.get("delta")) is not None]
        if c_delta and p_delta:
            c25 = min(c_delta, key=lambda r: abs(float(r["delta"]) - 0.25))
            p25 = min(p_delta, key=lambda r: abs(float(r["delta"]) + 0.25))
            if abs(float(c25["delta"]) - 0.25) <= 0.15 and abs(float(p25["delta"]) + 0.25) <= 0.15:
                skew_25d_pts = round(
                    (float(p25["implied_volatility"]) - float(c25["implied_volatility"])) * 100.0, 1
                )

    # Unsigned OI-GEX ($M per 1% spot move): sum(gamma * OI * multiplier * spot^2 * 0.01) / 1e6
    gex_usd = 0.0
    for r in rows:
        g = _parse_float(r.get("gamma"))
        oi = _parse_float(r.get("open_interest"))
        mult = _parse_float(r["contract"].get("multiplier")) or 100.0
        if g is not None and g > 0 and oi is not None and oi > 0:
            gex_usd += g * oi * mult * (spot * spot) * 0.01
    oi_gex_m = round(gex_usd / 1e6, 2) if gex_usd > 0 else None

    return {
        "contracts": len(rows),
        "atm_iv_pct": atm_iv_pct,
        "skew_25d_pts": skew_25d_pts,
        "oi_gex_m": oi_gex_m,
        "straddle_pct": straddle_pct,
        "atm_ba_pct": atm_ba_pct,
    }


def parse_tauric_options_positioning(
    symbol: str,
    total_payload: Any,
    expiry_payload: Any,
    strike_payload: Any,
    *,
    front_chain_payload: Any = None,
    next_chain_payload: Any = None,
) -> dict[str, Any]:
    """Parse Tauric options breakdown + optional near-expiry chain Greeks into Call/Put OI Walls,
    Max Pain, 25D Put-Call IV Skew, Unsigned OI-GEX, Front/Next IV Term Ratio & ATM Bid-Ask spread.

    Normative spec: docs/specs/stock/execution-vol-options.md §5.2–5.3.
    """
    if not isinstance(expiry_payload, dict) or not isinstance(strike_payload, dict):
        raise ValueError(f"Tauric options payload malformed for {symbol}")
    underlying = expiry_payload.get("underlying") if isinstance(expiry_payload.get("underlying"), dict) else {}
    spot = _parse_float(underlying.get("close"))
    if spot is None or spot <= 0:
        raise ValueError(f"Tauric options payload missing positive spot close for {symbol}")
    session_date = _clean_text(expiry_payload.get("session_date") or strike_payload.get("session_date"))

    exp_rows = [r for r in (expiry_payload.get("data") or []) if isinstance(r, dict) and r.get("expiry")]
    exp_rows.sort(key=lambda r: str(r.get("expiry") or ""))

    tot_vol = tot_call_oi = tot_put_oi = 0
    if isinstance(total_payload, dict) and isinstance(total_payload.get("data"), list) and total_payload["data"]:
        trow = total_payload["data"][0]
        if isinstance(trow, dict):
            vobj = trow.get("volume") if isinstance(trow.get("volume"), dict) else {}
            oobj = trow.get("open_interest") if isinstance(trow.get("open_interest"), dict) else {}
            tot_vol = int(_parse_float(vobj.get("call")) or 0) + int(_parse_float(vobj.get("put")) or 0)
            tot_call_oi = int(_parse_float(oobj.get("call")) or 0)
            tot_put_oi = int(_parse_float(oobj.get("put")) or 0)
    else:
        for erow in exp_rows:
            vobj = erow.get("volume") if isinstance(erow.get("volume"), dict) else {}
            oobj = erow.get("open_interest") if isinstance(erow.get("open_interest"), dict) else {}
            tot_vol += int(_parse_float(vobj.get("call")) or 0) + int(_parse_float(vobj.get("put")) or 0)
            tot_call_oi += int(_parse_float(oobj.get("call")) or 0)
            tot_put_oi += int(_parse_float(oobj.get("put")) or 0)

    nearest = exp_rows[0] if exp_rows else {}
    near_exp = _clean_text(nearest.get("expiry"))
    next_exp = _clean_text(exp_rows[1].get("expiry")) if len(exp_rows) >= 2 else ""
    near_v = nearest.get("volume") if isinstance(nearest.get("volume"), dict) else {}
    near_vol = int(_parse_float(near_v.get("call")) or 0) + int(_parse_float(near_v.get("put")) or 0)
    near_share_pct = round((near_vol / tot_vol) * 100.0, 1) if tot_vol > 0 else None
    max_pain = _parse_float(nearest.get("max_pain"))
    max_pain_dist_pct = round(((max_pain / spot) - 1.0) * 100.0, 2) if max_pain is not None else None

    strike_rows = [
        r for r in (strike_payload.get("data") or [])
        if isinstance(r, dict) and _parse_float(r.get("strike")) is not None
    ]

    def _oi_side(r: dict[str, Any], side: str) -> int:
        o = r.get("open_interest") if isinstance(r.get("open_interest"), dict) else {}
        return int(_parse_float(o.get(side)) or 0)

    call_cands = [r for r in strike_rows if spot * 0.98 <= float(r["strike"]) <= spot * 1.20]
    if not call_cands:
        call_cands = [r for r in strike_rows if float(r["strike"]) >= spot * 0.98]
    cw_row = max(call_cands, key=lambda r: _oi_side(r, "call"), default=None)

    put_cands = [r for r in strike_rows if spot * 0.80 <= float(r["strike"]) <= spot * 1.02]
    if not put_cands:
        put_cands = [r for r in strike_rows if float(r["strike"]) <= spot * 1.02]
    pw_row = max(put_cands, key=lambda r: _oi_side(r, "put"), default=None)

    call_wall = float(cw_row["strike"]) if cw_row and _oi_side(cw_row, "call") > 0 else None
    call_wall_oi = _oi_side(cw_row, "call") if call_wall is not None and cw_row else None
    put_wall = float(pw_row["strike"]) if pw_row and _oi_side(pw_row, "put") > 0 else None
    put_wall_oi = _oi_side(pw_row, "put") if put_wall is not None and pw_row else None

    # Optional near-expiry contract Greeks (25D skew, unsigned OI-GEX, term kink, straddle, ATM spread)
    g_front = parse_tauric_options_chain_greeks(front_chain_payload, spot_fallback=spot) if front_chain_payload else {}
    g_next = parse_tauric_options_chain_greeks(next_chain_payload, spot_fallback=spot) if next_chain_payload else {}
    front_iv = g_front.get("atm_iv_pct")
    next_iv = g_next.get("atm_iv_pct")
    iv_term_ratio = round(front_iv / next_iv, 2) if (front_iv and next_iv and next_iv > 0) else None
    # Prefer 2nd-expiry 25D skew if available (less expiry-pin distortion), else front
    skew_25d = g_next.get("skew_25d_pts") if g_next.get("skew_25d_pts") is not None else g_front.get("skew_25d_pts")
    gex_parts = [x for x in (g_front.get("oi_gex_m"), g_next.get("oi_gex_m")) if x is not None]
    oi_gex_m = round(sum(gex_parts), 2) if gex_parts else None
    next_atm_ba_pct = g_next.get("atm_ba_pct")
    exec_atm_ba_pct = next_atm_ba_pct if next_atm_ba_pct is not None else g_front.get("atm_ba_pct")

    # Wall / Max-Pain pin proximity within 3% of spot
    pin_notes: list[str] = []
    for lbl, lv in (("Call Wall", call_wall), ("Put Wall", put_wall), ("Max Pain", max_pain)):
        if lv is not None and spot > 0 and abs((lv / spot) - 1.0) <= 0.03:
            pin_notes.append(f"near {lbl} ${lv:g} ({((lv / spot) - 1.0) * 100.0:+.1f}%)")

    pc_oi_ratio = round(tot_put_oi / tot_call_oi, 2) if tot_call_oi > 0 else None
    return {
        "symbol": symbol.upper(),
        "session_date": session_date,
        "spot": spot,
        "total_vol": tot_vol,
        "total_oi": tot_call_oi + tot_put_oi,
        "pc_oi_ratio": pc_oi_ratio,
        "nearest_expiry": near_exp,
        "next_expiry": next_exp,
        "nearest_vol_share_pct": near_share_pct,
        "max_pain": max_pain,
        "max_pain_dist_pct": max_pain_dist_pct,
        "call_wall": call_wall,
        "call_wall_oi": call_wall_oi,
        "put_wall": put_wall,
        "put_wall_oi": put_wall_oi,
        "front_atm_iv_pct": front_iv,
        "next_atm_iv_pct": next_iv,
        "iv_term_ratio": iv_term_ratio,
        "skew_25d_pts": skew_25d,
        "oi_gex_m": oi_gex_m,
        "front_straddle_pct": g_front.get("straddle_pct"),
        "front_atm_ba_pct": g_front.get("atm_ba_pct"),
        "next_atm_ba_pct": next_atm_ba_pct,
        "exec_atm_ba_pct": exec_atm_ba_pct,
        "pin_notes": pin_notes,
    }


def fetch_tauric_options(
    ticker: str,
    api_key: str,
    *,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Fetch unsigned options OI walls, Max Pain, 25D Skew & near-expiry unsigned OI-GEX from Tauric API (optional)."""
    if not api_key:
        if feed_states is not None:
            feed_states["tauric_options"] = make_feed_state(
                "Tauric (`Options Breakdown & Walls`)",
                "unavailable",
                reason="not_configured (TAURIC_API_KEY unset)",
                retryable=False,
            )
        return None
    sym = urllib.parse.quote(ticker.strip().upper())
    try:
        # Round-trip 1: by=expiry fails fast in 1 call on unsupported tickers and yields exact totals when unpaginated.
        exp_p = json.loads(
            tauric_http_get(f"/v1/securities/{sym}/options/breakdown?by=expiry&limit=50", api_key).decode("utf-8")
        )
        exp_dates = sorted(
            str(r.get("expiry") or "") for r in (exp_p.get("data") or []) if isinstance(r, dict) and r.get("expiry")
        )

        def _fetch_opt_chain(exp_date: str) -> Any:
            try:
                return json.loads(
                    tauric_http_get(
                        f"/v1/securities/{sym}/options?expiry={urllib.parse.quote(exp_date)}&limit=100",
                        api_key,
                    ).decode("utf-8")
                )
            except Exception:
                return None

        def _fetch_opt_total() -> Any:
            try:
                return json.loads(tauric_http_get(f"/v1/securities/{sym}/options/breakdown", api_key).decode("utf-8"))
            except Exception:
                return None

        # Round-trip 2: fetch strike OI walls + nearest 2 expiry chains (and total fallback only if expiry page truncated) in parallel.
        sub_tasks: dict[str, Any] = {
            "strike": lambda: json.loads(
                tauric_http_get(
                    f"/v1/securities/{sym}/options/breakdown?by=strike&sort=open_interest&limit=30",
                    api_key,
                ).decode("utf-8")
            ),
        }
        if exp_p.get("next_cursor"):
            sub_tasks["total"] = _fetch_opt_total
        if exp_dates:
            d0 = exp_dates[0]
            sub_tasks["front"] = lambda d=d0: _fetch_opt_chain(d)
        if len(exp_dates) >= 2:
            d1 = exp_dates[1]
            sub_tasks["next"] = lambda d=d1: _fetch_opt_chain(d)

        sub_res = run_parallel(sub_tasks, max_workers=len(sub_tasks))
        stk_p = sub_res["strike"]
        tot_p = sub_res.get("total")
        front_ch = sub_res.get("front")
        next_ch = sub_res.get("next")

        res = parse_tauric_options_positioning(
            ticker,
            tot_p,
            exp_p,
            stk_p,
            front_chain_payload=front_ch,
            next_chain_payload=next_ch,
        )
        if feed_states is not None:
            bits = []
            if res.get("call_wall") is not None:
                bits.append(f"CW ${res['call_wall']:g}")
            if res.get("put_wall") is not None:
                bits.append(f"PW ${res['put_wall']:g}")
            if res.get("max_pain") is not None:
                bits.append(f"MP ${res['max_pain']:g}")
            if res.get("skew_25d_pts") is not None:
                bits.append(f"25Δ Skew {res['skew_25d_pts']:+.1f}pts")
            if res.get("oi_gex_m") is not None:
                bits.append(f"OI-GEX ${res['oi_gex_m']:.1f}M/1%")
            feed_states["tauric_options"] = make_feed_state(
                "Tauric (`Options Breakdown & Walls`)",
                "ok",
                as_of=res.get("session_date") or "live",
                detail=" · ".join(bits) if bits else f"expiry {res.get('nearest_expiry', '')}",
            )
        return res
    except (httpx.HTTPStatusError, urllib.error.HTTPError) as exc:
        reason, retryable = _parse_tauric_http_error(exc)
        print(f"[warn] Tauric options breakdown unavailable for {ticker}: {reason}", file=sys.stderr)
        if feed_states is not None:
            feed_states["tauric_options"] = make_feed_state(
                "Tauric (`Options Breakdown & Walls`)",
                "unavailable",
                reason=reason,
                retryable=retryable,
            )
        return None
    except Exception as exc:
        reason, retryable = _classify_fetch_error(exc)
        print(f"[warn] Tauric options breakdown unavailable for {ticker}: {exc}", file=sys.stderr)
        if feed_states is not None:
            feed_states["tauric_options"] = make_feed_state(
                "Tauric (`Options Breakdown & Walls`)",
                "unavailable",
                reason=reason,
                retryable=retryable,
            )
        return None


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


def _clean_text(val: Any) -> str:
    if not isinstance(val, str):
        return ""
    return _common_clean_text(val)


def _extract_tauric_text_list(items: Any, limit: int = 6) -> list[str]:
    out: list[str] = []
    if not isinstance(items, list):
        return out
    for item in items:
        txt = _clean_text(item.get("text") if isinstance(item, dict) else item)
        if txt:
            out.append(txt)
        if len(out) >= limit:
            break
    return out


def _parse_tauric_http_error(exc: Exception) -> tuple[str, bool]:
    """Parse Tauric JSON error envelope ({error: {code, retry}}) into (reason, retryable)."""
    return _common_parse_tauric_http_error(exc, style="standard")


def tauric_http_get(path: str, api_key: str, timeout: int = 18) -> bytes:
    """Fetch JSON bytes from api.tauric.ai using Bearer auth with a strict byte bound."""
    return _common_tauric_http_get(path, api_key, timeout=timeout, max_bytes=TAURIC_MAX_BYTES)


def parse_tauric_digest(payload: Any) -> dict[str, Any]:
    """Validate and normalize a Tauric /v1/securities/{symbol}/digest response."""
    if not isinstance(payload, dict) or not isinstance(payload.get("content"), dict):
        raise ValueError("Tauric digest payload missing content object")
    content = payload["content"]
    headline = _clean_text(content.get("headline"))
    bullets: list[dict[str, str]] = []
    raw_bullets = content.get("bullets")
    if isinstance(raw_bullets, list):
        for b in raw_bullets:
            if not isinstance(b, dict):
                continue
            txt = _clean_text(b.get("text"))
            if not txt:
                continue
            bullets.append(
                {
                    "text": txt,
                    "polarity": _clean_text(b.get("polarity")).lower() or "neutral",
                    "event_type": _clean_text(b.get("event_type")).lower() or "other",
                }
            )
    watch_items = _extract_tauric_text_list(content.get("watch_items"), limit=5)
    if not headline and not bullets:
        raise ValueError("Tauric digest payload empty")
    return {
        "digest_date": _clean_text(payload.get("digest_date")),
        "generated_at": _clean_text(payload.get("generated_at")),
        "headline": headline,
        "bullets": bullets,
        "watch_items": watch_items,
    }


def parse_tauric_thesis(payload: Any) -> dict[str, Any]:
    """Validate and normalize a Tauric /v1/securities/{symbol}/thesis response."""
    if not isinstance(payload, dict) or not isinstance(payload.get("content"), dict):
        raise ValueError("Tauric thesis payload missing content object")
    content = payload["content"]
    narrative = _clean_text(content.get("narrative"))
    drivers = _extract_tauric_text_list(content.get("drivers"), limit=6)
    risks = _extract_tauric_text_list(content.get("risks"), limit=6)
    catalysts = _extract_tauric_text_list(content.get("catalysts"), limit=4)
    open_questions = _extract_tauric_text_list(content.get("open_questions"), limit=4)
    if not narrative and not drivers and not risks:
        raise ValueError("Tauric thesis payload empty")
    return {
        "revision": _clean_text(payload.get("revision")),
        "generated_at": _clean_text(payload.get("generated_at")),
        "narrative": narrative,
        "drivers": drivers,
        "risks": risks,
        "catalysts": catalysts,
        "open_questions": open_questions,
    }


def fetch_tauric_digest(
    ticker: str,
    api_key: str,
    *,
    ref_date: dt.date | None = None,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Fetch daily AI security digest from Tauric API (optional via TAURIC_API_KEY)."""
    if not api_key:
        if feed_states is not None:
            feed_states["tauric_digest"] = make_feed_state(
                "Tauric (`Security Digest`)",
                "unavailable",
                reason="not_configured (TAURIC_API_KEY unset)",
                retryable=False,
            )
        return None
    sym = urllib.parse.quote(ticker.strip().upper())
    try:
        payload = json.loads(tauric_http_get(f"/v1/securities/{sym}/digest", api_key).decode("utf-8"))
        digest = parse_tauric_digest(payload)
        as_of = digest.get("digest_date") or digest.get("generated_at", "")[:10] or "live"
        is_stale, age = _is_iso_date_stale(as_of, ref_date, 14)
        digest["stale"] = is_stale
        if feed_states is not None:
            feed_states["tauric_digest"] = make_feed_state(
                "Tauric (`Security Digest`)",
                "degraded" if is_stale else "ok",
                as_of=as_of,
                reason=f"stale_digest ({age}d >14d)" if is_stale else "",
                retryable=False,
                detail=f"{len(digest['bullets'])} bullets · {len(digest['watch_items'])} watch items",
            )
        return digest
    except (httpx.HTTPStatusError, urllib.error.HTTPError) as exc:
        reason, retryable = _parse_tauric_http_error(exc)
        print(f"[warn] Tauric digest unavailable for {ticker}: {reason}", file=sys.stderr)
        if feed_states is not None:
            feed_states["tauric_digest"] = make_feed_state(
                "Tauric (`Security Digest`)",
                "unavailable",
                reason=reason,
                retryable=retryable,
            )
        return None
    except Exception as exc:
        reason, retryable = _classify_fetch_error(exc)
        print(f"[warn] Tauric digest unavailable for {ticker}: {exc}", file=sys.stderr)
        if feed_states is not None:
            feed_states["tauric_digest"] = make_feed_state(
                "Tauric (`Security Digest`)",
                "unavailable",
                reason=reason,
                retryable=retryable,
            )
        return None


def fetch_tauric_thesis(
    ticker: str,
    api_key: str,
    *,
    ref_date: dt.date | None = None,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Fetch live institutional security thesis from Tauric API (optional via TAURIC_API_KEY)."""
    if not api_key:
        if feed_states is not None:
            feed_states["tauric_thesis"] = make_feed_state(
                "Tauric (`Live Thesis`)",
                "unavailable",
                reason="not_configured (TAURIC_API_KEY unset)",
                retryable=False,
            )
        return None
    sym = urllib.parse.quote(ticker.strip().upper())
    try:
        payload = json.loads(tauric_http_get(f"/v1/securities/{sym}/thesis", api_key).decode("utf-8"))
        thesis = parse_tauric_thesis(payload)
        as_of = thesis.get("generated_at", "")[:10] or "live"
        is_stale, age = _is_iso_date_stale(as_of, ref_date, 30)
        thesis["stale"] = is_stale
        if feed_states is not None:
            feed_states["tauric_thesis"] = make_feed_state(
                "Tauric (`Live Thesis`)",
                "degraded" if is_stale else "ok",
                as_of=as_of,
                reason=f"stale_thesis ({age}d >30d)" if is_stale else "",
                retryable=False,
                detail=f"{len(thesis['drivers'])} drivers · {len(thesis['risks'])} risks · {len(thesis['catalysts'])} catalysts",
            )
        return thesis
    except (httpx.HTTPStatusError, urllib.error.HTTPError) as exc:
        reason, retryable = _parse_tauric_http_error(exc)
        print(f"[warn] Tauric thesis unavailable for {ticker}: {reason}", file=sys.stderr)
        if feed_states is not None:
            feed_states["tauric_thesis"] = make_feed_state(
                "Tauric (`Live Thesis`)",
                "unavailable",
                reason=reason,
                retryable=retryable,
            )
        return None
    except Exception as exc:
        reason, retryable = _classify_fetch_error(exc)
        print(f"[warn] Tauric thesis unavailable for {ticker}: {exc}", file=sys.stderr)
        if feed_states is not None:
            feed_states["tauric_thesis"] = make_feed_state(
                "Tauric (`Live Thesis`)",
                "unavailable",
                reason=reason,
                retryable=retryable,
            )
        return None


def _opt_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val)
    return _parse_float(str(val))


def _opt_int(val: Any) -> int | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        return int(val)
    except (TypeError, ValueError):
        return None


def parse_tauric_analyst(payload: Any) -> dict[str, Any]:
    """Validate and normalize a Tauric /v1/securities/{symbol}/analyst response."""
    if not isinstance(payload, dict):
        raise ValueError("Tauric analyst payload not a dict")
    rec = _clean_text(payload.get("recommendation")).lower()
    t_mean = _opt_float(payload.get("target_mean_price"))
    t_med = _opt_float(payload.get("target_median_price"))
    t_low = _opt_float(payload.get("target_low_price"))
    t_high = _opt_float(payload.get("target_high_price"))
    num = _opt_int(payload.get("number_of_analysts")) or _opt_int(payload.get("ratings_total"))
    sb = _opt_int(payload.get("strong_buy")) or 0
    b = _opt_int(payload.get("buy")) or 0
    h = _opt_int(payload.get("hold")) or 0
    s = _opt_int(payload.get("sell")) or 0
    ss = _opt_int(payload.get("strong_sell")) or 0
    t_eps = _opt_float(payload.get("trailing_eps"))
    f_eps = _opt_float(payload.get("forward_eps"))
    if t_mean is None and (sb + b + h + s + ss) == 0 and not rec:
        raise ValueError("Tauric analyst payload empty")
    return {
        "recommendation": rec,
        "target_mean": t_mean,
        "target_median": t_med,
        "target_low": t_low,
        "target_high": t_high,
        "num_analysts": num,
        "strong_buy": sb,
        "buy": b,
        "hold": h,
        "sell": s,
        "strong_sell": ss,
        "trailing_eps": t_eps,
        "forward_eps": f_eps,
    }


def fetch_tauric_analyst(
    ticker: str,
    api_key: str,
    *,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Fetch street analyst consensus & price-target dispersion from Tauric API (optional)."""
    if not api_key:
        if feed_states is not None:
            feed_states["tauric_analyst"] = make_feed_state(
                "Tauric (`Analyst Consensus`)",
                "unavailable",
                reason="not_configured (TAURIC_API_KEY unset)",
                retryable=False,
            )
        return None
    sym = urllib.parse.quote(ticker.strip().upper())
    try:
        payload = json.loads(tauric_http_get(f"/v1/securities/{sym}/analyst", api_key).decode("utf-8"))
        data = parse_tauric_analyst(payload)
        if feed_states is not None:
            n_s = f"{data['num_analysts']} analysts" if data.get("num_analysts") else "consensus"
            t_s = f" · mean ${data['target_mean']:.2f}" if data.get("target_mean") is not None else ""
            feed_states["tauric_analyst"] = make_feed_state(
                "Tauric (`Analyst Consensus`)",
                "ok",
                as_of="live",
                detail=f"{n_s}{t_s}",
            )
        return data
    except (httpx.HTTPStatusError, urllib.error.HTTPError) as exc:
        reason, retryable = _parse_tauric_http_error(exc)
        print(f"[warn] Tauric analyst consensus unavailable for {ticker}: {reason}", file=sys.stderr)
        if feed_states is not None:
            feed_states["tauric_analyst"] = make_feed_state(
                "Tauric (`Analyst Consensus`)",
                "unavailable",
                reason=reason,
                retryable=retryable,
            )
        return None
    except Exception as exc:
        reason, retryable = _classify_fetch_error(exc)
        print(f"[warn] Tauric analyst consensus unavailable for {ticker}: {exc}", file=sys.stderr)
        if feed_states is not None:
            feed_states["tauric_analyst"] = make_feed_state(
                "Tauric (`Analyst Consensus`)",
                "unavailable",
                reason=reason,
                retryable=retryable,
            )
        return None


def parse_tauric_calendar(payload: Any) -> dict[str, Any]:
    """Validate and normalize a Tauric /v1/securities/{symbol}/calendar response."""
    if not isinstance(payload, dict):
        raise ValueError("Tauric calendar payload not a dict")
    earnings = payload.get("earnings")
    if not isinstance(earnings, dict):
        raise ValueError("Tauric calendar payload missing earnings object")
    e_date = _clean_text(earnings.get("earnings_date"))
    eps_est = _opt_float(earnings.get("eps_estimate"))
    rev_est = _opt_float(earnings.get("revenue_estimate"))
    currency = _clean_text(earnings.get("currency")) or "USD"
    if not e_date and eps_est is None and rev_est is None:
        raise ValueError("Tauric calendar earnings block empty")
    return {
        "earnings_date": e_date,
        "eps_estimate": eps_est,
        "revenue_estimate": rev_est,
        "currency": currency,
    }


def fetch_tauric_calendar(
    ticker: str,
    api_key: str,
    *,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Fetch next earnings date & consensus EPS/revenue bar from Tauric API (optional)."""
    if not api_key:
        if feed_states is not None:
            feed_states["tauric_calendar"] = make_feed_state(
                "Tauric (`Earnings Calendar`)",
                "unavailable",
                reason="not_configured (TAURIC_API_KEY unset)",
                retryable=False,
            )
        return None
    sym = urllib.parse.quote(ticker.strip().upper())
    try:
        payload = json.loads(tauric_http_get(f"/v1/securities/{sym}/calendar", api_key).decode("utf-8"))
        cal = parse_tauric_calendar(payload)
        if feed_states is not None:
            feed_states["tauric_calendar"] = make_feed_state(
                "Tauric (`Earnings Calendar`)",
                "ok",
                as_of="live",
                detail=f"next earnings {cal['earnings_date']}" if cal.get("earnings_date") else "estimates loaded",
            )
        return cal
    except (httpx.HTTPStatusError, urllib.error.HTTPError) as exc:
        reason, retryable = _parse_tauric_http_error(exc)
        print(f"[warn] Tauric earnings calendar unavailable for {ticker}: {reason}", file=sys.stderr)
        if feed_states is not None:
            feed_states["tauric_calendar"] = make_feed_state(
                "Tauric (`Earnings Calendar`)",
                "unavailable",
                reason=reason,
                retryable=retryable,
            )
        return None
    except Exception as exc:
        reason, retryable = _classify_fetch_error(exc)
        print(f"[warn] Tauric earnings calendar unavailable for {ticker}: {exc}", file=sys.stderr)
        if feed_states is not None:
            feed_states["tauric_calendar"] = make_feed_state(
                "Tauric (`Earnings Calendar`)",
                "unavailable",
                reason=reason,
                retryable=retryable,
            )
        return None


def parse_tauric_research(payload: Any) -> dict[str, Any]:
    """Validate and normalize a Tauric /v1/securities/{symbol}/research stance metadata response."""
    if not isinstance(payload, dict):
        raise ValueError("Tauric research payload not a dict")
    stance = _clean_text(payload.get("stance")).lower()
    prepared_for = _clean_text(payload.get("prepared_for"))
    generated_at = _clean_text(payload.get("generated_at"))
    if not stance:
        raise ValueError("Tauric research payload missing stance")
    return {
        "stance": stance,
        "prepared_for": prepared_for,
        "generated_at": generated_at,
    }


def fetch_tauric_research(
    ticker: str,
    api_key: str,
    *,
    ref_date: dt.date | None = None,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Fetch Tauric shared research stance badge (optional via TAURIC_API_KEY)."""
    if not api_key:
        if feed_states is not None:
            feed_states["tauric_research"] = make_feed_state(
                "Tauric (`Research Stance`)",
                "unavailable",
                reason="not_configured (TAURIC_API_KEY unset)",
                retryable=False,
            )
        return None
    sym = urllib.parse.quote(ticker.strip().upper())
    try:
        payload = json.loads(tauric_http_get(f"/v1/securities/{sym}/research", api_key).decode("utf-8"))
        res = parse_tauric_research(payload)
        as_of = res.get("prepared_for") or res.get("generated_at", "")[:10] or "live"
        is_stale, age = _is_iso_date_stale(as_of, ref_date, 30)
        res["stale"] = is_stale
        if feed_states is not None:
            feed_states["tauric_research"] = make_feed_state(
                "Tauric (`Research Stance`)",
                "degraded" if is_stale else "ok",
                as_of=as_of,
                reason=f"stale_research ({age}d >30d)" if is_stale else "",
                retryable=False,
                detail=f"stance: {res['stance'].upper()}",
            )
        return res
    except (httpx.HTTPStatusError, urllib.error.HTTPError) as exc:
        reason, retryable = _parse_tauric_http_error(exc)
        print(f"[warn] Tauric research stance unavailable for {ticker}: {reason}", file=sys.stderr)
        if feed_states is not None:
            feed_states["tauric_research"] = make_feed_state(
                "Tauric (`Research Stance`)",
                "unavailable",
                reason=reason,
                retryable=retryable,
            )
        return None
    except Exception as exc:
        reason, retryable = _classify_fetch_error(exc)
        print(f"[warn] Tauric research stance unavailable for {ticker}: {exc}", file=sys.stderr)
        if feed_states is not None:
            feed_states["tauric_research"] = make_feed_state(
                "Tauric (`Research Stance`)",
                "unavailable",
                reason=reason,
                retryable=retryable,
            )
        return None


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

    out["history_stats"] = {
        "obs_count": len(rows_365),
        "ev_sales_series": _pos_series("ev_sales"),
        "fwd_pe_series": _pos_series("fwd_pe"),
        "pb_series": _pos_series("pb"),
    }
    return out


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
    cur_pb = _parse_float(positioning.get("P/B", ""))
    own_val = compute_own_valuation_context(
        cur_ev_sales,
        cur_fwd_pe,
        cur_pb,
        (prior_snapshot or {}).get("history_stats") if isinstance(prior_snapshot, dict) else None,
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
    hysteresis_note = ""
    if isinstance(prior_snapshot, dict) and prior_snapshot.get("recent_rows"):
        entries: list[tuple[str, int, float | None]] = []
        mkt_iso = mkt_date.isoformat()
        for r in prior_snapshot["recent_rows"]:
            if not isinstance(r, dict):
                continue
            rd = str(r.get("date") or r.get("market_date") or "").strip()[:10]
            if not rd or rd >= mkt_iso:
                continue
            rk = _stock_directive_rank(str(r.get("sizing_directive") or ""))
            if rk is None:
                continue
            entries.append((rd, rk, _parse_float(r.get("sizing_score", ""))))
        entries.sort(key=lambda x: x[0])
        cur_rk = _stock_directive_rank(scorecard["sizing_directive"])
        if cur_rk is not None:
            band_cutoffs = {4: 3.0, 3: 0.0, 2: -3.0, 1: -6.0}
            hy = evaluate_hysteresis(
                entries,
                cur_rk,
                float(scorecard["sizing_score"]),
                band_cutoff=band_cutoffs.get(cur_rk),
                band_cutoffs=band_cutoffs,
                fast_derisk=bool(scorecard.get("cap_veto") or scorecard.get("data_unavailable")),
                confirm_sessions=2,
            )
            hysteresis_note = f"`{hy['status']}`"
            if hy.get("freeze_adds") and not scorecard.get("cap_veto"):
                hysteresis_note += " (no net-new adds until confirmed)"
        elif scorecard.get("data_unavailable"):
            hysteresis_note = "`FAST DE-RISK (T+0)` (feeds unavailable — freeze adds)"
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
        "consensus": consensus,
        "scorecard": scorecard,
        "trade_expression": trade_expr,
        "weight_guidance": weight_guidance,
        "hysteresis_note": hysteresis_note,
    }


def _render_stock_snapshot_table(
    *,
    quote: dict[str, Any] | None,
    positioning: dict[str, str],
    options_flow: dict[str, str],
    sentiment: dict[str, Any],
    sec_xbrl: dict[str, Any] | None,
    rel_val: dict[str, Any],
    fund_health: dict[str, Any],
    exec_m: dict[str, Any],
    earnings_info: dict[str, Any],
    opt_flow: dict[str, str],
    consensus: dict[str, Any],
    tauric_options: dict[str, Any] | None,
    factor_beta: dict[str, Any] | None,
    tauric_analyst: dict[str, Any] | None,
    tauric_digest: dict[str, Any] | None,
    spot_px: float | None,
    mkt_date: dt.date,
    headline_sent: dict[str, Any],
    own_val: dict[str, Any] | None = None,
    insider_signals: dict[str, Any] | None = None,
    profile: dict[str, Any] | None = None,
) -> list[str]:
    # 1. Price, Valuation, Growth, Positioning, Options Flow & Sentiment
    lines: list[str] = ["### Price, Valuation, Positioning & Sentiment"]
    table_rows: list[tuple[str, str]] = []
    ov = own_val or {}
    profile = profile or {}

    def _ov_tag(k: str) -> str:
        pctl = ov.get(f"{k}_pctl")
        if pctl is None:
            return ""
        return (
            f" _({_fmt_pctl_ord(pctl)} pctl / {ov[f'{k}_n']}d range "
            f"{ov[f'{k}_min']:.1f}x–{ov[f'{k}_max']:.1f}x)_"
        )

    if quote:
        px_str = f"**${quote['price']:.2f}**"
        if quote.get("change_pct") is not None:
            pct = quote["change_pct"]
            sign = "+" if pct >= 0 else ""
            if quote.get("change") is not None:
                chg = quote["change"]
                chg_sign = "+" if chg >= 0 else ""
                px_str += f" (**{sign}{pct:.2f}%** / {chg_sign}${chg:.2f})"
            else:
                px_str += f" (**{sign}{pct:.2f}%**)"
        if quote.get("day_low") and quote.get("day_high"):
            px_str += f" · Day ${quote['day_low']:.2f} – ${quote['day_high']:.2f}"
        table_rows.append(("Last Price", px_str))
    elif positioning.get("Price"):
        px_str = f"**${positioning['Price']}**"
        if positioning.get("Change"):
            px_str += f" (**{positioning['Change']}**)"
        table_rows.append(("Last Price", px_str))

    # Institutional Valuation & EV
    val_parts: list[str] = []
    if positioning.get("Market Cap"):
        val_parts.append(f"Mkt Cap **${positioning['Market Cap']}**")
    if positioning.get("Enterprise Value"):
        val_parts.append(f"EV **${positioning['Enterprise Value']}**")
    if positioning.get("Sales"):
        val_parts.append(f"TTM Sales ${positioning['Sales']}")
    elif isinstance(sec_xbrl, dict) and sec_xbrl.get("revenue_ann") and not sec_xbrl.get("fpi_annual_lag"):
        val_parts.append(f"Ann. Sales ~{_fmt_usd_short(sec_xbrl['revenue_ann'])} _(XBRL)_")
    ev_sales = compute_ev_sales(positioning)
    if ev_sales:
        val_parts.append(f"EV/Sales **{ev_sales}**{_ov_tag('ev_sales')}")
    elif rel_val.get("subj_evs") is not None and rel_val.get("subj_evs_basis") != "EV/Sales":
        val_parts.append(f"EV/Ann.Sales **{rel_val['subj_evs']:.1f}x** _(XBRL)_{_ov_tag('ev_sales')}")
    if positioning.get("Forward P/E"):
        val_parts.append(f"Fwd P/E **{positioning['Forward P/E']}x**{_ov_tag('fwd_pe')}")
    elif rel_val.get("subj_fpe") is not None:
        val_parts.append(f"Fwd P/E **{rel_val['subj_fpe']:.2f}x** _(Tauric EPS)_{_ov_tag('fwd_pe')}")
    if positioning.get("P/FCF"):
        val_parts.append(f"P/FCF {positioning['P/FCF']}x")
    if positioning.get("P/S"):
        val_parts.append(f"P/S {positioning['P/S']}x")
    if positioning.get("P/B"):
        val_parts.append(f"P/B {positioning['P/B']}x{_ov_tag('pb')}")
    if val_parts:
        table_rows.append(("Valuation & EV", " · ".join(val_parts)))

    # Growth, Margins & Cash-Burn Health
    gm_parts: list[str] = []
    if positioning.get("Sales Q/Q"):
        gm_parts.append(f"Sales Q/Q **{positioning['Sales Q/Q']}**")
    if positioning.get("EPS next Y"):
        raw_eps = positioning["EPS next Y"]
        eps_num = None if "%" in raw_eps else _parse_float(raw_eps)
        eps_disp = _fmt_signed_usd(eps_num) if eps_num is not None else raw_eps
        eps_yoy = f" (YoY {positioning['EPS next Y %']})" if positioning.get("EPS next Y %") else ""
        gm_parts.append(f"EPS Next Y **{eps_disp}**{eps_yoy}")
    elif positioning.get("EPS next Y %"):
        gm_parts.append(f"EPS Next Y YoY **{positioning['EPS next Y %']}**")
    margin_bits = [
        f"{lbl} **{positioning[k]}**"
        for lbl, k in (("GM", "Gross Margin"), ("OM", "Oper. Margin"), ("PM", "Profit Margin"))
        if positioning.get(k)
    ]
    if margin_bits:
        gm_parts.append(" / ".join(margin_bits))
    if positioning.get("Current Ratio"):
        cr = f"Curr Ratio **{positioning['Current Ratio']}**"
        if positioning.get("Quick Ratio"):
            cr += f" (Quick {positioning['Quick Ratio']})"
        gm_parts.append(cr)
    if gm_parts:
        table_rows.append(("Growth & Margins", " · ".join(gm_parts)))

    # Balance Sheet, Liquidity & Share Count (with Up-C / multi-class & financials guards)
    bs_parts: list[str] = []
    if fund_health["multi_class_mismatch"] and positioning.get("Cash/sh"):
        imp_mc = _fmt_usd_short(fund_health["implied_mkt_cap"]) if fund_health.get("implied_mkt_cap") else "?"
        bs_parts.append(
            f"Cash/sh **${positioning['Cash/sh']}** _(multi-class/Up-C: Out {positioning.get('Shs Outstand', '?')} implies {imp_mc} vs Mkt Cap ${positioning.get('Market Cap', '?')} — cash/sh not scaled)_"
        )
    elif fund_health["est_cash"] is not None:
        bs_parts.append(f"Est. Cash **~{_fmt_usd_short(fund_health['est_cash'])}** (${positioning['Cash/sh']}/sh)")
    elif positioning.get("Cash/sh"):
        bs_parts.append(f"Cash/sh **${positioning['Cash/sh']}**")
    net_debt = fund_health["net_debt"]
    if net_debt is not None:
        if fund_health["is_financials"]:
            bs_parts.append(
                f"EV − Mkt Cap **~{_fmt_usd_short(abs(net_debt))}** _(financials/warehouse lines — evaluate via P/B & corporate debt)_"
            )
        else:
            label_nd = "Implied Net Debt" if net_debt >= 0 else "Implied Net Cash"
            bs_parts.append(f"{label_nd} **~{_fmt_usd_short(abs(net_debt))}**")
    if positioning.get("Debt/Eq"):
        bs_parts.append(f"Debt/Eq **{positioning['Debt/Eq']}**")
    if positioning.get("Shs Outstand"):
        sh_str = f"Out {positioning['Shs Outstand']}"
        if positioning.get("Shs Float"):
            sh_str += f" (Float {positioning['Shs Float']})"
        bs_parts.append(sh_str)
    if bs_parts:
        table_rows.append(("Balance Sheet & Dilution", " · ".join(bs_parts)))

    # Audited SEC EDGAR XBRL Cash Quality, Backlog/RPO, Prepayments & CapEx Intensity ($0 official GAAP)
    if isinstance(sec_xbrl, dict) and sec_xbrl.get("as_of"):
        xb_parts: list[str] = []
        p_lbl = f"{sec_xbrl.get('form', 'XBRL')} {sec_xbrl.get('period_label', '')} {sec_xbrl['as_of']}".strip()
        if sec_xbrl.get("fpi_annual_lag"):
            xb_parts.append(f"_{p_lbl}_ ⚠️ _(FPI annual lag)_")
        else:
            xb_parts.append(f"_{p_lbl}_")
        if sec_xbrl.get("cash") is not None:
            xb_parts.append(f"Cash **{_fmt_usd_short(sec_xbrl['cash'])}**")
        if sec_xbrl.get("total_debt") is not None:
            if fund_health["is_financials"]:
                xb_parts.append(f"Corp LT Debt **{_fmt_usd_short(sec_xbrl['total_debt'])}**")
            else:
                nd_x = sec_xbrl.get("net_debt")
                nd_bit = ""
                if nd_x is not None:
                    nd_lbl = "Net Debt" if nd_x >= 0 else "Net Cash"
                    nd_bit = f" ({nd_lbl} **{_fmt_usd_short(abs(nd_x))}**)"
                xb_parts.append(f"Debt **{_fmt_usd_short(sec_xbrl['total_debt'])}**{nd_bit}")
        if sec_xbrl.get("rpo") is not None and sec_xbrl["rpo"] > 0:
            xb_parts.append(f"RPO Backlog **{_fmt_usd_short(sec_xbrl['rpo'])}**")
        if sec_xbrl.get("customer_prepay") is not None and sec_xbrl["customer_prepay"] > 0:
            xb_parts.append(f"Cust. Prepay **{_fmt_usd_short(sec_xbrl['customer_prepay'])}**")
        if sec_xbrl.get("lease_liab") is not None and sec_xbrl["lease_liab"] >= 25e6:
            xb_parts.append(f"Lease Oblig {_fmt_usd_short(sec_xbrl['lease_liab'])}")
        if (
            profile.get("theme") == "ai_semis"
            and sec_xbrl.get("inventory") is not None
            and sec_xbrl["inventory"] > 0
        ):
            inv_s = f"Inventory **{_fmt_usd_short(sec_xbrl['inventory'])}**"
            fg_pct = sec_xbrl.get("inv_fg_pct")
            if fg_pct is not None:
                rw_pct = max(0.0, 100.0 - fg_pct)
                inv_s += f" (FG {fg_pct:.1f}% · Raw+WIP {rw_pct:.1f}%)"
            xb_parts.append(inv_s)
        if sec_xbrl.get("ocf") is not None:
            ocf_sign = "+" if sec_xbrl["ocf"] >= 0 else "-"
            ocf_s = f"OCF **{ocf_sign}{_fmt_usd_short(abs(sec_xbrl['ocf']))}**"
            if sec_xbrl.get("cash_conversion_pct") is not None and (sec_xbrl.get("net_income") or 0) >= 10e6:
                cc_w = " ⚠️" if sec_xbrl["cash_conversion_pct"] < 60.0 else ""
                ocf_s += f" (OCF/NI **{sec_xbrl['cash_conversion_pct']:.0f}%**{cc_w})"
            xb_parts.append(ocf_s)
        if sec_xbrl.get("capex") is not None and sec_xbrl["capex"] > 0:
            cx_s = f"CapEx **{_fmt_usd_short(sec_xbrl['capex'])}**"
            if sec_xbrl.get("capex_intensity_pct") is not None:
                cx_s += f" ({sec_xbrl['capex_intensity_pct']:.0f}% rev)"
            xb_parts.append(cx_s)
        if sec_xbrl.get("fcf") is not None:
            f_sign = "+" if sec_xbrl["fcf"] >= 0 else "-"
            fcf_s = f"FCF **{f_sign}{_fmt_usd_short(abs(sec_xbrl['fcf']))}**"
            if sec_xbrl.get("fcf_margin_pct") is not None:
                fcf_s += f" ({sec_xbrl['fcf_margin_pct']:+.1f}% mgn)"
            if sec_xbrl.get("cash_runway_q") is not None and not sec_xbrl.get("fpi_annual_lag"):
                fcf_s += f" · Runway **{sec_xbrl['cash_runway_q']:.1f}Q**"
            xb_parts.append(fcf_s)
        elif sec_xbrl.get("investing_cf") is not None:
            ic_sign = "+" if sec_xbrl["investing_cf"] >= 0 else "-"
            xb_parts.append(f"Inv. CF {ic_sign}{_fmt_usd_short(abs(sec_xbrl['investing_cf']))}")
        if len(xb_parts) >= 2:
            table_rows.append(("Audited XBRL & Cash Quality", " · ".join(xb_parts)))

        traj_parts: list[str] = []
        if sec_xbrl.get("fpi_annual_lag"):
            traj_parts.append("_(20-F annual)_")
        if sec_xbrl.get("rev_yoy_pct") is not None:
            traj_parts.append(f"Rev YoY **{sec_xbrl['rev_yoy_pct']:+.1f}%**")
        if sec_xbrl.get("rpo_yoy_pct") is not None:
            rpo_s = f"RPO YoY **{sec_xbrl['rpo_yoy_pct']:+.1f}%**"
            if sec_xbrl.get("rpo_qoq_pct") is not None:
                rpo_s += f" (QoQ {sec_xbrl['rpo_qoq_pct']:+.1f}%)"
            traj_parts.append(rpo_s)
        elif sec_xbrl.get("rpo_qoq_pct") is not None:
            traj_parts.append(f"RPO QoQ **{sec_xbrl['rpo_qoq_pct']:+.1f}%**")
        inv_yoy = sec_xbrl.get("inv_yoy_pct")
        inv_qoq = sec_xbrl.get("inv_qoq_pct")
        if profile.get("theme") == "ai_semis" and (inv_yoy is not None or inv_qoq is not None):
            rev_yoy = sec_xbrl.get("rev_yoy_pct")
            fg_pct = sec_xbrl.get("inv_fg_pct")
            inv_warn = (
                " ⚠️"
                if (
                    inv_yoy is not None
                    and rev_yoy is not None
                    and inv_yoy > rev_yoy + 20.0
                    and (fg_pct is None or fg_pct >= 35.0)
                )
                else ""
            )
            if inv_yoy is not None:
                inv_t = f"Inv YoY **{inv_yoy:+.1f}%**{inv_warn}"
                if inv_qoq is not None:
                    inv_t += f" (QoQ {inv_qoq:+.1f}%)"
                traj_parts.append(inv_t)
            else:
                traj_parts.append(f"Inv QoQ **{inv_qoq:+.1f}%**")
        if sec_xbrl.get("gm_yoy_bps") is not None:
            traj_parts.append(f"GM YoY **{sec_xbrl['gm_yoy_bps']:+d} bp**")
        if sec_xbrl.get("shares_yoy_pct") is not None:
            dil_w = " ⚠️" if sec_xbrl["shares_yoy_pct"] >= 10.0 else ""
            traj_parts.append(f"Shares YoY **{sec_xbrl['shares_yoy_pct']:+.1f}%**{dil_w}")
        if sec_xbrl.get("cash_conversion_yoy_pp") is not None:
            traj_parts.append(f"OCF/NI YoY **{sec_xbrl['cash_conversion_yoy_pp']:+.1f} pp**")
        if sec_xbrl.get("capex_intensity_yoy_pp") is not None:
            traj_parts.append(f"CapEx/Rev YoY **{sec_xbrl['capex_intensity_yoy_pp']:+.1f} pp**")
        has_real_traj = any(
            sec_xbrl.get(k) is not None
            for k in (
                "rev_yoy_pct",
                "rpo_yoy_pct",
                "rpo_qoq_pct",
                "gm_yoy_bps",
                "shares_yoy_pct",
                "cash_conversion_yoy_pp",
                "capex_intensity_yoy_pp",
            )
        ) or (
            profile.get("theme") == "ai_semis"
            and (sec_xbrl.get("inv_yoy_pct") is not None or sec_xbrl.get("inv_qoq_pct") is not None)
        )
        if has_real_traj:
            table_rows.append(("XBRL Multi-Q Trajectory", " · ".join(traj_parts)))

    # Technicals, Drawdown & Performance
    tech_parts: list[str] = []
    if fund_health["hi_52w_px"] is not None:
        hi_pct = f" ({fund_health['hi_52w_pct']})" if fund_health["hi_52w_pct"] else ""
        tech_parts.append(f"52W High **${fund_health['hi_52w_px']:.2f}**{hi_pct}")
    elif positioning.get("52W High"):
        tech_parts.append(f"52W High **${positioning['52W High']}**")
    if fund_health["lo_52w_px"] is not None:
        lo_pct = f" ({fund_health['lo_52w_pct']})" if fund_health["lo_52w_pct"] else ""
        tech_parts.append(f"52W Low ${fund_health['lo_52w_px']:.2f}{lo_pct}")
    elif positioning.get("52W Low"):
        tech_parts.append(f"52W Low ${positioning['52W Low']}")
    if fund_health["range_52w_pos_pct"] is not None:
        tech_parts.append(f"52W Pos **{fund_health['range_52w_pos_pct']:.0f}%**")
    sma_bits = [f"{k} {positioning[k]}" for k in ("SMA20", "SMA50", "SMA200") if positioning.get(k)]
    if sma_bits:
        tech_parts.append("vs " + " / ".join(sma_bits))
    perf_bits = [
        f"{lbl} **{positioning[k]}**"
        for lbl, k in (("1W", "Perf Week"), ("1M", "Perf Month"), ("YTD", "Perf YTD"))
        if positioning.get(k)
    ]
    if perf_bits:
        tech_parts.append("Perf " + " · ".join(perf_bits))
    if tech_parts:
        table_rows.append(("Technicals & Perf", " · ".join(tech_parts)))

    # Execution & Risk Sizing (Exact DMA Triggers & Cliffs, 1-Sigma Weekly Move, C2C/Parkinson RV & VRP)
    exec_parts: list[str] = []
    dma_lvls = [
        f"{lbl} **${exec_m[k]:.2f}**"
        for lbl, k in (("20D", "dma20"), ("50D", "dma50"), ("200D", "dma200"))
        if exec_m.get(k) is not None
    ]
    if dma_lvls:
        src_tag = f" _{exec_m['dma_source']}_" if exec_m.get("dma_source") == "OHLCV" else ""
        exec_parts.append(f"Triggers{src_tag}: " + " / ".join(dma_lvls))
    if exec_m.get("cliff_support"):
        exec_parts.append("⚠️ Support Cliff: " + ", ".join(exec_m["cliff_support"]))
    if exec_m.get("cliff_breach"):
        exec_parts.append("⚠️ Fresh Breach: " + ", ".join(exec_m["cliff_breach"]))
    if exec_m.get("wk_move_usd") is not None and exec_m.get("wk_move_pct") is not None:
        basis = exec_m.get("wk_move_basis", "IV")
        ev_note = " ⚠️ _(earnings <14d — event gap risk)_" if exec_m.get("earnings_inside_window") else ""
        exec_parts.append(f"1σ 1W Move **±${exec_m['wk_move_usd']:.2f}** (±{exec_m['wk_move_pct']:.1f}%, {basis}){ev_note}")
    if exec_m.get("atr_14") is not None:
        atr_s = f"ATR(14) ${exec_m['atr_14']:.2f}"
        if exec_m.get("dist_dma50_atr") is not None:
            atr_s += f" ({exec_m['dist_dma50_atr']:+.1f} ATR vs 50D)"
        exec_parts.append(atr_s)
    if exec_m.get("rv_1m") is not None:
        rv_lbl = "C2C 21D RV" if exec_m.get("rv_source") == "C2C 21D" else "Est. 1M RV"
        gap_s = f" (Gap share {exec_m['gap_vol_ratio']:.2f}x)" if exec_m.get("gap_vol_ratio") is not None else ""
        vrp_str = (
            f" · VRP **{exec_m['vrp']:+.1f}%** ({exec_m['iv_read']})"
            if exec_m.get("vrp") is not None
            else ""
        )
        exec_parts.append(f"{rv_lbl} **{exec_m['rv_1m']:.1f}%**{gap_s}{vrp_str}")
    if exec_parts:
        table_rows.append(("Execution & Risk Sizing", " · ".join(exec_parts)))

    if earnings_info.get("label"):
        table_rows.append(("Earnings Calendar", earnings_info["label"]))

    if positioning.get("Short Float") or positioning.get("Short Interest"):
        si_parts = []
        if positioning.get("Short Float"):
            si_parts.append(f"**{positioning['Short Float']}** of float")
        if positioning.get("Short Interest"):
            si_parts.append(f"{positioning['Short Interest']} shares")
        if positioning.get("Short Ratio"):
            si_parts.append(f"{positioning['Short Ratio']} days to cover")
        if consensus.get("si_delta_pts") is not None:
            si_parts.append(f"SI {consensus['ref_label']} **{consensus['si_delta_pts']:+.2f} pts**")
        table_rows.append(("Short Interest", " · ".join(si_parts)))

    if positioning.get("Inst Own") or positioning.get("Insider Own"):
        own_parts = []
        if positioning.get("Inst Own"):
            own_parts.append(f"Institutional **{positioning['Inst Own']}**")
        if positioning.get("Insider Own"):
            own_parts.append(f"Insider **{positioning['Insider Own']}**")
        table_rows.append(("Ownership", " · ".join(own_parts)))

    if opt_flow.get("opt_volume"):
        opt_dt_s = opt_flow.get("opt_date_iso") or opt_flow.get("opt_date", "latest")
        stale_s = f" ⚠️ _stale {opt_flow['opt_age_days']}d_" if opt_flow.get("opt_stale") == "true" else ""
        flow_str = f"**{opt_flow['opt_volume']}** contracts ({opt_dt_s}{stale_s})"
        if opt_flow.get("pc_vol_ratio"):
            thin_opt = " ⚠️ _(thin options tape <1k)_" if opt_flow.get("opt_illiquid") == "true" else ""
            flow_str += f" · Put/Call Vol **{opt_flow['pc_vol_ratio']}**{thin_opt}"
        table_rows.append(("Options Flow", flow_str))

    if opt_flow.get("total_oi") or opt_flow.get("iv_30d") or tauric_options:
        oi_parts = []
        if opt_flow.get("total_oi"):
            oi_str = f"OI **{opt_flow['total_oi']}**"
            if opt_flow.get("avg_oi_30d"):
                ratio_s = f", {opt_flow['oi_vs_30d_ratio']}x" if opt_flow.get("oi_vs_30d_ratio") else ""
                oi_str += f" (30d avg {opt_flow['avg_oi_30d']}{ratio_s})"
            oi_parts.append(oi_str)
        if opt_flow.get("pc_oi_ratio"):
            oi_parts.append(f"P/C OI **{opt_flow['pc_oi_ratio']}**")
        if opt_flow.get("iv_30d"):
            iv_str = f"30d IV **{opt_flow['iv_30d']}**"
            if opt_flow.get("iv_rank"):
                iv_r_val = _parse_float(opt_flow["iv_rank"])
                iv_30_val = _parse_float(opt_flow["iv_30d"])
                zero_warn = " _(verify 52W low vs. feed reset)_" if (iv_r_val == 0.0 and iv_30_val is not None and iv_30_val >= 35.0) else ""
                iv_str += f" (IV Rank **{opt_flow['iv_rank']}**){zero_warn}"
            oi_parts.append(iv_str)
        elif exec_m.get("iv_30d") is not None:
            oi_parts.append(f"30d IV **{exec_m['iv_30d']:.1f}%** _(Tauric ATM)_")
        if tauric_options:
            w_bits: list[str] = []
            if tauric_options.get("call_wall") is not None:
                w_bits.append(f"Call Wall **${tauric_options['call_wall']:g}**")
            if tauric_options.get("put_wall") is not None:
                w_bits.append(f"Put Wall **${tauric_options['put_wall']:g}**")
            if tauric_options.get("max_pain") is not None:
                w_bits.append(f"Max Pain **${tauric_options['max_pain']:g}** ({tauric_options.get('nearest_expiry', '')})")
            if w_bits:
                oi_parts.append(" / ".join(w_bits) + " _(Tauric OI)_")
            g_bits: list[str] = []
            if tauric_options.get("skew_25d_pts") is not None:
                sk = tauric_options["skew_25d_pts"]
                sk_lbl = "call-squeeze bid" if sk <= -3.0 else ("crash-put skew" if sk >= 6.0 else "balanced")
                g_bits.append(f"25Δ Skew **{sk:+.1f} pts** ({sk_lbl})")
            if tauric_options.get("oi_gex_m") is not None:
                g_bits.append(f"Unsigned OI-GEX **${tauric_options['oi_gex_m']:.1f}M/1%**")
            if tauric_options.get("iv_term_ratio") is not None:
                tr = tauric_options["iv_term_ratio"]
                tr_lbl = "backwardation" if tr >= 1.10 else ("contango" if tr <= 0.95 else "flat")
                g_bits.append(f"IV Term **{tr:.2f}x** ({tr_lbl})")
            if tauric_options.get("front_straddle_pct") is not None:
                ba_bit = ""
                if tauric_options.get("front_atm_ba_pct") is not None:
                    ba_w = " ⚠️" if tauric_options["front_atm_ba_pct"] >= 12.0 else ""
                    ba_bit = f", spread {tauric_options['front_atm_ba_pct']:.1f}%{ba_w}"
                g_bits.append(f"Front Straddle **±{tauric_options['front_straddle_pct']:.1f}%**{ba_bit}")
            if tauric_options.get("pin_notes"):
                g_bits.append("Pin: " + ", ".join(tauric_options["pin_notes"]))
            if g_bits:
                oi_parts.append(" · ".join(g_bits))
        table_rows.append(("Options OI & IV", " · ".join(oi_parts)))

    if positioning.get("RSI (14)") or positioning.get("Rel Volume") or exec_m.get("rel_vol") is not None or factor_beta:
        tape_parts = []
        if positioning.get("RSI (14)"):
            tape_parts.append(f"RSI(14) **{positioning['RSI (14)']}**")
        if positioning.get("Rel Volume") or exec_m.get("rel_vol") is not None:
            rv_raw = positioning.get("Rel Volume") or f"{exec_m['rel_vol']:.2f}"
            rv = f"Rel Vol **{rv_raw}x**"
            if positioning.get("Avg Volume"):
                rv += f" (Avg {positioning['Avg Volume']})"
            if exec_m.get("thin_tape"):
                rv += " ⚠️ _(thin tape <0.65x)_"
            elif exec_m.get("tape_regime") in ("light_session_megacap", "light_tape"):
                dv_est = exec_m.get("est_dollar_vol")
                if dv_est is not None and dv_est >= 1e9:
                    rv += f" _(light session vol, ~${dv_est / 1e9:.1f}B/d)_"
                elif dv_est is not None and dv_est > 0:
                    rv += f" _(light session vol, ~${dv_est / 1e6:.0f}M/d)_"
                else:
                    rv += " _(light session vol)_"
            tape_parts.append(rv)
        if isinstance(factor_beta, dict) and factor_beta.get("primary"):
            fb_bits: list[str] = []
            th_etf = factor_beta.get("theme_etf") or ""
            if factor_beta.get("theme"):
                th = factor_beta["theme"]
                fb_bits.append(f"60D β_{th_etf} **{th['beta']:.2f}** (R² {th['r2_pct']:.0f}%)")
            if factor_beta.get("spy"):
                sp = factor_beta["spy"]
                fb_bits.append(f"β_SPY **{sp['beta']:.2f}** (R² {sp['r2_pct']:.0f}%)")
            p_reg = factor_beta["primary"]
            if p_reg.get("idio_z_1d") is not None:
                p_etf = factor_beta.get("primary_etf") or "SPY"
                i5_bit = f" / 5D {p_reg['idio_5d_pct']:+.1f}%" if p_reg.get("idio_5d_pct") is not None else ""
                fb_bits.append(f"Idio 1D **{p_reg['idio_1d_pct']:+.1f}%** ({p_reg['idio_z_1d']:+.1f}σ vs `{p_etf}`{i5_bit})")
            if fb_bits:
                tape_parts.append(" · ".join(fb_bits))
            if positioning.get("Beta"):
                tape_parts.append(f"Finviz β {positioning['Beta']}")
        elif positioning.get("Beta"):
            tape_parts.append(f"Beta {positioning['Beta']}")
        table_rows.append(("Tape / Momentum", " · ".join(tape_parts)))

    upside_s = (
        f" (**{exec_m['target_upside_pct']:+.1f}%**)"
        if exec_m.get("target_upside_pct") is not None
        else ""
    )
    tgt_drift_s = ""
    if consensus.get("tgt_delta_usd") is not None:
        d_sign = "+" if consensus["tgt_delta_usd"] >= 0 else "-"
        pct_bit = f" ({consensus['tgt_delta_pct']:+.1f}%)" if consensus.get("tgt_delta_pct") is not None else ""
        tgt_drift_s = f"Target {consensus['ref_label']} **{d_sign}${abs(consensus['tgt_delta_usd']):.2f}**{pct_bit}"

    rev_parts: list[str] = []
    revs_map = consensus.get("revisions") or {}
    for h_k, h_lbl in (("1m", "1M"), ("3m", "3M")):
        r_d = revs_map.get(h_k)
        if not isinstance(r_d, dict):
            continue
        rb: list[str] = []
        if r_d.get("tgt_pct") is not None:
            rb.append(f"Tgt **{r_d['tgt_pct']:+.1f}%**")
        if r_d.get("fwd_eps_pct") is not None:
            rb.append(f"Fwd EPS **{r_d['fwd_eps_pct']:+.1f}%**")
        elif r_d.get("eps_turnaround"):
            rb.append("Fwd EPS **turnaround+**")
        if rb:
            rev_parts.append(f"{h_lbl} Rev: {' / '.join(rb)}")
    rev_drift_s = " · ".join(rev_parts)

    analyst = sentiment.get("analyst")
    if tauric_analyst:
        a_parts: list[str] = []
        sb, b, h = tauric_analyst["strong_buy"], tauric_analyst["buy"], tauric_analyst["hold"]
        s, ss = tauric_analyst["sell"], tauric_analyst["strong_sell"]
        buys, sells = sb + b, s + ss
        rec = tauric_analyst.get("recommendation") or ""
        num_a = tauric_analyst.get("num_analysts")
        if (buys + h + sells) > 0:
            meta_bits: list[str] = []
            if num_a:
                meta_bits.append(f"{num_a} analysts")
            if rec:
                meta_bits.append(f"`{rec.upper()}`")
            meta_s = f" ({' · '.join(meta_bits)})" if meta_bits else ""
            a_parts.append(f"**{buys} Buy** ({sb} SB / {b} B) / {h} Hold / {sells} Sell{meta_s}")
        elif rec:
            n_s = f" ({num_a} analysts)" if num_a else ""
            a_parts.append(f"Consensus **`{rec.upper()}`**{n_s}")

        t_mean = tauric_analyst.get("target_mean")
        if t_mean is not None:
            t_up = f" (**{((t_mean / spot_px) - 1.0) * 100.0:+.1f}%**)" if (spot_px and spot_px > 0) else ""
            disp_bits: list[str] = []
            if tauric_analyst.get("target_median") is not None:
                disp_bits.append(f"Med ${tauric_analyst['target_median']:.2f}")
            if tauric_analyst.get("target_low") is not None and tauric_analyst.get("target_high") is not None:
                disp_bits.append(f"Range ${tauric_analyst['target_low']:.2f}–${tauric_analyst['target_high']:.2f}")
            disp_s = f" ({' · '.join(disp_bits)})" if disp_bits else ""
            div_s = (
                f" _(Finviz tgt ${consensus['finviz_target']:.2f}, Δ{consensus['divergence_pct']:+.1f}%)_"
                if (consensus.get("has_divergence") and consensus.get("finviz_target") is not None)
                else ""
            )
            a_parts.append(f"Mean Target **${t_mean:.2f}**{t_up}{disp_s}{div_s}")
        elif positioning.get("Target Price"):
            a_parts.append(f"Mean Target **${positioning['Target Price']}**{upside_s}")

        if tgt_drift_s:
            a_parts.append(tgt_drift_s)
        if rev_drift_s:
            a_parts.append(rev_drift_s)
        f_eps, t_eps = tauric_analyst.get("forward_eps"), tauric_analyst.get("trailing_eps")
        if f_eps is not None:
            eps_s = f"Fwd EPS **{_fmt_signed_usd(f_eps)}**"
            if t_eps is not None:
                eps_s += f" (TTM {_fmt_signed_usd(t_eps)})"
            a_parts.append(eps_s)
        elif t_eps is not None:
            a_parts.append(f"TTM EPS **{_fmt_signed_usd(t_eps)}**")
        if a_parts:
            table_rows.append(("Analyst Consensus", " · ".join(a_parts) + " _(Tauric)_"))
    elif analyst:
        buys = analyst["strong_buy"] + analyst["buy"]
        sells = analyst["sell"] + analyst["strong_sell"]
        a_str = f"**{buys} Buy** / {analyst['hold']} Hold / {sells} Sell ({analyst['period']})"
        if positioning.get("Target Price"):
            a_str += f" · Mean Target **${positioning['Target Price']}**{upside_s}"
        if tgt_drift_s:
            a_str += f" · {tgt_drift_s}"
        if rev_drift_s:
            a_str += f" · {rev_drift_s}"
        table_rows.append(("Analyst Consensus", a_str))
    elif positioning.get("Target Price"):
        t_str = f"Mean Target **${positioning['Target Price']}**{upside_s}"
        if tgt_drift_s:
            t_str += f" · {tgt_drift_s}"
        if rev_drift_s:
            t_str += f" · {rev_drift_s}"
        table_rows.append(("Analyst Target", t_str))

    ins_90 = insider_signals or {}
    f4_90_sales = int(ins_90.get("sale_filings_90d") or 0)
    f4_90_buys = len(ins_90.get("buy_insiders_90d") or [])
    f4_90_str = ""
    if f4_90_sales > 0 or f4_90_buys > 0:
        d90_cnt = len(ins_90.get("discretionary_sellers_90d") or [])
        s90_bits: list[str] = [f"{d90_cnt} discr"]
        if (ins_90.get("total_sale_usd_90d") or 0) > 0:
            s90_bits.append(f"~{_fmt_usd_short(ins_90['total_sale_usd_90d'])}")
        if ins_90.get("sale_pct_of_float_90d") is not None:
            s90_bits.append(f"{ins_90['sale_pct_of_float_90d']:.2f}% float")
        if ins_90.get("max_seller_pct_sold_90d") is not None:
            s90_bits.append(f"max {ins_90['max_seller_pct_sold_90d']:.0f}% of stake")
        sale_lbl = f"{f4_90_sales} sale{'s' if f4_90_sales != 1 else ''}" + (f" ({', '.join(s90_bits)})" if f4_90_sales > 0 else "")
        buy_lbl = f"{f4_90_buys} buyer{'s' if f4_90_buys != 1 else ''}"
        f4_90_str = f"90D Form 4: {sale_lbl} / {buy_lbl}"

    insider = sentiment.get("insider")
    if insider:
        is_stale = bool(insider.get("stale"))
        if not is_stale and insider.get("period"):
            is_stale, _ = check_mspr_staleness(insider["period"], mkt_date)
        stale_tag = " _(stale >60d)_" if is_stale else ""
        caveat = " _(incl. gifts/exchanges/10b5-1)_" if abs(int(insider.get("change") or 0)) >= 1_000_000 else ""
        ins_val = f"MSPR **{insider['mspr']:+.1f}** · Net {insider['change']:+,} shares ({insider['period']}){stale_tag}{caveat}"
        if f4_90_str:
            ins_val += f" · {f4_90_str}"
        table_rows.append(("Insider Sentiment", ins_val))
    elif f4_90_str:
        table_rows.append(("Insider Sentiment", f4_90_str))

    sent_val = f"**{headline_sent['label']}** ({headline_sent['bull']} bullish / {headline_sent['neutral']} neutral / {headline_sent['bear']} bearish)"
    if tauric_digest and tauric_digest.get("bullets"):
        t_buls = tauric_digest["bullets"]
        t_pos = sum(1 for b in t_buls if b.get("polarity") == "positive")
        t_neg = sum(1 for b in t_buls if b.get("polarity") == "negative")
        sent_val += f" · Tauric Digest: {t_pos}+ / {t_neg}−"
    table_rows.append(("Headline Sentiment", sent_val))

    lines.append("| Metric | Snapshot |")
    lines.append("| :--- | :--- |")
    for k, v in table_rows:
        lines.append(f"| **{k}** | {v} |")
    lines.append("")
    return lines


def _render_stock_relval_and_macro(
    *,
    ticker: str,
    positioning: dict[str, str],
    spot_px: float | None,
    peer_comps: list[dict[str, Any]] | None,
    cross_context: dict[str, Any] | None,
    rel_val: dict[str, Any],
    profile: dict[str, Any],
    energy_fuel: dict[str, Any] | None,
) -> list[str]:
    # 1B. Institutional Peer Relative Value & Cross-Monitor Macro Read-Across
    lines: list[str] = []
    ctx = cross_context or {}

    def _snap_has_data(snap: Any) -> bool:
        return isinstance(snap, dict) and any(k != "_meta" and bool(v) for k, v in snap.items())

    def _snap_is_stale(snap: Any) -> bool:
        return isinstance(snap, dict) and bool((snap.get("_meta") or {}).get("stale"))

    has_macro = any(
        _snap_has_data(ctx.get(k)) or _snap_is_stale(ctx.get(k))
        for k in ("gpu", "credit", "fedwatch", "positioning")
    ) or bool(energy_fuel)
    if not (peer_comps or has_macro or rel_val.get("benchmark_alpha")):
        return lines

    lines.append("### Institutional Relative Value & Macro Read-Across")
    if peer_comps:
        lines.append("| Ticker | Price | 1W / 1M / YTD | Mkt Cap | EV/Sales | Fwd P/E | P/B | Sales Q/Q | GM | Debt/Eq | Short Flt |")
        lines.append("| :--- | ---: | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")

        def _peer_row(sym: str, pos: dict[str, str], bold: bool = False, evs_override: str = "", fpe_override: str = "") -> str:
            px = f"${pos['Price']}" if pos.get("Price") else "—"
            perf = " / ".join(pos.get(k, "—") for k in ("Perf Week", "Perf Month", "Perf YTD"))
            mc = f"${pos['Market Cap']}" if pos.get("Market Cap") else "—"
            if evs_override:
                evs = evs_override
            elif pos.get("EV/Sales"):
                evs_raw = pos["EV/Sales"].strip()
                evs = evs_raw if evs_raw.endswith("x") else f"{evs_raw}x"
            else:
                evs = compute_ev_sales(pos) or (f"{pos['P/S']}x (P/S)" if pos.get("P/S") else "—")
            fpe = fpe_override if fpe_override else (f"{pos['Forward P/E']}x" if pos.get("Forward P/E") else "—")
            pb = f"{pos['P/B']}x" if pos.get("P/B") else "—"
            tag = f"**{sym}**" if bold else sym
            return f"| {tag} | {px} | {perf} | {mc} | {evs} | {fpe} | {pb} | {pos.get('Sales Q/Q', '—')} | {pos.get('Gross Margin', '—')} | {pos.get('Debt/Eq', '—')} | {pos.get('Short Float', '—')} |"

        subj_pos = dict(positioning)
        if spot_px is not None:
            subj_pos["Price"] = f"{spot_px:.2f}"
        subj_evs_ovr = (
            f"{rel_val['subj_evs']:.1f}x*"
            if (not compute_ev_sales(subj_pos) and not subj_pos.get("EV/Sales") and rel_val.get("subj_evs") is not None)
            else ""
        )
        subj_fpe_ovr = (
            f"{rel_val['subj_fpe']:.2f}x"
            if (not subj_pos.get("Forward P/E") and rel_val.get("subj_fpe") is not None)
            else ""
        )
        lines.append(_peer_row(ticker, subj_pos, bold=True, evs_override=subj_evs_ovr, fpe_override=subj_fpe_ovr))
        for peer in peer_comps:
            lines.append(_peer_row(peer["ticker"], peer["pos"], bold=False))

        if rel_val.get("peer_count", 0) >= 2:
            med = rel_val.get("medians") or {}

            def _fm_pct(v: float | None, signed: bool = True) -> str:
                if v is None:
                    return "—"
                return f"{v:+.1f}%" if signed else f"{v:.1f}%"

            def _fm_x(v: float | None) -> str:
                return f"{v:.1f}x" if v is not None else "—"

            m_perf = " / ".join(_fm_pct(med.get(k)) for k in ("perf_1w", "perf_1m", "perf_ytd"))
            m_de = f"{med['debt_eq']:.2f}" if med.get("debt_eq") is not None else "—"
            lines.append(
                f"| **Peer Median** | — | {m_perf} | — | {_fm_x(med.get('ev_sales'))} | {_fm_x(med.get('fwd_pe'))} | {_fm_x(med.get('pb'))} | {_fm_pct(med.get('sales_qoq'))} | {_fm_pct(med.get('gm'), signed=False)} | {m_de} | {_fm_pct(med.get('short_float'), signed=False)} |"
            )
        lines.append("")

        rv_bits: list[str] = []
        if rel_val.get("evs_prem_pct") is not None:
            basis_lbl = rel_val.get("subj_evs_basis") or "EV/Sales"
            rv_bits.append(f"{basis_lbl} **{rel_val['evs_prem_pct']:+.1f}%** vs peer median")
        if rel_val.get("fpe_prem_pct") is not None:
            rv_bits.append(f"Fwd P/E **{rel_val['fpe_prem_pct']:+.1f}%** vs peer median")
        if rel_val.get("pb_prem_pct") is not None:
            rv_bits.append(f"P/B **{rel_val['pb_prem_pct']:+.1f}%** vs peer median")
        if rv_bits:
            lines.append("- **Relative Valuation vs Peers:** " + " · ".join(rv_bits))

        tk_up = ticker.upper()
        if tk_up in ("NVDA", "AVGO"):
            cpart = "AVGO" if tk_up == "NVDA" else "NVDA"
            c_entry = next((p for p in peer_comps if str(p.get("ticker") or "").upper() == cpart), None)
            if c_entry and isinstance(c_entry.get("pos"), dict):
                c_pos = c_entry["pos"]
                sp_bits: list[str] = []
                for lbl_s, k_s in (("1W", "Perf Week"), ("1M", "Perf Month"), ("YTD", "Perf YTD")):
                    sv = _parse_float(subj_pos.get(k_s, ""))
                    cv = _parse_float(c_pos.get(k_s, ""))
                    if sv is not None and cv is not None:
                        sp_bits.append(f"{lbl_s} **{sv - cv:+.1f}%**")
                if sp_bits:
                    sp_lbl = (
                        "Merchant GPU vs. Custom ASIC (`NVDA` vs. `AVGO`)"
                        if tk_up == "NVDA"
                        else "Custom ASIC vs. Merchant GPU (`AVGO` vs. `NVDA`)"
                    )
                    lines.append(f"- **{sp_lbl}:** " + " · ".join(sp_bits))

    if rel_val.get("benchmark_alpha"):
        alpha_bits: list[str] = []
        for row_a in rel_val["benchmark_alpha"]:
            b_parts: list[str] = []
            if row_a.get("excess_1w") is not None:
                b_parts.append(f"1W **{row_a['excess_1w']:+.1f}%**")
            if row_a.get("excess_1m") is not None:
                b_parts.append(f"1M **{row_a['excess_1m']:+.1f}%**")
            if row_a.get("excess_ytd") is not None:
                b_parts.append(f"YTD **{row_a['excess_ytd']:+.1f}%**")
            if b_parts:
                alpha_bits.append(f"vs `{row_a['etf']}` ({' / '.join(b_parts)})")
        if alpha_bits:
            lines.append("- **Relative Alpha vs Benchmarks:** " + " · ".join(alpha_bits))

    gpu = ctx.get("gpu") or {}
    credit = ctx.get("credit") or {}
    fedwatch = ctx.get("fedwatch") or {}
    pos_m = ctx.get("positioning") or {}

    if _snap_is_stale(gpu):
        gm_meta = gpu.get("_meta") or {}
        lines.append(
            f"- **GPU Pricing Power:** _Stale (>{CROSS_CONTEXT_MAX_AGE_DAYS}d, last {gm_meta.get('date', '?')}) — excluded from active vetoes_"
        )
    elif _snap_has_data(gpu):
        gpu_bits: list[str] = []
        is_neocloud = profile.get("theme") == "ai_neocloud"
        is_ai_semis = profile.get("theme") == "ai_semis"
        for label, n_col, s_col, c_col, o_col in (
            ("B300", "nebius_b300", "settle_b300", "coreweave_b300", "ornn_b300"),
            ("B200", "nebius_b200", "settle_b200", "coreweave_b200", "ornn_b200"),
            ("H200", "nebius_h200", "settle_h200", "coreweave_h200", "ornn_h200"),
            ("H100", "nebius_h100", "settle_h100", "coreweave_h100", "ornn_h100"),
        ):
            n_px = _parse_float(gpu.get(n_col, ""))
            s_px = _parse_float(gpu.get(s_col, ""))
            c_px = _parse_float(gpu.get(c_col, ""))
            o_px = _parse_float(gpu.get(o_col, ""))
            if is_neocloud and n_px is not None:
                bit = f"**{label}** Nebius **${n_px:.2f}**"
                if s_px:
                    prem = ((n_px - s_px) / s_px) * 100.0
                    bit += f" vs Settle ${s_px:.2f} ({prem:+.0f}%)"
                if c_px:
                    bit += f" / CRWV ${c_px:.2f}"
                gpu_bits.append(bit)
            elif is_ai_semis and o_px is not None and o_px > 0:
                bit = f"**{label}** Ornn **${o_px:.2f}/hr**"
                if s_px is not None:
                    bit += f" (Gloom ${s_px:.2f})"
                gpu_bits.append(bit)
            elif not is_neocloud and s_px is not None:
                bit = f"**{label}** Settle **${s_px:.2f}/hr**"
                if c_px:
                    bit += f" (CRWV ${c_px:.2f})"
                gpu_bits.append(bit)
        if is_ai_semis or is_neocloud:
            ob300 = _parse_float(gpu.get("ornn_b300", ""))
            oh100 = _parse_float(gpu.get("ornn_h100", ""))
            sb300 = _parse_float(gpu.get("settle_b300", ""))
            sh100 = _parse_float(gpu.get("settle_h100", ""))
            b300_ref, h100_ref = (
                (ob300, oh100)
                if (ob300 is not None and ob300 > 0 and oh100 is not None and oh100 > 0)
                else (sb300, sh100)
            )
            if b300_ref is not None and b300_ref > 0 and h100_ref is not None and h100_ref > 0:
                gpu_bits.append(f"B300/H100 **{b300_ref / h100_ref:.2f}x**")
        if gpu_bits:
            gpu_lbl = "GPU Pricing Power" if is_neocloud else "AI Compute Demand Pulse (GPU Spot Rent)"
            lines.append(f"- **{gpu_lbl} ({gpu.get('date', 'latest')}):** " + " · ".join(gpu_bits))
        otpi_c = _parse_float(gpu.get("otpi_closed", ""))
        otpi_o = _parse_float(gpu.get("otpi_open", ""))
        if otpi_c is not None and otpi_c > 0 and otpi_o is not None and otpi_o > 0:
            lines.append(
                f"- **AI Inference Token Economics (Ornn OTPI, {gpu.get('date', 'latest')}):** Closed **${otpi_c:.4f}** vs Open **${otpi_o:.4f}/Mtok** (**{otpi_c / otpi_o:.1f}x** frontier moat)"
            )

    if energy_fuel:
        ef_bits: list[str] = []
        if energy_fuel.get("ng_price") is not None:
            ng_s = f"Henry Hub NG **${energy_fuel['ng_price']:.2f}/MMBtu**"
            d_bits: list[str] = []
            if energy_fuel.get("ng_chg_1d_pct") is not None:
                d_bits.append(f"{energy_fuel['ng_chg_1d_pct']:+.1f}% 1D")
            if energy_fuel.get("ng_chg_1m_pct") is not None:
                d_bits.append(f"{energy_fuel['ng_chg_1m_pct']:+.1f}% 1M")
            if d_bits:
                ng_s += f" ({' / '.join(d_bits)})"
            ef_bits.append(ng_s)
        if energy_fuel.get("ung_price"):
            ung_s = f"`UNG` ${energy_fuel['ung_price']}"
            if energy_fuel.get("ung_1m"):
                ung_s += f" (1W {energy_fuel.get('ung_1w', '—')} / 1M **{energy_fuel['ung_1m']}**)"
            ef_bits.append(ung_s)
        if ef_bits:
            m1 = energy_fuel.get("ng_chg_1m_pct")
            if m1 is None:
                m1 = _parse_float(energy_fuel.get("ung_1m", ""))
            read = (
                "lower feedstock cost tailwind for behind-the-meter fuel-cell & gas-turbine $/kWh"
                if (m1 is not None and m1 <= -5.0)
                else ("rising gas input cost watch for onsite generation margins" if (m1 is not None and m1 >= 10.0) else "stable natural-gas feedstock backdrop")
            )
            lines.append(f"- **Power Fuel Input ({energy_fuel.get('as_of') or 'session'}):** {' · '.join(ef_bits)} — _{read}_")

    credit_exp = profile.get("credit_exposure", "none")
    lbl_c = (
        "Neocloud Financing / Credit Overhang"
        if credit_exp == "neocloud_crwv"
        else (
            "AI Hyperscaler Credit & CapEx Backdrop"
            if credit_exp == "ai_hyperscaler"
            else "AI Data-Center Offtaker Credit"
        )
    )
    if _snap_is_stale(credit):
        cr_meta = credit.get("_meta") or {}
        lines.append(
            f"- **{lbl_c}:** _Stale (>{CROSS_CONTEXT_MAX_AGE_DAYS}d, last {cr_meta.get('date', '?')}) — excluded from active vetoes_"
        )
    elif _snap_has_data(credit):
        cr_bits: list[str] = []
        cr_date = credit.get("date", "latest")
        cr_meta = credit.get("_meta") or {}
        col_dates = cr_meta.get("col_dates") or {}
        cr_wow = cr_meta.get("wow_deltas") or {}

        def _col_date_tag(col: str) -> str:
            cd = col_dates.get(col)
            return f" [{cd}]" if (cd and cr_date and cd != cr_date) else ""

        def _wow_bp_tag(col: str) -> str:
            dv = cr_wow.get(col)
            return f" ({dv:+.1f} bp WoW)" if (dv is not None and abs(dv) >= 0.2) else ""

        crwv_cds = _parse_float(credit.get("crwv_5y_bp", ""))
        crwv_bond = _parse_float(credit.get("crwv_bond_5y_bp", ""))
        orcl_cds = _parse_float(credit.get("orcl_5y_bp", ""))
        hyp_bond = _parse_float(credit.get("hyperscaler_bond_5y_bp", ""))
        if crwv_cds is not None and credit_exp in ("neocloud_crwv", "ai_hyperscaler"):
            regime = "NORMALIZING (<1,000 bp)" if crwv_cds < 1000 else ("ACUTE STRESS (>1,300 bp)" if crwv_cds > 1300 else "ELEVATED (1,000–1,300 bp)")
            if credit_exp == "neocloud_crwv":
                bit = f"CRWV 5Y CDS **{crwv_cds:,.1f} bp** [{regime}]{_wow_bp_tag('crwv_5y_bp')}"
                if crwv_bond is not None:
                    bit += f" / 5Y Bond G-Spread {crwv_bond:,.1f} bp{_col_date_tag('crwv_bond_5y_bp')}"
                cr_bits.append(bit)
            else:
                cr_bits.append(f"Neocloud Counterparty CRWV 5Y CDS **{crwv_cds:,.1f} bp** [{regime}]{_wow_bp_tag('crwv_5y_bp')} _(info only)_")
        if orcl_cds is not None:
            o_reg = ""
            if credit_exp == "dc_offtaker":
                o_reg = " [ACUTE STRESS (>=400 bp)]" if orcl_cds >= 400 else (" [ELEVATED (250–400 bp)]" if orcl_cds >= 250 else " [CONTAINED (<250 bp)]")
            cr_bits.append(f"ORCL 5Y CDS **{orcl_cds:,.1f} bp**{o_reg}{_wow_bp_tag('orcl_5y_bp')}")
        if hyp_bond is not None:
            cr_bits.append(f"Hyperscaler 5Y Bond Avg **{hyp_bond:,.1f} bp**{_col_date_tag('hyperscaler_bond_5y_bp')}")
        ccc_oas = _parse_float(pos_m.get("ccc_oas_bp", "")) if not _snap_is_stale(pos_m) else None
        if ccc_oas is not None and credit_exp in ("neocloud_crwv", "dc_offtaker"):
            ccc_tag = " [DISTRESSED]" if ccc_oas >= 1100 else ""
            cr_bits.append(f"US HY CCC OAS **{ccc_oas:,.0f} bp**{ccc_tag}")
        if cr_bits:
            lines.append(f"- **{lbl_c} ({cr_date}):** " + " · ".join(cr_bits))

    if _snap_is_stale(fedwatch):
        fw_meta = fedwatch.get("_meta") or {}
        lines.append(
            f"- **Rates & Discount-Rate Backdrop:** _Stale (>{CROSS_CONTEXT_MAX_AGE_DAYS}d, last {fw_meta.get('date', '?')}) — excluded from active vetoes_"
        )
    elif _snap_has_data(fedwatch):
        us10y = _parse_float(fedwatch.get("us10y", ""))
        real10 = _parse_float(fedwatch.get("real_10y", ""))
        be10 = _parse_float(fedwatch.get("be_10y", ""))
        fw_wow = (fedwatch.get("_meta") or {}).get("wow_deltas") or {}
        if us10y is not None:
            u_wow = f" ({fw_wow['us10y'] * 100:+.0f} bp WoW)" if fw_wow.get("us10y") is not None else ""
            fw_txt = f"10Y UST **{us10y:.2f}%**{u_wow}"
            if real10 is not None:
                r_wow = f" {fw_wow['real_10y'] * 100:+.0f}bp" if fw_wow.get("real_10y") is not None else ""
                fw_txt += f" (Real **{real10:.2f}%**{r_wow}"
                if be10 is not None:
                    fw_txt += f" / BE {be10:.2f}%"
                fw_txt += ")"
            if profile.get("rate_sensitivity") == "nominal_10y_mortgage":
                fw_txt += f" · Est. 30Y Mortgage **~{us10y + 1.75:.2f}%–{us10y + 2.15:.2f}%** ({'refi freeze — needs 10Y < 4.25%' if us10y >= 4.50 else 'refi window active'})"
            elif fedwatch.get("regime"):
                fw_txt += f" · Regime `{fedwatch['regime']}`"
            lines.append(f"- **Rates & Discount-Rate Backdrop ({fedwatch.get('date', 'latest')}):** {fw_txt}")

    if _snap_is_stale(pos_m):
        pm_meta = pos_m.get("_meta") or {}
        lines.append(
            f"- **Systematic Positioning Gate:** _Stale (>{CROSS_CONTEXT_MAX_AGE_DAYS}d, last {pm_meta.get('date', '?')}) — excluded from active vetoes_"
        )
    elif _snap_has_data(pos_m) and pos_m.get("regime"):
        vix_s = f" · VIX **{pos_m['vix']}**" if pos_m.get("vix") else ""
        skew_s = f" · SKEW **{pos_m['skew']}**" if pos_m.get("skew") else ""
        eff_cta = pos_m.get("cta_score_effective") or pos_m.get("cta_weighted_score") or pos_m.get("cta_score")
        cta_s = f" · CTA **{eff_cta}/100**" if eff_cta else ""
        pm_s = f" · PM **{pos_m['pm_score']}**" if pos_m.get("pm_score") else ""
        call_s = f" (`{pos_m['pm_call']}`)" if pos_m.get("pm_call") else ""
        move_s = f" · MOVE **{pos_m['move']}**" if pos_m.get("move") else ""
        lines.append(
            f"- **Systematic Positioning Gate ({pos_m.get('date', 'latest')}):** Regime **`{pos_m['regime']}`**{vix_s}{skew_s}{cta_s}{pm_s}{call_s}{move_s}"
        )
    lines.append("")
    return lines


def _render_stock_tauric_section(
    *,
    tauric_digest: dict[str, Any] | None,
    tauric_thesis: dict[str, Any] | None,
    tauric_research: dict[str, Any] | None,
    mkt_date: dt.date,
) -> list[str]:
    if not (tauric_digest or tauric_thesis or tauric_research):
        return []
    lines: list[str] = ["### Tauric AI Daily Digest & Thesis"]
    if tauric_research:
        r_date = tauric_research.get("prepared_for") or tauric_research.get("generated_at", "")[:10] or "latest"
        r_stale = bool(tauric_research.get("stale")) or _is_iso_date_stale(r_date, mkt_date, 30)[0]
        r_stale_tag = " _(stale >30d)_" if r_stale else ""
        stance = tauric_research["stance"].upper()
        stance_icon = (
            "🟢"
            if stance in ("BULLISH", "BUY", "OVERWEIGHT", "LONG")
            else ("🔴" if stance in ("BEARISH", "SELL", "UNDERWEIGHT", "SHORT") else "⚪")
        )
        lines.append(f"> **Tauric Research Stance:** {stance_icon} `{stance}` _(prepared {r_date})_{r_stale_tag}")
        lines.append("")

    if tauric_digest:
        d_date = tauric_digest.get("digest_date") or tauric_digest.get("generated_at", "")[:10] or "latest"
        d_stale = bool(tauric_digest.get("stale")) or _is_iso_date_stale(d_date, mkt_date, 14)[0]
        d_stale_tag = " _(stale >14d)_" if d_stale else ""
        if tauric_digest.get("headline"):
            lines.append(f"> **Daily Digest ({d_date}):**{d_stale_tag} {tauric_digest['headline']}")
        for b in (tauric_digest.get("bullets") or [])[:5]:
            pol = b.get("polarity", "neutral")
            icon = "🟢" if pol == "positive" else ("🔴" if pol == "negative" else "⚪")
            ev = b.get("event_type", "")
            ev_tag = f"`[{ev.replace('_', ' ')}]` " if ev and ev not in ("other", "none") else ""
            lines.append(f"- {icon} {ev_tag}{b['text']}")
        watch_items = tauric_digest.get("watch_items") or []
        if watch_items:
            lines.append("")
            lines.append("**Key Watch Items:**")
            for w in watch_items[:3]:
                lines.append(f"- {w}")
        lines.append("")

    if tauric_thesis:
        t_date = tauric_thesis.get("generated_at", "")[:10] or "latest"
        t_stale = bool(tauric_thesis.get("stale")) or _is_iso_date_stale(t_date, mkt_date, 30)[0]
        t_stale_tag = " _(stale >30d)_" if t_stale else ""
        if tauric_thesis.get("narrative"):
            lines.append(f"**Live Thesis Narrative ({t_date}):**{t_stale_tag} {tauric_thesis['narrative']}")
            lines.append("")
        for heading, key, lim in (
            ("Key Drivers", "drivers", 3),
            ("Key Risks", "risks", 3),
            ("Upcoming Catalysts", "catalysts", 3),
            ("Open Questions", "open_questions", 3),
        ):
            items = tauric_thesis.get(key) or []
            if items:
                lines.append(f"**{heading}:**")
                for txt in items[:lim]:
                    lines.append(f"- {txt}")
                lines.append("")
    return lines


def _render_stock_filings_news_and_tail(
    *,
    ticker: str,
    sec_cik: str,
    lookback_hours: int,
    cfg: StockConfig,
    filings: list[dict[str, Any]],
    recent: list[dict[str, Any]],
    showing_fallback: bool,
    mkt_date: dt.date,
    resolved_states: dict[str, dict[str, Any]],
    profile: dict[str, Any],
    tauric_ohlcv: dict[str, Any] | None,
    tauric_options: dict[str, Any] | None,
    tauric_analyst: dict[str, Any] | None,
    tauric_calendar: dict[str, Any] | None,
    sec_xbrl: dict[str, Any] | None,
) -> list[str]:
    # 2. SEC EDGAR Filings
    lines: list[str] = [f"### SEC EDGAR Filings (CIK {sec_cik})" if sec_cik else "### SEC EDGAR Filings"]
    if filings:
        week_ago = (mkt_date - dt.timedelta(days=7)).isoformat()
        for f in filings:
            badge = " 🆕" if f["date"] >= week_ago else ""
            lines.append(f"- **`{f['form']}`** ({f['date']}){badge} — [{f['description']}]({f['url']})")
    else:
        if not sec_cik and not cfg.finnhub_api_key:
            lines.append("_SEC EDGAR filings skipped (no valid CIK configured in `watchlist.json` and `FINNHUB_API_KEY` unset)._")
        else:
            hint = "" if cfg.finnhub_api_key else " Add a free `FINNHUB_API_KEY` repo secret to fetch SEC filings reliably from GitHub Actions."
            lines.append(f"_SEC EDGAR filings temporarily unavailable.{hint}_")
    lines.append("")

    # 3. News & Catalysts
    if showing_fallback:
        lines.append(f"### Latest Headlines _(No new items in the last {lookback_hours}h — showing most recent)_")
    else:
        lines.append(f"### News & Catalysts (Last {lookback_hours}h — {len(recent)} items)")

    if not recent:
        lines.append(f"_No {ticker} headlines found._")
    else:
        catalyst_hits, other_items = prioritize_catalyst_headlines(recent, ticker, cfg.company_name)
        if catalyst_hits:
            lines.append("")
            lines.append("**Flagged Catalyst Headlines:**")
            for item in catalyst_hits[:10]:
                peer_tag = "`[PEER READ-THROUGH]` " if item.get("is_peer_readthrough") else ""
                tag_str = " ".join(f"`[{t}]`" for t in item["tags"])
                ts = item["published"].astimezone(HKT).strftime("%b %d %H:%M HKT") if item["published"] else ""
                lines.append(f"- {peer_tag}{tag_str} [{item['title']}]({item['link']}) — _{item['source']}_ ({ts})")

        if other_items:
            lines.append("")
            lines.append("**Other Recent Headlines:**")
            for item in other_items[:8]:
                peer_tag = "`[PEER READ-THROUGH]` " if item.get("is_peer_readthrough") else ""
                ts = item["published"].astimezone(HKT).strftime("%b %d %H:%M HKT") if item["published"] else ""
                lines.append(f"- {peer_tag}[{item['title']}]({item['link']}) — _{item['source']}_ ({ts})")

    lines.append("")
    lines.extend(
        render_feed_provenance_markdown(
            resolved_states,
            preferred_order=FEED_PROVENANCE_ORDER,
            heading="### Feed Provenance & Health",
        )
        .rstrip("\n")
        .splitlines()
    )
    lines.append("")
    lines.extend(
        build_coverage_boundary(
            profile,
            tauric_ohlcv_active=bool(tauric_ohlcv),
            ohlcv_source=(tauric_ohlcv.get("source") or "") if isinstance(tauric_ohlcv, dict) else "",
            tauric_options_active=bool(tauric_options),
            tauric_analyst_active=bool(tauric_analyst or tauric_calendar),
            xbrl_fpi_lag=bool(isinstance(sec_xbrl, dict) and (sec_xbrl.get("fpi_annual_lag") or sec_xbrl.get("is_fpi_20f"))),
        )
    )
    lines.append("")
    lines.append("---")
    lines.append("_Automated daily monitor via GitHub Actions (`scripts/monitors/monitor_stock.py`)._")
    return lines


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

    lines: list[str] = [
        f"## {ticker} Daily Briefing — {now_hkt.strftime('%Y-%m-%d %H:%M HKT')}",
        "",
        f"**Setup Trend: `{scorecard['setup_trend']}`**",
        f"**PM Sizing Directive: `{scorecard['sizing_directive']}`** (Score **{scorecard['sizing_score']:+d}**, range -12..+7)",
        f"> **Desk Alerts:** {' · '.join(scorecard['desk_alerts'])}",
        f"> **Trade Expression:** {trade_expr}",
    ]
    wg = bundle.get("weight_guidance") or {}
    if wg.get("summary_line"):
        lines.append(f"> **Vol-Budget Weight Guide (pre-L1/L2):** {wg['summary_line']}")
    if bundle.get("hysteresis_note"):
        lines.append(f"> **Hysteresis / Confirmation:** {bundle['hysteresis_note']}")
    if scorecard.get("execution_flags"):
        lines.append(f"> **Execution Timing Flags:** {' · '.join(scorecard['execution_flags'])}")
    lines.append("")
    lines.extend(
        _render_stock_snapshot_table(
            quote=quote, positioning=positioning, options_flow=options_flow, sentiment=sentiment,
            sec_xbrl=sec_xbrl, rel_val=bundle["rel_val"], fund_health=bundle["fund_health"],
            exec_m=bundle["exec_m"], earnings_info=bundle["earnings_info"], opt_flow=bundle["opt_flow"],
            consensus=bundle["consensus"], tauric_options=tauric_options, factor_beta=factor_beta,
            tauric_analyst=tauric_analyst, tauric_digest=tauric_digest, spot_px=spot_px,
            mkt_date=mkt_date, headline_sent=headline_sent,
            own_val=bundle.get("own_val"), insider_signals=bundle.get("insider_signals"),
            profile=profile,
        )
    )
    lines.extend(
        _render_stock_relval_and_macro(
            ticker=ticker, positioning=positioning, spot_px=spot_px, peer_comps=peer_comps,
            cross_context=cross_context, rel_val=bundle["rel_val"], profile=profile,
            energy_fuel=energy_fuel,
        )
    )
    lines.extend(
        _render_stock_tauric_section(
            tauric_digest=tauric_digest, tauric_thesis=tauric_thesis,
            tauric_research=tauric_research, mkt_date=mkt_date,
        )
    )
    lines.extend(
        _render_stock_filings_news_and_tail(
            ticker=ticker, sec_cik=sec_cik, lookback_hours=lookback_hours, cfg=cfg,
            filings=filings, recent=recent, showing_fallback=showing_fallback, mkt_date=mkt_date,
            resolved_states=resolved_states, profile=profile, tauric_ohlcv=tauric_ohlcv,
            tauric_options=tauric_options, tauric_analyst=tauric_analyst,
            tauric_calendar=tauric_calendar, sec_xbrl=sec_xbrl,
        )
    )
    return "\n".join(lines) + "\n"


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
    def _fetch_finviz_group() -> tuple[dict[str, str], list[dict[str, Any]], dict[str, dict[str, str]], dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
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
        return positioning, peer_comps, benchmark_etfs, fs_pos, fs_peers

    def _fetch_quote_group() -> tuple[dict[str, Any] | None, dict[str, dict[str, Any]]]:
        fs: dict[str, dict[str, Any]] = {}
        return fetch_quote_finnhub(cfg.ticker, cfg.finnhub_api_key, feed_states=fs), fs

    def _fetch_options_group() -> tuple[dict[str, str], dict[str, dict[str, Any]]]:
        fs: dict[str, dict[str, Any]] = {}
        return fetch_options_flow(cfg.ticker, ref_date=mkt_date, feed_states=fs), fs

    def _fetch_tauric_group() -> dict[str, tuple[Any, dict[str, dict[str, Any]]]]:
        def _wrap(fn: Any, *args: Any, **kwargs: Any) -> Any:
            def _call() -> tuple[Any, dict[str, dict[str, Any]]]:
                fs: dict[str, dict[str, Any]] = {}
                return fn(*args, feed_states=fs, **kwargs), fs
            return _call

        return run_parallel(
            {
                "tauric_ohlcv": _wrap(fetch_tauric_ohlcv, cfg.ticker, cfg.tauric_api_key),
                "tauric_options": _wrap(fetch_tauric_options, cfg.ticker, cfg.tauric_api_key),
                "tauric_digest": _wrap(fetch_tauric_digest, cfg.ticker, cfg.tauric_api_key, ref_date=mkt_date),
                "tauric_thesis": _wrap(fetch_tauric_thesis, cfg.ticker, cfg.tauric_api_key, ref_date=mkt_date),
                "tauric_analyst": _wrap(fetch_tauric_analyst, cfg.ticker, cfg.tauric_api_key),
                "tauric_calendar": _wrap(fetch_tauric_calendar, cfg.ticker, cfg.tauric_api_key),
                "tauric_research": _wrap(fetch_tauric_research, cfg.ticker, cfg.tauric_api_key, ref_date=mkt_date),
            },
            max_workers=4,
        )

    def _fetch_sec_group() -> tuple[dict[str, Any] | None, list[dict[str, str]], dict[str, dict[str, Any]]]:
        fs: dict[str, dict[str, Any]] = {}
        sec_xbrl = fetch_sec_xbrl_fundamentals(cfg.sec_cik, ref_date=mkt_date, feed_states=fs)
        filings = fetch_sec_filings(
            cfg.ticker,
            cfg.sec_cik,
            limit=5,
            api_key=cfg.finnhub_api_key,
            ref_date=mkt_date,
            feed_states=fs,
        )
        return sec_xbrl, filings, fs

    def _fetch_news_group() -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
        fs: dict[str, dict[str, Any]] = {}
        news = fetch_news(
            cfg.ticker,
            now_utc,
            company_name=cfg.company_name,
            api_key=cfg.finnhub_api_key,
            custom_query=cfg.news_query,
            lookback_hours=cfg.lookback_hours,
            feed_states=fs,
        )
        return news, fs

    # Wave 1: 6 distinct host groups (Finviz and SEC stay strictly serialized within their worker)
    w1 = run_parallel(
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
    quote, fs_quote = w1["quote"]
    positioning, peer_comps, benchmark_etfs, fs_finviz_pos, fs_finviz_peers = w1["finviz"]
    options_flow, fs_opt = w1["options_flow"]
    tauric_res = w1["tauric"]
    tauric_ohlcv, fs_t_ohlcv = tauric_res["tauric_ohlcv"]
    tauric_options, fs_t_opt = tauric_res["tauric_options"]
    tauric_digest, fs_t_digest = tauric_res["tauric_digest"]
    tauric_thesis, fs_t_thesis = tauric_res["tauric_thesis"]
    tauric_analyst, fs_t_analyst = tauric_res["tauric_analyst"]
    tauric_calendar, fs_t_cal = tauric_res["tauric_calendar"]
    tauric_research, fs_t_res = tauric_res["tauric_research"]
    sec_xbrl, filings, fs_sec = w1["sec"]
    news, fs_news = w1["news"]

    # Wave 2: dependent tail tasks (sentiment depends on tauric_analyst; factor_beta on tauric_ohlcv; energy on benchmark_etfs)
    def _fetch_sentiment_group() -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
        fs: dict[str, dict[str, Any]] = {}
        sentiment = fetch_finnhub_sentiment(
            cfg.ticker,
            cfg.finnhub_api_key,
            now_utc,
            skip_analyst=bool(tauric_analyst),
            feed_states=fs,
        )
        return sentiment, fs

    def _fetch_factor_beta_group() -> tuple[dict[str, Any] | None, dict[str, dict[str, Any]]]:
        fs: dict[str, dict[str, Any]] = {}
        if isinstance(tauric_ohlcv, dict) and tauric_ohlcv.get("close_series"):
            fb_syms = ("SPY", str(profile.get("factor_benchmark") or "QQQ"))
            bench_ohlcv = fetch_benchmark_ohlcv_series(
                fb_syms,
                cfg.tauric_api_key,
                ref_date=mkt_date,
                feed_states=fs,
            )
            return compute_factor_beta_alpha(tauric_ohlcv, bench_ohlcv, profile), fs
        return None, fs

    def _fetch_energy_group() -> tuple[dict[str, Any] | None, dict[str, dict[str, Any]]]:
        fs: dict[str, dict[str, Any]] = {}
        if "energy" in (profile.get("macro_links") or ()):
            fuel = fetch_natgas_fuel_context(
                cfg.tauric_api_key,
                benchmark_etfs=benchmark_etfs,
                ref_date=mkt_date,
                feed_states=fs,
            )
            return fuel, fs
        return None, fs

    w2 = run_parallel(
        {
            "sentiment": _fetch_sentiment_group,
            "factor_beta": _fetch_factor_beta_group,
            "energy_fuel": _fetch_energy_group,
        },
        max_workers=3,
    )
    sentiment, fs_sent = w2["sentiment"]
    factor_beta, fs_fb = w2["factor_beta"]
    energy_fuel, fs_energy = w2["energy_fuel"]

    fs_cross: dict[str, dict[str, Any]] = {}
    cross_context = load_cross_monitor_context(
        cfg.ticker,
        ref_date=mkt_date,
        profile=profile,
        feed_states=fs_cross,
    )

    for sub_fs in (
        fs_quote,
        fs_finviz_pos,
        fs_opt,
        fs_t_ohlcv,
        fs_t_opt,
        fs_t_digest,
        fs_t_thesis,
        fs_t_analyst,
        fs_t_cal,
        fs_t_res,
        fs_sent,
        fs_sec,
        fs_news,
        fs_finviz_peers,
        fs_fb,
        fs_energy,
        fs_cross,
    ):
        feed_states.update(sub_fs)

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
        )
        update_stocks_history_csv(Path(history_csv), hist_row)

    if output_path:
        Path(output_path).write_text(md, encoding="utf-8")

    clean_webhook = webhook_url.strip()
    if clean_webhook:
        try:
            send_webhook(clean_webhook, md)
        except Exception as exc:
            print(f"[warn] Webhook delivery failed: {exc}", file=sys.stderr)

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
        output_path=args.output,
        history_csv=args.history_csv,
        webhook_url=os.getenv("ALERT_WEBHOOK_URL", "").strip(),
    )
    if not args.output:
        print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
