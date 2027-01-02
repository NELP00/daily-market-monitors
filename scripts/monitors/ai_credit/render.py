"""Presentation renderers (SVG dual-axis charts & Markdown report sections) for AI Credit Monitor.

Extracted from ``scripts/monitors/monitor_ai_credit.py`` for Single Responsibility (SRP) and
Dependency Inversion (DIP): all domain math, constants, and ``build_coverage_boundary`` are
injected via ``AiCreditRenderDeps`` so this module has zero circular imports back into the
monitor script.
"""

from __future__ import annotations

import datetime as dt
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from scripts.common.core_analysis.parsing import parse_float
from scripts.common.core_analysis.thresholds import (
    CRWV_CDS_ELEVATED_BP,
    HYPERSCALER_BOND_CONTAGION_BP,
    ORCL_CDS_ACUTE_BP,
    ORCL_CDS_ELEVATED_BP,
)
from scripts.common.io.svg import render_svg_document, svg_escape
from scripts.common.transport.feed_state import render_feed_provenance_markdown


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


def _bond_flags_str(entry: Dict[str, Any]) -> str:
    tags: List[str] = []
    if entry.get("stale_bond"):
        age = entry.get("print_age_days")
        tags.append(f"[STALE {age}d]" if age is not None else "[STALE]")
    if entry.get("short_tenor_flag"):
        tags.append("[ROLL <1.5Y]")
    return (" " + " ".join(tags)) if tags else ""


@dataclass(frozen=True)
class AiCreditRenderDeps:
    """Injected domain functions and metadata constants keeping rendering acyclic."""

    implied_5y_default_prob: Callable[..., float]
    convertible_straight_bond_floor: Callable[..., Optional[float]]
    bond_effective_spread: Callable[[Optional[Dict[str, Any]]], Optional[float]]
    lookup_cds_for_date_strict: Callable[..., Tuple[Optional[float], Optional[str], Optional[int]]]
    evaluate_credit_equity_divergence: Callable[..., str]
    compute_cds_series_metrics: Callable[..., Dict[str, Any]]
    build_coverage_boundary: Callable[..., List[str]]
    benchmark_bonds_10y: Mapping[str, Mapping[str, str]]
    credit_equity_stocks: Sequence[Tuple[str, str, str]]
    credit_market_etfs: Sequence[Tuple[str, str, str]]
    cross_context_max_age_days: int
    tauric_credit_thesis_tickers: Sequence[str]
    feed_provenance_order: Sequence[str]
    gloom_urls: Mapping[str, str]


@dataclass(frozen=True)
class AiCreditReportContext:
    """Immutable shared context for AI Credit executive scorecard and upstream/tail renderers."""

    now_hkt: dt.datetime
    now_utc: dt.datetime
    regime: str
    regime_note: str
    excess_orcl_ford: Optional[float]
    crwv_orcl_prem: Optional[float]
    obdc_arcc_spread: Optional[float]
    f_bp: Optional[float]
    o_bp: Optional[float]
    c_bp: Optional[float]
    scorecard: Dict[str, Any]
    hyp5_bp: Optional[float]
    gev_5y_bp: Optional[float]
    power_ipp_avg_bp: Optional[float]
    dc_reit_avg_bp: Optional[float]
    o_latest: Dict[str, Any]
    c_latest: Dict[str, Any]
    f_latest: Dict[str, Any]
    o_met: Dict[str, Any]
    c_met: Dict[str, Any]
    f_met: Dict[str, Any]
    disc_rate: float
    uctx: Dict[str, Any]
    fw_snap: Dict[str, Any]
    rates_vol: Optional[Dict[str, Any]]
    bond_data: Optional[Dict[str, Any]]
    cds_by_tkr: Dict[str, Dict[str, Any]]
    crwv_5y_eff: Optional[float]
    orcl_5y_eff: Optional[float]
    orcl_10y_eff: Optional[float]
    orcl_5s10s: Optional[float]
    tauric_credit: Optional[Dict[str, Any]]
    tauric_theses: Dict[str, Dict[str, Any]]
    news: List[Dict[str, str]]
    resolved_states: Dict[str, Dict[str, Any]]
    sec_filings: Optional[List[Dict[str, Any]]]
    xbrl_fundamentals: Optional[Dict[str, Dict[str, Any]]]
    bonds_eco: Dict[str, Any]
    hysteresis_note: str = ""
    sw_credit_spillover: Optional[Dict[str, Any]] = None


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

    def build_path(key: str, y_fn: Callable[[float], float]) -> str:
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
                (ORCL_CDS_ELEVATED_BP, "ORCL 300bp Elevated", "#f59e0b"),
                (ORCL_CDS_ACUTE_BP, "ORCL 400bp Stress", "#ef4444"),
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


