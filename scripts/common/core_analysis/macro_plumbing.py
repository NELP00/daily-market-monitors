"""Pure Layer 0 funding-plumbing, long-end equity-competition, FCI impulse, and spillover logic.

Provider-neutral, stdlib-only analytical primitives for rates and credit monitors:
  1. `is_calendar_turn_date`: identifies routine month-end / quarter-end funding turn dates.
  2. `evaluate_repo_funding_stress`: calendar-filtered SOFR vs. IORB (EFFR fallback) reserve-scarcity
     classifier enforcing persistence (>=3 sessions) or non-turn acute stress.
  3. `evaluate_long_end_and_fci_impulse`: 30Y nominal/real equity-competition watch paired with
     63D/126D (13W/26W) financial-conditions and real-yield impulses.
  4. `evaluate_software_private_credit_spillover`: co-movement diagnostic between software equity
     drawdowns and private-credit BDC/manager proxies.
"""

from __future__ import annotations

import datetime as dt
import math
from typing import Any, Sequence


def _finite(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def is_calendar_turn_date(d: dt.date) -> bool:
    """Return True when `d` sits on a routine month-end / quarter-end balance-sheet turn window.

    Covers:
      - Last 2 calendar days of any month (or Friday when Sat/Sun end the month).
      - First calendar day of any month (settlement carry-over).
    """
    if d.day == 1:
        return True
    if (d + dt.timedelta(days=2)).month != d.month:
        return True
    if d.weekday() == 4 and (d + dt.timedelta(days=3)).month != d.month:
        return True
    return False


def evaluate_repo_funding_stress(
    sofr_history: Sequence[tuple[str, float, float | None]],
    *,
    iorb_rate: float | None = None,
    effr_rate: float | None = None,
    spread_bp_threshold: float = 10.0,
    p99_anchor_bp_threshold: float = 20.0,
    min_persist_days: int = 3,
) -> dict[str, Any]:
    """Evaluate calendar-adjusted repo funding tightness using SOFR vs. IORB (EFFR fallback).

    Requires multi-day persistence (`>= min_persist_days`) to override month/quarter-end turn
    filtering, preventing routine calendar-turn repo spikes from triggering false alarms.
    """
    cleaned: list[tuple[dt.date, str, float, float | None]] = []
    seen: set[str] = set()
    for row in sofr_history:
        d_s = str(row[0] or "")[:10]
        s_val = _finite(row[1])
        p99_val = _finite(row[2]) if len(row) >= 3 else None
        if not d_s or d_s in seen or s_val is None:
            continue
        try:
            d_obj = dt.date.fromisoformat(d_s)
        except ValueError:
            continue
        seen.add(d_s)
        cleaned.append((d_obj, d_s, s_val, p99_val))

    cleaned.sort(key=lambda r: r[0])
    iorb_f = _finite(iorb_rate)
    effr_f = _finite(effr_rate)

    if not cleaned:
        return {
            "available": False,
            "anchor_name": "IORB" if iorb_f is not None else ("EFFR" if effr_f is not None else ""),
            "anchor_rate": iorb_f if iorb_f is not None else effr_f,
            "sofr_iorb_bp": None,
            "sofr_effr_bp": None,
            "p99_anchor_bp": None,
            "persist_days": 0,
            "non_turn_stressed_days": 0,
            "latest_is_turn": False,
            "state": "UNAVAILABLE",
            "alert_active": False,
            "note": "SOFR history unavailable",
        }

    latest_d, latest_iso, latest_sofr, latest_p99 = cleaned[-1]
    latest_is_turn = is_calendar_turn_date(latest_d)

    anchor_name = "IORB" if iorb_f is not None else ("EFFR" if effr_f is not None else "")
    anchor_rate = iorb_f if iorb_f is not None else effr_f

    sofr_iorb_bp = round((latest_sofr - iorb_f) * 100.0, 1) if iorb_f is not None else None
    sofr_effr_bp = round((latest_sofr - effr_f) * 100.0, 1) if effr_f is not None else None
    latest_spread_bp = (
        round((latest_sofr - anchor_rate) * 100.0, 1) if anchor_rate is not None else None
    )
    p99_anchor_bp = (
        round((latest_p99 - anchor_rate) * 100.0, 1)
        if (latest_p99 is not None and anchor_rate is not None)
        else None
    )

    persist_days = 0
    non_turn_stressed_days = 0
    if anchor_rate is not None:
        for d_obj, _ds, s_val, _p99 in reversed(cleaned):
            sp_bp = (s_val - anchor_rate) * 100.0
            if sp_bp >= spread_bp_threshold:
                persist_days += 1
                if not is_calendar_turn_date(d_obj):
                    non_turn_stressed_days += 1
            else:
                break

    alert_active = False
    if latest_spread_bp is None:
        state = "UNAVAILABLE"
        note = "Policy anchor rate unavailable"
    elif persist_days >= min_persist_days:
        state = "REPO FUNDING TIGHTENING"
        alert_active = True
        note = (
            f"SOFR − {anchor_name} {latest_spread_bp:+.1f} bp persisted {persist_days} consecutive sessions "
            f"(>= {min_persist_days}d reserve-scarcity gate)"
        )
    elif latest_spread_bp >= spread_bp_threshold and latest_is_turn:
        state = "MONTH/QUARTER-END TURN (FILTERED)"
        note = (
            f"SOFR − {anchor_name} {latest_spread_bp:+.1f} bp on routine calendar turn ({latest_iso}, "
            f"{persist_days}/{min_persist_days}d) — filtered as window-dressing"
        )
    elif latest_spread_bp >= spread_bp_threshold and not latest_is_turn:
        if non_turn_stressed_days >= 2 or (
            p99_anchor_bp is not None and p99_anchor_bp >= p99_anchor_bp_threshold
        ):
            state = "REPO FUNDING TIGHTENING"
            alert_active = True
            p99_txt = f" · p99 {p99_anchor_bp:+.1f} bp" if p99_anchor_bp is not None else ""
            note = (
                f"Non-turn SOFR − {anchor_name} {latest_spread_bp:+.1f} bp ({persist_days}d{p99_txt}) — "
                f"acute reserve tightness"
            )
        else:
            state = "WATCH — 1D ELEVATED"
            note = (
                f"Single-session non-turn SOFR − {anchor_name} {latest_spread_bp:+.1f} bp — "
                f"watching for persistence (>= {min_persist_days}d)"
            )
    elif latest_spread_bp >= 4.0:
        state = "MONTH/QUARTER-END TURN" if latest_is_turn else "MILD RESERVE TIGHTNESS"
        note = f"SOFR − {anchor_name} {latest_spread_bp:+.1f} bp ({'calendar turn' if latest_is_turn else 'mild tightness'})"
    else:
        state = "ORDERLY"
        note = f"Orderly repo funding (SOFR − {anchor_name} {latest_spread_bp:+.1f} bp)"

    return {
        "available": True,
        "as_of": latest_iso,
        "anchor_name": anchor_name,
        "anchor_rate": anchor_rate,
        "sofr_iorb_bp": sofr_iorb_bp,
        "sofr_effr_bp": sofr_effr_bp,
        "latest_spread_bp": latest_spread_bp,
        "p99_anchor_bp": p99_anchor_bp,
        "persist_days": persist_days,
        "non_turn_stressed_days": non_turn_stressed_days,
        "latest_is_turn": latest_is_turn,
        "state": state,
        "alert_active": alert_active,
        "note": note,
    }


def evaluate_long_end_and_fci_impulse(
    us30y: float | None,
    real30y: float | None,
    *,
    fci_series: Sequence[tuple[str, float]] = (),
    real10_chg_63d_bp: float | None = None,
    real10_chg_126d_bp: float | None = None,
    us10y_chg_63d_bp: float | None = None,
    us30y_threshold: float = 5.00,
    real30y_threshold: float = 2.60,
) -> dict[str, Any]:
    """Evaluate 30Y nominal/real equity-competition threshold & 63D/126D FCI / real-rate impulse."""
    y30 = _finite(us30y)
    r30 = _finite(real30y)
    r10_63 = _finite(real10_chg_63d_bp)
    r10_126 = _finite(real10_chg_126d_bp)
    y10_63 = _finite(us10y_chg_63d_bp)

    eq_comp = (y30 is not None and y30 >= us30y_threshold) or (
        r30 is not None and r30 >= real30y_threshold
    )
    eq_watch = (y30 is not None and y30 >= us30y_threshold - 0.25) or (
        r30 is not None and r30 >= real30y_threshold - 0.20
    )
    if eq_comp:
        long_end_state = "EQUITY COMPETITION ACTIVE"
    elif eq_watch:
        long_end_state = "LONG-END WATCH"
    elif y30 is not None or r30 is not None:
        long_end_state = "CONTAINED"
    else:
        long_end_state = "UNAVAILABLE"

    cleaned_fci: list[tuple[str, float]] = []
    seen: set[str] = set()
    for d_raw, val in fci_series:
        ds = str(d_raw or "")[:10]
        fv = _finite(val)
        if not ds or ds in seen or fv is None:
            continue
        seen.add(ds)
        cleaned_fci.append((ds, fv))
    cleaned_fci.sort(key=lambda x: x[0])

    fci_latest = cleaned_fci[-1][1] if cleaned_fci else None
    fci_as_of = cleaned_fci[-1][0] if cleaned_fci else ""
    # Weekly series: ~13 weeks ≈ 63 trading sessions; ~26 weeks ≈ 126 trading sessions
    fci_13w_chg = (
        round(fci_latest - cleaned_fci[-14][1], 3)
        if (fci_latest is not None and len(cleaned_fci) >= 14)
        else None
    )
    fci_26w_chg = (
        round(fci_latest - cleaned_fci[-27][1], 3)
        if (fci_latest is not None and len(cleaned_fci) >= 27)
        else None
    )

    if fci_13w_chg is not None:
        if fci_13w_chg <= -0.10:
            fci_state = "EASING IMPULSE (TAILWIND)"
        elif fci_13w_chg >= 0.10:
            fci_state = "TIGHTENING IMPULSE (HEADWIND)"
        else:
            fci_state = "STABLE / NEUTRAL"
    elif r10_63 is not None:
        if r10_63 <= -25.0:
            fci_state = "RATES EASING IMPULSE"
        elif r10_63 >= 25.0:
            fci_state = "RATES TIGHTENING IMPULSE"
        else:
            fci_state = "STABLE / NEUTRAL"
    else:
        fci_state = "UNAVAILABLE"

    return {
        "us30y": round(y30, 2) if y30 is not None else None,
        "real30y": round(r30, 2) if r30 is not None else None,
        "equity_competition_active": eq_comp,
        "long_end_state": long_end_state,
        "fci_latest": round(fci_latest, 3) if fci_latest is not None else None,
        "fci_as_of": fci_as_of,
        "fci_13w_chg": fci_13w_chg,
        "fci_26w_chg": fci_26w_chg,
        "real10_chg_63d_bp": round(r10_63, 1) if r10_63 is not None else None,
        "real10_chg_126d_bp": round(r10_126, 1) if r10_126 is not None else None,
        "us10y_chg_63d_bp": round(y10_63, 1) if y10_63 is not None else None,
        "fci_impulse_state": fci_state,
    }


def evaluate_software_private_credit_spillover(
    igv_1m: float | None,
    bizd_1m: float | None,
    owl_1m: float | None,
    obdc_1m: float | None,
    *,
    igv_sma200: float | None = None,
    bizd_sma200: float | None = None,
    obdc_arcc_spread_bp: float | None = None,
) -> dict[str, Any]:
    """Track whether software equity drawdowns are spilling into private-credit BDC/SPV lenders."""
    igv_m = _finite(igv_1m)
    bizd_m = _finite(bizd_1m)
    owl_m = _finite(owl_1m)
    obdc_m = _finite(obdc_1m)
    igv_200 = _finite(igv_sma200)
    bizd_200 = _finite(bizd_sma200)
    bdc_spr = _finite(obdc_arcc_spread_bp)

    if igv_m is None and bizd_m is None and owl_m is None and obdc_m is None:
        return {
            "available": False,
            "state": "UNAVAILABLE",
            "spillover_active": False,
            "note": "Software and private-credit equity proxies unavailable",
        }

    sw_stress = (igv_m is not None and igv_m <= -6.0) or (
        igv_200 is not None and igv_200 <= -5.0
    )
    pc_flags: list[str] = []
    if bizd_m is not None and bizd_m <= -4.0:
        pc_flags.append(f"BIZD 1M {bizd_m:+.1f}%")
    elif bizd_200 is not None and bizd_200 <= -5.0:
        pc_flags.append(f"BIZD vs 200D {bizd_200:+.1f}%")
    if owl_m is not None and owl_m <= -8.0:
        pc_flags.append(f"OWL 1M {owl_m:+.1f}%")
    if obdc_m is not None and obdc_m <= -5.0:
        pc_flags.append(f"OBDC 1M {obdc_m:+.1f}%")
    if bdc_spr is not None and bdc_spr >= 50.0:
        pc_flags.append(f"OBDC−ARCC {bdc_spr:+.0f}bp")

    pc_stress = bool(pc_flags)
    spillover_active = sw_stress and pc_stress

    if spillover_active:
        state = "SOFTWARE → PRIVATE-CREDIT SPILLOVER"
        note = (
            f"Software drawdown spilling into private-credit lenders ({', '.join(pc_flags)}) — "
            f"watch direct-lending AI/SaaS credit marks"
        )
    elif sw_stress and not pc_stress:
        state = "SOFTWARE DRAWDOWN (CREDIT CONTAINED)"
        note = "Software equities under pressure while BDC/private-credit lenders hold firm — equity multiple reset, not credit contagion"
    elif pc_stress and not sw_stress:
        state = "PRIVATE-CREDIT IDIOSYNCRATIC STRESS"
        note = f"Private-credit weakness ({', '.join(pc_flags)}) without broad software drawdown"
    else:
        state = "ALIGNED / CONTAINED"
        note = "Software equities and private-credit lenders contained"

    return {
        "available": True,
        "igv_1m": round(igv_m, 2) if igv_m is not None else None,
        "bizd_1m": round(bizd_m, 2) if bizd_m is not None else None,
        "owl_1m": round(owl_m, 2) if owl_m is not None else None,
        "obdc_1m": round(obdc_m, 2) if obdc_m is not None else None,
        "igv_sma200": round(igv_200, 2) if igv_200 is not None else None,
        "bizd_sma200": round(bizd_200, 2) if bizd_200 is not None else None,
        "software_stress": sw_stress,
        "private_credit_stress": pc_stress,
        "pc_flags": pc_flags,
        "spillover_active": spillover_active,
        "state": state,
        "note": note,
    }
