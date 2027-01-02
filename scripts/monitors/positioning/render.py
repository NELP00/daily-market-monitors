"""Presentation renderers (SVG vol/dispersion chart & Markdown briefing) for Positioning Monitor.

Extracted from ``scripts/monitors/monitor_positioning.py`` for Single Responsibility (SRP) and
Dependency Inversion (DIP): domain helpers, constants, and ``build_coverage_boundary`` are
injected via ``PositioningRenderDeps`` so this module has zero circular imports back into the
monitor script.
"""

from __future__ import annotations

import datetime as dt
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from scripts.common.core_analysis.parsing import fmt_num
from scripts.common.io.svg import render_svg_document
from scripts.common.transport.feed_state import render_feed_provenance_markdown


def _f(val: float | None, spec: str = ".1f", suffix: str = "", dash: str = "—") -> str:
    return fmt_num(val, fmt=spec, suffix=suffix, default=dash)


@dataclass(frozen=True)
class PositioningRenderDeps:
    """Injected domain helpers and metadata constants keeping rendering acyclic."""

    fmt_pct_rank: Callable[..., str]
    compute_mechanical_calendar: Callable[..., list[tuple[str, str]]]
    us_market_date: Callable[[dt.datetime], dt.date]
    build_coverage_boundary: Callable[[], list[str]]
    feed_provenance_order: Sequence[str]


@dataclass(frozen=True)
class PositioningReportContext:
    """Cohesive immutable context shared across positioning report renderers and history builder."""

    now_hkt: dt.datetime
    session_date: str
    regime: str
    stance: str
    pm_score: dict[str, Any]
    hedge_expr: str
    vts: dict[str, Any]
    vix: float | None
    vix_date: str
    vix_5d: float | None
    vix_pct_1y: float | None
    vix1d: float | None
    vix9d: float | None
    vix3m: float | None
    vix6m: float | None
    vix1y: float | None
    vix_ratio: float | None
    eff_vix_ratio: float | None
    vix9d_ratio: float | None
    v3_v6_ratio: float | None
    term_label: str
    disp: dict[str, Any]
    vvix: float | None
    vvix_pct_1y: float | None
    skew: float | None
    skew_pct_1y: float | None
    options_stats: dict[str, Any]
    tauric_options: dict[str, dict[str, Any]]
    vc_details: dict[str, Any]
    vol_ctrl_alloc: float | None
    vol_ctrl_flow: str
    vol_ctrl_flow_note: str
    spy_rv1w: float | None
    spy_rv1m: float | None
    spy_rv1m_pk: float | None
    vrp: float | None
    composite_cta: int
    weighted_cta: int
    cliff_items: list[str]
    reclaim_items: list[str]
    spy_ohlcv: dict[str, Any] | None
    tauric_ohlcv: dict[str, dict[str, Any]]
    rp: dict[str, Any]
    factor_rows: list[dict[str, Any]]
    spy_row: dict[str, Any] | None
    qqq_row: dict[str, Any] | None
    ief_row: dict[str, Any] | None
    smh_row: dict[str, Any] | None
    mtum_row: dict[str, Any] | None
    smh_sma200: float | None
    mtum_sma200: float | None
    sphb_splv_1w: float | None
    sphb_splv_1m: float | None
    iwf_iwd_1w: float | None
    iwf_iwd_1m: float | None
    factor_stress: bool
    cot_rows: list[dict[str, Any]]
    es_cot: dict[str, Any] | None
    nq_cot: dict[str, Any] | None
    vix_cot: dict[str, Any] | None
    jpy_cot: dict[str, Any] | None
    cross_context: dict[str, Any]
    tauric_move: dict[str, Any] | None
    tauric_credit: dict[str, Any] | None
    tauric_vts: dict[str, Any] | None
    chart_url: str
    hysteresis_note: str = ""
    weighted_tsmom: int | None = None
    vrp_fwd: float | None = None
    vrp_5d: float | None = None
    vol_signals: dict[str, Any] = field(default_factory=dict)
    desk_alerts: dict[str, Any] = field(default_factory=dict)
    pillar_breakdown: dict[str, Any] = field(default_factory=dict)
    healing_checklist: dict[str, Any] = field(default_factory=dict)
    market_internals: dict[str, Any] = field(default_factory=dict)
    sector_rows: list[dict[str, Any]] = field(default_factory=list)


