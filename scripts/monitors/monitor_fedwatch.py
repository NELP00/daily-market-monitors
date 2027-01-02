#!/usr/bin/env python3
"""Daily Institutional FedWatch, US Rates, Real Yields & Liquidity Plumbing Monitor.

Uses locked Python 3.12 runtime dependencies via `scripts/common/` (`httpx`, `tenacity`, `pydantic`, `beautifulsoup4`, `jinja2`).
Free official public data sources:
  1. Kalshi CFTC-regulated FOMC markets (KXFEDDECISION) — meeting odds, implied path & book liquidity
  2. Polymarket Gamma API (public-search, no key) — live cross-venue FOMC probability & volume check
  3. U.S. Treasury Nominal Yield Curve CSV (home.treasury.gov) — 1M to 30Y nominal yields, 1W/1M moves & curve shape
  4. U.S. Treasury Real Yield Curve (TIPS) CSV (home.treasury.gov) — 5Y/10Y/30Y real yields, breakevens & 5Y5Y fwd
  5. Federal Reserve Bank of New York Markets API (markets.newyorkfed.org) — EFFR, Target Range, SOFR & ON RRP
  6. Finviz Batch Screener — Portfolio rates-transmission tape (MBB, TLT, TIP, ITB, UUP, RKT, NBIS, BE)
  7. Google News RSS — Filtered Federal Reserve / FOMC / Treasury rates headlines
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts.common.adapters.finviz import fetch_finviz_screener_views
from scripts.common.adapters.kalshi import fetch_kalshi_macro_expectations as _kalshi_fetch_macro_expectations
from scripts.common.adapters.rss import build_google_news_rss_url, parse_rss_feed
from scripts.common.core_analysis.macro_plumbing import (
    evaluate_long_end_and_fci_impulse,
    evaluate_repo_funding_stress,
)
from scripts.common.core_analysis.move import MoveRegime, classify_move_regime
from scripts.common.core_analysis.parsing import parse_float as _common_parse_float
from scripts.common.core_analysis.thresholds import (
    CCC_OAS_DISTRESSED_BP,
    CROSS_CONTEXT_MAX_AGE_DAYS,
    CRWV_CDS_ACUTE_BP,
    HYPERSCALER_BOND_CONTAGION_BP,
    ORCL_CDS_ACUTE_BP,
    REAL_10Y_STRESS_PCT,
    US10Y_SHOCK_PCT,
)
from scripts.common.core_analysis.time_utils import HKT, iso_date_age_days, us_market_date
from scripts.common.io.csv_history import load_csv_by_date, write_csv_rows
from scripts.common.io.monitor_io import dispatch_webhook_safe, emit_report_output
from scripts.common.tauric.client import TAURIC_MAX_BYTES, fetch_tauric_move_series, parse_tauric_http_error
from scripts.common.tauric.client import tauric_http_get as _common_tauric_http_get
from scripts.common.tauric.feeds import fetch_tauric_ohlcv_tape, parse_tauric_move_bars
from scripts.common.transport.concurrency import collect_feeds_parallel
from scripts.common.transport.errors import is_http_auth_or_blocked
from scripts.common.transport.feed_state import classify_fetch_error as _common_classify_fetch_error
from scripts.common.transport.feed_state import make_feed_state, render_feed_provenance_markdown
from scripts.common.transport.http import http_get_bytes as _common_http_get_bytes
from scripts.common.transport.http import send_webhook as _common_send_webhook
from scripts.monitors.fedwatch.fomc import (
    FedWatchFomcDeps,
    compare_venue_odds,
)
from scripts.monitors.fedwatch.fomc import fetch_fomc_probabilities as _fomc_fetch_fomc_probabilities
from scripts.monitors.fedwatch.fomc import fetch_polymarket_fomc_odds as _fomc_fetch_polymarket_fomc_odds
from scripts.monitors.fedwatch.fomc import parse_polymarket_fomc_payload as parse_polymarket_fomc_payload
from scripts.monitors.fedwatch.rates import FedWatchRatesDeps
from scripts.monitors.fedwatch.rates import classify_curve_move as classify_curve_move
from scripts.monitors.fedwatch.rates import fetch_fred_iorb_and_nfci as _rates_fetch_fred_iorb_and_nfci
from scripts.monitors.fedwatch.rates import fetch_nyfed_plumbing as _rates_fetch_nyfed_plumbing
from scripts.monitors.fedwatch.rates import fetch_treasury_curves as _rates_fetch_treasury_curves
from scripts.monitors.fedwatch.render import (
    FedWatchRenderDeps,
    FedWatchReportContext,
    render_fedwatch_markdown,
)
from scripts.monitors.fedwatch.render import render_rates_svg as render_rates_svg

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
TAURIC_API_KEY = os.getenv("TAURIC_API_KEY", "").strip()


RATES_ETFS: list[tuple[str, str, str]] = [
    ("MBB", "Agency MBS ETF", "Mortgage Spread / RKT Refi Channel"),
    ("TLT", "20Y+ Treasury ETF", "Long Duration & Bond Vol (MOVE Proxy)"),
    ("TIP", "TIPS Bond ETF", "Real-Yield / Inflation Demand"),
    ("ITB", "US Homebuilders", "Housing Rate-Sensitivity Beta"),
    ("UUP", "US Dollar Index", "FX / Global Financial Conditions"),
]

RATES_STOCKS: list[tuple[str, str, str]] = [
    ("RKT", "Rocket Companies", "Direct Mortgage / Refi Watchlist Beta"),
    ("NBIS", "Nebius Group", "Long-Duration AI Equity Watchlist"),
    ("BE", "Bloom Energy", "CapEx / Rate-Sensitive AI Power Beta"),
]

HISTORY_COLUMNS = [
    "date",
    "us2y",
    "us5y",
    "us10y",
    "us30y",
    "spread_2s10s_bp",
    "real_5y",
    "real_10y",
    "real_30y",
    "be_5y",
    "be_10y",
    "fwd_5y5y",
    "effr",
    "sofr",
    "rrp_bn",
    "implied_terminal",
    "regime",
    "recession_prob_pct",
    "cpi_yoy_implied",
    "nfp_implied_k",
    "u3_implied",
    # Phase 5 (P2.1): calendar-adjusted SOFR-IORB & Chicago Fed NFCI (append-only)
    "iorb",
    "sofr_iorb_bp",
    "nfci",
    "nfci_13w_chg",
]

NOISE_HEADLINE_SUBSTRINGS = (
    "no precious metals",
    "market report on friday",
    "market report on monday",
    "bitcoin",
    "dogecoin",
    "shiba",
    "meme coin",
)

FEED_PROVENANCE_ORDER = (
    "kalshi_fomc",
    "kalshi_macro",
    "polymarket_fomc",
    "treasury_curves",
    "nyfed_plumbing",
    "fred_plumbing_fci",
    "tauric_move",
    "finviz_tape",
    "fed_news",
)


def _classify_fetch_error(exc: Exception) -> tuple[str, bool]:
    """Classify an upstream fetch/parse exception into (reason, retryable)."""
    return _common_classify_fetch_error(exc, style="standard")


def http_get(url: str, timeout: int = 16, max_bytes: int | None = None) -> bytes:
    is_fred = "fred.stlouisfed.org" in url
    return _common_http_get_bytes(
        url,
        timeout=timeout,
        max_bytes=max_bytes,
        user_agent="DailyMarketMonitors/1.0 (+https://github.com/NELP00/daily-market-monitors)" if is_fred else USER_AGENT,
        accept="text/csv, */*" if is_fred else "application/json, application/xml, text/xml, text/csv, */*",
    )


def _parse_float(val: Any) -> float | None:
    return _common_parse_float(val, strip_tokens=(",", "$", "%"))


def _make_fomc_deps() -> FedWatchFomcDeps:
    """Bind HTTP transport and error classification at call time so test mocks intercept calls."""
    return FedWatchFomcDeps(http_get=http_get, classify_fetch_error=_classify_fetch_error)


def fetch_fomc_probabilities(
    max_meetings: int = 8,
    *,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Fetch upcoming FOMC meeting rate decision probabilities & book liquidity from Kalshi."""
    return _fomc_fetch_fomc_probabilities(
        max_meetings=max_meetings, deps=_make_fomc_deps(), feed_states=feed_states
    )


