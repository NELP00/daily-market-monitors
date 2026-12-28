#!/usr/bin/env python3
"""Daily stock positioning, options flow, sentiment, SEC EDGAR filings, and news monitor.

Uses Python standard library only (no external pip dependencies required).
Configurable via env vars (MONITOR_TICKER, COMPANY_NAME, SEC_CIK, NEWS_LOOKBACK_HOURS).
Optional env vars:
  FINNHUB_API_KEY   - Free Finnhub API key for reliable SEC filings, analyst/insider sentiment & company news
  TAURIC_API_KEY    - Optional Tauric API key for daily AI security digest & live institutional thesis
  ALERT_WEBHOOK_URL - Optional Discord/Slack webhook URL for push alerts
"""

from __future__ import annotations

from dataclasses import dataclass
import argparse
import csv
import datetime as dt
import email.utils
import html as html_lib
import json
import math
import os
import re
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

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


def us_market_date(now_utc: dt.datetime) -> dt.date:
    """Convert a UTC timestamp to the US Eastern (America/New_York) calendar date."""
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=dt.timezone.utc)
    try:
        return now_utc.astimezone(ZoneInfo("America/New_York")).date()
    except Exception:
        return now_utc.astimezone(dt.timezone(dt.timedelta(hours=-5))).date()


TICKER = os.getenv("MONITOR_TICKER", "NBIS").strip().upper() or "NBIS"
COMPANY_NAME = os.getenv("COMPANY_NAME", "Nebius Group").strip()
SEC_CIK = normalize_sec_cik(os.getenv("SEC_CIK", "0001513845"))
LOOKBACK_HOURS = int(os.getenv("NEWS_LOOKBACK_HOURS", "36"))
FINNHUB_API_KEY = os.getenv("FINNHUB_API_KEY", "").strip()
TAURIC_API_KEY = os.getenv("TAURIC_API_KEY", "").strip()
TAURIC_BASE_URL = "https://api.tauric.ai"
TAURIC_MAX_BYTES = 1_500_000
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
        "benchmarks": ("QQQ", "SMH"),
    },
    "BE": {
        "theme": "ai_power_grid",
        "sector_type": "general",
        "macro_links": ("credit", "fedwatch", "positioning"),
        "rate_sensitivity": "real_10y",
        "credit_exposure": "dc_offtaker",
        "benchmarks": ("SPY", "XLU"),
    },
    "EROC": {
        "theme": "ai_power_grid",
        "sector_type": "general",
        "macro_links": ("credit", "fedwatch", "positioning"),
        "rate_sensitivity": "real_10y",
        "credit_exposure": "dc_offtaker",
        "benchmarks": ("SPY", "XLU"),
    },
    "RKT": {
        "theme": "mortgage_fintech",
        "sector_type": "financials",
        "macro_links": ("fedwatch", "positioning"),
        "rate_sensitivity": "nominal_10y_mortgage",
        "credit_exposure": "none",
        "benchmarks": ("SPY", "XLF"),
    },
}


