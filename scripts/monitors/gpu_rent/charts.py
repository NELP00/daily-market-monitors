"""SVG trend chart generators for Cloud GPU Rental Pricing (OCPI/Gloom & OTPI).

Extracted from ``scripts/monitors/monitor_gpu_rent.py`` for Single Responsibility (SRP) and
Dependency Inversion (DIP): ``fmt_signed_pct`` is injected from ``monitor_gpu_rent.py`` so this
module stays purely focused on SVG rendering with zero circular imports.
"""

from __future__ import annotations

import datetime as dt
import statistics
from collections.abc import Callable
from pathlib import Path
from typing import Any

from scripts.common.io.svg import render_svg_document

MARKET_CHART_SERIES = [
    ("b300_idx", "B300", "B300", "#a78bfa"),
    ("b200_idx", "B200", "B200", "#38bdf8"),
    ("h200_idx", "H200 SXM", "H200", "#34d399"),
    ("h100_idx", "H100 SXM", "H100", "#fbbf24"),
]


def _delta_color(val: float | None) -> str:
    if val is None:
        return "#94a3b8"
    if val <= -8.0:
        return "#f87171"
    if val < 0.0:
        return "#f59e0b"
    return "#34d399"


def _render_single_panel_svg(
    market_rows: list[dict[str, str]],
    nebius: dict[str, dict[str, float | None]],
    ornn: dict[str, dict[str, Any]],
    svg_path: Path,
    max_points: int = 90,
) -> None:
    """Fallback single-panel SVG (880x390) when Ornn 90D history is unavailable."""
    recent = market_rows[-max_points:]
    dates = [r["date"] for r in recent]
    n = len(dates)

    width, height = 880, 390
    pad_l, pad_r, pad_t, pad_b = 62, 210, 56, 52
    plot_w = width - pad_l - pad_r
    plot_h = height - pad_t - pad_b

    all_vals: list[float] = []
    series_points: list[tuple[str, str, str, str, list[tuple[int, float]]]] = []
    for col, gpu_key, short_lbl, color in MARKET_CHART_SERIES:
        pts: list[tuple[int, float]] = []
        for idx, r in enumerate(recent):
            raw = (r.get(col) or "").strip()
            if raw:
                try:
                    v = float(raw)
                    pts.append((idx, v))
                    all_vals.append(v)
                except ValueError:
                    pass
        nb_px = nebius.get(gpu_key, {}).get("on_demand")
        if nb_px is not None:
            all_vals.append(nb_px)
        ornn_px = ornn.get(gpu_key, {}).get("settle")
        if ornn_px is not None:
            all_vals.append(float(ornn_px))
        if pts:
            series_points.append((col, gpu_key, short_lbl, color, pts))

    y_max = max(all_vals) if all_vals else 11.0
    y_top = max(4.0, float(int(y_max) + 2))
    y_min = 0.0

    def x_pos(i: int) -> float:
        if n <= 1:
            return pad_l + plot_w / 2.0
        return pad_l + (i / (n - 1)) * plot_w

    def y_pos(val: float) -> float:
        return pad_t + plot_h - ((val - y_min) / (y_top - y_min)) * plot_h

    def fmt_date_lbl(iso: str, gran: str) -> str:
        try:
            d = dt.datetime.strptime(iso, "%Y-%m-%d")
            return d.strftime("%b '%y") if gran == "monthly" else d.strftime("%b %d")
        except ValueError:
            return iso[5:] if len(iso) >= 10 else iso

    span_lbl = f"{dates[0][:7]} to {dates[-1]}" if n >= 2 else (dates[0] if dates else "N/A")
    svg: list[str] = [
        f'<text x="{pad_l}" y="28" fill="#f8fafc" font-size="16" font-weight="700">Cloud GPU Rental Market Index Trend ($/GPU-hr)</text>',
        f'<text x="{pad_l}" y="44" fill="#94a3b8" font-size="11">Window: {span_lbl} ({n} pts) · Gloom List Index vs. Ornn OCPI &amp; Nebius</text>',
    ]

    y_steps = 5
    for step in range(y_steps + 1):
        val = y_min + (y_top - y_min) * (step / y_steps)
        yp = y_pos(val)
        dash = "" if step == 0 else ' stroke-dasharray="3,4"'
        svg.append(f'<line x1="{pad_l}" y1="{yp:.1f}" x2="{pad_l + plot_w}" y2="{yp:.1f}" stroke="#1e293b" stroke-width="1"{dash}/>')
        svg.append(f'<text x="{pad_l - 10}" y="{yp + 4:.1f}" fill="#94a3b8" font-size="11" text-anchor="end">${val:.0f}</text>')

    svg.append(f'<line x1="{pad_l}" y1="{pad_t}" x2="{pad_l}" y2="{pad_t + plot_h}" stroke="#334155" stroke-width="1.2"/>')
    svg.append(f'<line x1="{pad_l}" y1="{pad_t + plot_h}" x2="{pad_l + plot_w}" y2="{pad_t + plot_h}" stroke="#334155" stroke-width="1.2"/>')

    if n == 1:
        tick_indices = [0]
    else:
        max_ticks = min(6, n)
        tick_indices = sorted({round(i * (n - 1) / (max_ticks - 1)) for i in range(max_ticks)})
    for idx in tick_indices:
        xp = x_pos(idx)
        d_lbl = fmt_date_lbl(dates[idx], recent[idx].get("granularity", "daily"))
        svg.append(f'<line x1="{xp:.1f}" y1="{pad_t + plot_h}" x2="{xp:.1f}" y2="{pad_t + plot_h + 5}" stroke="#475569" stroke-width="1"/>')
        svg.append(f'<text x="{xp:.1f}" y="{pad_t + plot_h + 20}" fill="#94a3b8" font-size="11" text-anchor="middle">{d_lbl}</text>')

    legend_x = pad_l + plot_w + 18
    legend_y = pad_t + 16
    svg.append(f'<text x="{legend_x}" y="{legend_y - 6}" fill="#94a3b8" font-size="10" font-weight="600">MARKET INDEX · OCPI · NEBIUS</text>')

    for s_idx, (_col, gpu_key, short_lbl, color, pts) in enumerate(series_points):
        if len(pts) >= 2:
            poly = " ".join(f"{x_pos(i):.1f},{y_pos(v):.1f}" for i, v in pts)
            svg.append(f'<polyline fill="none" stroke="{color}" stroke-width="2.5" stroke-linejoin="round" stroke-linecap="round" points="{poly}"/>')

        last_i, last_val = pts[-1]
        svg.append(f'<circle cx="{x_pos(last_i):.1f}" cy="{y_pos(last_val):.1f}" r="4.0" fill="{color}" stroke="#f8fafc" stroke-width="1.2"/>')

        nx = x_pos(n - 1)
        ornn_raw = ornn.get(gpu_key, {}).get("settle")
        ornn_px = float(ornn_raw) if ornn_raw is not None else None
        if ornn_px is not None:
            oy = y_pos(ornn_px)
            svg.append(
                f'<rect x="{nx - 3.8:.1f}" y="{oy - 3.8:.1f}" width="7.6" height="7.6" '
                f'fill="#0f172a" stroke="{color}" stroke-width="1.8"/>'
            )

        nb_px = nebius.get(gpu_key, {}).get("on_demand")
        if nb_px is not None:
            ny = y_pos(nb_px)
            svg.append(
                f'<polygon points="{nx:.1f},{ny - 4.5:.1f} {nx + 4.5:.1f},{ny:.1f} {nx:.1f},{ny + 4.5:.1f} {nx - 4.5:.1f},{ny:.1f}" '
                f'fill="#0f172a" stroke="{color}" stroke-width="1.8"/>'
            )

        ly = legend_y + 20 + s_idx * 48
        svg.append(f'<line x1="{legend_x}" y1="{ly}" x2="{legend_x + 18}" y2="{ly}" stroke="{color}" stroke-width="2.6"/>')
        svg.append(f'<text x="{legend_x + 24}" y="{ly + 4}" fill="#f8fafc" font-size="12" font-weight="700">{short_lbl}</text>')
        svg.append(f'<text x="{width - 16}" y="{ly + 4}" fill="#f8fafc" font-size="12" font-weight="700" text-anchor="end">${last_val:.2f}</text>')
        if ornn_px is not None and nb_px is not None:
            diff_pct = (nb_px / ornn_px - 1.0) * 100.0
            diff_color = "#34d399" if diff_pct <= 0 else "#f59e0b"
            svg.append(
                f'<text x="{legend_x + 24}" y="{ly + 19}" fill="#94a3b8" font-size="9.5">OCPI ${ornn_px:.2f} · NBIS ${nb_px:.2f} '
                f'<tspan fill="{diff_color}">({diff_pct:+.0f}%)</tspan></text>'
            )
        elif ornn_px is not None:
            svg.append(
                f'<text x="{legend_x + 24}" y="{ly + 19}" fill="#94a3b8" font-size="10">OCPI: ${ornn_px:.2f}</text>'
            )
        elif nb_px is not None:
            diff_pct = (nb_px / last_val - 1.0) * 100.0
            diff_color = "#34d399" if diff_pct <= 0 else "#f59e0b"
            svg.append(
                f'<text x="{legend_x + 24}" y="{ly + 19}" fill="#94a3b8" font-size="10">Nebius: ${nb_px:.2f} '
                f'<tspan fill="{diff_color}">({diff_pct:+.1f}%)</tspan></text>'
            )

    svg.append(
        f'<text x="{pad_l + plot_w / 2:.1f}" y="{height - 12}" fill="#64748b" font-size="11" text-anchor="middle">'
        "Lines: Gloom Public GPU Index · Squares: Ornn OCPI today · Diamonds: Nebius OD today</text>"
    )

    doc = render_svg_document(
        width,
        height,
        svg,
        background="#0f172a",
        radius=12,
        stroke="#1e293b",
        extra_attrs='font-family="-apple-system, BlinkMacSystemFont, \'Segoe UI\', Roboto, sans-serif"',
    )
    svg_path.parent.mkdir(parents=True, exist_ok=True)
    svg_path.write_text(doc, encoding="utf-8")


