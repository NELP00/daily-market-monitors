#!/usr/bin/env python3
"""Daily Institutional Cybersecurity Theme Monitor (v2).

Uses locked Python 3.12 runtime dependencies via `scripts/common/` (`httpx`, `tenacity`, `beautifulsoup4`, `jinja2`).
Free official / public data sources:
  1. Finviz Custom Screener (v=152, 1 ETF call + 1 stock call) ->
       - Theme Relative Strength (CIBR, HACK, BUG vs. IGV Software & QQQ) + exact 20/50/200-DMA dollar triggers
       - 14-stock cyber universe: Sales growth, FCF margin (P/S / P/FCF), Rule of 40, EV/Sales / growth,
         consensus target gap, analyst recom, forward-EPS revision proxy (price / Fwd P/E tracked daily),
         breadth, dispersion, short float, RSI, earnings calendar (past vs. upcoming)
  2. CISA Known Exploited Vulnerabilities (KEV) JSON Catalog (cisa.gov) ->
       - Raw vs. batch-adjusted (vendor-day cluster) 30D velocity vs. trailing 12 completed months,
         fresh vs. backlog CVEs, edge-device share, ransomware-linked KEVs, covered-vendor attack-surface risk
  3. ransomware.live public API -> leak-site victim postings 30D velocity vs. 12M baseline, US share, groups, sectors
  4. SEC EDGAR EFTS API (efts.sec.gov) ->
       - Form 8-K Item 1.05 material cyber incidents (30D / 90D) + Item 8.01 voluntary cyber-incident candidates
  5. Local cross-links: data/fedwatch-history.csv (10Y real yield level & 4W change) and
     data/positioning-history.csv (systematic positioning regime / macro veto)
  6. Google News RSS -> Ticker-tagged cybersecurity earnings, M&A, breach & rating-change headlines
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import math
import os
import re
import statistics
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts.common.adapters.finviz import fetch_finviz_screener_views
from scripts.common.adapters.html_parsers import parse_finviz_screener_html as _common_parse_finviz_screener_html
from scripts.common.adapters.rss import build_google_news_rss_url, parse_rss_feed
from scripts.common.core_analysis.hysteresis import HysteresisPolicy, replay_hysteresis_note
from scripts.common.core_analysis.parsing import fmt_num, safe_median
from scripts.common.core_analysis.parsing import parse_float as _common_parse_float
from scripts.common.core_analysis.thresholds import CROSS_CONTEXT_MAX_AGE_DAYS, REAL_10Y_STRESS_PCT
from scripts.common.core_analysis.time_utils import HKT, iso_date_age_days, us_market_date
from scripts.common.core_analysis.valuation_earnings import (
    classify_eps_pe_quadrant,
    detect_fy_rollover_step,
)
from scripts.common.io.csv_history import load_csv_by_date
from scripts.common.io.csv_history import upsert_csv_rows as _common_upsert_csv_rows
from scripts.common.io.monitor_io import emit_report_output
from scripts.common.tauric.client import TAURIC_MAX_BYTES, parse_tauric_http_error
from scripts.common.tauric.client import tauric_http_get as _common_tauric_http_get
from scripts.common.tauric.feeds import fetch_tauric_ohlcv_tape
from scripts.common.transport.concurrency import run_parallel
from scripts.common.transport.errors import is_http_auth_or_blocked
from scripts.common.transport.http import http_get_bytes as _common_http_get_bytes
from scripts.monitors.cybersecurity.render import (
    CyberRenderDeps,
    CyberReportContext,
    render_cyber_markdown,
)
from scripts.monitors.cybersecurity.render import render_cyber_svg as render_cyber_svg
from scripts.monitors.cybersecurity.threats import (
    CyberThreatsDeps,
    _normalize_sec,
    _within,
)
from scripts.monitors.cybersecurity.threats import analyze_cisa_kev as analyze_cisa_kev
from scripts.monitors.cybersecurity.threats import analyze_ransomware as analyze_ransomware
from scripts.monitors.cybersecurity.threats import fetch_cisa_kev as _threats_fetch_cisa_kev
from scripts.monitors.cybersecurity.threats import fetch_ransomware as _threats_fetch_ransomware
from scripts.monitors.cybersecurity.threats import fetch_sec_cyber_filings as _threats_fetch_sec_cyber_filings
from scripts.monitors.cybersecurity.threats import parse_sec_hits as parse_sec_hits

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
SEC_USER_AGENT = "DailyMarketMonitors/1.0 (nelson@daily-market-monitors.local)"
API_USER_AGENT = "DailyMarketMonitors/1.0 (+https://github.com/NELP00/daily-market-monitors)"


# Finviz custom view (v=152) column indices (exact 23 fields; Finviz truncates >~35 columns).
# 144=enterpriseValue, 146=evSales.
FINVIZ_CUSTOM_COLUMNS = "1,6,8,10,13,23,30,39,40,42,43,47,51,52,53,54,59,62,65,68,69,144,146"
FINVIZ_LEGACY_STOCK_VIEWS = ("121", "161", "131", "141", "171")
FINVIZ_LEGACY_ETF_VIEWS = ("141", "171")

THEME_ETFS: list[tuple[str, str, str]] = [
    ("CIBR", "First Trust Cyber", "Core Cyber Benchmark"),
    ("HACK", "Amplify Cyber", "Broad Cyber Basket"),
    ("BUG", "Global X Cyber", "Pure-Play Growth Cyber"),
    ("IGV", "iShares Software", "Broad SaaS Benchmark"),
    ("QQQ", "Nasdaq-100", "Tech Beta Benchmark"),
]

# Active 14-stock institutional cybersecurity universe (CYBR omitted post-acquisition; SAIL & NTSK live-verified)
CYBER_UNIVERSE: list[tuple[str, str, str]] = [
    ("CRWD", "CrowdStrike", "Platform"),
    ("PANW", "Palo Alto Networks", "Platform"),
    ("FTNT", "Fortinet", "Platform"),
    ("CHKP", "Check Point", "Platform"),
    ("ZS", "Zscaler", "Zero-Trust / Edge"),
    ("NET", "Cloudflare", "Zero-Trust / Edge"),
    ("NTSK", "Netskope", "Zero-Trust / Edge"),
    ("OKTA", "Okta", "Identity & Data"),
    ("SAIL", "SailPoint", "Identity & Data"),
    ("RBRK", "Rubrik", "Identity & Data"),
    ("VRNS", "Varonis", "Identity & Data"),
    ("S", "SentinelOne", "Mid-Cap / Exposure"),
    ("QLYS", "Qualys", "Mid-Cap / Exposure"),
    ("TENB", "Tenable", "Mid-Cap / Exposure"),
]

HISTORY_COLUMNS = [
    "date",
    "cibr_price",
    "cibr_1m_pct",
    "hack_1m_pct",
    "bug_1m_pct",
    "igv_1m_pct",
    "cibr_vs_igv_1m",
    "cibr_vs_igv_ytd",
    "med_ps",
    "med_fwd_pe",
    "med_gross_margin",
    "med_rsi",
    "kev_7d",
    "kev_30d",
    "kev_12m_avg",
    "sec_105_30d",
    "real_10y",
    "regime",
    # v2 columns (appended for backward compatibility)
    "kev_velocity_raw",
    "kev_velocity_adj",
    "kev_fresh_30d",
    "kev_edge_30d",
    "ransom_victims_30d",
    "ransom_velocity",
    "sec_801_30d",
    "med_sales_growth",
    "med_rule40",
    "med_evs_to_growth",
    "med_tgt_upside",
    "breadth_50d",
    "cibr_vs_sma50",
    "pm_score",
    "pm_call",
]

COMPS_HISTORY_COLUMNS = ["date", "ticker", "price", "fwd_pe", "fwd_eps", "ps", "ev_sales", "sales_qoq", "target", "recom"]

NEWS_NOISE_RE = re.compile(
    r"\b(top \d+|career|careers|jobs?|salary|webinar|how to|guide|podcast|course|certification|"
    r"best .{0,30}tools|list of|explained|what is)\b",
    re.I,
)
NEWS_TICKER_MAP: dict[str, str] = {
    "crowdstrike": "CRWD", "palo alto": "PANW", "fortinet": "FTNT", "check point": "CHKP", "zscaler": "ZS",
    "cloudflare": "NET", "netskope": "NTSK", "okta": "OKTA", "sailpoint": "SAIL", "rubrik": "RBRK",
    "varonis": "VRNS", "sentinelone": "S", "qualys": "QLYS", "tenable": "TENB", "microsoft": "MSFT",
    "cisco": "CSCO", "wiz": "GOOGL (Wiz)",
}

MONTH_ABBR = {m: i for i, m in enumerate(["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], 1)}


# --------------------------------------------------------------------------------------
# Generic helpers
# --------------------------------------------------------------------------------------
def http_get(url: str, *, headers: dict[str, str] | None = None, timeout: int = 18) -> bytes:
    return _common_http_get_bytes(
        url,
        headers=headers,
        timeout=timeout,
        user_agent=USER_AGENT,
        accept="application/json, application/xml, text/xml, text/html, */*",
    )


TAURIC_API_KEY = os.getenv("TAURIC_API_KEY", "").strip()


def tauric_http_get(path: str, api_key: str, timeout: int = 18) -> bytes:
    """Fetch JSON bytes from api.tauric.ai using Bearer auth with a strict byte bound."""
    return _common_tauric_http_get(path, api_key, timeout=timeout, max_bytes=TAURIC_MAX_BYTES)


def _parse_float(val: Any) -> float | None:
    return _common_parse_float(val, strip_tokens=(",", "$", "%"))


def _median(vals: list[float]) -> float | None:
    med = safe_median(vals)
    return round(med, 2) if med is not None else None


def _f(v: float | None, spec: str = ".1f", suffix: str = "", dash: str = "—") -> str:
    return fmt_num(v, fmt=spec, suffix=suffix, default=dash)


def _upsert_rows(path: Path, columns: list[str], rows_new: list[dict[str, Any]], key_cols: tuple[str, ...]) -> list[dict[str, str]]:
    """Generic idempotent CSV upsert keyed by key_cols; returns all rows sorted by key."""
    return _common_upsert_csv_rows(path, columns, rows_new, key_cols=key_cols)


# --------------------------------------------------------------------------------------
# 1. Finviz market data
# --------------------------------------------------------------------------------------
def _parse_finviz_html(html: str, tickers: list[str]) -> dict[str, dict[str, str]]:
    return _common_parse_finviz_screener_html(html, tickers)


def _parse_finviz_view(view: str, tickers: list[str], columns: str = "") -> dict[str, dict[str, str]]:
    """Fetch a single Finviz screener view for a homogeneous list (all stocks or all ETFs)."""
    url = f"https://finviz.com/screener.ashx?v={view}&t={','.join(tickers)}"
    if columns:
        url += f"&c={columns}"
    html = http_get(url, timeout=18).decode("utf-8", errors="replace")
    return _parse_finviz_html(html, tickers)


def _fetch_finviz_group(tickers: list[str], legacy_views: tuple[str, ...], label: str) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    try:
        out = {tk: {k: v for k, v in rec.items() if v and v != "-"} for tk, rec in _parse_finviz_view("152", tickers, FINVIZ_CUSTOM_COLUMNS).items()}
    except Exception as exc:
        print(f"[warn] Finviz custom {label} view failed: {exc}", file=sys.stderr)
        if is_http_auth_or_blocked(exc):
            return out
    if len(out) >= max(1, len(tickers) // 2):
        return out
    print(f"[warn] Finviz custom {label} view parsed {len(out)}/{len(tickers)}; falling back to legacy views", file=sys.stderr)
    time.sleep(0.4)
    fallback = fetch_finviz_screener_views(
        tickers,
        legacy_views,
        fetch_html=lambda url: http_get(url, timeout=18).decode("utf-8", errors="replace"),
        delay_sec=0.4,
        strip_dashes=True,
        stop_on_blocked=True,
        on_error=lambda view, exc: print(f"[warn] Finviz {label} v={view} failed: {exc}", file=sys.stderr),
    )
    for tk, rec in fallback.items():
        out.setdefault(tk, {}).update(rec)
    return out


def fetch_cyber_market_data(
    *,
    tauric_api_key: str = "",
) -> tuple[dict[str, dict[str, str]], dict[str, dict[str, str]]]:
    """Fetch ETF benchmarks and cyber universe (Finviz custom/legacy; Tauric OHLCV fallback for missing ETFs)."""
    etf_tickers = [t for t, _, _ in THEME_ETFS]
    etfs = _fetch_finviz_group(etf_tickers, FINVIZ_LEGACY_ETF_VIEWS, "ETF")
    missing_etfs = [t for t in etf_tickers if t not in etfs]
    if missing_etfs and (tauric_api_key or "").strip():
        t_tape, t_errs = fetch_tauric_ohlcv_tape(
            missing_etfs,
            tauric_api_key,
            tauric_get=tauric_http_get,
            classify_error=parse_tauric_http_error,
        )
        for tk, row in t_tape.items():
            etfs[tk] = row
        if t_tape:
            print(f"[info] Filled missing cyber ETFs from Tauric OHLCV: {', '.join(t_tape)}", file=sys.stderr)
        if t_errs:
            print(f"[warn] Tauric OHLCV cyber ETF fallback gaps: {t_errs}", file=sys.stderr)
    stocks = _fetch_finviz_group([t for t, _, _ in CYBER_UNIVERSE], FINVIZ_LEGACY_STOCK_VIEWS, "stocks")
    return etfs, stocks


def parse_earnings_date(raw: str | None, ref_date: dt.date) -> tuple[dt.date | None, str]:
    """Parse Finviz 'Nov 23/b' into a dated label flagged as past (with next-print estimate) or upcoming."""
    if not raw:
        return None, "—"
    m = re.match(r"([A-Z][a-z]{2})\s+(\d{1,2})", raw.strip())
    if not m or m.group(1) not in MONTH_ABBR:
        return None, raw
    try:
        d = dt.date(ref_date.year, MONTH_ABBR[m.group(1)], int(m.group(2)))
    except ValueError:
        return None, raw
    if (d - ref_date).days > 180:
        d = d.replace(year=d.year - 1)
    elif (ref_date - d).days > 180:
        d = d.replace(year=d.year + 1)
    if d < ref_date:
        nxt = d + dt.timedelta(days=91)
        return d, f"{raw} (past · next ≈ {nxt.strftime('%b %d')})"
    days = (d - ref_date).days
    flag = "⏰ " if days <= 14 else ""
    return d, f"{flag}**{raw}** (in {days}d)"


def derive_stock_metrics(rec: dict[str, str], ref_date: dt.date) -> dict[str, Any]:
    """Derive growth-adjusted valuation, FCF margin, Rule of 40, target gap and data-quality flags."""
    price = _parse_float(rec.get("price"))
    ps = _parse_float(rec.get("PS"))
    pfcf = _parse_float(rec.get("PFCF"))
    evs = _parse_float(rec.get("evSales"))
    growth = _parse_float(rec.get("salesQoQ"))
    fpe = _parse_float(rec.get("forwardPE"))
    tgt = _parse_float(rec.get("targetPrice"))
    om = _parse_float(rec.get("operMargin"))
    p1m = _parse_float(rec.get("perf4w"))
    pytd = _parse_float(rec.get("perfYtd"))

    fcf_margin = round(ps / pfcf * 100.0, 1) if (ps and pfcf and ps > 0 and pfcf > 0) else None
    profit_leg = fcf_margin if fcf_margin is not None else om
    rule40 = round(growth + profit_leg, 1) if (growth is not None and profit_leg is not None) else None
    mult = evs if evs is not None else ps
    evs_to_growth = round(mult / growth, 2) if (mult and growth and growth > 0) else None
    tgt_upside = round((tgt / price - 1.0) * 100.0, 1) if (tgt and price) else None
    fwd_eps = round(price / fpe, 4) if (price and fpe and fpe > 0) else None
    ytd_suspect = bool(pytd is not None and abs(pytd) < 0.005 and p1m is not None and abs(p1m) >= 2.0)
    e_date, e_label = parse_earnings_date(rec.get("earningsDate"), ref_date)
    return {
        "price": price,
        "growth": growth,
        "fcf_margin": fcf_margin,
        "rule40": rule40,
        "rule40_basis": "FCF" if fcf_margin is not None else ("OM" if om is not None else ""),
        "mult": mult,
        "evs_to_growth": evs_to_growth,
        "tgt_upside": tgt_upside,
        "fwd_eps": fwd_eps,
        "ytd_suspect": ytd_suspect,
        "earnings_date": e_date,
        "earnings_label": e_label,
    }


def compute_universe_stats(stocks: dict[str, dict[str, str]], ref_date: dt.date) -> dict[str, Any]:
    """Universe medians, breadth, dispersion and data-quality flags."""
    derived: dict[str, dict[str, Any]] = {}
    for tk, _n, _s in CYBER_UNIVERSE:
        if tk in stocks:
            derived[tk] = derive_stock_metrics(stocks[tk], ref_date)

    def col(field: str) -> list[float]:
        return [v for tk, _, _ in CYBER_UNIVERSE if (v := _parse_float((stocks.get(tk) or {}).get(field))) is not None]

    def dcol(field: str) -> list[float]:
        return [d[field] for d in derived.values() if d.get(field) is not None]

    p1m_vals = col("perf4w")
    sma50 = col("sma50")
    sma200 = col("sma200")
    rsi = col("rsi")
    n = len(derived)
    tgt_vals = dcol("tgt_upside")
    upcoming = sorted(
        ((tk, d["earnings_date"]) for tk, d in derived.items() if d.get("earnings_date") and d["earnings_date"] >= ref_date),
        key=lambda x: x[1],
    )
    return {
        "derived": derived,
        "n": n,
        "n_total": len(CYBER_UNIVERSE),
        "med_ps": round(statistics.median(col("PS")), 1) if col("PS") else None,
        "med_fpe": round(statistics.median(col("forwardPE")), 1) if col("forwardPE") else None,
        "med_gm": round(statistics.median(col("grossMargin")), 1) if col("grossMargin") else None,
        "med_rsi": round(statistics.median(rsi), 1) if rsi else None,
        "med_sf": round(statistics.median(col("shortInterestShare")), 1) if col("shortInterestShare") else None,
        "med_growth": _median(dcol("growth")),
        "med_fcf_margin": _median(dcol("fcf_margin")),
        "med_rule40": _median(dcol("rule40")),
        "med_evs_to_growth": _median(dcol("evs_to_growth")),
        "med_tgt_upside": _median(tgt_vals),
        "n_above_target": sum(1 for v in tgt_vals if v < 0),
        "n_with_target": len(tgt_vals),
        "breadth_50": round(100.0 * sum(1 for v in sma50 if v > 0) / len(sma50), 0) if sma50 else None,
        "breadth_200": round(100.0 * sum(1 for v in sma200 if v > 0) / len(sma200), 0) if sma200 else None,
        "pct_rsi_70": round(100.0 * sum(1 for v in rsi if v >= 70) / len(rsi), 0) if rsi else None,
        "dispersion_1m": round(statistics.pstdev(p1m_vals), 1) if len(p1m_vals) >= 3 else None,
        "ytd_suspect": [tk for tk, d in derived.items() if d["ytd_suspect"]],
        "missing": [tk for tk, _, _ in CYBER_UNIVERSE if tk not in stocks],
        "upcoming_earnings": upcoming[:3],
    }


def etf_trigger_levels(rec: dict[str, str]) -> dict[str, float | None]:
    """Back out 20/50/200-DMA dollar levels from Finviz % distances and a Parkinson-approx weekly 1σ move."""
    price = _parse_float(rec.get("price"))
    out: dict[str, float | None] = {"price": price}
    for k in ("sma20", "sma50", "sma200"):
        pct = _parse_float(rec.get(k))
        out[k] = round(price / (1.0 + pct / 100.0), 2) if (price and pct is not None and pct > -100) else None
        out[f"{k}_pct"] = pct
    rng = _parse_float(rec.get("volatility4w"))
    if price and rng:
        daily_sigma = rng / 1.665  # Parkinson: sigma ~ (high-low range) / (2*sqrt(ln 2))
        wk = daily_sigma * math.sqrt(5)
        out["wk_sigma_pct"] = round(wk, 1)
        out["wk_sigma_usd"] = round(price * wk / 100.0, 2)
    else:
        out["wk_sigma_pct"] = out["wk_sigma_usd"] = None
    return out


# --------------------------------------------------------------------------------------
# 2. CISA KEV
# --------------------------------------------------------------------------------------
def _make_threats_deps() -> CyberThreatsDeps:
    """Bind HTTP transport, User-Agents, and CSV cache helper at call time."""
    return CyberThreatsDeps(
        http_get=http_get,
        api_user_agent=API_USER_AGENT,
        sec_user_agent=SEC_USER_AGENT,
        upsert_rows=_upsert_rows,
    )


def fetch_cisa_kev(ref_date: dt.date) -> dict[str, Any] | None:
    """Fetch & analyze CISA Known Exploited Vulnerabilities (KEV) catalog."""
    return _threats_fetch_cisa_kev(ref_date, deps=_make_threats_deps())


def fetch_ransomware(ref_date: dt.date, cache_path: Path | None) -> dict[str, Any] | None:
    """Fetch & analyze ransomware.live leak-site victim counts with local monthly CSV cache."""
    return _threats_fetch_ransomware(ref_date, cache_path, deps=_make_threats_deps())


def fetch_sec_cyber_filings(ref_date: dt.date, lookback_days: int = 90) -> dict[str, list[dict[str, str]]]:
    """Fetch SEC EDGAR EFTS Form 8-K Item 1.05 / Item 8.01 cyber-incident filings."""
    return _threats_fetch_sec_cyber_filings(ref_date, lookback_days=lookback_days, deps=_make_threats_deps())


# --------------------------------------------------------------------------------------
# 5. Local cross-links
# --------------------------------------------------------------------------------------
def read_latest_macro_rates(
    fedwatch_csv: Path,
    *,
    ref_date: dt.date | None = None,
    max_age_days: int = CROSS_CONTEXT_MAX_AGE_DAYS,
) -> dict[str, Any]:
    """Latest 10Y Nominal / Real Yield and ~4W change in real yield from data/fedwatch-history.csv."""
    empty: dict[str, Any] = {"us10y": None, "real_10y": None, "real_10y_chg_4w": None}
    if not fedwatch_csv.exists():
        return empty
    try:
        with fedwatch_csv.open("r", encoding="utf-8", newline="") as f:
            rows = [r for r in csv.DictReader(f) if _parse_float(r.get("real_10y")) is not None or _parse_float(r.get("us10y")) is not None]
        if not rows:
            return empty
        last = rows[-1]
        r_date = (last.get("date") or "").strip()[:10]
        if ref_date is not None and r_date:
            age = iso_date_age_days(r_date, ref_date)
            if age is not None and age > max_age_days:
                return {"us10y": None, "real_10y": None, "real_10y_chg_4w": None, "date": r_date, "age_days": age, "stale": True}
        r10 = _parse_float(last.get("real_10y"))
        chg = None
        try:
            last_d = dt.date.fromisoformat(last["date"][:10])
            base = [r for r in rows if dt.date.fromisoformat(r["date"][:10]) <= last_d - dt.timedelta(days=28) and _parse_float(r.get("real_10y")) is not None]
            if base and r10 is not None:
                chg = round(r10 - float(_parse_float(base[-1]["real_10y"]) or 0.0), 2)
        except (KeyError, ValueError):
            chg = None
        return {"us10y": _parse_float(last.get("us10y")), "real_10y": r10, "real_10y_chg_4w": chg, "date": r_date, "stale": False}
    except Exception:
        return empty


def read_latest_positioning(
    positioning_csv: Path,
    *,
    ref_date: dt.date | None = None,
    max_age_days: int = CROSS_CONTEXT_MAX_AGE_DAYS,
) -> dict[str, Any]:
    """Latest systematic positioning regime from data/positioning-history.csv (macro veto cross-link)."""
    if not positioning_csv.exists():
        return {}
    try:
        with positioning_csv.open("r", encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f))
        for r in reversed(rows):
            if (r.get("regime") or "").strip():
                r_date = (r.get("date") or "").strip()[:10]
                if ref_date is not None and r_date:
                    age = iso_date_age_days(r_date, ref_date)
                    if age is not None and age > max_age_days:
                        return {"date": r_date, "age_days": age, "stale": True, "regime": "", "vix": None, "cta_score": None, "pm_score": None, "pm_call": ""}
                eff_cta = _parse_float(r.get("cta_weighted_score"))
                if eff_cta is None:
                    eff_cta = _parse_float(r.get("cta_score"))
                return {
                    "date": r_date,
                    "stale": False,
                    "regime": r["regime"].strip(),
                    "vix": _parse_float(r.get("vix")),
                    "cta_score": eff_cta,
                    "pm_score": _parse_float(r.get("pm_score")),
                    "pm_call": (r.get("pm_call") or "").strip(),
                }
    except Exception:
        pass
    return {}


def update_comps_history(path: Path, date_str: str, stocks: dict[str, dict[str, str]]) -> list[dict[str, str]]:
    """Upsert today's per-ticker snapshot (implied forward EPS = price / Fwd P/E) for revision tracking."""
    new_rows = []
    for tk, _n, _s in CYBER_UNIVERSE:
        rec = stocks.get(tk)
        if not rec:
            continue
        price = _parse_float(rec.get("price"))
        fpe = _parse_float(rec.get("forwardPE"))
        new_rows.append(
            {
                "date": date_str,
                "ticker": tk,
                "price": rec.get("price", ""),
                "fwd_pe": rec.get("forwardPE", ""),
                "fwd_eps": f"{price / fpe:.4f}" if (price and fpe and fpe > 0) else "",
                "ps": rec.get("PS", ""),
                "ev_sales": rec.get("evSales", ""),
                "sales_qoq": rec.get("salesQoQ", ""),
                "target": rec.get("targetPrice", ""),
                "recom": rec.get("recom", ""),
            }
        )
    return _upsert_rows(path, COMPS_HISTORY_COLUMNS, new_rows, ("date", "ticker"))