def render_vix_term_svg(
    vix_series: list[tuple[str, float]],
    vix3m_series: list[tuple[str, float]],
    out_path: Path,
    vix9d_series: list[tuple[str, float]] | None = None,
    *,
    cor1m_series: list[tuple[str, float]] | None = None,
    dspx_series: list[tuple[str, float]] | None = None,
) -> None:
    """Render dark-theme SVG: Top = 60D VIX9D/VIX/VIX3M term structure; Bottom (when available) = DSPX vs COR1M pinch."""
    v3_map = dict(vix3m_series)
    v9_map = dict(vix9d_series or [])
    c1_map = dict(cor1m_series or [])
    ds_map = dict(dspx_series or [])
    paired = [(d, v, v3_map[d], v9_map.get(d), c1_map.get(d), ds_map.get(d)) for d, v in vix_series if d in v3_map][-60:]
    if len(paired) < 2:
        return

    has_disp_panel = sum(1 for *_, c1, ds in paired if c1 is not None and ds is not None) >= 2
    w = 820
    h = 460 if has_disp_panel else 300
    pad_l, pad_r = 54, 24
    pw = w - pad_l - pad_r

    # Panel 1 geometry
    pad_t, ph = 44, (164 if has_disp_panel else h - 44 - 40)

    all_vals = [v for _, v, _, _, _, _ in paired] + [v3 for _, _, v3, _, _, _ in paired] + [v9 for _, _, _, v9, _, _ in paired if v9 is not None]
    y_min = max(0.0, math.floor(min(all_vals) - 2.0))
    y_max = math.ceil(max(all_vals) + 2.0)
    if y_max <= y_min:
        y_max = y_min + 10.0

    def sx(i: int) -> float:
        return pad_l + (i / (len(paired) - 1)) * pw

    def sy(val: float) -> float:
        return pad_t + ph - ((val - y_min) / (y_max - y_min)) * ph

    vix_pts = " ".join(f"{sx(i):.1f},{sy(v):.1f}" for i, (_, v, _, _, _, _) in enumerate(paired))
    v3_pts = " ".join(f"{sx(i):.1f},{sy(v3):.1f}" for i, (_, _, v3, _, _, _) in enumerate(paired))
    v9_pts = " ".join(f"{sx(i):.1f},{sy(v9):.1f}" for i, (_, _, _, v9, _, _) in enumerate(paired) if v9 is not None)

    els: list[str] = []
    for step in range(5):
        val = y_min + (y_max - y_min) * (step / 4.0)
        yy = sy(val)
        els.append(f'<line x1="{pad_l}" y1="{yy:.1f}" x2="{w - pad_r}" y2="{yy:.1f}" stroke="#1e293b" stroke-width="1" />')
        els.append(f'<text x="{pad_l - 8}" y="{yy + 4:.1f}" fill="#94a3b8" font-size="11" text-anchor="end">{val:.0f}</text>')

    # Subtle vertical stress ticks where VIX >= VIX3M (backwardation)
    for i, (_, v, v3, _, _, _) in enumerate(paired):
        if v3 > 0 and v >= v3:
            xx = sx(i)
            els.append(f'<line x1="{xx:.1f}" y1="{pad_t}" x2="{xx:.1f}" y2="{pad_t + ph}" stroke="#f43f5e" stroke-opacity="0.18" stroke-width="3" />')

    last_d, last_v, last_v3, last_v9, last_c1, last_ds = paired[-1]
    ratio = last_v / last_v3 if last_v3 else 0.0
    els.append(f'<text x="{pad_l}" y="24" fill="#f8fafc" font-family="system-ui, sans-serif" font-size="14" font-weight="700">Vol Curve (60D): VIX/VIX3M {ratio:.3f} ({last_d})</text>')
    if last_v9 is not None and v9_pts:
        els.append(f'<circle cx="{w - 312}" cy="20" r="4" fill="#fbbf24" />')
        els.append(f'<text x="{w - 302}" y="24" fill="#cbd5e1" font-family="system-ui, sans-serif" font-size="12">VIX9D ({last_v9:.2f})</text>')
    els.append(f'<circle cx="{w - 205}" cy="20" r="4" fill="#38bdf8" />')
    els.append(f'<text x="{w - 195}" y="24" fill="#cbd5e1" font-family="system-ui, sans-serif" font-size="12">VIX ({last_v:.2f})</text>')
    els.append(f'<circle cx="{w - 110}" cy="20" r="4" fill="#a78bfa" />')
    els.append(f'<text x="{w - 100}" y="24" fill="#cbd5e1" font-family="system-ui, sans-serif" font-size="12">VIX3M ({last_v3:.2f})</text>')
    els.append(f'<polyline fill="none" stroke="#a78bfa" stroke-width="2.2" stroke-dasharray="5,4" points="{v3_pts}" />')
    if last_v9 is not None and v9_pts:
        els.append(f'<polyline fill="none" stroke="#fbbf24" stroke-width="1.6" stroke-opacity="0.85" points="{v9_pts}" />')
    els.append(f'<polyline fill="none" stroke="#38bdf8" stroke-width="2.6" points="{vix_pts}" />')

    if has_disp_panel:
        els.append(f'<line x1="{pad_l}" y1="230" x2="{w - pad_r}" y2="230" stroke="#1e293b" stroke-width="1" />')
        t2, ph2 = 266, 152
        d_vals = [ds for *_, ds in paired if ds is not None] + [c1 for *_, c1, _ in paired if c1 is not None] + [14.0]
        y2_min = max(0.0, math.floor(min(d_vals) - 2.0))
        y2_max = math.ceil(max(d_vals) + 3.0)
        if y2_max <= y2_min:
            y2_max = y2_min + 10.0

        def sy2(val: float) -> float:
            return t2 + ph2 - ((val - y2_min) / (y2_max - y2_min)) * ph2

        for step in range(4):
            val = y2_min + (y2_max - y2_min) * (step / 3.0)
            yy = sy2(val)
            els.append(f'<line x1="{pad_l}" y1="{yy:.1f}" x2="{w - pad_r}" y2="{yy:.1f}" stroke="#1e293b" stroke-width="1" />')
            els.append(f'<text x="{pad_l - 8}" y="{yy + 4:.1f}" fill="#94a3b8" font-size="11" text-anchor="end">{val:.0f}</text>')

        # Dashed 14% COR1M pinch reference line
        pinch_y = sy2(14.0)
        els.append(f'<line x1="{pad_l}" y1="{pinch_y:.1f}" x2="{w - pad_r}" y2="{pinch_y:.1f}" stroke="#f43f5e" stroke-opacity="0.45" stroke-width="1" stroke-dasharray="4,4" />')
        els.append(f'<text x="{w - pad_r - 2}" y="{pinch_y - 4:.1f}" fill="#fda4af" font-size="10" text-anchor="end">COR1M 14% Pinch</text>')

        ds_pts = " ".join(f"{sx(i):.1f},{sy2(ds):.1f}" for i, (*_, ds) in enumerate(paired) if ds is not None)
        c1_pts = " ".join(f"{sx(i):.1f},{sy2(c1):.1f}" for i, (*_, c1, _) in enumerate(paired) if c1 is not None)
        # Use latest date-aligned DSPX/VIX pair so lagged DSPX never displays fabricated +0.0 pts
        last_valid_spread = next((ds - v for _, v, _, _, _, ds in reversed(paired) if ds is not None), None)
        last_valid_ds = next((ds for *_, ds in reversed(paired) if ds is not None), None)
        last_valid_c1 = next((c1 for *_, c1, _ in reversed(paired) if c1 is not None), None)
        spread_s = f"{last_valid_spread:+.1f} pts" if last_valid_spread is not None else "—"
        els.append(
            f'<text x="{pad_l}" y="250" fill="#f8fafc" font-family="system-ui, sans-serif" font-size="13.5" font-weight="700">'
            f'Dispersion vs. Implied Correlation (60D): DSPX−VIX {spread_s} · COR1M {_f(last_valid_c1, ".1f", "%")}</text>'
        )
        if last_valid_ds is not None:
            els.append(f'<circle cx="{w - 235}" cy="246" r="4" fill="#34d399" />')
            els.append(f'<text x="{w - 225}" y="250" fill="#cbd5e1" font-family="system-ui, sans-serif" font-size="12">DSPX ({last_valid_ds:.1f})</text>')
        if last_valid_c1 is not None:
            els.append(f'<circle cx="{w - 130}" cy="246" r="4" fill="#f43f5e" />')
            els.append(f'<text x="{w - 120}" y="250" fill="#cbd5e1" font-family="system-ui, sans-serif" font-size="12">COR1M ({last_valid_c1:.1f}%)</text>')
        els.append(f'<polyline fill="none" stroke="#34d399" stroke-width="2.2" points="{ds_pts}" />')
        els.append(f'<polyline fill="none" stroke="#f43f5e" stroke-width="2.4" points="{c1_pts}" />')

    for idx in sorted({0, len(paired) // 3, (2 * len(paired)) // 3, len(paired) - 1}):
        xx = sx(idx)
        els.append(f'<text x="{xx:.1f}" y="{h - 14}" fill="#94a3b8" font-size="11" text-anchor="middle">{paired[idx][0][5:]}</text>')

    svg = render_svg_document(w, h, els, background="#0f172a", radius=12)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(svg, encoding="utf-8")


def _render_pos_exec_and_scorecard(
    ctx: PositioningReportContext,
    deps: PositioningRenderDeps,
) -> list[str]:
    _fmt_pct_rank = deps.fmt_pct_rank
    now_hkt, regime, stance, pm_score, hedge_expr = ctx.now_hkt, ctx.regime, ctx.stance, ctx.pm_score, ctx.hedge_expr
    vts, vix, vix_date, vix_5d, vix_pct_1y = ctx.vts, ctx.vix, ctx.vix_date, ctx.vix_5d, ctx.vix_pct_1y
    vix1d, vix9d, vix3m, vix6m, vix1y = ctx.vix1d, ctx.vix9d, ctx.vix3m, ctx.vix6m, ctx.vix1y
    vix_ratio, eff_vix_ratio, vix9d_ratio, v3_v6_ratio = ctx.vix_ratio, ctx.eff_vix_ratio, ctx.vix9d_ratio, ctx.v3_v6_ratio
    term_label, disp = ctx.term_label, ctx.disp
    vvix, vvix_pct_1y, skew, skew_pct_1y = ctx.vvix, ctx.vvix_pct_1y, ctx.skew, ctx.skew_pct_1y
    options_stats, tauric_options = ctx.options_stats, ctx.tauric_options
    vc_details, vol_ctrl_alloc, vol_ctrl_flow, vol_ctrl_flow_note = (
        ctx.vc_details, ctx.vol_ctrl_alloc, ctx.vol_ctrl_flow, ctx.vol_ctrl_flow_note
    )
    spy_rv1w, spy_rv1m, spy_rv1m_pk, vrp = ctx.spy_rv1w, ctx.spy_rv1m, ctx.spy_rv1m_pk, ctx.vrp
    composite_cta, weighted_cta = ctx.composite_cta, ctx.weighted_cta
    cliff_items, reclaim_items = ctx.cliff_items, ctx.reclaim_items
    spy_ohlcv, tauric_ohlcv, rp = ctx.spy_ohlcv, ctx.tauric_ohlcv, ctx.rp
    smh_row, mtum_row, smh_sma200, mtum_sma200 = ctx.smh_row, ctx.mtum_row, ctx.smh_sma200, ctx.mtum_sma200
    sphb_splv_1w, sphb_splv_1m, iwf_iwd_1w, factor_stress = (
        ctx.sphb_splv_1w, ctx.sphb_splv_1m, ctx.iwf_iwd_1w, ctx.factor_stress
    )
    es_cot, nq_cot, vix_cot, jpy_cot = ctx.es_cot, ctx.nq_cot, ctx.vix_cot, ctx.jpy_cot
    cross_context, tauric_move, tauric_credit = ctx.cross_context, ctx.tauric_move, ctx.tauric_credit
    chart_url, hysteresis_note = ctx.chart_url, ctx.hysteresis_note
    unwind_suffix = (
        f" · Circuit breaker: {'; '.join(pm_score['forced_unwind_reasons'])}"
        if pm_score["forced_unwind"]
        else ""
    )
    lines: list[str] = [
        f"## Systematic Flows & Positioning Daily Briefing — {now_hkt.strftime('%Y-%m-%d %H:%M HKT')}",
        "",
        f"**Positioning Regime: `{regime}`**",
        f"> **Desk Stance:** {stance}",
        f"> **PM Book Directive: `{pm_score['call']}`** (Scorecard **{pm_score['total']:+d}**, range {pm_score['min_score']:+d}..{pm_score['max_score']:+d}{unwind_suffix})",
        f"> **Optimal Hedge Expression:** {hedge_expr}",
    ]
    if hysteresis_note:
        lines.append(f"> **Hysteresis / Confirmation:** {hysteresis_note}")
    desk_alerts = ctx.desk_alerts or {}
    t1_t3_alerts = [a for a in (desk_alerts.get("active") or []) if int(a.get("tier", 4)) <= 3]
    if t1_t3_alerts:
        sup = desk_alerts.get("suppressed_codes") or []
        sup_note = f" _(Tier 1 suppressed: {', '.join(sup)})_" if sup else ""
        alert_str = " · ".join(f"[T{a['tier']}] {a['text']}" for a in t1_t3_alerts)
        lines.append(f"> **Desk Signal Alerts (Precedence):** {alert_str}{sup_note}")
    if pm_score.get("execution_flags"):
        lines.append(f"> **Tactical Execution Timing:** {' · '.join(pm_score['execution_flags'])}")
    if vts["vix_live_spike"] and vts["vix_live"] is not None and vts["vix_live_gap"] is not None:
        lines.append(
            f"> **Live Vol Divergence Alert:** Intraday `VIX` **{vts['vix_live']:.2f}** ({vts['vix_live_date']}) is "
            f"**{vts['vix_live_gap']:+.2f} pts** above CBOE EOD close **{_f(vix, '.2f')}** ({vix_date}); "
            f"Signal 1 & Regime apply protective effective ratio **{_f(eff_vix_ratio, '.3f')}** vs. stale EOD **{_f(vix_ratio, '.3f')}**."
        )
    lines.extend(
        [
            "",
            "### Executive Positioning Snapshot",
            "| Pillar | Live Signal | Institutional Read |",
            "| :--- | :--- | :--- |",
        ]
    )

    vix_delta_str = f" ({vix - vix_5d:+.2f} 5D)" if (vix is not None and vix_5d is not None) else ""
    if vix is not None and vix3m is not None and vix_ratio is not None:
        v1_part = f" · VIX1D **{vix1d:.2f}**" if vix1d is not None else ""
        v9_part = f" · VIX9D **{vix9d:.2f}** ({vix9d_ratio:.2f}x)" if (vix9d is not None and vix9d_ratio is not None) else ""
        v6_part = f" · VIX6M **{vix6m:.2f}** (3M/6M {v3_v6_ratio:.3f})" if (vix6m is not None and v3_v6_ratio is not None) else ""
        v1y_part = f" · VIX1Y **{vix1y:.2f}**" if vix1y is not None else ""
        live_gap_note = ""
        if vts["vix_live_is_newer"] and vts["vix_live"] is not None and vts["vix_live_gap"] is not None:
            live_gap_note = f" · Live VIX **{vts['vix_live']:.2f}** ({vts['vix_live_gap']:+.2f} vs EOD)"
        bk_days = int(vts.get("days_vix_backwardation") or 0)
        bk_note = f" · Backw. Day **{bk_days}**" if bk_days > 0 else ""
        lines.append(
            f"| **Vol Term Structure** | VIX **{vix:.2f}**{vix_delta_str} · VIX3M **{vix3m:.2f}** · Ratio **{vix_ratio:.3f}**{v9_part}{v1_part}{v6_part}{v1y_part} | **{term_label}** (1Y VIX: {_fmt_pct_rank(vix_pct_1y)} pct){bk_note}{live_gap_note} |"
        )
    if disp["cor1m"] is not None or disp["dspx"] is not None:
        c_parts: list[str] = []
        if disp["cor1m"] is not None:
            c_parts.append(f"COR1M **{disp['cor1m']:.1f}%** ({_fmt_pct_rank(disp['cor1m_pct'])} 1Y)")
        if disp["cor3m"] is not None:
            c_parts.append(f"COR3M **{disp['cor3m']:.1f}%**")
        if disp["cor1y"] is not None:
            c_parts.append(f"COR1Y **{disp['cor1y']:.1f}%** ({_f(disp['cor_1y_1m_slope'], '+.1f')} 1Y−1M)")
        if disp["dspx"] is not None:
            c_parts.append(f"DSPX **{disp['dspx']:.1f}** (DSPX−VIX **{_f(disp['disp_spread'], '+.1f')}**)")
        if disp["vixeq"] is not None:
            c_parts.append(f"VIXEQ **{disp['vixeq']:.1f}**")
        if disp["vxn"] is not None:
            c_parts.append(f"VXN **{disp['vxn']:.1f}** (**{_f(disp['vxn_spread'], '+.1f')}** vs VIX)")
        lines.append(f"| **Dispersion & Correlation** | {' · '.join(c_parts)} | {disp['read']} |")
    if vvix is not None or skew is not None:
        tail_parts: list[str] = []
        tail_notes: list[str] = []
        if vvix is not None:
            tail_parts.append(f"VVIX **{vvix:.1f}** ({_fmt_pct_rank(vvix_pct_1y)} 1Y)")
            tail_notes.append("Vol-of-vol stressed" if vvix >= 110 else ("Calm vol-of-vol (cheap VIX calls)" if vvix < 85 else "Normal vol-of-vol"))
        if skew is not None:
            tail_parts.append(f"SKEW **{skew:.1f}** ({_fmt_pct_rank(skew_pct_1y)} 1Y)")
            tail_notes.append("Elevated tail-put demand (use put spreads)" if skew >= 150 else ("Moderate tail hedging" if skew >= 140 else "Complacent tails"))
        lines.append(f"| **Dealer / Tail Stress** | {' · '.join(tail_parts)} | {' · '.join(tail_notes)} |")
    if options_stats.get("equity_pc") is not None:
        lines.append(
            f"| **CBOE Options Put/Call** | Total **{_f(options_stats.get('total_pc'), '.2f')}** (5D {_f(options_stats.get('total_pc_5d'), '.2f')}) · "
            f"Equity **{options_stats['equity_pc']:.2f}** (5D {_f(options_stats.get('equity_pc_5d'), '.2f')}) · "
            f"SPX **{_f(options_stats.get('spx_pc'), '.2f')}** (OI P/C **{_f(options_stats.get('spx_oi_pc'), '.2f')}**) · "
            f"VIX P/C **{_f(options_stats.get('vix_pc'), '.2f')}** (Call/Put OI **{_f(options_stats.get('vix_oi_cp'), '.2f', 'x')}**) | {options_stats['read']} |"
        )
    if tauric_options:
        opt_bits: list[str] = []
        for sym in ("SPY", "QQQ"):
            op = tauric_options.get(sym)
            if not op:
                continue
            gex_v = op.get("near_gex_m")
            gex_s = f" · OI-GEX {'+' if gex_v >= 0 else '-'}${abs(gex_v):,.0f}M/1%" if gex_v is not None else ""
            sk25_v = op.get("skew_25d_pts")
            sk25_s = f" · 25Δ Skew **{sk25_v:+.1f}pts**" if sk25_v is not None else ""
            opt_bits.append(
                f"`{sym}` CW **${_f(op.get('call_wall'), '.0f')}** ({_f(op.get('call_wall_dist_pct'), '+.1f', '%')}) / "
                f"PW **${_f(op.get('put_wall'), '.0f')}** ({_f(op.get('put_wall_dist_pct'), '+.1f', '%')}) · "
                f"MaxPain **${_f(op.get('max_pain'), '.0f')}** · NearExp **{_f(op.get('nearest_vol_share_pct'), '.1f', '%')}**{gex_s}{sk25_s}"
            )
        if opt_bits:
            lines.append(
                f"| **Options OI Walls & Pin (`SPY`/`QQQ`)** | {' ; '.join(opt_bits)} | Unsigned OI-convention walls & EOD 25Δ IV skew (Tauric; not signed customer flow) |"
            )
    vsig = ctx.vol_signals or {}
    post_crush = vsig.get("post_crush") or {}
    if vol_ctrl_alloc is not None:
        rv_tag = "C2C" if vc_details["vol_source"].startswith("c2c_") else "Parkinson"
        rv_split = (
            f"SPY 1W {rv_tag} RV **{spy_rv1w:.1f}%** vs 1M **{spy_rv1m:.1f}%**"
            if (spy_rv1w is not None and spy_rv1m is not None)
            else (f"SPY ~{spy_rv1m:.1f}% 1M {rv_tag} RV" if spy_rv1m else "VIX-implied")
        )
        pk_gap_str = ""
        if vc_details["vol_source"].startswith("c2c_") and spy_rv1m_pk is not None and spy_rv1m is not None and abs(spy_rv1m - spy_rv1m_pk) >= 2.5:
            pk_gap_str = f" (Parkinson {spy_rv1m_pk:.1f}% understated gaps)"
        vrp_parts: list[str] = []
        if vrp is not None:
            vrp_parts.append(f"21D {vrp:+.1f}")
        if ctx.vrp_fwd is not None:
            vrp_parts.append(f"EWMA {ctx.vrp_fwd:+.1f}")
        if ctx.vrp_5d is not None:
            vrp_parts.append(f"5D {ctx.vrp_5d:+.1f}")
        vrp_str = f" · VRP **{' / '.join(vrp_parts)}**" if vrp_parts else ""
        d21_pp = vc_details.get("delta_21d_pp")
        fb21 = vc_details.get("flow_b_range_21d")
        d21_s = f" / 21D **{d21_pp:+.1f}pp**" if d21_pp is not None else ""
        if d21_pp is not None and fb21 is not None:
            lo_b, hi_b = fb21
            d21_s += f" (est `${lo_b:+.0f}B..${hi_b:+.0f}B` @ `$300–500B` AUM)"
        proj_str = (
            f" · Proj 5D **{vc_details['delta_5d_pp']:+.1f}pp**{d21_s} (BE ±{vc_details['breakeven_daily_pct']:.2f}%/d)"
            if (vc_details["delta_5d_pp"] is not None and vc_details["breakeven_daily_pct"] is not None)
            else ""
        )
        pipe_lbl = vc_details.get("pipeline_flow")
        pipe_note = f" · Pipeline: `{pipe_lbl}`" if (pipe_lbl and pipe_lbl != "NEUTRAL") else ""
        heal_suffix = " · **Post-Crush VRP Healing** _(roll-off re-leveraging fuel)_" if post_crush.get("active") else ""
        lines.append(
            f"| **Vol-Control (10% Target)** | Alloc **{vol_ctrl_alloc:.0f}%** (Fast 1M: {_f(vc_details['fast_alloc'], '.0f', '%')}) · Flow **`{vol_ctrl_flow}`**{pipe_note} ({rv_split}{pk_gap_str}{vrp_str}{proj_str}) | {vol_ctrl_flow_note}{heal_suffix} |"
        )
    primary_cta_val = ctx.weighted_tsmom if ctx.weighted_tsmom is not None else weighted_cta
    cta_label = "Max Long" if primary_cta_val >= 60 else ("Long" if primary_cta_val >= 15 else ("Neutral / Mixed" if primary_cta_val > -15 else "Short / De-risking"))
    alert_bits: list[str] = []
    if cliff_items:
        alert_bits.append(f"**SELL CLIFF:** {'; '.join(cliff_items)}")
    if reclaim_items:
        alert_bits.append(f"**FRESH BREACH / RECLAIM:** {'; '.join(reclaim_items)}")
    alert_note = f" · {' · '.join(alert_bits)}" if alert_bits else ""
    tsmom_spy = spy_ohlcv.get("tsmom_score") if spy_ohlcv else None
    tsmom_qqq = (tauric_ohlcv.get("QQQ") or {}).get("tsmom_score")
    wt_ts_s = f" (Wt **{ctx.weighted_tsmom:+d}**)" if ctx.weighted_tsmom is not None else ""
    tsmom_str = f" · TSMOM SPY {tsmom_spy:+d} / QQQ {_f(tsmom_qqq, '+.0f')}{wt_ts_s}" if tsmom_spy is not None else ""
    lines.append(
        f"| **CTA Equity Trend** | Composite Score **{composite_cta:+d} / 100** (Eq-Wt) · Notional-Wt **{weighted_cta:+d} / 100** (50% SPY / 35% QQQ / 15% IWM){tsmom_str} | **{cta_label}**{alert_note} |"
    )
    if rp["corr_63d"] is not None or disp["vxtlt"] is not None or disp["gvz"] is not None or disp["ovx"] is not None:
        rp_parts: list[str] = []
        if rp["corr_63d"] is not None:
            rp_parts.append(f"SPY–TLT Corr 21D/63D **{_f(rp['corr_21d'], '+.2f')} / {rp['corr_63d']:+.2f}**")
        if rp["rp_implied_lev"] is not None:
            rp_parts.append(f"RP Implied Lev **{rp['rp_implied_lev']:.0f}%** (PortVol {_f(rp['rp_port_vol'], '.1f', '%')})")
        if disp["vxtlt"] is not None:
            rp_parts.append(f"VXTLT **{disp['vxtlt']:.1f}** ({_fmt_pct_rank(disp['vxtlt_pct'])} 1Y)")
        if disp["gvz"] is not None or disp["ovx"] is not None:
            ovx_p_s = f" ({_fmt_pct_rank(disp['ovx_pct'])})" if disp.get("ovx_pct") is not None else ""
            rp_parts.append(f"GVZ **{_f(disp['gvz'], '.1f')}** · OVX **{_f(disp['ovx'], '.1f')}**{ovx_p_s}")
        ovx_flag = f" · **Energy Vol Shock (`OVX` {_fmt_pct_rank(disp['ovx_pct'])} 1Y)**" if disp.get("ovx_alert") else ""
        lines.append(f"| **Risk-Parity & Cross-Asset Vol** | {' · '.join(rp_parts)} | {rp['read']}{ovx_flag} |")
    if smh_row or mtum_row:
        fb_parts: list[str] = []
        if smh_row and smh_sma200 is not None:
            fb_parts.append(f"SMH **{smh_sma200:+.1f}%** vs 200D")
        if mtum_row and mtum_sma200 is not None:
            fb_parts.append(f"MTUM **{mtum_sma200:+.1f}%** vs 200D")
        if sphb_splv_1w is not None:
            fb_parts.append(f"SPHB−SPLV 1W **{sphb_splv_1w:+.2f}%** (1M {_f(sphb_splv_1m, '+.1f', '%')})")
        if iwf_iwd_1w is not None:
            fb_parts.append(f"IWF−IWD 1W **{iwf_iwd_1w:+.2f}%**")
        fb_read = "**AI / Momentum factor drawdown beneath index**" if factor_stress else (
            "**Fast 1W high-beta pod liquidation active**" if (sphb_splv_1w is not None and sphb_splv_1w <= -3.5) else "Factor & breadth tape constructive"
        )
        lines.append(f"| **Factor & AI-Beta Tape** | {' · '.join(fb_parts)} | {fb_read} |")
    mi = ctx.market_internals or {}
    mi_br = mi.get("breadth") or {}
    mi_rot = mi.get("rsp_qqq") or {}
    mi_er = mi.get("kaufman") or {}
    if mi_br.get("state") not in (None, "", "UNAVAILABLE") or mi_rot.get("rsi_14") is not None or mi_er.get("er_21d") is not None:
        mi_parts: list[str] = []
        if mi_br.get("rsp_spy_1d") is not None:
            mi_parts.append(f"RSP−SPY 1D **{mi_br['rsp_spy_1d']:+.2f}%**")
        if mi_br.get("cyc_def_1d") is not None:
            mi_parts.append(f"Cyc−Def 1D **{mi_br['cyc_def_1d']:+.2f}%**")
        if mi_br.get("pct_above_50d") is not None:
            mi_parts.append(f"Sectors >50D **{mi_br['above_50d_count']}/{mi_br['above_50d_total']}** ({mi_br['pct_above_50d']:.0f}%)")
        if mi_rot.get("rsi_14") is not None:
            mi_parts.append(f"RSP/QQQ RSI **{mi_rot['rsi_14']:.1f}** (200D {_f(mi_rot.get('ma200_dist_pct'), '+.1f', '%')})")
        if mi_er.get("er_21d") is not None:
            er_p = f", {_fmt_pct_rank(mi_er['er_21d_pct_1y'])} 1Y" if mi_er.get("er_21d_pct_1y") is not None else ""
            mi_parts.append(f"SPY ER21 **{mi_er['er_21d']:.2f}**{er_p}")
        mi_verdicts: list[str] = []
        if mi_br.get("state") not in (None, "", "UNAVAILABLE"):
            mi_verdicts.append(f"`{mi_br['state']}`")
        if mi_rot.get("state") not in (None, "", "UNAVAILABLE", "NEUTRAL"):
            mi_verdicts.append(f"`{mi_rot['state']}`")
        if mi_er.get("state") not in (None, "", "UNAVAILABLE", "TWO-WAY / NORMAL"):
            mi_verdicts.append(f"`{mi_er['state']}`")
        if mi_parts:
            lines.append(
                f"| **Market Internals & Breadth** | {' · '.join(mi_parts)} | {' · '.join(mi_verdicts) or mi_br.get('note', 'Balanced internals')} |"
            )
    if es_cot:
        nq_str = f" · NQ **{nq_cot['lev_net']:+,}**" if nq_cot else ""
        vix_str = f" · VIX **{vix_cot['lev_net']:+,}** ({_f(vix_cot.get('lev_52w_pct'), '.0f')}th)" if vix_cot else ""
        jpy_str = f" · JPY **{jpy_cot['lev_net']:+,}** ({_f(jpy_cot.get('lev_52w_pct'), '.0f')}th)" if jpy_cot else ""
        lines.append(
            f"| **CFTC COT (Lev Funds)** | ES Net **{es_cot['lev_net']:+,}** ({_f(es_cot.get('lev_52w_pct'), '.0f')}th 52W){nq_str}{vix_str}{jpy_str} | As of `{es_cot['date']}` ({es_cot['caveat']}) |"
        )
    if cross_context.get("real_10y") is not None or cross_context.get("orcl_cds") is not None or cross_context.get("crwv_cds") is not None:
        cx_parts: list[str] = []
        if cross_context.get("real_10y") is not None:
            cx_parts.append(f"10Y Real **{cross_context['real_10y']:.2f}%** (UST {_f(cross_context.get('us10y'), '.2f', '%')})")
        if cross_context.get("recession_prob_pct") is not None:
            macro_bits = [f"Recession **{cross_context['recession_prob_pct']:.1f}%**"]
            if cross_context.get("cpi_yoy_implied") is not None:
                macro_bits.append(f"CPI YoY {cross_context['cpi_yoy_implied']:.2f}%")
            if cross_context.get("nfp_implied_k") is not None:
                macro_bits.append(f"NFP {cross_context['nfp_implied_k']:+.0f}k")
            cx_parts.append(" / ".join(macro_bits))
        if cross_context.get("orcl_cds") is not None or cross_context.get("crwv_cds") is not None:
            cx_parts.append(f"5Y CDS: `ORCL` **{_f(cross_context.get('orcl_cds'), '.1f')} bp** · `CRWV` **{_f(cross_context.get('crwv_cds'), '.1f')} bp** (vs Ford {_f(cross_context.get('ford_cds'), '.1f')} bp)")
        veto = (
            (cross_context.get("real_10y") is not None and cross_context["real_10y"] >= 2.50)
            or (cross_context.get("orcl_cds") is not None and cross_context["orcl_cds"] >= 250.0)
            or (cross_context.get("crwv_cds") is not None and cross_context["crwv_cds"] >= 800.0)
        )
        cx_read = "**Macro real-rate & AI-credit veto active — cap high-beta gross (`NBIS`/`BE`/`EROC`)**" if veto else "Macro rates & AI credit supportive"
        lines.append(f"| **Cross-Asset Macro & Credit** | {' · '.join(cx_parts)} | {cx_read} |")
    if tauric_move or tauric_credit:
        tm_parts: list[str] = []
        tm_reads: list[str] = []
        if tauric_move:
            m_chg = f" ({tauric_move['chg_1w']:+.1f} 1W, {tauric_move['chg_1m']:+.1f} 1M)" if (tauric_move.get("chg_1w") is not None and tauric_move.get("chg_1m") is not None) else ""
            tm_parts.append(f"MOVE **{tauric_move['spot']:.2f}**{m_chg}")
            tm_reads.append(tauric_move["read"])
        if tauric_credit:
            oas_bits = []
            for tier in ("BBB", "BB", "B", "CCC"):
                v = tauric_credit["ladder_bp"].get(tier)
                if v is not None:
                    oas_bits.append(f"`{tier}` **{v:,.0f} bp**")
            if tauric_credit.get("ccc_bb_bp") is not None:
                oas_bits.append(f"(`CCC−BB` **{tauric_credit['ccc_bb_bp']:+,.0f} bp**)")
            tm_parts.append("OAS: " + " · ".join(oas_bits))
            tm_reads.append(tauric_credit["read"])
        lines.append(
            f"| **Rates Vol (`MOVE`) & Credit OAS** | {' · '.join(tm_parts)} | {' · '.join(tm_reads)} |"
        )
    lines.append("")

    if chart_url:
        lines.append(f"![VIX Term Structure & Dispersion Pinch Trend]({chart_url})")
        lines.append("")

    # PM Decision Scorecard
    lines.append("### PM Gross / Net Exposure Scorecard & Book Transmission")
    lines.append("| Signal | Live Read | Score | Why It Matters for Sizing |")
    lines.append("| :--- | :--- | :---: | :--- |")
    for name, live, sc, why in pm_score["rows"]:
        icon = "🟢" if sc > 0 else ("🔴" if sc < 0 else "⚪")
        lines.append(f"| **{name}** | {live} | {icon} **{sc:+d}** | {why} |")
    vc_adj = pm_score.get("vol_cluster_adj", 0)
    if vc_adj:
        lines.append(
            f"| *Vol-Cluster Cap (#1+#3+#6)* | Raw {pm_score.get('vol_cluster_raw', 0):+d} → Capped **{pm_score.get('vol_cluster_capped', 0):+d}** | ⚪ **{vc_adj:+d}** | Limits double-counting across correlated vol signals ([-3, +3]) |"
        )
    lines.append(
        f"| **Net Book Call** | **`{pm_score['call']}`** | **{pm_score['total']:+d}** | ≥+5 press beta · +2..+4 add on dips · −2..+1 cap gross/own hedges · −9..−3 defensive/hedged · ≤−10 or forced unwind = max defensive/de-gross |"
    )
    lines.append("")

    # MECE 5-Pillar Scorecard Decomposition (exact partition of the 9 signals above — zero competing composite)
    p_brk = ctx.pillar_breakdown or {}
    pillars = p_brk.get("pillars") or []
    if pillars:
        lines.append("#### 5-Pillar Scorecard Breakdown (MECE Subtotals)")
        lines.append("| Pillar | Component Signals | Subtotal (Bounds) | 5D Δ | State |")
        lines.append("| :--- | :--- | :---: | :---: | :---: |")
        for p in pillars:
            sc_v = int(p["score"])
            icon = "🟢" if sc_v > 0 else ("🔴" if sc_v < 0 else "⚪")
            sig_str = " · ".join(f"{nm} ({sv:+d})" for nm, sv in p["signals"])
            d5_v = p.get("delta_5d")
            d5_str = f"**{d5_v:+d}**" if d5_v is not None else "—"
            lines.append(
                f"| **{p['label']}** | {sig_str} | {icon} **{sc_v:+d}** (`{p['min_score']:+d}..{p['max_score']:+d}`) | {d5_str} | `{p['status']}` |"
            )
        adj_v = int(p_brk.get("vol_cluster_adj", 0))
        adj_s = f" + Vol-Cluster Cap `{adj_v:+d}`" if adj_v else ""
        lines.append(
            f"_Exact reconciliation: 5-pillar sum `{p_brk['raw_sum']:+d}`{adj_s} = `{p_brk['total']:+d}` (no separate index). {p_brk.get('divergence_note', '')}._"
        )
        lines.append("")

    # Conditional 7-Item Mechanical Healing & Reset Checklist
    chk = ctx.healing_checklist or {}
    if chk.get("show") and chk.get("items"):
        status_icon = {"PASS": "✅", "WARN": "⚠️", "FAIL": "❌", "UNAVAIL": "—"}
        lines.append(
            f"#### Technical Healing & Reset Checklist ({chk.get('passed', 0)}/{chk.get('evaluable', 0)} Gates Clear)"
        )
        lines.append("| Healing Gate | Status | Live Diagnostic |")
        lines.append("| :--- | :---: | :--- |")
        for it in chk["items"]:
            st = str(it.get("status") or "UNAVAIL")
            lines.append(f"| **{it['gate']}** | {status_icon.get(st, '—')} `{st}` | {it['reading']} |")
        if chk.get("verdict"):
            lines.append(f"_Healing verdict: {chk['verdict']}._")
        lines.append("")
    return lines


def _render_pos_cta_and_shock(
    *,
    cta_rows: list[dict[str, Any]],
    tauric_ohlcv: dict[str, dict[str, Any]],
    shock_rows: list[dict[str, Any]],
    spy_ohlcv: dict[str, Any] | None,
    vc_details: dict[str, Any],
) -> list[str]:
    # Section 1: CTA Trend Signals, Flip Triggers, Vol-Control Roll-Off & Combined Shock Matrix
    lines: list[str] = ["### 1. CTA Trend Signals, Flip Triggers & 1-Week Systematic Shock Matrix"]
    if cta_rows:
        has_ohlcv_cta = any(r["ticker"] in tauric_ohlcv for r in cta_rows)
        if has_ohlcv_cta:
            lines.append("| Ticker | Asset | Price (1W / 1M / YTD) | vs 20 / 50 / 200-DMA | Flip Triggers (20D / 50D / 200D) | 5D / 21D C2C RV (Gap%) | DMA / TSMOM Score |")
            lines.append("| :--- | :--- | :--- | :--- | :--- | ---: | ---: |")
        else:
            lines.append("| Ticker | Asset | Price (1W / 1M / YTD) | vs 20 / 50 / 200-DMA | Flip Triggers (20D / 50D / 200D) | 1W / 1M RV | CTA Score |")
            lines.append("| :--- | :--- | :--- | :--- | :--- | ---: | ---: |")
        for r in cta_rows:
            p = r["pos"]
            m = r["metrics"]
            tr = m["triggers"]
            oh = tauric_ohlcv.get(r["ticker"])
            px_str = f"${m['price']:.2f}" if m["price"] is not None else "—"
            perf_str = f"{p.get('Perf Week', '—')} / {p.get('Perf Month', '—')} / {p.get('Perf YTD', '—')}"
            sma_str = f"{p.get('SMA20', '—')} / {p.get('SMA50', '—')} / {p.get('SMA200', '—')}"
            trig_str = " / ".join(f"${tr[k]:.2f}" if tr[k] is not None else "—" for k in ("dma20", "dma50", "dma200"))
            if has_ohlcv_cta:
                if oh and oh.get("rv_5d") is not None and oh.get("rv_21d") is not None:
                    gap_v = oh.get("gap_vol_ratio")
                    ex_div_tag = " *(ex-div?)*" if (gap_v is not None and gap_v >= 0.75) else ""
                    gap_s = f" ({gap_v*100:.0f}%{ex_div_tag})" if gap_v is not None else ""
                    rv_str = f"{oh['rv_5d']:.1f}% / {oh['rv_21d']:.1f}%{gap_s}"
                else:
                    rv_str = (
                        f"{m['rv_1w_est']:.1f}% / {m['rv_1m_est']:.1f}% *(pk)*"
                        if (m["rv_1w_est"] is not None and m["rv_1m_est"] is not None)
                        else "—"
                    )
                ts_s = f" / {oh['tsmom_score']:+d}" if (oh and oh.get("tsmom_score") is not None) else ""
                lines.append(
                    f"| **`{r['ticker']}`** | {r['label']} | **{px_str}** ({perf_str}) | {sma_str} | {trig_str} | {rv_str} | **{m['cta_score']:+d}**{ts_s} |"
                )
            else:
                rv_str = (
                    f"{m['rv_1w_est']:.1f}% / {m['rv_1m_est']:.1f}%"
                    if (m["rv_1w_est"] is not None and m["rv_1m_est"] is not None)
                    else (f"— / {m['rv_1m_est']:.1f}%" if m["rv_1m_est"] is not None else "—")
                )
                lines.append(
                    f"| **`{r['ticker']}`** | {r['label']} | **{px_str}** ({perf_str}) | {sma_str} | {trig_str} | {rv_str} | **{m['cta_score']:+d}** |"
                )

        if shock_rows:
            has_tsmom_col = any(sr.get("tsmom_weighted") is not None for sr in shock_rows)
            lines.append("")
            lines.append("**1-Week Combined Equity Systematic Flow Scenarios (`SPY` 50% / `QQQ` 35% / `IWM` 15% CTA + 10%-Target Vol-Control):**")
            if has_tsmom_col:
                lines.append("| 1W Index Shock (σ) | Bullish Triggers | Eq-Wt (Δ) | Notional-Wt (Δ) | TSMOM Wt (Δ) | Vol-Ctrl 1W Δ | Implied Marginal Flow | Key 50D & 200D Flips |")
                lines.append("| :--- | ---: | ---: | ---: | ---: | ---: | :--- | :--- |")
            else:
                lines.append("| 1W Index Shock (σ) | Bullish Triggers | Eq-Wt (Δ) | Notional-Wt (Δ) | Vol-Ctrl 1W Δ | Implied Marginal Flow | Key 50D & 200D Flips |")
                lines.append("| :--- | ---: | ---: | ---: | ---: | :--- | :--- |")
            for sr in shock_rows:
                sig_s = f" ({sr['sigma_mult']:+.2f}σ)" if (sr.get("sigma_mult") is not None and sr["shock"] != 0.0) else ""
                vc_s = f"**{sr['vc_delta_pp']:+.1f}pp**" if sr.get("vc_delta_pp") is not None else "—"
                if has_tsmom_col:
                    ts_cell = (
                        f"**{sr['tsmom_weighted']:+d}** ({sr['tsmom_delta']:+d})"
                        if (sr.get("tsmom_weighted") is not None and sr.get("tsmom_delta") is not None)
                        else "—"
                    )
                    lines.append(
                        f"| **{sr['scenario']}**{sig_s} | {sr['above']} / {sr['total']} | **{sr['cta_score']:+d}** ({sr['delta_score']:+d}) | **{sr['weighted_score']:+d}** ({sr['weighted_delta']:+d}) | {ts_cell} | {vc_s} | {sr['flow']} | {sr['flips']} |"
                    )
                else:
                    lines.append(
                        f"| **{sr['scenario']}**{sig_s} | {sr['above']} / {sr['total']} | **{sr['cta_score']:+d}** ({sr['delta_score']:+d}) | **{sr['weighted_score']:+d}** ({sr['weighted_delta']:+d}) | {vc_s} | {sr['flow']} | {sr['flips']} |"
                    )
            if has_tsmom_col:
                lines.append("_Note: 5-session linear price path recomputes drifting 20/50/200-DMAs and TSMOM (so flips can occur slightly before static T+0 levels)._")

        if spy_ohlcv and spy_ohlcv.get("rolloff_5d"):
            ro_items = ", ".join(f"`T+{r['t_plus']}` {r['date']} ({r['pct']:+.2f}%)" for r in spy_ohlcv["rolloff_5d"])
            locked = [s for s in (spy_ohlcv.get("locked_shocks") or []) if s["t_plus"] > 5]
            locked_s = (
                ", ".join(f"`T+{s['t_plus']}` {s['date']} ({s['pct']:+.2f}%)" for s in locked[:4])
                if locked
                else "None >= ±1.5% in days T+6..T+21"
            )
            ewma_s = f" · EWMA `{_f(spy_ohlcv.get('rv_ewma'), '.1f')}%`" if spy_ohlcv.get("rv_ewma") is not None else ""
            d10_line = ""
            if vc_details.get("delta_10d_pp") is not None or vc_details.get("delta_21d_pp") is not None:
                fb21 = vc_details.get("flow_b_range_21d")
                b_txt = f" (est `${fb21[0]:+.0f}B..${fb21[1]:+.0f}B` @ `$300–500B` AUM)" if fb21 is not None else ""
                d10_line = (
                    f"\n> - **10D / 21D Allocation Path (if current 5D RV persists):** "
                    f"T+10 `{_f(vc_details.get('delta_10d_pp'), '+.1f', 'pp')}` "
                    f"(calm `{_f(vc_details.get('delta_10d_calm_pp'), '+.1f', 'pp')}` / active `{_f(vc_details.get('delta_10d_active_pp'), '+.1f', 'pp')}`) · "
                    f"T+21 `{_f(vc_details.get('delta_21d_pp'), '+.1f', 'pp')}`{b_txt} "
                    f"(calm `{_f(vc_details.get('delta_21d_calm_pp'), '+.1f', 'pp')}` / active `{_f(vc_details.get('delta_21d_active_pp'), '+.1f', 'pp')}`)"
                )
            lines.append("")
            lines.append(
                f"> **SPY 21D Vol-Control Shock-Day Roll-Off Calendar (As of `{spy_ohlcv['as_of']}`, C2C RV 5D/10D/21D/63D = "
                f"`{_f(spy_ohlcv.get('rv_5d'), '.1f')}% / {_f(spy_ohlcv.get('rv_10d'), '.1f')}% / {_f(spy_ohlcv.get('rv_21d'), '.1f')}% / {_f(spy_ohlcv.get('rv_63d'), '.1f')}%`{ewma_s}):**\n"
                f"> - **Dropping out T+1..T+5 (RMS `{_f(spy_ohlcv.get('rolloff_5d_rms'), '.1f')}%`):** {ro_items}\n"
                f"> - **5D Allocation Path Sensitivity:** @ current 5D RV (`{_f(vc_details['delta_5d_pp'], '+.1f', 'pp')}`) · "
                f"@ calm ±0.5%/d (`{_f(vc_details['delta_5d_calm_pp'], '+.1f', 'pp')}`) · "
                f"@ active ±1.0%/d (`{_f(vc_details['delta_5d_active_pp'], '+.1f', 'pp')}`){d10_line}\n"
                f"> - **Trapped Shocks Still Inside 21D Window (`|r| >= 1.5%`, unlocking later):** {locked_s}"
            )
    else:
        lines.append("_ETF CTA data temporarily unavailable._")
    lines.append("")
    return lines


def _render_pos_vol_and_options(
    ctx: PositioningReportContext,
    deps: PositioningRenderDeps,
) -> list[str]:
    _fmt_pct_rank = deps.fmt_pct_rank
    vix, vix1d, vix9d, vix3m, vix6m, vix1y = ctx.vix, ctx.vix1d, ctx.vix9d, ctx.vix3m, ctx.vix6m, ctx.vix1y
    vix_ratio, vix_pct_1y, term_label = ctx.vix_ratio, ctx.vix_pct_1y, ctx.term_label
    disp, options_stats, tauric_options = ctx.disp, ctx.options_stats, ctx.tauric_options
    tauric_move, tauric_vts = ctx.tauric_move, ctx.tauric_vts
    # Section 2: Dispersion, Options Put/Call, Options Walls & Cross-Asset Volatility Microstructure
    lines: list[str] = [
        "### 2. Volatility Microstructure, Dispersion Pinch, Options Walls & Cross-Asset Vol",
        "| Metric / Ratio | Spot | 5D Avg / Benchmark | 1Y Pct / OI Skew | Institutional Microstructure Read |",
        "| :--- | ---: | ---: | ---: | :--- |",
    ]
    if vix is not None:
        lines.append(
            f"| **CBOE Vol Curve (`1D / 9D / 30D / 3M / 6M / 1Y`)** | {_f(vix1d, '.2f')} / {_f(vix9d, '.2f')} / **{vix:.2f}** / {_f(vix3m, '.2f')} / {_f(vix6m, '.2f')} / {_f(vix1y, '.2f')} | VIX/3M **{_f(vix_ratio, '.3f')}** | {_fmt_pct_rank(vix_pct_1y)} pct | {term_label}; front carry {'steep' if (vix_ratio or 1) < 0.85 else 'moderate'} |"
        )
    if disp["cor1m"] is not None or disp["dspx"] is not None:
        cor_curve = f"3M {_f(disp['cor3m'], '.1f', '%')}"
        if disp["cor6m"] is not None or disp["cor1y"] is not None:
            cor_curve += f" / 6M {_f(disp['cor6m'], '.1f', '%')} / 1Y {_f(disp['cor1y'], '.1f', '%')}"
        vixeq_s = f" · VIXEQ {_f(disp['vixeq'], '.1f')}" if disp["vixeq"] is not None else ""
        lines.append(
            f"| **Implied Correlation & Dispersion (`COR1M` / `DSPX`)** | **{_f(disp['cor1m'], '.1f', '%')}** / **{_f(disp['dspx'], '.1f')}** | {cor_curve} · DSPX−VIX **{_f(disp['disp_spread'], '+.1f')}**{vixeq_s} | COR1M {_fmt_pct_rank(disp['cor1m_pct'])} pct | {disp['read']} |"
        )
    vsig = ctx.vol_signals or {}
    vdiv = vsig.get("vol_div") or {}
    vdiv_regime = str(vdiv.get("regime") or disp.get("vol_divergence_regime") or "NORMAL")
    vdiv_note = str(vdiv.get("note") or disp.get("vol_divergence_note") or "")
    if disp["vxn"] is not None or disp["rvx"] is not None:
        pct_bits: list[str] = []
        if disp.get("vxn_spread_pct") is not None:
            pct_bits.append(f"VXN−VIX {_fmt_pct_rank(disp['vxn_spread_pct'])}")
        if disp.get("rvx_spread_pct") is not None:
            pct_bits.append(f"RVX−VIX {_fmt_pct_rank(disp['rvx_spread_pct'])}")
        pct_cell = " · ".join(pct_bits) if pct_bits else "—"
        reg_prefix = f"**`{vdiv_regime}`** — " if vdiv_regime != "NORMAL" else ""
        lines.append(
            f"| **Cross-Index Equity Vol (`VXN` Nasdaq / `RVX` Russell)** | **{_f(disp['vxn'], '.2f')}** / **{_f(disp['rvx'], '.2f')}** | vs VIX: **{_f(disp['vxn_spread'], '+.2f')}** / **{_f(disp['rvx_spread'], '+.2f')}** | {pct_cell} | {reg_prefix}{vdiv_note or ('Tech/AI vol premium elevated over S&P' if (disp['vxn_spread'] or 0) >= 4.5 else 'Normal cross-index vol spread')} |"
        )
    if disp["vxtlt"] is not None or disp["gvz"] is not None or disp["ovx"] is not None:
        xvol_notes: list[str] = []
        if disp["vxtlt"] is not None and disp["vxtlt"] >= 15.5:
            xvol_notes.append("**Duration vol elevated (`VXTLT >= 15.5`)** — risk-parity & long-duration growth headwind")
        if disp.get("ovx_alert"):
            xvol_notes.append(f"**Energy/geopolitical vol shock (`OVX` {_fmt_pct_rank(disp['ovx_pct'])} 1Y >= 90th)** — inflation/margin alert")
        xvol_read = " · ".join(xvol_notes) if xvol_notes else "Cross-asset bond/gold/oil implied vol contained"
        lines.append(
            f"| **Cross-Asset Implied Vol (`VXTLT` / `GVZ` / `OVX`)** | **{_f(disp['vxtlt'], '.2f')}** / **{_f(disp['gvz'], '.2f')}** / **{_f(disp['ovx'], '.2f')}** | Bond / Gold / Oil Vol | VXTLT {_fmt_pct_rank(disp['vxtlt_pct'])} · GVZ {_fmt_pct_rank(disp['gvz_pct'])} · OVX {_fmt_pct_rank(disp['ovx_pct'])} | {xvol_read} |"
        )
    sv_spy = vsig.get("spot_vol_spy") or {}
    sv_qqq = vsig.get("spot_vol_qqq") or {}
    spy_sk25 = vsig.get("spy_skew_25d")
    qqq_sk25 = vsig.get("qqq_skew_25d")
    if (
        sv_spy.get("rate_pct") is not None
        or sv_qqq.get("rate_pct") is not None
        or spy_sk25 is not None
        or qqq_sk25 is not None
    ):
        def _fmt_suvu(lbl: str, rec: dict[str, Any]) -> str:
            if rec.get("rate_pct") is None:
                return f"{lbl} —"
            p_s = f", {_fmt_pct_rank(rec['pct_1y'])} 1Y" if rec.get("pct_1y") is not None else ""
            b_s = " ⚡burst" if rec.get("latest_burst") else ""
            return f"{lbl} **{rec['rate_pct']:.0f}%** ({rec.get('up_vol_up_days', 0)}/{rec.get('up_days', 0)}{p_s}){b_s}"

        spot_cell = f"{_fmt_suvu('SPY', sv_spy)} · {_fmt_suvu('QQQ', sv_qqq)}"
        sk_parts: list[str] = []
        if spy_sk25 is not None:
            sp = f" ({_fmt_pct_rank(vsig['spy_skew_25d_pct'])})" if vsig.get("spy_skew_25d_pct") is not None else ""
            sk_parts.append(f"SPY **{spy_sk25:+.1f}**{sp}")
        if qqq_sk25 is not None:
            qp = f" ({_fmt_pct_rank(vsig['qqq_skew_25d_pct'])})" if vsig.get("qqq_skew_25d_pct") is not None else ""
            sk_parts.append(f"QQQ **{qqq_sk25:+.1f}**{qp}")
        if sk_parts:
            exp_tag = vsig.get("spy_skew_25d_expiry") or vsig.get("qqq_skew_25d_expiry") or ""
            exp_s = f" (`{exp_tag}`)" if exp_tag else ""
            bench_cell = f"25Δ Put−Call: {' / '.join(sk_parts)} pts{exp_s}"
        else:
            bench_cell = f"CBOE SKEW fallback ({_fmt_pct_rank(ctx.skew_pct_1y)} 1Y)"
        diff_sk = vdiv.get("skew_25d_diff")
        pct_cell = f"QQQ−SPY 25Δ **{diff_sk:+.1f}** pts" if diff_sk is not None else ("25Δ pct calibrating (<60d)" if sk_parts else "—")
        suvu_read = (
            "**Spot-Up / Vol-Up Call Chase active** — upside call bidding; favor zero-cost collars or cheap downside put spreads (unsigned EOD chain)"
            if vsig.get("spot_up_vol_up_active")
            else "Normal spot-vol correlation & unsigned EOD 25Δ IV skew"
        )
        lines.append(
            f"| **Spot-Up / Vol-Up (`42D`) & `25Δ` Skew** | {spot_cell} | {bench_cell} | {pct_cell} | {suvu_read} |"
        )
    if options_stats.get("equity_pc") is not None:
        lines.append(
            f"| **Single-Stock Equity Options Put/Call** | **{options_stats['equity_pc']:.2f}** | 5D Avg **{_f(options_stats.get('equity_pc_5d'), '.2f')}** | Eq OI P/C {_f(options_stats.get('eq_oi_pc'), '.2f')} | {'Speculative call chasing (<0.50)' if options_stats['equity_pc'] < 0.50 else ('Retail put fear (>0.80)' if options_stats['equity_pc'] > 0.80 else 'Neutral single-stock flow')} |"
        )
        lines.append(
            f"| **Index (`SPX`) vs. Equity Put/Call Divergence** | **{_f(options_stats.get('spx_pc'), '.2f')}** (Gap **{_f(options_stats.get('inst_retail_gap'), '+.2f')}**) | 5D Avg **{_f(options_stats.get('spx_pc_5d'), '.2f')}** (Gap {_f(options_stats.get('inst_retail_gap_5d'), '+.2f')}) | SPX OI P/C **{_f(options_stats.get('spx_oi_pc'), '.2f')}** ({options_stats.get('spx_oi_m', 0):.1f}M OI) | {options_stats['read']} |"
        )
        lines.append(
            f"| **VIX Options Put/Call & Upside Tail OI** | **{_f(options_stats.get('vix_pc'), '.2f')}** | 5D Avg **{_f(options_stats.get('vix_pc_5d'), '.2f')}** | Call/Put OI **{_f(options_stats.get('vix_oi_cp'), '.2f', 'x')}** ({options_stats.get('vix_oi_m', 0):.1f}M OI) | {'Heavy institutional VIX call inventory (>2.0x Call/Put OI)' if (options_stats.get('vix_oi_cp') or 0) >= 2.0 else 'Normal VIX options positioning'} |"
        )
    for sym in ("SPY", "QQQ"):
        op = tauric_options.get(sym)
        if not op:
            continue
        gex_v = op.get("near_gex_m")
        gex_lbl = f"OI-GEX **{'+' if gex_v >= 0 else '-'}${abs(gex_v):,.0f}M/1%**" if gex_v is not None else "OI-GEX —"
        lines.append(
            f"| **`{sym}` Options OI Walls & Pin (Tauric)** | CW **${_f(op.get('call_wall'), '.0f')}** / PW **${_f(op.get('put_wall'), '.0f')}** | MaxPain **${_f(op.get('max_pain'), '.0f')}** ({_f(op.get('max_pain_dist_pct'), '+.1f', '%')}) · Exp `{op.get('nearest_expiry') or '—'}` | NearExp **{_f(op.get('nearest_vol_share_pct'), '.1f', '%')}** vol · {gex_lbl} | Unsigned OI-convention walls (CW {_f(op.get('call_wall_dist_pct'), '+.1f', '%')} / PW {_f(op.get('put_wall_dist_pct'), '+.1f', '%')}); not signed OPRA flow |"
        )
    if tauric_move:
        m_pct_s = f"P{tauric_move['pct_60d']:.0f} (60D)" if tauric_move.get("pct_60d") is not None else "—"
        lines.append(
            f"| **Rates Volatility (`ICE BofA MOVE`)** | **{tauric_move['spot']:.2f}** | 1W {_f(tauric_move.get('chg_1w'), '+.2f')} · 1M {_f(tauric_move.get('chg_1m'), '+.2f')} | {m_pct_s} | {tauric_move['read']} |"
        )
    if tauric_vts and (tauric_vts.get("vix_1y") is not None or tauric_vts.get("vix_live") is not None):
        v1y_gap = (tauric_vts["vix_1y"] - vix) if (tauric_vts.get("vix_1y") is not None and vix is not None) else None
        live_s = (
            f"Live VIX **{_f(tauric_vts.get('vix_live'), '.2f')}** ({tauric_vts.get('vix_live_date', '')})"
            if tauric_vts.get("vix_live") is not None
            else "—"
        )
        lines.append(
            f"| **Long-Dated Vol & Live Check (`VIX1Y`)** | **{_f(tauric_vts.get('vix_1y'), '.2f')}** | vs VIX: **{_f(v1y_gap, '+.2f')}** pts | {live_s} | Structure: `{tauric_vts.get('structure') or 'n/a'}` (slope {_f(tauric_vts.get('slope'), '+.2f')}) |"
        )
    lines.append("")
    return lines


def _render_pos_factors_and_cot(ctx: PositioningReportContext, deps: PositioningRenderDeps) -> list[str]:
    _fmt_pct_rank = deps.fmt_pct_rank
    factor_rows, spy_row, ief_row = ctx.factor_rows, ctx.spy_row, ctx.ief_row
    tauric_ohlcv, tauric_credit, cot_rows = ctx.tauric_ohlcv, ctx.tauric_credit, ctx.cot_rows
    sphb_splv_1w, sphb_splv_1m = ctx.sphb_splv_1w, ctx.sphb_splv_1m
    iwf_iwd_1w, iwf_iwd_1m = ctx.iwf_iwd_1w, ctx.iwf_iwd_1m
    # Section 3: Factor Crowding, Breadth & Macro Liquidity Tape
    lines: list[str] = ["### 3. Factor Crowding, Style Rotation, Market Breadth & Macro Liquidity Tape"]
    if factor_rows:
        lines.append("| Ticker | Factor / Proxy | Price (1W / 1M / YTD) | vs 50 / 200-DMA | 1W / 1M RV | Desk Signal |")
        lines.append("| :--- | :--- | :--- | :--- | ---: | :--- |")
        spy_1m = spy_row["metrics"]["perf_1m"] if spy_row else None
        ief_1m = ief_row["metrics"]["perf_1m"] if ief_row else None
        for r in factor_rows:
            p = r["pos"]
            m = r["metrics"]
            oh = tauric_ohlcv.get(r["ticker"])
            px_str = f"${m['price']:.2f}" if m["price"] is not None else "—"
            perf_str = f"{p.get('Perf Week', '—')} / {p.get('Perf Month', '—')} / {p.get('Perf YTD', '—')}"
            sma_str = f"{p.get('SMA50', '—')} / {p.get('SMA200', '—')}"
            if oh and oh.get("rv_5d") is not None and oh.get("rv_21d") is not None:
                rv_str = f"{oh['rv_5d']:.1f}% / {oh['rv_21d']:.1f}% *(C2C)*"
            else:
                rv_str = (
                    f"{m['rv_1w_est']:.1f}% / {m['rv_1m_est']:.1f}%"
                    if (m["rv_1w_est"] is not None and m["rv_1m_est"] is not None)
                    else "—"
                )
            sig = r["role"]
            if r["ticker"] == "RSP" and m["perf_1m"] is not None and spy_1m is not None:
                spread = m["perf_1m"] - spy_1m
                sig = f"Breadth vs SPY 1M: **{spread:+.2f}%** ({'Broadening' if spread >= 0 else 'Narrow mega-cap'})"
            elif r["ticker"] == "SPHB" and sphb_splv_1w is not None:
                sig = f"High-Beta vs Low-Vol: 1W **{sphb_splv_1w:+.2f}%** · 1M **{_f(sphb_splv_1m, '+.2f', '%')}** ({'Beta rolling over 1W' if sphb_splv_1w < -1.0 else 'Beta bid intact'})"
            elif r["ticker"] == "IWF" and iwf_iwd_1w is not None:
                sig = f"Growth vs Value: 1W **{iwf_iwd_1w:+.2f}%** · 1M **{_f(iwf_iwd_1m, '+.2f', '%')}** ({'Duration headwind vs Value' if (m['sma200'] or 0) < 0 else 'Growth leading'})"
            elif r["ticker"] == "HYG" and m["perf_1m"] is not None and ief_1m is not None:
                spread = m["perf_1m"] - ief_1m
                sig = f"HYG-IEF 1M (BB/B-weighted): **{spread:+.2f}%** ({'Risk-on higher-quality HY' if spread >= 0 else 'Credit lagging rates'})"
            elif r["ticker"] in ("SMH", "MTUM") and m["sma200"] is not None:
                sig = (
                    f"{r['role']} — **Below 200D ({m['sma200']:+.1f}%): factor unwind active**"
                    if m["sma200"] <= -5.0
                    else (f"{r['role']} — Healthy uptrend" if m["sma200"] > 0 else f"{r['role']} — Watch 200D test")
                )
            elif r["ticker"] == "UUP" and m["sma200"] is not None:
                sig = (
                    f"USD strong ({m['sma200']:+.1f}% vs 200D) — tighter global liquidity"
                    if m["sma200"] >= 2.0
                    else "USD contained — supportive liquidity"
                )
            elif r["ticker"] == "FXY" and m["sma200"] is not None:
                sig = (
                    f"Yen weak ({m['sma200']:+.1f}% vs 200D, RSI {_f(m.get('rsi'), '.0f')}) — carry trade extended"
                    if m["sma200"] <= -1.5
                    else "Yen firming — watch carry unwind pressure on tech beta"
                )
            lines.append(
                f"| **`{r['ticker']}`** | {r['label']} | **{px_str}** ({perf_str}) | {sma_str} | {rv_str} | {sig} |"
            )
    else:
        lines.append("_Factor & breadth tape temporarily unavailable._")

    mi = ctx.market_internals or {}
    mi_br = mi.get("breadth") or {}
    mi_rot = mi.get("rsp_qqq") or {}
    mi_er = mi.get("kaufman") or {}
    mi_ct = mi.get("containment") or {}
    has_mi = any(
        [
            mi_br.get("state") not in (None, "", "UNAVAILABLE"),
            mi_rot.get("ratio") is not None or mi.get("rsp_qqq_1m") is not None,
            mi_er.get("er_21d") is not None,
            mi_ct.get("state") not in (None, "", "UNAVAILABLE") or mi.get("igv_1m") is not None,
        ]
    )
    if has_mi:
        lines.append("")
        lines.append("#### 3.1 Market Internals: Rotational vs. Systemic Breadth, Kaufman Efficiency & Factor Containment")
        lines.append("| Internals Module | Live Signal | Benchmark / Context | Diagnostic Verdict |")
        lines.append("| :--- | :--- | :--- | :--- |")
        if mi_br.get("state") not in (None, "", "UNAVAILABLE"):
            br_live_bits: list[str] = []
            if mi_br.get("rsp_spy_1d") is not None:
                br_live_bits.append(f"RSP−SPY 1D **{mi_br['rsp_spy_1d']:+.2f}%**")
            if mi_br.get("cyc_def_1d") is not None:
                br_live_bits.append(f"Cyclicals−Defensives 1D **{mi_br['cyc_def_1d']:+.2f}%** (1M {_f(mi_br.get('cyc_def_1m'), '+.2f', '%')})")
            br_ctx_bits: list[str] = []
            if mi_br.get("pct_above_50d") is not None:
                br_ctx_bits.append(f">50D **{mi_br['above_50d_count']}/{mi_br['above_50d_total']}** ({mi_br['pct_above_50d']:.0f}%)")
            if mi_br.get("pct_above_200d") is not None:
                br_ctx_bits.append(f">200D **{mi_br['above_200d_count']}/{mi_br['above_200d_total']}** ({mi_br['pct_above_200d']:.0f}%)")
            if mi_br.get("leaders_1d"):
                br_ctx_bits.append("Lead: " + ", ".join(f"`{t}` {v:+.1f}%" for t, v in mi_br["leaders_1d"]))
            if mi_br.get("laggards_1d"):
                br_ctx_bits.append("Lag: " + ", ".join(f"`{t}` {v:+.1f}%" for t, v in mi_br["laggards_1d"]))
            lines.append(
                f"| **Rotational Breadth (`RSP−SPY` & Sectors)** | {' · '.join(br_live_bits) or '—'} | {' · '.join(br_ctx_bits) or '—'} | **`{mi_br['state']}`** — {mi_br.get('note', '')} |"
            )
        if mi_rot.get("ratio") is not None:
            rot_p = f"{_fmt_pct_rank(mi_rot['pct_1y'])} 1Y" if mi_rot.get("pct_1y") is not None else "—"
            lines.append(
                f"| **Equal-Weight vs. Tech (`RSP / QQQ`)** | Ratio **{mi_rot['ratio']:.4f}** · RSI(14) **{_f(mi_rot.get('rsi_14'), '.1f')}** | vs 200D **{_f(mi_rot.get('ma200_dist_pct'), '+.2f', '%')}** · 5D {_f(mi_rot.get('chg_5d_pct'), '+.1f', '%')} / 21D {_f(mi_rot.get('chg_21d_pct'), '+.1f', '%')} · {rot_p} | **`{mi_rot['state']}`** |"
            )
        elif mi.get("rsp_qqq_1m") is not None or mi.get("rsp_qqq_1w") is not None:
            lines.append(
                f"| **Equal-Weight vs. Tech (`RSP − QQQ`)** | 1W **{_f(mi.get('rsp_qqq_1w'), '+.2f', '%')}** · 1M **{_f(mi.get('rsp_qqq_1m'), '+.2f', '%')}** | Finviz spread fallback (Tauric OHLCV unset) | Zero-key rotation context |"
            )
        if mi_er.get("er_21d") is not None:
            er_p = f"{_fmt_pct_rank(mi_er['er_21d_pct_1y'])} 1Y" if mi_er.get("er_21d_pct_1y") is not None else "—"
            lines.append(
                f"| **`SPY` Kaufman Efficiency (`ER21`) & Calm** | ER21 **{mi_er['er_21d']:.3f}** ({er_p}) | Calm `<1%`: **{mi_er.get('calm_streak_days', 0)}d** · Since `-1%`: **{mi_er.get('days_since_1pct_drop', 0)}d** · Since `±2%`: **{mi_er.get('days_since_2pct_move', 0)}d** | **`{mi_er['state']}`** |"
            )
        if mi_ct.get("factors"):
            f_bits: list[str] = []
            sh_bits: list[str] = []
            for sym, f_rec in mi_ct["factors"].items():
                f_bits.append(f"`{sym}` 5D **{_f(f_rec.get('ret_5d'), '+.1f', '%')}** / 21D **{_f(f_rec.get('ret_21d'), '+.1f', '%')}**")
                if f_rec.get("shock_days_60d"):
                    sh_bits.append(f"`{sym}<=-2.5%` ({f_rec['shock_days_60d']}d): SPY avg **{_f(f_rec.get('avg_index_on_shock_pct'), '+.2f', '%')}**")
            spy_ref = f"SPY 5D {_f(mi_ct.get('index_ret_5d'), '+.1f', '%')} / 21D {_f(mi_ct.get('index_ret_21d'), '+.1f', '%')}"
            sh_ctx = f"{spy_ref}" + (f" · {' ; '.join(sh_bits)}" if sh_bits else "")
            lines.append(
                f"| **Factor-Shock Containment (`SMH`/`IGV`)** | {' · '.join(f_bits)} | {sh_ctx} | **`{mi_ct['state']}`** |"
            )
        elif mi.get("igv_1m") is not None or mi.get("igv_sma200") is not None:
            lines.append(
                f"| **Software Factor Proxy (`IGV`)** | 1M **{_f(mi.get('igv_1m'), '+.2f', '%')}** · vs 200D **{_f(mi.get('igv_sma200'), '+.2f', '%')}** | Finviz snapshot (Tauric OHLCV unset) | AI software beta context |"
            )

    if tauric_credit:
        tiers_s = " · ".join(
            f"`{t}` **{tauric_credit['ladder_bp'][t]:,.0f} bp**"
            for t in ("AAA", "AA", "A", "BBB", "BB", "B", "CCC")
            if t in tauric_credit["ladder_bp"]
        )
        ccc_bb_s = f" · `CCC−BB` **{tauric_credit['ccc_bb_bp']:+,.0f} bp**" if tauric_credit.get("ccc_bb_bp") is not None else ""
        lines.append(
            f"> **Corporate Credit OAS Ladder ({tauric_credit.get('date') or 'latest'}, Tauric):** {tiers_s}{ccc_bb_s} — {tauric_credit['read']}"
        )
    lines.append("")

    # Section 4: CFTC COT
    lines.append("### 4. CFTC Commitment of Traders (TFF — Leveraged Funds, Asset Managers & Dealers)")
    if cot_rows:
        lines.append("| Contract | Market | Date | Lev Funds Net | 1W Chg | 4W Chg (% OI) | % OI | Lev 52W Pct (Z) | Asset Mgrs Net (52W) | Dealer Net | Context / Caveat |")
        lines.append("| :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- |")
        for c in cot_rows:
            w1 = f"{c['lev_wow']:+,}" if c["lev_wow"] is not None else "—"
            if c["lev_4w"] is not None:
                w4_oi = f" ({c['lev_4w_pct_oi']:+.1f}%)" if c.get("lev_4w_pct_oi") is not None else ""
                w4 = f"{c['lev_4w']:+,}{w4_oi}"
            else:
                w4 = "—"
            z_s = f" ({c['lev_zscore']:+.1f}σ)" if c.get("lev_zscore") is not None else ""
            pct_s = f"**{c['lev_52w_pct']:.0f}%**{z_s}" if c.get("lev_52w_pct") is not None else "—"
            am_pct_s = f" ({c['am_52w_pct']:.0f}%)" if c.get("am_52w_pct") is not None else ""
            d_net_s = f"{c['dealer_net']:+,}" if c.get("dealer_net") is not None else "—"
            lines.append(
                f"| **`{c['symbol']}`** | {c['name']} | {c['date']} | **{c['lev_net']:+,}** | {w1} | {w4} | {c['lev_pct_oi']:+.1f}% | {pct_s} | {c['am_net']:+,}{am_pct_s} | {d_net_s} | {c['caveat']} |"
            )
        lines.append("")
        lines.append("_Note: CFTC COT is published Fridays for Tuesday close (shifted on US holiday weeks; 3–5d lag; rows >14d old are auto-excluded from Scorecard Signal 8). Short `ZN`/`ES` Lev Funds offsetting Asset Mgr longs reflect cash-futures basis/hedge books rather than pure directional bearishness; `VIX` (`1170E1`) tracks short-vol squeeze risk and `JPY` (`097741`) tracks carry-funding vulnerability._")
    else:
        lines.append("_CFTC COT data temporarily unavailable._")
    lines.append("")
    return lines


def _render_pos_calendar_and_tail(
    *,
    now_utc: dt.datetime,
    spy_rel_vol: float | None,
    smh_sma200: float | None,
    cross_context: dict[str, Any],
    tauric_move: dict[str, Any] | None,
    disp: dict[str, Any],
    resolved_states: dict[str, dict[str, Any]],
    deps: PositioningRenderDeps,
    spy_qtd_pct: float | None = None,
    tlt_qtd_pct: float | None = None,
) -> list[str]:
    # Section 5: Mechanical Flow Calendar & Watchlist Transmission
    cal_flags = deps.compute_mechanical_calendar(
        deps.us_market_date(now_utc),
        spy_rel_vol=spy_rel_vol,
        spy_qtd_pct=spy_qtd_pct,
        tlt_qtd_pct=tlt_qtd_pct,
    )
    lines: list[str] = ["### 5. Mechanical Flow Calendar & Active Watchlist Transmission (`NBIS`, `BE`, `EROC`, `RKT`)"]
    for title, desc in cal_flags:
        lines.append(f"- **{title}:** {desc}")
    lines.append(
        f"- **Active Book Read-Across:** High-beta AI/power names (`NBIS`, `BE`) carry ~1.8–2.5x sensitivity to `SMH` ({_f(smh_sma200, '+.1f', '%')} vs 200D) and `ORCL`/`CRWV` 5Y CDS ({_f(cross_context.get('orcl_cds'), '.0f')}/{_f(cross_context.get('crwv_cds'), '.0f')} bp); rate-sensitive housing (`RKT`) is governed by 10Y Real Yield ({_f(cross_context.get('real_10y'), '.2f', '%')}) and duration vol (`MOVE` {_f(tauric_move['spot'] if tauric_move else None, '.1f')} / `VXTLT` {_f(disp['vxtlt'], '.1f')}); high-beta AI power/grid equipment (`BE`, `EROC`) carries elevated `SMH`/`MTUM` beta and drawdown sensitivity when momentum pods unwind."
    )
    lines.append("")

    # Section 6: Feed Provenance & Health
    lines.extend(
        render_feed_provenance_markdown(
            resolved_states,
            preferred_order=deps.feed_provenance_order,
            heading="### 6. Feed Provenance & Health",
        )
        .rstrip("\n")
        .splitlines()
    )
    lines.append("")

    # Section 7: Explicit Free-vs-Paid Coverage Boundary
    lines.extend(deps.build_coverage_boundary())
    lines.append("")
    lines.append("---")
    lines.append("_Automated daily monitor via GitHub Actions (`scripts/monitors/monitor_positioning.py`, **Logic v2** — level/flow regime split, vol-cluster cap, TSMOM primary, percentile thresholds, 21D Vol-Control pipeline, holiday-adjusted calendar). Sources: CBOE Official Index CSVs (`VIX1D`/`VIX9D`/`VIX`/`VIX3M`/`VIX6M`/`VIX1Y`/`VVIX`/`SKEW`/`COR1M`/`COR3M`/`COR6M`/`COR1Y`/`DSPX`/`VIXEQ`/`VXN`/`RVX`/`VXTLT`/`GVZ`/`OVX`), CBOE Daily Options Market Statistics, Finviz ETF Screener, CFTC TFF (`gpe5-46if`), optional Tauric API (`OHLCV`/`Options Walls`/`MOVE`/`OAS`/`Live VIX`), and local FedWatch / AI-Credit CSV cross-links. Not investment advice._")
    return lines


def render_positioning_markdown(
    ctx: PositioningReportContext,
    deps: PositioningRenderDeps,
    *,
    cta_rows: list[dict[str, Any]],
    shock_rows: list[dict[str, Any]],
    now_utc: dt.datetime,
    spy_rel_vol: float | None,
    resolved_states: dict[str, dict[str, Any]],
) -> str:
    """Assemble the complete Systematic Flows & Positioning Markdown briefing from pre-computed analytics."""
    lines: list[str] = []
    lines.extend(_render_pos_exec_and_scorecard(ctx, deps))
    lines.extend(
        _render_pos_cta_and_shock(
            cta_rows=cta_rows,
            tauric_ohlcv=ctx.tauric_ohlcv,
            shock_rows=shock_rows,
            spy_ohlcv=ctx.spy_ohlcv,
            vc_details=ctx.vc_details,
        )
    )
    lines.extend(_render_pos_vol_and_options(ctx, deps))
    lines.extend(_render_pos_factors_and_cot(ctx, deps))
    tlt_oh = ctx.tauric_ohlcv.get("TLT") or {}
    lines.extend(
        _render_pos_calendar_and_tail(
            now_utc=now_utc,
            spy_rel_vol=spy_rel_vol,
            smh_sma200=ctx.smh_sma200,
            cross_context=ctx.cross_context,
            tauric_move=ctx.tauric_move,
            disp=ctx.disp,
            resolved_states=resolved_states,
            deps=deps,
            spy_qtd_pct=ctx.spy_ohlcv.get("qtd_ret_pct") if ctx.spy_ohlcv else None,
            tlt_qtd_pct=tlt_oh.get("qtd_ret_pct"),
        )
    )
    return "\n".join(lines) + "\n"