def generate_trend_svg(
    market_rows: list[dict[str, str]],
    nebius: dict[str, dict[str, float | None]],
    svg_path: Path,
    max_points: int = 90,
    ornn_index: dict[str, dict[str, Any]] | None = None,
    *,
    fmt_signed_pct: Callable[[float | None], str],
) -> None:
    """Generate a dual-panel SVG (Ornn OCPI 90D daily + Gloom list index), falling back to single-panel."""
    ornn = ornn_index or {}
    has_ornn_hist = any(
        len(ornn.get(gpu_key, {}).get("history") or []) >= 2
        for _col, gpu_key, _lbl, _color in MARKET_CHART_SERIES
    )
    if not has_ornn_hist:
        _render_single_panel_svg(market_rows, nebius, ornn, svg_path, max_points=max_points)
        return

    width, height = 920, 640
    pad_l, pad_r = 62, 258
    plot_w = width - pad_l - pad_r
    legend_x = pad_l + plot_w + 18

    def _fmt_short_date(iso: str, monthly: bool = False) -> str:
        try:
            d = dt.datetime.strptime(iso, "%Y-%m-%d")
            return d.strftime("%b '%y") if monthly else d.strftime("%b %d")
        except ValueError:
            return iso[5:] if len(iso) >= 10 else iso

    svg: list[str] = []

    # ---- Top Panel: Ornn OCPI 90-Day Daily Transacted Trend ----
    top_y, top_h = 56, 236
    ornn_dates = sorted(
        {
            ts
            for _col, gpu_key, _lbl, _color in MARKET_CHART_SERIES
            for ts, _v in (ornn.get(gpu_key, {}).get("history") or [])
        }
    )[-max_points:]
    ornn_n = len(ornn_dates)
    ornn_date_idx = {d: i for i, d in enumerate(ornn_dates)}

    top_vals: list[float] = []
    top_series: list[tuple[str, str, str, list[tuple[int, float]]]] = []
    for _col, gpu_key, short_lbl, color in MARKET_CHART_SERIES:
        pts: list[tuple[int, float]] = []
        for ts, v in (ornn.get(gpu_key, {}).get("history") or []):
            if ts in ornn_date_idx and v is not None and v > 0:
                fv = float(v)
                pts.append((ornn_date_idx[ts], fv))
                top_vals.append(fv)
        nb_px = nebius.get(gpu_key, {}).get("on_demand")
        if nb_px is not None:
            top_vals.append(float(nb_px))
        if pts:
            top_series.append((gpu_key, short_lbl, color, pts))

    top_ymax = max(top_vals) if top_vals else 12.0
    top_ytop = max(4.0, float(int(top_ymax) + 2))

    def top_x(i: int) -> float:
        return pad_l + plot_w / 2.0 if ornn_n <= 1 else pad_l + (i / (ornn_n - 1)) * plot_w

    def top_y_pos(val: float) -> float:
        return top_y + top_h - (val / top_ytop) * top_h

    ornn_span = f"{ornn_dates[0]} to {ornn_dates[-1]}" if ornn_n >= 2 else (ornn_dates[0] if ornn_dates else "N/A")
    svg.append(f'<text x="{pad_l}" y="26" fill="#f8fafc" font-size="16" font-weight="700">Ornn OCPI 90-Day Transacted GPU Clearing Trend ($/GPU-hr)</text>')
    svg.append(f'<text x="{pad_l}" y="43" fill="#94a3b8" font-size="11">Window: {ornn_span} ({ornn_n}d settled trades) · Diamonds: Nebius OD today</text>')

    for step in range(6):
        val = top_ytop * (step / 5)
        yp = top_y_pos(val)
        dash = "" if step == 0 else ' stroke-dasharray="3,4"'
        svg.append(f'<line x1="{pad_l}" y1="{yp:.1f}" x2="{pad_l + plot_w}" y2="{yp:.1f}" stroke="#1e293b" stroke-width="1"{dash}/>')
        svg.append(f'<text x="{pad_l - 10}" y="{yp + 4:.1f}" fill="#94a3b8" font-size="11" text-anchor="end">${val:.0f}</text>')

    svg.append(f'<line x1="{pad_l}" y1="{top_y}" x2="{pad_l}" y2="{top_y + top_h}" stroke="#334155" stroke-width="1.2"/>')
    svg.append(f'<line x1="{pad_l}" y1="{top_y + top_h}" x2="{pad_l + plot_w}" y2="{top_y + top_h}" stroke="#334155" stroke-width="1.2"/>')

    top_ticks = [0] if ornn_n == 1 else sorted({round(i * (ornn_n - 1) / (min(6, ornn_n) - 1)) for i in range(min(6, ornn_n))})
    for idx in top_ticks:
        xp = top_x(idx)
        svg.append(f'<line x1="{xp:.1f}" y1="{top_y + top_h}" x2="{xp:.1f}" y2="{top_y + top_h + 5}" stroke="#475569" stroke-width="1"/>')
        svg.append(f'<text x="{xp:.1f}" y="{top_y + top_h + 20}" fill="#94a3b8" font-size="11" text-anchor="middle">{_fmt_short_date(ornn_dates[idx])}</text>')

    top_leg_y = top_y + 18
    svg.append(f'<text x="{legend_x}" y="{top_leg_y - 6}" fill="#94a3b8" font-size="10" font-weight="600">ORNN OCPI (1D / 1W / 1M)</text>')
    for s_idx, (gpu_key, short_lbl, color, pts) in enumerate(top_series):
        if len(pts) >= 2:
            poly = " ".join(f"{top_x(i):.1f},{top_y_pos(v):.1f}" for i, v in pts)
            svg.append(f'<polyline fill="none" stroke="{color}" stroke-width="2.4" stroke-linejoin="round" stroke-linecap="round" points="{poly}"/>')
        last_i, last_val = pts[-1]
        svg.append(f'<circle cx="{top_x(last_i):.1f}" cy="{top_y_pos(last_val):.1f}" r="4.0" fill="{color}" stroke="#f8fafc" stroke-width="1.2"/>')

        nb_px = nebius.get(gpu_key, {}).get("on_demand")
        if nb_px is not None:
            nx = top_x(ornn_n - 1)
            ny = top_y_pos(float(nb_px))
            svg.append(
                f'<polygon points="{nx:.1f},{ny - 4.5:.1f} {nx + 4.5:.1f},{ny:.1f} {nx:.1f},{ny + 4.5:.1f} {nx - 4.5:.1f},{ny:.1f}" '
                f'fill="#0f172a" stroke="{color}" stroke-width="1.8"/>'
            )

        od = ornn.get(gpu_key) or {}
        d1_s = fmt_signed_pct(od.get("chg_1d"))
        d7_s = fmt_signed_pct(od.get("chg_7d"))
        d30_v = od.get("chg_30d")
        d30_s = fmt_signed_pct(d30_v)
        d30_col = _delta_color(d30_v)

        ly = top_leg_y + 20 + s_idx * 50
        svg.append(f'<line x1="{legend_x}" y1="{ly}" x2="{legend_x + 18}" y2="{ly}" stroke="{color}" stroke-width="2.6"/>')
        svg.append(f'<text x="{legend_x + 24}" y="{ly + 4}" fill="#f8fafc" font-size="12" font-weight="700">{short_lbl}</text>')
        svg.append(f'<text x="{width - 16}" y="{ly + 4}" fill="#f8fafc" font-size="12" font-weight="700" text-anchor="end">${last_val:.2f}</text>')
        svg.append(
            f'<text x="{legend_x + 24}" y="{ly + 19}" fill="#94a3b8" font-size="9.5">1D {d1_s} · 1W {d7_s} · 1M '
            f'<tspan fill="{d30_col}" font-weight="600">{d30_s}</tspan></text>'
        )

    # Panel divider
    svg.append('<line x1="20" y1="330" x2="900" y2="330" stroke="#1e293b" stroke-width="1"/>')

    # ---- Bottom Panel: Gloom Long-Horizon Posted List Index ----
    bot_y, bot_h = 382, 204
    recent = market_rows[-max_points:]
    m_dates = [r["date"] for r in recent]
    m_n = len(m_dates)

    bot_vals: list[float] = []
    bot_series: list[tuple[str, str, str, list[tuple[int, float]]]] = []
    for col, gpu_key, short_lbl, color in MARKET_CHART_SERIES:
        pts = []
        for idx, r in enumerate(recent):
            raw = (r.get(col) or "").strip()
            if raw:
                try:
                    v = float(raw)
                    pts.append((idx, v))
                    bot_vals.append(v)
                except ValueError:
                    pass
        nb_px = nebius.get(gpu_key, {}).get("on_demand")
        if nb_px is not None:
            bot_vals.append(float(nb_px))
        ornn_px = ornn.get(gpu_key, {}).get("settle")
        if ornn_px is not None:
            bot_vals.append(float(ornn_px))
        if pts:
            bot_series.append((gpu_key, short_lbl, color, pts))

    bot_ymax = max(bot_vals) if bot_vals else 11.0
    bot_ytop = max(4.0, float(int(bot_ymax) + 2))

    def bot_x(i: int) -> float:
        return pad_l + plot_w / 2.0 if m_n <= 1 else pad_l + (i / (m_n - 1)) * plot_w

    def bot_y_pos(val: float) -> float:
        return bot_y + bot_h - (val / bot_ytop) * bot_h

    m_span = f"{m_dates[0][:7]} to {m_dates[-1]}" if m_n >= 2 else (m_dates[0] if m_dates else "N/A")
    svg.append(f'<text x="{pad_l}" y="356" fill="#f8fafc" font-size="14" font-weight="700">Gloom Multi-Cloud Posted List Index (Long-Horizon Backdrop)</text>')
    svg.append(f'<text x="{pad_l}" y="372" fill="#94a3b8" font-size="11">Window: {m_span} ({m_n} pts) · Gloom List Index vs. Ornn OCPI &amp; Nebius</text>')

    for step in range(5):
        val = bot_ytop * (step / 4)
        yp = bot_y_pos(val)
        dash = "" if step == 0 else ' stroke-dasharray="3,4"'
        svg.append(f'<line x1="{pad_l}" y1="{yp:.1f}" x2="{pad_l + plot_w}" y2="{yp:.1f}" stroke="#1e293b" stroke-width="1"{dash}/>')
        svg.append(f'<text x="{pad_l - 10}" y="{yp + 4:.1f}" fill="#94a3b8" font-size="11" text-anchor="end">${val:.0f}</text>')

    svg.append(f'<line x1="{pad_l}" y1="{bot_y}" x2="{pad_l}" y2="{bot_y + bot_h}" stroke="#334155" stroke-width="1.2"/>')
    svg.append(f'<line x1="{pad_l}" y1="{bot_y + bot_h}" x2="{pad_l + plot_w}" y2="{bot_y + bot_h}" stroke="#334155" stroke-width="1.2"/>')

    if m_n > 0:
        bot_ticks = [0] if m_n == 1 else sorted({round(i * (m_n - 1) / (min(6, m_n) - 1)) for i in range(min(6, m_n))})
        for idx in bot_ticks:
            xp = bot_x(idx)
            d_lbl = _fmt_short_date(m_dates[idx], recent[idx].get("granularity", "daily") == "monthly")
            svg.append(f'<line x1="{xp:.1f}" y1="{bot_y + bot_h}" x2="{xp:.1f}" y2="{bot_y + bot_h + 5}" stroke="#475569" stroke-width="1"/>')
            svg.append(f'<text x="{xp:.1f}" y="{bot_y + bot_h + 20}" fill="#94a3b8" font-size="11" text-anchor="middle">{d_lbl}</text>')

    bot_leg_y = bot_y + 18
    svg.append(f'<text x="{legend_x}" y="{bot_leg_y - 6}" fill="#94a3b8" font-size="10" font-weight="600">MARKET INDEX · OCPI · NEBIUS</text>')
    for s_idx, (gpu_key, short_lbl, color, pts) in enumerate(bot_series):
        if len(pts) >= 2:
            poly = " ".join(f"{bot_x(i):.1f},{bot_y_pos(v):.1f}" for i, v in pts)
            svg.append(f'<polyline fill="none" stroke="{color}" stroke-width="2.2" stroke-linejoin="round" stroke-linecap="round" points="{poly}"/>')
        last_i, last_val = pts[-1]
        svg.append(f'<circle cx="{bot_x(last_i):.1f}" cy="{bot_y_pos(last_val):.1f}" r="3.8" fill="{color}" stroke="#f8fafc" stroke-width="1.2"/>')

        nx = bot_x(m_n - 1)
        ornn_raw = ornn.get(gpu_key, {}).get("settle")
        ornn_px = float(ornn_raw) if ornn_raw is not None else None
        if ornn_px is not None:
            oy = bot_y_pos(ornn_px)
            svg.append(f'<rect x="{nx - 3.6:.1f}" y="{oy - 3.6:.1f}" width="7.2" height="7.2" fill="#0f172a" stroke="{color}" stroke-width="1.8"/>')
        nb_px = nebius.get(gpu_key, {}).get("on_demand")
        if nb_px is not None:
            ny = bot_y_pos(float(nb_px))
            svg.append(
                f'<polygon points="{nx:.1f},{ny - 4.2:.1f} {nx + 4.2:.1f},{ny:.1f} {nx:.1f},{ny + 4.2:.1f} {nx - 4.2:.1f},{ny:.1f}" '
                f'fill="#0f172a" stroke="{color}" stroke-width="1.8"/>'
            )

        ly = bot_leg_y + 20 + s_idx * 44
        svg.append(f'<line x1="{legend_x}" y1="{ly}" x2="{legend_x + 18}" y2="{ly}" stroke="{color}" stroke-width="2.4"/>')
        svg.append(f'<text x="{legend_x + 24}" y="{ly + 4}" fill="#f8fafc" font-size="12" font-weight="700">{short_lbl}</text>')
        svg.append(f'<text x="{width - 16}" y="{ly + 4}" fill="#f8fafc" font-size="12" font-weight="700" text-anchor="end">${last_val:.2f}</text>')
        if ornn_px is not None and nb_px is not None:
            diff_pct = (float(nb_px) / ornn_px - 1.0) * 100.0
            diff_color = "#34d399" if diff_pct <= 0 else "#f59e0b"
            svg.append(
                f'<text x="{legend_x + 24}" y="{ly + 19}" fill="#94a3b8" font-size="9.5">OCPI ${ornn_px:.2f} · NBIS ${float(nb_px):.2f} '
                f'<tspan fill="{diff_color}">({diff_pct:+.0f}%)</tspan></text>'
            )
        elif ornn_px is not None:
            svg.append(f'<text x="{legend_x + 24}" y="{ly + 19}" fill="#94a3b8" font-size="9.5">OCPI: ${ornn_px:.2f}</text>')
        elif nb_px is not None:
            diff_pct = (float(nb_px) / last_val - 1.0) * 100.0
            diff_color = "#34d399" if diff_pct <= 0 else "#f59e0b"
            svg.append(
                f'<text x="{legend_x + 24}" y="{ly + 19}" fill="#94a3b8" font-size="9.5">Nebius: ${float(nb_px):.2f} '
                f'<tspan fill="{diff_color}">({diff_pct:+.1f}%)</tspan></text>'
            )

    svg.append(
        f'<text x="{pad_l + plot_w / 2:.1f}" y="{height - 12}" fill="#64748b" font-size="11" text-anchor="middle">'
        "Top: Ornn OCPI daily transacted settles · Bottom: Gloom list index · Squares: OCPI · Diamonds: Nebius OD</text>"
    )

    doc = render_svg_document(
        width,
        height,
        svg,
        background="#0f172a",
        radius=12,
        stroke="#1e293b",
        extra_attrs='font-family="-apple-system, BlinkMacSystemFont, \'Segoe UI\', Roboto, sans-serif"',
    )
    svg_path.parent.mkdir(parents=True, exist_ok=True)
    svg_path.write_text(doc, encoding="utf-8")