def resolve_ticker_profile(
    ticker: str,
    watchlist_entry: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Resolve config-driven theme, sector_type, macro_links, rate/credit exposure & ETF benchmarks."""
    tk = str(ticker or "").strip().upper()
    prof = dict(DEFAULT_TICKER_PROFILE)
    if tk in TICKER_PROFILES:
        prof.update(TICKER_PROFILES[tk])
    if isinstance(watchlist_entry, dict):
        for key in ("theme", "sector_type", "rate_sensitivity", "credit_exposure"):
            val = watchlist_entry.get(key)
            if isinstance(val, str) and val.strip():
                prof[key] = val.strip()
        for key in ("macro_links", "benchmarks"):
            val = watchlist_entry.get(key)
            if isinstance(val, (list, tuple)) and val:
                prof[key] = tuple(str(x).strip() for x in val if str(x).strip())
    return prof


@dataclass(frozen=True)
class StockConfig:
    """Immutable per-run stock configuration (spec: docs/stock-architecture-provenance-spec.md)."""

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
) -> StockConfig:
    """Build an immutable StockConfig from CLI overrides + environment variables."""
    raw_ticker = ticker if ticker is not None else os.getenv("MONITOR_TICKER", TICKER)
    tk = str(raw_ticker or "NBIS").strip().upper() or "NBIS"
    raw_company = company_name if company_name is not None else os.getenv("COMPANY_NAME", COMPANY_NAME)
    if sec_cik is not None:
        cik = normalize_sec_cik(sec_cik)
    elif "SEC_CIK" in os.environ:
        cik = normalize_sec_cik(os.environ.get("SEC_CIK", ""))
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
        watchlist_entry=watchlist_entry,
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
    "optioncharts_flow",
    "tauric_options",
    "sec_filings",
    "finnhub_sentiment",
    "peer_comps",
    "cross_monitor_csvs",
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
    """Structured provenance record inspired by FieldStates ({status, reason, retryable})."""
    return {
        "source": source,
        "status": status,
        "as_of": as_of,
        "reason": reason,
        "retryable": bool(retryable),
        "detail": detail,
    }


def _classify_fetch_error(exc: Exception) -> tuple[str, bool]:
    """Classify an upstream fetch/parse exception into (reason, retryable)."""
    if isinstance(exc, urllib.error.HTTPError):
        if exc.code == 429:
            return ("rate_limited (HTTP 429)", True)
        if exc.code >= 500:
            return (f"upstream_5xx (HTTP {exc.code})", True)
        if exc.code in (401, 403):
            return (f"auth_error (HTTP {exc.code})", False)
        return (f"http_error (HTTP {exc.code})", False)
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return ("timeout", True)
    if isinstance(exc, urllib.error.URLError):
        return (f"network_error ({exc.reason})", True)
    if isinstance(exc, (json.JSONDecodeError, ET.ParseError, ValueError)):
        return (f"malformed_payload ({type(exc).__name__})", True)
    return (f"fetch_error ({type(exc).__name__})", True)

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
        ("GEV", "GE Vernova"),
        ("VRT", "Vertiv"),
        ("BE", "Bloom Energy"),
        ("PWR", "Quanta Services"),
    ],
    "RKT": [
        ("UWMC", "UWM Holdings"),
        ("PFSI", "PennyMac"),
        ("Z", "Zillow Group"),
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
            r"\b(data\s*center|capacity|megawatt|gigawatt|\bmw\b|\bgw\b|vineland|missouri|alabama|finland|pennsylvania|west\s*texas|delay|buildout|capex|cluster|gpu|blackwell|rubin|microgrid|bridge\s*power|onsite\s*power|natural\s*gas|generator|ercot|grid|fuel\s*cell|solid\s*oxide)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "CONTRACTS",
        re.compile(
            r"\b(contract|agreement|deal|partnership|backlog|rpo|sovereign|supply\s*agreement|offtake|customer\s+win)\b",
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
            r"\b(upgrade|downgrade|price\s*target|rating|analyst|cantor|goldman|morgan|jpmorgan|jefferies|mizuho|outperform|overweight|underweight|neutral|buy\s*rating|sell\s*rating)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "FINANCING",
        re.compile(
            r"\b(financing|debt|bond|convertible|prepayment|offering|dilution|credit\s*facility|asset-backed|loan|capital\s*raise|ipo|shelf|atm)\b",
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
    r"|breaks?\s+below\s+\$[\d.]+\s+support\s*-\s*stock\s+traders\s+daily)",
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


def http_get(url: str, timeout: int = 12, user_agent: str = USER_AGENT) -> bytes:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": user_agent,
            "Accept": "application/json, application/xml, text/xml, text/html, text/csv, */*",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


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
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val)
    try:
        return float(str(val).replace(",", "").replace("$", "").replace("%", "").strip())
    except Exception:
        return None


def parse_form4_xml(xml_bytes: bytes) -> dict[str, Any]:
    """Parse SEC Form 4 XML into structured insider metrics + plain-English summary.

    Normative spec: docs/stock-sec-filings-spec.md §2.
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


def _decode_8k_items(items: list[str] | None, text: str = "") -> str:
    codes: list[str] = []
    if items:
        for it in items:
            for part in str(it).split(","):
                c = part.strip()
                if c and c not in codes:
                    codes.append(c)
    if not codes and text:
        for m in re.finditer(r"\bItem\s+(\d\.\d\d)\b", text, re.IGNORECASE):
            c = m.group(1)
            if c not in codes:
                codes.append(c)
            if len(codes) >= 3:
                break
    labels = [f"Item {c} ({SEC_8K_ITEMS[c]})" if c in SEC_8K_ITEMS else f"Item {c}" for c in codes[:3]]
    return ", ".join(labels)


def summarize_html_filing(
    html_bytes: bytes,
    *,
    form: str = "",
    items: list[str] | None = None,
) -> str | None:
    """Extract clean non-boilerplate summary from HTML/iXBRL SEC filings (spec: docs/stock-sec-filings-spec.md §4)."""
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
        decoded = _decode_8k_items(items, text)
        if decoded:
            item_prefix = decoded

    uri_or_xbrl = re.compile(
        r"(https?://|fasb\.org|xbrl\.sec\.gov|iso4217:|us-gaap:|srt:|dei:|\b[a-z][a-z0-9_-]{1,14}:[A-Z][A-Za-z0-9_]{4,}\b)",
        re.IGNORECASE,
    )
    postal_or_addr = re.compile(
        r"(\b\d{4}\s+[A-Z]{2}\s+[A-Za-z]+|\(address of principal executive|zip code|telephone number|area code|exact name of registrant|commission file|irs employer|date of earliest event reported)",
        re.IGNORECASE,
    )
    boilerplate = re.compile(
        r"^(\(?exact name of registrant|united states|securities and exchange commission|washington,\s*d\.?c\.?|form\s+[0-9a-z\-]+|report of foreign|pursuant to rule|pursuant to section|for the month of|for the (quarterly|annual|transition) period|commission file|nebius group|rocket companies|bloom energy|erock|burgerweeshuispad|amsterdam|netherlands|indicate by check|table of contents|exhibit\s+\d|signature|as filed with the securities|the securities exchange act|registration statement under|check the appropriate box|\(?address of principal executive|large accelerated filer|emerging growth company|title of each class|trading symbol|name of each exchange|information contained in this report on form|reports under cover of form|date of report\b)",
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
        snippet = line[:180] + ("..." if len(line) > 180 else "")
        break

    if item_prefix and snippet:
        return f"{item_prefix} — {snippet}"
    if item_prefix:
        return item_prefix
    return snippet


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
    if form_up.startswith("8-K") and items:
        item_lbl = _decode_8k_items(items)
        if item_lbl:
            fallback = f"{fallback}: {item_lbl}"
    if not report_url:
        return fallback, {}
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
            snippet = summarize_html_filing(raw, form=form_up, items=items)
            if snippet:
                base_lbl = describe_sec_form(form)
                return f"{base_lbl}: {snippet}", {}
    except Exception as exc:
        print(f"[warn] Could not summarize SEC filing ({form}): {exc}", file=sys.stderr)
    return fallback, {}


def summarize_sec_filing(form: str, report_url: str) -> str:
    """Download and extract a concise plain-English summary of an SEC filing."""
    summary, _ = summarize_sec_filing_detailed(form, report_url)
    return summary


def fetch_sec_filings_finnhub(
    ticker: str,
    api_key: str,
    limit: int = 5,
    material_extra: int = 3,
    extra_form4: int = 6,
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
    cutoff_14d = ((ref_date or us_market_date(dt.datetime.now(dt.timezone.utc))) - dt.timedelta(days=14)).isoformat()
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

        for entry in data[limit:40]:
            form_up = (entry.get("form") or "").strip().upper()
            filed = (entry.get("filedDate") or "").strip()[:10]
            if form_up.startswith("4") and filed >= cutoff_14d and form4_added < extra_form4:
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
    extra_form4: int = 6,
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
    cutoff_14d = ((ref_date or us_market_date(dt.datetime.now(dt.timezone.utc))) - dt.timedelta(days=14)).isoformat()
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
                summary, meta = describe_sec_form(forms[idx], desc), {}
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

        for idx in range(limit, min(len(forms), 40)):
            form_up = forms[idx].strip().upper()
            filed = filing_dates[idx] if idx < len(filing_dates) else ""
            if form_up.startswith("4") and filed >= cutoff_14d and form4_added < extra_form4:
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
) -> dict[str, Any]:
    """Extract structured 14d insider selling (distinct insiders, 10b5-1 vs discretionary, notional)
    and 30d tiered dilution filings (material offerings vs routine S-8 plans).

    Normative spec: docs/stock-sec-filings-spec.md §5.2.
    """
    cutoff_14d = (ref_date - dt.timedelta(days=14)).isoformat()
    cutoff_30d = (ref_date - dt.timedelta(days=30)).isoformat()

    discretionary_sellers: set[str] = set()
    plan_10b5_1_sellers: set[str] = set()
    sale_filings_count = 0
    total_sale_usd = 0.0
    buy_insiders: set[str] = set()
    total_buy_usd = 0.0

    material_dilution: list[str] = []
    routine_equity: list[str] = []

    for idx, f in enumerate(filings):
        form_up = (f.get("form") or "").strip().upper()
        f_date = (f.get("date") or "").strip()[:10]
        desc = f.get("description") or ""
        desc_lo = desc.lower()
        meta = f.get("meta") if isinstance(f.get("meta"), dict) else None

        if form_up.startswith("4") and f_date >= cutoff_14d:
            if meta:
                actor_key = (meta.get("owner") or f"insider_{idx}").strip().lower()
                is_plan = bool(meta.get("is_10b5_1"))
                sold_sh = float(meta.get("open_market_sale_shares") or 0.0)
                sold_usd = float(meta.get("open_market_sale_usd") or 0.0)
                bought_sh = float(meta.get("open_market_buy_shares") or 0.0)
                bought_usd = float(meta.get("open_market_buy_usd") or 0.0)
                if sold_sh > 0:
                    sale_filings_count += 1
                    total_sale_usd += sold_usd
                    if is_plan:
                        plan_10b5_1_sellers.add(actor_key)
                    else:
                        discretionary_sellers.add(actor_key)
                if bought_sh > 0:
                    buy_insiders.add(actor_key)
                    total_buy_usd += bought_usd
            else:
                # Backward-compatible fixture/string fallback
                is_plan = "[10b5-1]" in desc_lo or "10b5-1" in desc_lo
                if "sold " in desc_lo or "disposed " in desc_lo:
                    sale_filings_count += 1
                    # Infer actor from leading words before verb
                    actor_m = re.match(r"^([^;()]+)", desc)
                    actor_key = (actor_m.group(1).strip().lower() if actor_m else f"insider_{idx}")
                    if is_plan:
                        plan_10b5_1_sellers.add(actor_key)
                    else:
                        discretionary_sellers.add(actor_key)
                    usd_m = re.search(r"~\$([\d,]+)", desc)
                    if usd_m:
                        val = _parse_float(usd_m.group(1))
                        if val:
                            total_sale_usd += val
                if "bought " in desc_lo:
                    actor_m = re.match(r"^([^;()]+)", desc)
                    buy_insiders.add(actor_m.group(1).strip().lower() if actor_m else f"buyer_{idx}")

        if f_date >= cutoff_30d:
            if form_up in MATERIAL_DILUTION_FORMS:
                material_dilution.append(f.get("form", form_up))
            elif form_up in ROUTINE_EQUITY_FORMS:
                routine_equity.append(f.get("form", form_up))

    cluster_discretionary = (len(discretionary_sellers) >= 2) or (
        sale_filings_count >= 3 and len(discretionary_sellers) >= 1
    )
    cluster_10b5_1_only = (sale_filings_count >= 3 and len(discretionary_sellers) == 0)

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
    """Verify headline entity relevance and reject noise / cross-domain collisions (spec: docs/stock-news-catalyst-spec.md §3)."""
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
    norm = re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()
    return norm


def _token_jaccard(a: str, b: str) -> float:
    ta = set(a.split())
    tb = set(b.split())
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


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
    # Publisher-suffix-invariant & token-Jaccard deduplication
    kept_stems: list[str] = []
    seen_prefix: set[str] = set()
    deduped: list[dict[str, Any]] = []
    # Prefer Finnhub over Google News when timestamps tie
    for item in sorted(
        all_items,
        key=lambda x: (
            x["published"] or dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc),
            1 if x.get("_is_finnhub") else 0,
        ),
        reverse=True,
    ):
        is_fh = bool(item.pop("_is_finnhub", False))
        if not is_headline_relevant(item["title"], ticker, comp, is_finnhub=is_fh):
            continue
        stem = normalize_headline_key(item["title"])
        prefix = stem[:70]
        if not stem or prefix in seen_prefix:
            continue
        if len(stem.split()) >= 4 and any(_token_jaccard(stem, prev) >= 0.80 for prev in kept_stems):
            continue
        seen_prefix.add(prefix)
        kept_stems.append(stem)
        tags = [label for label, pattern in CATALYST_RULES if pattern.search(item["title"])]
        item["tags"] = tags
        item["is_peer_readthrough"] = _is_peer_readthrough_headline(item["title"], ticker, comp, peers)
        deduped.append(item)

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

    Normative spec: docs/stock-execution-vol-options-spec.md §4.1.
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

    Normative spec: docs/stock-execution-vol-options-spec.md §4.1.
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

    Normative spec: docs/stock-execution-vol-options-spec.md §2.
    """
    cleaned: list[tuple[str, float, float | None, float | None, float | None, int]] = []
    seen: set[str] = set()
    valid_raw = [b for b in bars if isinstance(b, dict) and str(b.get("date") or "").strip()]
    valid_raw.sort(key=lambda b: str(b.get("date") or "")[:10])
    for b in valid_raw:
        d = str(b.get("date") or "")[:10]
        c = _parse_float(b.get("close"))
        if not d or d in seen or c is None or c <= 0:
            continue
        seen.add(d)
        o = _parse_float(b.get("open"))
        h = _parse_float(b.get("high"))
        lo = _parse_float(b.get("low"))
        vol = int(_parse_float(b.get("volume")) or 0)
        cleaned.append((d, c, o, h, lo, vol))

    if len(cleaned) < 2:
        return {}

    closes = [x[1] for x in cleaned]
    log_rets: list[float] = []
    gap_lrs: list[float] = []
    true_ranges: list[float] = []

    for i in range(1, len(cleaned)):
        _, c1, o1, h1, lo1, _ = cleaned[i]
        c0 = cleaned[i - 1][1]
        log_rets.append(math.log(c1 / c0))
        if o1 is not None and o1 > 0:
            gap_lrs.append(math.log(o1 / c0))
        if h1 is not None and lo1 is not None and h1 >= lo1:
            tr = max(h1 - lo1, abs(h1 - c0), abs(lo1 - c0))
            true_ranges.append(tr)

    def _rms_ann(window_lrs: list[float]) -> float | None:
        if not window_lrs:
            return None
        return round(math.sqrt(sum(r * r for r in window_lrs) / len(window_lrs)) * math.sqrt(252.0) * 100.0, 1)

    rv_5d = _rms_ann(log_rets[-5:]) if len(log_rets) >= 5 else None
    rv_10d = _rms_ann(log_rets[-10:]) if len(log_rets) >= 10 else None
    rv_21d = _rms_ann(log_rets[-21:]) if len(log_rets) >= 21 else None
    rv_63d = _rms_ann(log_rets[-63:]) if len(log_rets) >= 63 else None

    gap_vol_ratio: float | None = None
    if len(gap_lrs) >= 21 and rv_21d and rv_21d > 0:
        gap_rv = _rms_ann(gap_lrs[-21:])
        if gap_rv is not None:
            gap_vol_ratio = round(gap_rv / rv_21d, 2)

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
    if len(vols) >= 21 and cleaned[-1][5] > 0:
        avg20 = sum(vols[-21:-1]) / 20.0
        if avg20 > 0:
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
    return analytics


def fetch_tauric_ohlcv(
    ticker: str,
    api_key: str,
    *,
    limit: int = 260,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Fetch 260D split/dividend-adjusted daily OHLCV bars from Tauric API (optional via TAURIC_API_KEY)."""
    if not api_key:
        if feed_states is not None:
            feed_states["tauric_ohlcv"] = make_feed_state(
                "Tauric (`Daily OHLCV 260D`)",
                "unavailable",
                reason="not_configured (TAURIC_API_KEY unset)",
                retryable=False,
            )
        return None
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
    except urllib.error.HTTPError as exc:
        reason, retryable = _parse_tauric_http_error(exc)
        print(f"[warn] Tauric OHLCV unavailable for {ticker}: {reason}", file=sys.stderr)
        if feed_states is not None:
            feed_states["tauric_ohlcv"] = make_feed_state(
                "Tauric (`Daily OHLCV 260D`)",
                "unavailable",
                reason=reason,
                retryable=retryable,
            )
        return None
    except Exception as exc:
        reason, retryable = _classify_fetch_error(exc)
        print(f"[warn] Tauric OHLCV unavailable for {ticker}: {exc}", file=sys.stderr)
        if feed_states is not None:
            feed_states["tauric_ohlcv"] = make_feed_state(
                "Tauric (`Daily OHLCV 260D`)",
                "unavailable",
                reason=reason,
                retryable=retryable,
            )
        return None


def compute_execution_metrics(
    price: float | None,
    pos: dict[str, str],
    options_flow: dict[str, str],
    *,
    tauric_ohlcv: dict[str, Any] | None = None,
    earnings_info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute exact 20/50/200-DMA triggers & cliffs, C2C/Parkinson 1M RV vs 30d IV (VRP),
    1-sigma weekly move, ATR stop framing, target upside & thin-tape liquidity guard.

    Normative spec: docs/stock-execution-vol-options-spec.md §3.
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

    iv_30d = _parse_float(options_flow.get("iv_30d", ""))
    if iv_30d is not None:
        out["iv_30d"] = iv_30d
    if iv_30d is not None and out.get("rv_1m") is not None:
        vrp = round(iv_30d - out["rv_1m"], 1)
        out["vrp"] = vrp
        out["iv_read"] = (
            "Options cheap vs RV"
            if vrp <= -5.0
            else ("Options rich vs RV" if vrp >= 10.0 else "Fairly priced vs RV")
        )

    eff_vol = iv_30d if iv_30d is not None else out.get("rv_1m")
    if eff_vol is not None and eff_vol > 0:
        wk_pct = eff_vol / math.sqrt(52.0)
        out["wk_move_pct"] = round(wk_pct, 1)
        out["wk_move_usd"] = round(px * (wk_pct / 100.0), 2)
        out["wk_move_basis"] = "IV" if iv_30d is not None else "RV"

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
    if rel_vol is not None:
        out["rel_vol"] = rel_vol
        out["thin_tape"] = rel_vol < 0.65
    else:
        out["thin_tape"] = False
    return out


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

    Normative spec: docs/stock-fundamentals-peers-spec.md §2.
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
    tbls = re.findall(r"<table[^>]*class=[\"'][^\"']*snapshot-table2[^\"']*[\"'][^>]*>.*?</table>", html, re.S | re.I)
    scope = "\n".join(tbls) if tbls else html
    tds = re.findall(r"<td[^>]*>(.*?)</td>", scope, re.S)
    clean = [html_lib.unescape(re.sub(r"<[^>]+>", "", t)).strip() for t in tds]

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

    Normative spec: docs/stock-fundamentals-peers-spec.md §3.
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
    wanted = {t.upper() for t in tickers}
    out: dict[str, dict[str, str]] = {}
    for chunk in html.split('role="row"')[1:]:
        cells = re.findall(r'data-column-id="([^"]+)"[^>]*>(.*?)</div>', chunk, re.S)
        if not cells:
            continue
        raw_map = dict(cells)
        spans = re.findall(r"<span>([A-Z0-9.\-]+)</span>", raw_map.get("ticker", ""))
        tk = next((s for s in reversed(spans) if s in wanted), None)
        if not tk:
            plain = re.sub(r"<[^>]+>", "", raw_map.get("ticker", "")).strip().upper()
            for cand in wanted:
                if plain == cand or (len(plain) == len(cand) + 1 and plain.endswith(cand)):
                    tk = cand
                    break
        if not tk:
            continue
        cleaned = {
            cid: html_lib.unescape(re.sub(r"<[^>]+>", "", val)).strip()
            for cid, val in cells
        }
        cleaned = {k: v for k, v in cleaned.items() if v and v != "-"}
        cleaned["ticker"] = tk
        out[tk] = cleaned
    return out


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
) -> list[dict[str, Any]]:
    """Fetch homogeneous stock peer comps via Finviz batch screener (1 call primary, quote.ashx fallback)."""
    if not peers:
        return []
    tickers = [p[0].upper() for p in peers]
    merged: dict[str, dict[str, str]] = {}
    try:
        merged = _fetch_finviz_screener_view("152", tickers, FINVIZ_STOCK_PEER_COLUMNS)
    except Exception as exc:
        print(f"[warn] Finviz custom peer batch failed: {exc}", file=sys.stderr)

    # Check if critical peer columns are missing and supplement via legacy views if needed
    need_legacy = len(merged) < max(1, len(tickers) // 2) or not any(
        r.get("perf1w") and (r.get("shortInterestShare") or r.get("shortFloat")) for r in merged.values()
    )
    if need_legacy:
        for view in FINVIZ_LEGACY_STOCK_VIEWS:
            time.sleep(0.4)
            try:
                for tk, rec in _fetch_finviz_screener_view(view, tickers).items():
                    merged.setdefault(tk, {}).update(rec)
            except Exception as exc:
                print(f"[warn] Finviz legacy peer batch v={view} failed: {exc}", file=sys.stderr)

    rows: list[dict[str, Any]] = []
    for peer_ticker, peer_name in peers:
        rec = merged.get(peer_ticker.upper())
        pos = _normalize_screener_row_to_pos(rec) if rec else {}
        if not pos:
            # Final fallback to quote.ashx with safe >=0.55s pacing
            time.sleep(0.55)
            pos = fetch_finviz_positioning(peer_ticker)
        if pos:
            rows.append({"ticker": peer_ticker, "name": peer_name, "pos": pos})
    return rows


def fetch_benchmark_etfs(
    etf_tickers: tuple[str, ...] | list[str],
) -> dict[str, dict[str, str]]:
    """Fetch homogeneous ETF benchmark returns via Finviz screener (strictly separate from stocks)."""
    tickers = [t.strip().upper() for t in etf_tickers if str(t).strip()]
    if not tickers:
        return {}
    merged: dict[str, dict[str, str]] = {}
    for idx, view in enumerate(FINVIZ_ETF_VIEWS):
        if idx > 0:
            time.sleep(0.45)
        try:
            for tk, rec in _fetch_finviz_screener_view(view, tickers).items():
                merged.setdefault(tk, {}).update(rec)
        except Exception as exc:
            print(f"[warn] Finviz ETF benchmark batch v={view} failed: {exc}", file=sys.stderr)
    return {tk: _normalize_screener_row_to_pos(rec) for tk, rec in merged.items() if rec}


def fetch_peer_comps(
    ticker: str,
    *,
    profile: dict[str, Any] | None = None,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Fetch institutional relative-value peer comps via anti-429 Finviz batch screener."""
    peers = PEER_GROUPS.get(ticker.upper(), [])
    rows = fetch_finviz_batch_peers(peers) if peers else []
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
    if not vals:
        return None
    s = sorted(vals)
    n = len(s)
    mid = n // 2
    return s[mid] if (n % 2 == 1) else (s[mid - 1] + s[mid]) / 2.0


def _peer_ev_sales_val(pos: dict[str, str]) -> float | None:
    if pos.get("EV/Sales"):
        return _parse_float(pos["EV/Sales"])
    evs_str = compute_ev_sales(pos)
    if evs_str:
        return _parse_float(evs_str.rstrip("x"))
    if pos.get("P/S"):
        return _parse_float(pos["P/S"])
    return None


def compute_relative_value(
    ticker: str,
    spot_px: float | None,
    positioning: dict[str, str],
    peer_comps: list[dict[str, Any]] | None,
    benchmark_etfs: dict[str, dict[str, str]] | None = None,
    profile: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute peer medians, subject-vs-peer multiple spreads, and excess alpha vs ETF benchmarks.

    Normative spec: docs/stock-fundamentals-peers-spec.md §5.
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
        med["ev_sales"] = _median(_collect(_peer_ev_sales_val))
        med["fwd_pe"] = _median(_collect(lambda d: _parse_float(d.get("Forward P/E", ""))))
        med["pb"] = _median(_collect(lambda d: _parse_float(d.get("P/B", ""))))
        med["sales_qoq"] = _median(_collect(lambda d: _parse_float(d.get("Sales Q/Q", ""))))
        med["gm"] = _median(_collect(lambda d: _parse_float(d.get("Gross Margin", ""))))
        med["debt_eq"] = _median(_collect(lambda d: _parse_float(d.get("Debt/Eq", ""))))
        med["short_float"] = _median(_collect(lambda d: _parse_float(d.get("Short Float", ""))))

    subj_evs = _peer_ev_sales_val(positioning)
    evs_prem_pct: float | None = None
    if subj_evs is not None and med.get("ev_sales") and med["ev_sales"] > 0:
        evs_prem_pct = round(((subj_evs / med["ev_sales"]) - 1.0) * 100.0, 1)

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
        "evs_prem_pct": evs_prem_pct,
        "pb_prem_pct": pb_prem_pct,
        "benchmark_alpha": bench_alpha,
    }


def reconcile_analyst_consensus(
    spot_px: float | None,
    positioning: dict[str, str],
    sentiment: dict[str, Any],
    tauric_analyst: dict[str, Any] | None,
    prior_snapshot: dict[str, dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Reconcile Tauric vs Finnhub/Finviz targets, flag >=15% cross-source divergence & compute WoW drift.

    Normative spec: docs/stock-fundamentals-peers-spec.md §6.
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
    ref_row = (prior_snapshot or {}).get("wow") or (prior_snapshot or {}).get("prev") or {}
    ref_label = "WoW" if (prior_snapshot or {}).get("wow") else "vs prev"
    tgt_delta_usd: float | None = None
    tgt_delta_pct: float | None = None
    si_delta_pts: float | None = None
    if ref_row:
        prev_tgt = _parse_float(ref_row.get("target_mean", ""))
        if primary_tgt is not None and prev_tgt is not None and prev_tgt > 0:
            diff = round(primary_tgt - prev_tgt, 2)
            if abs(diff) >= 0.01:
                tgt_delta_usd = diff
                tgt_delta_pct = round((diff / prev_tgt) * 100.0, 1)
        cur_si = _parse_float(positioning.get("Short Float", ""))
        prev_si = _parse_float(ref_row.get("short_float_pct", ""))
        if cur_si is not None and prev_si is not None:
            si_diff = round(cur_si - prev_si, 2)
            if abs(si_diff) >= 0.05:
                si_delta_pts = si_diff

    return {
        "primary_target": primary_tgt,
        "finviz_target": fv_tgt,
        "divergence_pct": divergence_pct,
        "has_divergence": has_divergence,
        "ref_label": ref_label,
        "tgt_delta_usd": tgt_delta_usd,
        "tgt_delta_pct": tgt_delta_pct,
        "si_delta_pts": si_delta_pts,
    }


def _csv_row_age_days(date_str: str, ref_date: dt.date | None) -> int | None:
    """Return calendar-day age of an ISO date string relative to ref_date (clamped >= 0 for HKT/UTC offset)."""
    if not date_str or ref_date is None:
        return None
    try:
        row_d = dt.date.fromisoformat(date_str.strip()[:10])
    except ValueError:
        return None
    delta = (ref_date - row_d).days
    return max(0, delta)


def _load_csv_snapshot(
    csv_path: Path,
    *,
    ref_date: dt.date | None = None,
    max_age_days: int = CROSS_CONTEXT_MAX_AGE_DAYS,
    fallback_cols: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Load the latest date-coherent row from a repo history CSV with staleness guard.

    Spec: docs/stock-cross-monitor-spec.md.
    Never stitches columns across different dates silently: sparse fallback columns (when declared)
    carry their true effective date in `_meta["col_dates"][col]` and are omitted if older than `max_age_days`.
    When the latest row itself is older than `max_age_days`, returns only `_meta` with `stale=True`.
    """
    if not csv_path.exists():
        return {"_meta": {"date": "", "age_days": None, "stale": False, "missing": True, "col_dates": {}}}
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
        return {"_meta": {"date": "", "age_days": None, "stale": False, "error": str(exc), "col_dates": {}}}

    if not dated_rows:
        return {"_meta": {"date": "", "age_days": None, "stale": False, "missing": True, "col_dates": {}}}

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
            }
        }

    out: dict[str, Any] = dict(latest_row)
    col_dates: dict[str, str] = {k: latest_str for k in latest_row if k != "date"}

    # Optional explicit sparse-column lookback within TTL, tagged with its TRUE row date
    if fallback_cols:
        for col in fallback_cols:
            if out.get(col):
                continue
            for prev_d, prev_str, prev_row in reversed(dated_rows[:-1]):
                val = prev_row.get(col)
                if not val:
                    continue
                prev_age = _csv_row_age_days(prev_str, ref_date)
                if prev_age is not None and prev_age > max_age_days:
                    break
                out[col] = val
                col_dates[col] = prev_str
                break

    out["_meta"] = {
        "date": latest_str,
        "age_days": age,
        "stale": False,
        "missing": False,
        "col_dates": col_dates,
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
    """Load relevant macro/sector CSV context with row coherence, <=7d staleness TTL & v4 column mapping.

    Normative spec: docs/stock-cross-monitor-spec.md.
    """
    root = repo_root or Path(__file__).resolve().parent.parent
    eff_profile = profile or resolve_ticker_profile(ticker)
    links = eff_profile.get("macro_links") or ("fedwatch", "positioning")
    csv_map: dict[str, tuple[str, tuple[str, ...]]] = {
        "gpu": ("gpu-rent-history.csv", ()),
        "credit": ("ai-credit-history.csv", ("crwv_bond_5y_bp", "hyperscaler_bond_5y_bp")),
        "fedwatch": ("fedwatch-history.csv", ()),
        "positioning": ("positioning-history.csv", ()),
    }

    ctx: dict[str, Any] = {"_profile": eff_profile}
    fresh_names: list[str] = []
    stale_names: list[str] = []
    missing_names: list[str] = []
    latest_dates: list[str] = []

    for link in links:
        if link not in csv_map:
            continue
        fname, fb_cols = csv_map[link]
        snap = _load_csv_snapshot(
            root / "data" / fname,
            ref_date=ref_date,
            max_age_days=max_age_days,
            fallback_cols=fb_cols,
        )
        meta = snap.get("_meta") or {}
        if link == "positioning" and not meta.get("stale") and not meta.get("missing"):
            # Canonical v4 positioning CTA score prefers notional-weighted cta_weighted_score
            eff_cta = snap.get("cta_weighted_score") or snap.get("cta_score") or ""
            if eff_cta:
                snap["cta_score_effective"] = eff_cta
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
                detail=f"{len(fresh_names)}/{len(links)} fresh",
            )
        else:
            feed_states["cross_monitor_csvs"] = make_feed_state(
                "Local Repo CSVs (`Macro Read-Across`)",
                "ok",
                as_of=as_of or "live",
                detail=f"{len(fresh_names)}/{len(links)} fresh ({', '.join(fresh_names)})",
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
) -> dict[str, Any]:
    """Pure zero-I/O 8-signal setup classification, bounded PM Sizing Directive & prioritized Desk Alerts.

    Normative spec: docs/stock-scorecard-spec.md.
    """
    ctx = cross_context or {}
    eff_profile = profile or ctx.get("_profile") or resolve_ticker_profile(ticker)
    em = exec_m if exec_m is not None else {}
    ea = earnings_info if earnings_info is not None else {}
    ins = insider_signals if insider_signals is not None else extract_insider_signals(filings, now_date)

    sma50 = em.get("dist_dma50_pct") if em.get("dist_dma50_pct") is not None else _parse_float(positioning.get("SMA50", ""))
    sma200 = em.get("dist_dma200_pct") if em.get("dist_dma200_pct") is not None else _parse_float(positioning.get("SMA200", ""))
    si = _parse_float(positioning.get("Short Float", ""))
    iv30 = em.get("iv_30d") if em.get("iv_30d") is not None else _parse_float(options_flow.get("iv_30d", ""))
    vrp = em.get("vrp")
    rel_vol = em.get("rel_vol") if em.get("rel_vol") is not None else _parse_float(positioning.get("Rel Volume", ""))
    thin_tape = bool(em.get("thin_tape")) if "thin_tape" in em else (rel_vol is not None and rel_vol < 0.65)

    score = 0
    risk_flags: list[str] = []
    info_notes: list[str] = []
    cap_quarter = False
    cap_half = False

    # Signal 1: Trend regime (+2 / +1 / -1 / -2 / 0)
    if sma50 is not None and sma200 is not None:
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

    # Signal 2: Volatility & VRP
    if iv30 is not None and iv30 >= 100.0:
        score -= 2
        cap_half = True
        risk_flags.append(f"**EXTREME VOL (`30d IV {iv30:.0f}%`) — size half-weight**")
    if vrp is not None:
        if vrp <= -5.0:
            score += 1
        elif vrp >= 15.0:
            score -= 1

    # Signal 3: Binary earnings event (0 <= delta <= 14d)
    if ea.get("upcoming_binary"):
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
    if si is not None and si >= 30.0:
        score -= 2
        risk_flags.append(f"**EXTREME SHORT CROWDING ({si:.1f}% SI)** — high squeeze/gap risk")
    elif si is not None and si >= 18.0:
        score -= 1
        risk_flags.append(f"**HEAVY SHORT INTEREST ({si:.1f}% SI)** — elevated battleground tape")

    # Signal 5: SEC insider activity & tiered dilution (INV-SC-1: routine S-8 never penalized)
    if ins.get("cluster_discretionary"):
        score -= 2
        n_sales = ins.get("sale_filings_count", 0)
        n_disc = len(ins.get("discretionary_sellers") or [])
        usd_s = f", ~{_fmt_usd_short(ins['total_sale_usd'])}" if (ins.get("total_sale_usd") or 0) > 0 else ""
        risk_flags.append(f"**CLUSTER INSIDER SELLING ({n_sales} Form 4 sales, {n_disc} discretionary{usd_s} in 14d)**")
    elif ins.get("cluster_10b5_1_only"):
        n_sales = ins.get("sale_filings_count", 0)
        info_notes.append(f"10b5-1 scheduled insider selling ({n_sales} Form 4s in 14d)")

    mat_dil = ins.get("material_dilution_forms") or []
    if mat_dil:
        score -= 2
        cap_half = True
        risk_flags.append(f"**MATERIAL DILUTION / OFFERING (`{', '.join(mat_dil)}` in 30d)**")
    if ins.get("buy_insiders"):
        score += 1
        info_notes.append(f"Insider open-market buying ({len(ins['buy_insiders'])} buyer(s) in 14d)")

    # Signal 6: Execution trigger cliffs & thin-tape liquidity guard
    if em.get("cliff_breach"):
        score -= 1
        risk_flags.append(f"**TRIGGER CLIFF BREACH ({', '.join(em['cliff_breach'])})**")
    elif em.get("cliff_support"):
        info_notes.append(f"SUPPORT CLIFF WATCH ({', '.join(em['cliff_support'])})")
    if thin_tape:
        score -= 1
        rv_s = f"{rel_vol:.2f}x" if rel_vol is not None else "<0.65x"
        risk_flags.append(f"**THIN TAPE (`Rel Vol {rv_s}`) — avoid chasing illiquid moves**")

    # Signal 7: Rates & sector credit cross-winds (fresh <=7d CSVs only)
    fw = ctx.get("fedwatch") or {}
    if not (fw.get("_meta") or {}).get("stale"):
        us10y = _parse_float(fw.get("us10y", ""))
        real10 = _parse_float(fw.get("real_10y", ""))
        rate_sens = eff_profile.get("rate_sensitivity", "real_10y")
        if rate_sens == "nominal_10y_mortgage" and us10y is not None and us10y >= 4.75:
            score -= 2
            risk_flags.append(f"**REFI FREEZE HEADWIND (`10Y UST {us10y:.2f}%`)**")
        elif rate_sens == "real_10y" and real10 is not None and real10 >= 2.50:
            score -= 1
            risk_flags.append(f"**REAL-RATE HEADWIND (`10Y Real {real10:.2f}%`)**")

    credit = ctx.get("credit") or {}
    if not (credit.get("_meta") or {}).get("stale") and eff_profile.get("credit_exposure") == "neocloud_crwv":
        crwv_cds = _parse_float(credit.get("crwv_5y_bp", ""))
        if crwv_cds is not None and crwv_cds >= 1300.0:
            score -= 2
            risk_flags.append(f"**NEOCLOUD CREDIT ACUTE STRESS (`CRWV CDS {crwv_cds:,.0f} bp`)**")
        elif crwv_cds is not None and crwv_cds >= 1000.0:
            score -= 1
            risk_flags.append(f"**NEOCLOUD CREDIT OVERHANG (`CRWV CDS {crwv_cds:,.0f} bp`)**")

    # Signal 8: Systematic macro positioning gate (fresh <=7d CSV only)
    pos_m = ctx.get("positioning") or {}
    if not (pos_m.get("_meta") or {}).get("stale"):
        pm_reg = pos_m.get("regime") or ""
        pm_sc = _parse_float(pos_m.get("pm_score", ""))
        pm_suffix = f" · PM {int(pm_sc)}" if pm_sc is not None else ""
        if pm_reg == "MECHANICAL FLUSH":
            score -= 2
            cap_quarter = True
            risk_flags.append(f"**MACRO FLOWS: `MECHANICAL FLUSH`{pm_suffix}**")
        elif pm_reg in ("FRAGILE / TRIGGER CLIFF", "CROWDED / AIR-POCKET"):
            score -= 1
            risk_flags.append(f"**MACRO FLOWS: `{pm_reg}`{pm_suffix}**")
        elif pm_reg == "ASYMMETRIC LONG":
            score += 1
        if pm_sc is not None and pm_sc <= -8.0:
            score -= 1

    score = max(-12, min(5, score))

    # 5 Canonical PM Sizing Directive bands (with hard caps)
    if score <= -7:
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
    if not desk_alerts:
        desk_alerts = ["No acute filing, short-crowding, liquidity, or macro-veto flags triggered"]

    return {
        "setup_trend": trend,
        "sizing_directive": directive,
        "sizing_score": score,
        "risk_flags": risk_flags,
        "info_notes": info_notes,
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


def parse_tauric_options_positioning(
    symbol: str,
    total_payload: Any,
    expiry_payload: Any,
    strike_payload: Any,
) -> dict[str, Any]:
    """Parse Tauric options breakdown into Call/Put OI Walls, Max Pain & nearest-expiry share.

    Normative spec: docs/stock-execution-vol-options-spec.md §5.2.
    """
    if not isinstance(expiry_payload, dict) or not isinstance(strike_payload, dict):
        raise ValueError(f"Tauric options payload malformed for {symbol}")
    underlying = expiry_payload.get("underlying") if isinstance(expiry_payload.get("underlying"), dict) else {}
    spot = _parse_float(underlying.get("close"))
    if spot is None or spot <= 0:
        raise ValueError(f"Tauric options payload missing positive spot close for {symbol}")
    session_date = _clean_text(expiry_payload.get("session_date") or strike_payload.get("session_date"))

    tot_vol = tot_call_oi = tot_put_oi = 0
    if isinstance(total_payload, dict) and isinstance(total_payload.get("data"), list) and total_payload["data"]:
        trow = total_payload["data"][0]
        if isinstance(trow, dict):
            vobj = trow.get("volume") if isinstance(trow.get("volume"), dict) else {}
            oobj = trow.get("open_interest") if isinstance(trow.get("open_interest"), dict) else {}
            tot_vol = int(_parse_float(vobj.get("call")) or 0) + int(_parse_float(vobj.get("put")) or 0)
            tot_call_oi = int(_parse_float(oobj.get("call")) or 0)
            tot_put_oi = int(_parse_float(oobj.get("put")) or 0)

    exp_rows = [r for r in (expiry_payload.get("data") or []) if isinstance(r, dict) and r.get("expiry")]
    exp_rows.sort(key=lambda r: str(r.get("expiry") or ""))
    nearest = exp_rows[0] if exp_rows else {}
    near_exp = _clean_text(nearest.get("expiry"))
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

    pc_oi_ratio = round(tot_put_oi / tot_call_oi, 2) if tot_call_oi > 0 else None
    return {
        "symbol": symbol.upper(),
        "session_date": session_date,
        "spot": spot,
        "total_vol": tot_vol,
        "total_oi": tot_call_oi + tot_put_oi,
        "pc_oi_ratio": pc_oi_ratio,
        "nearest_expiry": near_exp,
        "nearest_vol_share_pct": near_share_pct,
        "max_pain": max_pain,
        "max_pain_dist_pct": max_pain_dist_pct,
        "call_wall": call_wall,
        "call_wall_oi": call_wall_oi,
        "put_wall": put_wall,
        "put_wall_oi": put_wall_oi,
    }


def fetch_tauric_options(
    ticker: str,
    api_key: str,
    *,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Fetch unsigned options OI walls, Max Pain & nearest-expiry share from Tauric API (optional)."""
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
        tot_p = json.loads(tauric_http_get(f"/v1/securities/{sym}/options/breakdown", api_key).decode("utf-8"))
        exp_p = json.loads(tauric_http_get(f"/v1/securities/{sym}/options/breakdown?by=expiry&limit=10", api_key).decode("utf-8"))
        stk_p = json.loads(
            tauric_http_get(f"/v1/securities/{sym}/options/breakdown?by=strike&sort=open_interest&limit=30", api_key).decode("utf-8")
        )
        res = parse_tauric_options_positioning(ticker, tot_p, exp_p, stk_p)
        if feed_states is not None:
            bits = []
            if res.get("call_wall") is not None:
                bits.append(f"CW ${res['call_wall']:g}")
            if res.get("put_wall") is not None:
                bits.append(f"PW ${res['put_wall']:g}")
            if res.get("max_pain") is not None:
                bits.append(f"MP ${res['max_pain']:g}")
            feed_states["tauric_options"] = make_feed_state(
                "Tauric (`Options Breakdown & Walls`)",
                "ok",
                as_of=res.get("session_date") or "live",
                detail=" · ".join(bits) if bits else f"expiry {res.get('nearest_expiry', '')}",
            )
        return res
    except urllib.error.HTTPError as exc:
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
    return re.sub(r"\s+", " ", val).strip()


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


def _parse_tauric_http_error(exc: urllib.error.HTTPError) -> tuple[str, bool]:
    """Parse Tauric JSON error envelope ({error: {code, retry}}) into (reason, retryable)."""
    try:
        raw = exc.read().decode("utf-8", errors="replace")
        body = json.loads(raw)
        err = body.get("error") if isinstance(body, dict) else None
        if isinstance(err, dict):
            code = _clean_text(err.get("code"))
            retry = _clean_text(err.get("retry")).lower()
            if code:
                if retry == "never":
                    return (code, False)
                if retry in ("later", "soon", "immediate", "always"):
                    return (f"{code} (HTTP {exc.code})", True)
                return (f"{code} (HTTP {exc.code})", exc.code in (429, 500, 502, 503, 504))
    except Exception:
        pass
    return _classify_fetch_error(exc)


def tauric_http_get(path: str, api_key: str, timeout: int = 18) -> bytes:
    """Fetch JSON bytes from api.tauric.ai using Bearer auth with a strict byte bound."""
    url = f"{TAURIC_BASE_URL}{path}"
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {api_key}",
            "User-Agent": "DailyMarketMonitors/1.0",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read(TAURIC_MAX_BYTES + 1)
        if len(raw) > TAURIC_MAX_BYTES:
            raise ValueError(f"Tauric response exceeded {TAURIC_MAX_BYTES} bytes")
        return raw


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
    except urllib.error.HTTPError as exc:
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
    except urllib.error.HTTPError as exc:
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
    except urllib.error.HTTPError as exc:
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
    except urllib.error.HTTPError as exc:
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
    except urllib.error.HTTPError as exc:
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


def _format_feed_status_badge(status: str) -> str:
    if status == "ok":
        return "`OK`"
    if status == "degraded":
        return "`DEGRADED`"
    return "`UNAVAILABLE`"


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

    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with csv_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=STOCK_HISTORY_COLUMNS)
        writer.writeheader()
        for key in sorted(existing.keys()):
            writer.writerow(existing[key])


def load_prior_stock_snapshot(
    csv_path: Path,
    ticker: str,
    current_date: str,
) -> dict[str, dict[str, str]]:
    """Load latest prior (< current_date) and ~1W prior (>=5d before current_date) snapshots for ticker."""
    out: dict[str, dict[str, str]] = {}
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
    wow_cands = [r for d_obj, r in rows if (cur_d - d_obj).days >= 5]
    if wow_cands:
        out["wow"] = wow_cands[-1]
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
) -> dict[str, Any]:
    """Build a normalized STOCK_HISTORY_COLUMNS dict for daily snapshot persistence."""
    spot_px = exec_m.get("price") or (quote.get("price") if quote else None) or _parse_float(positioning.get("Price", ""))
    chg_pct = quote.get("change_pct") if (quote and quote.get("change_pct") is not None) else _parse_float(positioning.get("Change", ""))
    mkt_cap = _parse_human_number(positioning.get("Market Cap"))
    ev_val = _parse_human_number(positioning.get("Enterprise Value"))
    sales = _parse_human_number(positioning.get("Sales"))
    ev_sales = round(ev_val / sales, 2) if (ev_val and sales and sales > 0) else None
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
    return {
        "date": market_date.isoformat(),
        "ticker": ticker.upper(),
        "price": round(spot_px, 2) if spot_px is not None else "",
        "change_pct": round(chg_pct, 2) if chg_pct is not None else "",
        "mkt_cap_bn": round(mkt_cap / 1e9, 3) if mkt_cap is not None else "",
        "ev_bn": round(ev_val / 1e9, 3) if ev_val is not None else "",
        "ev_sales": ev_sales if ev_sales is not None else "",
        "fwd_pe": _parse_float(positioning.get("Forward P/E", "")),
        "pb": _parse_float(positioning.get("P/B", "")),
        "sales_qoq_pct": _parse_float(positioning.get("Sales Q/Q", "")),
        "gross_margin_pct": _parse_float(positioning.get("Gross Margin", "")),
        "short_float_pct": _parse_float(positioning.get("Short Float", "")),
        "short_ratio": _parse_float(positioning.get("Short Ratio", "")),
        "rel_vol": _parse_float(positioning.get("Rel Volume", "")),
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
    sentiment: dict[str, Any] | None = None,
    peer_comps: list[dict[str, Any]] | None = None,
    cross_context: dict[str, Any] | None = None,
    config: StockConfig | None = None,
) -> dict[str, dict[str, Any]]:
    """Merge explicit feed provenance records with baseline derived states for all 15 stock feeds."""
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
    states["tauric_ohlcv"] = make_feed_state(
        "Tauric (`Daily OHLCV 260D`)",
        "ok" if tauric_ohlcv else "unavailable",
        as_of=(tauric_ohlcv.get("as_of") or "live") if tauric_ohlcv else "",
        reason="" if tauric_ohlcv else ("not_configured (TAURIC_API_KEY unset)" if not t_key else "unavailable"),
        retryable=bool(t_key) and not bool(tauric_ohlcv),
        detail=f"{tauric_ohlcv.get('bars', 0)} bars" if tauric_ohlcv else "",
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
        if isinstance(ctx.get(k), dict) and any(f for f in ctx[k] if f != "_meta")
    ]
    ctx_dates = [
        str((ctx[k].get("_meta") or {}).get("date") or ctx[k].get("date") or "")
        for k in ctx_fresh
    ]
    states["cross_monitor_csvs"] = make_feed_state(
        "Local Repo CSVs (`Macro Read-Across`)",
        "ok" if ctx_fresh else "unavailable",
        as_of=max((d for d in ctx_dates if d), default=""),
        reason="" if ctx_fresh else "no_fresh_macro_csvs",
        retryable=False,
        detail=f"{len(ctx_fresh)} fresh ({', '.join(ctx_fresh)})" if ctx_fresh else "",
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
    prior_snapshot: dict[str, dict[str, str]] | None = None,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> str:
    cfg = config or _default_config()
    ticker = cfg.ticker
    sec_cik = cfg.sec_cik
    lookback_hours = cfg.lookback_hours
    profile = (cross_context or {}).get("_profile") or cfg.resolved_profile()

    hkt = dt.timezone(dt.timedelta(hours=8))
    now_hkt = now_utc.astimezone(hkt)
    mkt_date = us_market_date(now_utc)
    cutoff = now_utc - dt.timedelta(hours=lookback_hours)

    recent = [n for n in news_items if n["published"] and n["published"] >= cutoff]
    showing_fallback = False
    if not recent and news_items:
        recent = news_items[:6]
        showing_fallback = True

    headline_sent = compute_headline_sentiment(recent)
    opt_flow = annotate_options_flow(options_flow, ref_date=mkt_date) if options_flow else {}
    earnings_info = resolve_earnings_event(tauric_calendar, positioning, mkt_date)
    spot_px = quote["price"] if (quote and quote.get("price")) else _parse_float(positioning.get("Price", ""))
    if spot_px is None and isinstance(tauric_ohlcv, dict):
        spot_px = tauric_ohlcv.get("close")
    exec_m = compute_execution_metrics(
        spot_px,
        positioning,
        opt_flow,
        tauric_ohlcv=tauric_ohlcv,
        earnings_info=earnings_info,
    )
    insider_signals = extract_insider_signals(filings, mkt_date)
    fund_health = compute_fundamental_health(spot_px, positioning, profile)
    rel_val = compute_relative_value(ticker, spot_px, positioning, peer_comps, benchmark_etfs, profile)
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
    )

    lines: list[str] = [
        f"## {ticker} Daily Briefing — {now_hkt.strftime('%Y-%m-%d %H:%M HKT')}",
        "",
        f"**Setup Trend: `{scorecard['setup_trend']}`**",
        f"**PM Sizing Directive: `{scorecard['sizing_directive']}`** (Score **{scorecard['sizing_score']:+d}**, range -12..+5)",
        f"> **Desk Alerts:** {' · '.join(scorecard['desk_alerts'])}",
        "",
    ]

    # 1. Price, Valuation, Growth, Positioning, Options Flow & Sentiment
    lines.append("### Price, Valuation, Positioning & Sentiment")
    table_rows: list[tuple[str, str]] = []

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
    ev_sales = compute_ev_sales(positioning)
    if ev_sales:
        val_parts.append(f"EV/Sales **{ev_sales}**")
    if positioning.get("Forward P/E"):
        val_parts.append(f"Fwd P/E **{positioning['Forward P/E']}x**")
    if positioning.get("P/FCF"):
        val_parts.append(f"P/FCF {positioning['P/FCF']}x")
    if positioning.get("P/S"):
        val_parts.append(f"P/S {positioning['P/S']}x")
    if positioning.get("P/B"):
        val_parts.append(f"P/B {positioning['P/B']}x")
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
        table_rows.append(("Options OI & IV", " · ".join(oi_parts)))

    if positioning.get("RSI (14)") or positioning.get("Rel Volume") or exec_m.get("rel_vol") is not None:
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
            tape_parts.append(rv)
        if positioning.get("Beta"):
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

    analyst = sentiment.get("analyst")
    if tauric_analyst:
        a_parts: list[str] = []
        sb = tauric_analyst["strong_buy"]
        b = tauric_analyst["buy"]
        h = tauric_analyst["hold"]
        s = tauric_analyst["sell"]
        ss = tauric_analyst["strong_sell"]
        buys = sb + b
        sells = s + ss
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
            t_up = (
                f" (**{((t_mean / spot_px) - 1.0) * 100.0:+.1f}%**)"
                if (spot_px and spot_px > 0)
                else ""
            )
            disp_bits: list[str] = []
            if tauric_analyst.get("target_median") is not None:
                disp_bits.append(f"Med ${tauric_analyst['target_median']:.2f}")
            if (
                tauric_analyst.get("target_low") is not None
                and tauric_analyst.get("target_high") is not None
            ):
                disp_bits.append(
                    f"Range ${tauric_analyst['target_low']:.2f}–${tauric_analyst['target_high']:.2f}"
                )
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

        f_eps = tauric_analyst.get("forward_eps")
        t_eps = tauric_analyst.get("trailing_eps")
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
        table_rows.append(("Analyst Consensus", a_str))
    elif positioning.get("Target Price"):
        t_str = f"Mean Target **${positioning['Target Price']}**{upside_s}"
        if tgt_drift_s:
            t_str += f" · {tgt_drift_s}"
        table_rows.append(("Analyst Target", t_str))

    insider = sentiment.get("insider")
    if insider:
        is_stale = bool(insider.get("stale"))
        if not is_stale and insider.get("period"):
            is_stale, _ = check_mspr_staleness(insider["period"], mkt_date)
        stale_tag = " _(stale >60d)_" if is_stale else ""
        caveat = " _(incl. gifts/exchanges/10b5-1)_" if abs(int(insider.get("change") or 0)) >= 1_000_000 else ""
        table_rows.append(
            (
                "Insider Sentiment",
                f"MSPR **{insider['mspr']:+.1f}** · Net {insider['change']:+,} shares ({insider['period']}){stale_tag}{caveat}",
            )
        )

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

    # 1B. Institutional Peer Relative Value & Cross-Monitor Macro Read-Across
    ctx = cross_context or {}

    def _snap_has_data(snap: Any) -> bool:
        return isinstance(snap, dict) and any(k != "_meta" and bool(v) for k, v in snap.items())

    def _snap_is_stale(snap: Any) -> bool:
        return isinstance(snap, dict) and bool((snap.get("_meta") or {}).get("stale"))

    has_macro = any(
        _snap_has_data(ctx.get(k)) or _snap_is_stale(ctx.get(k))
        for k in ("gpu", "credit", "fedwatch", "positioning")
    )
    if peer_comps or has_macro or rel_val.get("benchmark_alpha"):
        lines.append("### Institutional Relative Value & Macro Read-Across")
        if peer_comps:
            lines.append("| Ticker | Price | 1W / 1M / YTD | Mkt Cap | EV/Sales | Fwd P/E | P/B | Sales Q/Q | GM | Debt/Eq | Short Flt |")
            lines.append("| :--- | ---: | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")

            def _peer_row(sym: str, pos: dict[str, str], bold: bool = False) -> str:
                px = f"${pos['Price']}" if pos.get("Price") else "—"
                perf = " / ".join(pos.get(k, "—") for k in ("Perf Week", "Perf Month", "Perf YTD"))
                mc = f"${pos['Market Cap']}" if pos.get("Market Cap") else "—"
                if pos.get("EV/Sales"):
                    evs_raw = pos["EV/Sales"].strip()
                    evs = evs_raw if evs_raw.endswith("x") else f"{evs_raw}x"
                else:
                    evs = compute_ev_sales(pos) or (f"{pos['P/S']}x" if pos.get("P/S") else "—")
                fpe = f"{pos['Forward P/E']}x" if pos.get("Forward P/E") else "—"
                pb = f"{pos['P/B']}x" if pos.get("P/B") else "—"
                sqq = pos.get("Sales Q/Q", "—")
                gm = pos.get("Gross Margin", "—")
                de = pos.get("Debt/Eq", "—")
                sf = pos.get("Short Float", "—")
                tag = f"**{sym}**" if bold else sym
                return f"| {tag} | {px} | {perf} | {mc} | {evs} | {fpe} | {pb} | {sqq} | {gm} | {de} | {sf} |"

            subj_pos = dict(positioning)
            if spot_px is not None:
                subj_pos["Price"] = f"{spot_px:.2f}"
            lines.append(_peer_row(ticker, subj_pos, bold=True))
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
                rv_bits.append(f"EV/Sales **{rel_val['evs_prem_pct']:+.1f}%** vs peer median")
            if rel_val.get("pb_prem_pct") is not None:
                rv_bits.append(f"P/B **{rel_val['pb_prem_pct']:+.1f}%** vs peer median")
            if rv_bits:
                lines.append(f"- **Relative Valuation vs Peers:** " + " · ".join(rv_bits))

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
            for label, n_col, s_col, c_col in (
                ("B300", "nebius_b300", "settle_b300", "coreweave_b300"),
                ("B200", "nebius_b200", "settle_b200", "coreweave_b200"),
                ("H200", "nebius_h200", "settle_h200", "coreweave_h200"),
                ("H100", "nebius_h100", "settle_h100", "coreweave_h100"),
            ):
                n_px = _parse_float(gpu.get(n_col, ""))
                s_px = _parse_float(gpu.get(s_col, ""))
                c_px = _parse_float(gpu.get(c_col, ""))
                if n_px is not None:
                    bit = f"**{label}** Nebius **${n_px:.2f}**"
                    if s_px:
                        prem = ((n_px - s_px) / s_px) * 100.0
                        bit += f" vs Settle ${s_px:.2f} ({prem:+.0f}%)"
                    if c_px:
                        bit += f" / CRWV ${c_px:.2f}"
                    gpu_bits.append(bit)
            if gpu_bits:
                lines.append(f"- **GPU Pricing Power ({gpu.get('date', 'latest')}):** " + " · ".join(gpu_bits))

        credit_exp = profile.get("credit_exposure", "none")
        lbl_c = (
            "Neocloud Financing / Credit Overhang"
            if credit_exp == "neocloud_crwv"
            else "AI Data-Center Offtaker Credit"
        )
        if _snap_is_stale(credit):
            cr_meta = credit.get("_meta") or {}
            lines.append(
                f"- **{lbl_c}:** _Stale (>{CROSS_CONTEXT_MAX_AGE_DAYS}d, last {cr_meta.get('date', '?')}) — excluded from active vetoes_"
            )
        elif _snap_has_data(credit):
            cr_bits: list[str] = []
            cr_date = credit.get("date", "latest")
            col_dates = (credit.get("_meta") or {}).get("col_dates") or {}

            def _col_date_tag(col: str) -> str:
                cd = col_dates.get(col)
                return f" [{cd}]" if (cd and cr_date and cd != cr_date) else ""

            crwv_cds = _parse_float(credit.get("crwv_5y_bp", ""))
            crwv_bond = _parse_float(credit.get("crwv_bond_5y_bp", ""))
            orcl_cds = _parse_float(credit.get("orcl_5y_bp", ""))
            hyp_bond = _parse_float(credit.get("hyperscaler_bond_5y_bp", ""))
            if crwv_cds is not None and credit_exp == "neocloud_crwv":
                regime = "NORMALIZING (<1,000 bp)" if crwv_cds < 1000 else ("ACUTE STRESS (>1,300 bp)" if crwv_cds > 1300 else "ELEVATED (1,000–1,300 bp)")
                bit = f"CRWV 5Y CDS **{crwv_cds:,.1f} bp** [{regime}]"
                if crwv_bond is not None:
                    bit += f" / 5Y Bond G-Spread {crwv_bond:,.1f} bp{_col_date_tag('crwv_bond_5y_bp')}"
                cr_bits.append(bit)
            if orcl_cds is not None:
                cr_bits.append(f"ORCL 5Y CDS **{orcl_cds:,.1f} bp**")
            if hyp_bond is not None:
                cr_bits.append(f"Hyperscaler 5Y Bond Avg **{hyp_bond:,.1f} bp**{_col_date_tag('hyperscaler_bond_5y_bp')}")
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
            if us10y is not None:
                fw_txt = f"10Y UST **{us10y:.2f}%**"
                if real10 is not None:
                    fw_txt += f" (Real **{real10:.2f}%**"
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

    # 1c. Tauric AI Daily Digest & Live Institutional Thesis (optional via TAURIC_API_KEY)
    if tauric_digest or tauric_thesis or tauric_research:
        lines.append("### Tauric AI Daily Digest & Thesis")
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

    # 2. SEC EDGAR Filings
    lines.append(f"### SEC EDGAR Filings (CIK {sec_cik})" if sec_cik else "### SEC EDGAR Filings")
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
        catalyst_hits = [n for n in recent if n["tags"]]
        if catalyst_hits:
            lines.append("")
            lines.append("**Flagged Catalyst Headlines:**")
            for item in catalyst_hits[:10]:
                peer_tag = "`[PEER READ-THROUGH]` " if item.get("is_peer_readthrough") else ""
                tag_str = " ".join(f"`[{t}]`" for t in item["tags"])
                ts = item["published"].astimezone(hkt).strftime("%b %d %H:%M HKT") if item["published"] else ""
                lines.append(f"- {peer_tag}{tag_str} [{item['title']}]({item['link']}) — _{item['source']}_ ({ts})")

        other_items = [n for n in recent if not n["tags"]]
        if other_items:
            lines.append("")
            lines.append("**Other Recent Headlines:**")
            for item in other_items[:8]:
                peer_tag = "`[PEER READ-THROUGH]` " if item.get("is_peer_readthrough") else ""
                ts = item["published"].astimezone(hkt).strftime("%b %d %H:%M HKT") if item["published"] else ""
                lines.append(f"- {peer_tag}[{item['title']}]({item['link']}) — _{item['source']}_ ({ts})")

    resolved_states = _build_stock_feed_states(
        quote,
        positioning,
        options_flow,
        filings,
        news_items,
        tauric_digest,
        tauric_thesis,
        explicit=feed_states,
        tauric_analyst=tauric_analyst,
        tauric_calendar=tauric_calendar,
        tauric_research=tauric_research,
        tauric_ohlcv=tauric_ohlcv,
        tauric_options=tauric_options,
        sentiment=sentiment,
        peer_comps=peer_comps,
        cross_context=cross_context,
        config=cfg,
    )
    lines.append("")
    lines.append("### Feed Provenance & Health")
    lines.append("| Feed | Status | As Of | Detail / Reason | Retryable |")
    lines.append("| :--- | :--- | :--- | :--- | :--- |")
    ordered_keys = [k for k in FEED_PROVENANCE_ORDER if k in resolved_states] + [
        k for k in resolved_states if k not in FEED_PROVENANCE_ORDER
    ]
    for key in ordered_keys:
        st = resolved_states[key]
        status = st.get("status", "unavailable")
        as_of = st.get("as_of") or "—"
        detail_parts = [p for p in (st.get("detail"), st.get("reason")) if p]
        detail_s = " · ".join(detail_parts) if detail_parts else "—"
        retry_s = "—" if status == "ok" else ("yes" if st.get("retryable") else "no")
        lines.append(
            f"| {st.get('source', key)} | {_format_feed_status_badge(status)} | {as_of} | {detail_s} | {retry_s} |"
        )

    lines.append("")
    lines.extend(
        build_coverage_boundary(
            profile,
            tauric_ohlcv_active=bool(tauric_ohlcv),
            tauric_options_active=bool(tauric_options),
            tauric_analyst_active=bool(tauric_analyst or tauric_calendar),
        )
    )
    lines.append("")
    lines.append("---")
    lines.append("_Automated daily monitor via GitHub Actions (`scripts/monitor_stock.py`)._")
    return "\n".join(lines) + "\n"


def build_coverage_boundary(
    profile: dict[str, Any] | None = None,
    *,
    tauric_ohlcv_active: bool = False,
    tauric_options_active: bool = False,
    tauric_analyst_active: bool = False,
) -> list[str]:
    """Build mode- and sector-aware Coverage Boundary bullets (spec: docs/stock-data-audit-and-paid-roadmap.md)."""
    prof = profile or DEFAULT_TICKER_PROFILE
    theme = prof.get("theme", "general")

    out = [
        "### Coverage Boundary — What Free Public Data Cannot Observe",
        "- **Real-Time Short Borrow Utilization & Cost-to-Borrow (`CTB`) (Lagged):** Public Short Interest updates twice monthly with a ~10–14d settlement lag; live shares-on-loan, borrow-fee spikes, and prime-broker recall squeeze risk require IBKR SLB, ORTEX, or S3 Partners.",
    ]

    if tauric_options_active:
        out.append(
            "- **Signed Options Flow & Dealer Gamma (`GEX`) (Unsigned OI Only):** OptionCharts IV/OI and Tauric Call/Put OI Walls & Max Pain are unsigned — they cannot separate customer buy-to-open from sell-to-open direction or confirm true signed dealer gamma-flip strikes (requires paid OPRA / CBOE Open-Close data)."
        )
    else:
        out.append(
            "- **Signed Options Flow & Strike-Level Dealer Gamma (`GEX`) (Unsigned):** OptionCharts volume, IV, and OI do not separate customer buy-to-open from sell-to-open direction or map exact strike-level OI walls / dealer gamma-flip strikes (requires optional Tauric OI breakdown for unsigned walls, or paid OPRA / CBOE Open-Close data for signed GEX)."
        )

    if tauric_ohlcv_active:
        out.append(
            "- **Intraday Microstructure & Order-Book Liquidity (EOD Bars Only):** Tauric 260D split-adjusted OHLCV resolves true close-to-close `21D RV` and overnight gap share, but intraday order-book depth, dark-pool institutional block direction, and 15:50 ET MOC auction imbalances remain invisible."
        )
    else:
        out.append(
            "- **Overnight Gap Realized Vol & Dark-Pool Blocks (Range Proxy Only):** In pure `$0` mode, Finviz Parkinson range RV misses overnight earnings/macro gap risk (enable optional `TAURIC_API_KEY` for 260D close-to-close RV), and off-exchange institutional block direction / prime-brokerage pod crowding remain invisible."
        )

    if tauric_analyst_active:
        out.append(
            "- **Daily Estimate Revision Velocity & Buy-Side Whispers (Snapshot Only):** Tauric supplies consensus target dispersion and next-quarter EPS/revenue estimates, but daily FactSet/Visible Alpha NTM revision trajectories, segment KPI consensus, and buy-side whisper expectations are not observable."
        )
    else:
        out.append(
            "- **Consensus Estimate Revision Velocity & Buy-Side Whispers (Snapshot Only):** Finviz/Finnhub report point-in-time consensus ratings and targets rather than daily FactSet/Visible Alpha NTM revision trajectories, segment KPI consensus, or buy-side whisper expectations."
        )

    sector_bullets = {
        "ai_neocloud": "- **Neocloud Cluster Delivery & Private Credit Covenants (Private):** Hyperscaler GPU cluster delivery milestones, committed MW utilization rates, and private neocloud ABS/warehouse debt covenants remain unobservable between quarterly `6-K`/`10-Q` filings.",
        "ai_power_grid": "- **Interconnection Queues & Behind-the-Meter PPA Terms (Private):** Utility grid-interconnection approvals, factory MW backlog conversion rates, and private hyperscaler PPA pricing terms remain unobservable until formally announced or filed.",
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
        if line.startswith("## ") or line.startswith("**Setup Trend:") or line.startswith("**PM Sizing Directive:") or line.startswith("> **Desk Alerts:") or line.startswith("> **Tauric Research Stance:") or line.startswith("> **Daily Digest"):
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
        out_lines = [l for l in markdown.splitlines() if l.strip()][:20]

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
    payload = json.dumps({"content": content, "text": content}).encode("utf-8")
    req = urllib.request.Request(
        webhook_url,
        data=payload,
        headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        print(f"[info] Webhook status: {resp.status}", file=sys.stderr)


def main() -> int:
    parser = argparse.ArgumentParser(description="Daily stock positioning, flow, sentiment, SEC & news monitor")
    parser.add_argument("--output", "-o", help="Write markdown report to file")
    parser.add_argument("--history-csv", help="Upsert daily snapshot row into CSV (e.g. data/stocks-history.csv)")
    parser.add_argument("--ticker", help="Override MONITOR_TICKER")
    parser.add_argument("--company", help="Override COMPANY_NAME")
    parser.add_argument("--cik", help="Override SEC_CIK")
    args = parser.parse_args()

    cfg = config_from_env(ticker=args.ticker, company_name=args.company, sec_cik=args.cik)
    now_utc = dt.datetime.now(dt.timezone.utc)
    mkt_date = us_market_date(now_utc)
    feed_states: dict[str, dict[str, Any]] = {}

    quote = fetch_quote_finnhub(cfg.ticker, cfg.finnhub_api_key, feed_states=feed_states)
    positioning = fetch_finviz_positioning(cfg.ticker, feed_states=feed_states)
    options_flow = fetch_options_flow(cfg.ticker, ref_date=mkt_date, feed_states=feed_states)
    tauric_ohlcv = fetch_tauric_ohlcv(cfg.ticker, cfg.tauric_api_key, feed_states=feed_states)
    tauric_options = fetch_tauric_options(cfg.ticker, cfg.tauric_api_key, feed_states=feed_states)
    tauric_digest = fetch_tauric_digest(cfg.ticker, cfg.tauric_api_key, ref_date=mkt_date, feed_states=feed_states)
    tauric_thesis = fetch_tauric_thesis(cfg.ticker, cfg.tauric_api_key, ref_date=mkt_date, feed_states=feed_states)
    tauric_analyst = fetch_tauric_analyst(cfg.ticker, cfg.tauric_api_key, feed_states=feed_states)
    tauric_calendar = fetch_tauric_calendar(cfg.ticker, cfg.tauric_api_key, feed_states=feed_states)
    tauric_research = fetch_tauric_research(cfg.ticker, cfg.tauric_api_key, ref_date=mkt_date, feed_states=feed_states)
    sentiment = fetch_finnhub_sentiment(
        cfg.ticker,
        cfg.finnhub_api_key,
        now_utc,
        skip_analyst=bool(tauric_analyst),
        feed_states=feed_states,
    )
    filings = fetch_sec_filings(
        cfg.ticker,
        cfg.sec_cik,
        limit=5,
        api_key=cfg.finnhub_api_key,
        ref_date=mkt_date,
        feed_states=feed_states,
    )
    news = fetch_news(
        cfg.ticker,
        now_utc,
        company_name=cfg.company_name,
        api_key=cfg.finnhub_api_key,
        custom_query=cfg.news_query,
        lookback_hours=cfg.lookback_hours,
        feed_states=feed_states,
    )
    profile = cfg.resolved_profile()
    peer_comps = fetch_peer_comps(cfg.ticker, profile=profile, feed_states=feed_states)
    benchmark_etfs = fetch_benchmark_etfs(profile.get("benchmarks") or ())
    if benchmark_etfs and "peer_comps" in feed_states:
        b_list = ", ".join(sorted(benchmark_etfs.keys()))
        prev_det = feed_states["peer_comps"].get("detail") or ""
        feed_states["peer_comps"]["detail"] = (
            f"{prev_det} · {len(benchmark_etfs)} benchmarks ({b_list})"
            if prev_det
            else f"{len(benchmark_etfs)} benchmarks ({b_list})"
        )
    cross_context = load_cross_monitor_context(
        cfg.ticker,
        ref_date=mkt_date,
        profile=profile,
        feed_states=feed_states,
    )

    prior_snapshot = (
        load_prior_stock_snapshot(Path(args.history_csv), cfg.ticker, mkt_date.isoformat())
        if args.history_csv
        else None
    )

    md = build_markdown(
        quote,
        positioning,
        options_flow,
        sentiment,
        filings,
        news,
        now_utc,
        peer_comps=peer_comps,
        cross_context=cross_context,
        config=cfg,
        benchmark_etfs=benchmark_etfs,
        tauric_digest=tauric_digest,
        tauric_thesis=tauric_thesis,
        tauric_analyst=tauric_analyst,
        tauric_calendar=tauric_calendar,
        tauric_research=tauric_research,
        tauric_ohlcv=tauric_ohlcv,
        tauric_options=tauric_options,
        prior_snapshot=prior_snapshot,
        feed_states=feed_states,
    )

    if args.history_csv:
        opt_flow = annotate_options_flow(options_flow, ref_date=mkt_date) if options_flow else {}
        earnings_info = resolve_earnings_event(tauric_calendar, positioning, mkt_date)
        spot_px = quote["price"] if (quote and quote.get("price")) else _parse_float(positioning.get("Price", ""))
        if spot_px is None and isinstance(tauric_ohlcv, dict):
            spot_px = tauric_ohlcv.get("close")
        exec_m = compute_execution_metrics(
            spot_px,
            positioning,
            opt_flow,
            tauric_ohlcv=tauric_ohlcv,
            earnings_info=earnings_info,
        )
        insider_signals = extract_insider_signals(filings, mkt_date)
        scorecard = evaluate_stock_scorecard(
            cfg.ticker,
            positioning,
            opt_flow,
            filings,
            cross_context,
            mkt_date,
            exec_m=exec_m,
            earnings_info=earnings_info,
            insider_signals=insider_signals,
            profile=profile,
        )
        hist_row = build_stock_history_row(
            market_date=mkt_date,
            ticker=cfg.ticker,
            quote=quote,
            positioning=positioning,
            options_flow=opt_flow,
            exec_m=exec_m,
            tauric_analyst=tauric_analyst,
            setup_trend=scorecard["setup_trend"],
            sizing_directive=scorecard["sizing_directive"],
            alert_count=scorecard["alert_count"],
        )
        update_stocks_history_csv(Path(args.history_csv), hist_row)

    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(md)
    else:
        print(md)

    webhook_url = os.getenv("ALERT_WEBHOOK_URL", "").strip()
    if webhook_url:
        try:
            send_webhook(webhook_url, md)
        except Exception as exc:
            print(f"[warn] Webhook delivery failed: {exc}", file=sys.stderr)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
