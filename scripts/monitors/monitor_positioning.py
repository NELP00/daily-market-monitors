#!/usr/bin/env python3
"""Daily Systematic Flows & Institutional Positioning Monitor (v4).

Uses locked Python 3.12 runtime dependencies via `scripts/common/` (`httpx`, `tenacity`, `pydantic`, `beautifulsoup4`, `jinja2`).
Free official / public data sources (plus optional TAURIC_API_KEY enrichment):
  1. CBOE Official Daily Index CSVs (cdn.cboe.com) ->
       - 6-point Vol Term Structure: VIX1D, VIX9D, VIX, VIX3M, VIX6M, VIX1Y (strictly date-aligned ratios)
       - Dealer / Tail Stress: VVIX, SKEW
       - Dispersion & Implied Correlation Term Structure: COR1M, COR3M, COR6M, COR1Y, DSPX, VIXEQ
       - Cross-Index & Cross-Asset Vol: VXN (Nasdaq-100), RVX (Russell 2000), VXTLT (20Y UST duration vol),
         GVZ (Gold vol), OVX (Oil vol)
  2. CBOE Official Daily Options Market Statistics JSON (cdn.cboe.com/data/us/options/market_statistics/daily) ->
       - Spot & 5-Session Avg Put/Call Ratios + Open-Interest Put/Call across Total, Single-Stock Equity (retail
         call-chasing gauge), SPX Index (institutional hedging), ETPs, and VIX Options (tail-call inventory)
  3. Finviz Batch ETF Screener (v=171 Technical & v=141 Performance; fallback to quote.ashx / Tauric OHLCV) ->
       - Core CTA benchmarks (SPY, QQQ, IWM, TLT, DBMF): notional-weighted & equal-weight CTA scores,
         20/50/200-DMA dollar triggers, directional sell & fresh-breach reclaim cliffs, combined CTA + Vol-Control
         1W shock matrix (sigma-calibrated)
       - Factor, Style, Breadth & Macro Liquidity tape (RSP, MTUM, SMH, SPHB, SPLV, IWF, IWD, HYG, IEF, UUP, FXY, GLD)
  4. CFTC Public Reporting API (TFF Financial Futures, gpe5-46if) ->
       - 6 contracts (ES, NQ, RTY, ZN, VIX Futures 1170E1, JPY Carry 097741): Leveraged Funds, Asset Managers
         & Dealer net positioning, 1W/4W deltas, 4W % OI velocity, 52W percentiles & Z-scores, staleness guard,
         basis-trade & roll-week flags
  5. Optional Tauric API (api.tauric.ai via TAURIC_API_KEY) ->
       - Clean 260D ETF OHLCV bars (SPY/QQQ/IWM/TLT/DBMF/SMH/MTUM): true Close-to-Close 5D/10D/21D/63D RV,
         overnight gap-vol share, exact 21D Vol-Control shock-day roll-off calendar, multi-speed vol-scaled
         TSMOM CTA signal, and Risk-Parity rolling 21D/63D SPY-TLT stock-bond correlation
       - SPY & QQQ Options Positioning Breakdown: nearest-expiry (0DTE/1DTE) volume share, Call Wall, Put Wall,
         Max Pain, and unsigned OI-convention near-expiry Gamma proxy
       - ICE BofA MOVE Treasury Volatility Index (spot + 60D history), full AAA-CCC Corporate Credit OAS
         rating ladder (CCC-BB distress decompression), and live VIX session-divergence guard
  6. Local Cross-Monitor Macro & Credit Veto (data/fedwatch-history.csv & data/ai-credit-history.csv) ->
       - Staleness-guarded 10Y Real Yield / FedWatch regime + ORCL / CRWV / Ford 5Y CDS contagion read-across
  7. Deterministic Flow Calendar (incl. VIXpiration), Optimal Hedge Structure, 9-Signal PM Scorecard & Provenance
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import math
import os
import statistics
import sys
import time
import urllib.error
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts.common.adapters.html_parsers import extract_finviz_snapshot_cells as _common_extract_finviz_snapshot_cells
from scripts.common.adapters.html_parsers import parse_finviz_screener_html as _common_parse_finviz_screener_html
from scripts.common.adapters.ohlcv import coerce_ohlcv_bars
from scripts.common.core_analysis.credit_oas import (
    CreditRegime,
    classify_credit_regime,
    compute_ladder_spreads,
)
from scripts.common.core_analysis.hysteresis import HysteresisPolicy, replay_hysteresis_note
from scripts.common.core_analysis.market_internals import (
    compute_factor_shock_containment,
    compute_kaufman_efficiency_and_calm,
    compute_relative_rotation,
    compute_rotational_breadth,
)
from scripts.common.core_analysis.move import MoveRegime, classify_move_regime
from scripts.common.core_analysis.ohlcv import compute_ohlcv_core
from scripts.common.core_analysis.parsing import fmt_num
from scripts.common.core_analysis.parsing import parse_float as _common_parse_float
from scripts.common.core_analysis.positioning_diagnostics import (
    PILLAR_SPECS,
    build_healing_checklist,
    decompose_scorecard_pillars,
)
from scripts.common.core_analysis.thresholds import (
    CCC_OAS_DISTRESSED_BP,
    CROSS_CONTEXT_MAX_AGE_DAYS,
    CRWV_CDS_WATCH_BP,
    ORCL_CDS_WATCH_BP,
    REAL_10Y_STRESS_PCT,
)
from scripts.common.core_analysis.time_utils import HKT, iso_date_age_days
from scripts.common.core_analysis.time_utils import us_market_date as _common_us_market_date
from scripts.common.core_analysis.timeseries import compute_percentile as _common_compute_percentile
from scripts.common.core_analysis.vol_signals import (
    DeskAlert,
    compute_spot_vol_euphoria,
    compute_vol_divergence_regime,
    detect_post_crush_vrp_healing,
    resolve_desk_banner_precedence,
)
from scripts.common.io.csv_history import load_csv_by_date, upsert_csv_rows
from scripts.common.io.monitor_io import emit_report_output
from scripts.common.tauric.client import TAURIC_MAX_BYTES, fetch_tauric_move_series, parse_tauric_http_error
from scripts.common.tauric.client import tauric_http_get as _common_tauric_http_get
from scripts.common.tauric.feeds import (
    TAURIC_DEFAULT_OHLCV_LIMIT,
    extract_chain_25d_skew,
    extract_options_breakdown_totals,
    fetch_tauric_credit_ladder,
    fetch_tauric_ohlcv_series,
    fetch_tauric_options_bundle,
    parse_tauric_move_bars,
    tauric_credit_ladder,
)
from scripts.common.transport.concurrency import collect_feeds_parallel, run_parallel
from scripts.common.transport.errors import is_http_auth_or_blocked
from scripts.common.transport.feed_state import classify_fetch_error as _common_classify_fetch_error
from scripts.common.transport.feed_state import make_feed_state
from scripts.common.transport.http import http_get_bytes as _common_http_get_bytes
from scripts.monitors.positioning.render import (
    PositioningRenderDeps,
    PositioningReportContext,
    render_positioning_markdown,
    render_vix_term_svg,
)

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
TAURIC_API_KEY = os.getenv("TAURIC_API_KEY", "").strip()
COT_MAX_AGE_DAYS = 14

TAURIC_OHLCV_TICKERS: tuple[str, ...] = ("SPY", "QQQ", "IWM", "TLT", "DBMF", "SMH", "MTUM", "RSP", "IGV")
TAURIC_OPTIONS_TICKERS: tuple[str, ...] = ("SPY", "QQQ")

FEED_PROVENANCE_ORDER = (
    "cboe_indices",
    "cboe_options",
    "finviz_etfs",
    "finviz_internals_etfs",
    "cftc_cot",
    "cross_rates_csv",
    "cross_credit_csv",
    "tauric_ohlcv",
    "tauric_options",
    "tauric_move",
    "tauric_credit_oas",
    "tauric_vts",
)

CBOE_URLS = {
    "VIX1D": ("https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX1D_History.csv", "CLOSE"),
    "VIX9D": ("https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX9D_History.csv", "CLOSE"),
    "VIX": ("https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv", "CLOSE"),
    "VIX3M": ("https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX3M_History.csv", "CLOSE"),
    "VIX6M": ("https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX6M_History.csv", "CLOSE"),
    "VIX1Y": ("https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX1Y_History.csv", "CLOSE"),
    "VVIX": ("https://cdn.cboe.com/api/global/us_indices/daily_prices/VVIX_History.csv", "VVIX"),
    "SKEW": ("https://cdn.cboe.com/api/global/us_indices/daily_prices/SKEW_History.csv", "SKEW"),
    "COR1M": ("https://cdn.cboe.com/api/global/us_indices/daily_prices/COR1M_History.csv", "CLOSE"),
    "COR3M": ("https://cdn.cboe.com/api/global/us_indices/daily_prices/COR3M_History.csv", "CLOSE"),
    "COR6M": ("https://cdn.cboe.com/api/global/us_indices/daily_prices/COR6M_History.csv", "CLOSE"),
    "COR1Y": ("https://cdn.cboe.com/api/global/us_indices/daily_prices/COR1Y_History.csv", "CLOSE"),
    "DSPX": ("https://cdn.cboe.com/api/global/us_indices/daily_prices/DSPX_History.csv", "DSPX"),
    "VIXEQ": ("https://cdn.cboe.com/api/global/us_indices/daily_prices/VIXEQ_History.csv", "VIXEQ"),
    "VXN": ("https://cdn.cboe.com/api/global/us_indices/daily_prices/VXN_History.csv", "CLOSE"),
    "RVX": ("https://cdn.cboe.com/api/global/us_indices/daily_prices/RVX_History.csv", "CLOSE"),
    "VXTLT": ("https://cdn.cboe.com/api/global/us_indices/daily_prices/VXTLT_History.csv", "VXTLT"),
    "GVZ": ("https://cdn.cboe.com/api/global/us_indices/daily_prices/GVZ_History.csv", "GVZ"),
    "OVX": ("https://cdn.cboe.com/api/global/us_indices/daily_prices/OVX_History.csv", "OVX"),
}
CBOE_DAILY_OPTIONS_URL = "https://cdn.cboe.com/data/us/options/market_statistics/daily/{date}_daily_options"
CFTC_TFF_URL = "https://publicreporting.cftc.gov/resource/gpe5-46if.json"

# Institutional US equity CTA futures liquidity weights (ES ~50%, NQ ~35%, RTY ~15%)
CTA_EQUITY_WEIGHTS: dict[str, float] = {"SPY": 0.50, "QQQ": 0.35, "IWM": 0.15}

# Illustrative Vol-Control AUM assumption ($B) for converting allocation pp into dollar flow estimates
VOL_CONTROL_AUM_LOW_B = 300.0
VOL_CONTROL_AUM_HIGH_B = 500.0


@dataclass(frozen=True)
class PositioningThresholds:
    """Centralized, 1Y-replay-calibrated thresholds for positioning logic v2 (2026-2027 replay)."""

    min_pct_obs: int = 120
    # Dispersion / correlation pinch (1Y replay: old fixed rule fired 69.6% of sessions; p10&<=20 fires ~9.9%)
    cor1m_pinch_pct: float = 10.0
    cor1m_pinch_abs_cap: float = 20.0
    cor1m_pinch_fallback: float = 14.0
    disp_spread_min: float = 15.0
    cor1m_spike_pct: float = 90.0
    cor1m_spike_abs: float = 45.0
    cor1m_spike_fallback: float = 32.0
    # Vol-of-vol (VVIX 1Y p85 ~111.7, p95 ~122.8)
    vvix_elev_pct: float = 85.0
    vvix_elev_fallback: float = 110.0
    vvix_panic_abs: float = 125.0
    # MOVE / VXTLT (VXTLT 1Y p85 ~14.45, p95 ~16.26)
    move_elev_pct: float = 85.0
    move_elev_fallback: float = 105.0
    vxtlt_elev_pct: float = 85.0
    vxtlt_elev_fallback: float = 15.5
    # Options P/C (SPX P/C structurally runs >1.0; recalibrated until >=60d repo history exists)
    eq_pc_froth_max: float = 0.48
    spx_pc_froth_min: float = 0.90
    eq_pc_capitulation_min: float = 0.80
    spx_pc_hedged_abs: float = 1.35
    # Vol-Control 21D pipeline thresholds
    vc_pipe_buy_pp: float = 10.0
    vc_pipe_strong_buy_pp: float = 20.0
    vc_pipe_sell_pp: float = -10.0
    # CTA flow trigger (TSMOM 5D delta; 1Y p05 = -30)
    cta_flush_tsmom_5d_chg: int = -30
    # Regime thresholds
    crowded_vix_max: float = 14.5
    crowded_vc_min: float = 90.0
    crowded_cta_min: int = 50
    crowded_es_pct_min: float = 80.0
    rerisk_vr_max: float = 0.95
    rerisk_vc_max: float = 70.0
    rerisk_d21_min: float = 10.0
    rerisk_cta_max: int = 0
    rerisk_es_pct_max: float = 35.0
    # Scorecard vol cluster cap (Signals 1 + 3 + 6)
    vol_cluster_cap: int = 3


THRESHOLDS = PositioningThresholds()

CTA_BENCHMARKS: list[tuple[str, str]] = [
    ("SPY", "S&P 500"),
    ("QQQ", "Nasdaq-100"),
    ("IWM", "Russell 2000"),
    ("TLT", "20Y Treasury"),
    ("DBMF", "Managed Futures (CTA ETF)"),
]

FACTOR_BENCHMARKS: list[tuple[str, str, str]] = [
    ("RSP", "Equal-Weight S&P", "Market Breadth"),
    ("MTUM", "Momentum Factor", "HF / Pod Crowding"),
    ("SMH", "Semiconductors", "AI / Neocloud Beta (NBIS/BE)"),
    ("SPHB", "S&P High Beta", "High-Beta Risk Appetite"),
    ("SPLV", "S&P Low Volatility", "Defensive Low-Vol Benchmark"),
    ("IWF", "Russell 1000 Growth", "Long-Duration Growth"),
    ("IWD", "Russell 1000 Value", "Short-Duration Value"),
    ("HYG", "High-Yield Credit", "Credit Risk Appetite"),
    ("IEF", "7-10Y Treasury", "Credit Benchmark"),
    ("UUP", "US Dollar Index", "Global USD Liquidity"),
    ("FXY", "Japanese Yen", "Global Carry-Trade Funding"),
    ("GLD", "Gold Trust", "Hard-Asset / De-Dollarization"),
]

# 11 GICS SPDR sector ETFs for hardened Cyclicals-minus-Defensives rotational breadth
SECTOR_ETFS: list[tuple[str, str, str]] = [
    ("XLK", "Technology", "cyclical"),
    ("XLF", "Financials", "cyclical"),
    ("XLI", "Industrials", "cyclical"),
    ("XLY", "Consumer Discretionary", "cyclical"),
    ("XLB", "Materials", "cyclical"),
    ("XLU", "Utilities", "defensive"),
    ("XLP", "Consumer Staples", "defensive"),
    ("XLV", "Health Care", "defensive"),
    ("XLE", "Energy", "neutral"),
    ("XLRE", "Real Estate", "neutral"),
    ("XLC", "Communication Services", "neutral"),
]

INTERNALS_THEME_ETFS: list[tuple[str, str, str]] = [
    ("IGV", "Software (IGV)", "AI Software Disruption Proxy"),
]

COT_CONTRACTS: list[tuple[str, str, str]] = [
    ("13874A", "ES", "S&P 500 E-Mini"),
    ("209742", "NQ", "Nasdaq-100 E-Mini"),
    ("239742", "RTY", "Russell 2000 E-Mini"),
    ("043602", "ZN", "10Y US Treasury"),
    ("1170E1", "VIX", "CBOE VIX Futures"),
    ("097741", "JPY", "Japanese Yen (6J)"),
]

HISTORY_COLUMNS = [
    "date",
    "vix",
    "vix3m",
    "vix_ratio",
    "vix9d",
    "vvix",
    "skew",
    "spy_price",
    "qqq_price",
    "cta_score",
    "rv_1w",
    "rv_1m",
    "vol_ctrl_alloc_pct",
    "vol_ctrl_flow",
    "smh_sma200",
    "mtum_sma200",
    "es_lev_net",
    "nq_lev_net",
    "regime",
    # v3 institutional columns (appended for 100% backward compatibility)
    "vix1d",
    "vix6m",
    "cor1m",
    "cor3m",
    "dspx",
    "disp_spread",
    "vxn",
    "rvx",
    "pc_total",
    "pc_equity",
    "pc_spx",
    "pc_vix",
    "vix_cot_lev_net",
    "jpy_cot_lev_net",
    "sphb_splv_1w",
    "iwf_iwd_1w",
    "cta_weighted_score",
    "pm_score",
    "pm_call",
    # v4 institutional columns (appended for 100% backward compatibility)
    "vix1y",
    "vxtlt",
    "vixeq",
    "gvz",
    "ovx",
    "move",
    "ccc_oas_bp",
    "rv_21d_c2c",
    "vrp_c2c",
    "spy_tlt_corr63",
    "spy_call_wall",
    "spy_put_wall",
    # v5 logic v2 columns (appended for 100% backward compatibility)
    "vol_ctrl_delta_21d_pp",
    "rv_ewma",
    "vrp_fwd",
    "cta_tsmom_weighted",
    "tsmom_5d_chg",
    # v6 Phase 1 GMI vol-surface diagnostics & forward-return audit (append-only)
    "smh_price",
    "vix_5d_chg",
    "days_vix_backwardation",
    "post_crush_vrp_healing",
    "spot_up_vol_up_spy_pct",
    "spot_up_vol_up_qqq_pct",
    "vxn_spread_pct",
    "vol_divergence_regime",
    "spy_skew_25d",
    "qqq_skew_25d",
    # v7 Phase 2 MECE 5-pillar scorecard subtotals (append-only)
    "pillar_vol_carry",
    "pillar_dispersion_options",
    "pillar_systematic_flows",
    "pillar_factor_futures",
    "pillar_macro_credit",
    # v8 Phase 3 GMI Market Internals diagnostics (append-only)
    "rsp_qqq_rsi14",
    "rsp_qqq_ma200_pct",
    "rsp_spy_1d",
    "cyc_def_1d",
    "sector_above_50d_pct",
    "breadth_state",
    "spy_kaufman_er21",
    "spy_er21_pct_1y",
]

COVERAGE_BOUNDARY: list[str] = [
    "**Prime-Brokerage HF Gross/Net Leverage & Pod Crowding (Invisible):** Goldman Sachs PB, Morgan Stanley PB, and JPM Prime daily L/S Gross & Net leverage percentiles, single-name VIP crowding scores, and multi-manager factor de-grossing flows are strictly proprietary client data. `MTUM`, `SMH`, and `SPHB - SPLV` only observe *price consequences* after pods trade, not pre-unwind gross leverage.",
    "**Signed Strike-Level Intraday 0DTE / 1DTE Dealer Gamma (GEX), 25Δ Skew Direction & Constituent Skew Breadth (Unsigned Proxy Only):** Free CBOE feeds give EOD `VIX1D`, `VIX9D`, `VVIX`, and aggregate Put/Call volume & OI, and optional Tauric options chains add Call/Put OI walls, Max Pain, an **unsigned OI-convention near-expiry Gamma proxy** (assuming dealers are long calls / short puts), and an **unsigned EOD `25Δ` Put−Call IV skew snapshot** on `SPY`/`QQQ` (rolling percentiles require `>= 60` logged sessions; no historical chain backfill). Neither source contains signed customer trade direction (buy-to-open vs. sell-to-open) or 500-constituent single-stock inverted-call-skew breadth; true dealer gamma-flip strikes require paid OPRA / CBOE Open-Close customer-origin feeds (e.g., SpotGamma, Tier1Alpha, MenthorQ).",
    "**Multi-Speed Institutional CTA Dollar-Notional Models (Approximated):** Our `20/50/200-DMA` cliff model plus optional 4-horizon vol-scaled `TSMOM` captures core US equity/bond inflection zones on `SPY`/`QQQ`/`IWM`/`TLT`, whereas bank QIS desks (Nomura, GS, DB, UBS) model 10+ lookback speeds, cross-asset risk budgets, and exact `$B` dollar notional across 60+ global futures markets.",
    "**OTC Dispersion, Variance Swaps & Autocallable Structured-Note Barriers (Partially Proxied):** `COR1M`–`COR1Y`, `DSPX`, and `VIXEQ` expose the *listed* S&P 500 dispersion pinch and correlation term slope, but bespoke OTC single-stock/basket dispersion books, bank QIS variance-swap Vega supply, and Korean/retail autocallable knock-in barriers do not report to any public tape.",
    "**Constituent-Level `-3σ` Tail Breadth & NYSE 80% Down-Volume Sweeps (Sector-Proxied):** `RSP − SPY` on down days plus 11 SPDR Cyclicals-minus-Defensives spreads (`XLK`/`XLF`/`XLI`/`XLY`/`XLB` vs `XLU`/`XLP`/`XLV`), `RSP/QQQ`, and `SMH`/`IGV` vs `SPY` diagnose rotational resilience vs. defensive flight-to-safety at the ETF/sector level, but cannot observe individual S&P 500 constituent `-3σ` blow-up counts, NYSE 80%+ down-volume sweeps, or signed wholesale retail order flow.",
    "**Corporate Buyback Execution, Dark-Pool Prints & MOC Imbalances (Calendar-Only):** Public feeds only allow deterministic blackout, OpEx, and `VIXpiration` calendar estimation rather than live VWAP 10b5-1 corporate desk execution, FINRA off-exchange dark-pool institutional block direction, or NYSE/Nasdaq 15:50 ET MOC imbalance feeds.",
    "**Real-Time Short Borrow Utilization, Cost-to-Borrow (CTB) & Squeeze Recall Risk (Lagged):** Finviz/exchange Short Interest updates bi-monthly with a ~10-day settlement lag; intraday stock-loan utilization spikes, fee surges, and prime-broker recall notices require IBKR SLB FTP, ORTEX, S3 Partners, or Hazeltree.",
    "**CFTC COT Structural Lag & Basis Contamination (3–5d Lag):** CFTC TFF reports Friday afternoon for **Tuesday's close** and mixes directional macro bets with cash-futures basis (`ZN`), equity index swap/ETF arbitrage (`ES`), and quarterly roll noise. Treat COT as a slow crowding anchor, never a next-day timing trigger.",
]


def http_get(url: str, timeout: int = 18) -> bytes:
    return _common_http_get_bytes(
        url,
        timeout=timeout,
        user_agent=USER_AGENT,
        accept="application/json, text/csv, text/html, */*",
    )


def _parse_float(val: Any) -> float | None:
    return _common_parse_float(val, strip_tokens=(",", "$", "%"))


def _f(val: float | None, spec: str = ".1f", suffix: str = "", dash: str = "—") -> str:
    return fmt_num(val, fmt=spec, suffix=suffix, default=dash)


def _parse_cboe_date(raw: str) -> str:
    raw = raw.strip()
    for fmt in ("%m/%d/%Y", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(raw, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return raw


def fetch_cboe_series(url: str, value_col: str = "CLOSE", tail: int = 260) -> list[tuple[str, float]]:
    """Fetch a CBOE official daily index CSV and return last `tail` (YYYY-MM-DD, close) pairs."""
    try:
        text = http_get(url, timeout=18).decode("utf-8", errors="replace")
        reader = csv.DictReader(text.splitlines())
        rows: list[tuple[str, float]] = []
        for row in reader:
            d_raw = row.get("DATE") or row.get("Date") or ""
            c_raw = (
                row.get(value_col)
                or row.get(value_col.upper())
                or row.get("CLOSE")
                or row.get("Close")
                or ""
            )
            close = _parse_float(c_raw)
            if d_raw and close is not None:
                rows.append((_parse_cboe_date(d_raw), close))
        return rows[-tail:]
    except Exception as exc:
        print(f"[warn] CBOE series unavailable ({url}): {exc}", file=sys.stderr)
        return []


def parse_cboe_daily_options_payload(date_str: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Extract Put/Call volume ratios and Open-Interest skew from a CBOE daily_options JSON payload."""
    rmap: dict[str, float] = {}
    for item in payload.get("ratios") or []:
        nm = str(item.get("name") or "").strip().upper()
        val = _parse_float(item.get("value"))
        if nm and val is not None:
            rmap[nm] = val

    def _book(section: str) -> dict[str, float | int | None]:
        entries = payload.get(section) or []
        vol = next((x for x in entries if str(x.get("name") or "").upper() == "VOLUME"), {})
        oi = next((x for x in entries if str(x.get("name") or "").upper() == "OPEN INTEREST"), {})
        v_tot = int(vol.get("total") or 0)
        oi_call = int(oi.get("call") or 0)
        oi_put = int(oi.get("put") or 0)
        oi_tot = int(oi.get("total") or 0)
        oi_pc = round(oi_put / oi_call, 2) if oi_call > 0 else None
        oi_cp = round(oi_call / oi_put, 2) if oi_put > 0 else None
        return {"vol_total": v_tot, "oi_call": oi_call, "oi_put": oi_put, "oi_total": oi_tot, "oi_pc": oi_pc, "oi_cp": oi_cp}

    return {
        "date": date_str,
        "total_pc": rmap.get("TOTAL PUT/CALL RATIO"),
        "equity_pc": rmap.get("EQUITY PUT/CALL RATIO"),
        "index_pc": rmap.get("INDEX PUT/CALL RATIO"),
        "etp_pc": rmap.get("EXCHANGE TRADED PRODUCTS PUT/CALL RATIO"),
        "spx_pc": rmap.get("SPX + SPXW + SPXO PUT/CALL RATIO"),
        "vix_pc": rmap.get("CBOE VOLATILITY INDEX (VIX) PUT/CALL RATIO"),
        "total_book": _book("SUM OF ALL PRODUCTS"),
        "equity_book": _book("EQUITY OPTIONS"),
        "spx_book": _book("SPX + SPXW + SPXO"),
        "vix_book": _book("CBOE VOLATILITY INDEX (VIX)"),
    }


def summarize_cboe_options(daily_snapshots: list[dict[str, Any]]) -> dict[str, Any]:
    """Summarize spot + 5-session moving average Put/Call ratios & retail-vs-institutional sentiment split."""
    if not daily_snapshots:
        return {}
    ordered = sorted(daily_snapshots, key=lambda x: x["date"])
    latest = ordered[-1]

    def _avg5(key: str) -> float | None:
        vals = [x[key] for x in ordered[-5:] if x.get(key) is not None]
        return round(sum(vals) / len(vals), 2) if vals else None

    eq_5d = _avg5("equity_pc")
    spx_5d = _avg5("spx_pc")
    tot_5d = _avg5("total_pc")
    vix_5d = _avg5("vix_pc")
    eq_spot = latest.get("equity_pc")
    spx_spot = latest.get("spx_pc")
    inst_retail_gap = round((spx_spot - eq_spot), 2) if (spx_spot is not None and eq_spot is not None) else None
    inst_retail_gap_5d = round((spx_5d - eq_5d), 2) if (spx_5d is not None and eq_5d is not None) else None

    spx_oi_pc = (latest.get("spx_book") or {}).get("oi_pc")
    vix_oi_cp = (latest.get("vix_book") or {}).get("oi_cp")
    eq_oi_pc = (latest.get("equity_book") or {}).get("oi_pc")

    eq_read = eq_5d if (len(ordered) >= 3 and eq_5d is not None) else eq_spot
    spx_read = spx_5d if (len(ordered) >= 3 and spx_5d is not None) else spx_spot
    if (
        eq_read is not None
        and eq_read <= THRESHOLDS.eq_pc_froth_max
        and spx_read is not None
        and spx_read >= THRESHOLDS.spx_pc_froth_min
    ):
        read = "**Retail single-stock call froth vs. institutional SPX/VIX hedging**"
    elif eq_read is not None and eq_read >= THRESHOLDS.eq_pc_capitulation_min:
        read = "**Broad retail put capitulation / fear (contrarian support)**"
    elif spx_read is not None and spx_read >= THRESHOLDS.spx_pc_hedged_abs:
        read = "**Heavy institutional index hedging (hedged book, not panic)**"
    else:
        read = "Balanced options put/call flow"

    return {
        "date": latest["date"],
        "sessions": len(ordered),
        "total_pc": latest.get("total_pc"),
        "total_pc_5d": tot_5d,
        "equity_pc": eq_spot,
        "equity_pc_5d": eq_5d,
        "index_pc": latest.get("index_pc"),
        "etp_pc": latest.get("etp_pc"),
        "spx_pc": spx_spot,
        "spx_pc_5d": spx_5d,
        "vix_pc": latest.get("vix_pc"),
        "vix_pc_5d": vix_5d,
        "inst_retail_gap": inst_retail_gap,
        "inst_retail_gap_5d": inst_retail_gap_5d,
        "spx_oi_pc": spx_oi_pc,
        "eq_oi_pc": eq_oi_pc,
        "vix_oi_cp": vix_oi_cp,
        "total_vol_m": round(((latest.get("total_book") or {}).get("vol_total") or 0) / 1_000_000.0, 2),
        "spx_oi_m": round(((latest.get("spx_book") or {}).get("oi_total") or 0) / 1_000_000.0, 2),
        "vix_oi_m": round(((latest.get("vix_book") or {}).get("oi_total") or 0) / 1_000_000.0, 2),
        "read": read,
    }


