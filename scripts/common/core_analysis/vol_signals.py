"""Layer 0 provider-neutral volatility-surface diagnostics and desk-banner precedence (stdlib only).

Implements:
- Roll-off-linked Post-Crush VRP Healing detection (single source of truth with 21D/5D vol-control roll-offs)
- Rolling 42-session Spot-Up / Vol-Up euphoria frequency with 1Y empirical percentile ranking
- Cross-index volatility & 25-delta skew divergence regime + energy-vol shock alert
- 4-tier Desk Banner Precedence resolver preventing contradictory risk-on vs. systemic alerts
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from scripts.common.core_analysis.timeseries import compute_percentile


@dataclass(frozen=True)
class DeskAlert:
    """Single tactical or risk alert eligible for deterministic 4-tier banner resolution.

    Tiers:
        1: Systemic / forced unwind (suppresses Tier 3-4 constructive banners)
        2: Macro / cross-asset / energy vol shock (caps Tier 3 constructive banners)
        3: Vol-surface healing / hedge-pricing regime
        4: Execution timing / liquidity nuance
    """

    tier: int
    code: str
    text: str
    direction: str = "neutral"  # "defensive" | "constructive" | "neutral"


def detect_post_crush_vrp_healing(
    *,
    vrp_21d: float | None,
    vrp_5d: float | None,
    delta_5d_pp: float | None,
    delta_21d_pp: float | None,
    vix_ratio: float | None,
    vix_5d_chg: float | None = None,
) -> dict[str, Any]:
    """Identify negative 21D VRP driven by post-shock vol crush & positive roll-off re-leveraging fuel.

    Requires all four conditions so the healing tag can never contradict the vol-control roll-off schedule:
    1. Trailing 21D VRP is negative (`<= -2.0` pts)
    2. Short-window 5D VRP has already flipped positive (`> 0.0` pts)
    3. Vol term structure is back in contango (`vix_ratio < 1.00`)
    4. Exact roll-off model projects mechanical buying (`delta_21d_pp >= +10.0` or `delta_5d_pp >= +1.5`)
    """
    neg_21d = vrp_21d is not None and vrp_21d <= -2.0
    pos_5d = vrp_5d is not None and vrp_5d > 0.0
    in_contango = vix_ratio is not None and vix_ratio < 1.00
    rolloff_bid = bool(
        (delta_21d_pp is not None and delta_21d_pp >= 10.0)
        or (delta_5d_pp is not None and delta_5d_pp >= 1.5)
    )
    vix_crush_confirmed = bool(vix_5d_chg is not None and vix_5d_chg <= -2.0)
    active = bool(neg_21d and pos_5d and in_contango and rolloff_bid)

    note = ""
    if active:
        bits: list[str] = []
        if delta_5d_pp is not None:
            bits.append(f"5D `{delta_5d_pp:+.1f}pp`")
        if delta_21d_pp is not None:
            bits.append(f"21D `{delta_21d_pp:+.1f}pp`")
        crush_s = f", 5D vol `{vix_5d_chg:+.1f}` pts" if vix_crush_confirmed and vix_5d_chg is not None else ""
        roll_s = " / ".join(bits)
        note = (
            f"Post-Crush VRP Healing (`21D {vrp_21d:+.1f}` vs `5D {vrp_5d:+.1f}` pts{crush_s}; "
            f"roll-off pipeline {roll_s}) — trailing shocks exiting, not complacent gamma"
        )
    return {
        "active": active,
        "vix_crush_confirmed": vix_crush_confirmed,
        "rolloff_bid": rolloff_bid,
        "note": note,
    }


def compute_spot_vol_euphoria(
    spot_series: Sequence[tuple[str, float]],
    vol_series: Sequence[tuple[str, float]],
    *,
    window: int = 42,
    min_up_days: int = 8,
    up_ret_min_pct: float = 0.15,
    vol_up_min_pts: float = 0.25,
    vol_up_min_pct: float = 1.5,
    burst_ret_min_pct: float = 0.50,
    burst_vol_min_pts: float = 0.50,
) -> dict[str, Any]:
    """Measure rolling Spot-Up / Vol-Up frequency on strictly date-aligned spot & implied-vol series.

    Uses a 42-session window (~20-24 up days) ranked against its own 1Y trailing rolling history to avoid
    small-sample binomial noise, plus an acute single-session burst flag.
    """
    vol_map: dict[str, float] = {}
    for d, v in vol_series:
        ds = str(d or "")[:10]
        if ds and v > 0:
            vol_map[ds] = float(v)

    aligned: list[tuple[str, float, float]] = []
    seen: set[str] = set()
    for d, s in spot_series:
        ds = str(d or "")[:10]
        if not ds or ds in seen or s <= 0 or ds not in vol_map:
            continue
        seen.add(ds)
        aligned.append((ds, float(s), vol_map[ds]))
    aligned.sort(key=lambda row: row[0])

    if len(aligned) < 2:
        return {
            "as_of": aligned[-1][0] if aligned else "",
            "window": window,
            "obs": 0,
            "up_days": 0,
            "up_vol_up_days": 0,
            "rate_pct": None,
            "pct_1y": None,
            "rolling_windows": 0,
            "latest_spot_ret_pct": None,
            "latest_vol_chg_pts": None,
            "latest_burst": False,
            "sufficient_sample": False,
            "euphoria_active": False,
        }

    # Daily aligned transitions: (date, spot_ret_pct, vol_chg_pts, is_up_day, is_vol_up)
    daily: list[tuple[str, float, float, bool, bool]] = []
    for i in range(1, len(aligned)):
        prev_s, prev_v = aligned[i - 1][1], aligned[i - 1][2]
        cur_d, cur_s, cur_v = aligned[i]
        spot_ret = ((cur_s / prev_s) - 1.0) * 100.0
        vol_chg = cur_v - prev_v
        vol_chg_pct = ((cur_v / prev_v) - 1.0) * 100.0
        is_up = spot_ret >= up_ret_min_pct
        is_vol_up = vol_chg >= vol_up_min_pts or vol_chg_pct >= vol_up_min_pct
        daily.append((cur_d, spot_ret, vol_chg, is_up, is_vol_up))

    rolling_rates: list[float] = []
    if len(daily) >= window:
        for end in range(window, len(daily) + 1):
            sl = daily[end - window : end]
            u_cnt = sum(1 for row in sl if row[3])
            if u_cnt >= min_up_days:
                uv_cnt = sum(1 for row in sl if row[3] and row[4])
                rolling_rates.append(round((uv_cnt / u_cnt) * 100.0, 1))

    cur_slice = daily[-window:] if len(daily) >= window else daily
    up_days = sum(1 for row in cur_slice if row[3])
    up_vol_up_days = sum(1 for row in cur_slice if row[3] and row[4])
    sufficient_sample = up_days >= min_up_days
    rate_pct = round((up_vol_up_days / up_days) * 100.0, 1) if up_days > 0 else None
    pct_1y = (
        compute_percentile(rate_pct, rolling_rates)
        if (rate_pct is not None and sufficient_sample and len(rolling_rates) >= 20)
        else None
    )

    latest_d, latest_ret, latest_vchg, _, _ = daily[-1]
    latest_burst = bool(latest_ret >= burst_ret_min_pct and latest_vchg >= burst_vol_min_pts)
    if sufficient_sample and rate_pct is not None:
        if pct_1y is not None:
            sustained_euphoria = pct_1y >= 85.0 and rate_pct >= 35.0
        else:
            sustained_euphoria = rate_pct >= 50.0
    else:
        sustained_euphoria = False
    euphoria_active = bool(sustained_euphoria or latest_burst)

    return {
        "as_of": latest_d,
        "window": window,
        "obs": len(daily),
        "up_days": up_days,
        "up_vol_up_days": up_vol_up_days,
        "rate_pct": rate_pct,
        "pct_1y": pct_1y,
        "rolling_windows": len(rolling_rates),
        "latest_spot_ret_pct": round(latest_ret, 2),
        "latest_vol_chg_pts": round(latest_vchg, 2),
        "latest_burst": latest_burst,
        "sufficient_sample": sufficient_sample,
        "euphoria_active": euphoria_active,
    }


def compute_vol_divergence_regime(
    *,
    vxn_spread: float | None,
    vxn_spread_pct: float | None,
    rvx_spread_pct: float | None,
    vix_pct: float | None,
    ovx_pct: float | None,
    spy_skew_25d: float | None = None,
    qqq_skew_25d: float | None = None,
) -> dict[str, Any]:
    """Classify cross-index vol divergence (Nasdaq/Small-Cap vs. S&P) and energy-vol shock alert."""
    ovx_alert = bool(ovx_pct is not None and ovx_pct >= 90.0)
    skew_25d_diff = (
        round(qqq_skew_25d - spy_skew_25d, 1)
        if (qqq_skew_25d is not None and spy_skew_25d is not None)
        else None
    )

    if (
        vix_pct is not None
        and vix_pct >= 80.0
        and (
            (vxn_spread_pct is not None and vxn_spread_pct >= 60.0)
            or (rvx_spread_pct is not None and rvx_spread_pct >= 60.0)
        )
    ):
        regime = "BROAD SYSTEMIC STRESS"
        note = "Broad index & cross-cap implied vol elevated together — macro de-risking dominates"
    elif (
        vxn_spread_pct is not None
        and vxn_spread_pct >= 80.0
        and (vix_pct is None or vix_pct < 65.0)
    ):
        regime = "IDIOSYNCRATIC TECH/SEMI STRESS"
        note = "Nasdaq vol premium stretched vs. contained S&P vol — localized tech/AI stress, not broad liquidation"
    elif (
        vix_pct is not None
        and vix_pct >= 65.0
        and vxn_spread_pct is not None
        and vxn_spread_pct <= 35.0
    ):
        regime = "MACRO INDEX HEDGE BID"
        note = "Broad S&P vol bid outpacing Nasdaq premium — macro/index tail hedging active"
    else:
        regime = "NORMAL"
        note = (
            "Tech/AI vol premium elevated over S&P"
            if (vxn_spread is not None and vxn_spread >= 4.5)
            else "Normal cross-index vol spread"
        )

    return {
        "regime": regime,
        "ovx_alert": ovx_alert,
        "skew_25d_diff": skew_25d_diff,
        "note": note,
    }


def resolve_desk_banner_precedence(candidates: Sequence[DeskAlert]) -> dict[str, Any]:
    """Order desk alerts by 4-tier precedence and suppress contradictory constructive banners under Tier 1.

    Rules:
    - Deduplicate by ``code`` keeping the highest-priority (lowest ``tier``) occurrence.
    - Tier 1 active => suppress Tier 3-4 alerts with ``direction == "constructive"``.
    - Tier 2 active (without Tier 1) => append macro/energy veto caveat to Tier 3 constructive alerts.
    """
    best_by_code: dict[str, tuple[int, DeskAlert]] = {}
    for idx, alert in enumerate(candidates):
        prev = best_by_code.get(alert.code)
        if prev is None or alert.tier < prev[1].tier:
            best_by_code[alert.code] = (idx, alert)

    ordered = [pair[1] for pair in sorted(best_by_code.values(), key=lambda p: (p[1].tier, p[0]))]
    has_tier1 = any(a.tier == 1 for a in ordered)
    has_tier2 = any(a.tier == 2 for a in ordered)

    active: list[dict[str, Any]] = []
    suppressed_codes: list[str] = []
    for alert in ordered:
        if has_tier1 and alert.tier >= 3 and alert.direction == "constructive":
            suppressed_codes.append(alert.code)
            continue
        rendered_text = alert.text
        if has_tier2 and not has_tier1 and alert.tier == 3 and alert.direction == "constructive":
            rendered_text = f"{rendered_text} _(capped by Tier 2 macro/energy veto)_"
        active.append(
            {
                "tier": alert.tier,
                "code": alert.code,
                "direction": alert.direction,
                "text": rendered_text,
            }
        )

    highest_tier = active[0]["tier"] if active else None
    summary_line = " · ".join(f"[T{a['tier']}] {a['text']}" for a in active)
    return {
        "active": active,
        "suppressed_codes": suppressed_codes,
        "highest_tier": highest_tier,
        "summary_line": summary_line,
    }