def _render_aic_scorecard_and_barometers(ctx: AiCreditReportContext, deps: AiCreditRenderDeps) -> List[str]:
    now_hkt, regime, regime_note = ctx.now_hkt, ctx.regime, ctx.regime_note
    excess_orcl_ford, crwv_orcl_prem, obdc_arcc_spread = ctx.excess_orcl_ford, ctx.crwv_orcl_prem, ctx.obdc_arcc_spread
    f_bp, o_bp, c_bp, scorecard = ctx.f_bp, ctx.o_bp, ctx.c_bp, ctx.scorecard
    hyp5_bp, gev_5y_bp, power_ipp_avg_bp, dc_reit_avg_bp = (
        ctx.hyp5_bp, ctx.gev_5y_bp, ctx.power_ipp_avg_bp, ctx.dc_reit_avg_bp
    )
    o_latest, c_latest, f_latest = ctx.o_latest, ctx.c_latest, ctx.f_latest
    o_met, c_met, f_met = ctx.o_met, ctx.c_met, ctx.f_met
    disc_rate, hysteresis_note = ctx.disc_rate, ctx.hysteresis_note
    implied_5y_default_prob = deps.implied_5y_default_prob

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
    t1_status = "STRESSED" if (hyp5_bp is not None and hyp5_bp >= HYPERSCALER_BOND_CONTAGION_BP) else ("WATCH" if (hyp5_bp is not None and hyp5_bp >= 70.0) else "CONTAINED")
    t2_status = "WATCH" if ((power_ipp_avg_bp is not None and power_ipp_avg_bp >= 175.0) or (dc_reit_avg_bp is not None and dc_reit_avg_bp >= 165.0)) else "CONTAINED"
    t3_status = "ACUTE" if regime == "ACUTE STRESS" else ("ELEVATED" if (o_bp is not None and o_bp >= ORCL_CDS_ELEVATED_BP) or (c_bp is not None and c_bp >= CRWV_CDS_ELEVATED_BP) or (obdc_arcc_spread is not None and obdc_arcc_spread >= 50.0) else "NORMALIZING")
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
    deps: AiCreditRenderDeps,
) -> List[str]:
    bond_effective_spread = deps.bond_effective_spread
    lookup_cds_for_date_strict = deps.lookup_cds_for_date_strict
    convertible_straight_bond_floor = deps.convertible_straight_bond_floor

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
            cds_val, _cds_dt, cds_lag = lookup_cds_for_date_strict(series_map, tkr, b5_dt, max_lag_days=2)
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
            f"`{t}` {deps.benchmark_bonds_10y[t]['label']}" for t in ("ORCL", "META", "AMZN", "GOOG", "MSFT")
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
    deps: AiCreditRenderDeps,
    sw_credit_spillover: Optional[Dict[str, Any]] = None,
) -> List[str]:
    bond_effective_spread = deps.bond_effective_spread
    evaluate_credit_equity_divergence = deps.evaluate_credit_equity_divergence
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
        for tk, name, role in deps.credit_equity_stocks:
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
                if eq_1m is not None and eq_1m >= 15.0 and (c_bp is not None and c_bp >= CRWV_CDS_ELEVATED_BP):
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
        for tk, name, role in deps.credit_market_etfs:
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
        sw_sp = sw_credit_spillover or {}
        if sw_sp.get("available"):
            sp_bits: List[str] = []
            if sw_sp.get("igv_1m") is not None:
                sp_bits.append(f"`IGV` 1M **{sw_sp['igv_1m']:+.1f}%**")
            if sw_sp.get("bizd_1m") is not None:
                sp_bits.append(f"`BIZD` 1M **{sw_sp['bizd_1m']:+.1f}%**")
            if sw_sp.get("owl_1m") is not None:
                sp_bits.append(f"`OWL` 1M **{sw_sp['owl_1m']:+.1f}%**")
            if sw_sp.get("obdc_1m") is not None:
                sp_bits.append(f"`OBDC` 1M **{sw_sp['obdc_1m']:+.1f}%**")
            icon = "⚠️ " if sw_sp.get("spillover_active") else ""
            tape_str = f" ({' · '.join(sp_bits)})" if sp_bits else ""
            lines.append(
                f"> {icon}**Software → Private-Credit Spillover Watch:** **`{sw_sp['state']}`**{tape_str} — {sw_sp['note']}"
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
    deps: AiCreditRenderDeps,
) -> List[str]:
    compute_cds_series_metrics = deps.compute_cds_series_metrics
    implied_5y_default_prob = deps.implied_5y_default_prob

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


