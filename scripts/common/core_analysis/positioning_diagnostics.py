"""Layer 0 provider-neutral positioning scorecard decomposition and healing checklist (stdlib only).

Provides:
- ``decompose_scorecard_pillars``: partitions the existing 9 scorecard signal rows into 5 MECE
  subtotals whose sum plus ``vol_cluster_adj`` equals ``pm_score["total"]`` identically (zero
  competing composite index).
- ``build_healing_checklist``: deterministic 7-item mechanical reset/healing checklist showing
  which risk gates have cleared and which still constrain gross exposure.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

# MECE partition of the 9 positioning scorecard rows (0-based indices) into 5 pillars.
# Each tuple: (pillar_id, display_label, csv_column, row_indices, min_raw, max_raw)
PILLAR_SPECS: tuple[tuple[str, str, str, tuple[int, ...], int, int], ...] = (
    ("vol_carry", "Vol & Carry", "pillar_vol_carry", (0, 2), -4, 3),
    ("dispersion_options", "Dispersion & Options", "pillar_dispersion_options", (1, 3), -3, 3),
    ("systematic_flows", "Systematic Flows", "pillar_systematic_flows", (4, 5), -4, 4),
    ("factor_futures", "Factor & Futures", "pillar_factor_futures", (6, 7), -4, 3),
    ("macro_credit", "Macro & Credit Veto", "pillar_macro_credit", (8,), -2, 0),
)

HEALING_CHECKLIST_REGIMES: frozenset[str] = frozenset(
    {
        "MECHANICAL FLUSH",
        "FRAGILE / TRIGGER CLIFF",
        "CROWDED / AIR-POCKET",
        "SYSTEMATIC RE-RISKING",
    }
)


def _pillar_status(pillar_id: str, score: int) -> str:
    if pillar_id == "macro_credit":
        if score <= -2:
            return "VETO"
        if score < 0:
            return "WATCH"
        return "CLEAR"
    if score > 0:
        return "TAILWIND"
    if score < 0:
        return "DRAG"
    return "NEUTRAL"


def decompose_scorecard_pillars(
    rows: Sequence[tuple[str, str, int, str]],
    *,
    vol_cluster_adj: int = 0,
    prior_pillar_scores: Mapping[str, int] | None = None,
) -> dict[str, Any]:
    """Partition the 9 scorecard rows into 5 MECE subtotals summing identically with ``vol_cluster_adj`` to total.

    Guarantees: ``sum(p["score"] for p in pillars) + vol_cluster_adj == sum(r[2] for r in rows) + vol_cluster_adj``.
    """
    prior = prior_pillar_scores or {}
    pillars: list[dict[str, Any]] = []
    raw_sum = 0
    for pid, label, csv_col, indices, p_min, p_max in PILLAR_SPECS:
        member_signals: list[tuple[str, int]] = []
        p_score = 0
        for idx in indices:
            if 0 <= idx < len(rows):
                sig_name, _, sig_sc, _ = rows[idx]
                member_signals.append((sig_name, int(sig_sc)))
                p_score += int(sig_sc)
        raw_sum += p_score
        prev_val = prior.get(pid)
        delta_5d = (p_score - int(prev_val)) if prev_val is not None else None
        pillars.append(
            {
                "id": pid,
                "label": label,
                "csv_col": csv_col,
                "score": p_score,
                "min_score": p_min,
                "max_score": p_max,
                "status": _pillar_status(pid, p_score),
                "delta_5d": delta_5d,
                "signals": member_signals,
            }
        )

    total_check = raw_sum + int(vol_cluster_adj)
    leaders = [f"{p['label']} ({p['score']:+d})" for p in pillars if p["score"] > 0]
    laggards = [f"{p['label']} ({p['score']:+d})" for p in pillars if p["score"] < 0]
    if leaders and laggards:
        divergence_note = f"Tailwinds: {', '.join(leaders)} · Drags/Vetoes: {', '.join(laggards)}"
    elif leaders:
        divergence_note = f"Broad constructive alignment across {', '.join(leaders)}"
    elif laggards:
        divergence_note = f"Broad defensive drag across {', '.join(laggards)}"
    else:
        divergence_note = "All 5 pillars balanced at neutral"

    return {
        "pillars": pillars,
        "raw_sum": raw_sum,
        "vol_cluster_adj": int(vol_cluster_adj),
        "total": total_check,
        "by_id": {p["id"]: p for p in pillars},
        "divergence_note": divergence_note,
    }


def build_healing_checklist(
    *,
    regime: str,
    pm_total: int,
    forced_unwind: bool,
    eff_vix_ratio: float | None,
    vix_live_spike: bool = False,
    vvix: float | None = None,
    vvix_pct_1y: float | None = None,
    post_crush_healing: bool = False,
    vol_ctrl_flow: str | None = None,
    vol_ctrl_delta_21d: float | None = None,
    primary_cta: int | None = None,
    has_cliff: bool = False,
    has_fresh_breach: bool = False,
    tsmom_5d_chg: int | None = None,
    factor_stress: bool = False,
    sphb_splv_1w: float | None = None,
    in_buyback_blackout: bool = False,
    macro_veto_score: int = 0,
    ovx_alert: bool = False,
) -> dict[str, Any]:
    """Evaluate 7 mechanical healing gates to track stress resolution against book hysteresis."""
    items: list[dict[str, str]] = []

    def _add(gate: str, status: str, reading: str) -> None:
        items.append({"gate": gate, "status": status, "reading": reading})

    # 1. Vol Term Structure
    if eff_vix_ratio is None:
        _add("Vol Term Structure", "UNAVAIL", "Term ratio unavailable")
    elif eff_vix_ratio >= 1.00 or vix_live_spike:
        _add("Vol Term Structure", "FAIL", f"Backwardation / live spike (`ratio {eff_vix_ratio:.3f}`)")
    elif eff_vix_ratio >= 0.95:
        _add("Vol Term Structure", "WARN", f"Flat / watch curve (`ratio {eff_vix_ratio:.3f}`)")
    else:
        _add("Vol Term Structure", "PASS", f"Calm contango (`ratio {eff_vix_ratio:.3f} < 0.95`)")

    # 2. Dealer Vol-of-Vol
    if vvix is None:
        _add("Dealer Vol-of-Vol", "UNAVAIL", "Vol-of-vol unavailable")
    elif vvix >= 115.0:
        _add("Dealer Vol-of-Vol", "FAIL", f"Elevated vol-of-vol (`{vvix:.1f} >= 115`)")
    elif vvix >= 100.0 and (vvix_pct_1y is None or vvix_pct_1y > 60.0):
        _add("Dealer Vol-of-Vol", "WARN", f"Moderately elevated (`{vvix:.1f}`)")
    else:
        _add("Dealer Vol-of-Vol", "PASS", f"Normalized (`{vvix:.1f}`)")

    # 3. Vol-Control Roll-Off / Post-Crush Healing
    if not vol_ctrl_flow:
        _add("Vol-Control Roll-Off", "UNAVAIL", "Vol-control flow unavailable")
    elif vol_ctrl_flow == "FORCED SELLING":
        _add("Vol-Control Roll-Off", "FAIL", "Active `FORCED SELLING`")
    elif post_crush_healing or vol_ctrl_flow == "MECHANICAL BUYING" or (
        vol_ctrl_delta_21d is not None and vol_ctrl_delta_21d >= 10.0
    ):
        d21_s = f" (`21D {vol_ctrl_delta_21d:+.1f}pp`)" if vol_ctrl_delta_21d is not None else ""
        lbl = "Post-Crush VRP Healing / re-leveraging bid" if post_crush_healing else f"`{vol_ctrl_flow}` / positive pipeline"
        _add("Vol-Control Roll-Off", "PASS", f"{lbl}{d21_s}")
    else:
        _add("Vol-Control Roll-Off", "WARN", f"`{vol_ctrl_flow}` — awaiting stronger shock roll-off")

    # 4. CTA Trend & Cliffs
    if primary_cta is None:
        _add("CTA Trend & Cliffs", "UNAVAIL", "CTA trend unavailable")
    elif primary_cta < -25 or (tsmom_5d_chg is not None and tsmom_5d_chg <= -30):
        _add("CTA Trend & Cliffs", "FAIL", f"Short/flushing trend (`{primary_cta:+d}`)")
    elif has_cliff or has_fresh_breach or primary_cta < 0:
        tags: list[str] = []
        if has_cliff:
            tags.append("sell cliff")
        if has_fresh_breach:
            tags.append("fresh breach")
        tag_s = f" ({', '.join(tags)})" if tags else ""
        _add("CTA Trend & Cliffs", "WARN", f"Fragile trend (`{primary_cta:+d}`){tag_s}")
    else:
        _add("CTA Trend & Cliffs", "PASS", f"Constructive trend (`{primary_cta:+d}`), no active cliffs")

    # 5. Factor & Pod Tape
    if factor_stress:
        _add("Factor & Pod Tape", "FAIL", "AI-semi / momentum drawdown below 200-DMA thresholds")
    elif sphb_splv_1w is not None and sphb_splv_1w <= -3.5:
        _add("Factor & Pod Tape", "WARN", f"Fast 1W high-beta wobble (`{sphb_splv_1w:+.1f}%`)")
    else:
        _add("Factor & Pod Tape", "PASS", "No active 200-DMA pod drawdown")

    # 6. Corporate Buyback Window
    if in_buyback_blackout:
        _add("Corporate Buyback Window", "WARN", "Earnings blackout active — mechanical corporate bid paused")
    else:
        _add("Corporate Buyback Window", "PASS", "Window open — corporate buyback support active")

    # 7. Macro, Rates & Credit Veto
    if macro_veto_score <= -2:
        _add("Macro & Credit Veto", "FAIL", "Dual rates + credit veto (`-2`) capping gross")
    elif macro_veto_score < 0 or ovx_alert:
        extra = " + energy vol shock" if ovx_alert else ""
        _add("Macro & Credit Veto", "WARN", f"Single macro/credit headwind (`{macro_veto_score:+d}`){extra}")
    else:
        _add("Macro & Credit Veto", "PASS", "Rates, duration vol & credit clear (`0`)")

    evaluable = [it for it in items if it["status"] != "UNAVAIL"]
    passed = sum(1 for it in evaluable if it["status"] == "PASS")
    failed_gates = [it["gate"] for it in items if it["status"] == "FAIL"]
    show = bool(regime in HEALING_CHECKLIST_REGIMES or pm_total < 2 or forced_unwind)

    if not failed_gates and evaluable and passed >= len(evaluable) - 1:
        verdict = f"{passed}/{len(evaluable)} gates clear — technical healing mature"
    elif failed_gates:
        verdict = f"{passed}/{len(evaluable)} gates clear — blockers: {', '.join(failed_gates)}"
    else:
        verdict = f"{passed}/{len(evaluable)} gates clear — partial healing in progress"

    return {
        "show": show,
        "items": items,
        "passed": passed,
        "evaluable": len(evaluable),
        "failed_gates": failed_gates,
        "verdict": verdict,
    }