def fetch_cboe_options_stats(trading_dates: list[str], lookback: int = 5) -> dict[str, Any]:
    """Fetch last `lookback` trading dates of official CBOE options market statistics JSON."""
    dates = trading_dates[-lookback:]

    def _fetch_one(d_str: str) -> dict[str, Any] | None:
        try:
            raw = json.loads(http_get(CBOE_DAILY_OPTIONS_URL.format(date=d_str), timeout=12).decode("utf-8"))
            if isinstance(raw, dict) and raw.get("ratios"):
                return parse_cboe_daily_options_payload(d_str, raw)
        except Exception as exc:
            print(f"[warn] CBOE daily_options unavailable ({d_str}): {exc}", file=sys.stderr)
        return None

    results = run_parallel({d_str: (lambda d=d_str: _fetch_one(d)) for d_str in dates}, max_workers=min(5, max(1, len(dates))))
    snaps = [results[d_str] for d_str in dates if results[d_str] is not None]
    return summarize_cboe_options(snaps)


def compute_percentile(value: float, series: list[float]) -> float | None:
    """Return empirical percentile in [0.0, 100.0], or None if series is empty (spec: docs/specs/positioning/vol-options.md)."""
    return _common_compute_percentile(value, series)


def _fmt_pct_rank(pct: float | None, dash: str = "—") -> str:
    """Format empirical 1Y percentile cleanly so a 1Y low (e.g. 0.4%) renders as '<1st' rather than '0th'."""
    if pct is None:
        return dash
    if 0.0 < pct < 1.0:
        return "<1st"
    n = int(round(pct))
    if 11 <= (n % 100) <= 13:
        suf = "th"
    else:
        suf = {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suf}"


def _aligned_latest_pair(
    series_a: list[tuple[str, float]],
    series_b: list[tuple[str, float]],
) -> tuple[float, float, str] | None:
    """Return (val_a, val_b, date) on the latest common trading date present in both series."""
    if not series_a or not series_b:
        return None
    map_b = dict(series_b)
    for d, va in reversed(series_a):
        if d in map_b:
            return va, map_b[d], d
    return None