def _render_aic_upstream_and_tail(ctx: AiCreditReportContext, deps: AiCreditRenderDeps) -> List[str]:
    now_utc, uctx, fw_snap, rates_vol = ctx.now_utc, ctx.uctx, ctx.fw_snap, ctx.rates_vol
    bond_data, cds_by_tkr = ctx.bond_data, ctx.cds_by_tkr
    o_bp, c_bp = ctx.o_bp, ctx.c_bp
    crwv_5y_eff, orcl_5y_eff, orcl_10y_eff, orcl_5s10s = (
        ctx.crwv_5y_eff, ctx.orcl_5y_eff, ctx.orcl_10y_eff, ctx.orcl_5s10s
    )
    excess_orcl_ford, power_ipp_avg_bp, dc_reit_avg_bp, obdc_arcc_spread = (
        ctx.excess_orcl_ford, ctx.power_ipp_avg_bp, ctx.dc_reit_avg_bp, ctx.obdc_arcc_spread
    )
    tauric_credit, tauric_theses, news, resolved_states = (
        ctx.tauric_credit, ctx.tauric_theses, ctx.news, ctx.resolved_states
    )
    sec_filings, xbrl_fundamentals, bonds_eco = ctx.sec_filings, ctx.xbrl_fundamentals, ctx.bonds_eco
    max_age = deps.cross_context_max_age_days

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
                f"- **Rates Funding Backdrop (`fedwatch-history.csv`):** _Stale (>{max_age}d, last {fw_meta.get('date', '?')}) — excluded from active score_"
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
            if fw_snap.get("recession_prob_pct") is not None:
                r_bits.append(f"Recession Odds **{fw_snap['recession_prob_pct']:.1f}%**")
            if fw_snap.get("nfp_implied_k") is not None:
                r_bits.append(f"NFP **{fw_snap['nfp_implied_k']:+.0f}k**")
            if fw_snap.get("real_rate_squeeze"):
                r_bits.append("⚠️ **REAL-RATE REFI SQUEEZE**")
            lines.append(f"- **All-In Funding Rate Decomposition ({fw_snap.get('date', 'latest')}):** " + " · ".join(r_bits))
        elif rates_vol and rates_vol.get("move") is not None:
            mv_d = f" ({rates_vol['chg_1w']:+.2f} 1W)" if rates_vol.get("chg_1w") is not None else ""
            lines.append(f"- **Rates Volatility (`MOVE`, {rates_vol.get('date', 'latest')}):** **{rates_vol['move']:.2f}**{mv_d}")

        if gpu_meta.get("stale"):
            lines.append(
                f"- **GPU Collateral Clearing (`gpu-rent-history.csv`):** _Stale (>{max_age}d, last {gpu_meta.get('date', '?')}) — excluded from active score_"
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
    active_theses = [(t, tauric_theses[t]) for t in deps.tauric_credit_thesis_tickers if tauric_theses.get(t)]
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
            preferred_order=tuple(deps.feed_provenance_order),
            heading="### Feed Provenance & Health",
        )
        .rstrip("\n")
        .splitlines()
    )
    lines += [""]
    lines += deps.build_coverage_boundary(
        tauric_oas_active=bool(tauric_credit and tauric_credit.get("tiers_bp")),
        tauric_thesis_active=bool(active_theses),
        sec_debt_active=bool(sec_filings is not None and resolved_states.get("sec_edgar_debt", {}).get("status") != "unavailable"),
        xbrl_active=bool(xbrl_fundamentals),
        ecosystem_bonds_active=bool(bonds_eco and any(b.get("latest") for b in bonds_eco.values())),
    )
    lines += [
        "",
        "---",
        f"_Generated at {now_utc.strftime('%Y-%m-%d %H:%M UTC')} · Sources: [Gloom Data]({deps.gloom_urls['ORCL']}) (5Y CDS: ORCL, CRWV, F, META, GOOG, AMZN, MSFT, SFTBY, NVDA, AVGO), [FINRA TRACE](https://www.finra.org/finra-data/fixed-income/corp-and-agency) (2Y/3.5Y/5Y/10Y, Conv, Power IPP, DC REIT & BDC cash bonds), [U.S. Treasury](https://home.treasury.gov/resource-center/data-chart-center/interest-rates/TextView?type=daily_treasury_yield_curve) (par yield curve), Finviz (Credit-Equity & Short-Float/SPV/Power tape), [SEC EDGAR](https://www.sec.gov/edgar) (T+0 debt/shelf filings & audited XBRL balance sheets), Local FedWatch/GPU CSVs, Tauric API (optional corporate OAS ladder/history, MOVE & issuer theses), Google News RSS._",
    ]
    return lines


