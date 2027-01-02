"""Presentation renderers (SVG dashboard & Markdown briefing) for Cybersecurity Theme Monitor.

Extracted from ``scripts/monitors/monitor_cybersecurity.py`` for Single Responsibility (SRP)
and Dependency Inversion (DIP): universe constants and ``build_coverage_boundary`` are injected
via ``CyberRenderDeps`` so this module has zero circular imports back into the monitor script.
"""

from __future__ import annotations

import datetime as dt
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from scripts.common.core_analysis.parsing import fmt_num, safe_median
from scripts.common.core_analysis.parsing import parse_float as _common_parse_float
from scripts.common.core_analysis.time_utils import HKT
from scripts.common.io.svg import render_svg_document


def _parse_float(val: Any) -> float | None:
    return _common_parse_float(val, strip_tokens=(",", "$", "%"))


def _f(v: float | None, spec: str = ".1f", suffix: str = "", dash: str = "—") -> str:
    return fmt_num(v, fmt=spec, suffix=suffix, default=dash)


@dataclass(frozen=True)
class CyberRenderDeps:
    """Injected universe metadata and Coverage Boundary keeping rendering acyclic."""

    theme_etfs: Sequence[tuple[str, str, str]]
    cyber_universe: Sequence[tuple[str, str, str]]
    build_coverage_boundary: Callable[[], list[str]]