OTPI_CLOSED_CHART_SERIES: tuple[tuple[str, str, str, str], ...] = (
    ("classes", "closed", "Closed Comp", "#a78bfa"),
    ("labs", "anthropic", "Anthropic", "#fb923c"),
    ("labs", "google", "Google", "#38bdf8"),
    ("labs", "openai", "OpenAI", "#34d399"),
)

OTPI_OPEN_CHART_SERIES: tuple[tuple[str, str, str, str], ...] = (
    ("classes", "open", "Open Comp", "#22d3ee"),
    ("labs", "deepseek", "DeepSeek", "#f472b6"),
)

_OTPI_MOAT_COLOR = "#fbbf24"


def _rolling_median_series(
    pts: list[tuple[str, float]],
    window: int = 5,
) -> list[tuple[str, float]]:
    """Compute trailing window-day median series for daily (iso_date, value) pairs."""
    if not pts:
        return []
    ordered = sorted(pts, key=lambda x: x[0])
    out: list[tuple[str, float]] = []
    for i, (ds, _v) in enumerate(ordered):
        vals = [v for _, v in ordered[max(0, i - window + 1) : i + 1] if v is not None and v > 0]
        if vals:
            out.append((ds, float(statistics.median(vals))))
    return out


def _nice_axis_top(raw_max: float, steps: int = 4) -> float:
    """Choose a clean rounded upper axis bound for fractional $/Mtok or ratio series."""
    if raw_max <= 0:
        return 1.0
    padded = raw_max * 1.12
    for inc in (0.01, 0.02, 0.025, 0.05, 0.1, 0.2, 0.25, 0.5, 1.0, 2.0, 5.0, 10.0, 20.0):
        step_raw = padded / steps
        if step_raw <= inc:
            return round(inc * steps, 4)
    return float(int(padded) + 4)