def compute_revisions(rows: list[dict[str, str]], ref_date: dt.date, lookback_days: int = 28) -> dict[str, dict[str, Any]]:
    """Per-ticker % change in implied forward EPS and consensus target vs. the latest snapshot >= lookback_days old."""
    by_tk: dict[str, list[dict[str, str]]] = {}
    for r in rows:
        by_tk.setdefault(r["ticker"], []).append(r)
    cutoff = (ref_date - dt.timedelta(days=lookback_days)).isoformat()
    today = ref_date.isoformat()
    out: dict[str, dict[str, Any]] = {}
    for tk, rs in by_tk.items():
        rs.sort(key=lambda r: r["date"])
        cur = next((r for r in reversed(rs) if r["date"] <= today), None)
        base = next((r for r in reversed(rs) if r["date"] <= cutoff), None)
        if not cur or not base:
            continue
        win_series: list[tuple[str, float, float]] = []
        for r in rs:
            if base["date"] <= r["date"] <= cur["date"]:
                px_v = _parse_float(r.get("price"))
                eps_v = _parse_float(r.get("fwd_eps"))
                if px_v is not None and px_v > 0 and eps_v is not None and eps_v > 0:
                    win_series.append((r["date"], px_v, eps_v))
        rollover = detect_fy_rollover_step(win_series)
        e0, e1 = _parse_float(base.get("fwd_eps")), _parse_float(cur.get("fwd_eps"))
        t0, t1 = _parse_float(base.get("target")), _parse_float(cur.get("target"))
        eps_chg = (
            None
            if rollover["detected"]
            else (round((e1 / e0 - 1.0) * 100.0, 1) if (e0 and e1 and e0 > 0) else None)
        )
        tgt_chg = round((t1 / t0 - 1.0) * 100.0, 1) if (t0 and t1 and t0 > 0) else None
        if eps_chg is not None and abs(eps_chg) > 150.0:
            eps_chg = None
        if tgt_chg is not None and abs(tgt_chg) > 150.0:
            tgt_chg = None
        out[tk] = {
            "base_date": base["date"],
            "fwd_eps_chg": eps_chg,
            "target_chg": tgt_chg,
            "fy_rollover": bool(rollover["detected"]),
            "rollover_date": str(rollover.get("date") or ""),
        }
    return out