def render_cyber_svg(
    kev: dict[str, Any] | None,
    etfs: dict[str, dict[str, str]],
    out_path: Path,
    ransomware: dict[str, Any] | None = None,
) -> None:
    """Dual-panel dark SVG: Top = 12M KEV adds (bars) + ransomware leak-site victims (line); Bottom = Cyber vs IGV/QQQ."""
    w, h = 840, 440
    pad_l, pad_r = 56, 56
    pw = w - pad_l - pad_r

    els: list[str] = [
        f'<rect width="{w}" height="{h}" rx="12" fill="#0f172a" />',
        f'<line x1="{pad_l}" y1="216" x2="{w - pad_r}" y2="216" stroke="#1e293b" stroke-width="1" />',
    ]

    if kev and kev.get("monthly_series"):
        ms = kev["monthly_series"]
        avg_m = kev.get("avg_monthly_12m") or 0.0
        max_v = max([c for _, c in ms] + [avg_m, 10.0])
        y_max = math.ceil((max_v + 5) / 10.0) * 10.0
        y_top, ph = 44, 140
        els.append(
            f'<text x="{pad_l}" y="26" fill="#f8fafc" font-family="system-ui, sans-serif" font-size="13" font-weight="700">'
            f'CISA KEV Known-Exploited CVEs (12M): 30D={kev["count_30d"]} ({kev["velocity_ratio"]:.2f}x raw · '
            f'{kev.get("cluster_velocity", kev["velocity_ratio"]):.2f}x batch-adj) vs Avg={avg_m:.1f}/mo</text>'
        )
        for step in range(4):
            val = y_max * (step / 3.0)
            yy = y_top + ph - (val / y_max) * ph
            els.append(f'<line x1="{pad_l}" y1="{yy:.1f}" x2="{w - pad_r}" y2="{yy:.1f}" stroke="#1e293b" stroke-width="1" />')
            els.append(f'<text x="{pad_l - 8}" y="{yy + 4:.1f}" fill="#94a3b8" font-size="10.5" text-anchor="end">{val:.0f}</text>')

        slot_w = pw / len(ms)
        bar_w = max(14.0, slot_w * 0.56)
        for i, (mk, cnt) in enumerate(ms):
            bx = pad_l + i * slot_w + (slot_w - bar_w) / 2.0
            bh = (cnt / y_max) * ph
            by = y_top + ph - bh
            col = "#f97316" if (avg_m > 0 and cnt >= avg_m * 1.3) else ("#38bdf8" if i == len(ms) - 1 else "#334155")
            els.append(f'<rect x="{bx:.1f}" y="{by:.1f}" width="{bar_w:.1f}" height="{bh:.1f}" rx="3" fill="{col}" />')
            els.append(f'<text x="{bx + bar_w / 2:.1f}" y="{by - 4:.1f}" fill="#cbd5e1" font-size="10" text-anchor="middle">{cnt}</text>')
            els.append(f'<text x="{bx + bar_w / 2:.1f}" y="{y_top + ph + 16}" fill="#94a3b8" font-size="10" text-anchor="middle">{mk[2:]}</text>')

        if avg_m > 0:
            avg_y = y_top + ph - (avg_m / y_max) * ph
            els.append(f'<line x1="{pad_l}" y1="{avg_y:.1f}" x2="{w - pad_r}" y2="{avg_y:.1f}" stroke="#fbbf24" stroke-width="1.6" stroke-dasharray="5,4" />')
            els.append(f'<text x="{pad_l + 4}" y="{avg_y - 5:.1f}" fill="#fbbf24" font-size="10">KEV 12M Avg ({avg_m:.1f})</text>')

        # Ransomware leak-site victims overlay (right axis)
        rs = (ransomware or {}).get("monthly_series") or []
        rs_map = dict(rs)
        pts_vals = [(i, rs_map.get(mk)) for i, (mk, _) in enumerate(ms)]
        pts_vals = [(i, v) for i, v in pts_vals if v]
        if len(pts_vals) >= 2:
            r_max = math.ceil(max(v for _, v in pts_vals) * 1.15 / 100.0) * 100.0
            pts = []
            for i, v in pts_vals:
                cx = pad_l + i * slot_w + slot_w / 2.0
                cy = y_top + ph - (v / r_max) * ph
                pts.append(f"{cx:.1f},{cy:.1f}")
                els.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="2.6" fill="#f472b6" />')
            els.append(f'<polyline points="{" ".join(pts)}" fill="none" stroke="#f472b6" stroke-width="1.8" />')
            for step in range(4):
                val = r_max * (step / 3.0)
                yy = y_top + ph - (val / r_max) * ph
                els.append(f'<text x="{w - pad_r + 6}" y="{yy + 4:.1f}" fill="#f9a8d4" font-size="10">{val:.0f}</text>')
            els.append(f'<text x="{w - pad_r}" y="{y_top - 6}" fill="#f9a8d4" font-size="10" text-anchor="end">● Ransomware leak-site victims / mo (right)</text>')

    etf_order = [("BUG", "BUG (Pure Cyber)"), ("HACK", "HACK (Broad)"), ("CIBR", "CIBR (Core)"), ("QQQ", "QQQ (Tech)"), ("IGV", "IGV (Software)")]
    bars: list[tuple[str, float, float]] = []
    for tk, lbl in etf_order:
        rec = etfs.get(tk) or {}
        p1m = _parse_float(rec.get("perf4w"))
        pytd = _parse_float(rec.get("perfYtd"))
        if p1m is not None or pytd is not None:
            bars.append((lbl, p1m or 0.0, pytd or 0.0))

    if bars:
        y_top2, ph2 = 252, 148
        els.append(
            f'<text x="{pad_l}" y="238" fill="#f8fafc" font-family="system-ui, sans-serif" font-size="13.5" font-weight="700">'
            f'Theme Relative Strength: Cyber ETFs vs. Software (IGV) &amp; Nasdaq (QQQ)</text>'
        )
        els.append(f'<rect x="{w - 205}" y="227" width="10" height="10" rx="2" fill="#38bdf8" />')
        els.append(f'<text x="{w - 190}" y="236" fill="#cbd5e1" font-size="11">1M %</text>')
        els.append(f'<rect x="{w - 130}" y="227" width="10" height="10" rx="2" fill="#34d399" />')
        els.append(f'<text x="{w - 115}" y="236" fill="#cbd5e1" font-size="11">YTD %</text>')

        all_p = [v for _, a, b in bars for v in (a, b)] + [0.0]
        p_min = min(-5.0, math.floor(min(all_p) / 10.0) * 10.0)
        p_max = max(20.0, math.ceil((max(all_p) + 8.0) / 10.0) * 10.0)
        zero_y = y_top2 + ph2 - ((0.0 - p_min) / (p_max - p_min)) * ph2

        els.append(f'<line x1="{pad_l}" y1="{zero_y:.1f}" x2="{w - pad_r}" y2="{zero_y:.1f}" stroke="#475569" stroke-width="1.2" />')
        slot_w = pw / len(bars)
        bw = min(38.0, slot_w * 0.28)
        for i, (lbl, p1m, pytd) in enumerate(bars):
            cx = pad_l + i * slot_w + slot_w / 2.0
            for offset, val, col in ((-bw - 2, p1m, "#38bdf8"), (2, pytd, "#34d399")):
                y_val = y_top2 + ph2 - ((val - p_min) / (p_max - p_min)) * ph2
                ry = min(y_val, zero_y)
                rh = max(2.0, abs(zero_y - y_val))
                els.append(f'<rect x="{cx + offset:.1f}" y="{ry:.1f}" width="{bw:.1f}" height="{rh:.1f}" rx="3" fill="{col}" />')
                ty = ry - 4 if val >= 0 else ry + rh + 11
                els.append(f'<text x="{cx + offset + bw / 2:.1f}" y="{ty:.1f}" fill="#e2e8f0" font-size="9.5" text-anchor="middle">{val:+.0f}%</text>')
            els.append(f'<text x="{cx:.1f}" y="{h - 14}" fill="#cbd5e1" font-size="10.5" text-anchor="middle">{lbl}</text>')

    svg = render_svg_document(w, h, els, background=None)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(svg, encoding="utf-8")