def _fmt_otpi_axis_dollar(val: float) -> str:
    if val >= 1.0 or val == 0.0:
        return f"${val:.2f}"
    if val < 0.05:
        return f"${val:.3f}"
    return f"${val:.2f}"


def generate_otpi_trend_svg(
    ornn_otpi: dict[str, Any] | None,
    svg_path: Path,
    max_points: int = 90,
    *,
    fmt_signed_pct: Callable[[float | None], str],
) -> bool:
    """Generate a dual-panel dark-theme SVG for Ornn OTPI (Closed Frontier top; Open-Weight + Moat bottom).

    Returns True when written, or False (without touching svg_path) if fewer than 2 points exist.
    """
    otpi = ornn_otpi or {}
    groups: dict[str, dict[str, Any]] = {
        "classes": otpi.get("classes") or {},
        "labs": otpi.get("labs") or {},
    }

    def _get_med_history(group: str, key: str) -> list[tuple[str, float]]:
        entry = groups.get(group, {}).get(key) or {}
        raw_hist = [
            (str(ts)[:10], float(v))
            for ts, v in (entry.get("history") or [])
            if ts and v is not None and float(v) > 0
        ]
        if not raw_hist:
            return []
        return _rolling_median_series(raw_hist, window=5)

    all_dates_set: set[str] = set()
    closed_med_map: dict[str, list[tuple[str, float]]] = {}
    open_med_map: dict[str, list[tuple[str, float]]] = {}
    for grp, key, _lbl, _col in OTPI_CLOSED_CHART_SERIES:
        med = _get_med_history(grp, key)
        if med:
            closed_med_map[key] = med
            all_dates_set.update(d for d, _v in med)
    for grp, key, _lbl, _col in OTPI_OPEN_CHART_SERIES:
        med = _get_med_history(grp, key)
        if med:
            open_med_map[key] = med
            all_dates_set.update(d for d, _v in med)

    dates = sorted(all_dates_set)[-max_points:]
    if len(dates) < 2:
        return False

    n = len(dates)
    date_idx = {d: i for i, d in enumerate(dates)}

    width, height = 920, 560
    pad_l, pad_r = 62, 258
    plot_w = width - pad_l - pad_r
    legend_x = pad_l + plot_w + 18

    def _fmt_short_date(iso: str) -> str:
        try:
            return dt.datetime.strptime(iso, "%Y-%m-%d").strftime("%b %d")
        except ValueError:
            return iso[5:] if len(iso) >= 10 else iso

    def x_pos(i: int) -> float:
        return pad_l + plot_w / 2.0 if n <= 1 else pad_l + (i / (n - 1)) * plot_w

    span_str = f"{dates[0]} to {dates[-1]} ({n}d)"
    ticks = [0] if n == 1 else sorted({round(i * (n - 1) / (min(6, n) - 1)) for i in range(min(6, n))})
    svg: list[str] = []

    # ---- Top Panel: Closed Frontier Output Pricing ($/Mtok, 5D Med) ----
    top_y, top_h = 56, 214
    top_vals: list[float] = []
    top_series: list[tuple[str, str, str, str, list[tuple[int, float]]]] = []
    for grp, key, short_lbl, color in OTPI_CLOSED_CHART_SERIES:
        pts = [(date_idx[d], v) for d, v in closed_med_map.get(key, []) if d in date_idx]
        if pts:
            top_vals.extend(v for _, v in pts)
            top_series.append((grp, key, short_lbl, color, pts))

    top_ytop = _nice_axis_top(max(top_vals) if top_vals else 1.0, steps=4)

    def top_y_pos(val: float) -> float:
        return top_y + top_h - (val / top_ytop) * top_h

    svg.append(
        f'<text x="{pad_l}" y="26" fill="#f8fafc" font-size="16" font-weight="700">'
        "Ornn OTPI 90-Day Closed Frontier Output Pricing ($/Mtok · 5D Med)</text>"
    )
    svg.append(
        f'<text x="{pad_l}" y="43" fill="#94a3b8" font-size="11">'
        f"Window: {span_str} · 5-day trailing median smooths OpenRouter model-mix noise</text>"
    )

    for step in range(5):
        val = top_ytop * (step / 4)
        yp = top_y_pos(val)
        dash = "" if step == 0 else ' stroke-dasharray="3,4"'
        svg.append(f'<line x1="{pad_l}" y1="{yp:.1f}" x2="{pad_l + plot_w}" y2="{yp:.1f}" stroke="#1e293b" stroke-width="1"{dash}/>')
        svg.append(f'<text x="{pad_l - 10}" y="{yp + 4:.1f}" fill="#94a3b8" font-size="11" text-anchor="end">{_fmt_otpi_axis_dollar(val)}</text>')

    svg.append(f'<line x1="{pad_l}" y1="{top_y}" x2="{pad_l}" y2="{top_y + top_h}" stroke="#334155" stroke-width="1.2"/>')
    svg.append(f'<line x1="{pad_l}" y1="{top_y + top_h}" x2="{pad_l + plot_w}" y2="{top_y + top_h}" stroke="#334155" stroke-width="1.2"/>')

    for idx in ticks:
        xp = x_pos(idx)
        svg.append(f'<line x1="{xp:.1f}" y1="{top_y + top_h}" x2="{xp:.1f}" y2="{top_y + top_h + 5}" stroke="#475569" stroke-width="1"/>')
        svg.append(f'<text x="{xp:.1f}" y="{top_y + top_h + 20}" fill="#94a3b8" font-size="11" text-anchor="middle">{_fmt_short_date(dates[idx])}</text>')

    top_leg_y = top_y + 18
    svg.append(f'<text x="{legend_x}" y="{top_leg_y - 6}" fill="#94a3b8" font-size="10" font-weight="600">CLOSED FRONTIER (5D MED · Δ)</text>')
    for s_idx, (grp, key, short_lbl, color, pts) in enumerate(top_series):
        if len(pts) >= 2:
            poly = " ".join(f"{x_pos(i):.1f},{top_y_pos(v):.1f}" for i, v in pts)
            svg.append(f'<polyline fill="none" stroke="{color}" stroke-width="2.3" stroke-linejoin="round" stroke-linecap="round" points="{poly}"/>')
        last_i, last_val = pts[-1]
        svg.append(f'<circle cx="{x_pos(last_i):.1f}" cy="{top_y_pos(last_val):.1f}" r="3.8" fill="{color}" stroke="#f8fafc" stroke-width="1.2"/>')

        entry = groups.get(grp, {}).get(key) or {}
        d7_s = fmt_signed_pct(entry.get("chg_7d"))
        d30_v = entry.get("chg_30d")
        d30_s = fmt_signed_pct(d30_v)
        d90_s = fmt_signed_pct(entry.get("chg_90d"))
        d30_col = _delta_color(d30_v)

        ly = top_leg_y + 20 + s_idx * 46
        svg.append(f'<line x1="{legend_x}" y1="{ly}" x2="{legend_x + 18}" y2="{ly}" stroke="{color}" stroke-width="2.6"/>')
        svg.append(f'<text x="{legend_x + 24}" y="{ly + 4}" fill="#f8fafc" font-size="12" font-weight="700">{short_lbl}</text>')
        svg.append(f'<text x="{width - 16}" y="{ly + 4}" fill="#f8fafc" font-size="12" font-weight="700" text-anchor="end">${last_val:.4f}</text>')
        svg.append(
            f'<text x="{legend_x + 24}" y="{ly + 19}" fill="#94a3b8" font-size="9.5">1W {d7_s} · 1M '
            f'<tspan fill="{d30_col}" font-weight="600">{d30_s}</tspan> · 3M {d90_s}</text>'
        )

    # Panel divider
    svg.append('<line x1="20" y1="310" x2="900" y2="310" stroke="#1e293b" stroke-width="1"/>')

    # ---- Bottom Panel: Open-Weight Deflation ($/Mtok, Left) vs. Closed/Open Moat (x, Right) ----
    bot_y, bot_h = 356, 158
    bot_vals: list[float] = []
    bot_series: list[tuple[str, str, str, str, list[tuple[int, float]]]] = []
    for grp, key, short_lbl, color in OTPI_OPEN_CHART_SERIES:
        pts = [(date_idx[d], v) for d, v in open_med_map.get(key, []) if d in date_idx]
        if pts:
            bot_vals.extend(v for _, v in pts)
            bot_series.append((grp, key, short_lbl, color, pts))

    closed_by_d = dict(closed_med_map.get("closed", []))
    open_by_d = dict(open_med_map.get("open", []))
    moat_pts: list[tuple[int, float]] = []
    for d in dates:
        cv = closed_by_d.get(d)
        ov = open_by_d.get(d)
        if cv is not None and ov is not None and ov > 0:
            moat_pts.append((date_idx[d], cv / ov))

    bot_ytop = _nice_axis_top(max(bot_vals) if bot_vals else 0.12, steps=4)
    moat_ytop = _nice_axis_top(max((v for _, v in moat_pts), default=20.0), steps=4)

    def bot_y_pos(val: float) -> float:
        return bot_y + bot_h - (val / bot_ytop) * bot_h

    def moat_y_pos(val: float) -> float:
        return bot_y + bot_h - (val / moat_ytop) * bot_h

    svg.append(
        f'<text x="{pad_l}" y="334" fill="#f8fafc" font-size="14" font-weight="700">'
        "Open-Weight Output Deflation ($/Mtok) vs. Closed/Open Frontier Moat (×)</text>"
    )
    svg.append(
        f'<text x="{pad_l}" y="349" fill="#94a3b8" font-size="11">'
        "Left axis: Open-weight 5D Med ($/Mtok) · Right axis (dashed): Closed/Open price multiple (×)</text>"
    )

    for step in range(5):
        l_val = bot_ytop * (step / 4)
        yp = bot_y_pos(l_val)
        dash = "" if step == 0 else ' stroke-dasharray="3,4"'
        svg.append(f'<line x1="{pad_l}" y1="{yp:.1f}" x2="{pad_l + plot_w}" y2="{yp:.1f}" stroke="#1e293b" stroke-width="1"{dash}/>')
        svg.append(f'<text x="{pad_l - 10}" y="{yp + 4:.1f}" fill="#94a3b8" font-size="11" text-anchor="end">{_fmt_otpi_axis_dollar(l_val)}</text>')
        if moat_pts:
            r_val = moat_ytop * (step / 4)
            svg.append(f'<text x="{pad_l + plot_w + 8}" y="{yp + 4:.1f}" fill="{_OTPI_MOAT_COLOR}" font-size="10.5" text-anchor="start">{r_val:.0f}×</text>')

    svg.append(f'<line x1="{pad_l}" y1="{bot_y}" x2="{pad_l}" y2="{bot_y + bot_h}" stroke="#334155" stroke-width="1.2"/>')
    svg.append(f'<line x1="{pad_l}" y1="{bot_y + bot_h}" x2="{pad_l + plot_w}" y2="{bot_y + bot_h}" stroke="#334155" stroke-width="1.2"/>')
    if moat_pts:
        svg.append(f'<line x1="{pad_l + plot_w}" y1="{bot_y}" x2="{pad_l + plot_w}" y2="{bot_y + bot_h}" stroke="#334155" stroke-width="1"/>')

    for idx in ticks:
        xp = x_pos(idx)
        svg.append(f'<line x1="{xp:.1f}" y1="{bot_y + bot_h}" x2="{xp:.1f}" y2="{bot_y + bot_h + 5}" stroke="#475569" stroke-width="1"/>')
        svg.append(f'<text x="{xp:.1f}" y="{bot_y + bot_h + 20}" fill="#94a3b8" font-size="11" text-anchor="middle">{_fmt_short_date(dates[idx])}</text>')

    # Shift legend right of the right-axis tick labels
    bot_leg_x = legend_x + 22
    bot_leg_y = bot_y + 18
    svg.append(f'<text x="{bot_leg_x}" y="{bot_leg_y - 6}" fill="#94a3b8" font-size="10" font-weight="600">OPEN-WEIGHT &amp; MOAT</text>')

    for s_idx, (grp, key, short_lbl, color, pts) in enumerate(bot_series):
        if len(pts) >= 2:
            poly = " ".join(f"{x_pos(i):.1f},{bot_y_pos(v):.1f}" for i, v in pts)
            svg.append(f'<polyline fill="none" stroke="{color}" stroke-width="2.3" stroke-linejoin="round" stroke-linecap="round" points="{poly}"/>')
        last_i, last_val = pts[-1]
        svg.append(f'<circle cx="{x_pos(last_i):.1f}" cy="{bot_y_pos(last_val):.1f}" r="3.8" fill="{color}" stroke="#f8fafc" stroke-width="1.2"/>')

        entry = groups.get(grp, {}).get(key) or {}
        d30_v = entry.get("chg_30d")
        d30_s = fmt_signed_pct(d30_v)
        d90_s = fmt_signed_pct(entry.get("chg_90d"))
        d30_col = _delta_color(d30_v)

        ly = bot_leg_y + 20 + s_idx * 44
        svg.append(f'<line x1="{bot_leg_x}" y1="{ly}" x2="{bot_leg_x + 18}" y2="{ly}" stroke="{color}" stroke-width="2.6"/>')
        svg.append(f'<text x="{bot_leg_x + 24}" y="{ly + 4}" fill="#f8fafc" font-size="12" font-weight="700">{short_lbl}</text>')
        svg.append(f'<text x="{width - 16}" y="{ly + 4}" fill="#f8fafc" font-size="12" font-weight="700" text-anchor="end">${last_val:.4f}</text>')
        svg.append(
            f'<text x="{bot_leg_x + 24}" y="{ly + 19}" fill="#94a3b8" font-size="9.5">1M '
            f'<tspan fill="{d30_col}" font-weight="600">{d30_s}</tspan> · 3M {d90_s}</text>'
        )

    if moat_pts:
        if len(moat_pts) >= 2:
            poly = " ".join(f"{x_pos(i):.1f},{moat_y_pos(v):.1f}" for i, v in moat_pts)
            svg.append(
                f'<polyline fill="none" stroke="{_OTPI_MOAT_COLOR}" stroke-width="2.1" '
                f'stroke-dasharray="5,3" stroke-linejoin="round" stroke-linecap="round" points="{poly}"/>'
            )
        last_mi, last_mv = moat_pts[-1]
        svg.append(f'<circle cx="{x_pos(last_mi):.1f}" cy="{moat_y_pos(last_mv):.1f}" r="3.6" fill="{_OTPI_MOAT_COLOR}" stroke="#f8fafc" stroke-width="1.2"/>')
        first_mv = moat_pts[0][1]
        ly = bot_leg_y + 20 + len(bot_series) * 44
        svg.append(f'<line x1="{bot_leg_x}" y1="{ly}" x2="{bot_leg_x + 18}" y2="{ly}" stroke="{_OTPI_MOAT_COLOR}" stroke-width="2.2" stroke-dasharray="4,2"/>')
        svg.append(f'<text x="{bot_leg_x + 24}" y="{ly + 4}" fill="#f8fafc" font-size="12" font-weight="700">C/O Moat</text>')
        svg.append(f'<text x="{width - 16}" y="{ly + 4}" fill="{_OTPI_MOAT_COLOR}" font-size="12" font-weight="700" text-anchor="end">{last_mv:.1f}×</text>')
        svg.append(f'<text x="{bot_leg_x + 24}" y="{ly + 19}" fill="#94a3b8" font-size="9.5">Start: {first_mv:.1f}× ({_fmt_short_date(dates[moat_pts[0][0]])})</text>')

    svg.append(
        f'<text x="{width / 2:.1f}" y="{height - 10}" fill="#64748b" font-size="10.5" text-anchor="middle">'
        "Source: Ornn OTPI (api.ornnai.com, 5D trailing median of OpenRouter output pricing) · Solid: $/Mtok (left) · Dashed: Closed/Open Moat × (right)</text>"
    )

    doc = render_svg_document(
        width,
        height,
        svg,
        background="#0f172a",
        radius=12,
        stroke="#1e293b",
        extra_attrs='font-family="-apple-system, BlinkMacSystemFont, \'Segoe UI\', Roboto, sans-serif"',
    )
    svg_path.parent.mkdir(parents=True, exist_ok=True)
    svg_path.write_text(doc, encoding="utf-8")
    return True