def fetch_polymarket_fomc_odds(
    max_meetings: int = 8,
    *,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Fetch live open FOMC decision odds from Polymarket's public Gamma API (no key)."""
    return _fomc_fetch_polymarket_fomc_odds(
        max_meetings=max_meetings, deps=_make_fomc_deps(), feed_states=feed_states
    )


def fetch_kalshi_macro_odds(
    now_utc: dt.datetime,
    *,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Fetch the 5 liquid Kalshi macro expectations feeds (recession, CPI YoY/MoM, NFP, U-3)."""
    return _kalshi_fetch_macro_expectations(
        now_utc=now_utc,
        http_get=http_get,
        classify_fetch_error=_classify_fetch_error,
        feed_states=feed_states,
    )


def _make_rates_deps() -> FedWatchRatesDeps:
    """Bind HTTP transport and error classification at call time for rates adapters."""
    return FedWatchRatesDeps(http_get=http_get, classify_fetch_error=_classify_fetch_error)


def fetch_treasury_curves(
    now_utc: dt.datetime,
    *,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Fetch official U.S. Treasury Nominal + Real (TIPS) curves, breakevens, 1W/1M moves & 60D history."""
    return _rates_fetch_treasury_curves(now_utc, deps=_make_rates_deps(), feed_states=feed_states)


def fetch_nyfed_plumbing(
    *,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Fetch official NY Fed EFFR, Target Range, SOFR, and ON RRP balance."""
    return _rates_fetch_nyfed_plumbing(deps=_make_rates_deps(), feed_states=feed_states)


def fetch_fred_iorb_and_nfci(
    *,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Fetch official $0 FRED IORB and Chicago Fed NFCI series."""
    return _rates_fetch_fred_iorb_and_nfci(deps=_make_rates_deps(), feed_states=feed_states)


def _fetch_finviz_batch(tickers: list[str]) -> dict[str, dict[str, str]]:
    """Fetch performance, SMA200, and volatility from Finviz (keep ETFs and stocks separated)."""
    return fetch_finviz_screener_views(
        tickers,
        ("141", "171"),
        fetch_html=lambda url: http_get(url, timeout=16).decode("utf-8", errors="replace"),
        keep_keys=("price", "change", "perf1w", "perf4w", "perfYtd", "sma200", "volatility1w", "volatility4w"),
        delay_sec=0.35,
    )


def fetch_rates_transmission_tape(
    *,
    tauric_api_key: str = "",
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, dict[str, str]]:
    """Fetch rates-sensitive ETFs & watchlist stocks via separated Finviz batches with Tauric OHLCV ETF fallback."""
    merged: dict[str, dict[str, str]] = {}
    errors: list[tuple[str, str, bool]] = []
    expected_total = len(RATES_ETFS) + len(RATES_STOCKS)
    etf_tickers = [t for t, _, _ in RATES_ETFS]
    for grp, tks in (
        ("etfs", etf_tickers),
        ("stocks", [t for t, _, _ in RATES_STOCKS]),
    ):
        try:
            merged.update(_fetch_finviz_batch(tks))
        except Exception as exc:
            print(f"[warn] Finviz {grp} rates tape unavailable: {exc}", file=sys.stderr)
            r, ret = _classify_fetch_error(exc)
            errors.append((grp, r, ret))
            if is_http_auth_or_blocked(exc):
                break
    missing_etfs = [t for t in etf_tickers if t not in merged]
    tauric_filled: list[str] = []
    if missing_etfs and (tauric_api_key or "").strip():
        t_tape, t_errs = fetch_tauric_ohlcv_tape(
            missing_etfs,
            tauric_api_key,
            tauric_get=tauric_http_get,
            classify_error=parse_tauric_http_error,
        )
        for tk, row in t_tape.items():
            merged[tk] = row
            tauric_filled.append(tk)
        if t_errs:
            print(f"[warn] Tauric OHLCV ETF fallback gaps: {t_errs}", file=sys.stderr)
    if feed_states is not None:
        fallback_note = f" (Tauric OHLCV ETF fallback: {','.join(tauric_filled)})" if tauric_filled else ""
        if len(merged) == expected_total and not errors:
            feed_states["finviz_tape"] = make_feed_state(
                "Finviz (`Rates ETF + Stock Batch`)",
                "ok",
                as_of="live",
                detail=f"{len(merged)}/{expected_total} tickers{fallback_note}",
            )
        elif merged:
            err_s = "; ".join(f"{g}: {r}" for g, r, _ in errors) if errors else f"{expected_total - len(merged)} missing"
            feed_states["finviz_tape"] = make_feed_state(
                "Finviz (`Rates ETF + Stock Batch`)",
                "degraded",
                as_of="live" if not tauric_filled else "mixed",
                reason=err_s,
                retryable=any(ret for _, _, ret in errors),
                detail=f"{len(merged)}/{expected_total} tickers{fallback_note}",
            )
        else:
            err_s = "; ".join(f"{g}: {r}" for g, r, _ in errors) if errors else "empty_response"
            feed_states["finviz_tape"] = make_feed_state(
                "Finviz (`Rates ETF + Stock Batch`)",
                "unavailable",
                reason=err_s,
                retryable=any(ret for _, _, ret in errors) if errors else True,
            )
    return merged


def classify_rates_regime(
    us10y: float | None,
    real10y: float | None,
    be10y: float | None,
    fwd5y5y: float | None,
    peak_cum_bps: float | None,
    y2_mom_bp: float | None,
    *,
    move_spot: float | None = None,
    credit_stress: bool = False,
    recession_prob: float | None = None,
) -> tuple[str, str]:
    """Classify the institutional US rates regime and equity/mortgage stance."""
    if all(v is None for v in (us10y, real10y, be10y, fwd5y5y, peak_cum_bps, y2_mom_bp)):
        return (
            "DATA UNAVAILABLE",
            "Primary Treasury curve and Fed-path feeds were unavailable — hold duration/rate-sensitive adds until feeds recover.",
        )
    if (be10y is not None and be10y >= 2.60) or (fwd5y5y is not None and fwd5y5y >= 2.65):
        return (
            "INFLATION UNANCHORING",
            "Long-term inflation breakevens broke above 2.60% — Fed trapped hawkish; avoid adding duration (`RKT`, long-duration multiples) until inflation cools.",
        )
    if (us10y is not None and us10y >= US10Y_SHOCK_PCT) or (real10y is not None and real10y >= REAL_10Y_STRESS_PCT):
        return (
            "REAL-RATE SHOCK (5%+ UST)",
            "10Y nominal >= 5.0% and/or 10Y real yield >= 2.50% creates acute discount-rate compression on long-duration AI (`NBIS`, `BE`) and freezes `RKT` mortgage refis; wait for real yields to roll over before pressing duration.",
        )
    if (peak_cum_bps is not None and peak_cum_bps >= 20.0) or (y2_mom_bp is not None and y2_mom_bp >= 25.0):
        return (
            "HAWKISH REPRICING",
            "Front-end pricing active Fed hikes — headwind for housing/rate-sensitive equities (`RKT`) and multiple expansion.",
        )
    if peak_cum_bps is not None and peak_cum_bps <= -50.0:
        recession_cut = (
            credit_stress
            or (move_spot is not None and move_spot >= 115.0)
            or (recession_prob is not None and recession_prob >= 45.0)
            or (y2_mom_bp is not None and y2_mom_bp <= -40.0 and be10y is not None and be10y < 2.00)
        )
        if recession_cut:
            return (
                "EASING / RECESSIONARY FLIGHT-TO-SAFETY",
                "Market pricing >= 50 bps of cuts alongside falling breakevens, elevated recession odds, or bond/credit stress — mortgage rates may fall, but credit spreads and growth risk weigh on cyclical/high-beta equity (`RKT`, `NBIS`, `BE`).",
            )
        return (
            "EASING / CUT CYCLE",
            "Market pricing >= 50 bps of Fed cuts — major tailwind for `RKT` mortgage refi volumes if driven by disinflation rather than credit recession.",
        )
    if (
        (us10y is not None and us10y < 4.40)
        and (real10y is not None and real10y < 2.00)
        and not credit_stress
        and (move_spot is None or move_spot < 110.0)
        and (recession_prob is None or recession_prob < 35.0)
    ):
        return (
            "GOLDILOCKS / CONSTRUCTIVE",
            "Contained real yields (< 2.0%) and anchored breakevens — supportive discount-rate backdrop for `NBIS`, `BE`, and `RKT`.",
        )
    return (
        "RESTRICTIVE / HIGHER-FOR-LONGER",
        "Policy remains restrictive without acute 5% real-rate breakout; watch 10Y real yield and FOMC path for directional break.",
    )


def read_prior_credit_stress(
    csv_path: Path,
    *,
    ref_date: dt.date | None = None,
    max_age_days: int = CROSS_CONTEXT_MAX_AGE_DAYS,
) -> bool:
    """Return True if the latest fresh row of ai-credit-history.csv flags credit stress."""
    if not csv_path.exists():
        return False
    try:
        with csv_path.open("r", encoding="utf-8", newline="") as f:
            rows = [r for r in csv.DictReader(f) if (r.get("date") or "").strip()]
    except (OSError, csv.Error, ValueError):
        return False
    if not rows:
        return False
    latest = max(rows, key=lambda r: (r.get("date") or "").strip()[:10])
    d_str = (latest.get("date") or "").strip()[:10]
    if ref_date is not None:
        age = iso_date_age_days(d_str, ref_date, clamp_non_negative=True)
        if age is None or age > max_age_days:
            return False
    regime = (latest.get("stress_regime") or "").strip().upper()
    stage = (latest.get("transmission_stage") or "").strip().upper()
    if regime in ("ACUTE STRESS", "HYPERSCALER CONTAGION"):
        return True
    if stage == "SYSTEMIC HYPERSCALER CONTAGION":
        return True
    orcl = _common_parse_float(latest.get("orcl_5y_bp") or "")
    crwv = _common_parse_float(latest.get("crwv_5y_bp") or "")
    hyp = _common_parse_float(latest.get("hyperscaler_bond_5y_bp") or "")
    ccc = _common_parse_float(latest.get("tauric_ccc_oas_bp") or "")
    return (
        (orcl is not None and orcl >= ORCL_CDS_ACUTE_BP)
        or (crwv is not None and crwv >= CRWV_CDS_ACUTE_BP)
        or (hyp is not None and hyp >= HYPERSCALER_BOND_CONTAGION_BP)
        or (ccc is not None and ccc >= CCC_OAS_DISTRESSED_BP)
    )


def fetch_fed_news(
    limit: int = 6,
    *,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Fetch filtered Federal Reserve / FOMC / Treasury rates headlines."""
    query = '("Federal Reserve" OR "FOMC" OR "Treasury yield" OR "Fed rate") when:7d'
    url = build_google_news_rss_url(query)
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    try:
        entries = parse_rss_feed(http_get(url), default_source="Google News")
        for entry in entries:
            title, link, source, pub_dt = entry.title, entry.link, entry.source, entry.published
            low = title.lower()
            if any(noise in low for noise in NOISE_HEADLINE_SUBSTRINGS):
                continue
            norm = re.sub(r"[^a-z0-9]+", " ", low).strip()[:55]
            if title and link and norm not in seen:
                seen.add(norm)
                items.append({"title": title, "link": link, "source": source, "published": pub_dt})
        items.sort(key=lambda x: x["published"] or dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc), reverse=True)
        result = items[:limit]
        if feed_states is not None:
            if result:
                feed_states["fed_news"] = make_feed_state(
                    "Google News RSS (`Fed/FOMC`)",
                    "ok",
                    as_of="7d rolling",
                    detail=f"{len(result)} filtered headlines",
                )
            else:
                feed_states["fed_news"] = make_feed_state(
                    "Google News RSS (`Fed/FOMC`)",
                    "degraded",
                    as_of="7d rolling",
                    reason="no_matching_headlines",
                    retryable=False,
                    detail="0 filtered headlines in 7d window",
                )
        return result
    except Exception as exc:
        print(f"[warn] Fed news RSS unavailable: {exc}", file=sys.stderr)
        if feed_states is not None:
            reason, retryable = _classify_fetch_error(exc)
            feed_states["fed_news"] = make_feed_state(
                "Google News RSS (`Fed/FOMC`)",
                "unavailable",
                reason=reason,
                retryable=retryable,
            )
        return []


def update_history_csv(
    history_path: Path,
    series_60d: list[dict[str, Any]],
    latest_overlay: dict[str, Any],
) -> list[dict[str, str]]:
    """Upsert 60D UST nominal/real/breakeven history and today's NY Fed/Kalshi snapshot."""
    rows_by_date = load_csv_by_date(history_path, columns=HISTORY_COLUMNS)

    for pt in series_60d:
        d = pt["date"]
        rec = rows_by_date.get(d, {col: "" for col in HISTORY_COLUMNS})
        rec["date"] = d
        for k in ("us2y", "us5y", "us10y", "us30y", "real_5y", "real_10y", "real_30y", "be_5y", "be_10y", "fwd_5y5y"):
            if pt.get(k) is not None:
                rec[k] = f"{pt[k]:.2f}"
        if pt.get("spread_2s10s_bp") is not None:
            rec["spread_2s10s_bp"] = f"{pt['spread_2s10s_bp']:.1f}"
        rows_by_date[d] = rec

    if latest_overlay.get("date"):
        d = str(latest_overlay["date"])
        rec = rows_by_date.get(d, {col: "" for col in HISTORY_COLUMNS})
        rec["date"] = d
        for k, v in latest_overlay.items():
            if k in HISTORY_COLUMNS and v not in (None, ""):
                rec[k] = str(v)
        rows_by_date[d] = rec

    ordered = [rows_by_date[d] for d in sorted(rows_by_date.keys())]
    return write_csv_rows(history_path, HISTORY_COLUMNS, ordered)


def tauric_http_get(path: str, api_key: str, timeout: int = 18) -> bytes:
    """Fetch JSON bytes from api.tauric.ai using Bearer auth with a strict byte bound."""
    return _common_tauric_http_get(path, api_key, timeout=timeout, max_bytes=TAURIC_MAX_BYTES)


MOVE_REGIME_TEXT: dict[MoveRegime, str] = {
    MoveRegime.ACUTE: "**ACUTE RATES VOL (`MOVE ≥ 120`)** — widens MBS spreads (`MBB`/`RKT`) & pressures risk-parity duration",
    MoveRegime.ELEVATED: "**ELEVATED RATES VOL (`MOVE 100–120`)** — MBS spread & mortgage-rate headwind",
    MoveRegime.MODERATE: "Moderate rates volatility (`MOVE 85–100`) — manageable MBS spread backdrop",
    MoveRegime.CONTAINED: "Contained rates volatility (`MOVE < 85`) — constructive for MBS spreads once 10Y eases",
}


def parse_tauric_move_history(payload: Any) -> dict[str, Any]:
    """Parse Tauric /v1/series/us.volatility_index.move/history into MOVE rates-vol metrics."""
    parsed = parse_tauric_move_bars(payload)
    spot = parsed["spot"]
    read = MOVE_REGIME_TEXT[classify_move_regime(spot)]
    return {
        "date": parsed["date"],
        "spot": spot,
        "chg_1w": parsed["chg_1w"],
        "chg_1m": parsed["chg_1m"],
        "pct_60d": parsed["pct_60d"],
        "bars": parsed["bars"],
        "read": read,
    }


def fetch_tauric_move(
    api_key: str,
    *,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Fetch ICE BofA MOVE Index + 60D history from Tauric API (optional via TAURIC_API_KEY)."""
    return fetch_tauric_move_series(
        api_key,
        parse_fn=parse_tauric_move_history,
        tauric_get=tauric_http_get,
        classify_error=parse_tauric_http_error,
        feed_states=feed_states,
    )


def _derive_default_feed_states(
    meetings: list[dict[str, Any]],
    polymarket: list[dict[str, Any]],
    treasury: dict[str, Any] | None,
    plumbing: dict[str, Any],
    tape: dict[str, dict[str, str]],
    news: list[dict[str, Any]],
    move_data: dict[str, Any] | None = None,
    macro_odds: dict[str, Any] | None = None,
) -> dict[str, dict[str, Any]]:
    """Build baseline provenance records when build_markdown is called without explicit feed_states."""
    states: dict[str, dict[str, Any]] = {}
    states["kalshi_fomc"] = make_feed_state(
        "Kalshi (`KXFEDDECISION`)",
        "ok" if meetings else "unavailable",
        as_of="live" if meetings else "",
        reason="" if meetings else "not_provided",
        retryable=not bool(meetings),
        detail=f"{len(meetings)} open meetings" if meetings else "",
    )
    macro_loaded = sum(1 for v in (macro_odds or {}).values() if v is not None)
    macro_total = len(macro_odds) if macro_odds else 5
    states["kalshi_macro"] = make_feed_state(
        "Kalshi Macro (`RECSS/CPI/NFP/U3`)",
        "ok" if (macro_odds and macro_loaded == macro_total) else ("degraded" if macro_loaded > 0 else "unavailable"),
        as_of="live" if macro_loaded > 0 else "",
        reason="" if (macro_odds and macro_loaded == macro_total) else ("partial" if macro_loaded > 0 else "not_provided"),
        retryable=macro_loaded == 0,
        detail=f"{macro_loaded}/{macro_total} macro series" if macro_loaded > 0 else "",
    )
    states["polymarket_fomc"] = make_feed_state(
        "Polymarket (`gamma-api`)",
        "ok" if polymarket else "unavailable",
        as_of="live" if polymarket else "",
        reason="" if polymarket else "not_provided",
        retryable=not bool(polymarket),
        detail=f"{len(polymarket)} open meetings (live-only)" if polymarket else "",
    )
    if treasury:
        has_real = treasury.get("yields", {}).get("10 Yr", {}).get("real_cur") is not None
        states["treasury_curves"] = make_feed_state(
            "U.S. Treasury (`Nominal + TIPS`)",
            "ok" if has_real else "degraded",
            as_of=treasury.get("iso_date", ""),
            reason="" if has_real else "tips_missing",
            retryable=not has_real,
            detail="nominal + TIPS" if has_real else "nominal ok; TIPS missing",
        )
    else:
        states["treasury_curves"] = make_feed_state(
            "U.S. Treasury (`Nominal + TIPS`)",
            "unavailable",
            reason="not_provided",
            retryable=True,
        )
    has_plumb = any(plumbing.get(k) is not None for k in ("effr", "sofr", "rrp_bn"))
    states["nyfed_plumbing"] = make_feed_state(
        "NY Fed (`EFFR/SOFR/RRP`)",
        "ok" if has_plumb else "unavailable",
        as_of=plumbing.get("effr_date") or plumbing.get("sofr_date") or "",
        reason="" if has_plumb else "not_provided",
        retryable=not has_plumb,
        detail="plumbing loaded" if has_plumb else "",
    )
    states["tauric_move"] = make_feed_state(
        "Tauric (`ICE BofA MOVE`)",
        "ok" if move_data else "unavailable",
        as_of=move_data["date"] if move_data else "",
        reason="" if move_data else ("not_configured (TAURIC_API_KEY unset)" if not TAURIC_API_KEY else "unavailable"),
        retryable=bool(TAURIC_API_KEY) and not bool(move_data),
        detail=f"MOVE {move_data['spot']:.2f}" if move_data else "",
    )
    states["finviz_tape"] = make_feed_state(
        "Finviz (`Rates ETF + Stock Batch`)",
        "ok" if tape else "unavailable",
        as_of="live" if tape else "",
        reason="" if tape else "not_provided",
        retryable=not bool(tape),
        detail=f"{len(tape)} tickers" if tape else "",
    )
    states["fed_news"] = make_feed_state(
        "Google News RSS (`Fed/FOMC`)",
        "ok" if news else "degraded",
        as_of="7d rolling",
        reason="" if news else "no_matching_headlines",
        retryable=False,
        detail=f"{len(news)} filtered headlines" if news else "0 headlines",
    )
    return states


def _make_render_deps() -> FedWatchRenderDeps:
    """Bind transmission-tape metadata for acyclic rendering."""
    return FedWatchRenderDeps(rates_etfs=RATES_ETFS, rates_stocks=RATES_STOCKS)


def build_markdown(
    meetings: list[dict[str, Any]],
    treasury: dict[str, Any] | None,
    news: list[dict[str, Any]],
    now_utc: dt.datetime,
    *,
    plumbing: dict[str, Any] | None = None,
    tape: dict[str, dict[str, str]] | None = None,
    chart_url: str = "",
    polymarket: list[dict[str, Any]] | None = None,
    move_data: dict[str, Any] | None = None,
    macro_odds: dict[str, Any] | None = None,
    fred_data: dict[str, Any] | None = None,
    feed_states: dict[str, dict[str, Any]] | None = None,
    credit_stress: bool = False,
) -> tuple[str, dict[str, Any]]:
    now_hkt = now_utc.astimezone(HKT)
    plumbing = plumbing or {}
    tape = tape or {}
    polymarket = polymarket or []
    macro_odds = macro_odds or {}
    fred_data = fred_data or {}
    resolved_states = (
        feed_states
        if feed_states is not None
        else _derive_default_feed_states(
            meetings, polymarket, treasury, plumbing, tape, news, move_data=move_data, macro_odds=macro_odds
        )
    )
    venue_cmp = compare_venue_odds(meetings, polymarket)

    effr = plumbing.get("effr")
    sofr = plumbing.get("sofr")
    rrp_bn = plumbing.get("rrp_bn")
    iorb = fred_data.get("iorb")

    sofr_hist_raw = plumbing.get("sofr_history")
    if isinstance(sofr_hist_raw, list) and sofr_hist_raw:
        sofr_history = sofr_hist_raw
    elif sofr is not None:
        s_date = plumbing.get("sofr_date") or us_market_date(now_utc).isoformat()
        sofr_history = [(s_date, sofr, plumbing.get("sofr_p99"))]
    else:
        sofr_history = []
    repo_stress = evaluate_repo_funding_stress(
        sofr_history,
        iorb_rate=iorb,
        effr_rate=effr,
    )

    cum_path: list[float] = []
    running = 0.0
    for m in meetings:
        running += m["expected_bps"]
        cum_path.append(running)
    peak_cum_bps = max(cum_path, key=abs) if cum_path else None
    peak_idx = cum_path.index(peak_cum_bps) if peak_cum_bps is not None else None
    peak_label = meetings[peak_idx]["label"] if peak_idx is not None else ""
    implied_terminal = round(effr + (peak_cum_bps / 100.0), 2) if (effr is not None and peak_cum_bps is not None) else None

    y10 = treasury["yields"]["10 Yr"]["cur"] if treasury else None
    y2 = treasury["yields"]["2 Yr"]["cur"] if treasury else None
    y30 = treasury["yields"]["30 Yr"]["cur"] if (treasury and "30 Yr" in treasury["yields"]) else None
    real10 = treasury["yields"]["10 Yr"]["real_cur"] if treasury else None
    real30 = treasury["yields"]["30 Yr"]["real_cur"] if (treasury and "30 Yr" in treasury["yields"]) else None
    be10 = treasury["yields"]["10 Yr"]["be_cur"] if treasury else None
    fwd5y5y = treasury.get("fwd_5y5y") if treasury else None
    y2_mom = treasury["yields"]["2 Yr"]["mom_bps"] if treasury else None

    long_end_fci = evaluate_long_end_and_fci_impulse(
        y30,
        real30,
        fci_series=fred_data.get("nfci_series") or (),
        real10_chg_63d_bp=treasury.get("real10_chg_63d_bp") if treasury else None,
        real10_chg_126d_bp=treasury.get("real10_chg_126d_bp") if treasury else None,
        us10y_chg_63d_bp=treasury.get("us10y_chg_63d_bp") if treasury else None,
    )

    rec_quote = macro_odds.get("recession")
    liquid_recession_prob = (
        rec_quote.prob_pct
        if (rec_quote is not None and getattr(rec_quote, "is_liquid", False))
        else None
    )

    regime, stance = classify_rates_regime(
        y10, real10, be10, fwd5y5y, peak_cum_bps, y2_mom,
        move_spot=(move_data or {}).get("spot"),
        credit_stress=credit_stress,
        recession_prob=liquid_recession_prob,
    )

    report_ctx = FedWatchReportContext(
        now_hkt=now_hkt, regime=regime, stance=stance, effr=effr,
        t_low=plumbing.get("target_low"), t_high=plumbing.get("target_high"),
        sofr=sofr, sofr_p99=plumbing.get("sofr_p99"), sofr_spr=plumbing.get("sofr_effr_spread_bp"),
        rrp_bn=rrp_bn, implied_terminal=implied_terminal, peak_cum_bps=peak_cum_bps,
        peak_label=peak_label, y2=y2, y10=y10, real10=real10, be10=be10,
        fwd5y5y=fwd5y5y, treasury=treasury, move_data=move_data, chart_url=chart_url,
        venue_cmp=venue_cmp, macro_odds=macro_odds, iorb=iorb,
        repo_stress=repo_stress, long_end_fci=long_end_fci,
    )
    lines = render_fedwatch_markdown(
        report_ctx,
        _make_render_deps(),
        meetings=meetings,
        polymarket=polymarket,
        tape=tape,
        news=news,
    )

    lines.append("")
    lines.extend(
        render_feed_provenance_markdown(
            resolved_states,
            preferred_order=FEED_PROVENANCE_ORDER,
            heading="### 5. Feed Provenance & Health",
        )
        .rstrip("\n")
        .splitlines()
    )

    lines.append("")
    lines.append("### 6. Coverage Boundary — What Free Public Data Cannot Observe")
    lines.append("- **Institutional SOFR Futures / OIS Curve & Macro Swaps (Proxied):** Kalshi (`KXFEDDECISION`, `KXRECSSNBER`, `KXCPIYOY`, `KXCPI`, `KXPAYROLLS`, `KXU3`) and Polymarket (`gamma-api`, live snapshot only with no historical odds archive) are retail/event-contract venues whose far-dated or thin-strike books can exhibit wide spreads or venue basis; institutional desks price exact cuts/hikes and inflation fixings via CME Fed Funds / SOFR futures (`ZQ`, `SR3`), OIS swaps, OTC CPI fixing swaps, and Bloomberg economist consensus surveys.")
    lines.append("- **Live MBS Primary-Secondary Spread & Mortgage Lock Volume (Invisible):** `MBB`/`RKT` market proxies do not show live UMBS 30Y current-coupon OAS, dealer MSR convexity hedging flows, or weekly MBA refi-application/lock volumes on release.")
    lines.append("- **Intraday Treasury Auction Tails, Dealer Inventory & Repo Fails (Invisible):** EOD U.S. Treasury par yields, FRED `IORB`/`NFCI`, and NY Fed `EFFR`/`SOFR`/`ON RRP` miss intraday 2Y/10Y/30Y auction tails, primary-dealer net Treasury inventory (FR 2004), and specials repo / settlement-fail stress.")
    lines.append("- **OTC Swaption Skew & Rates Vol Surface (Partially Proxied):** Optional Tauric API provides daily ICE BofA `MOVE` index history when `TAURIC_API_KEY` is configured (falling back to `TLT` RV when unset), but OTC 1m10y/3m10y swaption implied vol and payer/receiver skew remain invisible in public feeds.")
    lines.append("")
    lines.append("---")
    lines.append("_Automated daily monitor via GitHub Actions (`scripts/monitors/monitor_fedwatch.py`). Sources: Kalshi (`KXFEDDECISION`, `KXRECSSNBER`, `KXCPIYOY`, `KXCPI`, `KXPAYROLLS`, `KXU3`), Polymarket (`gamma-api`), U.S. Treasury Nominal & Real (TIPS) curves, NY Fed Markets API (EFFR/SOFR/ON RRP), FRED (`IORB`/`NFCI`), optional Tauric API (`MOVE`), Finviz, Google News RSS._")

    cpi_yoy_snap = macro_odds.get("cpi_yoy")
    payrolls_snap = macro_odds.get("payrolls")
    u3_snap = macro_odds.get("u3")
    cpi_yoy_med = cpi_yoy_snap.summary.implied_median if cpi_yoy_snap is not None else None
    nfp_med = payrolls_snap.summary.implied_median if payrolls_snap is not None else None
    u3_med = u3_snap.summary.implied_median if u3_snap is not None else None

    overlay = {
        "date": treasury["iso_date"] if treasury else us_market_date(now_utc).isoformat(),
        "effr": f"{effr:.2f}" if effr is not None else "",
        "sofr": f"{sofr:.2f}" if sofr is not None else "",
        "rrp_bn": f"{rrp_bn:.2f}" if rrp_bn is not None else "",
        "implied_terminal": f"{implied_terminal:.2f}" if implied_terminal is not None else "",
        "regime": regime,
        "recession_prob_pct": f"{liquid_recession_prob:.1f}" if liquid_recession_prob is not None else "",
        "cpi_yoy_implied": f"{cpi_yoy_med:.2f}" if cpi_yoy_med is not None else "",
        "nfp_implied_k": f"{nfp_med / 1000.0:.1f}" if nfp_med is not None else "",
        "u3_implied": f"{u3_med:.2f}" if u3_med is not None else "",
        "iorb": f"{iorb:.2f}" if iorb is not None else "",
        "sofr_iorb_bp": f"{repo_stress['sofr_iorb_bp']:.1f}" if repo_stress.get("sofr_iorb_bp") is not None else "",
        "nfci": f"{long_end_fci['fci_latest']:.3f}" if long_end_fci.get("fci_latest") is not None else "",
        "nfci_13w_chg": f"{long_end_fci['fci_13w_chg']:.3f}" if long_end_fci.get("fci_13w_chg") is not None else "",
    }
    return "\n".join(lines) + "\n", overlay


def send_webhook(webhook_url: str, markdown: str) -> None:
    _common_send_webhook(webhook_url, markdown, user_agent=USER_AGENT, timeout=15, max_chars=1900)


@dataclass(frozen=True)
class FedWatchConfig:
    """Runtime configuration for one FedWatch & US Rates monitor execution."""

    output_path: str | None = None
    history_path: str = ""
    chart_path: str = ""
    chart_url: str = ""
    ai_credit_csv_path: str = "data/ai-credit-history.csv"
    tauric_api_key: str = ""
    webhook_url: str = ""


def config_from_env(
    *,
    output_path: str | None = None,
    history_path: str = "",
    chart_path: str = "",
    chart_url: str = "",
    ai_credit_csv_path: str = "data/ai-credit-history.csv",
    tauric_api_key: str | None = None,
    webhook_url: str | None = None,
) -> FedWatchConfig:
    """Build FedWatchConfig from CLI flags and runtime environment variables."""
    t_key = (
        tauric_api_key.strip()
        if tauric_api_key is not None
        else os.getenv("TAURIC_API_KEY", TAURIC_API_KEY).strip()
    )
    hook = (
        webhook_url.strip()
        if webhook_url is not None
        else os.getenv("ALERT_WEBHOOK_URL", "").strip()
    )
    return FedWatchConfig(
        output_path=output_path,
        history_path=history_path,
        chart_path=chart_path,
        chart_url=chart_url,
        ai_credit_csv_path=ai_credit_csv_path,
        tauric_api_key=t_key,
        webhook_url=hook,
    )


def _collect_fedwatch_feeds(
    cfg: FedWatchConfig,
    now_utc: dt.datetime,
    feed_states: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Fetch all independent FedWatch, Kalshi macro, Treasury, NY Fed, FRED, Tauric, Finviz, and news feeds concurrently."""
    fetched, merged_states = collect_feeds_parallel(
        {
            "meetings": lambda fs: fetch_fomc_probabilities(max_meetings=8, feed_states=fs),
            "macro_odds": lambda fs: fetch_kalshi_macro_odds(now_utc, feed_states=fs),
            "polymarket": lambda fs: fetch_polymarket_fomc_odds(max_meetings=8, feed_states=fs),
            "treasury": lambda fs: fetch_treasury_curves(now_utc, feed_states=fs),
            "plumbing": lambda fs: fetch_nyfed_plumbing(feed_states=fs),
            "fred_data": lambda fs: fetch_fred_iorb_and_nfci(feed_states=fs),
            "move_data": lambda fs: fetch_tauric_move(cfg.tauric_api_key, feed_states=fs),
            "tape": lambda fs: fetch_rates_transmission_tape(tauric_api_key=cfg.tauric_api_key, feed_states=fs),
            "news": lambda fs: fetch_fed_news(limit=6, feed_states=fs),
        },
        max_workers=9,
    )
    feed_states.update(merged_states)
    return fetched


def main() -> int:
    parser = argparse.ArgumentParser(description="Daily Institutional FedWatch, US Rates & Liquidity Monitor")
    parser.add_argument("--output", "-o", help="Write markdown report to file")
    parser.add_argument("--history", default="", help="Optional CSV history path (e.g. data/fedwatch-history.csv)")
    parser.add_argument("--chart", default="", help="Optional SVG trend chart path (e.g. data/fedwatch-trend.svg)")
    parser.add_argument("--chart-url", default="", help="Public SVG URL to embed in Markdown")
    parser.add_argument("--ai-credit-csv", default="data/ai-credit-history.csv", help="Optional prior AI credit history CSV path")
    args = parser.parse_args()

    cfg = config_from_env(
        output_path=args.output,
        history_path=args.history,
        chart_path=args.chart,
        chart_url=args.chart_url,
        ai_credit_csv_path=args.ai_credit_csv,
    )
    now_utc = dt.datetime.now(dt.timezone.utc)
    credit_stress = (
        read_prior_credit_stress(Path(cfg.ai_credit_csv_path), ref_date=us_market_date(now_utc))
        if cfg.ai_credit_csv_path
        else False
    )
    feed_states: dict[str, dict[str, Any]] = {}
    fetched = _collect_fedwatch_feeds(cfg, now_utc, feed_states)
    meetings = fetched["meetings"]
    macro_odds = fetched["macro_odds"]
    polymarket = fetched["polymarket"]
    treasury = fetched["treasury"]
    plumbing = fetched["plumbing"]
    fred_data = fetched["fred_data"]
    move_data = fetched["move_data"]
    tape = fetched["tape"]
    news = fetched["news"]

    if cfg.chart_path and treasury and treasury.get("series_60d"):
        render_rates_svg(treasury["series_60d"], Path(cfg.chart_path))

    md, overlay = build_markdown(
        meetings,
        treasury,
        news,
        now_utc,
        plumbing=plumbing,
        tape=tape,
        chart_url=cfg.chart_url,
        polymarket=polymarket,
        move_data=move_data,
        macro_odds=macro_odds,
        fred_data=fred_data,
        feed_states=feed_states,
        credit_stress=credit_stress,
    )

    if cfg.history_path and treasury:
        update_history_csv(Path(cfg.history_path), treasury.get("series_60d", []), overlay)

    emit_report_output(md, cfg.output_path)
    dispatch_webhook_safe(cfg.webhook_url, md, sender=send_webhook)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