def compute_universe_quadrants(
    rows: list[dict[str, str]],
    ref_date: dt.date,
    *,
    min_sessions: int = 63,
) -> dict[str, Any]:
    """Classify each cybersecurity ticker's 63D ΔFwd EPS vs. ΔFwd P/E quadrant (FY-rollover & trend guarded)."""
    by_tk: dict[str, list[dict[str, str]]] = {}
    today = ref_date.isoformat()
    for r in rows:
        tk = (r.get("ticker") or "").strip().upper()
        d_s = (r.get("date") or "").strip()[:10]
        if tk and d_s and d_s <= today:
            by_tk.setdefault(tk, []).append(r)

    by_ticker: dict[str, dict[str, Any]] = {}
    groups: dict[str, list[str]] = {}
    max_sessions = 0
    ready_count = 0

    for tk, _name, _sub in CYBER_UNIVERSE:
        rs = by_tk.get(tk)
        if not rs:
            continue
        series = [
            (
                str(r.get("date") or "")[:10],
                _parse_float(r.get("price")),
                _parse_float(r.get("fwd_eps")),
                _parse_float(r.get("fwd_pe")),
            )
            for r in rs
        ]
        q = classify_eps_pe_quadrant(series, min_sessions=min_sessions)
        by_ticker[tk] = q
        sess = int(q.get("sessions_available") or 0)
        if sess > max_sessions:
            max_sessions = sess
        if q.get("status") in ("OK", "FY_ROLLOVER_GUARD"):
            ready_count += 1
            groups.setdefault(str(q["quadrant"]), []).append(tk)

    return {
        "by_ticker": by_ticker,
        "groups": groups,
        "max_sessions": max_sessions,
        "min_sessions": min_sessions,
        "ready_count": ready_count,
    }