@dataclass(frozen=True)
class CyberReportContext:
    """Bundled snapshot inputs for rendering the Cybersecurity executive & scorecard sections."""

    now_hkt: dt.datetime
    regime: str
    stance: str
    score: dict[str, Any]
    trig: dict[str, float | None]
    cibr_1m: float | None
    cibr_vs_igv_1m: float | None
    cibr_vs_igv_ytd: float | None
    cibr_vs_qqq_1m: float | None
    cibr_sma50: float | None
    hack: dict[str, str]
    bug: dict[str, str]
    u: dict[str, Any]
    med_rev: float | None
    real_10y: float | None
    us10y: float | None
    real_chg: float | None
    kev: dict[str, Any] | None
    ransomware: dict[str, Any] | None
    sec105_30: list[dict[str, str]]
    sec105_90: list[dict[str, str]]
    sec801_30: list[dict[str, str]]
    positioning: dict[str, Any]
    chart_url: str
    hysteresis_note: str = ""
    eps_pe_quadrants: dict[str, Any] | None = None




def _render_cyber_executive_and_scorecard(ctx: CyberReportContext) -> list[str]:
    now_hkt, regime, stance, score, trig = ctx.now_hkt, ctx.regime, ctx.stance, ctx.score, ctx.trig
    cibr_1m, cibr_vs_igv_1m, cibr_vs_igv_ytd = ctx.cibr_1m, ctx.cibr_vs_igv_1m, ctx.cibr_vs_igv_ytd
    cibr_vs_qqq_1m, cibr_sma50, hack, bug, u = ctx.cibr_vs_qqq_1m, ctx.cibr_sma50, ctx.hack, ctx.bug, ctx.u
    med_rev, real_10y, us10y, real_chg = ctx.med_rev, ctx.real_10y, ctx.us10y, ctx.real_chg
    kev, ransomware = ctx.kev, ctx.ransomware
    sec105_30, sec105_90, sec801_30 = ctx.sec105_30, ctx.sec105_90, ctx.sec801_30
    positioning, chart_url, hysteresis_note = ctx.positioning, ctx.chart_url, ctx.hysteresis_note
    med_ps, med_fpe, med_gm, med_rsi, med_sf = u["med_ps"], u["med_fpe"], u["med_gm"], u["med_rsi"], u["med_sf"]
    trigger_txt = ""
    if trig.get("sma20") and trig.get("sma50"):
        trigger_txt = f" · Add zone `CIBR` ≤ **${trig['sma20']:.2f}** (20-DMA) · Risk-off trigger close < **${trig['sma50']:.2f}** (50-DMA)"
        if trig.get("wk_sigma_usd"):
            trigger_txt += f" · 1σ week ≈ ±${trig['wk_sigma_usd']:.2f} ({trig['wk_sigma_pct']:.1f}%)"

    lines: list[str] = [
        f"## Cybersecurity Theme Daily Briefing — {now_hkt.strftime('%Y-%m-%d %H:%M HKT')}",
        "",
        f"**Theme Regime: `{regime}`**",
        f"> **Desk Stance:** {stance}",
        f"> **PM Sizing Call: `{score['call']}`** (Scorecard **{score['total']:+d}** of ±{score['max']}){trigger_txt}",
    ]
    if hysteresis_note:
        lines.append(f"> **Hysteresis / Confirmation:** {hysteresis_note}")
    lines.extend([
        "",
        "### Executive Theme Snapshot",
        "| Pillar | Live Signal | Institutional Read |",
        "| :--- | :--- | :--- |",
    ])
    if cibr_1m is not None:
        vs_igv_s = f" · vs `IGV` **{cibr_vs_igv_1m:+.1f}%** 1M (**{cibr_vs_igv_ytd:+.1f}%** YTD)" if (cibr_vs_igv_1m is not None and cibr_vs_igv_ytd is not None) else ""
        vs_qqq_s = f" · vs `QQQ` **{cibr_vs_qqq_1m:+.1f}%** 1M" if cibr_vs_qqq_1m is not None else ""
        read = "**AI-safe-haven software rotation active**" if (cibr_vs_igv_1m is not None and cibr_vs_igv_1m >= 5.0) else ("Outperforming broad software" if (cibr_vs_igv_1m or 0) > 0 else "Lagging broad SaaS")
        lines.append(
            f"| **Theme Leadership** | `CIBR` **{cibr_1m:+.1f}%** 1M (`HACK` {hack.get('perf4w', '—')}, `BUG` {bug.get('perf4w', '—')}){vs_igv_s}{vs_qqq_s} | {read} |"
        )
    if med_ps is not None:
        rate_txt = f" · 10Y Real **{real_10y:.2f}%** (UST {us10y:.2f}%)" if (real_10y is not None and us10y is not None) else ""
        eg = u["med_evs_to_growth"]
        eg_txt = f" · EV/S÷Growth **{eg:.2f}x**" if eg is not None else ""
        val_read = (
            "**Rich multiples vs. high real rates — selective entry / pullback discipline**"
            if (med_ps >= 12.0 or (real_10y is not None and real_10y >= 2.50))
            else "Reasonable valuation vs. SaaS growth"
        )
        if med_fpe is not None and med_gm is not None and med_rsi is not None and med_sf is not None:
            lines.append(f"| **Valuation & Crowding** | Median P/S **{med_ps:.1f}x**{eg_txt} · Fwd P/E **{med_fpe:.1f}x** · GM **{med_gm:.1f}%** · RSI **{med_rsi:.0f}** · SI **{med_sf:.1f}%**{rate_txt} | {val_read} |")
        else:
            lines.append(f"| **Valuation & Crowding** | Median P/S **{med_ps:.1f}x**{eg_txt}{rate_txt} | {val_read} |")
    if u["med_growth"] is not None or u["med_tgt_upside"] is not None:
        tu = u["med_tgt_upside"]
        rev_txt = f" · Fwd EPS 4W Δ **{med_rev:+.1f}%**" if med_rev is not None else " · Fwd EPS revisions: _building history_"
        f_read = (
            "**Price running ahead of sell-side — rerating, not estimate-driven**"
            if (tu is not None and tu < 0)
            else ("Fundamentals support multiples" if (u["med_rule40"] or 0) >= 40 else "Growth-adjusted upside intact")
        )
        lines.append(
            f"| **Fundamentals & Sell-Side** | Med Sales Growth **{_f(u['med_growth'], '.1f', '%')}** · Med FCF Mgn **{_f(u['med_fcf_margin'], '.1f', '%')}** · Med Rule of 40 **{_f(u['med_rule40'], '.0f')}** · Med vs Target **{_f(tu, '+.1f', '%')}** ({u['n_above_target']}/{u['n_with_target']} above target){rev_txt} | {f_read} |"
        )
    if u["breadth_50"] is not None:
        b_read = (
            "**Broad, stretched advance — adds only on pullbacks**"
            if (u["breadth_50"] >= 75 and (cibr_sma50 or 0) >= 10)
            else ("Healthy participation" if u["breadth_50"] >= 60 else "**Narrowing leadership — watch for failure**")
        )
        lines.append(
            f"| **Breadth & Extension** | **{u['breadth_50']:.0f}%** > 50-DMA · **{_f(u['breadth_200'], '.0f', '%')}** > 200-DMA · {_f(u['pct_rsi_70'], '.0f', '%')} RSI≥70 · 1M dispersion σ **{_f(u['dispersion_1m'], '.1f', 'pp')}** · `CIBR` **{_f(cibr_sma50, '+.1f', '%')}** vs 50-DMA | {b_read} |"
        )
    if kev:
        v_read = (
            "**Elevated exploitation wave — CISO budget & IR tailwind (lagging)**"
            if kev.get("cluster_velocity", kev["velocity_ratio"]) >= 1.25
            else ("Raw spike is batch-driven — steady underlying tempo" if kev["velocity_ratio"] >= 1.25 else "Steady baseline federal KEV tempo")
        )
        lines.append(
            f"| **CISA KEV Threat Velocity** | **30D: {kev['count_30d']}** (7D: {kev['count_7d']}) vs. 12M Avg **{kev['avg_monthly_12m']:.1f}/mo** (**{kev['velocity_ratio']:.2f}x** raw · **{kev.get('cluster_velocity', 0):.2f}x** batch-adj) · Fresh {kev.get('fresh_30d', 0)} / Backlog {kev.get('backlog_30d', 0)} · Edge {kev.get('edge_30d', 0)} · Ransomware: {kev['ransom_30d']} | {v_read} |"
        )
    if ransomware:
        rv = ransomware.get("velocity")
        r_read = (
            "**Extortion volume surging — MDR / IR / backup demand tailwind**" if (rv or 0) >= 1.25
            else ("Extortion tempo normalizing" if (rv or 1.0) < 0.8 else "Extortion tempo near baseline")
        )
        lines.append(
            f"| **Ransomware Leak-Site Victims** | **{ransomware['count_30d']}** posted 30D (7D: {ransomware['count_7d']}) vs. 12M Avg **{ransomware['avg_monthly_12m']:.0f}/mo** (**{_f(rv, '.2f', 'x')}**) · US share {_f(ransomware.get('us_share'), '.0f', '%')} | {r_read} |"
        )
    breach_names = ", ".join(b["company"].split("(")[0].strip()[:22] for b in sec105_30[:3]) if sec105_30 else "None"
    lines.append(
        f"| **SEC 8-K Item 1.05 Breaches** | **{len(sec105_30)}** material public-company breach filing(s) (30D) · 90D: {len(sec105_90)} · Item 8.01 voluntary cyber: {len(sec801_30)} (30D) | {breach_names} |"
    )
    pos_txt = f" · Positioning `{positioning['regime']}`" if positioning.get("regime") else ""
    if real_10y is not None or pos_txt:
        m_read = "**Macro veto on adding long-duration beta**" if (score["rows"][-1][2] <= -2) else ("Macro headwind — size down" if score["rows"][-1][2] < 0 else "Macro neutral")
        lines.append(f"| **Macro & Positioning** | 10Y Real **{_f(real_10y, '.2f', '%')}** ({_f(real_chg, '+.2f', 'pp')} 4W){pos_txt} | {m_read} |")
    dq_bits = [f"Coverage **{u['n']}/{u['n_total']}** names"]
    if u["missing"]:
        dq_bits.append("missing " + ", ".join(f"`{t}`" for t in u["missing"]))
    if u["ytd_suspect"]:
        dq_bits.append("⚠️ YTD 0.00% stale field: " + ", ".join(f"`{t}`" for t in u["ytd_suspect"]) + " (excluded from YTD aggregates)")
    if u["upcoming_earnings"]:
        dq_bits.append("Next prints: " + ", ".join(f"`{tk}` {d.strftime('%b %d')}" for tk, d in u["upcoming_earnings"]))
    lines.append(f"| **Data Quality & Calendar** | {' · '.join(dq_bits)} | {'Clean' if not (u['missing'] or u['ytd_suspect']) else 'Review flagged fields'} |")
    lines.append("")

    if chart_url:
        lines.append(f"![Cybersecurity Threat Velocity & Theme Strength]({chart_url})")
        lines.append("")

    lines.append("### PM Decision Scorecard (Sizing Transmission)")
    lines.append("| Signal | Live Read | Score | Why It Matters |")
    lines.append("| :--- | :--- | :---: | :--- |")
    for name, live, sc, why in score["rows"]:
        icon = "🟢" if sc > 0 else ("🔴" if sc < 0 else "⚪")
        lines.append(f"| **{name}** | {live} | {icon} **{sc:+d}** | {why} |")
    lines.append(f"| **Net** | **`{score['call']}`** | **{score['total']:+d}** | ≥+5 press · +2..+4 hold/add dips · −1..+1 no new gross · ≤−2 de-gross |")
    lines.append("")
    return lines


