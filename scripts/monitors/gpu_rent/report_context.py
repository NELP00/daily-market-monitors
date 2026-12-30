"""Jinja2 template context builders (rows, OTPI summary, pricing signals) for GPU Rent Monitor.

Extracted from ``scripts/monitors/monitor_gpu_rent.py`` for Single Responsibility (SRP) and
Dependency Inversion (DIP): Ornn metadata constants and ``_fmt_signed_pct`` are injected via
``GpuRentReportContextDeps`` so this module has zero circular imports back into the monitor.
"""

from __future__ import annotations

import datetime as dt
import statistics
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class GpuRentReportContextDeps:
    """Injected Ornn catalog metadata and sign formatter keeping view-model builders acyclic."""

    ornn_all_gpus: Sequence[tuple[str, str, str]]
    ornn_otpi_classes: Sequence[tuple[str, str, str]]
    ornn_otpi_labs: Sequence[tuple[str, str, str]]
    fmt_signed_pct: Callable[[float | None], str]


def _build_gloom_index_rows(
    gloom_index: dict[str, dict[str, Any]],
    nebius: dict[str, dict[str, float | None]],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if not gloom_index:
        return rows
    for gpu_key in ["B300", "B200", "H200 SXM", "H100 SXM"]:
        gd = gloom_index.get(gpu_key, {})
        latest = gd.get("latest")
        monthly = gd.get("monthly", {})
        if latest is None:
            continue
        if "2025-12-01" in monthly:
            base_px = monthly["2025-12-01"]
            base_lbl = f"${base_px:.2f} (Dec '25)"
        elif monthly:
            first_k = sorted(monthly.keys())[0]
            base_px = monthly[first_k]
            mo_lbl = dt.datetime.strptime(first_k, "%Y-%m-%d").strftime("%b '%y")
            base_lbl = f"${base_px:.2f} ({mo_lbl})"
        else:
            base_px = None
            base_lbl = "—"
        chg_str = f"**{(latest / base_px - 1.0) * 100.0:+.1f}%**" if base_px else "—"

        settle = gd.get("settle_latest")
        settle_chg = gd.get("settle_chg", "")
        if settle is not None:
            settle_str = f"**${settle:.2f}** ({settle_chg})" if settle_chg else f"**${settle:.2f}**"
            spread_str = f"{(settle / latest - 1.0) * 100.0:+.1f}%"
        else:
            settle_str = "—"
            spread_str = "—"

        nb_od = nebius.get(gpu_key, {}).get("on_demand")
        vs_mkt = f"**{(nb_od / latest - 1.0) * 100.0:+.1f}%**" if nb_od else "—"
        rows.append(
            {
                "gpu": gpu_key,
                "base_lbl": base_lbl,
                "latest": latest,
                "chg_str": chg_str,
                "settle_str": settle_str,
                "spread_str": spread_str,
                "vs_mkt": vs_mkt,
            }
        )
    return rows


def _build_provider_rows(
    nebius: dict[str, dict[str, float | None]],
    coreweave: dict[str, dict[str, float | None]],
) -> list[dict[str, str]]:
    provider_rows: list[dict[str, str]] = []
    for gpu in ["B300", "B200", "H200 SXM", "H100 SXM", "A100 SXM", "L40S"]:
        nb = nebius.get(gpu, {})
        cw = coreweave.get(gpu, {})
        if not nb and not cw:
            continue
        nb_px = nb.get("on_demand")
        cw_od = cw.get("on_demand")
        nb_od = f"**${nb_px:.2f}**" if nb_px is not None else "—"
        if cw_od is not None:
            cw_str = f"${cw_od:.2f}" + (f" (${cw['spot']:.2f})" if cw.get("spot") is not None else "")
        elif cw.get("spot") is not None:
            cw_str = f"— (${cw['spot']:.2f} spot)"
        else:
            cw_str = "—"
        nb_vs_cw = f"**{(nb_px / cw_od - 1.0) * 100.0:+.1f}%**" if (nb_px is not None and cw_od) else "—"
        provider_rows.append(
            {
                "gpu": gpu,
                "nb_od": nb_od,
                "cw_str": cw_str,
                "nb_vs_cw": nb_vs_cw,
            }
        )
    return provider_rows


def _build_reserved_lines(coreweave: dict[str, dict[str, float | None]]) -> list[str]:
    gb200 = coreweave.get("GB200 NVL72", {})
    gb300 = coreweave.get("GB300 NVL72", {})
    res_lines: list[str] = []
    if gb200:
        od_s = f"**${gb200['on_demand']:.2f}/GPU-hr** OD" if gb200.get("on_demand") else "Contact sales OD"
        sp_s = f"**${gb200['spot']:.2f}/GPU-hr** Spot" if gb200.get("spot") else ""
        res_lines.append(f"- **CoreWeave `GB200 NVL72` (per GPU):** {od_s}" + (f" · {sp_s}" if sp_s else ""))
    if gb300 and gb300.get("spot"):
        res_lines.append(f"- **CoreWeave `GB300 NVL72` (per GPU):** Contact sales OD · **${gb300['spot']:.2f}/GPU-hr** Spot")
    return res_lines


def _build_ornn_rows(
    ornn_index: dict[str, dict[str, Any]],
    gloom_index: dict[str, dict[str, Any]],
    nebius: dict[str, dict[str, float | None]],
    *,
    deps: GpuRentReportContextDeps,
) -> tuple[list[dict[str, str]], str]:
    rows: list[dict[str, str]] = []
    if not ornn_index:
        return rows, ""
    as_of = next((str(v.get("date") or "") for v in ornn_index.values() if v.get("date")), "")
    for canon, _api_name, bbg in deps.ornn_all_gpus:
        od = ornn_index.get(canon)
        if not od or od.get("settle") is None:
            continue
        settle = float(od["settle"])
        g_settle = gloom_index.get(canon, {}).get("settle_latest")
        nb_od = nebius.get(canon, {}).get("on_demand")
        vs_gloom = f"{(settle / g_settle - 1.0) * 100.0:+.1f}%" if g_settle else "—"
        vs_nb = f"**{(nb_od / settle - 1.0) * 100.0:+.1f}%**" if nb_od else "—"
        chg_30d = od.get("chg_30d")
        chg_30d_s = f"**{chg_30d:+.1f}%**" if chg_30d is not None else "—"
        # Include `/hr` inside `**...**` so web/server.js extractSummaryMetrics skips Ornn and matches Nebius.
        rows.append(
            {
                "gpu": canon,
                "settle": f"**${settle:.2f}/hr**",
                "chg_1d": deps.fmt_signed_pct(od.get("chg_1d")),
                "chg_7d": deps.fmt_signed_pct(od.get("chg_7d")),
                "chg_30d": chg_30d_s,
                "chg_90d": deps.fmt_signed_pct(od.get("chg_90d")),
                "vs_gloom": vs_gloom,
                "vs_nebius": vs_nb,
                "bbg": f"`{bbg}`" if bbg else "—",
            }
        )
    return rows, as_of


def _history_span_days(history: list[tuple[str, float]]) -> int:
    if len(history) < 2:
        return 0
    try:
        return (dt.date.fromisoformat(history[-1][0][:10]) - dt.date.fromisoformat(history[0][0][:10])).days
    except ValueError:
        return 0


def _build_otpi_section(ornn_otpi: dict[str, Any] | None, *, deps: GpuRentReportContextDeps) -> tuple[list[dict[str, str]], str, str]:
    if not ornn_otpi:
        return [], "", ""
    classes = ornn_otpi.get("classes") or {}
    labs = ornn_otpi.get("labs") or {}
    as_of = str(ornn_otpi.get("date") or "")
    rows: list[dict[str, str]] = []

    for cls_key, label, default_cov in deps.ornn_otpi_classes:
        entry = classes.get(cls_key)
        if not entry or entry.get("latest") is None:
            continue
        val = float(entry["latest"])
        med = float(entry.get("med_5d") if entry.get("med_5d") is not None else val)
        c30 = entry.get("chg_30d")
        lp = entry.get("labs_priced")
        if lp:
            cov = f"{lp} closed labs" if cls_key == "closed" else f"{lp} open-weight labs"
        else:
            cov = default_cov
        rows.append(
            {
                "name": label,
                "latest": f"**${val:.4f}/Mtok**",
                "med_5d": f"${med:.4f}",
                "chg_7d": deps.fmt_signed_pct(entry.get("chg_7d")),
                "chg_30d": f"**{c30:+.1f}%**" if c30 is not None else "—",
                "chg_90d": deps.fmt_signed_pct(entry.get("chg_90d")),
                "coverage": cov,
            }
        )

    for lab_key, label, cov in deps.ornn_otpi_labs:
        entry = labs.get(lab_key)
        if not entry or entry.get("latest") is None:
            continue
        val = float(entry["latest"])
        med = float(entry.get("med_5d") if entry.get("med_5d") is not None else val)
        c30 = entry.get("chg_30d")
        rows.append(
            {
                "name": label,
                "latest": f"**${val:.4f}/Mtok**",
                "med_5d": f"${med:.4f}",
                "chg_7d": deps.fmt_signed_pct(entry.get("chg_7d")),
                "chg_30d": f"**{c30:+.1f}%**" if c30 is not None else "—",
                "chg_90d": deps.fmt_signed_pct(entry.get("chg_90d")),
                "coverage": cov,
            }
        )

    otpi_summary = ""
    closed = classes.get("closed") or {}
    open_c = classes.get("open") or {}
    c_med5 = closed.get("med_5d")
    o_med5 = open_c.get("med_5d")
    c_lat = closed.get("latest")
    o_lat = open_c.get("latest")
    if c_med5 and o_med5 and c_lat and o_lat and float(o_med5) > 0 and float(o_lat) > 0:
        ratio_5d = float(c_med5) / float(o_med5)
        ratio_spot = float(c_lat) / float(o_lat)
        c_hist = closed.get("history") or []
        o_hist = open_c.get("history") or []
        ratio_3m: float | None = None
        if _history_span_days(c_hist) >= 85 and _history_span_days(o_hist) >= 85:
            c_base = statistics.median(v for _, v in c_hist[:5]) if len(c_hist) >= 10 else float(c_hist[0][1])
            o_base = statistics.median(v for _, v in o_hist[:5]) if len(o_hist) >= 10 else float(o_hist[0][1])
            if o_base > 0:
                ratio_3m = c_base / o_base

        c_30 = closed.get("chg_30d")
        o_30 = open_c.get("chg_30d")
        o_90 = open_c.get("chg_90d")
        if c_30 is not None and c_30 <= -15.0:
            regime_note = (
                "Frontier Warning — closed-lab token pricing compressing sharply alongside compute; "
                "verify frontier demand elasticity"
            )
        elif (
            c_30 is not None
            and c_30 >= -5.0
            and ((o_30 is not None and o_30 <= -8.0) or (o_90 is not None and o_90 <= -20.0))
        ):
            regime_note = (
                "Bifurcated — closed-lab frontier pricing resilient while open-weight inference deflates "
                "(supports Blackwell moat over legacy spot)"
            )
        elif c_30 is not None and c_30 >= 0.0:
            regime_note = "Firm — closed-lab inference pricing stable to rising"
        else:
            regime_note = "Softening — modest closed-lab token price drift; monitor alongside Blackwell OCPI"

        otpi_summary = (
            f"**Closed / Open Frontier Premium:** **{ratio_5d:.1f}×** (5D med; spot {ratio_spot:.1f}×"
            + (f", vs. **{ratio_3m:.1f}×** 3M ago" if ratio_3m else "")
            + f") — *{regime_note}.*"
        )

    return rows, as_of, otpi_summary


def _build_pricing_signals(
    nebius: dict[str, dict[str, float | None]],
    coreweave: dict[str, dict[str, float | None]],
    gloom_index: dict[str, dict[str, Any]],
    ornn_index: dict[str, dict[str, Any]] | None = None,
    ornn_otpi: dict[str, Any] | None = None,
    *,
    deps: GpuRentReportContextDeps,
) -> list[str]:
    signals: list[str] = []
    ornn = ornn_index or {}
    for gpu in ["B300", "B200", "H200 SXM", "H100 SXM"]:
        nb_od = nebius.get(gpu, {}).get("on_demand")
        cw_od = coreweave.get(gpu, {}).get("on_demand")
        mkt_idx = gloom_index.get(gpu, {}).get("latest")
        settle = gloom_index.get(gpu, {}).get("settle_latest")
        ornn_data = ornn.get(gpu, {})
        ornn_px = ornn_data.get("settle")
        parts: list[str] = []
        if nb_od and cw_od:
            parts.append(f"Nebius vs CoreWeave: **{(nb_od / cw_od - 1.0) * 100.0:+.1f}%**")
        if nb_od and ornn_px:
            parts.append(f"vs Ornn OCPI: **{(nb_od / ornn_px - 1.0) * 100.0:+.1f}%**")
        if nb_od and mkt_idx:
            parts.append(f"vs Gloom Index: **{(nb_od / mkt_idx - 1.0) * 100.0:+.1f}%**")
        if settle and mkt_idx:
            parts.append(f"Gloom List→Settle: **{(settle / mkt_idx - 1.0) * 100.0:+.1f}%**")
        delta_bits: list[str] = []
        if ornn_data.get("chg_1d") is not None:
            delta_bits.append(f"1D {ornn_data['chg_1d']:+.1f}%")
        if ornn_data.get("chg_7d") is not None:
            delta_bits.append(f"1W {ornn_data['chg_7d']:+.1f}%")
        if ornn_data.get("chg_30d") is not None:
            delta_bits.append(f"1M **{ornn_data['chg_30d']:+.1f}%**")
        if delta_bits:
            parts.append("Ornn Δ: " + " / ".join(delta_bits))
        if parts:
            signals.append(f"- **{gpu}:** " + " · ".join(parts))
    otpi_classes = (ornn_otpi or {}).get("classes") or {}
    closed = otpi_classes.get("closed") or {}
    open_c = otpi_classes.get("open") or {}
    c_med5 = closed.get("med_5d")
    o_med5 = open_c.get("med_5d")
    if c_med5 and o_med5 and float(o_med5) > 0:
        ratio_5d = float(c_med5) / float(o_med5)
        c30 = deps.fmt_signed_pct(closed.get("chg_30d"))
        c90 = deps.fmt_signed_pct(closed.get("chg_90d"))
        o30 = deps.fmt_signed_pct(open_c.get("chg_30d"))
        o90 = deps.fmt_signed_pct(open_c.get("chg_90d"))
        signals.append(
            f"- **Inference Output (Ornn OTPI 5D Med):** Closed **${float(c_med5):.4f}/Mtok** "
            f"(1M {c30} / 3M {c90}) vs Open **${float(o_med5):.4f}/Mtok** "
            f"(1M {o30} / 3M {o90}) · Closed/Open moat **{ratio_5d:.1f}×**"
        )
    return signals