# --------------------------------------------------------------------------------------
# 6. News
# --------------------------------------------------------------------------------------
def tag_news_tickers(title: str) -> list[str]:
    tl = title.lower()
    return sorted({tk for kw, tk in NEWS_TICKER_MAP.items() if re.search(rf"\b{re.escape(kw)}\b", tl)})


def fetch_cyber_news(limit: int = 7) -> list[dict[str, Any]]:
    """Ticker-tagged cybersecurity earnings, guidance, M&A, rating-change and breach headlines (noise-filtered)."""
    query = (
        '("CrowdStrike" OR "Palo Alto Networks" OR "Zscaler" OR "Fortinet" OR "SentinelOne" OR "Okta" OR "Cloudflare" '
        'OR "Netskope" OR "SailPoint" OR "cybersecurity stocks") (earnings OR guidance OR acquisition OR acquire OR breach '
        'OR outage OR downgrade OR upgrade OR "price target" OR ransomware OR "zero-day" OR exploited) when:7d'
    )
    url = build_google_news_rss_url(query)
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    try:
        entries = parse_rss_feed(http_get(url, timeout=16), default_source="News", strip_source_suffix=True)
        for entry in entries:
            title, link, source, pub_dt = entry.title, entry.link, entry.source, entry.published
            if not title or not link or NEWS_NOISE_RE.search(title):
                continue
            norm = re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()[:55]
            if norm in seen:
                continue
            seen.add(norm)
            items.append({"title": title, "link": link, "source": source, "published": pub_dt, "tickers": tag_news_tickers(title)})
    except Exception as exc:
        print(f"[warn] Cyber news RSS unavailable: {exc}", file=sys.stderr)
    # Ticker-tagged headlines first, then recency
    items.sort(key=lambda x: (bool(x["tickers"]), x["published"] or dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc)), reverse=True)
    return items[:limit]