def _render_cyber_etf_and_subsector_sections(
    etfs: dict[str, dict[str, str]],
    stocks: dict[str, dict[str, str]],
    u: dict[str, Any],
    trig: dict[str, float | None],
    igv_1m: float | None,
    igv_ytd: float | None,
    *,
    deps: CyberRenderDeps,
) -> list[str]:
    derived = u["derived"]
    lines: list[str] = [
        "### 1. Theme ETF Benchmarks vs. Broad Software (`IGV`) & Tech (`QQQ`)",
        "| ETF | Focus | Price | 1W | 1M | YTD | vs 50 / 200-DMA | RSI (14) | Excess vs `IGV` (1M / YTD) |",
        "| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for tk, name, role in deps.theme_etfs:
        r = etfs.get(tk) or {}
        p1m = _parse_float(r.get("perf4w"))
        pytd = _parse_float(r.get("perfYtd"))
        ex_1m = f"{p1m - igv_1m:+.1f}%" if (p1m is not None and igv_1m is not None and tk != "IGV") else "—"
        ex_ytd = f"{pytd - igv_ytd:+.1f}%" if (pytd is not None and igv_ytd is not None and tk != "IGV") else "—"
        lines.append(
            f"| **`{tk}`** | {name} ({role}) | **${r.get('price', '—')}** | {r.get('perf1w', '—')} | **{r.get('perf4w', '—')}** | **{r.get('perfYtd', '—')}** | {r.get('sma50', '—')} / {r.get('sma200', '—')} | {r.get('rsi', '—')} | {ex_1m} / {ex_ytd} |"
        )
    if trig.get("price"):
        lines.append("")
        lines.append(
            f"**`CIBR` Trigger Map:** Spot **${trig['price']:.2f}** · 20-DMA **${_f(trig.get('sma20'), '.2f')}** ({_f(trig.get('sma20_pct'), '+.1f', '%')}) · "
            f"50-DMA **${_f(trig.get('sma50'), '.2f')}** ({_f(trig.get('sma50_pct'), '+.1f', '%')}) · 200-DMA **${_f(trig.get('sma200'), '.2f')}** ({_f(trig.get('sma200_pct'), '+.1f', '%')}) · "
            f"Weekly 1σ ≈ **±{_f(trig.get('wk_sigma_pct'), '.1f', '%')}** (Parkinson approx. from avg daily range)"
        )
    lines.append("")

    sub_groups: dict[str, list[tuple[str, dict[str, str]]]] = {}
    for tk, _name, sub in deps.cyber_universe:
        if tk in stocks:
            sub_groups.setdefault(sub, []).append((tk, stocks[tk]))
    if sub_groups:
        lines.append("### 2. Sub-Sector Dispersion (Platformization vs. Point Solutions)")
        lines.append("| Sub-Sector | Tickers | Med 1M | Med YTD | Med P/S | Med Sales Growth | Med Rule of 40 | Med vs Target | Sub-Sector Read |")
        lines.append("| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | :--- |")
        for sub, members in sub_groups.items():
            m1s = [v for _, r in members if (v := _parse_float(r.get("perf4w"))) is not None]
            ytds = [v for tk, r in members if (v := _parse_float(r.get("perfYtd"))) is not None and tk not in u["ytd_suspect"]]
            pss = [v for _, r in members if (v := _parse_float(r.get("PS"))) is not None]
            grs = [derived[tk]["growth"] for tk, _ in members if derived.get(tk, {}).get("growth") is not None]
            r40s = [derived[tk]["rule40"] for tk, _ in members if derived.get(tk, {}).get("rule40") is not None]
            tus = [derived[tk]["tgt_upside"] for tk, _ in members if derived.get(tk, {}).get("tgt_upside") is not None]
            a1m = safe_median(m1s) or 0.0
            aytd = safe_median(ytds)
            mps = safe_median(pss)
            mg = safe_median(grs)
            mr = safe_median(r40s)
            mt = safe_median(tus)
            if a1m >= 20.0 and mt is not None and mt < 0:
                read = "Leading breakout — through targets"
            elif a1m >= 20.0:
                read = "Leading breakout"
            elif a1m >= 5.0:
                read = "Solid momentum"
            else:
                read = "Lagging / value dispersion"
            tks_str = ", ".join(f"`{t}`" for t, _ in members)
            lines.append(
                f"| **{sub}** | {tks_str} | **{a1m:+.1f}%** | **{_f(aytd, '+.1f', '%')}** | {_f(mps, '.1f', 'x')} | {_f(mg, '.1f', '%')} | {_f(mr, '.0f')} | {_f(mt, '+.1f', '%')} | {read} |"
            )
        lines.append("")
    return lines


def _render_cyber_comps_and_threat_sections(
    stocks: dict[str, dict[str, str]],
    derived: dict[str, dict[str, Any]],
    revisions: dict[str, dict[str, Any]],
    kev: dict[str, Any] | None,
    ransomware: dict[str, Any] | None,
    sec_n: dict[str, list[dict[str, str]]],
    sec105_30: list[dict[str, str]],
    sec105_90: list[dict[str, str]],
    sec801_30: list[dict[str, str]],
    ref_date: dt.date,
    *,
    deps: CyberRenderDeps,
    eps_pe_quadrants: dict[str, Any] | None = None,
) -> list[str]:
    lines: list[str] = [
        "### 3. Institutional Cybersecurity Comps — Growth-Adjusted Valuation & Positioning",
        "| Ticker | Sub-Sector | Mkt Cap | Price (1M / YTD) | vs 50D / 200D | EV/S | Sales Gr | FCF Mgn | Rule of 40 | EV/S÷Gr | Fwd P/E | vs Target | Fwd EPS 4W Δ | Short Flt | RSI | Earnings |",
        "| :--- | :--- | ---: | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- |",
    ]
    for tk, _name, sub in deps.cyber_universe:
        r = stocks.get(tk)
        if not r:
            continue
        d = derived[tk]
        ytd_s = f"{r.get('perfYtd', '—')}{' ⚠️' if d['ytd_suspect'] else ''}"
        rev_rec = revisions.get(tk, {})
        rev = rev_rec.get("fwd_eps_chg")
        rev_cell = "⚠️ FY roll" if rev_rec.get("fy_rollover") else _f(rev, "+.1f", "%")
        r40_s = f"{d['rule40']:.0f}{'ᴼᴹ' if d['rule40_basis'] == 'OM' else ''}" if d["rule40"] is not None else "—"
        mult_s = r.get("evSales") or (f"{r.get('PS')} (P/S)" if r.get("PS") else "—")
        lines.append(
            f"| **`{tk}`** | {sub} | {r.get('marketCap', '—')} | **${r.get('price', '—')}** ({r.get('perf4w', '—')} / {ytd_s}) | {r.get('sma50', '—')} / {r.get('sma200', '—')} | **{mult_s}** | {r.get('salesQoQ', '—')} | {_f(d['fcf_margin'], '.1f', '%')} | **{r40_s}** | {_f(d['evs_to_growth'], '.2f', 'x')} | {r.get('forwardPE', '—')} | {_f(d['tgt_upside'], '+.1f', '%')} | {rev_cell} | {r.get('shortInterestShare', '—')} | {r.get('rsi', '—')} | {d['earnings_label']} |"
        )
    lines.append("")
    if isinstance(eps_pe_quadrants, dict):
        q_ready = int(eps_pe_quadrants.get("ready_count") or 0)
        q_max = int(eps_pe_quadrants.get("max_sessions") or 0)
        q_min = int(eps_pe_quadrants.get("min_sessions") or 63)
        q_groups = eps_pe_quadrants.get("groups") or {}
        if q_ready > 0 and isinstance(q_groups, dict):
            order = (
                "EARNINGS-LED COMPRESSION",
                "EARNINGS-LED EXPANSION",
                "MULTIPLE-ONLY EXPANSION",
                "DRAWDOWN DE-RATING",
                "FUNDAMENTAL DETERIORATION",
                "MIXED / FLAT",
                "FY ROLLOVER GUARD",
            )
            parts: list[str] = []
            for label in order:
                tks = q_groups.get(label)
                if tks:
                    parts.append(f"**{label}** ({len(tks)}): {', '.join(f'`{t}`' for t in tks)}")
            if parts:
                lines.append(f"> **63D Valuation-vs-Revision Quadrants (FY-Rollover & Trend Guarded):** {' · '.join(parts)}")
                lines.append("")
        elif q_max > 0:
            lines.append(
                f"> **63D Valuation-vs-Revision Quadrants:** _building comps history ({q_max}/{q_min} sessions; requires ≥{q_min} sessions + FY-rollover guard)._"
            )
            lines.append("")
    lines.append("_Notes: Sales Gr = latest quarter YoY (Finviz `Sales Q/Q`). FCF Mgn = P/S ÷ P/FCF. Rule of 40 = Sales Gr + FCF Mgn (ᴼᴹ = operating-margin fallback). EV/S÷Gr > 1.0x = paying more than 1 turn of sales per point of growth. vs Target < 0 = trading above mean consensus target. `CYBR` omitted post-acquisition; `RBRK` = AI data-security / cyber resilience._")
    lines.append("")

    lines.append("### 4. Real-World Threat & Breach Demand Telemetry (CISA KEV · Ransomware Leak Sites · SEC)")
    if kev:
        top_v_str = ", ".join(f"**{v}** ({c})" for v, c in kev["top_vendors"]) if kev["top_vendors"] else "—"
        lines.append(
            f"- **CISA KEV Catalog (`{kev.get('released', '')}`):** **{kev['count_30d']}** known-exploited CVEs added in last 30D (**{kev['count_7d']}** in 7D) vs. 12M baseline **{kev['avg_monthly_12m']:.1f}/mo** → **{kev['velocity_ratio']:.2f}x** raw. "
            f"Collapsing same-day single-vendor batches: **{kev.get('clusters_30d', 0)}** vendor-day clusters vs. **{kev.get('avg_clusters_12m', 0):.1f}/mo** → **{kev.get('cluster_velocity', 0):.2f}x** batch-adjusted. "
            f"Fresh (CVE ≥ {ref_date.year - 1}) **{kev.get('fresh_30d', 0)}** vs. backlog **{kev.get('backlog_30d', 0)}** · Edge-device **{kev.get('edge_30d', 0)}** · Ransomware-linked **{kev['ransom_30d']}** _(CISA updates ransomware attribution with a lag)_. Top vendors (30D): {top_v_str}."
        )
        if kev["recent_kevs"]:
            lines.append("- **Latest CISA KEV Additions:**")
            for v in kev["recent_kevs"][:4]:
                lines.append(f"  - `{v.get('dateAdded')}` **`{v.get('cveID')}`** — {v.get('vendorProject')} {v.get('product')}: {str(v.get('vulnerabilityName') or '')[:95]}")
    else:
        lines.append("- _CISA KEV catalog temporarily unavailable._")
    if ransomware:
        grp = ", ".join(f"**{g}** ({c})" for g, c in ransomware["top_groups"]) or "—"
        sect = ", ".join(f"{s} ({c})" for s, c in ransomware["top_sectors"]) or "—"
        lines.append(
            f"- **Ransomware Leak-Site Postings (ransomware.live):** **{ransomware['count_30d']}** victims posted in 30D (**{ransomware['count_7d']}** in 7D) vs. **{ransomware['avg_monthly_12m']:.0f}/mo** over {ransomware['baseline_months']} completed months → **{_f(ransomware.get('velocity'), '.2f', 'x')}**; US share **{_f(ransomware.get('us_share'), '.0f', '%')}**. Top groups: {grp}. Top sectors: {sect}."
        )
    else:
        lines.append("- _Ransomware leak-site telemetry temporarily unavailable._")
    if sec105_90:
        lines.append(f"- **SEC Form 8-K Item 1.05 Material Cyber Incidents — 30D: {len(sec105_30)} · 90D: {len(sec105_90)} (incl. 8-K/A updates):**")
        for b in sec105_90[:5]:
            lines.append(f"  - `{b['date']}` [{b['company']}]({b['url']}) — `{b['form']}` Item 1.05")
    else:
        lines.append("- **SEC Form 8-K Item 1.05 (90D):** 0 material public-company breach disclosures found.")
    if sec_n["item801"]:
        lines.append(f"- **Item 8.01 Voluntary Cyber-Incident Candidates (keyword-matched primary 8-K, verify) — 30D: {len(sec801_30)} · 90D: {len(sec_n['item801'])}:** _Post-2024 SEC guidance pushed non-material incidents to 8.01, so 1.05 alone undercounts._")
        for b in sec_n["item801"][:4]:
            lines.append(f"  - `{b['date']}` [{b['company']}]({b['url']}) — `{b['form']}` Item 8.01")
    lines.append("")
    return lines


def _render_cyber_vendor_news_and_boundary(
    kev: dict[str, Any] | None,
    news: list[dict[str, Any]],
    *,
    deps: CyberRenderDeps,
) -> list[str]:
    lines: list[str] = []
    if kev and kev.get("vendor_surface"):
        lines.append("### 5. Vendor Attack-Surface Risk (Security Vendors' Own Products in KEV)")
        lines.append("_A KEV on a security vendor's own product is a **negative** idiosyncratic signal (patch fatigue, displacement risk, headline risk), not a demand tailwind._")
        lines.append("")
        lines.append("| Vendor | In Universe | KEVs 30D | 90D | 12M | Latest CVE | Latest Product | PM Read |")
        lines.append("| :--- | :---: | ---: | ---: | ---: | :--- | :--- | :--- |")
        for s in kev["vendor_surface"][:8]:
            p_read = "**Elevated — watch for churn / SASE displacement**" if s["c90"] >= 3 else ("Monitor" if s["c90"] >= 1 else "Quiet")
            lines.append(
                f"| **`{s['ticker']}`** | {'✅' if s['covered'] else '—'} | **{s['c30']}** | {s['c90']} | {s['c365']} | `{s['last_cve']}` ({s['last_date']}) | {s['last_product'][:60]} | {p_read} |"
            )
        lines.append("")

    lines.append("### 6. Ticker-Tagged Cybersecurity Earnings, M&A, Rating & Breach Headlines (7d)")
    if news:
        for item in news:
            ts = item["published"].astimezone(HKT).strftime("%b %d") if item["published"] else ""
            title_safe = item["title"].replace("[", "(").replace("]", ")")
            tags = " ".join(f"`{t}`" for t in item.get("tickers") or [])
            lines.append(f"- `{ts}` {tags + ' ' if tags else ''}[{title_safe}]({item['link']}) — _{item['source']}_")
    else:
        lines.append("_No recent cybersecurity headlines found._")
    lines.append("")

    lines.extend(deps.build_coverage_boundary())

    lines.append("")
    lines.append("---")
    lines.append("_Automated daily monitor via GitHub Actions (`scripts/monitors/monitor_cybersecurity.py`). Sources: Finviz Custom Screener (ETFs & 14-stock comps), CISA Official KEV Catalog (`cisa.gov`), ransomware.live public API, SEC EDGAR EFTS (`8-K Items 1.05 / 8.01`), `data/fedwatch-history.csv`, `data/positioning-history.csv`, Google News RSS. Not investment advice._")
    return lines



def render_cyber_markdown(
    ctx: CyberReportContext,
    deps: CyberRenderDeps,
    *,
    etfs: dict[str, dict[str, str]],
    stocks: dict[str, dict[str, str]],
    revisions: dict[str, dict[str, Any]],
    sec_n: dict[str, list[dict[str, str]]],
    news: list[dict[str, Any]],
    igv_1m: float | None,
    igv_ytd: float | None,
    ref_date: dt.date,
) -> str:
    """Assemble the complete Cybersecurity Theme Markdown briefing from pre-computed analytics."""
    lines: list[str] = []
    lines.extend(_render_cyber_executive_and_scorecard(ctx))
    lines.extend(_render_cyber_etf_and_subsector_sections(etfs, stocks, ctx.u, ctx.trig, igv_1m, igv_ytd, deps=deps))
    lines.extend(
        _render_cyber_comps_and_threat_sections(
            stocks, ctx.u["derived"], revisions, ctx.kev, ctx.ransomware, sec_n,
            ctx.sec105_30, ctx.sec105_90, ctx.sec801_30, ref_date, deps=deps,
            eps_pe_quadrants=ctx.eps_pe_quadrants,
        )
    )
    lines.extend(_render_cyber_vendor_news_and_boundary(ctx.kev, news, deps=deps))
    return "\n".join(lines) + "\n"
