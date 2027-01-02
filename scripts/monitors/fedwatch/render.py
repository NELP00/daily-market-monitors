"""Presentation renderers (SVG yield-curve chart & Markdown briefing) for FedWatch Monitor.

Extracted from ``scripts/monitors/monitor_fedwatch.py`` for Single Responsibility (SRP) and
Dependency Inversion (DIP): transmission-tape metadata is injected via ``FedWatchRenderDeps``
so this module has zero circular imports back into the monitor script.
"""

from __future__ import annotations

import datetime as dt
import math
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from scripts.common.core_analysis.parsing import parse_float as _common_parse_float
from scripts.common.core_analysis.time_utils import HKT
from scripts.common.io.svg import render_svg_document


def _parse_float(val: Any) -> float | None:
    return _common_parse_float(val, strip_tokens=(",", "$", "%"))


@dataclass(frozen=True)
class FedWatchRenderDeps:
    """Injected rates-transmission universe metadata keeping rendering acyclic."""

    rates_etfs: Sequence[tuple[str, str, str]]
    rates_stocks: Sequence[tuple[str, str, str]]


def render_rates_svg(series_60d: list[dict[str, Any]], out_path: Path) -> None:
    """Render a clean dual-panel dark-theme SVG: Top = 2Y vs 10Y Nominal, Bottom = 10Y Real vs 10Y Breakeven."""
    pts = [p for p in series_60d if p.get("us10y") is not None][-60:]
    if len(pts) < 2:
        return

    w, h = 840, 440
    pad_l, pad_r = 56, 28
    pw = w - pad_l - pad_r

    def _panel(
        y_top: int,
        ph: int,
        title: str,
        s1_key: str,
        s1_lbl: str,
        s1_col: str,
        s2_key: str,
        s2_lbl: str,
        s2_col: str,
        s2_dash: str = "",
    ) -> list[str]:
        vals = [p[k] for p in pts for k in (s1_key, s2_key) if p.get(k) is not None]
        if not vals:
            return []
        lo = math.floor((min(vals) - 0.15) * 4.0) / 4.0
        hi = math.ceil((max(vals) + 0.15) * 4.0) / 4.0
        if hi <= lo:
            hi = lo + 0.5

        def sx(i: int) -> float:
            return pad_l + (i / (len(pts) - 1)) * pw

        def sy(v: float) -> float:
            return y_top + ph - ((v - lo) / (hi - lo)) * ph

        p1 = " ".join(f"{sx(i):.1f},{sy(p[s1_key]):.1f}" for i, p in enumerate(pts) if p.get(s1_key) is not None)
        p2 = " ".join(f"{sx(i):.1f},{sy(p[s2_key]):.1f}" for i, p in enumerate(pts) if p.get(s2_key) is not None)
        l1 = next((p[s1_key] for p in reversed(pts) if p.get(s1_key) is not None), None)
        l2 = next((p[s2_key] for p in reversed(pts) if p.get(s2_key) is not None), None)

        els: list[str] = [
            f'<text x="{pad_l}" y="{y_top - 12}" fill="#f8fafc" font-family="system-ui, sans-serif" font-size="13" font-weight="700">{title}</text>',
            f'<circle cx="{w - 245}" cy="{y_top - 16}" r="4" fill="{s1_col}" />',
            f'<text x="{w - 235}" y="{y_top - 12}" fill="#cbd5e1" font-family="system-ui, sans-serif" font-size="11.5">{s1_lbl} ({l1:.2f}%)</text>' if l1 is not None else "",
            f'<circle cx="{w - 122}" cy="{y_top - 16}" r="4" fill="{s2_col}" />',
            f'<text x="{w - 112}" y="{y_top - 12}" fill="#cbd5e1" font-family="system-ui, sans-serif" font-size="11.5">{s2_lbl} ({l2:.2f}%)</text>' if l2 is not None else "",
        ]
        for step in range(4):
            val = lo + (hi - lo) * (step / 3.0)
            yy = sy(val)
            els.append(f'<line x1="{pad_l}" y1="{yy:.1f}" x2="{w - pad_r}" y2="{yy:.1f}" stroke="#1e293b" stroke-width="1" />')
            els.append(f'<text x="{pad_l - 8}" y="{yy + 4:.1f}" fill="#94a3b8" font-size="10.5" text-anchor="end">{val:.2f}%</text>')
        dash_attr = f' stroke-dasharray="{s2_dash}"' if s2_dash else ""
        if p2:
            els.append(f'<polyline fill="none" stroke="{s2_col}" stroke-width="2.1"{dash_attr} points="{p2}" />')
        if p1:
            els.append(f'<polyline fill="none" stroke="{s1_col}" stroke-width="2.5" points="{p1}" />')
        return els

    top_els = _panel(44, 150, f"US Treasury Nominal Curve (60D): 10Y vs. 2Y ({pts[-1]['date']})", "us10y", "10Y UST", "#38bdf8", "us2y", "2Y UST", "#a78bfa", "5,4")
    bot_els = _panel(248, 150, "10Y Yield Decomposition: Real Yield (TIPS) vs. Breakeven Inflation", "real_10y", "10Y Real", "#f97316", "be_10y", "10Y BE", "#34d399", "")

    x_ticks: list[str] = []
    for idx in sorted({0, len(pts) // 3, (2 * len(pts)) // 3, len(pts) - 1}):
        xx = pad_l + (idx / (len(pts) - 1)) * pw
        x_ticks.append(f'<text x="{xx:.1f}" y="{h - 14}" fill="#94a3b8" font-size="10.5" text-anchor="middle">{pts[idx]["date"][5:]}</text>')

    els = [f'<line x1="{pad_l}" y1="212" x2="{w - pad_r}" y2="212" stroke="#1e293b" stroke-width="1" />', "".join(top_els), "".join(bot_els), "".join(x_ticks)]
    svg = render_svg_document(w, h, els, background="#0f172a", radius=12)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(svg, encoding="utf-8")



@dataclass(frozen=True)
class FedWatchReportContext:
    """Bundled snapshot inputs for rendering the FedWatch executive briefing table."""

    now_hkt: dt.datetime
    regime: str
    stance: str
    effr: float | None
    t_low: float | None
    t_high: float | None
    sofr: float | None
    sofr_p99: float | None
    sofr_spr: float | None
    rrp_bn: float | None
    implied_terminal: float | None
    peak_cum_bps: float | None
    peak_label: str
    y2: float | None
    y10: float | None
    real10: float | None
    be10: float | None
    fwd5y5y: float | None
    treasury: dict[str, Any] | None
    move_data: dict[str, Any] | None
    chart_url: str
    venue_cmp: dict[str, dict[str, Any]] | None = None
    macro_odds: dict[str, Any] | None = None
    iorb: float | None = None
    repo_stress: dict[str, Any] | None = None
    long_end_fci: dict[str, Any] | None = None


def _format_nfp_k(val: float) -> str:
    return f"{val / 1000.0:+.0f}k"


def _render_macro_odds_executive_row(macro_odds: dict[str, Any] | None) -> str | None:
    if not macro_odds:
        return None
    rec = macro_odds.get("recession")
    cpi_yoy = macro_odds.get("cpi_yoy")
    cpi_mom = macro_odds.get("cpi_mom")
    payrolls = macro_odds.get("payrolls")
    u3 = macro_odds.get("u3")
    if not any((rec, cpi_yoy, cpi_mom, payrolls, u3)):
        return None

    sig_parts: list[str] = []
    read_parts: list[str] = []
    if rec is not None:
        yr_tag = rec.label.split(" ", 1)[0]
        sig_parts.append(f"{yr_tag} Recession **{rec.prob_pct:.1f}%**")
        if not rec.is_liquid:
            read_parts.append(f"Recession book thin ({rec.liquidity_tag} — excluded from regime gate)")
        elif rec.prob_pct >= 45.0:
            read_parts.append("**Elevated recession pricing (`>=45%`)** — flags cuts as recessionary")
        elif rec.prob_pct >= 35.0:
            read_parts.append("**Recession watch (`35–45%`)** — blocks Goldilocks regime")
        else:
            read_parts.append("Recession tail contained (`<35%`)")
    if cpi_yoy is not None and cpi_yoy.summary.implied_median is not None:
        sig_parts.append(f"CPI YoY **{cpi_yoy.summary.implied_median:.2f}%** ({cpi_yoy.period_label})")
        if 3.0 in cpi_yoy.summary.tail_above and cpi_yoy.summary.tail_above[3.0] >= 60.0:
            read_parts.append(f"Sticky inflation (`P(>3%)={cpi_yoy.summary.tail_above[3.0]:.0f}%`)")
    if payrolls is not None and payrolls.summary.implied_median is not None:
        sig_parts.append(f"NFP **{_format_nfp_k(payrolls.summary.implied_median)}** ({payrolls.period_label})")
        if 0.0 in payrolls.summary.tail_below and payrolls.summary.tail_below[0.0] >= 25.0:
            read_parts.append(f"Negative-payrolls risk (`P(<=0)={payrolls.summary.tail_below[0.0]:.0f}%`)")
    if u3 is not None and u3.summary.implied_median is not None:
        sig_parts.append(f"U-3 **{u3.summary.implied_median:.2f}%**")

    if not sig_parts:
        return None
    return f"| **Macro Event Odds (`Kalshi`)** | {' · '.join(sig_parts)} | {' · '.join(read_parts) or 'Next-release implied medians'} |"


def _render_macro_odds_subsection(macro_odds: dict[str, Any] | None) -> list[str]:
    if not macro_odds:
        return []
    rec = macro_odds.get("recession")
    cpi_yoy = macro_odds.get("cpi_yoy")
    cpi_mom = macro_odds.get("cpi_mom")
    payrolls = macro_odds.get("payrolls")
    u3 = macro_odds.get("u3")
    if not any((rec, cpi_yoy, cpi_mom, payrolls, u3)):
        return []

    rows: list[str] = []
    if rec is not None:
        horizon = f"{rec.event_id} _(exp {rec.close_date})_" if rec.close_date else rec.event_id
        gate_note = (
            "Liquid — active in rates regime (`>=45%` recessionary cuts, `>=35%` blocks Goldilocks)"
            if rec.is_liquid
            else "Informational only (below liquidity gate)"
        )
        rows.append(f"| **{rec.label}** | {horizon} | **{rec.prob_pct:.1f}%** | {gate_note} | {rec.liquidity_tag} |")

    def _dist_row(
        title: str,
        snap: Any,
        *,
        fmt_val: Any,
        above_key: float | None = None,
        above_lbl: str = "",
        below_key: float | None = None,
        below_lbl: str = "",
    ) -> str | None:
        if snap is None or snap.summary.implied_median is None:
            return None
        s = snap.summary
        rel = f" _({snap.release_date})_" if snap.release_date else ""
        bits: list[str] = []
        if s.iqr_low is not None and s.iqr_high is not None:
            bits.append(f"IQR {fmt_val(s.iqr_low)} to {fmt_val(s.iqr_high)}")
        if above_key is not None and above_key in s.tail_above:
            bits.append(f"P({above_lbl}): **{s.tail_above[above_key]:.1f}%**")
        if below_key is not None and below_key in s.tail_below:
            bits.append(f"P({below_lbl}): **{s.tail_below[below_key]:.1f}%**")
        return (
            f"| **{title}** | {snap.period_label}{rel} | **{fmt_val(s.implied_median)}** median | "
            f"{' · '.join(bits) or '—'} | {s.liquidity_tag} |"
        )

    for maybe_row in (
        _dist_row("CPI YoY (`KXCPIYOY`)", cpi_yoy, fmt_val=lambda v: f"{v:.2f}%", above_key=3.0, above_lbl=">3.0%"),
        _dist_row("CPI MoM (`KXCPI`)", cpi_mom, fmt_val=lambda v: f"{v:+.2f}%", above_key=0.3, above_lbl=">0.3%"),
        _dist_row("Nonfarm Payrolls (`KXPAYROLLS`)", payrolls, fmt_val=_format_nfp_k, below_key=0.0, below_lbl="<=0"),
        _dist_row("Unemployment U-3 (`KXU3`)", u3, fmt_val=lambda v: f"{v:.2f}%", above_key=4.5, above_lbl=">4.5%"),
    ):
        if maybe_row:
            rows.append(maybe_row)

    if not rows:
        return []
    return [
        "#### Macro Event & Recession Expectations _(Kalshi CFTC-Regulated Exchange)_",
        "| Indicator | Horizon / Release | Implied Signal | IQR / Key Tail | Book Liquidity |",
        "| :--- | :--- | :--- | :--- | :--- |",
        *rows,
        "",
    ]


def _render_executive_snapshot(ctx: FedWatchReportContext) -> list[str]:
    now_hkt, regime, stance = ctx.now_hkt, ctx.regime, ctx.stance
    effr, t_low, t_high = ctx.effr, ctx.t_low, ctx.t_high
    sofr, sofr_p99, sofr_spr, rrp_bn = ctx.sofr, ctx.sofr_p99, ctx.sofr_spr, ctx.rrp_bn
    implied_terminal, peak_cum_bps, peak_label = ctx.implied_terminal, ctx.peak_cum_bps, ctx.peak_label
    y2, y10, real10, be10, fwd5y5y = ctx.y2, ctx.y10, ctx.real10, ctx.be10, ctx.fwd5y5y
    treasury, move_data, chart_url, venue_cmp = ctx.treasury, ctx.move_data, ctx.chart_url, ctx.venue_cmp
    lines: list[str] = [
        f"## FedWatch & US Rates Daily Briefing — {now_hkt.strftime('%Y-%m-%d %H:%M HKT')}",
        "",
        f"**Rates Regime: `{regime}`**",
        f"> **Desk Stance:** {stance}",
    ]
    if venue_cmp:
        div_labels = [c["label"] for c in venue_cmp.values() if c.get("divergent")]
        if div_labels:
            labels_str = ", ".join(div_labels[:4])
            if len(div_labels) > 4:
                labels_str += f" (+{len(div_labels) - 4} more)"
            lines.append(
                f"> **Venue Divergence Alert:** Kalshi vs. Polymarket diverge on {labels_str} — verify against SOFR/OIS curve before sizing rate bets."
            )
    lines.extend([
        "",
        "### Executive Rates & Liquidity Snapshot",
        "| Pillar | Live Signal | Institutional Read |",
        "| :--- | :--- | :--- |",
    ])
    if effr is not None:
        tgt_s = f"Target **{t_low:.2f}%–{t_high:.2f}%**" if (t_low is not None and t_high is not None) else ""
        term_s = (
            f" · Kalshi Peak **{implied_terminal:.2f}%** ({peak_cum_bps:+.0f} bps by {peak_label})"
            if (implied_terminal is not None and peak_cum_bps is not None)
            else ""
        )
        bond_vs_kalshi = ""
        if y2 is not None and implied_terminal is not None:
            diff_bp = (y2 - implied_terminal) * 100.0
            bond_vs_kalshi = (
                f"2Y UST ({y2:.2f}%) prices **{diff_bp:+.0f} bps** vs. Kalshi peak ({'bond market more hawkish / term premium' if diff_bp > 10 else ('bonds more dovish' if diff_bp < -10 else 'aligned')})"
            )
        lines.append(
            f"| **Policy & Terminal Path** | EFFR **{effr:.2f}%** ({tgt_s}){term_s} | {bond_vs_kalshi or 'NY Fed official effective rate'} |"
        )
    if y10 is not None and real10 is not None and be10 is not None:
        f55_s = f" · 5Y5Y Fwd **{fwd5y5y:.2f}%**" if fwd5y5y is not None else ""
        driver = (
            "**Real-yield / term-premium driven** (inflation anchored)"
            if (real10 >= 2.30 and be10 <= 2.40)
            else ("**Inflation-expectations driven**" if be10 >= 2.50 else "Balanced real/inflation mix")
        )
        lines.append(
            f"| **10Y Decomposition** | Nominal **{y10:.2f}%** = Real **{real10:.2f}%** + BE **{be10:.2f}%**{f55_s} | {driver} |"
        )
    if treasury:
        s210 = treasury.get("spread_2s10s")
        s3m10 = treasury.get("spread_3m10y")
        s530 = treasury.get("spread_5s30s")
        parts = []
        if s210 is not None:
            parts.append(f"2s10s **{s210:+.0f} bps**")
        if s3m10 is not None:
            parts.append(f"3M10Y **{s3m10:+.0f} bps**")
        if s530 is not None:
            parts.append(f"5s30s **{s530:+.0f} bps**")
        lines.append(
            f"| **Curve Shape & Regime** | {' · '.join(parts)} | 1M: **{treasury['curve_move_1m']}** (1W: {treasury['curve_move_1w']}) |"
        )
    le_fci = ctx.long_end_fci or {}
    if (
        le_fci.get("us30y") is not None
        or le_fci.get("real30y") is not None
        or le_fci.get("fci_latest") is not None
        or le_fci.get("real10_chg_63d_bp") is not None
    ):
        lf_parts: list[str] = []
        lf_reads: list[str] = []
        if le_fci.get("us30y") is not None:
            r30_s = f" (Real **{le_fci['real30y']:.2f}%**)" if le_fci.get("real30y") is not None else ""
            lf_parts.append(f"30Y **{le_fci['us30y']:.2f}%**{r30_s}")
            if le_fci.get("equity_competition_active"):
                lf_reads.append("**`EQUITY COMPETITION ACTIVE`** (`30Y ≥ 5.0%` or `Real ≥ 2.6%`)")
            elif le_fci.get("long_end_state") == "LONG-END WATCH":
                lf_reads.append("Long-end watch (approaching `5.0%` / `2.6%` real threshold)")
            else:
                lf_reads.append("Long-end competition contained")
        if le_fci.get("fci_latest") is not None:
            d13 = f", 13W **{le_fci['fci_13w_chg']:+.3f}**" if le_fci.get("fci_13w_chg") is not None else ""
            d26 = f" / 26W {le_fci['fci_26w_chg']:+.3f}" if le_fci.get("fci_26w_chg") is not None else ""
            lf_parts.append(f"NFCI **{le_fci['fci_latest']:+.3f}**{d13}{d26}")
        if le_fci.get("real10_chg_63d_bp") is not None:
            r126_s = f" / 126D {le_fci['real10_chg_126d_bp']:+.0f}bp" if le_fci.get("real10_chg_126d_bp") is not None else ""
            lf_parts.append(f"10Y Real Δ 63D **{le_fci['real10_chg_63d_bp']:+.0f}bp**{r126_s}")
        if le_fci.get("fci_impulse_state") and le_fci["fci_impulse_state"] != "UNAVAILABLE":
            lf_reads.append(f"FCI: **`{le_fci['fci_impulse_state']}`**")
        lines.append(
            f"| **Long-End & FCI Impulse** | {' · '.join(lf_parts)} | {' · '.join(lf_reads) or 'Diagnostic context'} |"
        )
    if sofr is not None or rrp_bn is not None:
        p_parts = []
        p_reads = []
        rs = ctx.repo_stress or {}
        if sofr is not None:
            iorb_bit = ""
            if ctx.iorb is not None and rs.get("sofr_iorb_bp") is not None:
                iorb_bit = f" ({rs['sofr_iorb_bp']:+.1f} bps vs IORB {ctx.iorb:.2f}%)"
            spr_s = f" ({sofr_spr:+.0f} bps vs EFFR)" if sofr_spr is not None else ""
            p99_s = f", p99 {sofr_p99:.2f}%" if sofr_p99 is not None else ""
            p_parts.append(f"SOFR **{sofr:.2f}%**{iorb_bit}{spr_s}{p99_s}")
            if rs.get("available"):
                if rs.get("alert_active"):
                    p_reads.append(f"⚠️ **`{rs['state']}`** — {rs['note']}")
                elif rs.get("state") == "MONTH/QUARTER-END TURN (FILTERED)":
                    p_reads.append(f"`{rs['state']}` — {rs['note']}")
                elif rs.get("state") == "WATCH — 1D ELEVATED":
                    p_reads.append(f"**{rs['state']}** — {rs['note']}")
                elif rs.get("state") in ("MILD RESERVE TIGHTNESS", "MONTH/QUARTER-END TURN"):
                    p_reads.append(rs["note"])
                else:
                    p_reads.append("Orderly repo funding")
            elif sofr_spr is not None and sofr_spr >= 10:
                p_reads.append("**Elevated repo funding stress**")
            elif sofr_spr is not None and sofr_spr >= 4:
                p_reads.append("Mild quarter/year-end repo pressure")
            else:
                p_reads.append("Orderly repo funding")
        if rrp_bn is not None:
            p_parts.append(f"ON RRP **${rrp_bn:.2f}B**")
            if rrp_bn < 50.0:
                p_reads.append("**RRP buffer drained (<$50B)** — issuance drains bank reserves directly")
            else:
                p_reads.append("Active RRP liquidity cushion")
        lines.append(
            f"| **NY Fed Funding Plumbing** | {' · '.join(p_parts)} | {' · '.join(p_reads)} |"
        )
    if move_data:
        m_deltas = []
        if move_data.get("chg_1w") is not None:
            m_deltas.append(f"{move_data['chg_1w']:+.1f} 1W")
        if move_data.get("chg_1m") is not None:
            m_deltas.append(f"{move_data['chg_1m']:+.1f} 1M")
        if move_data.get("pct_60d") is not None:
            m_deltas.append(f"P{move_data['pct_60d']:.0f} 60D")
        m_suffix = f" ({', '.join(m_deltas)})" if m_deltas else ""
        lines.append(
            f"| **Rates Volatility (`ICE BofA MOVE`)** | MOVE **{move_data['spot']:.2f}**{m_suffix} _(as of {move_data['date']})_ | {move_data['read']} |"
        )
    macro_row = _render_macro_odds_executive_row(ctx.macro_odds)
    if macro_row:
        lines.append(macro_row)
    lines.append("")
    if chart_url:
        lines.append(f"![US Treasury Nominal, Real Yield & Breakeven Trend]({chart_url})")
        lines.append("")
    return lines


def _render_fomc_section(
    meetings: list[dict[str, Any]],
    polymarket: list[dict[str, Any]],
    venue_cmp: dict[str, dict[str, Any]],
    effr: float | None,
) -> list[str]:
    # Preserve first 7 columns for dashboard regex compatibility.
    lines: list[str] = [
        "### 1. FOMC Meeting Rate Probabilities _(Kalshi CFTC-Regulated Exchange + Polymarket Cross-Check)_"
    ]
    if meetings:
        cum_bps = 0.0
        has_poly_col = bool(venue_cmp)
        if has_poly_col:
            lines.append(
                "| Meeting | Cut >25bp | Cut 25bp | Hold | Hike 25bp | Hike >25bp | Base Case | Cum. Move (Implied) | Book Liquidity | Polymarket Cross-Check |"
            )
            lines.append("| :--- | ---: | ---: | ---: | ---: | ---: | :--- | ---: | :--- | :--- |")
        else:
            lines.append("| Meeting | Cut >25bp | Cut 25bp | Hold | Hike 25bp | Hike >25bp | Base Case | Cum. Move (Implied) | Book Liquidity |")
            lines.append("| :--- | ---: | ---: | ---: | ---: | ---: | :--- | ---: | :--- |")
        for m in meetings:
            p = m["probs"]
            cum_bps += m["expected_bps"]
            imp_s = f" ({effr + cum_bps / 100.0:.2f}%)" if effr is not None else ""
            row = (
                f"| **{m['label']}** | {p['C26']:.1f}% | {p['C25']:.1f}% | {p['H0']:.1f}% | "
                f"{p['H25']:.1f}% | {p['H26']:.1f}% | **{m['base_case']}** | {cum_bps:+.0f} bps{imp_s} | {m.get('liquidity_tag', '—')} |"
            )
            if has_poly_col:
                cmp = venue_cmp.get(m["label"])
                row += f" {cmp['cell'] if cmp else '—'} |"
            lines.append(row)
        if venue_cmp:
            div_items = [c for c in venue_cmp.values() if c["divergent"]]
            if div_items:
                div_desc = "; ".join(
                    f"**{c['label']}**: Kalshi {c['kalshi_base']} vs. Polymarket {c['poly_base']} ({c['base_prob_delta_pp']:+.1f}pp, {c['exp_bps_delta']:+.1f} bps exp, {c['volume_tag']})"
                    for c in div_items
                )
                lines.append(f"> ⚠️ **Cross-Venue Divergence (Kalshi vs. Polymarket):** {div_desc}")
            else:
                first_cmp = next(iter(venue_cmp.values()))
                lines.append(
                    f"> **Cross-Venue Check (Kalshi vs. Polymarket):** Aligned across {len(venue_cmp)} overlapping meeting(s) — next meeting **{first_cmp['label']}** delta {first_cmp['base_prob_delta_pp']:+.1f}pp ({first_cmp['exp_bps_delta']:+.1f} bps exp, Polymarket {first_cmp['volume_tag']})."
                )
    elif polymarket:
        lines.append("_Kalshi FOMC probabilities temporarily unavailable — showing Polymarket live cross-check fallback:_")
        lines.append("| Meeting | Cut >25bp | Cut 25bp | Hold | Hike 25bp | Hike >25bp | Base Case | Exp. Move | Polymarket Volume |")
        lines.append("| :--- | ---: | ---: | ---: | ---: | ---: | :--- | ---: | :--- |")
        for pm in polymarket:
            p = pm["probs"]
            lines.append(
                f"| **{pm['label']}** | {p['C26']:.1f}% | {p['C25']:.1f}% | {p['H0']:.1f}% | "
                f"{p['H25']:.1f}% | {p['H26']:.1f}% | **{pm['base_case']}** | {pm['expected_bps']:+.0f} bps | {pm.get('volume_tag', '—')} |"
            )
    else:
        lines.append("_FOMC rate probabilities temporarily unavailable._")
    lines.append("")
    return lines


def _render_treasury_curve_section(
    treasury: dict[str, Any] | None,
    fwd5y5y: float | None,
) -> list[str]:
    # Preserve 10 Yr row first 3 cols for server.js regex.
    lines: list[str] = []
    if treasury:
        lines.append(f"### 2. US Treasury Nominal, Real (TIPS) & Breakeven Curve _(as of {treasury['date']})_")
        lines.append("| Tenor | Yield | 1-Week Change | 1-Month Change | Real Yield (TIPS) | Breakeven Inflation |")
        lines.append("| :--- | ---: | ---: | ---: | ---: | ---: |")
        for tenor in ["1 Mo", "3 Mo", "1 Yr", "2 Yr", "5 Yr", "10 Yr", "30 Yr"]:
            val = treasury["yields"].get(tenor, {})
            cur = val.get("cur")
            if cur is None:
                continue
            wow_s = f"{val['wow_bps']:+.0f} bps" if val.get("wow_bps") is not None else "—"
            mom_s = f"{val['mom_bps']:+.0f} bps" if val.get("mom_bps") is not None else "—"
            real_s = (
                f"**{val['real_cur']:.2f}%** ({val['real_mom_bps']:+.0f} bp 1M)"
                if (val.get("real_cur") is not None and val.get("real_mom_bps") is not None)
                else (f"**{val['real_cur']:.2f}%**" if val.get("real_cur") is not None else "—")
            )
            be_s = (
                f"**{val['be_cur']:.2f}%** ({val['be_mom_bps']:+.0f} bp 1M)"
                if (val.get("be_cur") is not None and val.get("be_mom_bps") is not None)
                else (f"**{val['be_cur']:.2f}%**" if val.get("be_cur") is not None else "—")
            )
            lines.append(f"| **{tenor}** | **{cur:.2f}%** | {wow_s} | {mom_s} | {real_s} | {be_s} |")
        if treasury.get("spread_2s10s") is not None:
            lines.append(
                f"| **2s10s / 3M10Y / 5s30s** | **{treasury['spread_2s10s']:+.0f} bps** | 3M10Y: {treasury['spread_3m10y']:+.0f} bps | 5s30s: {treasury['spread_5s30s']:+.0f} bps | 5Y5Y Fwd BE: **{fwd5y5y:.2f}%** | {treasury['curve_move_1m']} |"
                if (treasury.get("spread_3m10y") is not None and treasury.get("spread_5s30s") is not None and fwd5y5y is not None)
                else f"| **2s10s Spread** | **{treasury['spread_2s10s']:+.0f} bps** | _(10Y − 2Y)_ | — | — | — |"
            )
    else:
        lines.append("### 2. US Treasury Yield Curve")
        lines.append("_US Treasury yields temporarily unavailable._")
    lines.append("")
    return lines


def _render_transmission_and_news_sections(
    tape: dict[str, dict[str, str]],
    news: list[dict[str, Any]],
    y10: float | None,
    real10: float | None,
    *,
    deps: FedWatchRenderDeps,
) -> list[str]:
    lines: list[str] = []
    if tape:
        lines.append("### 3. Portfolio Rates-Transmission Tape (`RKT`, Mortgage Spreads, Bond Vol & AI Duration)")
        lines.append("| Ticker | Instrument | Price | 1W | 1M | YTD | vs 200-DMA | Est. 1M RV | Desk Signal |")
        lines.append("| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | :--- |")
        for tk, name, role in tuple(deps.rates_etfs) + tuple(deps.rates_stocks):
            m = tape.get(tk)
            if not m:
                continue
            v4 = _parse_float(m.get("volatility4w"))
            rv_1m = round(v4 * 0.60 * math.sqrt(252), 1) if v4 is not None else None
            rv_s = f"{rv_1m:.1f}%" if rv_1m is not None else "—"
            sma200 = _parse_float(m.get("sma200"))
            sig = role
            if tk == "TLT" and rv_1m is not None:
                sig = (
                    f"Bond vol **ELEVATED ({rv_1m:.1f}% RV)** — widens MBS spreads"
                    if rv_1m >= 14.0
                    else f"Bond vol contained ({rv_1m:.1f}% RV) · duration trend {m.get('sma200', '—')} vs 200D"
                )
            elif tk == "MBB" and y10 is not None:
                est_mtg_lo, est_mtg_hi = y10 + 1.75, y10 + 2.15
                sig = (
                    f"Est. 30Y Mortgage ~**{est_mtg_lo:.2f}%–{est_mtg_hi:.2f}%** — **refi freeze zone** (`10Y > 4.75%`)"
                    if y10 >= 4.75
                    else f"Est. 30Y Mortgage ~**{est_mtg_lo:.2f}%–{est_mtg_hi:.2f}%** — refi window opening"
                )
            elif tk == "RKT" and y10 is not None:
                sig = (
                    f"Refi engine gated while 10Y = {y10:.2f}% (needs 10Y < 4.25% for refi surge)"
                    if y10 >= 4.50
                    else "Constructive rate backdrop for refi origination volume"
                )
            elif tk in ("NBIS", "BE") and real10 is not None and real10 >= 2.40:
                sig = f"High-duration multiple headwind (`10Y Real {real10:.2f}%`)"
            elif tk == "ITB" and sma200 is not None:
                sig = "Housing under rate pressure (<200D)" if sma200 < 0 else "Homebuilders resilient (>200D)"
            lines.append(
                f"| **`{tk}`** | {name} | ${m.get('price', '—')} | {m.get('perf1w', '—')} | **{m.get('perf4w', '—')}** | {m.get('perfYtd', '—')} | {m.get('sma200', '—')} | {rv_s} | {sig} |"
            )
        lines.append("")

    lines.append("### 4. Top Fed & Rates Headlines (Last 7 Days)")
    if news:
        for item in news:
            ts = item["published"].astimezone(HKT).strftime("%b %d %H:%M HKT") if item["published"] else ""
            lines.append(f"- [{item['title']}]({item['link']}) — _{item['source']}_ ({ts})")
    else:
        lines.append("_No recent headlines found._")
    return lines




def render_fedwatch_markdown(
    ctx: FedWatchReportContext,
    deps: FedWatchRenderDeps,
    *,
    meetings: list[dict[str, Any]],
    polymarket: list[dict[str, Any]],
    tape: dict[str, dict[str, str]],
    news: list[dict[str, Any]],
) -> list[str]:
    """Render the FedWatch executive snapshot, FOMC, Treasury curve, transmission & news sections."""
    lines: list[str] = []
    lines.extend(_render_executive_snapshot(ctx))
    lines.extend(_render_fomc_section(meetings, polymarket, ctx.venue_cmp or {}, ctx.effr))
    lines.extend(_render_macro_odds_subsection(ctx.macro_odds))
    lines.extend(_render_treasury_curve_section(ctx.treasury, ctx.fwd5y5y))
    lines.extend(_render_transmission_and_news_sections(tape, news, ctx.y10, ctx.real10, deps=deps))
    return lines