# --------------------------------------------------------------------------------------
# 7. Regime & PM scorecard
# --------------------------------------------------------------------------------------
def classify_cyber_regime(
    cibr_1m: float | None,
    cibr_vs_igv_1m: float | None,
    cibr_sma200: float | None,
    med_ps: float | None,
    med_rsi: float | None,
    kev_velocity: float | None,
    real_10y: float | None,
    *,
    breadth_50: float | None = None,
    med_tgt_upside: float | None = None,
) -> tuple[str, str]:
    """Classify the institutional Cybersecurity theme regime & positioning playbook.

    `kev_velocity` should be the batch-adjusted (vendor-day cluster) KEV velocity to avoid single-vendor dumps.
    """
    tape_bits = []
    if breadth_50 is not None:
        tape_bits.append(f"{breadth_50:.0f}% of names above 50-DMA")
    if med_tgt_upside is not None:
        tape_bits.append(f"median name {med_tgt_upside:+.1f}% vs. consensus target")
    tape = f" ({'; '.join(tape_bits)})" if tape_bits else ""
    if all(v is None for v in (cibr_1m, cibr_vs_igv_1m, cibr_sma200, med_ps, med_rsi, kev_velocity)):
        return (
            "DATA UNAVAILABLE",
            "Primary cybersecurity ETF, universe, and threat feeds were unavailable — hold theme additions until feeds recover.",
        )
    if (
        (cibr_1m is not None and cibr_1m >= 20.0)
        or (cibr_sma200 is not None and cibr_sma200 >= 20.0)
    ) and ((med_rsi is not None and med_rsi >= 65.0) or (med_ps is not None and med_ps >= 12.0)):
        rate_note = f" while 10Y Real Yield sits at **{real_10y:.2f}%**" if (real_10y is not None and real_10y >= 2.40) else ""
        one_m = f"`CIBR` {cibr_1m:+.1f}% 1M" if cibr_1m is not None else "`CIBR` far above 200-DMA"
        return (
            "PARABOLIC / CROWDED BREAKOUT",
            f"Powerful institutional rotation into Cyber as an AI-proof software shelter, but short-term stretch is extreme ({one_m}){rate_note}{tape}. Avoid chasing extended breakouts; stage entries on 20-DMA pullbacks or pair **Long Cyber Platform Leaders vs. Short Legacy SaaS (`IGV`)**.",
        )
    if (cibr_sma200 is not None and cibr_sma200 < 0.0) or (cibr_vs_igv_1m is not None and cibr_vs_igv_1m <= -5.0):
        return (
            "MULTIPLE COMPRESSION / RISK-OFF",
            f"Cyber breaking below 200-DMA or lagging broad software{tape} — valuation de-rating / seat-compression pressure active. Focus strictly on high-FCF profitable consolidators (`FTNT`, `CHKP`, `PANW`).",
        )
    if (cibr_vs_igv_1m is not None and cibr_vs_igv_1m >= 4.0) and (cibr_sma200 is None or cibr_sma200 >= 0.0):
        return (
            "AI-SAFE-HAVEN LEADERSHIP",
            f"Cybersecurity cleanly outperforming broad software (`IGV`) without extreme overextension{tape} — constructive trend to press platform consolidators (`CRWD`, `PANW`, `ZS`, `NET`) and AI-data resilience (`RBRK`).",
        )
    if kev_velocity is not None and kev_velocity >= 1.35:
        return (
            "BREACH-DRIVEN DEMAND SPIKE",
            f"CISA KEV exploitation velocity running **{kev_velocity:.2f}x** 12M baseline (batch-adjusted){tape} — incident-response & emergency CISO budget catalyst (typically transmits to bookings with a 1-3 quarter lag).",
        )
    return (
        "SELECTIVE / PLATFORM DISPERSION",
        f"Balanced theme tape without extreme crowding{tape}. Favor Rule-of-40 platform consolidators with accelerating growth over point-solution laggards.",
    )