def analyze_vol_term_structure(
    vix_series: list[tuple[str, float]],
    vix3m_series: list[tuple[str, float]],
    *,
    vix1d_series: list[tuple[str, float]] | None = None,
    vix9d_series: list[tuple[str, float]] | None = None,
    vix6m_series: list[tuple[str, float]] | None = None,
    vix1y_series: list[tuple[str, float]] | None = None,
    tauric_vts: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute strictly date-aligned 6-point CBOE vol term structure plus asymmetric live-VIX staleness guard.

    All cross-series ratios (VIX/VIX3M, VIX9D/VIX, VIX1D/VIX, VIX3M/VIX6M, VIX3M/VIX1Y) divide values from the
    latest common trading session so a single delayed CSV never fabricates fake backwardation or contango.
    When optional live VIX (tauric_vts) is from a newer session than CBOE EOD VIX and higher than EOD VIX,
    `effective_vix_ratio` and `vix_live_spike` protect against stale EOD contango.
    Normative spec: docs/specs/positioning/vol-options.md.
    """
    vix1d_series = vix1d_series or []
    vix9d_series = vix9d_series or []
    vix6m_series = vix6m_series or []
    vix1y_series = vix1y_series or []

    vix = vix_series[-1][1] if vix_series else None
    vix_date = vix_series[-1][0] if vix_series else None
    vix_5d = vix_series[-6][1] if len(vix_series) >= 6 else None
    vix_5d_chg = round(vix - vix_5d, 2) if (vix is not None and vix_5d is not None) else None
    vix_pct_1y = compute_percentile(vix, [x for _, x in vix_series]) if vix is not None else None

    v3_map = dict(vix3m_series)
    days_vix_backwardation = 0
    for d, v in reversed(vix_series):
        v3_v = v3_map.get(d)
        if v3_v is None or v3_v <= 0:
            continue
        if v >= v3_v:
            days_vix_backwardation += 1
        else:
            break

    vix1d = vix1d_series[-1][1] if vix1d_series else None
    vix9d = vix9d_series[-1][1] if vix9d_series else None
    vix3m = vix3m_series[-1][1] if vix3m_series else None
    vix6m = vix6m_series[-1][1] if vix6m_series else None
    vix1y = vix1y_series[-1][1] if vix1y_series else (
        tauric_vts.get("vix_1y") if isinstance(tauric_vts, dict) else None
    )

    aligned_dates: dict[str, str] = {}

    def _aligned_ratio(
        num_s: list[tuple[str, float]],
        den_s: list[tuple[str, float]],
        key: str,
    ) -> float | None:
        pair = _aligned_latest_pair(num_s, den_s)
        if pair is None or pair[1] <= 0:
            return None
        aligned_dates[key] = pair[2]
        return round(pair[0] / pair[1], 3)

    vix_ratio = _aligned_ratio(vix_series, vix3m_series, "vix_ratio")
    vix9d_ratio = _aligned_ratio(vix9d_series, vix_series, "vix9d_ratio")
    vix1d_ratio = _aligned_ratio(vix1d_series, vix_series, "vix1d_ratio")
    v3_v6_ratio = _aligned_ratio(vix3m_series, vix6m_series, "v3_v6_ratio")
    v3_v1y_ratio = _aligned_ratio(vix3m_series, vix1y_series, "v3_v1y_ratio")

    lagged_series: list[str] = []
    if vix_date is not None:
        for lbl, s in (
            ("VIX1D", vix1d_series),
            ("VIX9D", vix9d_series),
            ("VIX3M", vix3m_series),
            ("VIX6M", vix6m_series),
            ("VIX1Y", vix1y_series),
        ):
            if s and s[-1][0] != vix_date:
                lagged_series.append(f"{lbl}:{s[-1][0]}")

    # Asymmetric Live-VIX Staleness Guard: if live VIX is from a newer session and spiking, protect downstream scoring.
    vix_live = None
    vix_live_date = ""
    vix_live_is_newer = False
    vix_live_gap = None
    vix_live_ratio = None
    vix_live_spike = False
    if isinstance(tauric_vts, dict) and tauric_vts.get("vix_live") is not None:
        vix_live = float(tauric_vts["vix_live"])
        vix_live_date = str(tauric_vts.get("vix_live_date") or "").strip()
        if vix_date and vix_live_date and vix_live_date > vix_date:
            vix_live_is_newer = True
            if vix is not None:
                vix_live_gap = round(vix_live - vix, 2)
            if vix3m is not None and vix3m > 0:
                vix_live_ratio = round(vix_live / vix3m, 3)
            if vix_live_gap is not None and (vix_live_gap >= 1.5 or (vix and vix > 0 and vix_live_gap / vix >= 0.10)):
                vix_live_spike = True

    effective_vix_ratio = vix_ratio
    if vix_live_is_newer and vix_live_ratio is not None and vix_live_gap is not None and vix_live_gap > 0:
        effective_vix_ratio = max(vix_ratio, vix_live_ratio) if vix_ratio is not None else vix_live_ratio

    return {
        "vix": vix,
        "vix_date": vix_date,
        "vix_5d": vix_5d,
        "vix_5d_chg": vix_5d_chg,
        "days_vix_backwardation": days_vix_backwardation,
        "vix_pct_1y": vix_pct_1y,
        "vix1d": vix1d,
        "vix9d": vix9d,
        "vix3m": vix3m,
        "vix6m": vix6m,
        "vix1y": vix1y,
        "vix_ratio": vix_ratio,
        "vix9d_ratio": vix9d_ratio,
        "vix1d_ratio": vix1d_ratio,
        "v3_v6_ratio": v3_v6_ratio,
        "v3_v1y_ratio": v3_v1y_ratio,
        "vix_live": vix_live,
        "vix_live_date": vix_live_date,
        "vix_live_is_newer": vix_live_is_newer,
        "vix_live_gap": vix_live_gap,
        "vix_live_ratio": vix_live_ratio,
        "vix_live_spike": vix_live_spike,
        "effective_vix_ratio": effective_vix_ratio,
        "stale_mismatch": bool(lagged_series),
        "lagged_series": lagged_series,
        "aligned_dates": aligned_dates,
    }


def analyze_dispersion_correlation(
    vix_series: list[tuple[str, float]],
    cor1m_series: list[tuple[str, float]],
    cor3m_series: list[tuple[str, float]],
    dspx_series: list[tuple[str, float]],
    vxn_series: list[tuple[str, float]] | None = None,
    rvx_series: list[tuple[str, float]] | None = None,
    *,
    cor6m_series: list[tuple[str, float]] | None = None,
    cor1y_series: list[tuple[str, float]] | None = None,
    vixeq_series: list[tuple[str, float]] | None = None,
    vxtlt_series: list[tuple[str, float]] | None = None,
    gvz_series: list[tuple[str, float]] | None = None,
    ovx_series: list[tuple[str, float]] | None = None,
) -> dict[str, Any]:
    """Diagnose S&P 500 dispersion pod crowding (COR1M-1Y, DSPX, VIXEQ) and cross-asset vol (VXN, RVX, VXTLT, GVZ, OVX).

    Cross-series spreads are computed strictly on date-aligned pairs (spec: docs/specs/positioning/vol-options.md).
    """
    vix_dt = vix_series[-1][0] if vix_series else None
    cor1m_dt = cor1m_series[-1][0] if cor1m_series else None
    dspx_dt = dspx_series[-1][0] if dspx_series else None

    cor1m = cor1m_series[-1][1] if cor1m_series else None
    cor3m = cor3m_series[-1][1] if cor3m_series else None
    cor6m = (cor6m_series or [])[-1][1] if cor6m_series else None
    cor1y = (cor1y_series or [])[-1][1] if cor1y_series else None
    dspx = dspx_series[-1][1] if dspx_series else None
    vixeq = (vixeq_series or [])[-1][1] if vixeq_series else None
    vxn = (vxn_series or [])[-1][1] if vxn_series else None
    rvx = (rvx_series or [])[-1][1] if rvx_series else None
    vxtlt = (vxtlt_series or [])[-1][1] if vxtlt_series else None
    gvz = (gvz_series or [])[-1][1] if gvz_series else None
    ovx = (ovx_series or [])[-1][1] if ovx_series else None

    cor1m_pct = compute_percentile(cor1m, [x for _, x in cor1m_series]) if cor1m is not None else None
    dspx_pct = compute_percentile(dspx, [x for _, x in dspx_series]) if dspx is not None else None
    vxtlt_pct = compute_percentile(vxtlt, [x for _, x in (vxtlt_series or [])]) if vxtlt is not None else None
    gvz_pct = compute_percentile(gvz, [x for _, x in (gvz_series or [])]) if gvz is not None else None
    ovx_pct = compute_percentile(ovx, [x for _, x in (ovx_series or [])]) if ovx is not None else None

    aligned_dates: dict[str, str] = {}
    disp_pair = _aligned_latest_pair(dspx_series, vix_series)
    if disp_pair is not None:
        disp_spread = round(disp_pair[0] - disp_pair[1], 1)
        aligned_dates["disp_spread"] = disp_pair[2]
    else:
        disp_spread = None

    cor_pair = _aligned_latest_pair(cor3m_series, cor1m_series)
    if cor_pair is not None:
        cor_slope = round(cor_pair[0] - cor_pair[1], 1)
        aligned_dates["cor_slope"] = cor_pair[2]
    else:
        cor_slope = None

    cor1y_pair = _aligned_latest_pair(cor1y_series or [], cor1m_series)
    if cor1y_pair is not None:
        cor_1y_1m_slope = round(cor1y_pair[0] - cor1y_pair[1], 1)
        aligned_dates["cor_1y_1m_slope"] = cor1y_pair[2]
    else:
        cor_1y_1m_slope = None

    vixeq_pair = _aligned_latest_pair(vix_series, vixeq_series or [])
    if vixeq_pair is not None and vixeq_pair[1] > 0:
        vix_vixeq_ratio = round(vixeq_pair[0] / vixeq_pair[1], 3)
        aligned_dates["vix_vixeq_ratio"] = vixeq_pair[2]
    else:
        vix_vixeq_ratio = None

    vix_map = dict(vix_series)
    vix_latest = vix_series[-1][1] if vix_series else None
    vix_pct = compute_percentile(vix_latest, [x for _, x in vix_series]) if vix_latest is not None else None

    vxn_pair = _aligned_latest_pair(vxn_series or [], vix_series)
    if vxn_pair is not None:
        vxn_spread = round(vxn_pair[0] - vxn_pair[1], 2)
        aligned_dates["vxn_spread"] = vxn_pair[2]
    else:
        vxn_spread = None
    vxn_spread_hist = [round(v - vix_map[d], 2) for d, v in (vxn_series or []) if d in vix_map]
    vxn_spread_pct = (
        compute_percentile(vxn_spread, vxn_spread_hist)
        if (vxn_spread is not None and vxn_spread_hist)
        else None
    )

    rvx_pair = _aligned_latest_pair(rvx_series or [], vix_series)
    if rvx_pair is not None:
        rvx_spread = round(rvx_pair[0] - rvx_pair[1], 2)
        aligned_dates["rvx_spread"] = rvx_pair[2]
    else:
        rvx_spread = None
    rvx_spread_hist = [round(v - vix_map[d], 2) for d, v in (rvx_series or []) if d in vix_map]
    rvx_spread_pct = (
        compute_percentile(rvx_spread, rvx_spread_hist)
        if (rvx_spread is not None and rvx_spread_hist)
        else None
    )

    vol_div = compute_vol_divergence_regime(
        vxn_spread=vxn_spread,
        vxn_spread_pct=vxn_spread_pct,
        rvx_spread_pct=rvx_spread_pct,
        vix_pct=vix_pct,
        ovx_pct=ovx_pct,
    )

    stale_mismatch = bool(
        vix_dt is not None
        and (
            (cor1m_dt is not None and cor1m_dt != vix_dt)
            or (dspx_dt is not None and dspx_dt != vix_dt)
        )
    )

    cor1m_n = len(cor1m_series)
    vxtlt_n = len(vxtlt_series or [])
    if cor1m_n >= THRESHOLDS.min_pct_obs and cor1m_pct is not None:
        if disp_spread is not None:
            pinch = bool(
                cor1m is not None
                and cor1m_pct <= THRESHOLDS.cor1m_pinch_pct
                and cor1m <= THRESHOLDS.cor1m_pinch_abs_cap
                and disp_spread >= THRESHOLDS.disp_spread_min
            )
        else:
            pinch = bool(cor1m is not None and cor1m_pct <= THRESHOLDS.cor1m_pinch_pct and cor1m <= 12.0)
        corr_spike = bool(
            cor1m is not None and (cor1m_pct >= THRESHOLDS.cor1m_spike_pct or cor1m >= THRESHOLDS.cor1m_spike_abs)
        )
    else:
        # Short-history fallback (<120 observations) preserves legacy absolute thresholds
        if disp_spread is not None:
            pinch = bool(
                cor1m is not None
                and cor1m <= THRESHOLDS.cor1m_pinch_fallback
                and disp_spread >= THRESHOLDS.disp_spread_min
            )
        else:
            pinch = bool(cor1m is not None and cor1m <= 10.0)
        corr_spike = bool(cor1m is not None and cor1m >= THRESHOLDS.cor1m_spike_fallback)

    if pinch:
        pct_tag = f", {_fmt_pct_rank(cor1m_pct)} 1Y" if cor1m_pct is not None else ""
        slope_note = f"; 1Y−1M corr slope +{cor_1y_1m_slope:.1f} pts signals sharp mean-reversion tension" if (cor_1y_1m_slope is not None and cor_1y_1m_slope >= 5.0) else ""
        read = (
            f"**EXTREME CORRELATION PINCH (`COR1M` {cor1m:.1f}%{pct_tag})** — dispersion pods pinning index VIX artificially low "
            f"while single-stock dispersion (`DSPX` {_f(dspx, '.1f')}) stays high; vulnerable to violent correlation snapback{slope_note}"
        )
    elif corr_spike:
        read = f"**Correlation stress active (`COR1M` {cor1m:.1f}%)** — macro beta dominating single-stock alpha"
    else:
        read = "Normal index correlation / dispersion regime"

    return {
        "cor1m": cor1m,
        "cor1m_pct": cor1m_pct,
        "cor1m_n": cor1m_n,
        "cor3m": cor3m,
        "cor6m": cor6m,
        "cor1y": cor1y,
        "cor_slope": cor_slope,
        "cor_1y_1m_slope": cor_1y_1m_slope,
        "dspx": dspx,
        "dspx_pct": dspx_pct,
        "disp_spread": disp_spread,
        "vixeq": vixeq,
        "vix_vixeq_ratio": vix_vixeq_ratio,
        "vxn": vxn,
        "vxn_spread": vxn_spread,
        "vxn_spread_pct": vxn_spread_pct,
        "rvx": rvx,
        "rvx_spread": rvx_spread,
        "rvx_spread_pct": rvx_spread_pct,
        "vxtlt": vxtlt,
        "vxtlt_pct": vxtlt_pct,
        "vxtlt_n": vxtlt_n,
        "gvz": gvz,
        "gvz_pct": gvz_pct,
        "ovx": ovx,
        "ovx_pct": ovx_pct,
        "ovx_alert": vol_div["ovx_alert"],
        "vol_divergence_regime": vol_div["regime"],
        "vol_divergence_note": vol_div["note"],
        "pinch": pinch,
        "corr_spike": corr_spike,
        "stale_mismatch": stale_mismatch,
        "aligned_dates": aligned_dates,
        "read": read,
    }


def recommend_hedge_structure(
    *,
    vix: float | None,
    vix_ratio: float | None,
    vvix: float | None,
    skew: float | None,
    cor1m: float | None = None,
    vrp: float | None = None,
    vrp_fwd: float | None = None,
    vrp_5d: float | None = None,
    cor1m_pinch: bool | None = None,
    post_crush_healing: bool = False,
    vix_5d_chg: float | None = None,
    spot_up_vol_up: bool = False,
    skew_25d_flat: bool = False,
    skew_source_note: str = "",
) -> str:
    """Deterministic vol-surface-aware institutional hedge expression (spec: docs/specs/positioning/vol-options.md)."""
    if all(v is None for v in (vix, vix_ratio, vvix, skew, cor1m, vrp, vrp_fwd)):
        return "Hold existing hedges — vol-surface feeds unavailable; verify live VIX/SKEW before sizing new options"
    if (vix_ratio is not None and vix_ratio >= 1.00) or (vix is not None and vix >= 25.0):
        return (
            "Monetize / roll existing hedges — avoid paying peak backwardation vol; "
            "use put-spread collars or call overwrites rather than fresh naked puts"
        )
    # Require both trailing 21D VRP and forward/short-window VRP to confirm gamma is genuinely underpriced
    has_fwd = vrp_fwd is not None
    gamma_cheap = (
        vrp is not None
        and vrp <= -2.0
        and (not has_fwd or vrp_fwd <= -2.0)  # type: ignore[operator]
        and (vrp_5d is None or vrp_5d <= 0.0)
        and (vix is None or vix < 22.0)
    )
    if gamma_cheap:
        allow_vix_calls = vvix is None or vvix < 110.0
        if skew is not None and skew >= 150.0:
            vix_leg = " + `VIX` call spreads" if allow_vix_calls else " (skip `VIX` calls with elevated `VVIX`)"
            wing = f"use ATM/25Δ `SPX`/`QQQ` put spreads (sell rich OTM wing as `SKEW` >= 150){vix_leg}"
        else:
            wing = "own outright ATM/25Δ `SPX`/`QQQ` puts or calendar put spreads"
        fwd_note = f", fwd {vrp_fwd:+.1f}" if vrp_fwd is not None else ""
        return f"Negative VRP ({vrp:+.1f} pts 21D{fwd_note}: VIX below realized vol) — index gamma is underpriced; {wing}"
    # Realized vol decaying rapidly: trailing 21D VRP negative only from old shocks while 5D RV sits below VIX
    if vrp is not None and vrp <= -2.0 and vrp_5d is not None and vrp_5d > 0.0 and (vix is None or vix < 22.0):
        skew_note = " (sell rich lower wing)" if (skew is not None and skew >= 150.0) else ""
        healing_note = ""
        if post_crush_healing:
            crush_bit = f", `VIX` 5D {vix_5d_chg:+.1f} pts" if (vix_5d_chg is not None and vix_5d_chg <= -2.0) else ""
            healing_note = (
                f" — Post-Crush VRP Healing linked to Vol-Control roll-off pipeline{crush_bit} "
                "(not complacency; avoid over-hedging into mechanical re-leveraging)"
            )
        return (
            f"Transitioning VRP (21D {vrp:+.1f} pts vs 5D {vrp_5d:+.1f} pts — trailing shocks decaying, short-term RV below VIX) — "
            f"avoid buying outright ATM puts/VIX calls; use defined-risk `SPX`/`QQQ` put spreads or collars{skew_note}{healing_note}"
        )
    if vrp_fwd is not None and vrp_fwd >= 4.0 and (vix is None or vix < 22.0):
        return (
            f"Rich forward VRP ({vrp_fwd:+.1f} pts: VIX well above EWMA realized vol) — index gamma is expensive; "
            "favor financed `SPX`/`QQQ` put spreads or collars over outright long vol"
        )
    if vvix is not None and vvix >= 115.0:
        return (
            f"Elevated vol-of-vol (`VVIX` {vvix:.1f}) — use defined-risk `SPX`/`QQQ` put spreads or collars; "
            "avoid buying expensive `VIX` calls"
        )
    if skew is not None and skew >= 150.0:
        vix_leg = (
            " or `VIX` call spreads (exploiting depressed `VVIX` < 90)"
            if (vvix is not None and vvix < 90.0)
            else ""
        )
        return (
            f"Steep OTM tail skew (`SKEW` {skew:.1f}) — do NOT overpay for naked far-OTM crash puts; "
            f"fund `SPX`/`QQQ` 25Δ/10Δ put spreads (monetizing rich lower wing){vix_leg}"
        )
    if spot_up_vol_up:
        sk_ctx = f" ({skew_source_note})" if skew_source_note else ""
        flat_note = " with flattened put skew" if skew_25d_flat else ""
        return (
            f"Spot-Up / Vol-Up call chase{flat_note}{sk_ctx} — monetize elevated upside call bid via "
            "zero-cost collars or cheap 1–2M `SPX`/`QQQ` downside put spreads"
        )
    if vix is not None and vix <= 16.0 and (skew is None or skew < 140.0):
        return (
            "Low VIX + flat crash skew — outright OTM `SPX`/`QQQ` puts or put backspreads offer asymmetric cheap convexity"
        )
    if cor1m_pinch is True or (cor1m_pinch is None and cor1m is not None and cor1m <= 14.0):
        return (
            "Dispersion pinch active — favor index (`SPX`/`QQQ`) put spreads over single-stock puts "
            "to capture correlation-snapback convexity"
        )
    return "Standard 1–2M `SPX`/`QQQ` put spreads sized to net beta"


def _parse_finviz_screener_view(view: str, tickers: list[str]) -> dict[str, dict[str, str]]:
    """Fetch a Finviz screener view (171=Technical, 141=Performance) for multiple tickers in one request."""
    url = f"https://finviz.com/screener.ashx?v={view}&t={','.join(tickers)}"
    html = http_get(url, timeout=18).decode("utf-8", errors="replace")
    return _common_parse_finviz_screener_html(html, tickers)


def fetch_finviz_etf(ticker: str, *, raise_on_blocked: bool = False) -> dict[str, str]:
    """Single-ticker fallback via Finviz quote page."""
    url = f"https://finviz.com/quote.ashx?t={urllib.parse.quote(ticker)}"
    fields = [
        "Price",
        "Change",
        "SMA20",
        "SMA50",
        "SMA200",
        "Volatility",
        "RSI (14)",
        "Rel Volume",
        "Perf Week",
        "Perf Month",
        "Perf YTD",
    ]
    out: dict[str, str] = {}
    try:
        html = http_get(url, timeout=12).decode("utf-8", errors="replace")
        clean = _common_extract_finviz_snapshot_cells(html, table_class="")
        for label in fields:
            if label in clean:
                idx = clean.index(label)
                if idx + 1 < len(clean) and clean[idx + 1] and clean[idx + 1] != "-":
                    out[label] = clean[idx + 1]
    except Exception as exc:
        print(f"[warn] Finviz ETF unavailable ({ticker}): {exc}", file=sys.stderr)
        if raise_on_blocked and is_http_auth_or_blocked(exc):
            raise
    return out


def fetch_finviz_etf_batch(tickers: list[str], *, chunk_size: int = 20) -> dict[str, dict[str, str]]:
    """Fetch technical + performance fields for ETFs in <=20-ticker chunks (avoids Finviz pagination truncation & HTTP 429)."""
    out: dict[str, dict[str, str]] = {}
    screener_blocked = False
    step = max(1, int(chunk_size))
    chunks = [tickers[i : i + step] for i in range(0, len(tickers), step)]
    req_idx = 0
    for chunk in chunks:
        if screener_blocked:
            break
        try:
            if req_idx > 0:
                time.sleep(0.45)
            tech = _parse_finviz_screener_view("171", chunk)
            req_idx += 1
            time.sleep(0.45)
            perf = _parse_finviz_screener_view("141", chunk)
            req_idx += 1
            for tk in chunk:
                t_row = tech.get(tk, {})
                p_row = perf.get(tk, {})
                if not t_row and not p_row:
                    continue
                v1w = p_row.get("volatility1w", "")
                v4w = p_row.get("volatility4w", "")
                vol_str = f"{v1w} {v4w}".strip()
                entry: dict[str, str] = {}
                mapping = {
                    "Price": t_row.get("price") or p_row.get("price"),
                    "Change": t_row.get("change") or p_row.get("change"),
                    "SMA20": t_row.get("sma20"),
                    "SMA50": t_row.get("sma50"),
                    "SMA200": t_row.get("sma200"),
                    "RSI (14)": t_row.get("rsi"),
                    "Rel Volume": p_row.get("relativeVolume"),
                    "Perf Week": p_row.get("perf1w"),
                    "Perf Month": p_row.get("perf4w"),
                    "Perf YTD": p_row.get("perfYtd"),
                    "Volatility": vol_str or None,
                }
                for k, v in mapping.items():
                    if v and v != "-":
                        entry[k] = v
                if entry:
                    out[tk] = entry
        except Exception as exc:
            print(f"[warn] Finviz batch screener failed ({exc}); falling back to individual quotes", file=sys.stderr)
            if is_http_auth_or_blocked(exc):
                screener_blocked = True
                break

    fallback_idx = 0
    for tk in tickers:
        if tk not in out:
            if fallback_idx > 0 or not screener_blocked:
                time.sleep(0.9)
            fallback_idx += 1
            try:
                pos = fetch_finviz_etf(tk, raise_on_blocked=True)
            except Exception as exc:
                if is_http_auth_or_blocked(exc):
                    break
                pos = {}
            if pos:
                out[tk] = pos
    return out


def compute_cta_metrics(pos: dict[str, str]) -> dict[str, Any]:
    """Compute implied 20/50/200-DMA trigger levels, directional cliffs, 1W/1M RV, and CTA score (-100..+100).

    Normative spec: docs/specs/positioning/cta-shock.md.
    """
    px = _parse_float(pos.get("Price"))
    sma20 = _parse_float(pos.get("SMA20"))
    sma50 = _parse_float(pos.get("SMA50"))
    sma200 = _parse_float(pos.get("SMA200"))

    triggers: dict[str, float | None] = {"dma20": None, "dma50": None, "dma200": None}
    if px is not None and px > 0:
        if sma20 is not None and (1.0 + sma20 / 100.0) > 0:
            triggers["dma20"] = px / (1.0 + sma20 / 100.0)
        if sma50 is not None and (1.0 + sma50 / 100.0) > 0:
            triggers["dma50"] = px / (1.0 + sma50 / 100.0)
        if sma200 is not None and (1.0 + sma200 / 100.0) > 0:
            triggers["dma200"] = px / (1.0 + sma200 / 100.0)

    # Weighted CTA trend score: 25% 20-DMA, 35% 50-DMA, 40% 200-DMA
    score = 0.0
    weight_sum = 0.0
    for pct, w in ((sma20, 25.0), (sma50, 35.0), (sma200, 40.0)):
        if pct is not None:
            sig = max(-1.0, min(1.0, pct / 5.0))
            score += sig * w
            weight_sum += w
    raw_score = (score / weight_sum) * 100.0 if weight_sum > 0 else 0.0
    norm_score = int(round(raw_score))

    # Finviz Volatility is "weekly_range% monthly_range%" (daily high-low range);
    # approximate annualized close-to-close realized vol via Parkinson factor (~0.60 * range * sqrt(252))
    vol_raw = (pos.get("Volatility") or "").split()
    rv_1w = rv_1m = None
    if len(vol_raw) >= 1:
        v1 = _parse_float(vol_raw[0])
        if v1 is not None and v1 > 0:
            rv_1w = round(v1 * 0.60 * math.sqrt(252), 1)
    if len(vol_raw) >= 2:
        v2 = _parse_float(vol_raw[1])
        if v2 is not None and v2 > 0:
            rv_1m = round(v2 * 0.60 * math.sqrt(252), 1)

    # Directional cliffs: 0.0 <= sma <= 1.5 = downside sell cliff; -1.5 <= sma < 0.0 = upside reclaim cliff
    sell_cliff_flags: list[str] = []
    reclaim_cliff_flags: list[str] = []
    for lbl, sma_val in (("50D", sma50), ("200D", sma200)):
        if sma_val is None:
            continue
        if 0.0 <= sma_val <= 1.5:
            sell_cliff_flags.append(f"{lbl} ({sma_val:+.2f}%)")
        elif -1.5 <= sma_val < 0.0:
            reclaim_cliff_flags.append(f"{lbl} ({sma_val:+.2f}%)")

    return {
        "price": px,
        "chg_1d": _parse_float(pos.get("Change")),
        "sma20": sma20,
        "sma50": sma50,
        "sma200": sma200,
        "rsi": _parse_float(pos.get("RSI (14)")),
        "triggers": triggers,
        "cta_score_raw": raw_score,
        "cta_score": norm_score,
        "rv_1w_est": rv_1w,
        "rv_1m_est": rv_1m,
        "rel_vol": _parse_float(pos.get("Rel Volume")),
        "perf_1w": _parse_float(pos.get("Perf Week")),
        "perf_1m": _parse_float(pos.get("Perf Month")),
        "perf_ytd": _parse_float(pos.get("Perf YTD")),
        "sell_cliff_flags": sell_cliff_flags,
        "reclaim_cliff_flags": reclaim_cliff_flags,
        "cliff_flags": list(sell_cliff_flags),
    }


def _cta_row_raw_score(row: dict[str, Any]) -> float:
    m = row["metrics"]
    raw = m.get("cta_score_raw")
    return float(raw) if raw is not None else float(m.get("cta_score", 0.0))


def compute_weighted_cta_score(cta_rows: list[dict[str, Any]]) -> tuple[int, int]:
    """Return (equal_weight_score, notional_weighted_score) across SPY (50%), QQQ (35%), IWM (15%)."""
    eq_rows = [r for r in cta_rows if r["ticker"] in ("SPY", "QQQ", "IWM")]
    if not eq_rows:
        return 0, 0
    eq_avg = int(round(sum(_cta_row_raw_score(r) for r in eq_rows) / len(eq_rows)))
    w_sum = sum(CTA_EQUITY_WEIGHTS.get(r["ticker"], 0.0) for r in eq_rows)
    if w_sum <= 0:
        return eq_avg, eq_avg
    w_avg = int(
        round(
            sum(_cta_row_raw_score(r) * CTA_EQUITY_WEIGHTS.get(r["ticker"], 0.0) for r in eq_rows) / w_sum
        )
    )
    return eq_avg, w_avg


def compute_vol_control_allocation(vix: float | None, rv_1m_est: float | None, target_vol: float = 10.0) -> float | None:
    """Estimate 10%-target Vol-Control fund equity allocation % (capped at 150%; spec: docs/specs/positioning/vol-control.md)."""
    if target_vol <= 0:
        return None
    has_rv = rv_1m_est is not None and rv_1m_est > 0
    has_vix = vix is not None and vix > 0
    if has_rv and has_vix:
        eff_vol = 0.70 * rv_1m_est + 0.30 * vix  # type: ignore[operator]
    elif has_rv:
        eff_vol = rv_1m_est  # type: ignore[assignment]
    elif has_vix:
        eff_vol = vix  # type: ignore[assignment]
    else:
        return None
    return round(min(150.0, (target_vol / eff_vol) * 100.0), 1)


def _compute_tsmom_at(closes: list[float], ref_vol_pct: float | None) -> int | None:
    """Compute multi-speed volatility-scaled CTA TSMOM score (-100..+100): 21D (15%), 63D (25%), 126D (30%), 252D (30%)."""
    if ref_vol_pct is None or ref_vol_pct <= 0 or len(closes) < 22:
        return None
    t_sum = 0.0
    w_sum = 0.0
    for lookback, w in ((21, 15.0), (63, 25.0), (126, 30.0), (252, 30.0)):
        if len(closes) > lookback:
            ret_k = math.log(closes[-1] / closes[-1 - lookback])
            horizon_sigma = (ref_vol_pct / 100.0) * math.sqrt(lookback / 252.0)
            if horizon_sigma > 0:
                z = ret_k / horizon_sigma
                sig = max(-1.0, min(1.0, z / 2.0))
                t_sum += sig * w
                w_sum += w
    return int(round((t_sum / w_sum) * 100.0)) if w_sum > 0 else None


def _compute_qtd_return_pct(cleaned: list[tuple[str, float, float | None, float | None, float | None, int]]) -> float | None:
    """Return quarter-to-date % change anchored to the final close of the preceding calendar quarter."""
    if len(cleaned) < 2:
        return None
    last_d, last_c = cleaned[-1][0], cleaned[-1][1]
    try:
        ld = dt.date.fromisoformat(last_d[:10])
    except ValueError:
        return None
    cur_q = (ld.year, (ld.month - 1) // 3)
    prev_q_close = None
    for d, c, *_ in cleaned:
        try:
            dd = dt.date.fromisoformat(d[:10])
        except ValueError:
            continue
        if (dd.year, (dd.month - 1) // 3) < cur_q:
            prev_q_close = c
    if prev_q_close is None or prev_q_close <= 0:
        return None
    return round(((last_c / prev_q_close) - 1.0) * 100.0, 2)


def compute_ohlcv_analytics(bars: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute true close-to-close RV, EWMA RV, overnight gap share, exact 21D/10D shock roll-off, QTD return, and vol-scaled TSMOM.

    Expects chronological or unordered OHLCV bar dicts containing `date` and positive `close` (optional `open`, `high`, `low`, `volume`).
    Normative specs: docs/specs/positioning/vol-control.md and docs/specs/positioning/cta-shock.md.
    """
    core = compute_ohlcv_core(coerce_ohlcv_bars(bars), rv_decimals=2)
    if not core:
        return {}

    cleaned = core["cleaned"]
    closes = core["closes"]
    log_rets = core["log_rets"]
    all_lrs = core["all_lrs"]
    rv_5d = core["rv_5d"]
    rv_10d = core["rv_10d"]
    rv_21d = core["rv_21d"]
    rv_63d = core["rv_63d"]
    rv_ewma = core.get("rv_ewma")
    gap_vol_ratio = core["gap_vol_ratio"]
    _rms_ann = core["rms_ann"]

    # Exact 21D Vol-Control shock-day roll-off calendar (5D, 10D, and full 21D steady-state horizons)
    rolloff_5d: list[dict[str, Any]] = []
    rolloff_5d_rms = None
    rem_16d_ss = None
    rem_11d_ss = None
    proj_rv_21d_at_rv5 = None
    proj_rv_21d_at_50bp = None
    proj_rv_21d_at_100bp = None
    proj_rv_10d_at_rv5 = None
    proj_rv_10d_at_50bp = None
    proj_rv_10d_at_100bp = None
    proj_rv_full21_at_rv5 = None
    proj_rv_full21_at_50bp = None
    proj_rv_full21_at_100bp = None
    locked_shocks: list[dict[str, Any]] = []
    if len(log_rets) >= 21:
        win21 = log_rets[-21:]
        oldest5 = win21[:5]
        for idx, (d, pct, _) in enumerate(oldest5, 1):
            rolloff_5d.append({"t_plus": idx, "date": d, "pct": round(pct, 2)})
        rolloff_5d_rms = _rms_ann([x[2] for x in oldest5])
        rem_16d_ss = sum(x[2] * x[2] for x in win21[5:])
        rem_11d_ss = sum(x[2] * x[2] for x in win21[10:])
        rv5_daily = math.sqrt(sum(r * r for r in all_lrs[-5:]) / 5.0)
        ann_scale = math.sqrt(252.0) * 100.0
        proj_rv_21d_at_rv5 = round(math.sqrt((rem_16d_ss + 5.0 * (rv5_daily ** 2)) / 21.0) * ann_scale, 2)
        proj_rv_21d_at_50bp = round(math.sqrt((rem_16d_ss + 5.0 * (0.005 ** 2)) / 21.0) * ann_scale, 2)
        proj_rv_21d_at_100bp = round(math.sqrt((rem_16d_ss + 5.0 * (0.010 ** 2)) / 21.0) * ann_scale, 2)
        proj_rv_10d_at_rv5 = round(math.sqrt((rem_11d_ss + 10.0 * (rv5_daily ** 2)) / 21.0) * ann_scale, 2)
        proj_rv_10d_at_50bp = round(math.sqrt((rem_11d_ss + 10.0 * (0.005 ** 2)) / 21.0) * ann_scale, 2)
        proj_rv_10d_at_100bp = round(math.sqrt((rem_11d_ss + 10.0 * (0.010 ** 2)) / 21.0) * ann_scale, 2)
        proj_rv_full21_at_rv5 = round(rv5_daily * ann_scale, 2)
        proj_rv_full21_at_50bp = round(0.005 * ann_scale, 2)
        proj_rv_full21_at_100bp = round(0.010 * ann_scale, 2)
        for idx, (d, pct, _) in enumerate(win21, 1):
            if abs(pct) >= 1.50:
                locked_shocks.append({"t_plus": idx, "date": d, "pct": round(pct, 2)})

    # Multi-speed volatility-scaled CTA TSMOM score (-100..+100) + 5-session flow delta
    ref_vol = rv_63d or rv_21d
    tsmom_score = _compute_tsmom_at(closes, ref_vol)
    tsmom_5d_chg = None
    if tsmom_score is not None and len(closes) >= 27 and len(all_lrs) >= 26:
        prev_lrs = all_lrs[:-5]
        prev_ref_vol = _rms_ann(prev_lrs[-63:]) if len(prev_lrs) >= 63 else (_rms_ann(prev_lrs[-21:]) if len(prev_lrs) >= 21 else None)
        prev_tsmom = _compute_tsmom_at(closes[:-5], prev_ref_vol)
        if prev_tsmom is not None:
            tsmom_5d_chg = tsmom_score - prev_tsmom

    return {
        "as_of": cleaned[-1][0],
        "bars": len(cleaned),
        "close": round(closes[-1], 2),
        "closes": closes,
        "date_closes": [(row[0], row[1]) for row in cleaned],
        "qtd_ret_pct": _compute_qtd_return_pct(cleaned),
        "rv_5d": rv_5d,
        "rv_10d": rv_10d,
        "rv_21d": rv_21d,
        "rv_63d": rv_63d,
        "rv_ewma": rv_ewma,
        "gap_vol_ratio": gap_vol_ratio,
        "rolloff_5d": rolloff_5d,
        "rolloff_5d_rms": rolloff_5d_rms,
        "rem_16d_ss": rem_16d_ss,
        "rem_11d_ss": rem_11d_ss,
        "proj_rv_21d_at_rv5": proj_rv_21d_at_rv5,
        "proj_rv_21d_at_50bp": proj_rv_21d_at_50bp,
        "proj_rv_21d_at_100bp": proj_rv_21d_at_100bp,
        "proj_rv_10d_at_rv5": proj_rv_10d_at_rv5,
        "proj_rv_10d_at_50bp": proj_rv_10d_at_50bp,
        "proj_rv_10d_at_100bp": proj_rv_10d_at_100bp,
        "proj_rv_full21_at_rv5": proj_rv_full21_at_rv5,
        "proj_rv_full21_at_50bp": proj_rv_full21_at_50bp,
        "proj_rv_full21_at_100bp": proj_rv_full21_at_100bp,
        "locked_shocks": locked_shocks,
        "tsmom_score": tsmom_score,
        "tsmom_5d_chg": tsmom_5d_chg,
        "log_rets": log_rets,
    }


def compute_risk_parity_metrics(
    spy_ohlcv: dict[str, Any] | None,
    tlt_ohlcv: dict[str, Any] | None,
    *,
    move_spot: float | None = None,
    vxtlt: float | None = None,
    target_vol: float = 10.0,
) -> dict[str, Any]:
    """Model Risk-Parity cross-asset stress via rolling SPY-TLT stock-bond correlation and bond vol (MOVE / VXTLT).

    When stock-bond correlation turns strongly positive (>= +0.25) alongside elevated bond vol, bonds stop
    hedging equities and risk-parity portfolio variance spikes, forcing simultaneous cross-asset de-leveraging.
    """
    spy_rets = (spy_ohlcv or {}).get("log_rets") or []
    tlt_rets = (tlt_ohlcv or {}).get("log_rets") or []
    spy_map = {d: lr for d, _, lr in spy_rets}
    paired = [(spy_map[d], lr) for d, _, lr in tlt_rets if d in spy_map]

    def _corr(pairs: list[tuple[float, float]]) -> float | None:
        if len(pairs) < 5:
            return None
        xs = [a for a, _ in pairs]
        ys = [b for _, b in pairs]
        mx, my = statistics.mean(xs), statistics.mean(ys)
        vx = sum((a - mx) ** 2 for a in xs)
        vy = sum((b - my) ** 2 for b in ys)
        if vx <= 0 or vy <= 0:
            return None
        return round(sum((a - mx) * (b - my) for a, b in pairs) / math.sqrt(vx * vy), 2)

    corr_21d = _corr(paired[-21:]) if len(paired) >= 21 else None
    corr_63d = _corr(paired[-63:]) if len(paired) >= 63 else None
    corr_126d = _corr(paired[-126:]) if len(paired) >= 126 else None

    spy_rv = (spy_ohlcv or {}).get("rv_21d")
    tlt_rv = (tlt_ohlcv or {}).get("rv_21d")
    rp_port_vol = None
    rp_implied_lev = None
    if spy_rv and spy_rv > 0 and tlt_rv and tlt_rv > 0 and corr_63d is not None:
        # Inverse-vol equal-risk weights normalized to 100% unlevered baseline, then scaled to 10%-target portfolio vol
        inv_s, inv_b = 1.0 / spy_rv, 1.0 / tlt_rv
        we = inv_s / (inv_s + inv_b)
        wb = inv_b / (inv_s + inv_b)
        corr_eff = max(-0.99, min(0.99, corr_63d))
        var_p = (we * spy_rv) ** 2 + (wb * tlt_rv) ** 2 + 2.0 * corr_eff * (we * spy_rv) * (wb * tlt_rv)
        if var_p > 0:
            rp_port_vol = round(math.sqrt(var_p), 2)
            rp_implied_lev = round(min(250.0, (target_vol / rp_port_vol) * 100.0), 1)

    bond_vol_elevated = bool(
        (move_spot is not None and move_spot >= 105.0)
        or (move_spot is None and vxtlt is not None and vxtlt >= 15.5)
        or (tlt_rv is not None and tlt_rv >= 15.0)
    )
    corr_hostile = bool(corr_63d is not None and corr_63d >= 0.25)
    stress = bool(corr_hostile and (bond_vol_elevated or (move_spot is not None and move_spot >= 95.0) or (vxtlt is not None and vxtlt >= 14.0)))

    if stress:
        read = "**RISK-PARITY DE-LEVERAGING RISK** — positive stock-bond correlation removes bond hedge while duration vol stays elevated"
    elif corr_hostile:
        read = "Stock-bond correlation positive (`>= +0.25`) — fragile diversification buffer if bond vol spikes"
    elif bond_vol_elevated:
        read = "Elevated rates volatility — duration sizing constrained despite negative stock-bond correlation"
    elif corr_63d is not None:
        read = f"Bonds hedging equities (`63D corr {corr_63d:+.2f}`) — constructive for risk-parity carry"
    else:
        read = "Duration vol tracked via CBOE `VXTLT` / `MOVE`"

    return {
        "corr_21d": corr_21d,
        "corr_63d": corr_63d,
        "corr_126d": corr_126d,
        "rp_port_vol": rp_port_vol,
        "rp_implied_lev": rp_implied_lev,
        "bond_vol_elevated": bond_vol_elevated,
        "corr_hostile": corr_hostile,
        "stress": stress,
        "read": read,
    }


def _vol_ctrl_dollar_range(delta_pp: float | None) -> tuple[float, float] | None:
    if delta_pp is None:
        return None
    frac = delta_pp / 100.0
    return (round(frac * VOL_CONTROL_AUM_LOW_B, 1), round(frac * VOL_CONTROL_AUM_HIGH_B, 1))


def compute_vol_control_details(
    vix: float | None,
    rv_1w: float | None,
    rv_1m: float | None,
    target_vol: float = 10.0,
    *,
    ohlcv_rolloff: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute Fast vs Blended Vol-Control allocations, exact 5D/10D/21D roll-off deltas, $B flow est, and breakeven %.

    When `ohlcv_rolloff` (from `compute_ohlcv_analytics`) provides true close-to-close `rv_5d`, `rv_21d`, and
    projected window RVs, exact remaining-variance roll-off is used instead of the smooth 16/21 blend.
    Normative spec: docs/specs/positioning/vol-control.md.
    """
    use_c2c = bool(
        isinstance(ohlcv_rolloff, dict)
        and ohlcv_rolloff.get("rv_21d") is not None
        and float(ohlcv_rolloff["rv_21d"]) > 0
    )
    eff_rv_1m = float(ohlcv_rolloff["rv_21d"]) if use_c2c else rv_1m  # type: ignore[index]
    eff_rv_1w = (
        float(ohlcv_rolloff["rv_5d"])
        if (use_c2c and ohlcv_rolloff.get("rv_5d") is not None and float(ohlcv_rolloff["rv_5d"]) > 0)  # type: ignore[union-attr]
        else rv_1w
    )

    has_rv1m = eff_rv_1m is not None and eff_rv_1m > 0
    has_rv1w = eff_rv_1w is not None and eff_rv_1w > 0
    has_vix = vix is not None and vix > 0

    if use_c2c and has_vix:
        vol_source = "c2c_blended_rv_vix"
    elif use_c2c:
        vol_source = "c2c_rv_only"
    elif has_rv1m and has_vix:
        vol_source = "blended_rv_vix"
    elif has_rv1m:
        vol_source = "rv_only"
    elif has_vix:
        vol_source = "vix_fallback"
    else:
        vol_source = "unavailable"

    blended = compute_vol_control_allocation(vix, eff_rv_1m, target_vol=target_vol)
    fast_cur = round(min(150.0, (target_vol / eff_rv_1m) * 100.0), 1) if (has_rv1m and target_vol > 0) else None
    # Steady-state allocation if current 1W RV persists for a full 21D window while VIX holds steady
    proj_blended = compute_vol_control_allocation(vix, eff_rv_1w, target_vol=target_vol) if has_rv1w else None

    def _proj_pair(rv_val: Any) -> tuple[float | None, float | None]:
        if rv_val is None:
            return None, None
        al = compute_vol_control_allocation(vix, float(rv_val), target_vol=target_vol)
        dp = round(al - blended, 1) if (al is not None and blended is not None) else None
        return al, dp

    alloc_5d_calm = delta_5d_calm = alloc_5d_active = delta_5d_active = None
    alloc_10d = delta_10d = alloc_10d_calm = delta_10d_calm = alloc_10d_active = delta_10d_active = None
    alloc_21d = delta_21d = alloc_21d_calm = delta_21d_calm = alloc_21d_active = delta_21d_active = None

    if use_c2c and ohlcv_rolloff and ohlcv_rolloff.get("proj_rv_21d_at_rv5") is not None:
        alloc_5d = compute_vol_control_allocation(vix, float(ohlcv_rolloff["proj_rv_21d_at_rv5"]), target_vol=target_vol)
        alloc_5d_calm, delta_5d_calm = _proj_pair(ohlcv_rolloff.get("proj_rv_21d_at_50bp"))
        alloc_5d_active, delta_5d_active = _proj_pair(ohlcv_rolloff.get("proj_rv_21d_at_100bp"))
        alloc_10d, delta_10d = _proj_pair(ohlcv_rolloff.get("proj_rv_10d_at_rv5"))
        alloc_10d_calm, delta_10d_calm = _proj_pair(ohlcv_rolloff.get("proj_rv_10d_at_50bp"))
        alloc_10d_active, delta_10d_active = _proj_pair(ohlcv_rolloff.get("proj_rv_10d_at_100bp"))
        alloc_21d, delta_21d = _proj_pair(ohlcv_rolloff.get("proj_rv_full21_at_rv5"))
        alloc_21d_calm, delta_21d_calm = _proj_pair(ohlcv_rolloff.get("proj_rv_full21_at_50bp"))
        alloc_21d_active, delta_21d_active = _proj_pair(ohlcv_rolloff.get("proj_rv_full21_at_100bp"))
    elif has_rv1m and has_rv1w:
        # Variance-weighted 5/10-session-ahead 1M RV avoids 1/sigma linear convexity overstatement
        rv_1m_5d = math.sqrt((16.0 * (eff_rv_1m ** 2) + 5.0 * (eff_rv_1w ** 2)) / 21.0)  # type: ignore[operator]
        rv_1m_10d = math.sqrt((11.0 * (eff_rv_1m ** 2) + 10.0 * (eff_rv_1w ** 2)) / 21.0)  # type: ignore[operator]
        alloc_5d = compute_vol_control_allocation(vix, rv_1m_5d, target_vol=target_vol)
        alloc_10d, delta_10d = _proj_pair(rv_1m_10d)
        alloc_21d, delta_21d = proj_blended, (
            round(proj_blended - blended, 1) if (proj_blended is not None and blended is not None) else None
        )
    else:
        alloc_5d = None

    delta_5d = round(alloc_5d - blended, 1) if (alloc_5d is not None and blended is not None) else None
    high_vol_stress = bool((eff_rv_1w is not None and eff_rv_1w >= 16.0) or (vix is not None and vix >= 18.0))
    if delta_21d is not None and delta_21d >= THRESHOLDS.vc_pipe_buy_pp:
        pipeline_flow = "RE-LEVERAGING PIPELINE"
        pipeline_note = f"If 1W RV persists, 21D Vol-Control allocation expands {delta_21d:+.1f}pp as trailing shocks roll off"
    elif delta_21d is not None and delta_21d <= THRESHOLDS.vc_pipe_sell_pp and high_vol_stress:
        pipeline_flow = "DE-LEVERAGING PIPELINE"
        pipeline_note = f"If elevated 1W RV persists, 21D Vol-Control allocation contracts {delta_21d:+.1f}pp"
    else:
        pipeline_flow = "NEUTRAL"
        pipeline_note = "21D Vol-Control allocation pipeline broadly flat at current 1W RV"

    # Daily SPY close-to-close move % above which realized vol expands (annualized RV / sqrt(252))
    breakeven_daily_pct = round(eff_rv_1m / math.sqrt(252), 2) if has_rv1m else None
    return {
        "blended_alloc": blended,
        "fast_alloc": fast_cur,
        "projected_alloc": proj_blended,
        "alloc_5d": alloc_5d,
        "delta_5d_pp": delta_5d,
        "alloc_5d_calm": alloc_5d_calm,
        "delta_5d_calm_pp": delta_5d_calm,
        "alloc_5d_active": alloc_5d_active,
        "delta_5d_active_pp": delta_5d_active,
        "alloc_10d": alloc_10d,
        "delta_10d_pp": delta_10d,
        "alloc_10d_calm": alloc_10d_calm,
        "delta_10d_calm_pp": delta_10d_calm,
        "alloc_10d_active": alloc_10d_active,
        "delta_10d_active_pp": delta_10d_active,
        "alloc_21d": alloc_21d,
        "delta_21d_pp": delta_21d,
        "alloc_21d_calm": alloc_21d_calm,
        "delta_21d_calm_pp": delta_21d_calm,
        "alloc_21d_active": alloc_21d_active,
        "delta_21d_active_pp": delta_21d_active,
        "flow_b_range_5d": _vol_ctrl_dollar_range(delta_5d),
        "flow_b_range_21d": _vol_ctrl_dollar_range(delta_21d),
        "pipeline_flow": pipeline_flow,
        "pipeline_note": pipeline_note,
        "breakeven_daily_pct": breakeven_daily_pct,
        "rv_1w_used": eff_rv_1w,
        "rv_1m_used": eff_rv_1m,
        "vol_source": vol_source,
    }


def compute_vol_control_flow(
    rv_1w: float | None,
    rv_1m: float | None,
    vix_ratio: float | None,
    *,
    delta_5d_pp: float | None = None,
    rolloff_5d_rms: float | None = None,
    next_shock_t_plus: int | None = None,
    vix: float | None = None,
) -> tuple[str, str]:
    """Infer next 5-session Vol-Control marginal flow direction.

    When exact 21D roll-off analytics (`delta_5d_pp` & `rolloff_5d_rms`) are supplied, flow classification is
    anchored to actual rolling-off variance over T+1..T+5 so trapped later-window shocks cannot fabricate
    premature mechanical buying. A low-vol floor (`rv_1w >= 16%` or `vix >= 18`) prevents calm-tape `1/sigma`
    arithmetic noise from firing `FORCED SELLING`. Normative spec: docs/specs/positioning/vol-control.md.
    """
    if vix_ratio is not None and vix_ratio >= 1.00:
        return "FORCED SELLING", "VIX backwardation active; Vol-Control funds de-risking mechanically."
    high_vol_stress = bool((rv_1w is not None and rv_1w >= 16.0) or (vix is not None and vix >= 18.0))
    if delta_5d_pp is not None and rolloff_5d_rms is not None:
        if delta_5d_pp >= 1.5:
            return (
                "MECHANICAL BUYING",
                f"Exact T+1..T+5 roll-offs ({rolloff_5d_rms:.1f}% RMS) drop above 1W C2C RV ({_f(rv_1w, '.1f', '%')}) — projected {delta_5d_pp:+.1f}pp re-leveraging bid.",
            )
        if delta_5d_pp <= -5.0 and high_vol_stress:
            return (
                "FORCED SELLING",
                f"1W C2C RV ({_f(rv_1w, '.1f', '%')}) exceeds T+1..T+5 roll-offs ({rolloff_5d_rms:.1f}% RMS) under elevated vol — projected {delta_5d_pp:+.1f}pp allocation cut.",
            )
        if delta_5d_pp <= -1.5:
            return (
                "MILD TRIMMING",
                f"1W C2C RV ({_f(rv_1w, '.1f', '%')}) modestly above T+1..T+5 roll-offs ({rolloff_5d_rms:.1f}% RMS) in calm vol tape — projected {delta_5d_pp:+.1f}pp drift trim (not forced liquidation).",
            )
        unlock_s = f"; major shock roll-off unlocks at T+{next_shock_t_plus}" if next_shock_t_plus else ""
        return (
            "NEUTRAL",
            f"T+1..T+5 roll-offs ({rolloff_5d_rms:.1f}% RMS) align with 1W C2C RV ({_f(rv_1w, '.1f', '%')}) -> {delta_5d_pp:+.1f}pp 5D shift{unlock_s}.",
        )
    if rv_1w is not None and rv_1w > 0 and rv_1m is not None and rv_1m > 0:
        ratio = rv_1w / rv_1m
        if ratio <= 0.85:
            return (
                "MECHANICAL BUYING",
                f"1W RV ({rv_1w:.1f}%) well below 1M RV ({rv_1m:.1f}%) — shock days rolling off creates steady re-leveraging bid.",
            )
        if ratio >= 1.15 and high_vol_stress:
            return (
                "FORCED SELLING",
                f"1W RV ({rv_1w:.1f}%) outrunning 1M RV ({rv_1m:.1f}%) under elevated vol — rising realized vol forces allocation cuts.",
            )
        if ratio >= 1.15:
            return (
                "MILD TRIMMING",
                f"1W RV ({rv_1w:.1f}%) above 1M RV ({rv_1m:.1f}%) in low-vol regime — modest rebalancing trim without forced liquidation.",
            )
        return (
            "NEUTRAL",
            f"1W RV ({rv_1w:.1f}%) aligned with 1M RV ({rv_1m:.1f}%) — minimal mechanical vol-control turnover.",
        )
    return "NEUTRAL", "Insufficient realized-vol split for flow direction."


def compute_cta_shock_matrix(
    cta_rows: list[dict[str, Any]],
    *,
    spy_rv_1m: float | None = None,
    vix: float | None = None,
    spy_ohlcv: dict[str, Any] | None = None,
    ohlcv_map: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Simulate 1-week equity shock scenarios (+2%, Flat, -1.5%, -3%, -5%) across SPY/QQQ/IWM CTA + Vol-Control.

    When `ohlcv_map` supplies recent closes, a 5-session linear path recomputes drifting 20/50/200-DMAs and
    TSMOM scores instead of freezing moving averages at T+0. "Broad CTA Selling / Cliff De-risking" requires
    `w_delta <= -20` alone, a major SPY/QQQ 200D break with `w_delta <= -10`, or a major 50D break with
    `w_delta <= -15`; an isolated break with modest score change classifies as "Moderate CTA Supply (50D/200D break)".
    Normative spec: docs/specs/positioning/cta-shock.md.
    """
    eq_rows = [r for r in cta_rows if r["ticker"] in ("SPY", "QQQ", "IWM")]
    if not eq_rows:
        return []

    base_eq, base_w = compute_weighted_cta_score(eq_rows)
    spy_row = next((r for r in eq_rows if r["ticker"] == "SPY"), None)
    eff_rv_1m = (
        float(spy_ohlcv["rv_21d"])
        if (isinstance(spy_ohlcv, dict) and spy_ohlcv.get("rv_21d") is not None and float(spy_ohlcv["rv_21d"]) > 0)
        else (spy_rv_1m if (spy_rv_1m is not None and spy_rv_1m > 0) else (spy_row["metrics"]["rv_1m_est"] if spy_row else None))
    )
    base_vc_alloc = compute_vol_control_allocation(vix, eff_rv_1m, target_vol=10.0) if (eff_rv_1m or vix) else None
    rem_16d_ss = spy_ohlcv.get("rem_16d_ss") if isinstance(spy_ohlcv, dict) else None
    weekly_sigma_pct = (eff_rv_1m or vix) / math.sqrt(52.0) if ((eff_rv_1m or vix) and (eff_rv_1m or vix) > 0) else None  # type: ignore[operator]

    # Precompute baseline weighted TSMOM when OHLCV closes exist
    o_map = ohlcv_map or {}
    base_tsmom_pairs: list[tuple[str, int]] = []
    for r in eq_rows:
        oh = o_map.get(r["ticker"]) or (spy_ohlcv if r["ticker"] == "SPY" else None)
        if isinstance(oh, dict) and oh.get("tsmom_score") is not None:
            base_tsmom_pairs.append((r["ticker"], int(oh["tsmom_score"])))
    base_tsmom_wt: int | None = None
    if base_tsmom_pairs:
        tw = sum(CTA_EQUITY_WEIGHTS.get(tk, 0.0) for tk, _ in base_tsmom_pairs)
        if tw > 0:
            base_tsmom_wt = int(round(sum(s * CTA_EQUITY_WEIGHTS.get(tk, 0.0) for tk, s in base_tsmom_pairs) / tw))

    scenarios = [
        ("+2.0% Rally", 0.020),
        ("Flat (0.0%)", 0.0),
        ("-1.5% Pullback", -0.015),
        ("-3.0% Air-Pocket", -0.030),
        ("-5.0% Tail Shock", -0.050),
    ]
    results: list[dict[str, Any]] = []
    for label, shock in scenarios:
        above_cnt = 0
        total_cnt = 0
        scores: list[tuple[str, float]] = []
        sim_tsmom_pairs: list[tuple[str, int]] = []
        all_flips: list[str] = []
        major_flips: list[str] = []
        for r in eq_rows:
            m = r["metrics"]
            px = m.get("price")
            if px is None or px <= 0:
                continue
            oh = o_map.get(r["ticker"]) or (spy_ohlcv if r["ticker"] == "SPY" else None)
            hist_closes = (oh.get("closes") if isinstance(oh, dict) else None) or []
            sim_px = px * (1.0 + shock)
            # 5-step linear path to approximate rolling moving-average drift over 1 week
            sim_path = [px * (1.0 + shock * (step / 5.0)) for step in range(1, 6)]
            sim_closes = list(hist_closes) + sim_path if len(hist_closes) >= 20 else []
            tr = m["triggers"]
            s_sum = 0.0
            w_sum = 0.0
            for key, dma_label, win, w in (("dma20", "20D", 20, 25.0), ("dma50", "50D", 50, 35.0), ("dma200", "200D", 200, 40.0)):
                lvl = (sum(sim_closes[-win:]) / win) if len(sim_closes) >= win else tr.get(key)
                if lvl is None or lvl <= 0:
                    continue
                total_cnt += 1
                dist_pct = ((sim_px / lvl) - 1.0) * 100.0
                if dist_pct >= 0:
                    above_cnt += 1
                cur_dist = m.get(f"sma{dma_label[:-1]}")
                if shock != 0.0 and key in ("dma50", "dma200") and cur_dist is not None:
                    flip_txt = ""
                    if cur_dist >= 0 and dist_pct < 0:
                        flip_txt = f"{r['ticker']} breaks {dma_label}"
                    elif cur_dist < 0 and dist_pct >= 0:
                        flip_txt = f"{r['ticker']} reclaims {dma_label}"
                    if flip_txt:
                        all_flips.append(flip_txt)
                        if r["ticker"] in ("SPY", "QQQ"):
                            major_flips.append(flip_txt)
                s_sum += max(-1.0, min(1.0, dist_pct / 5.0)) * w
                w_sum += w
            if w_sum > 0:
                scores.append((r["ticker"], (s_sum / w_sum) * 100.0))
            if sim_closes and isinstance(oh, dict):
                ref_vol = oh.get("rv_63d") or oh.get("rv_21d")
                ts_sim = _compute_tsmom_at(sim_closes, ref_vol)
                if ts_sim is not None:
                    sim_tsmom_pairs.append((r["ticker"], ts_sim))

        comp = int(round(sum(s for _, s in scores) / len(scores))) if scores else 0
        wt_sum = sum(CTA_EQUITY_WEIGHTS.get(tk, 0.0) for tk, _ in scores)
        w_comp = int(round(sum(s * CTA_EQUITY_WEIGHTS.get(tk, 0.0) for tk, s in scores) / wt_sum)) if wt_sum > 0 else comp
        delta = comp - base_eq
        w_delta = w_comp - base_w

        tsmom_wt = tsmom_delta = None
        if base_tsmom_wt is not None and sim_tsmom_pairs:
            tw = sum(CTA_EQUITY_WEIGHTS.get(tk, 0.0) for tk, _ in sim_tsmom_pairs)
            if tw > 0:
                tsmom_wt = int(round(sum(s * CTA_EQUITY_WEIGHTS.get(tk, 0.0) for tk, s in sim_tsmom_pairs) / tw))
                tsmom_delta = tsmom_wt - base_tsmom_wt

        has_major_break_200 = any("breaks 200D" in n for n in major_flips)
        has_major_break_50 = any("breaks 50D" in n for n in major_flips)
        has_major_reclaim = any("reclaims" in n for n in major_flips)

        if shock == 0.0:
            flow = "Minimal Marginal CTA Turnover (Hold)"
        elif w_delta <= -20 or (has_major_break_200 and w_delta <= -10) or (has_major_break_50 and w_delta <= -15):
            flow = "Broad CTA Selling / Cliff De-risking"
        elif has_major_break_50 or has_major_break_200:
            flow = "Moderate CTA Supply (50D/200D break)"
        elif w_delta >= 18 or (w_delta >= 10 and has_major_reclaim):
            flow = "CTA Buying / Short-Covering Acceleration"
        elif abs(w_delta) <= 4:
            flow = "Minimal Marginal CTA Turnover (Hold)"
        elif w_delta > 4:
            flow = "Modest CTA Re-Risking Bid"
        else:
            flow = "Moderate CTA Supply"

        sigma_mult = round((shock * 100.0) / weekly_sigma_pct, 2) if weekly_sigma_pct else None

        # Combined 1W Vol-Control allocation delta under this equity shock (spot-vol beta + 5D variance update)
        vc_delta_pp = None
        if base_vc_alloc is not None and eff_rv_1m is not None and eff_rv_1m > 0:
            if shock == 0.0:
                # Calm flat tape (~0.50%/d daily moves)
                sim_daily_rms = 0.005
                sim_vix = vix
            else:
                # Clustered 5-session path matching a weekly shock S has daily RMS ~ |S| / sqrt(5)
                sim_daily_rms = max(0.005, abs(shock) / math.sqrt(5.0))
                # Empirical SPX spot-vol beta: -1% equity shock lifts VIX ~ +1.5 pts; +2% rally trims ~ -1.5 pts
                vix_shift = (-1.5 * (shock * 100.0)) if shock < 0 else (-0.75 * (shock * 100.0))
                sim_vix = max(10.0, vix + vix_shift) if vix is not None else None
            if rem_16d_ss is not None:
                sim_rv21 = math.sqrt((float(rem_16d_ss) + 5.0 * (sim_daily_rms ** 2)) / 21.0) * math.sqrt(252.0) * 100.0
            else:
                sim_rv5_ann = sim_daily_rms * math.sqrt(252.0) * 100.0
                sim_rv21 = math.sqrt((16.0 * (eff_rv_1m ** 2) + 5.0 * (sim_rv5_ann ** 2)) / 21.0)
            sim_alloc = compute_vol_control_allocation(sim_vix, sim_rv21, target_vol=10.0)
            if sim_alloc is not None:
                vc_delta_pp = round(sim_alloc - base_vc_alloc, 1)

        results.append(
            {
                "scenario": label,
                "shock": shock,
                "sigma_mult": sigma_mult,
                "above": above_cnt,
                "total": total_cnt,
                "cta_score": comp,
                "weighted_score": w_comp,
                "delta_score": delta,
                "weighted_delta": w_delta,
                "tsmom_weighted": tsmom_wt,
                "tsmom_delta": tsmom_delta,
                "vc_delta_pp": vc_delta_pp,
                "flow": flow,
                "flips": ", ".join(all_flips) if all_flips else "No major 50D/200D flips",
            }
        )
    return results


def _easter_date(year: int) -> dt.date:
    """Anonymous Gregorian algorithm for Easter Sunday (used solely for Good Friday NYSE holiday)."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    ell = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * ell) // 451
    month, day = divmod(h + ell - 7 * m + 114, 31)
    return dt.date(year, month, day + 1)


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> dt.date:
    first = dt.date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    return first + dt.timedelta(days=offset + 7 * (n - 1))


def _observed_holiday(d: dt.date) -> dt.date:
    if d.weekday() == 5:  # Saturday -> Friday
        return d - dt.timedelta(days=1)
    if d.weekday() == 6:  # Sunday -> Monday
        return d + dt.timedelta(days=1)
    return d


def _us_market_holidays(year: int) -> set[dt.date]:
    """Return standard NYSE full-day holiday dates for the given calendar year."""
    memorial = dt.date(year, 5, 31)
    while memorial.weekday() != 0:
        memorial -= dt.timedelta(days=1)
    holidays = {
        _observed_holiday(dt.date(year, 1, 1)),   # New Year's Day
        _nth_weekday(year, 1, 0, 3),              # MLK Jr. Day
        _nth_weekday(year, 2, 0, 3),              # Presidents' Day
        _easter_date(year) - dt.timedelta(days=2),  # Good Friday
        memorial,                                  # Memorial Day
        _observed_holiday(dt.date(year, 6, 19)),  # Juneteenth
        _observed_holiday(dt.date(year, 7, 4)),   # Independence Day
        _nth_weekday(year, 9, 0, 1),              # Labor Day
        _nth_weekday(year, 11, 3, 4),             # Thanksgiving
        _observed_holiday(dt.date(year, 12, 25)), # Christmas
    }
    return holidays


def _prev_trading_day(d: dt.date) -> dt.date:
    """Shift weekend or NYSE holiday backward to the nearest prior trading day."""
    hols = _us_market_holidays(d.year) | _us_market_holidays(d.year - 1)
    cur = d
    while cur.weekday() >= 5 or cur in hols:
        cur -= dt.timedelta(days=1)
    return cur


def _third_friday(year: int, month: int) -> dt.date:
    first = dt.date(year, month, 1)
    days_to_fri = (4 - first.weekday()) % 7
    return first + dt.timedelta(days=days_to_fri + 14)


def _vix_expiration(year: int, month: int) -> dt.date:
    """Standard CBOE VIX expiration: the Wednesday 30 calendar days prior to the *following* month's 3rd Friday."""
    next_y = year + (1 if month == 12 else 0)
    next_m = 1 if month == 12 else month + 1
    return _prev_trading_day(_third_friday(next_y, next_m) - dt.timedelta(days=30))


def us_market_date(now_utc: dt.datetime) -> dt.date:
    """Convert a UTC timestamp to the US Eastern (America/New_York) calendar date (spec: docs/specs/positioning/cot-calendar.md)."""
    return _common_us_market_date(now_utc)


def is_quarterly_roll_date(date_str: str) -> bool:
    """Return True if a COT date falls within +/-7 calendar days of Mar/Jun/Sep/Dec Quad Witching."""
    try:
        d = dt.date.fromisoformat(date_str[:10])
    except ValueError:
        return False
    if d.month not in (3, 6, 9, 12):
        return False
    qw = _prev_trading_day(_third_friday(d.year, d.month))
    return abs((d - qw).days) <= 7


def compute_mechanical_calendar(
    ref_date: dt.date,
    spy_rel_vol: float | None = None,
    *,
    spy_qtd_pct: float | None = None,
    tlt_qtd_pct: float | None = None,
) -> list[tuple[str, str]]:
    """Compute holiday-adjusted mechanical equity flow windows (VIXpiration, OpEx, QTD rebalance direction, Buyback Blackout, Holiday Tape)."""
    flags: list[tuple[str, str]] = []

    vixp = _vix_expiration(ref_date.year, ref_date.month)
    days_to_vixp = (vixp - ref_date).days
    if -1 <= days_to_vixp <= 3:
        flags.append(
            (
                "VIXpiration Window",
                f"VIX monthly expiry `{vixp.isoformat()}` ({days_to_vixp:+d}d) — VIX call/put & dealer vanna unclench window.",
            )
        )

    raw_opex = _third_friday(ref_date.year, ref_date.month)
    opex = _prev_trading_day(raw_opex)
    days_to_opex = (opex - ref_date).days
    is_quad = ref_date.month in (3, 6, 9, 12)
    if -2 <= days_to_opex <= 5:
        label = "Quad Witching OpEx" if is_quad else "Monthly OpEx"
        hol_note = " (holiday-adjusted Thu)" if opex != raw_opex else ""
        flags.append((label, f"Expiry `{opex.isoformat()}`{hol_note} ({days_to_opex:+d}d) — dealer gamma pin/unclench window."))

    next_month = dt.date(ref_date.year + (1 if ref_date.month == 12 else 0), 1 if ref_date.month == 12 else ref_date.month + 1, 1)
    raw_me = next_month - dt.timedelta(days=1)
    month_end = _prev_trading_day(raw_me)
    days_to_me = (month_end - ref_date).days
    if 0 <= days_to_me <= 5:
        me_label = "Quarter/Year-End Rebalance" if ref_date.month in (3, 6, 9, 12) else "Month-End Rebalance"
        dir_note = "pension/target-date equity-vs-bond rebalance flows"
        if spy_qtd_pct is not None and tlt_qtd_pct is not None:
            spread = spy_qtd_pct - tlt_qtd_pct
            if spread >= 2.0:
                dir_note = f"SPY−TLT QTD **{spread:+.1f}%** → est. **equity selling / bond buying** pension rebalance"
            elif spread <= -2.0:
                dir_note = f"SPY−TLT QTD **{spread:+.1f}%** → est. **equity buying / bond selling** pension rebalance"
            else:
                dir_note = f"SPY−TLT QTD **{spread:+.1f}%** → broadly balanced equity/bond rebalance"
        flags.append((me_label, f"{days_to_me}d to last trading day `{month_end.isoformat()}` — {dir_note}."))

    md_tuple = (ref_date.month, ref_date.day)
    # Core >50% S&P 500 blackout windows (10-Q: late Mar/Jun/Sep through Apr/Jul/Oct;
    # audited 10-K Q4 runs later — EventVestor shows ~92% open in Dec, dropping to ~23% by late Jan)
    in_blackout = (
        (1, 5) <= md_tuple <= (2, 10)
        or (3, 25) <= md_tuple <= (4, 30)
        or (6, 25) <= md_tuple <= (7, 31)
        or (9, 25) <= md_tuple <= (10, 31)
    )
    if in_blackout:
        flags.append(("Buyback Blackout Window", "Peak corporate earnings blackout window — discretionary buyback bid reduced (10b5-1 plans only)."))

    is_year_end_holiday = md_tuple >= (12, 22) or md_tuple <= (1, 3)
    if spy_rel_vol is not None and spy_rel_vol < 0.65:
        flags.append(("Thin Liquidity Tape", f"SPY RelVol **{spy_rel_vol:.2f}x** avg — compressed headline VIX can mask sharp air-pocket gap risk."))
    elif is_year_end_holiday:
        rv_ctx = f" (SPY RelVol **{spy_rel_vol:.2f}x** avg)" if spy_rel_vol is not None else ""
        flags.append(("Holiday Week / Book-Depth Risk", f"Year-end holiday week{rv_ctx} — order-book depth typically thinner despite headline volume; favor limit orders."))

    if not flags:
        flags.append(("Clean Flow Window", "No VIXpiration, OpEx, quarter-end rebalance, or peak buyback blackout overlap today."))
    return flags


def parse_cftc_cot_rows(
    rows: list[dict[str, Any]],
    *,
    ref_date: dt.date | None = None,
    max_age_days: int = COT_MAX_AGE_DAYS,
) -> list[dict[str, Any]]:
    """Pure parser for CFTC TFF rows: descending sort, date dedup, 52W percentiles/Z-scores, staleness & caveats.

    Normative spec: docs/specs/positioning/cot-calendar.md.
    """
    by_code: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        if not isinstance(r, dict):
            continue
        code = str(r.get("cftc_contract_market_code") or "").strip()
        if code:
            by_code.setdefault(code, []).append(r)

    def _net(r: dict[str, Any], l_key: str, s_key: str) -> int:
        return int(float(r.get(l_key) or 0)) - int(float(r.get(s_key) or 0))

    out: list[dict[str, Any]] = []
    for code, sym, label in COT_CONTRACTS:
        series = by_code.get(code, [])
        if not series:
            continue
        dated = [
            (str(r.get("report_date_as_yyyy_mm_dd") or "")[:10], r)
            for r in series
            if str(r.get("report_date_as_yyyy_mm_dd") or "")[:10]
        ]
        dated.sort(key=lambda item: item[0], reverse=True)
        seen_dates: set[str] = set()
        deduped: list[dict[str, Any]] = []
        for d, r in dated:
            if d not in seen_dates:
                seen_dates.add(d)
                deduped.append(r)
        if not deduped:
            continue

        latest = deduped[0]
        prev_1w = deduped[1] if len(deduped) > 1 else None
        prev_4w = deduped[4] if len(deduped) > 4 else None
        report_date = str(latest.get("report_date_as_yyyy_mm_dd") or "")[:10]
        age_days = _csv_row_age_days(report_date, ref_date)
        stale = bool(age_days is not None and age_days > max_age_days)

        lev_net = _net(latest, "lev_money_positions_long", "lev_money_positions_short")
        am_net = _net(latest, "asset_mgr_positions_long", "asset_mgr_positions_short")
        dealer_net = _net(latest, "dealer_positions_long_all", "dealer_positions_short_all")
        oi = int(float(latest.get("open_interest_all") or 0))
        lev_wow = lev_net - _net(prev_1w, "lev_money_positions_long", "lev_money_positions_short") if prev_1w else None
        lev_4w = lev_net - _net(prev_4w, "lev_money_positions_long", "lev_money_positions_short") if prev_4w else None

        hist_nets = [_net(r, "lev_money_positions_long", "lev_money_positions_short") for r in deduped[:52]]
        am_hist = [_net(r, "asset_mgr_positions_long", "asset_mgr_positions_short") for r in deduped[:52]]
        pct_52w = compute_percentile(float(lev_net), [float(x) for x in hist_nets])
        am_pct_52w = compute_percentile(float(am_net), [float(x) for x in am_hist])
        lev_zscore = None
        if len(hist_nets) >= 4:
            sd = statistics.stdev(hist_nets)
            if sd > 0:
                lev_zscore = round((lev_net - statistics.mean(hist_nets)) / sd, 2)
        net_pct_oi = round((lev_net / oi) * 100.0, 1) if oi > 0 else 0.0
        lev_4w_pct_oi = round((lev_4w / oi) * 100.0, 1) if (lev_4w is not None and oi > 0) else None

        caveats: list[str] = []
        if sym == "ZN" and lev_net < 0 and am_net > 0 and abs(net_pct_oi) >= 20.0:
            caveats.append("Basis trade (NOT directional)")
        elif sym == "ES" and lev_net < 0 and am_net > 0:
            caveats.append("Index hedge/arb vs Asset Mgr long")
        elif sym == "VIX":
            caveats.append(
                "Short-vol squeeze fuel if <=20th pct"
                if (lev_net < 0 and pct_52w is not None and pct_52w <= 20.0)
                else "Vol carry / tail hedge"
            )
        elif sym == "JPY":
            caveats.append("Yen carry funding short" if (lev_net < 0 and am_net < 0) else "FX macro positioning")
        if sym in ("ES", "NQ", "RTY", "ZN") and is_quarterly_roll_date(report_date):
            caveats.append("Roll-week WoW noise")
        if stale:
            caveats.append(f"STALE ({age_days}d old — omitted from scoring)")
        if not caveats:
            caveats.append("Directional fast-money read")

        out.append(
            {
                "code": code,
                "symbol": sym,
                "name": label,
                "date": report_date,
                "age_days": age_days,
                "stale": stale,
                "lev_net": lev_net,
                "lev_wow": lev_wow,
                "lev_4w": lev_4w,
                "lev_4w_pct_oi": lev_4w_pct_oi,
                "lev_pct_oi": net_pct_oi,
                "lev_52w_pct": pct_52w,
                "lev_zscore": lev_zscore,
                "am_net": am_net,
                "am_52w_pct": am_pct_52w,
                "dealer_net": dealer_net,
                "oi": oi,
                "caveat": "; ".join(caveats),
            }
        )
    return out


def fetch_cftc_cot(*, ref_date: dt.date | None = None) -> list[dict[str, Any]]:
    """Fetch 52-week CFTC TFF COT for ES, NQ, RTY, ZN, VIX, and JPY with Asset Mgr/Dealer decomposition."""
    codes = ",".join(f"'{c}'" for c, _, _ in COT_CONTRACTS)
    query = urllib.parse.urlencode(
        {
            "$limit": "1000",
            "$order": "report_date_as_yyyy_mm_dd DESC",
            "$where": f"cftc_contract_market_code in ({codes})",
        }
    )
    try:
        rows = json.loads(http_get(f"{CFTC_TFF_URL}?{query}", timeout=18).decode("utf-8"))
        if not isinstance(rows, list):
            return []
    except Exception as exc:
        print(f"[warn] CFTC TFF API unavailable: {exc}", file=sys.stderr)
        return []
    return parse_cftc_cot_rows(rows, ref_date=ref_date)


def _csv_row_age_days(date_str: str, ref_date: dt.date | None) -> int | None:
    return iso_date_age_days(date_str, ref_date, clamp_non_negative=False)


def read_cross_monitor_context(
    fedwatch_csv: Path | None,
    ai_credit_csv: Path | None,
    *,
    ref_date: dt.date | None = None,
    max_age_days: int = CROSS_CONTEXT_MAX_AGE_DAYS,
) -> dict[str, Any]:
    """Read latest US Real/Nominal 10Y rates and ORCL/CRWV/Ford 5Y CDS from local repo CSVs with staleness guard.

    When `ref_date` is provided and a CSV's latest row is older than `max_age_days`, its numeric fields
    are omitted and `*_stale` is set to True so stale upstream CSVs cannot silently fire Signal 9 vetoes.
    Normative spec: docs/specs/positioning/cot-calendar.md.
    """
    out: dict[str, Any] = {}
    if fedwatch_csv and fedwatch_csv.exists():
        try:
            with fedwatch_csv.open("r", encoding="utf-8", newline="") as f:
                rows = [r for r in csv.DictReader(f) if _parse_float(r.get("us10y")) is not None or _parse_float(r.get("real_10y")) is not None]
            if rows:
                last = rows[-1]
                r_date = (last.get("date") or "").strip()
                r_age = _csv_row_age_days(r_date, ref_date)
                out["rates_date"] = r_date
                if r_age is not None:
                    out["rates_age_days"] = r_age
                if r_age is not None and r_age > max_age_days:
                    out["rates_stale"] = True
                else:
                    out["rates_stale"] = False
                    out["us10y"] = _parse_float(last.get("us10y"))
                    out["real_10y"] = _parse_float(last.get("real_10y"))
                    out["rates_regime"] = (last.get("regime") or "").strip()
                    out["recession_prob_pct"] = _parse_float(last.get("recession_prob_pct"))
                    out["cpi_yoy_implied"] = _parse_float(last.get("cpi_yoy_implied"))
                    out["nfp_implied_k"] = _parse_float(last.get("nfp_implied_k"))
        except Exception:
            pass

    if ai_credit_csv and ai_credit_csv.exists():
        try:
            with ai_credit_csv.open("r", encoding="utf-8", newline="") as f:
                rows = [r for r in csv.DictReader(f) if _parse_float(r.get("orcl_5y_bp")) is not None or _parse_float(r.get("crwv_5y_bp")) is not None]
            if rows:
                last = rows[-1]
                c_date = (last.get("date") or "").strip()
                c_age = _csv_row_age_days(c_date, ref_date)
                out["credit_date"] = c_date
                if c_age is not None:
                    out["credit_age_days"] = c_age
                if c_age is not None and c_age > max_age_days:
                    out["credit_stale"] = True
                else:
                    out["credit_stale"] = False
                    out["orcl_cds"] = _parse_float(last.get("orcl_5y_bp"))
                    out["crwv_cds"] = _parse_float(last.get("crwv_5y_bp"))
                    out["ford_cds"] = _parse_float(last.get("ford_5y_bp"))
        except Exception:
            pass
    return out


def _classify_fetch_error(exc: Exception) -> tuple[str, bool]:
    """Classify an upstream fetch/parse exception into (reason, retryable)."""
    return _common_classify_fetch_error(exc, style="standard")


def tauric_http_get(path: str, api_key: str, timeout: int = 18) -> bytes:
    """Fetch JSON bytes from api.tauric.ai using Bearer auth with a strict byte bound."""
    return _common_tauric_http_get(path, api_key, timeout=timeout, max_bytes=TAURIC_MAX_BYTES)


MOVE_REGIME_TEXT: dict[MoveRegime, str] = {
    MoveRegime.ACUTE: "**ACUTE BOND-VOL STRESS (`MOVE ≥ 120`)** — risk-parity de-leveraging & MBS widening active",
    MoveRegime.ELEVATED: "**ELEVATED BOND VOL (`MOVE 100–120`)** — risk-parity / duration headwind",
    MoveRegime.MODERATE: "Moderate rates volatility (`MOVE 85–100`)",
    MoveRegime.CONTAINED: "Contained rates volatility (`MOVE < 85`) — supportive for risk-parity carry",
}


def parse_tauric_move_history(payload: Any) -> dict[str, Any]:
    """Parse Tauric /v1/series/us.volatility_index.move/history daily bars into MOVE risk metrics."""
    parsed = parse_tauric_move_bars(payload)
    spot = parsed["spot"]
    regime_read = MOVE_REGIME_TEXT[classify_move_regime(spot)]
    return {
        "date": parsed["date"],
        "spot": spot,
        "chg_1w": parsed["chg_1w"],
        "chg_1m": parsed["chg_1m"],
        "pct_60d": parsed["pct_60d"],
        "bars": parsed["bars"],
        "read": regime_read,
    }


def fetch_tauric_move(
    api_key: str,
    *,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Fetch ICE BofA MOVE Treasury Volatility Index + 60D history from Tauric API (optional)."""
    return fetch_tauric_move_series(
        api_key,
        parse_fn=parse_tauric_move_history,
        tauric_get=tauric_http_get,
        classify_error=parse_tauric_http_error,
        feed_states=feed_states,
    )


CREDIT_REGIME_TEXT: dict[CreditRegime, str] = {
    CreditRegime.TAIL_DECOMPRESSION: "**HY TAIL DECOMPRESSION (`CCC ≥ 1,000 bp`)** — distressed lower-tier credit diverging beneath calm equity vol",
    CreditRegime.BROAD_HY_WIDENING: "**BROAD HY WIDENING (`BB ≥ 350 bp`)** — systemic credit tightening",
    CreditRegime.ORDERLY: "Broad IG/BB credit spreads orderly",
}


def parse_tauric_credit_spreads(payload: Any) -> dict[str, Any]:
    """Parse Tauric /v1/markets/credit/spreads OAS rating ladder (percentage points -> bps)."""
    ladder, _series_keys = tauric_credit_ladder(payload, decimals=0)
    ladder_bp = dict(ladder.tiers_bp)
    spreads = compute_ladder_spreads(ladder, decimals=0)
    regime = classify_credit_regime(ladder, ccc_bb_bp=spreads.ccc_bb_bp)
    return {
        "date": ladder.as_of,
        "ladder_bp": ladder_bp,
        "bbb_bp": ladder_bp.get("BBB"),
        "bb_bp": ladder_bp.get("BB"),
        "b_bp": ladder_bp.get("B"),
        "ccc_bp": ladder_bp.get("CCC"),
        "ccc_bb_bp": spreads.ccc_bb_bp,
        "hy_ig_bp": spreads.hy_ig_bp,
        "distress": regime == CreditRegime.TAIL_DECOMPRESSION,
        "read": CREDIT_REGIME_TEXT[regime],
    }


def fetch_tauric_credit_spreads(
    api_key: str,
    *,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Fetch corporate bond OAS rating ladder (AAA-CCC) from Tauric API (optional)."""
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
        cs = fetch_tauric_credit_ladder(
            api_key,
            parse_fn=parse_tauric_credit_spreads,
            fetch_history=False,
            tauric_get=tauric_http_get,
        )
        if feed_states is not None:
            feed_states["tauric_credit_oas"] = make_feed_state(
                "Tauric (`Corporate OAS Ladder`)",
                "ok",
                as_of=cs["date"] or "live",
                detail=f"{len(cs['ladder_bp'])} tiers (BBB {_f(cs['bbb_bp'], '.0f')} / CCC {_f(cs['ccc_bp'], '.0f')} bp)",
            )
        return cs
    except Exception as exc:
        reason, retryable = parse_tauric_http_error(exc)
        print(f"[warn] Tauric credit spreads unavailable: {exc}", file=sys.stderr)
        if feed_states is not None:
            feed_states["tauric_credit_oas"] = make_feed_state(
                "Tauric (`Corporate OAS Ladder`)",
                "unavailable",
                reason=reason,
                retryable=retryable,
            )
        return None


def parse_tauric_vts(payload: Any) -> dict[str, Any]:
    """Parse Tauric /v1/markets/equity/volatility-term-structure for VIX1Y and live spot VIX check."""
    if not isinstance(payload, dict):
        raise ValueError("Tauric VTS payload not a dict")
    spot_obj = payload.get("spot") if isinstance(payload.get("spot"), dict) else {}
    v1y_obj = payload.get("vix_1y") if isinstance(payload.get("vix_1y"), dict) else {}
    vix_live = _parse_float(spot_obj.get("price"))
    vix_1y = _parse_float(v1y_obj.get("price"))
    if vix_live is None and vix_1y is None:
        raise ValueError("Tauric VTS payload missing spot and vix_1y")
    chg_obj = spot_obj.get("change") if isinstance(spot_obj.get("change"), dict) else {}
    return {
        "vix_live": round(vix_live, 2) if vix_live is not None else None,
        "vix_live_chg": _parse_float(chg_obj.get("absolute")),
        "vix_live_date": str(spot_obj.get("session_date") or "").strip(),
        "vix_live_time": str(spot_obj.get("price_time") or "").strip(),
        "vix_1y": round(vix_1y, 2) if vix_1y is not None else None,
        "vix_1y_date": str(v1y_obj.get("session_date") or "").strip(),
        "structure": str(payload.get("structure") or "").strip(),
        "slope": _parse_float(payload.get("slope")),
    }


def fetch_tauric_vts(
    api_key: str,
    *,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Fetch Tauric VIX1Y and live spot VIX snapshot (optional via TAURIC_API_KEY)."""
    if not api_key:
        if feed_states is not None:
            feed_states["tauric_vts"] = make_feed_state(
                "Tauric (`VIX1Y & Live VIX`)",
                "unavailable",
                reason="not_configured (TAURIC_API_KEY unset)",
                retryable=False,
            )
        return None
    try:
        payload = json.loads(
            tauric_http_get("/v1/markets/equity/volatility-term-structure", api_key).decode("utf-8")
        )
        vts = parse_tauric_vts(payload)
        if feed_states is not None:
            as_of = vts.get("vix_live_date") or vts.get("vix_1y_date") or "live"
            feed_states["tauric_vts"] = make_feed_state(
                "Tauric (`VIX1Y & Live VIX`)",
                "ok",
                as_of=as_of,
                detail=f"Live VIX {_f(vts['vix_live'], '.2f')} · VIX1Y {_f(vts['vix_1y'], '.2f')}",
            )
        return vts
    except Exception as exc:
        reason, retryable = parse_tauric_http_error(exc)
        print(f"[warn] Tauric VTS unavailable: {exc}", file=sys.stderr)
        if feed_states is not None:
            feed_states["tauric_vts"] = make_feed_state(
                "Tauric (`VIX1Y & Live VIX`)",
                "unavailable",
                reason=reason,
                retryable=retryable,
            )
        return None


def parse_tauric_ohlcv_bars(payload: Any) -> dict[str, Any]:
    """Parse Tauric /v1/securities/{symbol}/history daily OHLCV bars into C2C RV, roll-off & TSMOM analytics."""
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise ValueError("Tauric OHLCV payload missing data list")
    analytics = compute_ohlcv_analytics(payload["data"])
    if not analytics:
        raise ValueError("Tauric OHLCV payload contained insufficient valid bars")
    return analytics


def etf_pos_from_ohlcv(bars: list[dict[str, Any]]) -> dict[str, str]:
    """Build a Finviz-compatible ETF snapshot dict from Tauric daily OHLCV bars as a resilient HTML-scrape fallback."""
    cleaned = [
        (
            str(b.get("date") or "")[:10],
            _parse_float(b.get("close")),
            _parse_float(b.get("high")),
            _parse_float(b.get("low")),
            _parse_float(b.get("volume")),
        )
        for b in bars
        if isinstance(b, dict) and str(b.get("date") or "").strip()
    ]
    cleaned = [x for x in cleaned if x[1] is not None and x[1] > 0]
    cleaned.sort(key=lambda x: x[0])
    if len(cleaned) < 2:
        return {}
    closes = [float(x[1]) for x in cleaned]  # type: ignore[arg-type]
    px = closes[-1]
    out: dict[str, str] = {"Price": f"{px:.2f}"}
    for k, key in ((20, "SMA20"), (50, "SMA50"), (200, "SMA200")):
        if len(closes) >= k:
            ma = sum(closes[-k:]) / k
            if ma > 0:
                out[key] = f"{((px / ma) - 1.0) * 100.0:+.2f}%"
    if len(closes) > 5:
        out["Perf Week"] = f"{((px / closes[-6]) - 1.0) * 100.0:+.2f}%"
    if len(closes) > 21:
        out["Perf Month"] = f"{((px / closes[-22]) - 1.0) * 100.0:+.2f}%"
    cur_yr = cleaned[-1][0][:4]
    prior_yr_closes = [float(x[1]) for x in cleaned if x[0][:4] < cur_yr]  # type: ignore[arg-type]
    if prior_yr_closes:
        out["Perf YTD"] = f"{((px / prior_yr_closes[-1]) - 1.0) * 100.0:+.2f}%"
    vols = [float(x[4]) for x in cleaned if x[4] is not None and x[4] > 0]
    if len(vols) >= 21:
        avg20 = sum(vols[-21:-1]) / 20.0
        if avg20 > 0:
            out["Rel Volume"] = f"{vols[-1] / avg20:.2f}"
    # Range-based volatility string for fallback compatibility
    rngs = [
        ((float(h) - float(lo)) / float(lo)) * 100.0
        for _, _, h, lo, _ in cleaned
        if h is not None and lo is not None and lo > 0
    ]
    if len(rngs) >= 21:
        v1w = sum(rngs[-5:]) / 5.0
        v1m = sum(rngs[-21:]) / 21.0
        out["Volatility"] = f"{v1w:.2f}% {v1m:.2f}%"
    return out


def fetch_tauric_etf_history(
    api_key: str,
    tickers: tuple[str, ...] = TAURIC_OHLCV_TICKERS,
    *,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> tuple[dict[str, dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    """Fetch 260D daily OHLCV bars for core systematic ETFs from Tauric API (optional via TAURIC_API_KEY)."""
    if not api_key:
        if feed_states is not None:
            feed_states["tauric_ohlcv"] = make_feed_state(
                "Tauric (`Core ETF OHLCV / C2C RV`)",
                "unavailable",
                reason="not_configured (TAURIC_API_KEY unset)",
                retryable=False,
            )
        return {}, {}

    analytics_map: dict[str, dict[str, Any]] = {}
    raw_bars_map: dict[str, list[dict[str, Any]]] = {}
    last_err: tuple[str, bool] = ("", False)
    latest_date = ""
    def _fetch_one(tk: str) -> tuple[dict[str, Any] | None, list[dict[str, Any]], tuple[str, bool] | None]:
        try:
            payload = fetch_tauric_ohlcv_series(
                tk,
                api_key,
                limit=TAURIC_DEFAULT_OHLCV_LIMIT,
                tauric_get=tauric_http_get,
            )
            return parse_tauric_ohlcv_bars(payload), (payload.get("data") or []), None
        except Exception as exc:
            print(f"[warn] Tauric OHLCV unavailable ({tk}): {exc}", file=sys.stderr)
            return None, [], parse_tauric_http_error(exc)

    results = run_parallel({tk: (lambda t=tk: _fetch_one(t)) for tk in tickers}, max_workers=4)
    for tk in tickers:
        a, raw_bars, err = results[tk]
        if err is not None:
            last_err = err
            continue
        if a is not None:
            analytics_map[tk] = a
            raw_bars_map[tk] = raw_bars
            if a.get("as_of") and str(a["as_of"]) > latest_date:
                latest_date = str(a["as_of"])

    if feed_states is not None:
        n_ok, n_exp = len(analytics_map), len(tickers)
        if n_ok == n_exp:
            feed_states["tauric_ohlcv"] = make_feed_state(
                "Tauric (`Core ETF OHLCV / C2C RV`)",
                "ok",
                as_of=latest_date or "live",
                detail=f"{n_ok}/{n_exp} ETFs (260d C2C RV + 21D roll-off + TSMOM)",
            )
        elif n_ok > 0:
            feed_states["tauric_ohlcv"] = make_feed_state(
                "Tauric (`Core ETF OHLCV / C2C RV`)",
                "degraded",
                as_of=latest_date or "live",
                reason=f"{n_exp - n_ok} ETFs failed ({last_err[0]})",
                retryable=last_err[1],
                detail=f"{n_ok}/{n_exp} ETFs",
            )
        else:
            feed_states["tauric_ohlcv"] = make_feed_state(
                "Tauric (`Core ETF OHLCV / C2C RV`)",
                "unavailable",
                reason=last_err[0] or "empty_ohlcv",
                retryable=last_err[1] if last_err[0] else True,
            )
    return analytics_map, raw_bars_map


def parse_tauric_options_positioning(
    symbol: str,
    total_payload: Any,
    expiry_payload: Any,
    strike_payload: Any,
    near_chain_payload: Any = None,
    *,
    next_chain_payload: Any = None,
) -> dict[str, Any]:
    """Parse Tauric options breakdown + near/next-expiry chains into OI Walls, Max Pain, 0DTE Share, OI-GEX & 25Δ skew."""
    if not isinstance(expiry_payload, dict) or not isinstance(strike_payload, dict):
        raise ValueError(f"Tauric options payload malformed for {symbol}")

    underlying = expiry_payload.get("underlying") if isinstance(expiry_payload.get("underlying"), dict) else {}
    spot = _parse_float(underlying.get("close"))
    if spot is None or spot <= 0:
        raise ValueError(f"Tauric options payload missing positive spot close for {symbol}")
    session_date = str(expiry_payload.get("session_date") or strike_payload.get("session_date") or "").strip()

    # Nearest expiry rows (also yield exact totals across expiries when unpaginated)
    exp_rows = [r for r in (expiry_payload.get("data") or []) if isinstance(r, dict) and r.get("expiry")]
    exp_rows.sort(key=lambda r: str(r.get("expiry") or ""))

    # Total volume & OI across all expiries (prefer explicit total_payload if supplied, else sum expiry rows)
    tot_vol, tot_call_oi, tot_put_oi = extract_options_breakdown_totals(total_payload, exp_rows)

    nearest = exp_rows[0] if exp_rows else {}
    near_exp = str(nearest.get("expiry") or "").strip()
    near_v = nearest.get("volume") if isinstance(nearest.get("volume"), dict) else {}
    near_vol = int(_parse_float(near_v.get("call")) or 0) + int(_parse_float(near_v.get("put")) or 0)
    near_share_pct = round((near_vol / tot_vol) * 100.0, 1) if tot_vol > 0 else None
    max_pain = _parse_float(nearest.get("max_pain"))
    max_pain_dist_pct = round(((max_pain / spot) - 1.0) * 100.0, 2) if max_pain is not None else None

    # Tactical Call Wall ([spot*0.98, spot*1.15] fallback >= spot*0.98) & Put Wall ([spot*0.85, spot*1.02] fallback <= spot*1.02)
    strike_rows = [r for r in (strike_payload.get("data") or []) if isinstance(r, dict) and _parse_float(r.get("strike")) is not None]

    def _oi_side(r: dict[str, Any], side: str) -> int:
        o = r.get("open_interest") if isinstance(r.get("open_interest"), dict) else {}
        return int(_parse_float(o.get(side)) or 0)

    call_cands = [r for r in strike_rows if spot * 0.98 <= float(r["strike"]) <= spot * 1.15]
    if not call_cands:
        call_cands = [r for r in strike_rows if float(r["strike"]) >= spot * 0.98]
    cw_row = max(call_cands, key=lambda r: _oi_side(r, "call"), default=None)

    put_cands = [r for r in strike_rows if spot * 0.85 <= float(r["strike"]) <= spot * 1.02]
    if not put_cands:
        put_cands = [r for r in strike_rows if float(r["strike"]) <= spot * 1.02]
    pw_row = max(put_cands, key=lambda r: _oi_side(r, "put"), default=None)

    call_wall = float(cw_row["strike"]) if cw_row and _oi_side(cw_row, "call") > 0 else None
    call_wall_oi = _oi_side(cw_row, "call") if call_wall is not None and cw_row else None
    call_wall_dist_pct = round(((call_wall / spot) - 1.0) * 100.0, 2) if call_wall is not None else None

    put_wall = float(pw_row["strike"]) if pw_row and _oi_side(pw_row, "put") > 0 else None
    put_wall_oi = _oi_side(pw_row, "put") if put_wall is not None and pw_row else None
    put_wall_dist_pct = round(((put_wall / spot) - 1.0) * 100.0, 2) if put_wall is not None else None

    # Unsigned OI-convention near-expiry Gamma proxy ($M per 1% move; dealers assumed long calls / short puts)
    near_gex_m = None
    if isinstance(near_chain_payload, dict) and isinstance(near_chain_payload.get("data"), list):
        gex_acc = 0.0
        gex_cnt = 0
        for c in near_chain_payload["data"]:
            if not isinstance(c, dict):
                continue
            gamma = _parse_float(c.get("gamma"))
            oi = _parse_float(c.get("open_interest"))
            contract = c.get("contract") if isinstance(c.get("contract"), dict) else {}
            right = str(contract.get("right") or "").lower()
            mult = _parse_float(contract.get("multiplier")) or 100.0
            if gamma is None or oi is None or oi <= 0 or right not in ("call", "put"):
                continue
            sign = 1.0 if right == "call" else -1.0
            gex_acc += sign * gamma * oi * mult * (spot ** 2) * 0.01 / 1_000_000.0
            gex_cnt += 1
        if gex_cnt > 0:
            near_gex_m = round(gex_acc, 1)

    # 25-delta Put minus Call IV skew (prefer 2nd ~14-30 DTE expiry to avoid 0DTE/1DTE delta noise; fallback nearest)
    next_sk = extract_chain_25d_skew(next_chain_payload, spot_fallback=spot)
    near_sk = extract_chain_25d_skew(near_chain_payload, spot_fallback=spot)
    if next_sk.get("skew_25d_pts") is not None:
        skew_25d_pts = next_sk["skew_25d_pts"]
        skew_25d_expiry = str(next_sk.get("expiry") or "")
        next_atm_iv_pct = next_sk.get("atm_iv_pct")
    else:
        skew_25d_pts = near_sk.get("skew_25d_pts")
        skew_25d_expiry = str(near_sk.get("expiry") or near_exp) if skew_25d_pts is not None else ""
        next_atm_iv_pct = next_sk.get("atm_iv_pct") or near_sk.get("atm_iv_pct")

    return {
        "symbol": symbol,
        "date": session_date,
        "spot": round(spot, 2),
        "total_vol": tot_vol,
        "oi_pc": round(tot_put_oi / tot_call_oi, 2) if tot_call_oi > 0 else None,
        "nearest_expiry": near_exp,
        "nearest_vol_share_pct": near_share_pct,
        "max_pain": max_pain,
        "max_pain_dist_pct": max_pain_dist_pct,
        "call_wall": call_wall,
        "call_wall_oi": call_wall_oi,
        "call_wall_dist_pct": call_wall_dist_pct,
        "put_wall": put_wall,
        "put_wall_oi": put_wall_oi,
        "put_wall_dist_pct": put_wall_dist_pct,
        "near_gex_m": near_gex_m,
        "skew_25d_pts": skew_25d_pts,
        "skew_25d_expiry": skew_25d_expiry,
        "next_atm_iv_pct": next_atm_iv_pct,
    }


def fetch_tauric_options_positioning(
    api_key: str,
    tickers: tuple[str, ...] = TAURIC_OPTIONS_TICKERS,
    *,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, dict[str, Any]]:
    """Fetch SPY/QQQ options OI walls, nearest-expiry share, Max Pain, OI-GEX & 25Δ skew from Tauric API."""
    if not api_key:
        if feed_states is not None:
            feed_states["tauric_options"] = make_feed_state(
                "Tauric (`SPY/QQQ Options Walls & OI-GEX`)",
                "unavailable",
                reason="not_configured (TAURIC_API_KEY unset)",
                retryable=False,
            )
        return {}

    def _fetch_one(sym: str) -> tuple[dict[str, Any] | None, tuple[str, bool] | None]:
        try:
            tot_p, exp_p, stk_p, chains = fetch_tauric_options_bundle(
                sym,
                api_key,
                chain_mode="two_expiry",
                chain_limit=100,
                chain_sort="moneyness",
                second_expiry_min_dte=14,
                tauric_get=tauric_http_get,
                on_chain_error=lambda exc_near, _lbl, s=sym: print(
                    f"[warn] Tauric expiry Greeks unavailable ({s}): {exc_near}",
                    file=sys.stderr,
                ),
            )
            parsed = parse_tauric_options_positioning(
                sym,
                tot_p,
                exp_p,
                stk_p,
                chains[0] if chains else None,
                next_chain_payload=chains[1] if len(chains) > 1 else None,
            )
            return parsed, None
        except Exception as exc:
            print(f"[warn] Tauric options breakdown unavailable ({sym}): {exc}", file=sys.stderr)
            return None, parse_tauric_http_error(exc)

    results = run_parallel(
        {sym: (lambda s=sym: _fetch_one(s)) for sym in tickers},
        max_workers=max(1, min(2, len(tickers))),
    )
    out: dict[str, dict[str, Any]] = {}
    last_err: tuple[str, bool] = ("", False)
    latest_date = ""
    for sym in tickers:
        parsed, err = results[sym]
        if err is not None:
            last_err = err
            continue
        if parsed is not None:
            out[sym] = parsed
            if parsed.get("date") and str(parsed["date"]) > latest_date:
                latest_date = str(parsed["date"])

    if feed_states is not None:
        n_ok, n_exp = len(out), len(tickers)
        if n_ok == n_exp:
            spy_o = out.get("SPY") or {}
            feed_states["tauric_options"] = make_feed_state(
                "Tauric (`SPY/QQQ Options Walls & OI-GEX`)",
                "ok",
                as_of=latest_date or "live",
                detail=f"{n_ok}/{n_exp} chains (SPY CW ${_f(spy_o.get('call_wall'), '.0f')} / PW ${_f(spy_o.get('put_wall'), '.0f')})",
            )
        elif n_ok > 0:
            feed_states["tauric_options"] = make_feed_state(
                "Tauric (`SPY/QQQ Options Walls & OI-GEX`)",
                "degraded",
                as_of=latest_date or "live",
                reason=f"{n_exp - n_ok} chains failed ({last_err[0]})",
                retryable=last_err[1],
                detail=f"{n_ok}/{n_exp} chains",
            )
        else:
            feed_states["tauric_options"] = make_feed_state(
                "Tauric (`SPY/QQQ Options Walls & OI-GEX`)",
                "unavailable",
                reason=last_err[0] or "empty_options",
                retryable=last_err[1] if last_err[0] else True,
            )
    return out


def classify_term_structure(vix_ratio: float | None) -> str:
    """Classify VIX / VIX3M term structure (aligned with Scorecard Signal 1; spec: docs/specs/positioning/regime.md)."""
    if vix_ratio is None:
        return "Unavailable"
    if vix_ratio >= 1.00:
        return "Backwardation (Stress)"
    if vix_ratio >= 0.95:
        return "Flat / Watch"
    return "Contango (Calm)"


def compute_factor_stress(smh_sma200: float | None, mtum_sma200: float | None) -> bool:
    """Return True when SMH (<= -10%) or MTUM (<= -5%) signals pod-shop drawdown (aligned with Scorecard Signal 7)."""
    return bool(
        (smh_sma200 is not None and smh_sma200 <= -10.0)
        or (mtum_sma200 is not None and mtum_sma200 <= -5.0)
    )


def classify_positioning_regime(
    vix: float | None,
    vix_ratio: float | None,
    cta_score: int,
    vol_ctrl_alloc: float | None,
    es_pct: float | None,
    *,
    vix9d_ratio: float | None = None,
    vvix: float | None = None,
    vvix_pct_1y: float | None = None,
    vvix_n: int = 0,
    skew: float | None = None,
    has_trigger_cliff: bool = False,
    has_fresh_breach: bool = False,
    factor_stress: bool = False,
    correlation_pinch: bool = False,
    vol_ctrl_flow: str | None = None,
    vol_ctrl_delta_21d: float | None = None,
    tsmom_5d_chg: int | None = None,
    rv_5d: float | None = None,
    rv_21d: float | None = None,
    prior_10d_max_vr: float | None = None,
    vix_live: float | None = None,
    vix_live_ratio: float | None = None,
) -> tuple[str, str]:
    """Classify the institutional systematic-flow regime, separating positioning *level* from active *flow*.

    Precedence: DATA UNAVAILABLE -> MECHANICAL FLUSH -> FRAGILE / TRIGGER CLIFF -> CROWDED / AIR-POCKET
    -> SYSTEMATIC RE-RISKING -> ASYMMETRIC LONG -> STOCK-PICKER GRIND.
    Normative spec: docs/specs/positioning/regime.md.
    """
    eff_vr = vix_ratio
    if vix_live_ratio is not None and (eff_vr is None or vix_live_ratio > eff_vr):
        eff_vr = vix_live_ratio

    vvix_elevated = (
        (vvix_pct_1y is not None and vvix_pct_1y >= THRESHOLDS.vvix_elev_pct)
        if (vvix_n >= THRESHOLDS.min_pct_obs and vvix_pct_1y is not None)
        else (vvix is not None and vvix >= THRESHOLDS.vvix_elev_fallback)
    )

    if (
        vix is None
        and vix_live is None
        and eff_vr is None
        and vol_ctrl_alloc is None
        and es_pct is None
        and cta_score == 0
        and not has_trigger_cliff
        and not has_fresh_breach
        and not factor_stress
        and not correlation_pinch
        and not vol_ctrl_flow
    ):
        return (
            "DATA UNAVAILABLE",
            "Core volatility, CTA, and positioning feeds were unavailable — freeze net-new gross expansion until feeds recover.",
        )

    cta_active_sell = bool(
        tsmom_5d_chg is not None
        and tsmom_5d_chg <= THRESHOLDS.cta_flush_tsmom_5d_chg
        and rv_5d is not None
        and rv_21d is not None
        and rv_5d > rv_21d
    )
    if (
        (eff_vr is not None and eff_vr >= 1.00)
        or (
            vix9d_ratio is not None
            and vix9d_ratio >= 1.08
            and ((eff_vr is not None and eff_vr >= 0.95) or (vix is not None and vix >= 20.0))
        )
        or (vix is not None and vix >= 25.0)
        or (vix_live is not None and vix_live >= 25.0)
        or cta_active_sell
        or vol_ctrl_flow == "FORCED SELLING"
    ):
        return (
            "MECHANICAL FLUSH",
            "Forced CTA / Vol-Control de-leveraging active. Wait for VIX/VIX3M to peak and drop back < 0.98 before adding high-beta size (`NBIS`, `BE`, `EROC`); monetize/roll existing hedges rather than chasing peak vol.",
        )

    flush_exhausted = bool(
        prior_10d_max_vr is not None
        and prior_10d_max_vr >= 1.00
        and eff_vr is not None
        and eff_vr < 0.98
    )
    rerisk_pipeline = bool(
        flush_exhausted
        or (
            eff_vr is not None
            and eff_vr <= THRESHOLDS.rerisk_vr_max
            and vol_ctrl_alloc is not None
            and vol_ctrl_alloc <= THRESHOLDS.rerisk_vc_max
            and vol_ctrl_delta_21d is not None
            and vol_ctrl_delta_21d >= THRESHOLDS.rerisk_d21_min
            and (cta_score <= THRESHOLDS.rerisk_cta_max or (es_pct is not None and es_pct <= THRESHOLDS.rerisk_es_pct_max))
        )
    )

    if (
        ((has_trigger_cliff or has_fresh_breach) and (factor_stress or correlation_pinch or (skew is not None and skew >= 150.0) or vvix_elevated))
        or (factor_stress and ((skew is not None and skew >= 150.0) or correlation_pinch))
        or (correlation_pinch and ((skew is not None and skew >= 150.0) or vvix_elevated))
    ):
        drivers: list[str] = []
        if has_trigger_cliff:
            drivers.append("`SPY`/`QQQ` sitting at 50D/200D CTA sell cliffs")
        if has_fresh_breach:
            drivers.append("active `SPY`/`QQQ` fresh 50D/200D breach/whipsaw zone")
        if factor_stress:
            drivers.append("AI-beta/momentum (`SMH`/`MTUM`) factor drawdown")
        if correlation_pinch:
            drivers.append("extreme `COR1M` dispersion pinch")
        if skew is not None and skew >= 150.0:
            drivers.append(f"elevated tail skew (`SKEW` {skew:.1f})")
        if vvix_elevated and vvix is not None:
            drivers.append(f"stressed vol-of-vol (`VVIX` {vvix:.1f})")
        tailwind_note = ""
        if rerisk_pipeline:
            d21_txt = f" (21D Vol-Control pipeline {vol_ctrl_delta_21d:+.1f}pp)" if vol_ctrl_delta_21d is not None else ""
            exh_txt = " + recent VIX backwardation unclench" if flush_exhausted else ""
            tailwind_note = f" **Flow tailwind:** light systematic positioning{d21_txt}{exh_txt} buffers index downside — avoid panic de-grossing into calm contango."
        return (
            "FRAGILE / TRIGGER CLIFF",
            f"Headline VIX looks calm, but internals flash {', '.join(drivers)}. Avoid chasing breakouts; keep tight net beta, stage entries on confirmed support holds, and apply the vol-surface hedge below.{tailwind_note}",
        )

    crowded_hits = sum(
        [
            vix is not None and vix <= THRESHOLDS.crowded_vix_max,
            vol_ctrl_alloc is not None and vol_ctrl_alloc >= THRESHOLDS.crowded_vc_min,
            cta_score >= THRESHOLDS.crowded_cta_min,
            es_pct is not None and es_pct >= THRESHOLDS.crowded_es_pct_min,
        ]
    )
    if crowded_hits >= 3 and (eff_vr is None or eff_vr <= 0.92):
        return (
            "CROWDED / AIR-POCKET",
            f"Systematic positioning crowded ({crowded_hits}/4 crowding gauges active) with compressed vol. Limited marginal mechanical buyer — tighten stops and fund convex downside hedges (see Optimal Hedge Expression).",
        )

    if rerisk_pipeline:
        bits: list[str] = []
        if vol_ctrl_alloc is not None:
            bits.append(f"Vol-Control {vol_ctrl_alloc:.0f}%")
        if vol_ctrl_delta_21d is not None:
            bits.append(f"21D pipeline {vol_ctrl_delta_21d:+.1f}pp")
        if flush_exhausted:
            bits.append("VIX/VIX3M unclenched <0.98 post-backwardation")
        detail = f" ({', '.join(bits)})" if bits else ""
        return (
            "SYSTEMATIC RE-RISKING",
            f"Light positioning + contango vol curve{detail} creates mechanical re-leveraging and CTA short-covering tailwind. Stage adds into quality conviction longs (`NBIS`, `BE`, `RKT`) as breadth confirms.",
        )

    if (
        (eff_vr is not None and eff_vr <= 0.93)
        and cta_score >= 10
        and not has_fresh_breach
        and not factor_stress
        and not correlation_pinch
        and (es_pct is not None and es_pct <= 40.0)
    ):
        return (
            "ASYMMETRIC LONG",
            "Contango vol curve + positive CTA momentum + clean factor tape while Leveraged Funds remain under-positioned — favorable tailwind to press high-conviction longs (`NBIS`, `BE`, `RKT`).",
        )
    return (
        "STOCK-PICKER GRIND",
        "Balanced systematic flows without acute forced selling or extreme crowding. Let idiosyncratic catalysts (GPU rent spreads, CDS thresholds, earnings) drive sizing.",
    )


SCORECARD_MIN_SCORE = -14
SCORECARD_MAX_SCORE = 11


def build_pm_positioning_scorecard(ctx: dict[str, Any]) -> dict[str, Any]:
    """Nine-signal hedge fund PM Gross/Net sizing scorecard (spec: docs/specs/positioning/scorecard.md)."""
    rows: list[tuple[str, str, int, str]] = []
    missing_signals: list[str] = []
    execution_flags: list[str] = []

    def add(name: str, live: str, score: int, why: str) -> None:
        rows.append((name, live, max(-2, min(2, score)), why))

    # 1. Vol Term Structure [-2, +2] (with asymmetric live-VIX staleness guard & decoupled 9D event kink)
    vr_eod = ctx.get("vix_ratio")
    vr_eff = ctx.get("effective_vix_ratio") if ctx.get("effective_vix_ratio") is not None else vr_eod
    v9r = ctx.get("vix9d_ratio")
    vix_live = ctx.get("vix_live")
    vix_live_is_newer = bool(ctx.get("vix_live_is_newer"))
    if vr_eff is None:
        sc = 0
        missing_signals.append("Vol Term Structure")
    elif vr_eff >= 1.02:
        sc = -2
    elif vr_eff >= 0.95 or (v9r is not None and v9r >= 1.12 and vr_eff >= 0.90):
        sc = -1
    elif vr_eff <= 0.82 and (v9r is None or v9r <= 0.88):
        sc = 2
    elif vr_eff <= 0.90:
        sc = 1
    else:
        sc = 0
    if v9r is not None and v9r >= 1.08:
        execution_flags.append(f"Short-term event vol kink (`VIX9D/VIX {v9r:.2f}x`) — avoid chasing pre-event entries")
    live_guard_note = ""
    if vix_live_is_newer and vix_live is not None and vr_eod is not None and vr_eff is not None and vr_eff > vr_eod:
        live_guard_note = f" · Live VIX {vix_live:.2f} -> est {vr_eff:.3f}"
    add(
        "Vol Term Structure",
        f"VIX/VIX3M {_f(vr_eod, '.3f')} · VIX9D/VIX {_f(v9r, '.2f', 'x')} · VIX1D {_f(ctx.get('vix1d'), '.2f')}{live_guard_note}",
        sc,
        "Steep contango funds carry; >1.0 or live VIX spike overrides stale EOD contango",
    )

    # 2. Dispersion & Implied Correlation Pinch / Macro Correlation Stress [-2, +1] (percentile-gated U-shape)
    c1, dsp, vxns = ctx.get("cor1m"), ctx.get("disp_spread"), ctx.get("vxn_spread")
    c1_pct, c1_n = ctx.get("cor1m_pct"), int(ctx.get("cor1m_n") or 0)
    corr_pinch = bool(ctx.get("corr_pinch"))
    corr_spike_flag = bool(ctx.get("corr_spike"))
    use_c1_pct = c1_n >= THRESHOLDS.min_pct_obs and c1_pct is not None
    if corr_pinch or (c1 is not None and c1 >= THRESHOLDS.cor1m_spike_abs):
        sc = -2
    elif corr_spike_flag or (not use_c1_pct and c1 is not None and (c1 <= 16.0 or c1 >= 32.0)) or (vxns is not None and vxns >= 6.0):
        sc = -1
    elif (use_c1_pct and 20.0 <= c1_pct <= 80.0) or (not use_c1_pct and c1 is not None and 18.0 <= c1 <= 28.0):  # type: ignore[operator]
        sc = 1
    else:
        sc = 0
        if c1 is None and vxns is None:
            missing_signals.append("Dispersion / Correlation Pinch")
    c1_pct_s = f" ({_fmt_pct_rank(c1_pct)} 1Y)" if c1_pct is not None else ""
    add(
        "Dispersion / Correlation Pinch",
        f"COR1M {_f(c1, '.1f', '%')}{c1_pct_s} · DSPX−VIX {_f(dsp, '+.1f')} pts · VXN−VIX {_f(vxns, '+.1f')} pts",
        sc,
        "1Y-pct-gated U-shape: <=10th pct (<=20%) + DSPX−VIX>=15 = pinch; >=90th pct / >=45% = macro stress",
    )

    # 3. Dealer Vol-of-Vol [-2, +1] (SKEW decoupled to hedge-cost expression only)
    sk, vv = ctx.get("skew"), ctx.get("vvix")
    vv_pct, vv_n = ctx.get("vvix_pct_1y"), int(ctx.get("vvix_n") or 0)
    use_vv_pct = vv_n >= THRESHOLDS.min_pct_obs and vv_pct is not None
    sc = 0
    if vv is None and sk is None:
        missing_signals.append("Dealer Vol-of-Vol (SKEW = Cost)")
    elif vv is not None and vv >= THRESHOLDS.vvix_panic_abs:
        sc = -2  # acute vol-of-vol panic
    elif (use_vv_pct and vv_pct >= THRESHOLDS.vvix_elev_pct) or (not use_vv_pct and vv is not None and vv >= THRESHOLDS.vvix_elev_fallback):  # type: ignore[operator]
        sc = -1
    elif vv is not None and ((use_vv_pct and vv_pct <= 40.0) or (not use_vv_pct and vv < 92.0)):  # type: ignore[operator]
        sc = 1
    vv_pct_s = f" ({_fmt_pct_rank(vv_pct)} 1Y)" if vv_pct is not None else ""
    add(
        "Dealer Vol-of-Vol (SKEW = Cost)",
        f"VVIX {_f(vv, '.1f')}{vv_pct_s} · SKEW {_f(sk, '.1f')} _(hedge-cost only)_",
        sc,
        "Vol-cluster member (capped w/ #1 & #6); VVIX >=85th pct (-1) / >=125 (-2); SKEW guides option wing choice",
    )

    # 4. Options Put/Call & OI Split [-1, +2] (prefers 5D smoothed ratios; SPX P/C recalibrated to 1.35)
    eq_pc, spx_pc, vix_cp = ctx.get("equity_pc"), ctx.get("spx_pc"), ctx.get("vix_oi_cp")
    eq_5d, spx_5d = ctx.get("equity_pc_5d"), ctx.get("spx_pc_5d")
    eq_eval = eq_5d if eq_5d is not None else eq_pc
    spx_eval = spx_5d if spx_5d is not None else spx_pc
    if eq_eval is None:
        sc, live = 0, "CBOE daily options stats unavailable"
        missing_signals.append("Options Sentiment Split")
    else:
        if (
            eq_eval <= THRESHOLDS.eq_pc_froth_max
            and spx_eval is not None
            and spx_eval >= THRESHOLDS.spx_pc_froth_min
        ):
            sc = -1
        elif eq_eval >= THRESHOLDS.eq_pc_capitulation_min:
            sc = 2  # contrarian retail fear washout
        elif spx_eval is not None and spx_eval >= THRESHOLDS.spx_pc_hedged_abs:
            sc = 0  # structurally >1.0; heavy hedging = hedged book, not automatic panic
        elif 0.55 <= eq_eval <= 0.72:
            sc = 1
        else:
            sc = 0
        live = (
            f"Equity P/C {_f(eq_pc, '.2f')} (5D {_f(eq_5d, '.2f')}) "
            f"vs SPX P/C {_f(spx_pc, '.2f')} (5D {_f(spx_5d, '.2f')}) · VIX Call/Put OI {_f(vix_cp, '.2f', 'x')}"
        )
    add(
        "Options Sentiment Split",
        live,
        sc,
        f"5D smoothed: Eq P/C <0.48 = call froth; SPX P/C >={THRESHOLDS.spx_pc_hedged_abs:.2f} = hedged (neutral); Eq >=0.80 = capitulation",
    )

    # 5. CTA Trend & Symmetric Convexity [-2, +2] (TSMOM primary when available; upside cover symmetry)
    w_cta = ctx.get("weighted_cta")
    tsmom_wt = ctx.get("cta_tsmom_weighted")
    eq_cta = ctx.get("eq_cta")
    d_down15 = ctx.get("shock_down15_delta")
    d_up20 = ctx.get("shock_up20_delta")
    primary_cta = tsmom_wt if tsmom_wt is not None else w_cta
    primary_lbl = "TSMOM" if tsmom_wt is not None else "DMA"
    cliff = bool(ctx.get("has_cliff"))
    fresh_breach = bool(ctx.get("has_fresh_breach"))
    upside_asym = bool(
        d_up20 is not None
        and d_down15 is not None
        and d_up20 >= abs(d_down15) + 10
    )
    if primary_cta is None:
        sc = 0
        missing_signals.append("CTA Trend & Convexity")
    elif primary_cta <= -40 or ((cliff or fresh_breach) and d_down15 is not None and d_down15 <= -20 and not upside_asym):
        sc = -2
    elif (cliff or fresh_breach) and upside_asym:
        sc = -1 if primary_cta < -20 else 0  # downside breach offset by asymmetric upside short-covering
    elif primary_cta < 0 and upside_asym:
        sc = 1  # light/short CTAs with asymmetric upside short-covering convexity
    elif cliff or fresh_breach or primary_cta <= -15:
        sc = -1
    elif 15 <= primary_cta <= 65 and not cliff and not fresh_breach:
        sc = 2 if upside_asym else 1
    else:
        sc = 0
    w_cta_s = f"{w_cta:+d}" if isinstance(w_cta, int) else _f(w_cta, "+.0f")
    ts_s = f" · TSMOM {tsmom_wt:+d}" if isinstance(tsmom_wt, int) else ""
    d15_s = f"{d_down15:+d}" if isinstance(d_down15, int) else _f(d_down15, "+.0f")
    u20_s = f"{d_up20:+d}" if isinstance(d_up20, int) else _f(d_up20, "+.0f")
    breach_tag = " · Fresh 50D/200D breach" if fresh_breach else ""
    add(
        "CTA Trend & Convexity",
        f"{primary_lbl} Wt {primary_cta:+d} (DMA Wt {w_cta_s}, Eq {eq_cta:+d}{ts_s}) · -1.5% Δ {d15_s} / +2% Δ {u20_s}{breach_tag}"
        if isinstance(primary_cta, int) and isinstance(eq_cta, int)
        else f"Notional-Wt CTA {w_cta_s} · -1.5% Δ {d15_s} / +2% Δ {u20_s}{breach_tag}",
        sc,
        "Symmetric convexity: downside sell cliffs (-1/-2) vs short-covering asymmetry (+1/+2); vol-scaled TSMOM primary",
    )

    # 6. Vol-Control Marginal Flow & 21D Pipeline [-2, +2]
    vcf, d5 = ctx.get("vol_ctrl_flow"), ctx.get("vol_ctrl_delta_5d")
    d21 = ctx.get("vol_ctrl_delta_21d")
    vc_alloc = ctx.get("vol_ctrl_alloc")
    if not vcf:
        sc = 0
        missing_signals.append("Vol-Control Marginal Flow")
    elif vcf == "FORCED SELLING":
        sc = -2
    elif vcf == "MECHANICAL BUYING":
        sc = 2 if (((d5 is not None and d5 >= 4.0) or (d21 is not None and d21 >= THRESHOLDS.vc_pipe_strong_buy_pp)) and (vc_alloc is None or vc_alloc < 125.0)) else 1
    elif d21 is not None and d21 >= THRESHOLDS.vc_pipe_buy_pp and vcf != "MILD TRIMMING":
        sc = 1  # conditional 21D re-leveraging pipeline capped at +1 until 5D buying confirms
    elif vcf == "MILD TRIMMING":
        sc = -1
    else:
        sc = 0
    d21_s = f" · 21D {_f(d21, '+.1f', 'pp')}" if d21 is not None else ""
    add(
        "Vol-Control Marginal Flow",
        f"`{vcf or 'UNAVAILABLE'}` · Alloc {_f(vc_alloc, '.0f', '%')} "
        f"(5D {_f(d5, '+.1f', 'pp')}{d21_s} · BE ±{_f(ctx.get('vol_ctrl_be'), '.2f', '%/d')})",
        sc,
        "Vol-cluster member (capped w/ #1 & #3); conditional 21D pipeline >=+10pp (+1), confirmed 5D buying (+2)",
    )

    # 7. Factor, Breadth & Pod-Shop Tape [-2, +2] (1M-confirmed standalone high-beta override)
    smh200 = ctx.get("smh_sma200")
    mtum200 = ctx.get("mtum_sma200")
    hb1w = ctx.get("sphb_splv_1w")
    hb1m = ctx.get("sphb_splv_1m")
    rsp1m = ctx.get("rsp_spy_1m")
    if (smh200 is not None and smh200 <= -10.0) or (mtum200 is not None and mtum200 <= -5.0):
        sc = -2 if (hb1w is not None and hb1w < -1.5) else -1
    elif (hb1m is not None and hb1m <= -5.0) or (
        hb1w is not None and hb1w <= -4.5 and (hb1m is None or hb1m < 0.0)
    ):
        sc = -1  # 1M-confirmed high-beta pod liquidation before 200D breaks
    elif (
        smh200 is not None
        and smh200 > 0
        and mtum200 is not None
        and mtum200 > 0
        and rsp1m is not None
        and rsp1m >= -0.5
    ):
        sc = 2
    else:
        sc = 0
        if smh200 is None and mtum200 is None:
            missing_signals.append("Factor, Breadth & Pod Tape")
    if sc >= 0 and hb1w is not None and hb1w <= -3.5:
        execution_flags.append(
            f"Fast 1W high-beta wobble (`SPHB−SPLV {hb1w:+.1f}%` 1W) — stage entries patiently"
        )
    add(
        "Factor, Breadth & Pod Tape",
        f"SMH {_f(smh200, '+.1f', '%')} 200D · MTUM {_f(mtum200, '+.1f', '%')} 200D · SPHB−SPLV 1W {_f(hb1w, '+.2f', '%')} / 1M {_f(hb1m, '+.2f', '%')}",
        sc,
        "Pod-shop momentum/AI unwind or 1M-confirmed high-beta liquidation beneath headline index",
    )

    # 8. CFTC Futures & Carry Positioning [-2, +1]
    es_pct = ctx.get("es_cot_pct")
    vix_pct = ctx.get("vix_cot_pct")
    rty_pct = ctx.get("rty_cot_pct")
    jpy_net = ctx.get("jpy_lev_net")
    jpy_pct = ctx.get("jpy_cot_pct")
    fxy_1w = ctx.get("fxy_1w")
    iwm_sma200 = ctx.get("iwm_sma200")
    cot_stale = bool(ctx.get("cot_stale"))
    sc = 0
    if cot_stale or (es_pct is None and rty_pct is None and vix_pct is None):
        missing_signals.append("CFTC Fast-Money & Carry COT")
    else:
        if vix_pct is not None and vix_pct <= 20.0:
            sc -= 1  # crowded short VIX futures
        rty_trap = bool(
            rty_pct is not None
            and (rty_pct >= 90.0 or (rty_pct >= 85.0 and (iwm_sma200 is None or iwm_sma200 < 0.0)))
        )
        jpy_squeeze = bool(jpy_pct is not None and jpy_pct <= 15.0 and fxy_1w is not None and fxy_1w >= 1.5)
        if rty_trap or jpy_squeeze:
            sc -= 1
        elif es_pct is not None and es_pct <= 25.0:
            sc += 1
    jpy_s = f"{jpy_net:+,}" if isinstance(jpy_net, int) else _f(jpy_net, "+,.0f")
    cot_live = (
        "CFTC COT stale (>14d) — omitted from scoring"
        if cot_stale
        else f"ES {_fmt_pct_rank(es_pct)} · RTY {_fmt_pct_rank(rty_pct)} · VIX {_fmt_pct_rank(vix_pct)} · JPY Net {jpy_s}"
        + (" (SQUEEZE)" if (jpy_pct is not None and jpy_pct <= 15.0 and fxy_1w is not None and fxy_1w >= 1.5) else " _(ctx)_")
    )
    add(
        "CFTC Fast-Money & Carry COT",
        cot_live,
        sc,
        "Crowded short VIX (≤20th), unhedged RTY (≥85th w/ IWM<200D or ≥90th), or JPY carry squeeze; washed-out ES ≤25th +1",
    )

    # 9. Real-Rate, Bond-Vol, Risk-Parity & Credit Veto [-2, 0] (MOVE/VXTLT percentile-aware)
    relv, r10, orcl, crwv = ctx.get("spy_rel_vol"), ctx.get("real_10y"), ctx.get("orcl_cds"), ctx.get("crwv_cds")
    move_spot, ccc_oas = ctx.get("move_spot"), ctx.get("ccc_oas_bp")
    move_pct_60d = ctx.get("move_pct_60d")
    vxtlt, vxtlt_pct, vxtlt_n = ctx.get("vxtlt"), ctx.get("vxtlt_pct"), int(ctx.get("vxtlt_n") or 0)
    rp_stress = bool(ctx.get("rp_stress"))
    move_elev = (
        (move_pct_60d is not None and move_pct_60d >= THRESHOLDS.move_elev_pct and (move_spot is None or move_spot >= 95.0))
        if move_spot is not None and move_pct_60d is not None
        else (move_spot is not None and move_spot >= THRESHOLDS.move_elev_fallback)
    )
    vxtlt_elev = (
        (vxtlt_pct is not None and vxtlt_pct >= THRESHOLDS.vxtlt_elev_pct)
        if (vxtlt_n >= THRESHOLDS.min_pct_obs and vxtlt_pct is not None)
        else (vxtlt is not None and vxtlt >= THRESHOLDS.vxtlt_elev_fallback)
    )
    sc = 0
    if (
        (r10 is not None and r10 >= REAL_10Y_STRESS_PCT)
        or move_elev
        or (move_spot is None and vxtlt_elev)
        or rp_stress
    ):
        sc -= 1
    if (
        (orcl is not None and orcl >= ORCL_CDS_WATCH_BP)
        or (crwv is not None and crwv >= CRWV_CDS_WATCH_BP)
        or (ccc_oas is not None and ccc_oas >= CCC_OAS_DISTRESSED_BP)
    ):
        sc -= 1
    if relv is not None and relv < 0.65:
        execution_flags.append(f"Thin SPY tape (`RelVol {relv:.2f}x`) — limit orders only")
    veto_parts = [
        f"SPY RelVol {_f(relv, '.2f', 'x')}",
        f"10Y Real {_f(r10, '.2f', '%')}",
        f"ORCL/CRWV CDS {_f(orcl, '.0f')}/{_f(crwv, '.0f')} bp",
    ]
    if move_spot is not None:
        m_p_s = f" (P{move_pct_60d:.0f})" if move_pct_60d is not None else ""
        veto_parts.append(f"MOVE {move_spot:.1f}{m_p_s}")
    elif vxtlt is not None:
        veto_parts.append(f"VXTLT {vxtlt:.1f}")
    if ccc_oas is not None:
        veto_parts.append(f"CCC OAS {ccc_oas:,.0f} bp")
    if rp_stress:
        veto_parts.append("RP Stress")
    add(
        "Liquidity, Real-Rate & Credit Veto",
        " · ".join(veto_parts),
        sc,
        "2.5%+ real rates / MOVE >=P85 & >=95 (or >=105 fallback) + wide AI CDS / CCC OAS cap gross; RelVol = execution timing",
    )

    # Cap correlated vol-cluster signals (1=Term Structure, 3=VVIX, 6=Vol-Control) to [-3, +3]
    vol_cluster_raw = rows[0][2] + rows[2][2] + rows[5][2]
    vol_cluster_capped = max(-THRESHOLDS.vol_cluster_cap, min(THRESHOLDS.vol_cluster_cap, vol_cluster_raw))
    vol_cluster_adj = vol_cluster_capped - vol_cluster_raw
    total = sum(r[2] for r in rows) + vol_cluster_adj

    forced_unwind_reasons: list[str] = []
    if vr_eff is not None and vr_eff >= 1.0:
        src_lbl = "Live VIX/VIX3M" if (vix_live_is_newer and vr_eod is not None and vr_eff > vr_eod) else "VIX/VIX3M"
        forced_unwind_reasons.append(f"{src_lbl} {vr_eff:.3f} >= 1.00")
    if vcf == "FORCED SELLING":
        forced_unwind_reasons.append("Vol-Control FORCED SELLING")
    forced_unwind = bool(forced_unwind_reasons)

    active_signals = 9 - len(missing_signals)
    core_missing = (
        "Vol Term Structure" in missing_signals
        and "CTA Trend & Convexity" in missing_signals
        and "Vol-Control Marginal Flow" in missing_signals
    )
    data_unavailable = (not forced_unwind) and (active_signals < 4 or core_missing)

    if forced_unwind or total <= -10:
        call = "MAX DEFENSIVE / DE-GROSS — FORCED LIQUIDATION GUARD"
    elif data_unavailable:
        call = "HOLD / VERIFY POSITIONING FEEDS"
    elif total >= 5:
        call = "EXPAND GROSS & NET (+15-25% BETA) — PRESS BREAKOUTS"
    elif total >= 2:
        call = "CONSTRUCTIVE — HOLD CORE GROSS, ADD ON 20D PULLBACKS"
    elif total >= -2:
        call = "NEUTRAL / SELECTIVE — CAP GROSS, TIGHT NET, OWN INDEX HEDGES"
    else:
        call = "DEFENSIVE / HEDGED — TRIM HIGH-BETA GROSS, TIGHT NET, OWN CHEAP INDEX PUTS"
    return {
        "rows": rows,
        "total": total,
        "vol_cluster_raw": vol_cluster_raw,
        "vol_cluster_capped": vol_cluster_capped,
        "vol_cluster_adj": vol_cluster_adj,
        "min_score": SCORECARD_MIN_SCORE,
        "max_score": SCORECARD_MAX_SCORE,
        "max": SCORECARD_MAX_SCORE,
        "forced_unwind": forced_unwind,
        "forced_unwind_reasons": forced_unwind_reasons,
        "active_signals": active_signals,
        "data_unavailable": data_unavailable,
        "missing_signals": missing_signals,
        "execution_flags": execution_flags,
        "call": call,
    }


def update_history_csv(history_path: Path, row: dict[str, Any]) -> list[dict[str, str]]:
    """Idempotently upsert today's row in data/positioning-history.csv (preserving older rows across schema upgrades)."""
    return upsert_csv_rows(history_path, HISTORY_COLUMNS, [row], ("date",))


def _build_positioning_feed_states(
    vix_series: list[tuple[str, float]],
    options_stats: dict[str, Any],
    cta_rows: list[dict[str, Any]],
    factor_rows: list[dict[str, Any]],
    cot_rows: list[dict[str, Any]],
    tauric_move: dict[str, Any] | None,
    tauric_credit: dict[str, Any] | None,
    tauric_vts: dict[str, Any] | None,
    explicit: dict[str, dict[str, Any]] | None = None,
    *,
    cboe_loaded: int | None = None,
    cboe_expected: int | None = None,
    cboe_lagged: list[str] | None = None,
    cross_context: dict[str, Any] | None = None,
    tauric_ohlcv: dict[str, dict[str, Any]] | None = None,
    tauric_options: dict[str, dict[str, Any]] | None = None,
    sector_rows: list[dict[str, Any]] | None = None,
    igv_row: dict[str, Any] | None = None,
) -> dict[str, dict[str, Any]]:
    """Build structured FieldStates provenance records for all positioning feeds."""
    states: dict[str, dict[str, Any]] = {}
    cross_context = cross_context or {}

    if not vix_series:
        cboe_status, cboe_reason, cboe_retry = "unavailable", "empty_cboe_csv", True
        cboe_detail = ""
    else:
        n_ok = cboe_loaded if cboe_loaded is not None else 1
        n_exp = cboe_expected if cboe_expected is not None else n_ok
        lagged = cboe_lagged or []
        if n_ok < n_exp or lagged:
            cboe_status = "degraded"
            reasons = []
            if n_ok < n_exp:
                reasons.append(f"{n_exp - n_ok} series missing")
            if lagged:
                reasons.append(f"date lag: {', '.join(lagged[:3])}")
            cboe_reason = "; ".join(reasons)
            cboe_retry = True
        else:
            cboe_status, cboe_reason, cboe_retry = "ok", "", False
        cboe_detail = (
            f"{n_ok}/{n_exp} series · {len(vix_series)}d VIX"
            if cboe_expected is not None
            else f"{len(vix_series)}d VIX history"
        )
    states["cboe_indices"] = make_feed_state(
        "CBOE (`VIX1D–1Y / VVIX / SKEW / COR / DSPX / VXTLT`)",
        cboe_status,
        as_of=vix_series[-1][0] if vix_series else "",
        reason=cboe_reason,
        retryable=cboe_retry,
        detail=cboe_detail,
    )
    states["cboe_options"] = make_feed_state(
        "CBOE (`Daily Options Put/Call & OI`)",
        "ok" if options_stats.get("equity_pc") is not None else "unavailable",
        as_of=str(options_stats.get("date") or ""),
        reason="" if options_stats.get("equity_pc") is not None else "no_options_stats",
        retryable=options_stats.get("equity_pc") is None,
        detail="Equity/SPX/VIX P/C & OI" if options_stats.get("equity_pc") is not None else "",
    )
    etf_count = len(cta_rows) + len(factor_rows)
    expected_etfs = len(CTA_BENCHMARKS) + len(FACTOR_BENCHMARKS)
    states["finviz_etfs"] = make_feed_state(
        "Finviz (`CTA & Factor ETF Batch`)",
        "ok" if etf_count == expected_etfs else ("degraded" if etf_count > 0 else "unavailable"),
        as_of="live" if etf_count > 0 else "",
        reason="" if etf_count == expected_etfs else f"{expected_etfs - etf_count} ETFs missing",
        retryable=etf_count < expected_etfs,
        detail=f"{etf_count}/{expected_etfs} ETFs",
    )
    if sector_rows is not None or igv_row is not None:
        int_count = len(sector_rows or []) + (1 if igv_row else 0)
        exp_int = len(SECTOR_ETFS) + len(INTERNALS_THEME_ETFS)
        states["finviz_internals_etfs"] = make_feed_state(
            "Finviz (`11 SPDR Sectors & IGV`)",
            "ok" if int_count == exp_int else ("degraded" if int_count > 0 else "unavailable"),
            as_of="live" if int_count > 0 else "",
            reason="" if int_count == exp_int else f"{exp_int - int_count} internals ETFs missing",
            retryable=int_count < exp_int,
            detail=f"{int_count}/{exp_int} ETFs",
        )
    cot_any_stale = any(c.get("stale") for c in cot_rows)
    if not cot_rows:
        cot_status, cot_reason, cot_retry = "unavailable", "empty_cot_response", True
    elif cot_any_stale or len(cot_rows) < len(COT_CONTRACTS):
        cot_status = "degraded"
        r_bits = []
        if len(cot_rows) < len(COT_CONTRACTS):
            r_bits.append(f"{len(COT_CONTRACTS) - len(cot_rows)} contracts missing")
        if cot_any_stale:
            r_bits.append(f"stale >{COT_MAX_AGE_DAYS}d")
        cot_reason, cot_retry = "; ".join(r_bits), True
    else:
        cot_status, cot_reason, cot_retry = "ok", "", False
    states["cftc_cot"] = make_feed_state(
        "CFTC (`TFF Financial Futures COT`)",
        cot_status,
        as_of=cot_rows[0]["date"] if cot_rows else "",
        reason=cot_reason,
        retryable=cot_retry,
        detail=f"{len(cot_rows)}/{len(COT_CONTRACTS)} contracts" if cot_rows else "",
    )

    # Cross-monitor CSV provenance (surfaces silent staleness drops in Signal 9)
    if cross_context.get("rates_stale"):
        states["cross_rates_csv"] = make_feed_state(
            "Local CSV (`fedwatch-history.csv`)",
            "degraded",
            as_of=str(cross_context.get("rates_date") or ""),
            reason=f"stale ({cross_context.get('rates_age_days')}d > {CROSS_CONTEXT_MAX_AGE_DAYS}d; omitted from Signal 9)",
            retryable=False,
        )
    elif cross_context.get("real_10y") is not None or cross_context.get("us10y") is not None:
        states["cross_rates_csv"] = make_feed_state(
            "Local CSV (`fedwatch-history.csv`)",
            "ok",
            as_of=str(cross_context.get("rates_date") or "local"),
            detail=f"10Y Real {_f(cross_context.get('real_10y'), '.2f', '%')} · UST {_f(cross_context.get('us10y'), '.2f', '%')}",
        )
    else:
        states["cross_rates_csv"] = make_feed_state(
            "Local CSV (`fedwatch-history.csv`)",
            "unavailable",
            reason="csv_missing_or_empty",
            retryable=False,
        )

    if cross_context.get("credit_stale"):
        states["cross_credit_csv"] = make_feed_state(
            "Local CSV (`ai-credit-history.csv`)",
            "degraded",
            as_of=str(cross_context.get("credit_date") or ""),
            reason=f"stale ({cross_context.get('credit_age_days')}d > {CROSS_CONTEXT_MAX_AGE_DAYS}d; omitted from Signal 9)",
            retryable=False,
        )
    elif cross_context.get("orcl_cds") is not None or cross_context.get("crwv_cds") is not None:
        states["cross_credit_csv"] = make_feed_state(
            "Local CSV (`ai-credit-history.csv`)",
            "ok",
            as_of=str(cross_context.get("credit_date") or "local"),
            detail=f"ORCL {_f(cross_context.get('orcl_cds'), '.0f')} / CRWV {_f(cross_context.get('crwv_cds'), '.0f')} bp",
        )
    else:
        states["cross_credit_csv"] = make_feed_state(
            "Local CSV (`ai-credit-history.csv`)",
            "unavailable",
            reason="csv_missing_or_empty",
            retryable=False,
        )

    if tauric_ohlcv:
        n_o, n_eo = len(tauric_ohlcv), len(TAURIC_OHLCV_TICKERS)
        o_dt = max((str(v.get("as_of") or "") for v in tauric_ohlcv.values()), default="")
        states["tauric_ohlcv"] = make_feed_state(
            "Tauric (`Core ETF OHLCV / C2C RV`)",
            "ok" if n_o == n_eo else "degraded",
            as_of=o_dt,
            reason="" if n_o == n_eo else f"{n_eo - n_o} ETFs missing",
            retryable=n_o < n_eo,
            detail=f"{n_o}/{n_eo} ETFs (C2C RV + 21D roll-off + TSMOM)",
        )
    else:
        states["tauric_ohlcv"] = make_feed_state(
            "Tauric (`Core ETF OHLCV / C2C RV`)",
            "unavailable",
            reason="not_configured (TAURIC_API_KEY unset)" if not TAURIC_API_KEY else "unavailable",
            retryable=bool(TAURIC_API_KEY),
        )

    if tauric_options:
        n_op, n_eop = len(tauric_options), len(TAURIC_OPTIONS_TICKERS)
        op_dt = max((str(v.get("date") or "") for v in tauric_options.values()), default="")
        states["tauric_options"] = make_feed_state(
            "Tauric (`SPY/QQQ Options Walls & OI-GEX`)",
            "ok" if n_op == n_eop else "degraded",
            as_of=op_dt,
            reason="" if n_op == n_eop else f"{n_eop - n_op} chains missing",
            retryable=n_op < n_eop,
            detail=f"{n_op}/{n_eop} chains",
        )
    else:
        states["tauric_options"] = make_feed_state(
            "Tauric (`SPY/QQQ Options Walls & OI-GEX`)",
            "unavailable",
            reason="not_configured (TAURIC_API_KEY unset)" if not TAURIC_API_KEY else "unavailable",
            retryable=bool(TAURIC_API_KEY),
        )

    states["tauric_move"] = make_feed_state(
        "Tauric (`ICE BofA MOVE`)",
        "ok" if tauric_move else "unavailable",
        as_of=tauric_move["date"] if tauric_move else "",
        reason="" if tauric_move else ("not_configured (TAURIC_API_KEY unset)" if not TAURIC_API_KEY else "unavailable"),
        retryable=bool(TAURIC_API_KEY) and not bool(tauric_move),
        detail=f"MOVE {tauric_move['spot']:.2f}" if tauric_move else "",
    )
    states["tauric_credit_oas"] = make_feed_state(
        "Tauric (`Corporate OAS Ladder`)",
        "ok" if tauric_credit else "unavailable",
        as_of=tauric_credit["date"] if tauric_credit else "",
        reason="" if tauric_credit else ("not_configured (TAURIC_API_KEY unset)" if not TAURIC_API_KEY else "unavailable"),
        retryable=bool(TAURIC_API_KEY) and not bool(tauric_credit),
        detail=f"{len(tauric_credit['ladder_bp'])} tiers" if tauric_credit else "",
    )
    states["tauric_vts"] = make_feed_state(
        "Tauric (`VIX1Y & Live VIX`)",
        "ok" if tauric_vts else "unavailable",
        as_of=(tauric_vts.get("vix_live_date") or tauric_vts.get("vix_1y_date") or "") if tauric_vts else "",
        reason="" if tauric_vts else ("not_configured (TAURIC_API_KEY unset)" if not TAURIC_API_KEY else "unavailable"),
        retryable=bool(TAURIC_API_KEY) and not bool(tauric_vts),
        detail=f"VIX1Y {_f(tauric_vts['vix_1y'], '.2f')}" if tauric_vts else "",
    )
    if explicit:
        states.update(explicit)
    return states


_POSITIONING_HYSTERESIS_POLICY = HysteresisPolicy(
    directive_col="pm_call",
    score_col="pm_score",
    band_cutoffs={4: 5.0, 3: 2.0, 2: -2.0, 1: -9.0},
    date_cols=("date",),
    confirm_sessions=2,
    freeze_suffix=" (no net-new gross adds until confirmed)",
    unavailable_note="`FAST DE-RISK (T+0)` (positioning feeds unavailable — hold prior cap, freeze adds)",
)


def build_coverage_boundary() -> list[str]:
    """Build Coverage Boundary disclosure (kept in monitor script for verify_gates.py detection)."""
    lines = ["### 7. Coverage Boundary — What Free Public Data Cannot Observe"]
    for item in COVERAGE_BOUNDARY:
        lines.append(f"- {item}")
    return lines


def _make_render_deps() -> PositioningRenderDeps:
    """Bind monitor domain helpers, constants, and Coverage Boundary for rendering."""
    return PositioningRenderDeps(
        fmt_pct_rank=_fmt_pct_rank,
        compute_mechanical_calendar=compute_mechanical_calendar,
        us_market_date=us_market_date,
        build_coverage_boundary=build_coverage_boundary,
        feed_provenance_order=FEED_PROVENANCE_ORDER,
    )


def _build_positioning_history_row(ctx: PositioningReportContext) -> dict[str, Any]:
    vix_date, session_date = ctx.vix_date, ctx.session_date
    vix, vix3m, vix_ratio, vix9d = ctx.vix, ctx.vix3m, ctx.vix_ratio, ctx.vix9d
    vvix, skew, spy_row, qqq_row = ctx.vvix, ctx.skew, ctx.spy_row, ctx.qqq_row
    composite_cta, weighted_cta = ctx.composite_cta, ctx.weighted_cta
    spy_rv1w, spy_rv1m = ctx.spy_rv1w, ctx.spy_rv1m
    vol_ctrl_alloc, vol_ctrl_flow = ctx.vol_ctrl_alloc, ctx.vol_ctrl_flow
    smh_sma200, mtum_sma200 = ctx.smh_sma200, ctx.mtum_sma200
    es_cot, nq_cot, vix_cot, jpy_cot = ctx.es_cot, ctx.nq_cot, ctx.vix_cot, ctx.jpy_cot
    regime, vix1d, vix6m, vix1y = ctx.regime, ctx.vix1d, ctx.vix6m, ctx.vix1y
    disp, options_stats = ctx.disp, ctx.options_stats
    sphb_splv_1w, iwf_iwd_1w = ctx.sphb_splv_1w, ctx.iwf_iwd_1w
    pm_score, tauric_move, tauric_credit = ctx.pm_score, ctx.tauric_move, ctx.tauric_credit
    spy_ohlcv, rp, tauric_options = ctx.spy_ohlcv, ctx.rp, ctx.tauric_options
    spy_opt = tauric_options.get("SPY") or {}
    rv_21d_c2c = spy_ohlcv.get("rv_21d") if spy_ohlcv else None
    rv_ewma = spy_ohlcv.get("rv_ewma") if spy_ohlcv else None
    vrp_c2c = round(vix - rv_21d_c2c, 1) if (vix is not None and rv_21d_c2c is not None) else None
    vrp_fwd = round(vix - rv_ewma, 1) if (vix is not None and rv_ewma is not None) else None
    tsmom_5d_chg = spy_ohlcv.get("tsmom_5d_chg") if spy_ohlcv else None
    vsig = ctx.vol_signals or {}
    post_crush = vsig.get("post_crush") or {}
    sv_spy = vsig.get("spot_vol_spy") or {}
    sv_qqq = vsig.get("spot_vol_qqq") or {}
    vdiv = vsig.get("vol_div") or {}
    mi = ctx.market_internals or {}
    mi_rot = mi.get("rsp_qqq") or {}
    mi_br = mi.get("breadth") or {}
    mi_er = mi.get("kaufman") or {}
    smh_px = ""
    if ctx.smh_row and ctx.smh_row.get("pos", {}).get("Price"):
        smh_px = str(ctx.smh_row["pos"]["Price"])
    elif isinstance(ctx.tauric_ohlcv.get("SMH"), dict) and ctx.tauric_ohlcv["SMH"].get("close") is not None:
        smh_px = f"{float(ctx.tauric_ohlcv['SMH']['close']):.2f}"
    return {
        "date": session_date or vix_date,
        "vix": f"{vix:.2f}" if vix is not None else "",
        "vix3m": f"{vix3m:.2f}" if vix3m is not None else "",
        "vix_ratio": f"{vix_ratio:.3f}" if vix_ratio is not None else "",
        "vix9d": f"{vix9d:.2f}" if vix9d is not None else "",
        "vvix": f"{vvix:.2f}" if vvix is not None else "",
        "skew": f"{skew:.2f}" if skew is not None else "",
        "spy_price": spy_row["pos"].get("Price", "") if spy_row else "",
        "qqq_price": qqq_row["pos"].get("Price", "") if qqq_row else "",
        "cta_score": str(composite_cta),
        "rv_1w": f"{spy_rv1w:.1f}" if spy_rv1w is not None else "",
        "rv_1m": f"{spy_rv1m:.1f}" if spy_rv1m is not None else "",
        "vol_ctrl_alloc_pct": f"{vol_ctrl_alloc:.1f}" if vol_ctrl_alloc is not None else "",
        "vol_ctrl_flow": vol_ctrl_flow,
        "smh_sma200": f"{smh_sma200:.2f}" if smh_sma200 is not None else "",
        "mtum_sma200": f"{mtum_sma200:.2f}" if mtum_sma200 is not None else "",
        "es_lev_net": str(es_cot["lev_net"]) if es_cot else "",
        "nq_lev_net": str(nq_cot["lev_net"]) if nq_cot else "",
        "regime": regime,
        "vix1d": _f(vix1d, ".2f", dash=""),
        "vix6m": _f(vix6m, ".2f", dash=""),
        "cor1m": _f(disp["cor1m"], ".2f", dash=""),
        "cor3m": _f(disp["cor3m"], ".2f", dash=""),
        "dspx": _f(disp["dspx"], ".2f", dash=""),
        "disp_spread": _f(disp["disp_spread"], ".2f", dash=""),
        "vxn": _f(disp["vxn"], ".2f", dash=""),
        "rvx": _f(disp["rvx"], ".2f", dash=""),
        "pc_total": _f(options_stats.get("total_pc"), ".2f", dash=""),
        "pc_equity": _f(options_stats.get("equity_pc"), ".2f", dash=""),
        "pc_spx": _f(options_stats.get("spx_pc"), ".2f", dash=""),
        "pc_vix": _f(options_stats.get("vix_pc"), ".2f", dash=""),
        "vix_cot_lev_net": str(vix_cot["lev_net"]) if vix_cot else "",
        "jpy_cot_lev_net": str(jpy_cot["lev_net"]) if jpy_cot else "",
        "sphb_splv_1w": _f(sphb_splv_1w, ".2f", dash=""),
        "iwf_iwd_1w": _f(iwf_iwd_1w, ".2f", dash=""),
        "cta_weighted_score": str(weighted_cta),
        "pm_score": str(pm_score["total"]),
        "pm_call": pm_score["call"],
        # v4 institutional history fields
        "vix1y": _f(vix1y, ".2f", dash=""),
        "vxtlt": _f(disp["vxtlt"], ".2f", dash=""),
        "vixeq": _f(disp["vixeq"], ".2f", dash=""),
        "gvz": _f(disp["gvz"], ".2f", dash=""),
        "ovx": _f(disp["ovx"], ".2f", dash=""),
        "move": _f(tauric_move["spot"] if tauric_move else None, ".2f", dash=""),
        "ccc_oas_bp": _f(tauric_credit["ccc_bp"] if tauric_credit else None, ".0f", dash=""),
        "rv_21d_c2c": _f(rv_21d_c2c, ".2f", dash=""),
        "vrp_c2c": _f(vrp_c2c, ".1f", dash=""),
        "spy_tlt_corr63": _f(rp["corr_63d"], ".2f", dash=""),
        "spy_call_wall": _f(spy_opt.get("call_wall"), ".0f", dash=""),
        "spy_put_wall": _f(spy_opt.get("put_wall"), ".0f", dash=""),
        # v5 logic v2 history fields
        "vol_ctrl_delta_21d_pp": _f(ctx.vc_details.get("delta_21d_pp"), ".1f", dash=""),
        "rv_ewma": _f(rv_ewma, ".2f", dash=""),
        "vrp_fwd": _f(vrp_fwd, ".1f", dash=""),
        "cta_tsmom_weighted": str(ctx.weighted_tsmom) if ctx.weighted_tsmom is not None else "",
        "tsmom_5d_chg": str(tsmom_5d_chg) if tsmom_5d_chg is not None else "",
        # v6 Phase 1 GMI vol-surface diagnostics & forward-return audit
        "smh_price": smh_px,
        "vix_5d_chg": _f(ctx.vts.get("vix_5d_chg"), ".2f", dash=""),
        "days_vix_backwardation": str(int(ctx.vts.get("days_vix_backwardation") or 0)),
        "post_crush_vrp_healing": "1" if post_crush.get("active") else "0",
        "spot_up_vol_up_spy_pct": _f(sv_spy.get("rate_pct"), ".1f", dash=""),
        "spot_up_vol_up_qqq_pct": _f(sv_qqq.get("rate_pct"), ".1f", dash=""),
        "vxn_spread_pct": _f(disp.get("vxn_spread_pct"), ".1f", dash=""),
        "vol_divergence_regime": str(vdiv.get("regime") or disp.get("vol_divergence_regime") or ""),
        "spy_skew_25d": _f(vsig.get("spy_skew_25d"), ".1f", dash=""),
        "qqq_skew_25d": _f(vsig.get("qqq_skew_25d"), ".1f", dash=""),
        # v7 Phase 2 MECE 5-pillar scorecard subtotals
        **{
            csv_col: (
                str(ctx.pillar_breakdown["by_id"][pid]["score"])
                if isinstance(ctx.pillar_breakdown.get("by_id"), dict) and pid in ctx.pillar_breakdown["by_id"]
                else ""
            )
            for pid, _, csv_col, _, _, _ in PILLAR_SPECS
        },
        # v8 Phase 3 GMI Market Internals diagnostics
        "rsp_qqq_rsi14": _f(mi_rot.get("rsi_14"), ".1f", dash=""),
        "rsp_qqq_ma200_pct": _f(mi_rot.get("ma200_dist_pct"), ".2f", dash=""),
        "rsp_spy_1d": _f(mi_br.get("rsp_spy_1d"), ".2f", dash=""),
        "cyc_def_1d": _f(mi_br.get("cyc_def_1d"), ".2f", dash=""),
        "sector_above_50d_pct": _f(mi_br.get("pct_above_50d"), ".1f", dash=""),
        "breadth_state": "" if mi_br.get("state") in (None, "", "UNAVAILABLE") else str(mi_br.get("state")),
        "spy_kaufman_er21": _f(mi_er.get("er_21d"), ".3f", dash=""),
        "spy_er21_pct_1y": _f(mi_er.get("er_21d_pct_1y"), ".1f", dash=""),
    }


def _positioning_directive_rank(call: str) -> int | None:
    """Map PM positioning directive strings to ordinal risk-on ranks for hysteresis confirmation."""
    c = (call or "").upper()
    if "HOLD / VERIFY" in c:
        return None
    if "MAX DEFENSIVE" in c:
        return 0
    if "DEFENSIVE" in c:
        return 1
    if "NEUTRAL" in c:
        return 2
    if "CONSTRUCTIVE" in c:
        return 3
    if "EXPAND" in c:
        return 4
    return None


def build_markdown(
    vix_series: list[tuple[str, float]],
    vix3m_series: list[tuple[str, float]],
    cta_rows: list[dict[str, Any]],
    cot_rows: list[dict[str, Any]],
    now_utc: dt.datetime,
    chart_url: str = "",
    *,
    vix1d_series: list[tuple[str, float]] | None = None,
    vix9d_series: list[tuple[str, float]] | None = None,
    vix6m_series: list[tuple[str, float]] | None = None,
    vix1y_series: list[tuple[str, float]] | None = None,
    vvix_series: list[tuple[str, float]] | None = None,
    skew_series: list[tuple[str, float]] | None = None,
    cor1m_series: list[tuple[str, float]] | None = None,
    cor3m_series: list[tuple[str, float]] | None = None,
    cor6m_series: list[tuple[str, float]] | None = None,
    cor1y_series: list[tuple[str, float]] | None = None,
    dspx_series: list[tuple[str, float]] | None = None,
    vixeq_series: list[tuple[str, float]] | None = None,
    vxn_series: list[tuple[str, float]] | None = None,
    rvx_series: list[tuple[str, float]] | None = None,
    vxtlt_series: list[tuple[str, float]] | None = None,
    gvz_series: list[tuple[str, float]] | None = None,
    ovx_series: list[tuple[str, float]] | None = None,
    options_stats: dict[str, Any] | None = None,
    factor_rows: list[dict[str, Any]] | None = None,
    cross_context: dict[str, Any] | None = None,
    tauric_move: dict[str, Any] | None = None,
    tauric_credit: dict[str, Any] | None = None,
    tauric_vts: dict[str, Any] | None = None,
    tauric_ohlcv: dict[str, dict[str, Any]] | None = None,
    tauric_options: dict[str, dict[str, Any]] | None = None,
    feed_states: dict[str, dict[str, Any]] | None = None,
    cboe_loaded: int | None = None,
    cboe_expected: int | None = None,
    prior_history_rows: list[dict[str, str]] | None = None,
    sector_rows: list[dict[str, Any]] | None = None,
    igv_row: dict[str, Any] | None = None,
) -> tuple[str, dict[str, Any]]:
    now_hkt = now_utc.astimezone(HKT)
    vix1d_series = vix1d_series or []
    vix9d_series = vix9d_series or []
    vix6m_series = vix6m_series or []
    vix1y_series = vix1y_series or []
    vvix_series = vvix_series or []
    skew_series = skew_series or []
    cor1m_series = cor1m_series or []
    cor3m_series = cor3m_series or []
    cor6m_series = cor6m_series or []
    cor1y_series = cor1y_series or []
    dspx_series = dspx_series or []
    vixeq_series = vixeq_series or []
    vxn_series = vxn_series or []
    rvx_series = rvx_series or []
    vxtlt_series = vxtlt_series or []
    gvz_series = gvz_series or []
    ovx_series = ovx_series or []
    options_stats = options_stats or {}
    factor_rows = factor_rows or []
    cross_context = cross_context or {}
    tauric_ohlcv = tauric_ohlcv or {}
    tauric_options = tauric_options or {}

    vts = analyze_vol_term_structure(
        vix_series,
        vix3m_series,
        vix1d_series=vix1d_series,
        vix9d_series=vix9d_series,
        vix6m_series=vix6m_series,
        vix1y_series=vix1y_series,
        tauric_vts=tauric_vts,
    )
    vix = vts["vix"]
    vix_date = vts["vix_date"] or now_hkt.strftime("%Y-%m-%d")
    vix_5d = vts["vix_5d"]
    vix_pct_1y = vts["vix_pct_1y"]
    vix1d = vts["vix1d"]
    vix9d = vts["vix9d"]
    vix3m = vts["vix3m"]
    vix6m = vts["vix6m"]
    vix1y = vts["vix1y"]
    vix_ratio = vts["vix_ratio"]
    eff_vix_ratio = vts["effective_vix_ratio"]
    vix9d_ratio = vts["vix9d_ratio"]
    v3_v6_ratio = vts["v3_v6_ratio"]
    term_label = classify_term_structure(vix_ratio)

    vvix = vvix_series[-1][1] if vvix_series else None
    vvix_pct_1y = compute_percentile(vvix, [x for _, x in vvix_series]) if vvix is not None else None
    skew = skew_series[-1][1] if skew_series else None
    skew_pct_1y = compute_percentile(skew, [x for _, x in skew_series]) if skew is not None else None

    disp = analyze_dispersion_correlation(
        vix_series,
        cor1m_series,
        cor3m_series,
        dspx_series,
        vxn_series,
        rvx_series,
        cor6m_series=cor6m_series,
        cor1y_series=cor1y_series,
        vixeq_series=vixeq_series,
        vxtlt_series=vxtlt_series,
        gvz_series=gvz_series,
        ovx_series=ovx_series,
    )

    spy_row = next((r for r in cta_rows if r["ticker"] == "SPY"), None)
    qqq_row = next((r for r in cta_rows if r["ticker"] == "QQQ"), None)
    iwm_row = next((r for r in cta_rows if r["ticker"] == "IWM"), None)
    composite_cta, weighted_cta = compute_weighted_cta_score(cta_rows)

    spy_ohlcv = tauric_ohlcv.get("SPY")
    tlt_ohlcv = tauric_ohlcv.get("TLT")
    spy_rv1w_pk = spy_row["metrics"]["rv_1w_est"] if spy_row else None
    spy_rv1m_pk = spy_row["metrics"]["rv_1m_est"] if spy_row else None
    spy_rel_vol = spy_row["metrics"]["rel_vol"] if spy_row else None

    vc_details = compute_vol_control_details(
        vix, spy_rv1w_pk, spy_rv1m_pk, target_vol=10.0, ohlcv_rolloff=spy_ohlcv
    )
    spy_rv1w = vc_details["rv_1w_used"]
    spy_rv1m = vc_details["rv_1m_used"]
    vol_ctrl_alloc = vc_details["blended_alloc"]
    vrp = round(vix - spy_rv1m, 1) if (vix is not None and spy_rv1m is not None) else None

    next_shock_t_plus = None
    if spy_ohlcv and spy_ohlcv.get("locked_shocks"):
        later_shocks = [s["t_plus"] for s in spy_ohlcv["locked_shocks"] if s["t_plus"] > 5]
        if later_shocks:
            next_shock_t_plus = min(later_shocks)

    vol_ctrl_flow, vol_ctrl_flow_note = compute_vol_control_flow(
        spy_rv1w,
        spy_rv1m,
        eff_vix_ratio,
        delta_5d_pp=vc_details["delta_5d_pp"] if (spy_ohlcv and spy_ohlcv.get("rolloff_5d_rms") is not None) else None,
        rolloff_5d_rms=spy_ohlcv.get("rolloff_5d_rms") if spy_ohlcv else None,
        next_shock_t_plus=next_shock_t_plus,
        vix=vix,
    )
    rp = compute_risk_parity_metrics(
        spy_ohlcv,
        tlt_ohlcv,
        move_spot=tauric_move["spot"] if tauric_move else None,
        vxtlt=disp["vxtlt"],
    )

    cliff_items: list[str] = []
    reclaim_items: list[str] = []
    for r in (spy_row, qqq_row):
        if r and r["metrics"].get("sell_cliff_flags"):
            cliff_items.append(f"`{r['ticker']}` near {', '.join(r['metrics']['sell_cliff_flags'])}")
        if r and r["metrics"].get("reclaim_cliff_flags"):
            reclaim_items.append(f"`{r['ticker']}` below {', '.join(r['metrics']['reclaim_cliff_flags'])}")
    has_trigger_cliff = bool(cliff_items)
    has_fresh_breach = bool(reclaim_items)

    f_map = {r["ticker"]: r for r in factor_rows}
    smh_row, mtum_row, rsp_row = f_map.get("SMH"), f_map.get("MTUM"), f_map.get("RSP")
    ief_row, sphb_row, splv_row = f_map.get("IEF"), f_map.get("SPHB"), f_map.get("SPLV")
    iwf_row, iwd_row, fxy_row = f_map.get("IWF"), f_map.get("IWD"), f_map.get("FXY")
    smh_sma200 = smh_row["metrics"]["sma200"] if smh_row else None
    mtum_sma200 = mtum_row["metrics"]["sma200"] if mtum_row else None
    iwm_sma200 = iwm_row["metrics"]["sma200"] if iwm_row else None
    fxy_1w = fxy_row["metrics"]["perf_1w"] if fxy_row else None
    factor_stress = compute_factor_stress(smh_sma200, mtum_sma200)

    def _pair_spread(a: dict[str, Any] | None, b: dict[str, Any] | None, horizon: str) -> float | None:
        va = a["metrics"].get(horizon) if a else None
        vb = b["metrics"].get(horizon) if b else None
        return round(va - vb, 2) if (va is not None and vb is not None) else None

    rsp_spy_1m = _pair_spread(rsp_row, spy_row, "perf_1m")
    sphb_splv_1w = _pair_spread(sphb_row, splv_row, "perf_1w")
    sphb_splv_1m = _pair_spread(sphb_row, splv_row, "perf_1m")
    iwf_iwd_1w = _pair_spread(iwf_row, iwd_row, "perf_1w")
    iwf_iwd_1m = _pair_spread(iwf_row, iwd_row, "perf_1m")

    cot_map = {c["symbol"]: c for c in cot_rows}
    es_cot, nq_cot, rty_cot = cot_map.get("ES"), cot_map.get("NQ"), cot_map.get("RTY")
    vix_cot, jpy_cot = cot_map.get("VIX"), cot_map.get("JPY")
    cot_stale = bool(cot_rows and all(c.get("stale") for c in cot_rows))
    es_pct = None if (es_cot is None or es_cot.get("stale")) else es_cot["lev_52w_pct"]

    # Precompute prior 10-session max VIX/VIX3M for flush-exhaustion detection (works without history CSV)
    v3_lookup = dict(vix3m_series)
    aligned_vrs = [v / v3_lookup[d] for d, v in vix_series if d in v3_lookup and v3_lookup[d] > 0]
    prior_10d_max_vr = max(aligned_vrs[-11:-1]) if len(aligned_vrs) >= 2 else None

    # Weighted TSMOM score across SPY (50%), QQQ (35%), IWM (15%) when OHLCV history exists
    tsmom_pairs: list[tuple[str, int]] = []
    for tk in ("SPY", "QQQ", "IWM"):
        oh = tauric_ohlcv.get(tk)
        if isinstance(oh, dict) and oh.get("tsmom_score") is not None:
            tsmom_pairs.append((tk, int(oh["tsmom_score"])))
    weighted_tsmom: int | None = None
    if tsmom_pairs:
        tw = sum(CTA_EQUITY_WEIGHTS.get(tk, 0.0) for tk, _ in tsmom_pairs)
        if tw > 0:
            weighted_tsmom = int(round(sum(s * CTA_EQUITY_WEIGHTS.get(tk, 0.0) for tk, s in tsmom_pairs) / tw))
    tsmom_5d_chg = spy_ohlcv.get("tsmom_5d_chg") if spy_ohlcv else None
    spy_rv_ewma = spy_ohlcv.get("rv_ewma") if spy_ohlcv else None
    vrp_fwd = round(vix - spy_rv_ewma, 1) if (vix is not None and spy_rv_ewma is not None) else None
    vrp_5d = round(vix - spy_rv1w, 1) if (vix is not None and spy_rv1w is not None) else None

    shock_rows = compute_cta_shock_matrix(
        cta_rows,
        spy_rv_1m=spy_rv1m,
        vix=vix,
        spy_ohlcv=spy_ohlcv,
        ohlcv_map=tauric_ohlcv,
    )
    down15_delta = next((sr["weighted_delta"] for sr in shock_rows if "-1.5%" in sr["scenario"]), 0)
    up20_delta = next((sr["weighted_delta"] for sr in shock_rows if "+2.0%" in sr["scenario"]), 0)

    regime, stance = classify_positioning_regime(
        vix,
        vix_ratio,
        weighted_tsmom if weighted_tsmom is not None else weighted_cta,
        vol_ctrl_alloc,
        es_pct,
        vix9d_ratio=vix9d_ratio,
        vvix=vvix,
        vvix_pct_1y=vvix_pct_1y,
        vvix_n=len(vvix_series),
        skew=skew,
        has_trigger_cliff=has_trigger_cliff,
        has_fresh_breach=has_fresh_breach,
        factor_stress=factor_stress,
        correlation_pinch=disp["pinch"],
        vol_ctrl_flow=vol_ctrl_flow,
        vol_ctrl_delta_21d=vc_details.get("delta_21d_pp"),
        tsmom_5d_chg=tsmom_5d_chg,
        rv_5d=spy_rv1w,
        rv_21d=spy_rv1m,
        prior_10d_max_vr=prior_10d_max_vr,
        vix_live=vts["vix_live"] if vts["vix_live_is_newer"] else None,
        vix_live_ratio=vts["vix_live_ratio"] if vts["vix_live_is_newer"] else None,
    )
    spy_opt = tauric_options.get("SPY") or {}
    qqq_opt = tauric_options.get("QQQ") or {}
    spy_skew_25d = spy_opt.get("skew_25d_pts")
    qqq_skew_25d = qqq_opt.get("skew_25d_pts")

    # Rolling empirical percentile for 25Δ skew once >= 60 logged sessions accumulate in history CSV
    def _history_col_pct(col: str, cur_val: float | None, min_obs: int = 60) -> float | None:
        if cur_val is None or not prior_history_rows:
            return None
        hist_vals = [
            v
            for row in prior_history_rows
            if isinstance(row, dict)
            for v in (_parse_float(row.get(col)),)
            if v is not None
        ]
        if len(hist_vals) < min_obs:
            return None
        return compute_percentile(cur_val, hist_vals + [cur_val])

    spy_skew_25d_pct = _history_col_pct("spy_skew_25d", spy_skew_25d)
    qqq_skew_25d_pct = _history_col_pct("qqq_skew_25d", qqq_skew_25d)

    vol_div = compute_vol_divergence_regime(
        vxn_spread=disp["vxn_spread"],
        vxn_spread_pct=disp.get("vxn_spread_pct"),
        rvx_spread_pct=disp.get("rvx_spread_pct"),
        vix_pct=vix_pct_1y,
        ovx_pct=disp.get("ovx_pct"),
        spy_skew_25d=spy_skew_25d,
        qqq_skew_25d=qqq_skew_25d,
    )
    qqq_ohlcv = tauric_ohlcv.get("QQQ")
    spot_vol_spy = compute_spot_vol_euphoria(
        spy_ohlcv.get("date_closes", []) if isinstance(spy_ohlcv, dict) else [],
        vix_series,
    )
    spot_vol_qqq = compute_spot_vol_euphoria(
        qqq_ohlcv.get("date_closes", []) if isinstance(qqq_ohlcv, dict) else [],
        vxn_series,
    )
    post_crush = detect_post_crush_vrp_healing(
        vrp_21d=vrp,
        vrp_5d=vrp_5d,
        delta_5d_pp=vc_details.get("delta_5d_pp"),
        delta_21d_pp=vc_details.get("delta_21d_pp"),
        vix_ratio=eff_vix_ratio,
        vix_5d_chg=vts.get("vix_5d_chg"),
    )

    # Skew flattening confirmation: prefer Tauric 25Δ skew (60D+ pct or inverted/flat <= 2.0 pts), fallback CBOE SKEW <= 40th pct
    if spy_skew_25d is not None or qqq_skew_25d is not None:
        skew_25d_flat = bool(
            (qqq_skew_25d_pct is not None and qqq_skew_25d_pct <= 35.0)
            or (spy_skew_25d_pct is not None and spy_skew_25d_pct <= 35.0)
            or (qqq_skew_25d is not None and qqq_skew_25d <= 2.0)
            or (spy_skew_25d is not None and spy_skew_25d <= 2.0)
        )
        sk_bits = []
        if spy_skew_25d is not None:
            sk_bits.append(f"`SPY` 25Δ {spy_skew_25d:+.1f}pts")
        if qqq_skew_25d is not None:
            sk_bits.append(f"`QQQ` 25Δ {qqq_skew_25d:+.1f}pts")
        skew_source_note = " / ".join(sk_bits)
    else:
        skew_25d_flat = bool(skew_pct_1y is not None and skew_pct_1y <= 40.0)
        skew_source_note = f"`SKEW` fallback {_fmt_pct_rank(skew_pct_1y)} 1Y" if skew_pct_1y is not None else "no 25Δ chain"

    spot_up_vol_up_active = bool(
        (spot_vol_spy["euphoria_active"] or spot_vol_qqq["euphoria_active"])
        and (eff_vix_ratio is None or eff_vix_ratio < 1.00)
    )
    vol_signals: dict[str, Any] = {
        "post_crush": post_crush,
        "spot_vol_spy": spot_vol_spy,
        "spot_vol_qqq": spot_vol_qqq,
        "spot_up_vol_up_active": spot_up_vol_up_active,
        "vol_div": vol_div,
        "spy_skew_25d": spy_skew_25d,
        "qqq_skew_25d": qqq_skew_25d,
        "spy_skew_25d_pct": spy_skew_25d_pct,
        "qqq_skew_25d_pct": qqq_skew_25d_pct,
        "spy_skew_25d_expiry": spy_opt.get("skew_25d_expiry") or "",
        "qqq_skew_25d_expiry": qqq_opt.get("skew_25d_expiry") or "",
        "skew_25d_flat": skew_25d_flat,
        "skew_source_note": skew_source_note,
    }

    hedge_expr = recommend_hedge_structure(
        vix=vix,
        vix_ratio=eff_vix_ratio,
        vvix=vvix,
        skew=skew,
        cor1m=disp["cor1m"],
        vrp=vrp,
        vrp_fwd=vrp_fwd,
        vrp_5d=vrp_5d,
        cor1m_pinch=disp["pinch"],
        post_crush_healing=post_crush["active"],
        vix_5d_chg=vts.get("vix_5d_chg"),
        spot_up_vol_up=spot_up_vol_up_active,
        skew_25d_flat=skew_25d_flat,
        skew_source_note=skew_source_note,
    )
    pm_score = build_pm_positioning_scorecard(
        {
            "vix_ratio": vix_ratio,
            "effective_vix_ratio": eff_vix_ratio,
            "vix9d_ratio": vix9d_ratio,
            "vix1d": vix1d,
            "vix_live": vts["vix_live"],
            "vix_live_is_newer": vts["vix_live_is_newer"],
            "cor1m": disp["cor1m"],
            "cor1m_pct": disp.get("cor1m_pct"),
            "cor1m_n": disp.get("cor1m_n", 0),
            "disp_spread": disp["disp_spread"],
            "vxn_spread": disp["vxn_spread"],
            "corr_pinch": disp["pinch"],
            "corr_spike": disp["corr_spike"],
            "skew": skew,
            "vvix": vvix,
            "vvix_pct_1y": vvix_pct_1y,
            "vvix_n": len(vvix_series),
            "equity_pc": options_stats.get("equity_pc"),
            "equity_pc_5d": options_stats.get("equity_pc_5d"),
            "spx_pc": options_stats.get("spx_pc"),
            "spx_pc_5d": options_stats.get("spx_pc_5d"),
            "vix_oi_cp": options_stats.get("vix_oi_cp"),
            "weighted_cta": weighted_cta,
            "cta_tsmom_weighted": weighted_tsmom,
            "eq_cta": composite_cta,
            "shock_down15_delta": down15_delta,
            "shock_up20_delta": up20_delta,
            "has_cliff": has_trigger_cliff,
            "has_fresh_breach": has_fresh_breach,
            "vol_ctrl_flow": vol_ctrl_flow,
            "vol_ctrl_alloc": vol_ctrl_alloc,
            "vol_ctrl_delta_5d": vc_details["delta_5d_pp"],
            "vol_ctrl_delta_21d": vc_details.get("delta_21d_pp"),
            "vol_ctrl_be": vc_details["breakeven_daily_pct"],
            "smh_sma200": smh_sma200,
            "mtum_sma200": mtum_sma200,
            "sphb_splv_1w": sphb_splv_1w,
            "sphb_splv_1m": sphb_splv_1m,
            "rsp_spy_1m": rsp_spy_1m,
            "es_cot_pct": es_pct,
            "rty_cot_pct": None if (rty_cot is None or rty_cot.get("stale")) else rty_cot["lev_52w_pct"],
            "vix_cot_pct": None if (vix_cot is None or vix_cot.get("stale")) else vix_cot["lev_52w_pct"],
            "jpy_lev_net": jpy_cot["lev_net"] if jpy_cot else None,
            "jpy_cot_pct": None if (jpy_cot is None or jpy_cot.get("stale")) else jpy_cot["lev_52w_pct"],
            "fxy_1w": fxy_1w,
            "iwm_sma200": iwm_sma200,
            "cot_stale": cot_stale,
            "spy_rel_vol": spy_rel_vol,
            "real_10y": cross_context.get("real_10y"),
            "orcl_cds": cross_context.get("orcl_cds"),
            "crwv_cds": cross_context.get("crwv_cds"),
            "move_spot": tauric_move["spot"] if tauric_move else None,
            "move_pct_60d": tauric_move.get("pct_60d") if tauric_move else None,
            "vxtlt": disp["vxtlt"],
            "vxtlt_pct": disp.get("vxtlt_pct"),
            "vxtlt_n": disp.get("vxtlt_n", 0),
            "ccc_oas_bp": tauric_credit["ccc_bp"] if tauric_credit else None,
            "rp_stress": rp["stress"],
        }
    )

    # 4-Tier Desk Banner Precedence resolution (never emit raw VIX/SKEW/COR1M bold pairs above Snapshot)
    alert_candidates: list[DeskAlert] = []
    if pm_score["forced_unwind"]:
        alert_candidates.append(
            DeskAlert(
                1,
                "forced_unwind",
                f"Forced-unwind guard (`{'; '.join(pm_score['forced_unwind_reasons'])}`) — cut gross, freeze net-new adds",
                "defensive",
            )
        )
    if vts["vix_live_spike"] and vts["vix_live"] is not None:
        alert_candidates.append(
            DeskAlert(
                1,
                "vix_live_spike",
                f"Live `VIX` spike (`{vts['vix_live']:.2f}` vs EOD `{_f(vix, '.2f')}`) — protective ratio `{_f(eff_vix_ratio, '.3f')}`",
                "defensive",
            )
        )
    if vol_div["regime"] == "BROAD SYSTEMIC STRESS":
        alert_candidates.append(
            DeskAlert(
                1,
                "broad_systemic_vol",
                "Broad systemic vol stress (`VIX` >= 80th pct + elevated cross-cap spreads)",
                "defensive",
            )
        )
    if vol_div["ovx_alert"]:
        alert_candidates.append(
            DeskAlert(
                2,
                "ovx_shock",
                f"Energy/macro vol shock (`OVX` `{_f(disp['ovx'], '.1f')}`, {_fmt_pct_rank(disp['ovx_pct'])} 1Y pct)",
                "defensive",
            )
        )
    if len(pm_score["rows"]) >= 9 and pm_score["rows"][8][2] <= -2:
        alert_candidates.append(
            DeskAlert(
                2,
                "macro_credit_veto",
                "Dual Rates + Credit veto active (Signal 9 `-2`) — gross caps enforced",
                "defensive",
            )
        )
    if post_crush["active"]:
        alert_candidates.append(DeskAlert(3, "post_crush_vrp", post_crush["note"], "constructive"))
    if spot_up_vol_up_active:
        suvu_bits: list[str] = []
        if spot_vol_qqq["euphoria_active"] and spot_vol_qqq["rate_pct"] is not None:
            q_p = f", {_fmt_pct_rank(spot_vol_qqq['pct_1y'])} 1Y" if spot_vol_qqq["pct_1y"] is not None else ""
            suvu_bits.append(f"`QQQ`/`VXN` `{spot_vol_qqq['rate_pct']:.0f}%`{q_p}")
        if spot_vol_spy["euphoria_active"] and spot_vol_spy["rate_pct"] is not None:
            s_p = f", {_fmt_pct_rank(spot_vol_spy['pct_1y'])} 1Y" if spot_vol_spy["pct_1y"] is not None else ""
            suvu_bits.append(f"`SPY`/`VIX` `{spot_vol_spy['rate_pct']:.0f}%`{s_p}")
        detail_s = " · ".join(suvu_bits) if suvu_bits else "acute session burst"
        alert_candidates.append(
            DeskAlert(
                3,
                "spot_up_vol_up",
                f"Spot-Up / Vol-Up call chase ({detail_s}; {skew_source_note}) — cheap downside index put spreads / collars",
                "neutral",
            )
        )
    if vol_div["regime"] == "IDIOSYNCRATIC TECH/SEMI STRESS":
        alert_candidates.append(
            DeskAlert(
                3,
                "idiosyncratic_tech_vol",
                f"Idiosyncratic Tech/Semi vol stress (`VXN−VIX` `{_f(disp['vxn_spread'], '+.1f')}`, {_fmt_pct_rank(disp['vxn_spread_pct'])} 1Y) — hedge tech beta rather than broad liquidation",
                "constructive",
            )
        )
    # Phase 3 Market Internals: RSP/QQQ rotation, RSP-SPY + Cyclicals-Defensives breadth, Kaufman ER, SMH/IGV containment
    rsp_ohlcv = tauric_ohlcv.get("RSP")
    smh_ohlcv = tauric_ohlcv.get("SMH")
    igv_ohlcv = tauric_ohlcv.get("IGV")
    mi_rsp_qqq = compute_relative_rotation(
        rsp_ohlcv.get("date_closes", []) if isinstance(rsp_ohlcv, dict) else [],
        qqq_ohlcv.get("date_closes", []) if isinstance(qqq_ohlcv, dict) else [],
    )
    rsp_qqq_1w = _pair_spread(rsp_row, qqq_row, "perf_1w")
    rsp_qqq_1m = _pair_spread(rsp_row, qqq_row, "perf_1m")

    def _row_to_sector_snap(r: dict[str, Any]) -> dict[str, Any]:
        m = r.get("metrics") or {}
        return {
            "ticker": r.get("ticker", ""),
            "label": r.get("label", ""),
            "group": r.get("group", "neutral"),
            "chg_1d": m.get("chg_1d"),
            "perf_1m": m.get("perf_1m"),
            "sma50": m.get("sma50"),
            "sma200": m.get("sma200"),
        }

    sec_snaps = [_row_to_sector_snap(r) for r in (sector_rows or [])]
    cyc_snaps = [s for s in sec_snaps if s["group"] == "cyclical"]
    def_snaps = [s for s in sec_snaps if s["group"] == "defensive"]
    spy_chg_1d = spy_row["metrics"].get("chg_1d") if spy_row else None
    rsp_chg_1d = rsp_row["metrics"].get("chg_1d") if rsp_row else None
    if spy_chg_1d is None and isinstance(spy_ohlcv, dict) and spy_ohlcv.get("log_rets"):
        spy_chg_1d = round(float(spy_ohlcv["log_rets"][-1][1]), 2)
    if rsp_chg_1d is None and isinstance(rsp_ohlcv, dict) and rsp_ohlcv.get("log_rets"):
        rsp_chg_1d = round(float(rsp_ohlcv["log_rets"][-1][1]), 2)

    mi_breadth = compute_rotational_breadth(
        index_chg_1d=spy_chg_1d,
        eq_weight_chg_1d=rsp_chg_1d,
        cyclical_snapshots=cyc_snaps,
        defensive_snapshots=def_snaps,
        all_sector_snapshots=sec_snaps,
    )
    mi_kaufman = compute_kaufman_efficiency_and_calm(
        spy_ohlcv.get("date_closes", []) if isinstance(spy_ohlcv, dict) else [],
    )
    factor_series_map: dict[str, list[tuple[str, float]]] = {}
    if isinstance(smh_ohlcv, dict) and smh_ohlcv.get("date_closes"):
        factor_series_map["SMH"] = smh_ohlcv["date_closes"]
    if isinstance(igv_ohlcv, dict) and igv_ohlcv.get("date_closes"):
        factor_series_map["IGV"] = igv_ohlcv["date_closes"]
    mi_containment = compute_factor_shock_containment(
        spy_ohlcv.get("date_closes", []) if isinstance(spy_ohlcv, dict) else [],
        factor_series_map,
    )
    igv_1m = igv_row["metrics"].get("perf_1m") if igv_row else None
    igv_sma200 = igv_row["metrics"].get("sma200") if igv_row else None
    market_internals: dict[str, Any] = {
        "rsp_qqq": mi_rsp_qqq,
        "rsp_qqq_1w": rsp_qqq_1w,
        "rsp_qqq_1m": rsp_qqq_1m,
        "breadth": mi_breadth,
        "kaufman": mi_kaufman,
        "containment": mi_containment,
        "igv_1m": igv_1m,
        "igv_sma200": igv_sma200,
    }

    if mi_breadth["state"] == "ROTATIONAL / NON-SYSTEMIC":
        alert_candidates.append(
            DeskAlert(
                4,
                "rotational_resilience",
                f"Down-day rotational resilience (`RSP−SPY` `{_f(mi_breadth['rsp_spy_1d'], '+.2f', '%')}`, Cyclicals−Defensives `{_f(mi_breadth['cyc_def_1d'], '+.2f', '%')}`)",
                "constructive",
            )
        )
    elif mi_breadth["state"] in ("DEFENSIVE FLIGHT-TO-SAFETY", "CORRELATED LIQUIDATION"):
        alert_candidates.append(
            DeskAlert(
                4,
                "defensive_flight",
                f"`{mi_breadth['state']}` (`RSP−SPY` `{_f(mi_breadth['rsp_spy_1d'], '+.2f', '%')}`, Cyclicals−Defensives `{_f(mi_breadth['cyc_def_1d'], '+.2f', '%')}`)",
                "defensive",
            )
        )
    if mi_rsp_qqq["state"] == "TECH/AI ROTATIONAL WASHOUT":
        alert_candidates.append(
            DeskAlert(
                4,
                "tech_rotational_washout",
                f"`RSP/QQQ` stretched (`RSI {_f(mi_rsp_qqq['rsi_14'], '.1f')}`, `200D {_f(mi_rsp_qqq['ma200_dist_pct'], '+.1f', '%')}`) — Tech/AI rotational washout watch",
                "constructive",
            )
        )
    if mi_kaufman["state"] == "PINNED / LOW-EFFICIENCY CHOP":
        alert_candidates.append(
            DeskAlert(
                4,
                "low_er_chop",
                f"Low Kaufman efficiency (`SPY` ER21 `{_f(mi_kaufman['er_21d'], '.2f')}`, {_fmt_pct_rank(mi_kaufman['er_21d_pct_1y'])} 1Y) — whipsaw chop tape",
                "neutral",
            )
        )
    for idx, flag_txt in enumerate(pm_score.get("execution_flags") or []):
        alert_candidates.append(DeskAlert(4, f"exec_{idx}", flag_txt, "neutral"))
    desk_alerts = resolve_desk_banner_precedence(alert_candidates)

    resolved_states = _build_positioning_feed_states(
        vix_series,
        options_stats,
        cta_rows,
        factor_rows,
        cot_rows,
        tauric_move,
        tauric_credit,
        tauric_vts,
        explicit=feed_states,
        cboe_loaded=cboe_loaded,
        cboe_expected=cboe_expected,
        cboe_lagged=vts["lagged_series"],
        cross_context=cross_context,
        tauric_ohlcv=tauric_ohlcv,
        tauric_options=tauric_options,
        sector_rows=sector_rows,
        igv_row=igv_row,
    )

    mkt_date_iso = us_market_date(now_utc).isoformat()
    cand_dates: list[str] = []
    for raw_d in (
        vts.get("vix_date") or "",
        (vts.get("vix_live_date") or "") if vts.get("vix_live_is_newer") else "",
        (spy_ohlcv.get("as_of") or "") if spy_ohlcv else "",
    ):
        ds = str(raw_d).strip()[:10]
        if len(ds) == 10 and ds <= mkt_date_iso:
            try:
                dt.date.fromisoformat(ds)
                cand_dates.append(ds)
            except ValueError:
                pass
    session_date = max(cand_dates) if cand_dates else mkt_date_iso

    hysteresis_note = replay_hysteresis_note(
        prior_history_rows,
        session_date=session_date,
        current_directive=pm_score["call"],
        current_score=float(pm_score["total"]),
        rank_fn=_positioning_directive_rank,
        policy=_POSITIONING_HYSTERESIS_POLICY,
        fast_derisk=bool(pm_score["forced_unwind"] or pm_score["data_unavailable"]),
        suppress_freeze_suffix=bool(pm_score["forced_unwind"]),
        unavailable=bool(pm_score["data_unavailable"]),
    )

    # Prior 5-session (~5..10 calendar days) pillar subtotals for MECE 5D pillar deltas
    prior_pillar_scores: dict[str, int] = {}
    if prior_history_rows and session_date:
        try:
            ref_d = dt.date.fromisoformat(session_date[:10])
        except ValueError:
            ref_d = None
        if ref_d is not None:
            for pid, _, csv_col, _, _, _ in PILLAR_SPECS:
                cands: list[tuple[int, int]] = []
                for row in prior_history_rows:
                    if not isinstance(row, dict):
                        continue
                    r_d = str(row.get("date") or "").strip()[:10]
                    r_v = _parse_float(row.get(csv_col))
                    if not r_d or r_v is None:
                        continue
                    try:
                        delta_d = (ref_d - dt.date.fromisoformat(r_d)).days
                    except ValueError:
                        continue
                    if 5 <= delta_d <= 10:
                        cands.append((abs(delta_d - 7), int(round(r_v))))
                if cands:
                    cands.sort(key=lambda pair: pair[0])
                    prior_pillar_scores[pid] = cands[0][1]

    pillar_breakdown = decompose_scorecard_pillars(
        pm_score["rows"],
        vol_cluster_adj=int(pm_score.get("vol_cluster_adj", 0)),
        prior_pillar_scores=prior_pillar_scores,
    )
    cal_flags = compute_mechanical_calendar(us_market_date(now_utc))
    in_buyback_blackout = any(title == "Buyback Blackout Window" for title, _ in cal_flags)
    macro_veto_sc = int(pm_score["rows"][8][2]) if len(pm_score["rows"]) >= 9 else 0
    healing_checklist = build_healing_checklist(
        regime=regime,
        pm_total=int(pm_score["total"]),
        forced_unwind=bool(pm_score["forced_unwind"]),
        eff_vix_ratio=eff_vix_ratio,
        vix_live_spike=bool(vts.get("vix_live_spike")),
        vvix=vvix,
        vvix_pct_1y=vvix_pct_1y,
        post_crush_healing=bool(post_crush.get("active")),
        vol_ctrl_flow=vol_ctrl_flow,
        vol_ctrl_delta_21d=vc_details.get("delta_21d_pp"),
        primary_cta=weighted_tsmom if weighted_tsmom is not None else weighted_cta,
        has_cliff=has_trigger_cliff,
        has_fresh_breach=has_fresh_breach,
        tsmom_5d_chg=tsmom_5d_chg,
        factor_stress=factor_stress,
        sphb_splv_1w=sphb_splv_1w,
        in_buyback_blackout=in_buyback_blackout,
        macro_veto_score=macro_veto_sc,
        ovx_alert=bool(vol_div.get("ovx_alert")),
    )

    report_ctx = PositioningReportContext(
        now_hkt=now_hkt, session_date=session_date, regime=regime, stance=stance,
        pm_score=pm_score, hedge_expr=hedge_expr, vts=vts, vix=vix, vix_date=vix_date,
        vix_5d=vix_5d, vix_pct_1y=vix_pct_1y, vix1d=vix1d, vix9d=vix9d, vix3m=vix3m,
        vix6m=vix6m, vix1y=vix1y, vix_ratio=vix_ratio, eff_vix_ratio=eff_vix_ratio,
        vix9d_ratio=vix9d_ratio, v3_v6_ratio=v3_v6_ratio, term_label=term_label,
        disp=disp, vvix=vvix, vvix_pct_1y=vvix_pct_1y, skew=skew, skew_pct_1y=skew_pct_1y,
        options_stats=options_stats, tauric_options=tauric_options,
        vc_details=vc_details, vol_ctrl_alloc=vol_ctrl_alloc,
        vol_ctrl_flow=vol_ctrl_flow, vol_ctrl_flow_note=vol_ctrl_flow_note,
        spy_rv1w=spy_rv1w, spy_rv1m=spy_rv1m, spy_rv1m_pk=spy_rv1m_pk, vrp=vrp,
        composite_cta=composite_cta, weighted_cta=weighted_cta,
        cliff_items=cliff_items, reclaim_items=reclaim_items,
        spy_ohlcv=spy_ohlcv, tauric_ohlcv=tauric_ohlcv, rp=rp,
        factor_rows=factor_rows, spy_row=spy_row, qqq_row=qqq_row, ief_row=ief_row,
        smh_row=smh_row, mtum_row=mtum_row, smh_sma200=smh_sma200, mtum_sma200=mtum_sma200,
        sphb_splv_1w=sphb_splv_1w, sphb_splv_1m=sphb_splv_1m,
        iwf_iwd_1w=iwf_iwd_1w, iwf_iwd_1m=iwf_iwd_1m, factor_stress=factor_stress,
        cot_rows=cot_rows, es_cot=es_cot, nq_cot=nq_cot, vix_cot=vix_cot, jpy_cot=jpy_cot,
        cross_context=cross_context, tauric_move=tauric_move, tauric_credit=tauric_credit,
        tauric_vts=tauric_vts, chart_url=chart_url, hysteresis_note=hysteresis_note,
        weighted_tsmom=weighted_tsmom, vrp_fwd=vrp_fwd, vrp_5d=vrp_5d,
        vol_signals=vol_signals, desk_alerts=desk_alerts,
        pillar_breakdown=pillar_breakdown, healing_checklist=healing_checklist,
        market_internals=market_internals, sector_rows=list(sector_rows or []),
    )

    md = render_positioning_markdown(
        report_ctx,
        _make_render_deps(),
        cta_rows=cta_rows,
        shock_rows=shock_rows,
        now_utc=now_utc,
        spy_rel_vol=spy_rel_vol,
        resolved_states=resolved_states,
    )
    hist_row = _build_positioning_history_row(report_ctx)
    return md, hist_row


@dataclass(frozen=True)
class PositioningConfig:
    """Runtime configuration for one Systematic Flows & Positioning monitor run."""

    output_path: str | None = None
    history_path: str = ""
    chart_path: str = ""
    chart_url: str = ""
    fedwatch_csv_path: str = "data/fedwatch-history.csv"
    ai_credit_csv_path: str = "data/ai-credit-history.csv"
    tauric_api_key: str = ""


def config_from_env(
    *,
    output_path: str | None = None,
    history_path: str = "",
    chart_path: str = "",
    chart_url: str = "",
    fedwatch_csv_path: str = "data/fedwatch-history.csv",
    ai_credit_csv_path: str = "data/ai-credit-history.csv",
    tauric_api_key: str | None = None,
) -> PositioningConfig:
    """Build PositioningConfig from CLI flags and runtime environment variables."""
    t_key = (
        tauric_api_key.strip()
        if tauric_api_key is not None
        else os.getenv("TAURIC_API_KEY", TAURIC_API_KEY).strip()
    )
    return PositioningConfig(
        output_path=output_path,
        history_path=history_path,
        chart_path=chart_path,
        chart_url=chart_url,
        fedwatch_csv_path=fedwatch_csv_path,
        ai_credit_csv_path=ai_credit_csv_path,
        tauric_api_key=t_key,
    )


def _collect_positioning_feeds(
    cfg: PositioningConfig,
    market_date: dt.date,
    all_tickers: list[str],
    feed_states: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Fetch CBOE, Finviz, CFTC COT, and Tauric positioning feeds concurrently."""

    def _fetch_cboe_group() -> tuple[dict[str, list[tuple[str, float]]], dict[str, Any]]:
        cboe_res: dict[str, list[tuple[str, float]]] = run_parallel(
            {
                key: (lambda u=url, c=col: fetch_cboe_series(u, c, tail=260))
                for key, (url, col) in CBOE_URLS.items()
            },
            max_workers=6,
        )
        vix_s = cboe_res["VIX"]
        opt_stats = fetch_cboe_options_stats([d for d, _ in vix_s], lookback=5) if vix_s else {}
        return cboe_res, opt_stats

    def _fetch_tauric_group() -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
        return collect_feeds_parallel(
            {
                "tauric_ohlcv": lambda fs: fetch_tauric_etf_history(cfg.tauric_api_key, feed_states=fs),
                "tauric_options": lambda fs: fetch_tauric_options_positioning(cfg.tauric_api_key, feed_states=fs),
                "tauric_move": lambda fs: fetch_tauric_move(cfg.tauric_api_key, feed_states=fs),
                "tauric_credit": lambda fs: fetch_tauric_credit_spreads(cfg.tauric_api_key, feed_states=fs),
                "tauric_vts": lambda fs: fetch_tauric_vts(cfg.tauric_api_key, feed_states=fs),
            },
            max_workers=4,
        )

    fetched = run_parallel(
        {
            "cboe_group": _fetch_cboe_group,
            "finviz": lambda: fetch_finviz_etf_batch(all_tickers),
            "cot": lambda: fetch_cftc_cot(ref_date=market_date),
            "tauric_group": _fetch_tauric_group,
        },
        max_workers=4,
    )
    tauric_res, tauric_fs = fetched["tauric_group"]
    feed_states.update(tauric_fs)
    return {
        "cboe_group": fetched["cboe_group"],
        "finviz": fetched["finviz"],
        "cot": fetched["cot"],
        "tauric_res": tauric_res,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Daily Systematic Flows & Institutional Positioning Monitor")
    parser.add_argument("--output", "-o", help="Write Markdown report to file")
    parser.add_argument("--history", default="", help="Optional CSV history path (e.g. data/positioning-history.csv)")
    parser.add_argument("--chart", default="", help="Optional SVG chart output path (e.g. data/positioning-trend.svg)")
    parser.add_argument("--chart-url", default="", help="Public SVG URL to embed in Markdown")
    parser.add_argument("--fedwatch-csv", default="data/fedwatch-history.csv", help="Optional FedWatch history CSV for real-rate cross-link")
    parser.add_argument("--ai-credit-csv", default="data/ai-credit-history.csv", help="Optional AI Credit history CSV for CDS cross-link")
    args = parser.parse_args()

    cfg = config_from_env(
        output_path=args.output,
        history_path=args.history,
        chart_path=args.chart,
        chart_url=args.chart_url,
        fedwatch_csv_path=args.fedwatch_csv,
        ai_credit_csv_path=args.ai_credit_csv,
    )
    now_utc = dt.datetime.now(dt.timezone.utc)
    market_date = us_market_date(now_utc)
    feed_states: dict[str, dict[str, Any]] = {}
    all_tickers = (
        [sym for sym, _ in CTA_BENCHMARKS]
        + [sym for sym, _, _ in FACTOR_BENCHMARKS]
        + [sym for sym, _, _ in SECTOR_ETFS]
        + [sym for sym, _, _ in INTERNALS_THEME_ETFS]
    )

    collected = _collect_positioning_feeds(cfg, market_date, all_tickers, feed_states)
    cboe, options_stats = collected["cboe_group"]
    cboe_loaded = sum(1 for v in cboe.values() if v)
    vix_series = cboe["VIX"]
    etf_data = collected["finviz"]
    cot_rows = collected["cot"]
    tauric_res = collected["tauric_res"]
    tauric_ohlcv, tauric_raw_bars = tauric_res["tauric_ohlcv"]
    tauric_options = tauric_res["tauric_options"]
    tauric_move = tauric_res["tauric_move"]
    tauric_credit = tauric_res["tauric_credit"]
    tauric_vts = tauric_res["tauric_vts"]

    # Resilient fallback: if Finviz drops a core ticker covered by Tauric OHLCV, hydrate it cleanly from OHLCV
    for sym, bars in tauric_raw_bars.items():
        if sym not in etf_data and bars:
            fallback_pos = etf_pos_from_ohlcv(bars)
            if fallback_pos:
                etf_data[sym] = fallback_pos

    cta_rows: list[dict[str, Any]] = []
    for sym, label in CTA_BENCHMARKS:
        pos = etf_data.get(sym)
        if pos:
            cta_rows.append({"ticker": sym, "label": label, "pos": pos, "metrics": compute_cta_metrics(pos)})

    factor_rows: list[dict[str, Any]] = []
    for sym, label, role in FACTOR_BENCHMARKS:
        pos = etf_data.get(sym)
        if pos:
            factor_rows.append({"ticker": sym, "label": label, "role": role, "pos": pos, "metrics": compute_cta_metrics(pos)})

    sector_rows: list[dict[str, Any]] = []
    for sym, label, group in SECTOR_ETFS:
        pos = etf_data.get(sym)
        if pos:
            sector_rows.append({"ticker": sym, "label": label, "group": group, "pos": pos, "metrics": compute_cta_metrics(pos)})

    igv_row: dict[str, Any] | None = None
    for sym, label, role in INTERNALS_THEME_ETFS:
        pos = etf_data.get(sym)
        if pos and sym == "IGV":
            igv_row = {"ticker": sym, "label": label, "role": role, "pos": pos, "metrics": compute_cta_metrics(pos)}

    cross_context = read_cross_monitor_context(
        Path(cfg.fedwatch_csv_path) if cfg.fedwatch_csv_path else None,
        Path(cfg.ai_credit_csv_path) if cfg.ai_credit_csv_path else None,
        ref_date=market_date,
    )

    if cfg.chart_path:
        render_vix_term_svg(
            vix_series,
            cboe["VIX3M"],
            Path(cfg.chart_path),
            vix9d_series=cboe["VIX9D"],
            cor1m_series=cboe["COR1M"],
            dspx_series=cboe["DSPX"],
        )

    prior_history_rows: list[dict[str, str]] = []
    if cfg.history_path and Path(cfg.history_path).exists():
        prior_by_date = load_csv_by_date(Path(cfg.history_path), "date")
        prior_history_rows = [prior_by_date[d] for d in sorted(prior_by_date.keys())]

    md, hist_row = build_markdown(
        vix_series=vix_series,
        vix3m_series=cboe["VIX3M"],
        vix1d_series=cboe["VIX1D"],
        vix9d_series=cboe["VIX9D"],
        vix6m_series=cboe["VIX6M"],
        vix1y_series=cboe["VIX1Y"],
        vvix_series=cboe["VVIX"],
        skew_series=cboe["SKEW"],
        cor1m_series=cboe["COR1M"],
        cor3m_series=cboe["COR3M"],
        cor6m_series=cboe["COR6M"],
        cor1y_series=cboe["COR1Y"],
        dspx_series=cboe["DSPX"],
        vixeq_series=cboe["VIXEQ"],
        vxn_series=cboe["VXN"],
        rvx_series=cboe["RVX"],
        vxtlt_series=cboe["VXTLT"],
        gvz_series=cboe["GVZ"],
        ovx_series=cboe["OVX"],
        options_stats=options_stats,
        cta_rows=cta_rows,
        factor_rows=factor_rows,
        cot_rows=cot_rows,
        cross_context=cross_context,
        now_utc=now_utc,
        chart_url=cfg.chart_url,
        tauric_move=tauric_move,
        tauric_credit=tauric_credit,
        tauric_vts=tauric_vts,
        tauric_ohlcv=tauric_ohlcv,
        tauric_options=tauric_options,
        feed_states=feed_states,
        cboe_loaded=cboe_loaded,
        cboe_expected=len(CBOE_URLS),
        prior_history_rows=prior_history_rows,
        sector_rows=sector_rows,
        igv_row=igv_row,
    )

    if cfg.history_path:
        update_history_csv(Path(cfg.history_path), hist_row)

    emit_report_output(md, cfg.output_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
