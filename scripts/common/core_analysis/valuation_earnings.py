"""Pure Layer 0 valuation-vs-revision quadrant and variance-stripped earnings move analytics.

Provider-neutral, stdlib-only analytical primitives shared by single-stock and thematic
equity monitors:
  1. `strip_baseline_straddle_variance`: isolates pure 1-day binary earnings-implied move
     out of a multi-day front ATM straddle by stripping baseline diffusive daily variance.
  2. `compute_post_earnings_asymmetry`: compares post-earnings realized 1D move against
     the pre-event variance-stripped (or raw fallback) implied move.
  3. `classify_eps_pe_quadrant`: 63-session forward-EPS vs. forward-P/E quadrant classifier
     with an explicit fiscal-year roll-over jump guard and price-trend filter so pure price
     drawdowns cannot spoof earnings-led compression.
"""

from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

_TRADING_DAYS_PER_YEAR = 252.0
_CALENDAR_DAYS_PER_YEAR = 365.0
_STRADDLE_TO_SIGMA_SQ = 2.0 / math.pi  # (sqrt(2/pi))^2 for ATM straddle vs 1-sigma


def _finite_pos(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    return f if (math.isfinite(f) and f > 0.0) else None


def _finite_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def strip_baseline_straddle_variance(
    straddle_pct: float | None,
    dte_calendar: int | float | None,
    baseline_rv_ann_pct: float | None,
    *,
    earnings_days: float = 1.0,
) -> dict[str, Any]:
    """Isolate pure 1-day earnings-implied straddle move by removing non-earnings daily variance.

    Using ATM straddle approximation ``straddle ≈ sqrt(2/pi) * sigma_T``:
        ``earn_straddle = sqrt(max(0, straddle_pct^2 - N_non_earn * (2/pi) * (RV_ann^2 / 252)))``
    """
    raw = _finite_pos(straddle_pct)
    if raw is None:
        return {
            "raw_straddle_pct": None,
            "dte_calendar": None,
            "trading_days": None,
            "non_earnings_days": None,
            "baseline_rv_ann_pct": _finite_pos(baseline_rv_ann_pct),
            "earnings_implied_pct": None,
            "event_variance_share_pct": None,
            "baseline_dominates": False,
            "basis": "unavailable",
        }

    dte_f = _finite_float(dte_calendar)
    rv = _finite_pos(baseline_rv_ann_pct)
    if dte_f is None or dte_f < 0.0:
        return {
            "raw_straddle_pct": round(raw, 2),
            "dte_calendar": None,
            "trading_days": None,
            "non_earnings_days": None,
            "baseline_rv_ann_pct": round(rv, 1) if rv is not None else None,
            "earnings_implied_pct": None,
            "event_variance_share_pct": None,
            "baseline_dominates": False,
            "basis": "missing_dte",
        }

    # Short expiries (0-2 calendar days) map 1:1 to >=1 trading day; longer expiries scale 252/365.
    if dte_f <= 2.0:
        td_total = max(1.0, dte_f)
    else:
        td_total = max(1.0, dte_f * (_TRADING_DAYS_PER_YEAR / _CALENDAR_DAYS_PER_YEAR))

    n_non_earn = max(0.0, td_total - max(0.0, float(earnings_days)))
    if rv is None:
        # Cannot strip diffusive variance without baseline RV unless zero non-earnings days remain.
        if n_non_earn <= 1e-6:
            return {
                "raw_straddle_pct": round(raw, 2),
                "dte_calendar": round(dte_f, 1),
                "trading_days": round(td_total, 2),
                "non_earnings_days": 0.0,
                "baseline_rv_ann_pct": None,
                "earnings_implied_pct": round(raw, 2),
                "event_variance_share_pct": 100.0,
                "baseline_dominates": False,
                "basis": "single_session_straddle",
            }
        return {
            "raw_straddle_pct": round(raw, 2),
            "dte_calendar": round(dte_f, 1),
            "trading_days": round(td_total, 2),
            "non_earnings_days": round(n_non_earn, 2),
            "baseline_rv_ann_pct": None,
            "earnings_implied_pct": None,
            "event_variance_share_pct": None,
            "baseline_dominates": False,
            "basis": "missing_baseline_rv",
        }

    total_var = raw * raw
    daily_straddle_var = _STRADDLE_TO_SIGMA_SQ * ((rv * rv) / _TRADING_DAYS_PER_YEAR)
    non_earn_var = n_non_earn * daily_straddle_var
    event_var = total_var - non_earn_var

    if event_var <= 0.0:
        return {
            "raw_straddle_pct": round(raw, 2),
            "dte_calendar": round(dte_f, 1),
            "trading_days": round(td_total, 2),
            "non_earnings_days": round(n_non_earn, 2),
            "baseline_rv_ann_pct": round(rv, 1),
            "earnings_implied_pct": 0.0,
            "event_variance_share_pct": 0.0,
            "baseline_dominates": True,
            "basis": "baseline_dominates",
        }

    earn_implied = math.sqrt(event_var)
    share_pct = round(min(100.0, max(0.0, (event_var / total_var) * 100.0)), 1)
    return {
        "raw_straddle_pct": round(raw, 2),
        "dte_calendar": round(dte_f, 1),
        "trading_days": round(td_total, 2),
        "non_earnings_days": round(n_non_earn, 2),
        "baseline_rv_ann_pct": round(rv, 1),
        "earnings_implied_pct": round(earn_implied, 2),
        "event_variance_share_pct": share_pct,
        "baseline_dominates": False,
        "basis": "variance_stripped",
    }


def compute_post_earnings_asymmetry(
    realized_1d_pct: float | None,
    pre_event_straddle_pct: float | None,
    *,
    pre_event_dte: int | float | None = None,
    baseline_rv_ann_pct: float | None = None,
    pre_event_date: str = "",
) -> dict[str, Any]:
    """Score post-earnings realized 1D move relative to pre-event implied move.

    Prefers variance-stripped 1-day implied move when valid (`earnings_implied_pct >= 0.5%`);
    falls back transparently to raw pre-event straddle otherwise.
    """
    real_f = _finite_float(realized_1d_pct)
    raw_straddle = _finite_pos(pre_event_straddle_pct)
    if real_f is None or raw_straddle is None:
        return {"available": False}

    stripped = strip_baseline_straddle_variance(
        raw_straddle,
        pre_event_dte,
        baseline_rv_ann_pct,
        earnings_days=1.0,
    )
    earn_imp = stripped.get("earnings_implied_pct")
    if (
        isinstance(earn_imp, (int, float))
        and not stripped.get("baseline_dominates")
        and earn_imp >= 0.5
    ):
        eff_implied = float(earn_imp)
        basis = str(stripped.get("basis") or "variance_stripped")
    else:
        eff_implied = raw_straddle
        basis = "raw_straddle_fallback"

    abs_real = abs(real_f)
    ratio = round(abs_real / eff_implied, 2)
    if real_f > 0.0:
        direction = "UP"
    elif real_f < 0.0:
        direction = "DOWN"
    else:
        direction = "FLAT"

    if ratio >= 1.50 and real_f > 0.0:
        verdict = "UPSIDE BREAKOUT (>1.5x implied)"
    elif ratio >= 1.50 and real_f < 0.0:
        verdict = "DOWNSIDE GAP SHOCK (>1.5x implied)"
    elif ratio <= 0.65:
        verdict = "CONTAINED / VOL CRUSH (<0.65x implied)"
    else:
        verdict = "IN-LINE WITH PRICING"

    return {
        "available": True,
        "pre_event_date": str(pre_event_date or "")[:10],
        "realized_1d_pct": round(real_f, 2),
        "abs_realized_pct": round(abs_real, 2),
        "raw_straddle_pct": round(raw_straddle, 2),
        "effective_implied_pct": round(eff_implied, 2),
        "event_variance_share_pct": stripped.get("event_variance_share_pct"),
        "basis": basis,
        "realized_to_implied_ratio": ratio,
        "direction": direction,
        "verdict": verdict,
    }


def detect_fy_rollover_step(
    series: Sequence[tuple[str, float, float]],
    *,
    eps_jump_pct: float = 18.0,
    max_price_move_pct: float = 5.0,
    min_eps_base: float = 0.10,
) -> dict[str, Any]:
    """Detect a mechanical fiscal-year rollover jump in consecutive `(date, price, fwd_eps)` rows.

    A pure FY roll-over produces a large single-session forward-EPS step (`>= 18%`) on a quiet
    price day (`|Δprice| < 5%`), which would otherwise spoof earnings-led multiple compression.
    """
    if len(series) < 2:
        return {"detected": False, "date": "", "eps_step_pct": None, "price_step_pct": None}

    for i in range(1, len(series)):
        _d0, p0, e0 = series[i - 1]
        d1, p1, e1 = series[i]
        if p0 <= 0.0 or p1 <= 0.0 or e0 <= min_eps_base or e1 <= min_eps_base:
            continue
        eps_step = ((e1 / e0) - 1.0) * 100.0
        px_step = ((p1 / p0) - 1.0) * 100.0
        if abs(eps_step) >= eps_jump_pct and abs(px_step) < max_price_move_pct:
            return {
                "detected": True,
                "date": d1,
                "eps_step_pct": round(eps_step, 1),
                "price_step_pct": round(px_step, 2),
            }
    return {"detected": False, "date": "", "eps_step_pct": None, "price_step_pct": None}


def _normalize_valuation_series(
    history_rows: Sequence[Mapping[str, Any] | tuple[str, float | None, float | None, float | None]],
    *,
    cur_date: str = "",
    cur_price: float | None = None,
    cur_fwd_eps: float | None = None,
    cur_fwd_pe: float | None = None,
    min_eps_base: float = 0.10,
) -> list[tuple[str, float, float, float]]:
    """Deduplicate and sort positive `(date, price, fwd_eps, fwd_pe)` observations."""
    by_date: dict[str, tuple[float, float, float]] = {}
    for row in history_rows:
        if isinstance(row, Mapping):
            d_s = str(row.get("date") or "")[:10]
            px = _finite_pos(row.get("price"))
            eps = _finite_pos(row.get("fwd_eps"))
            fpe = _finite_pos(row.get("fwd_pe"))
        else:
            d_s = str(row[0] or "")[:10]
            px = _finite_pos(row[1])
            eps = _finite_pos(row[2])
            fpe = _finite_pos(row[3])
        if not d_s or px is None or eps is None or eps <= min_eps_base:
            continue
        if fpe is None and px > 0.0 and eps > 0.0:
            fpe = px / eps
        if fpe is None or fpe <= 0.0:
            continue
        by_date[d_s] = (px, eps, fpe)

    cur_d = str(cur_date or "")[:10]
    c_px = _finite_pos(cur_price)
    c_eps = _finite_pos(cur_fwd_eps)
    c_fpe = _finite_pos(cur_fwd_pe)
    if cur_d and c_px is not None and c_eps is not None and c_eps > min_eps_base:
        if c_fpe is None:
            c_fpe = c_px / c_eps
        if c_fpe > 0.0:
            by_date[cur_d] = (c_px, c_eps, c_fpe)

    return [(d, vals[0], vals[1], vals[2]) for d, vals in sorted(by_date.items())]


def classify_eps_pe_quadrant(
    history_rows: Sequence[Mapping[str, Any] | tuple[str, float | None, float | None, float | None]],
    *,
    cur_date: str = "",
    cur_price: float | None = None,
    cur_fwd_eps: float | None = None,
    cur_fwd_pe: float | None = None,
    min_sessions: int = 63,
    eps_jump_pct: float = 18.0,
    max_rollover_price_move_pct: float = 5.0,
) -> dict[str, Any]:
    """Classify 63-session ΔFwd EPS vs. ΔFwd P/E with FY-rollover and price-trend guards.

    Hardened rules:
      1. Requires `>= min_sessions` (default 63) valid positive `(price, fwd_eps, fwd_pe)` sessions.
      2. Scans the lookback window for mechanical FY-rollover jumps (`|ΔEPS_1d| >= 18%` on
         `|ΔPrice_1d| < 5%`) and suppresses classification when detected.
      3. Enforces a price-trend & positive-revision filter so a falling stock with flat EPS
         classifies as `DRAWDOWN DE-RATING`, never `EARNINGS-LED COMPRESSION`.
    """
    series = _normalize_valuation_series(
        history_rows,
        cur_date=cur_date,
        cur_price=cur_price,
        cur_fwd_eps=cur_fwd_eps,
        cur_fwd_pe=cur_fwd_pe,
    )
    n_obs = len(series)
    if n_obs < min_sessions:
        return {
            "status": "BUILDING_HISTORY",
            "quadrant": "BUILDING HISTORY",
            "sessions_available": n_obs,
            "sessions_required": min_sessions,
            "base_date": series[0][0] if series else "",
            "as_of": series[-1][0] if series else str(cur_date or "")[:10],
            "delta_eps_pct": None,
            "delta_pe_pct": None,
            "delta_price_pct": None,
            "fy_rollover_detected": False,
            "rollover_date": "",
            "note": f"Requires >= {min_sessions} valid sessions ({n_obs}/{min_sessions} collected)",
        }

    window = series[-min_sessions:]
    base_date, base_px, base_eps, base_pe = window[0]
    as_of, end_px, end_eps, end_pe = window[-1]

    delta_eps_pct = round(((end_eps / base_eps) - 1.0) * 100.0, 1)
    delta_pe_pct = round(((end_pe / base_pe) - 1.0) * 100.0, 1)
    delta_price_pct = round(((end_px / base_px) - 1.0) * 100.0, 1)

    rollover = detect_fy_rollover_step(
        [(d, px, eps) for d, px, eps, _pe in window],
        eps_jump_pct=eps_jump_pct,
        max_price_move_pct=max_rollover_price_move_pct,
    )
    if rollover["detected"]:
        return {
            "status": "FY_ROLLOVER_GUARD",
            "quadrant": "FY ROLLOVER GUARD",
            "sessions_available": n_obs,
            "sessions_required": min_sessions,
            "base_date": base_date,
            "as_of": as_of,
            "delta_eps_pct": delta_eps_pct,
            "delta_pe_pct": delta_pe_pct,
            "delta_price_pct": delta_price_pct,
            "fy_rollover_detected": True,
            "rollover_date": rollover["date"],
            "rollover_eps_step_pct": rollover["eps_step_pct"],
            "note": (
                f"Single-session Fwd EPS step {rollover['eps_step_pct']:+.1f}% on {rollover['date']} "
                f"(price {rollover['price_step_pct']:+.1f}%) — suppressed as probable FY roll-over"
            ),
        }

    if delta_eps_pct >= 3.0 and delta_pe_pct <= 2.0 and delta_price_pct >= -2.0:
        quadrant = "EARNINGS-LED COMPRESSION"
        note = "Positive EPS revisions outpacing flat/compressing multiple on intact price trend"
    elif delta_pe_pct <= -3.0 and delta_price_pct < -2.0 and delta_eps_pct > -3.0:
        quadrant = "DRAWDOWN DE-RATING"
        note = "Multiple compression driven by share-price drawdown rather than earnings upgrades"
    elif delta_eps_pct >= 3.0 and delta_pe_pct > 2.0 and delta_price_pct > 0.0:
        quadrant = "EARNINGS-LED EXPANSION"
        note = "Upward EPS revisions reinforced by multiple re-rating"
    elif delta_pe_pct >= 5.0 and delta_eps_pct < 3.0 and delta_price_pct > 0.0:
        quadrant = "MULTIPLE-ONLY EXPANSION"
        note = "Share-price advance driven by multiple expansion without matching EPS upgrades"
    elif delta_eps_pct <= -3.0 and (delta_pe_pct <= 2.0 or delta_price_pct < 0.0):
        quadrant = "FUNDAMENTAL DETERIORATION"
        note = "Negative forward EPS revisions weighing on valuation / price trend"
    else:
        quadrant = "MIXED / FLAT"
        note = "EPS revisions and forward multiple within neutral 63-session band"

    return {
        "status": "OK",
        "quadrant": quadrant,
        "sessions_available": n_obs,
        "sessions_required": min_sessions,
        "base_date": base_date,
        "as_of": as_of,
        "delta_eps_pct": delta_eps_pct,
        "delta_pe_pct": delta_pe_pct,
        "delta_price_pct": delta_price_pct,
        "fy_rollover_detected": False,
        "rollover_date": "",
        "note": note,
    }