def build_pm_scorecard(ctx: dict[str, Any]) -> dict[str, Any]:
    """Nine-signal buy-side sizing scorecard. Each signal scores -2..+2 (threat telemetry capped at ±1)."""
    rows: list[tuple[str, str, int, str]] = []

    def add(name: str, live: str, score: int, why: str) -> None:
        rows.append((name, live, score, why))

    vs_igv, s200, s50 = ctx.get("cibr_vs_igv_1m"), ctx.get("cibr_sma200"), ctx.get("cibr_sma50")
    if s200 is not None and s200 < 0:
        sc = -2
    elif vs_igv is None:
        sc = 0
    else:
        sc = 2 if vs_igv >= 4 else (1 if vs_igv > 0 else (-1 if vs_igv > -5 else -2))
    add("Relative Strength & Trend", f"`CIBR` vs `IGV` {_f(vs_igv, '+.1f', '%')} 1M · {_f(s200, '+.1f', '%')} vs 200-DMA", sc, "Theme beta vs. software; trend filter")

    b50 = ctx.get("breadth_50")
    sc = 0 if b50 is None else (1 if b50 >= 75 else (-1 if b50 <= 40 else 0))
    add("Breadth", f"{_f(b50, '.0f', '%')} > 50-DMA · {_f(ctx.get('breadth_200'), '.0f', '%')} > 200-DMA", sc, "Narrow rallies fail first")

    g, r40 = ctx.get("med_growth"), ctx.get("med_rule40")
    if r40 is None:
        sc = 0
    elif r40 >= 40 and (g or 0) >= 15:
        sc = 2
    elif r40 >= 30:
        sc = 1
    elif r40 < 20:
        sc = -1
    else:
        sc = 0
    add("Fundamental Momentum", f"Med Sales Growth {_f(g, '.1f', '%')} · Med Rule of 40 {_f(r40, '.0f')}", sc, "Multiples follow growth durability")

    eg = ctx.get("med_evs_to_growth")
    sc = 0 if eg is None else (1 if eg <= 0.5 else (0 if eg <= 1.0 else (-1 if eg <= 1.5 else -2)))
    add("Valuation vs. Growth", f"Med EV/Sales ÷ Growth {_f(eg, '.2f', 'x')} · Med P/S {_f(ctx.get('med_ps'), '.1f', 'x')}", sc, "Growth-adjusted multiple; >1.0x = paying up")

    tu = ctx.get("med_tgt_upside")
    sc = 0 if tu is None else (1 if tu >= 15 else (0 if tu >= 0 else (-1 if tu >= -5 else -2)))
    add("Price vs. Sell-Side Targets", f"Median {_f(tu, '+.1f', '%')} to mean target · {ctx.get('n_above_target', 0)}/{ctx.get('n_with_target', 0)} above target", sc, "Price running ahead of estimates")

    rsi = ctx.get("med_rsi")
    if (s50 is not None and s50 >= 15) or (rsi is not None and rsi >= 70):
        sc = -2
    elif (s50 is not None and s50 >= 8) or (rsi is not None and rsi >= 65):
        sc = -1
    elif s50 is not None and s50 < 0 and (s200 or 0) > 0:
        sc = 1
    else:
        sc = 0
    add("Extension / Crowding", f"`CIBR` {_f(s50, '+.1f', '%')} vs 50-DMA · Med RSI {_f(rsi, '.0f')} · {_f(ctx.get('pct_rsi_70'), '.0f', '%')} RSI≥70", sc, "Mean-reversion risk on adds")

    kv, rv = ctx.get("kev_cluster_velocity"), ctx.get("ransom_velocity")
    hot = sum(1 for v in (kv, rv) if v is not None and v >= 1.25)
    cold = sum(1 for v in (kv, rv) if v is not None and v < 0.8)
    sc = 1 if hot >= 1 else (-1 if cold >= 2 else 0)
    add("Threat Demand (lagging)", f"KEV batch-adj {_f(kv, '.2f', 'x')} · Ransomware victims {_f(rv, '.2f', 'x')}", sc, "Budget tailwind, 1-3Q lag; low weight")

    rev = ctx.get("med_rev_chg")
    if rev is None:
        sc, live = 0, "Building history (needs ≥28D of comps snapshots)"
    else:
        sc = 2 if rev >= 2 else (1 if rev > 0 else (-2 if rev <= -2 else -1))
        live = f"Med implied Fwd EPS 4W Δ {rev:+.1f}%"
    add("Estimate Revisions (proxy)", live, sc, "Revisions drive multiple sustainability")

    r10, r10c, pos = ctx.get("real_10y"), ctx.get("real_10y_chg_4w"), str(ctx.get("positioning_regime") or "")
    pos_pm_sc = ctx.get("positioning_pm_score")
    pos_pm_call = str(ctx.get("positioning_pm_call") or "")
    macro_stale = bool(ctx.get("macro_stale"))
    pos_stale = bool(ctx.get("positioning_stale"))
    sc = 0
    if r10 is not None and r10 >= REAL_10Y_STRESS_PCT:
        sc -= 1
    if r10c is not None and r10c >= 0.20:
        sc -= 1
    if (
        re.search(r"MECHANICAL|FLUSH|CROWDED|AIR-POCKET|FRAGILE|CLIFF|RISK-OFF|DELEVER|LIQUIDATION|MAX DEFENSIVE", pos, re.I)
        or (pos_pm_sc is not None and pos_pm_sc <= -10)
        or "MAX DEFENSIVE" in pos_pm_call.upper()
    ):
        sc -= 1
    if r10 is not None and r10 < 1.75 and (r10c or 0) < 0:
        sc += 1
    sc = max(-2, min(2, sc))
    pos_disp = "STALE >7d" if pos_stale else (pos or "n/a")
    r10_disp = "STALE >7d" if macro_stale else _f(r10, ".2f", "%")
    add("Macro Discount Rate & Positioning", f"10Y Real {r10_disp} ({_f(r10c, '+.2f', 'pp')} 4W) · Positioning `{pos_disp}`", sc, "Long-duration equity sensitivity / macro veto")

    total = sum(r[2] for r in rows)
    core_missing = all(v is None for v in (vs_igv, s200, b50, r40, eg, rsi))
    if core_missing:
        call = "HOLD / VERIFY CYBER FEEDS"
    elif total >= 5:
        call = "OVERWEIGHT / PRESS"
    elif total >= 2:
        call = "CONSTRUCTIVE / HOLD CORE, ADD ON DIPS"
    elif total >= -1:
        call = "NEUTRAL / NO NEW GROSS — TRIM EXTENDED"
    else:
        call = "UNDERWEIGHT / DE-GROSS"

    if not core_missing and call != "UNDERWEIGHT / DE-GROSS":
        if ctx.get("regime") == "PARABOLIC / CROWDED BREAKOUT" and ("OVERWEIGHT" in call or "CONSTRUCTIVE" in call):
            call = "NEUTRAL / NO NEW GROSS — TRIM EXTENDED"
        elif (macro_stale or pos_stale) and ("OVERWEIGHT" in call or "CONSTRUCTIVE" in call):
            call = "NEUTRAL / NO NEW GROSS — STALE MACRO CSV"
    return {"rows": rows, "total": total, "max": 14, "call": call}


# --------------------------------------------------------------------------------------
# 8. History & SVG
# --------------------------------------------------------------------------------------
def update_history_csv(history_path: Path, row: dict[str, Any]) -> list[dict[str, str]]:
    """Idempotently upsert today's row in data/cybersecurity-history.csv."""
    return _upsert_rows(history_path, HISTORY_COLUMNS, [row], ("date",))



# --------------------------------------------------------------------------------------
# 9. Markdown
# --------------------------------------------------------------------------------------
COVERAGE_BOUNDARY = [
    "**Bookings quality:** billings, cRPO, ARR net-new, NRR and gross retention only surface quarterly in earnings — the single biggest driver of cyber multiples is invisible day-to-day.",
    "**Consensus revisions:** FactSet/Visible Alpha revenue & FCF revisions are paywalled; the implied Fwd EPS (price ÷ Fwd P/E) series here is a proxy that also moves with price when Finviz refreshes estimates late.",
    "**CISO budgets & pricing:** Gartner/IDC spend surveys, channel checks, discounting and Microsoft E5 / Google-Wiz bundling pressure are not observable in free feeds.",
    "**Crowding & flows:** prime-brokerage hedge-fund crowding (GS/MS VIP baskets), ETF creation/redemption flows, stock borrow fees and options skew/0DTE dealer gamma are not captured.",
    "**Threat telemetry limits:** KEV adds reflect CISA triage cadence (batch dumps, backlog CVEs) and leak-site postings include re-posts and fake claims; neither maps one-for-one to vendor bookings.",
]


def _cyber_call_rank(call: str) -> int | None:
    """Map cybersecurity PM sizing call strings to ordinal risk-on ranks for hysteresis confirmation."""
    c = (call or "").upper()
    if "HOLD / VERIFY" in c:
        return None
    if "UNDERWEIGHT" in c:
        return 0
    if "NEUTRAL" in c:
        return 1
    if "CONSTRUCTIVE" in c:
        return 2
    if "OVERWEIGHT" in c:
        return 3
    return None


_CYBER_HYSTERESIS_POLICY = HysteresisPolicy(
    directive_col="pm_call",
    score_col="pm_score",
    band_cutoffs={3: 5.0, 2: 2.0, 1: -1.0},
    date_cols=("date",),
    confirm_sessions=2,
    freeze_suffix=" (no net-new gross adds until confirmed)",
    unavailable_note="`FAST DE-RISK (T+0)` (feeds unavailable — hold prior cap, freeze adds)",
)