def render_ai_credit_markdown(
    ctx: AiCreditReportContext,
    deps: AiCreditRenderDeps,
    *,
    series_map: Dict[str, Dict[str, Any]],
    hyp_basis: Optional[float],
    hyp_basis_n: int,
    max_basis_lag: int,
    hist_by_col: Dict[str, Dict[str, float]],
    chart_url: str,
    market_proxies: Dict[str, Dict[str, str]],
    crwv_bond_px: Optional[float],
    obdc_5y_bp: Optional[float],
    peers: List[Dict[str, Any]],
    peer_by_tkr: Dict[str, Dict[str, Any]],
    ref_date: dt.date,
) -> str:
    """Assemble the complete AI Credit Stress Markdown briefing from pre-computed analytics."""
    lines: List[str] = []
    lines.extend(_render_aic_scorecard_and_barometers(ctx, deps))
    lines.extend(
        _render_aic_trace_bonds(
            bond_data=ctx.bond_data,
            series_map=series_map,
            hyp_basis=hyp_basis,
            hyp_basis_n=hyp_basis_n,
            max_basis_lag=max_basis_lag,
            xbrl_fundamentals=ctx.xbrl_fundamentals,
            bonds_eco=ctx.bonds_eco,
            power_ipp_avg_bp=ctx.power_ipp_avg_bp,
            dc_reit_avg_bp=ctx.dc_reit_avg_bp,
            obdc_arcc_spread=ctx.obdc_arcc_spread,
            deps=deps,
        )
    )
    lines.extend(
        _render_aic_oas_and_chart(
            tauric_credit=ctx.tauric_credit,
            hist_by_col=hist_by_col,
            o_bp=ctx.o_bp,
            c_bp=ctx.c_bp,
            orcl_5y_eff=ctx.orcl_5y_eff,
            crwv_5y_eff=ctx.crwv_5y_eff,
            o_met=ctx.o_met,
            c_met=ctx.c_met,
            hyp5_bp=ctx.hyp5_bp,
            chart_url=chart_url,
        )
    )
    lines.extend(
        _render_aic_equity_xbrl_sec(
            market_proxies=market_proxies,
            o_bp=ctx.o_bp,
            c_bp=ctx.c_bp,
            crwv_bond_px=crwv_bond_px,
            o_met=ctx.o_met,
            c_met=ctx.c_met,
            obdc_5y_bp=obdc_5y_bp,
            obdc_arcc_spread=ctx.obdc_arcc_spread,
            bonds_eco=ctx.bonds_eco,
            xbrl_fundamentals=ctx.xbrl_fundamentals,
            sec_filings=ctx.sec_filings,
            deps=deps,
            sw_credit_spillover=ctx.sw_credit_spillover,
        )
    )
    lines.extend(
        _render_aic_peers_and_tapes(
            peers=peers,
            peer_by_tkr=peer_by_tkr,
            series_map=series_map,
            cds_by_tkr=ctx.cds_by_tkr,
            hist_by_col=hist_by_col,
            ref_date=ref_date,
            f_met=ctx.f_met,
            bond_data=ctx.bond_data,
            deps=deps,
        )
    )
    lines.extend(_render_aic_upstream_and_tail(ctx, deps))
    return "\n".join(lines) + "\n"