def build_coverage_boundary() -> list[str]:
    """Build Coverage Boundary disclosure (kept in monitor script for verify_gates.py detection)."""
    lines = ["### 7. Coverage Boundary — What Free Data Cannot See"]
    for b in COVERAGE_BOUNDARY:
        lines.append(f"- {b}")
    return lines


def _make_render_deps() -> CyberRenderDeps:
    """Bind universe constants and Coverage Boundary for acyclic rendering."""
    return CyberRenderDeps(
        theme_etfs=THEME_ETFS,
        cyber_universe=CYBER_UNIVERSE,
        build_coverage_boundary=build_coverage_boundary,
    )


def build_markdown(
    etfs: dict[str, dict[str, str]],
    stocks: dict[str, dict[str, str]],
    kev: dict[str, Any] | None,
    sec: Any,
    macro_rates: dict[str, float | None],
    news: list[dict[str, Any]],
    now_utc: dt.datetime,
    chart_url: str = "",
    ransomware: dict[str, Any] | None = None,
    revisions: dict[str, dict[str, Any]] | None = None,
    positioning: dict[str, Any] | None = None,
    prior_history_rows: list[dict[str, str]] | None = None,
    eps_pe_quadrants: dict[str, Any] | None = None,
) -> tuple[str, dict[str, Any]]:
    now_hkt = now_utc.astimezone(HKT)
    ref_date = now_hkt.date()
    sec_n = _normalize_sec(sec)
    revisions = revisions or {}
    positioning = positioning or {}

    cibr = etfs.get("CIBR") or {}
    hack = etfs.get("HACK") or {}
    bug = etfs.get("BUG") or {}
    igv = etfs.get("IGV") or {}
    qqq = etfs.get("QQQ") or {}

    cibr_1m = _parse_float(cibr.get("perf4w"))
    cibr_ytd = _parse_float(cibr.get("perfYtd"))
    cibr_sma200 = _parse_float(cibr.get("sma200"))
    cibr_sma50 = _parse_float(cibr.get("sma50"))
    hack_1m = _parse_float(hack.get("perf4w"))
    bug_1m = _parse_float(bug.get("perf4w"))
    igv_1m = _parse_float(igv.get("perf4w"))
    igv_ytd = _parse_float(igv.get("perfYtd"))
    qqq_1m = _parse_float(qqq.get("perf4w"))

    cibr_vs_igv_1m = round(cibr_1m - igv_1m, 2) if (cibr_1m is not None and igv_1m is not None) else None
    cibr_vs_igv_ytd = round(cibr_ytd - igv_ytd, 2) if (cibr_ytd is not None and igv_ytd is not None) else None
    cibr_vs_qqq_1m = round(cibr_1m - qqq_1m, 2) if (cibr_1m is not None and qqq_1m is not None) else None

    u = compute_universe_stats(stocks, ref_date)
    med_ps, med_fpe, med_gm, med_rsi = u["med_ps"], u["med_fpe"], u["med_gm"], u["med_rsi"]
    med_rev = _median([r["fwd_eps_chg"] for r in revisions.values() if r.get("fwd_eps_chg") is not None])
    trig = etf_trigger_levels(cibr)

    real_10y = macro_rates.get("real_10y")
    us10y = macro_rates.get("us10y")
    real_chg = macro_rates.get("real_10y_chg_4w")

    sec105_30 = _within(sec_n["item105"], ref_date, 30)
    sec105_90 = sec_n["item105"]
    sec801_30 = _within(sec_n["item801"], ref_date, 30)

    kev_adj = kev.get("cluster_velocity", kev["velocity_ratio"]) if kev else None
    regime, stance = classify_cyber_regime(
        cibr_1m, cibr_vs_igv_1m, cibr_sma200, med_ps, med_rsi, kev_adj, real_10y,
        breadth_50=u["breadth_50"], med_tgt_upside=u["med_tgt_upside"],
    )
    score = build_pm_scorecard(
        {
            "cibr_vs_igv_1m": cibr_vs_igv_1m, "cibr_sma200": cibr_sma200, "cibr_sma50": cibr_sma50,
            "breadth_50": u["breadth_50"], "breadth_200": u["breadth_200"], "med_growth": u["med_growth"],
            "med_rule40": u["med_rule40"], "med_evs_to_growth": u["med_evs_to_growth"], "med_ps": med_ps,
            "med_tgt_upside": u["med_tgt_upside"], "n_above_target": u["n_above_target"], "n_with_target": u["n_with_target"],
            "med_rsi": med_rsi, "pct_rsi_70": u["pct_rsi_70"], "kev_cluster_velocity": kev_adj,
            "ransom_velocity": (ransomware or {}).get("velocity"), "med_rev_chg": med_rev, "real_10y": real_10y,
            "real_10y_chg_4w": real_chg, "positioning_regime": positioning.get("regime"),
            "positioning_pm_score": positioning.get("pm_score"),
            "positioning_pm_call": positioning.get("pm_call"),
            "macro_stale": bool(macro_rates.get("stale")),
            "positioning_stale": bool(positioning.get("stale")),
            "regime": regime,
        }
    )

    hist_date = now_hkt.strftime("%Y-%m-%d")
    fast_dr = (
        regime in ("DATA UNAVAILABLE", "MULTIPLE COMPRESSION / RISK-OFF", "PARABOLIC / CROWDED BREAKOUT")
        or bool(macro_rates.get("stale"))
        or bool(positioning.get("stale"))
    )
    hysteresis_note = replay_hysteresis_note(
        prior_history_rows,
        session_date=hist_date,
        current_directive=score["call"],
        current_score=float(score["total"]),
        rank_fn=_cyber_call_rank,
        policy=_CYBER_HYSTERESIS_POLICY,
        fast_derisk=fast_dr,
        suppress_freeze_suffix=fast_dr,
        unavailable=bool(regime == "DATA UNAVAILABLE" or "HOLD / VERIFY" in score["call"].upper()),
    )

    report_ctx = CyberReportContext(
        now_hkt=now_hkt, regime=regime, stance=stance, score=score, trig=trig,
        cibr_1m=cibr_1m, cibr_vs_igv_1m=cibr_vs_igv_1m, cibr_vs_igv_ytd=cibr_vs_igv_ytd,
        cibr_vs_qqq_1m=cibr_vs_qqq_1m, cibr_sma50=cibr_sma50, hack=hack, bug=bug, u=u,
        med_rev=med_rev, real_10y=real_10y, us10y=us10y, real_chg=real_chg,
        kev=kev, ransomware=ransomware, sec105_30=sec105_30, sec105_90=sec105_90,
        sec801_30=sec801_30, positioning=positioning, chart_url=chart_url,
        hysteresis_note=hysteresis_note, eps_pe_quadrants=eps_pe_quadrants,
    )
    md = render_cyber_markdown(
        report_ctx,
        _make_render_deps(),
        etfs=etfs,
        stocks=stocks,
        revisions=revisions,
        sec_n=sec_n,
        news=news,
        igv_1m=igv_1m,
        igv_ytd=igv_ytd,
        ref_date=ref_date,
    )

    hist_row = {
        "date": hist_date,
        "cibr_price": cibr.get("price", ""),
        "cibr_1m_pct": f"{cibr_1m:.2f}" if cibr_1m is not None else "",
        "hack_1m_pct": f"{hack_1m:.2f}" if hack_1m is not None else "",
        "bug_1m_pct": f"{bug_1m:.2f}" if bug_1m is not None else "",
        "igv_1m_pct": f"{igv_1m:.2f}" if igv_1m is not None else "",
        "cibr_vs_igv_1m": f"{cibr_vs_igv_1m:.2f}" if cibr_vs_igv_1m is not None else "",
        "cibr_vs_igv_ytd": f"{cibr_vs_igv_ytd:.2f}" if cibr_vs_igv_ytd is not None else "",
        "med_ps": f"{med_ps:.1f}" if med_ps is not None else "",
        "med_fwd_pe": f"{med_fpe:.1f}" if med_fpe is not None else "",
        "med_gross_margin": f"{med_gm:.1f}" if med_gm is not None else "",
        "med_rsi": f"{med_rsi:.1f}" if med_rsi is not None else "",
        "kev_7d": str(kev["count_7d"]) if kev else "",
        "kev_30d": str(kev["count_30d"]) if kev else "",
        "kev_12m_avg": f"{kev['avg_monthly_12m']:.1f}" if kev else "",
        "sec_105_30d": str(len(sec105_30)),
        "real_10y": f"{real_10y:.2f}" if real_10y is not None else "",
        "regime": regime,
        "kev_velocity_raw": f"{kev['velocity_ratio']:.2f}" if kev else "",
        "kev_velocity_adj": f"{kev.get('cluster_velocity', 0):.2f}" if kev else "",
        "kev_fresh_30d": str(kev.get("fresh_30d", "")) if kev else "",
        "kev_edge_30d": str(kev.get("edge_30d", "")) if kev else "",
        "ransom_victims_30d": str(ransomware["count_30d"]) if ransomware else "",
        "ransom_velocity": _f((ransomware or {}).get("velocity"), ".2f", dash=""),
        "sec_801_30d": str(len(sec801_30)),
        "med_sales_growth": _f(u["med_growth"], ".1f", dash=""),
        "med_rule40": _f(u["med_rule40"], ".1f", dash=""),
        "med_evs_to_growth": _f(u["med_evs_to_growth"], ".2f", dash=""),
        "med_tgt_upside": _f(u["med_tgt_upside"], ".1f", dash=""),
        "breadth_50d": _f(u["breadth_50"], ".0f", dash=""),
        "cibr_vs_sma50": _f(cibr_sma50, ".2f", dash=""),
        "pm_score": str(score["total"]),
        "pm_call": score["call"],
    }
    return md, hist_row


@dataclass(frozen=True)
class CybersecurityConfig:
    """Runtime configuration for one Cybersecurity theme monitor execution."""

    output_path: str | None = None
    history_path: str = ""
    comps_history_path: str = ""
    ransomware_cache_path: str = ""
    chart_path: str = ""
    chart_url: str = ""
    fedwatch_csv_path: str = "data/fedwatch-history.csv"
    positioning_csv_path: str = "data/positioning-history.csv"
    tauric_api_key: str = ""


def config_from_env(
    *,
    output_path: str | None = None,
    history_path: str = "",
    comps_history_path: str = "",
    ransomware_cache_path: str = "",
    chart_path: str = "",
    chart_url: str = "",
    fedwatch_csv_path: str = "data/fedwatch-history.csv",
    positioning_csv_path: str = "data/positioning-history.csv",
    tauric_api_key: str | None = None,
) -> CybersecurityConfig:
    """Build CybersecurityConfig from CLI flags and environment."""
    t_key = (
        tauric_api_key.strip()
        if tauric_api_key is not None
        else os.getenv("TAURIC_API_KEY", TAURIC_API_KEY).strip()
    )
    return CybersecurityConfig(
        output_path=output_path,
        history_path=history_path,
        comps_history_path=comps_history_path,
        ransomware_cache_path=ransomware_cache_path,
        chart_path=chart_path,
        chart_url=chart_url,
        fedwatch_csv_path=fedwatch_csv_path,
        positioning_csv_path=positioning_csv_path,
        tauric_api_key=t_key,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Daily Institutional Cybersecurity Theme Monitor")
    parser.add_argument("--output", "-o", help="Write Markdown report to file")
    parser.add_argument("--history", default="", help="Optional CSV history path (e.g. data/cybersecurity-history.csv)")
    parser.add_argument("--comps-history", default="", help="Optional per-ticker comps snapshot CSV for revision tracking (e.g. data/cybersecurity-comps-history.csv)")
    parser.add_argument("--ransomware-cache", default="", help="Optional monthly ransomware victim count cache CSV (e.g. data/cybersecurity-ransomware-monthly.csv)")
    parser.add_argument("--chart", default="", help="Optional SVG trend chart path (e.g. data/cybersecurity-trend.svg)")
    parser.add_argument("--chart-url", default="", help="Public SVG URL to embed in Markdown")
    parser.add_argument("--fedwatch-csv", default="data/fedwatch-history.csv", help="Path to fedwatch history CSV for 10Y real yield cross-link")
    parser.add_argument("--positioning-csv", default="data/positioning-history.csv", help="Path to positioning history CSV for macro-veto cross-link")
    args = parser.parse_args()

    cfg = config_from_env(
        output_path=args.output,
        history_path=args.history,
        comps_history_path=args.comps_history,
        ransomware_cache_path=args.ransomware_cache,
        chart_path=args.chart,
        chart_url=args.chart_url,
        fedwatch_csv_path=args.fedwatch_csv,
        positioning_csv_path=args.positioning_csv,
    )
    now_utc = dt.datetime.now(dt.timezone.utc)
    hkt_today = now_utc.astimezone(HKT).date()
    mkt_date = us_market_date(now_utc)

    fetched = run_parallel(
        {
            "market": lambda: fetch_cyber_market_data(tauric_api_key=cfg.tauric_api_key),
            "kev": lambda: fetch_cisa_kev(hkt_today),
            "ransomware": lambda: fetch_ransomware(
                hkt_today, Path(cfg.ransomware_cache_path) if cfg.ransomware_cache_path else None
            ),
            "sec": lambda: fetch_sec_cyber_filings(hkt_today, lookback_days=90),
            "news": lambda: fetch_cyber_news(limit=7),
        },
        max_workers=5,
    )
    etfs, stocks = fetched["market"]
    kev = fetched["kev"]
    ransomware = fetched["ransomware"]
    sec = fetched["sec"]
    news = fetched["news"]
    macro_rates = read_latest_macro_rates(Path(cfg.fedwatch_csv_path), ref_date=mkt_date)
    positioning = read_latest_positioning(Path(cfg.positioning_csv_path), ref_date=mkt_date)

    revisions: dict[str, dict[str, Any]] = {}
    eps_pe_quadrants: dict[str, Any] | None = None
    if cfg.comps_history_path and stocks:
        rows = update_comps_history(Path(cfg.comps_history_path), hkt_today.isoformat(), stocks)
        revisions = compute_revisions(rows, hkt_today)
        eps_pe_quadrants = compute_universe_quadrants(rows, hkt_today)

    prior_history_rows: list[dict[str, str]] = []
    if cfg.history_path and Path(cfg.history_path).exists():
        prior_by_date = load_csv_by_date(Path(cfg.history_path), "date")
        prior_history_rows = [prior_by_date[d] for d in sorted(prior_by_date.keys())]

    if cfg.chart_path:
        render_cyber_svg(kev, etfs, Path(cfg.chart_path), ransomware=ransomware)

    md, hist_row = build_markdown(
        etfs=etfs,
        stocks=stocks,
        kev=kev,
        sec=sec,
        macro_rates=macro_rates,
        news=news,
        now_utc=now_utc,
        chart_url=cfg.chart_url,
        ransomware=ransomware,
        revisions=revisions,
        positioning=positioning,
        prior_history_rows=prior_history_rows,
        eps_pe_quadrants=eps_pe_quadrants,
    )

    if cfg.history_path:
        update_history_csv(Path(cfg.history_path), hist_row)

    emit_report_output(md, cfg.output_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
