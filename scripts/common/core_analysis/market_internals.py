"""Layer 0 provider-neutral market internals, rotational breadth & Kaufman efficiency analytics (stdlib only).

Implements hardened rotational-vs-systemic diagnostics:
- ``compute_relative_rotation``: date-aligned relative ratio (e.g. equal-weight vs. mega-cap) with
  14D Wilder RSI, 200-DMA distance, and 1Y empirical percentile.
- ``compute_rotational_breadth``: rejects defensive-green false positives on index down days by
  combining equal-weight minus cap-weight spread with Cyclicals-minus-Defensives sector spreads.
- ``compute_kaufman_efficiency_and_calm``: bounded [0, 1] Kaufman Efficiency Ratio ranked against
  its own 1Y trailing rolling distribution, paired with calm-streak counters.
- ``compute_factor_shock_containment``: checks whether thematic factor drawdowns (e.g. semis or
  software) remain isolated or spill into broad-index liquidation.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from scripts.common.core_analysis.ohlcv import _wilder_rsi
from scripts.common.core_analysis.timeseries import compute_percentile


def _align_two_series(
    series_a: Sequence[tuple[str, float]],
    series_b: Sequence[tuple[str, float]],
) -> list[tuple[str, float, float]]:
    """Inner-join two (date, positive_value) sequences sorted ascending by ISO date."""
    b_map: dict[str, float] = {}
    for d, v in series_b:
        ds = str(d or "")[:10]
        if ds and v > 0:
            b_map[ds] = float(v)
    aligned: list[tuple[str, float, float]] = []
    seen: set[str] = set()
    for d, v in series_a:
        ds = str(d or "")[:10]
        if not ds or ds in seen or v <= 0 or ds not in b_map:
            continue
        seen.add(ds)
        aligned.append((ds, float(v), b_map[ds]))
    aligned.sort(key=lambda row: row[0])
    return aligned


def compute_relative_rotation(
    num_series: Sequence[tuple[str, float]],
    den_series: Sequence[tuple[str, float]],
    *,
    rsi_period: int = 14,
    ma_window: int = 200,
) -> dict[str, Any]:
    """Compute date-aligned relative ratio (numerator / denominator), 14D Wilder RSI, 200-DMA distance & 1Y pct."""
    aligned = _align_two_series(num_series, den_series)
    if not aligned:
        return {
            "as_of": "",
            "obs": 0,
            "ratio": None,
            "rsi_14": None,
            "ma200_dist_pct": None,
            "pct_1y": None,
            "chg_5d_pct": None,
            "chg_21d_pct": None,
            "state": "UNAVAILABLE",
        }

    ratios = [a / b for _, a, b in aligned]
    cur = ratios[-1]
    rsi_14 = _wilder_rsi(ratios, period=rsi_period)
    ma200_dist_pct: float | None = None
    if len(ratios) >= ma_window:
        ma200 = sum(ratios[-ma_window:]) / ma_window
        if ma200 > 0:
            ma200_dist_pct = round(((cur / ma200) - 1.0) * 100.0, 2)
    pct_1y = compute_percentile(cur, ratios) if len(ratios) >= 20 else None
    chg_5d_pct = round(((cur / ratios[-6]) - 1.0) * 100.0, 2) if len(ratios) >= 6 else None
    chg_21d_pct = round(((cur / ratios[-22]) - 1.0) * 100.0, 2) if len(ratios) >= 22 else None

    if (rsi_14 is not None and rsi_14 >= 70.0) or (ma200_dist_pct is not None and ma200_dist_pct >= 7.0):
        state = "TECH/AI ROTATIONAL WASHOUT"
    elif (rsi_14 is not None and rsi_14 <= 30.0) or (pct_1y is not None and pct_1y <= 10.0):
        state = "NARROW MEGA-CAP CROWDING"
    elif rsi_14 is not None and rsi_14 >= 58.0 and (chg_21d_pct is not None and chg_21d_pct >= 2.0):
        state = "BROADENING ACTIVE"
    else:
        state = "NEUTRAL"

    return {
        "as_of": aligned[-1][0],
        "obs": len(ratios),
        "ratio": round(cur, 4),
        "rsi_14": rsi_14,
        "ma200_dist_pct": ma200_dist_pct,
        "pct_1y": pct_1y,
        "chg_5d_pct": chg_5d_pct,
        "chg_21d_pct": chg_21d_pct,
        "state": state,
    }


def _avg_field(rows: Sequence[Mapping[str, Any]], key: str) -> float | None:
    vals = [float(r[key]) for r in rows if r.get(key) is not None]
    if not vals:
        return None
    return sum(vals) / len(vals)


def compute_rotational_breadth(
    *,
    index_chg_1d: float | None,
    eq_weight_chg_1d: float | None,
    cyclical_snapshots: Sequence[Mapping[str, Any]],
    defensive_snapshots: Sequence[Mapping[str, Any]],
    all_sector_snapshots: Sequence[Mapping[str, Any]] | None = None,
    down_day_threshold_pct: float = -0.25,
) -> dict[str, Any]:
    """Distinguish healthy rotational resilience from defensive flight-to-safety and systemic liquidation.

    Rejects naive green-sector counts: on an index down day (``index_chg_1d <= -0.25%``),
    requires BOTH equal-weight outperformance (``eq_weight - index >= +0.25%``) AND cyclicals
    holding up vs. defensives (``cyc_def_1d >= -0.25%``) before tagging ``ROTATIONAL / NON-SYSTEMIC``.
    """
    all_secs = list(all_sector_snapshots) if all_sector_snapshots is not None else (
        list(cyclical_snapshots) + list(defensive_snapshots)
    )
    rsp_spy_1d = (
        round(eq_weight_chg_1d - index_chg_1d, 2)
        if (eq_weight_chg_1d is not None and index_chg_1d is not None)
        else None
    )
    cyc_1d = _avg_field(cyclical_snapshots, "chg_1d")
    def_1d = _avg_field(defensive_snapshots, "chg_1d")
    cyc_def_1d = round(cyc_1d - def_1d, 2) if (cyc_1d is not None and def_1d is not None) else None

    cyc_1m = _avg_field(cyclical_snapshots, "perf_1m")
    def_1m = _avg_field(defensive_snapshots, "perf_1m")
    cyc_def_1m = round(cyc_1m - def_1m, 2) if (cyc_1m is not None and def_1m is not None) else None

    n_50 = [r for r in all_secs if r.get("sma50") is not None]
    n_200 = [r for r in all_secs if r.get("sma200") is not None]
    above_50 = sum(1 for r in n_50 if float(r["sma50"]) > 0.0)
    above_200 = sum(1 for r in n_200 if float(r["sma200"]) > 0.0)
    pct_above_50d = round((above_50 / len(n_50)) * 100.0, 1) if n_50 else None
    pct_above_200d = round((above_200 / len(n_200)) * 100.0, 1) if n_200 else None

    ranked_1d = sorted(
        [(str(r.get("ticker") or ""), float(r["chg_1d"])) for r in all_secs if r.get("chg_1d") is not None and r.get("ticker")],
        key=lambda pair: pair[1],
        reverse=True,
    )
    leaders_1d = ranked_1d[:2]
    laggards_1d = list(reversed(ranked_1d[-2:])) if len(ranked_1d) >= 2 else []

    is_down_day = bool(index_chg_1d is not None and index_chg_1d <= down_day_threshold_pct)
    if is_down_day:
        if (
            rsp_spy_1d is not None
            and rsp_spy_1d <= -0.25
            and cyc_def_1d is not None
            and cyc_def_1d <= -0.50
        ):
            state = "CORRELATED LIQUIDATION"
            note = "Index down day with equal-weight and cyclicals both lagging — broad de-risking"
        elif cyc_def_1d is not None and cyc_def_1d <= -0.75:
            state = "DEFENSIVE FLIGHT-TO-SAFETY"
            note = "Defensives leading on red tape (not healthy cyclical rotation)"
        elif (
            rsp_spy_1d is not None
            and rsp_spy_1d >= 0.25
            and (cyc_def_1d is None or cyc_def_1d >= -0.25)
        ):
            state = "ROTATIONAL / NON-SYSTEMIC"
            note = "Equal-weight outperforming cap-weight on red tape with cyclicals holding firm"
        else:
            state = "MIXED DOWN-DAY"
            note = "Index red with mixed equal-weight and cyclical/defensive internals"
    else:
        if (
            pct_above_50d is not None
            and pct_above_50d <= 27.3
            and (pct_above_200d is not None and pct_above_200d <= 36.4)
        ):
            state = "SYSTEMIC WASH"
            note = "Majority of sectors below both 50-DMA and 200-DMA"
        elif cyc_def_1m is not None and cyc_def_1m <= -2.5:
            state = "DEFENSIVE ROTATION"
            note = "1M defensive sectors outperforming cyclicals beneath headline index"
        elif (
            pct_above_50d is not None
            and pct_above_50d < 45.5
            and (pct_above_200d is not None and pct_above_200d >= 54.5)
        ):
            state = "NARROW / HOLLOW"
            note = "Fewer than half of sectors above 50-DMA despite intact 200-DMA floor"
        elif (
            pct_above_50d is not None
            and pct_above_50d >= 63.6
            and (cyc_def_1m is None or cyc_def_1m >= 0.0)
        ):
            state = "BROAD CYCLICAL LEADERSHIP"
            note = "Broad sector participation (>50-DMA) led by cyclicals"
        elif all_secs or rsp_spy_1d is not None:
            state = "BALANCED"
            note = "Balanced sector participation and cyclical/defensive spread"
        else:
            state = "UNAVAILABLE"
            note = "Sector breadth snapshot unavailable"

    return {
        "sector_count": len(all_secs),
        "is_down_day": is_down_day,
        "index_chg_1d": index_chg_1d,
        "rsp_spy_1d": rsp_spy_1d,
        "cyc_def_1d": cyc_def_1d,
        "cyc_def_1m": cyc_def_1m,
        "above_50d_count": above_50,
        "above_50d_total": len(n_50),
        "pct_above_50d": pct_above_50d,
        "above_200d_count": above_200,
        "above_200d_total": len(n_200),
        "pct_above_200d": pct_above_200d,
        "leaders_1d": leaders_1d,
        "laggards_1d": laggards_1d,
        "state": state,
        "note": note,
    }


def compute_kaufman_efficiency_and_calm(
    close_series: Sequence[tuple[str, float]],
    *,
    window: int = 21,
    calm_threshold_pct: float = 1.0,
    big_move_pct: float = 2.0,
) -> dict[str, Any]:
    """Compute bounded [0, 1] Kaufman Efficiency Ratio (ranked vs. 1Y history) and calm-streak counts.

    ``ER_window = |sum(r_i)| / sum(|r_i|)`` eliminates denominator blow-up when net return is near zero.
    """
    cleaned: list[tuple[str, float]] = []
    seen: set[str] = set()
    for d, c in close_series:
        ds = str(d or "")[:10]
        if not ds or ds in seen or c <= 0:
            continue
        seen.add(ds)
        cleaned.append((ds, float(c)))
    cleaned.sort(key=lambda row: row[0])

    if len(cleaned) < 2:
        return {
            "as_of": cleaned[-1][0] if cleaned else "",
            "obs": 0,
            "er_21d": None,
            "er_21d_pct_1y": None,
            "rolling_windows": 0,
            "days_since_1pct_drop": 0,
            "days_since_2pct_move": 0,
            "calm_streak_days": 0,
            "state": "UNAVAILABLE",
        }

    rets: list[float] = [
        ((cleaned[i][1] / cleaned[i - 1][1]) - 1.0) * 100.0 for i in range(1, len(cleaned))
    ]

    def _window_er(sl: Sequence[float]) -> float:
        denom = sum(abs(x) for x in sl)
        if denom <= 0.0:
            return 0.0
        return round(min(1.0, abs(sum(sl)) / denom), 3)

    rolling_ers: list[float] = []
    if len(rets) >= window:
        for end in range(window, len(rets) + 1):
            rolling_ers.append(_window_er(rets[end - window : end]))

    er_21d = rolling_ers[-1] if rolling_ers else _window_er(rets)
    er_21d_pct_1y = (
        compute_percentile(er_21d, rolling_ers)
        if len(rolling_ers) >= 20
        else None
    )

    days_since_1pct_drop = 0
    for r in reversed(rets):
        if r <= -calm_threshold_pct:
            break
        days_since_1pct_drop += 1

    days_since_2pct_move = 0
    for r in reversed(rets):
        if abs(r) >= big_move_pct:
            break
        days_since_2pct_move += 1

    calm_streak_days = 0
    for r in reversed(rets):
        if abs(r) >= calm_threshold_pct:
            break
        calm_streak_days += 1

    if (er_21d_pct_1y is not None and er_21d_pct_1y <= 15.0) or (er_21d_pct_1y is None and er_21d <= 0.15):
        state = "PINNED / LOW-EFFICIENCY CHOP"
    elif days_since_1pct_drop >= 20 or calm_streak_days >= 12:
        state = "COILED CALM"
    elif (er_21d_pct_1y is not None and er_21d_pct_1y >= 80.0) or (er_21d_pct_1y is None and er_21d >= 0.55):
        state = "CLEAN TREND"
    else:
        state = "TWO-WAY / NORMAL"

    return {
        "as_of": cleaned[-1][0],
        "obs": len(rets),
        "er_21d": er_21d,
        "er_21d_pct_1y": er_21d_pct_1y,
        "rolling_windows": len(rolling_ers),
        "days_since_1pct_drop": days_since_1pct_drop,
        "days_since_2pct_move": days_since_2pct_move,
        "calm_streak_days": calm_streak_days,
        "state": state,
    }


def compute_factor_shock_containment(
    index_series: Sequence[tuple[str, float]],
    factor_series_map: Mapping[str, Sequence[tuple[str, float]]],
    *,
    shock_threshold_pct: float = -2.5,
    lookback: int = 60,
    win_short: int = 5,
    win_long: int = 21,
) -> dict[str, Any]:
    """Measure whether factor drawdowns (e.g. semis/software) stay isolated or spill into broad index stress."""
    factors: dict[str, dict[str, Any]] = {}
    any_factor_down = False
    idx_5d_ref: float | None = None
    idx_21d_ref: float | None = None

    for sym, f_series in factor_series_map.items():
        aligned = _align_two_series(f_series, index_series)
        if len(aligned) < 2:
            continue
        f_closes = [row[1] for row in aligned]
        i_closes = [row[2] for row in aligned]
        f_5d = round(((f_closes[-1] / f_closes[-1 - win_short]) - 1.0) * 100.0, 2) if len(aligned) > win_short else None
        i_5d = round(((i_closes[-1] / i_closes[-1 - win_short]) - 1.0) * 100.0, 2) if len(aligned) > win_short else None
        f_21d = round(((f_closes[-1] / f_closes[-1 - win_long]) - 1.0) * 100.0, 2) if len(aligned) > win_long else None
        i_21d = round(((i_closes[-1] / i_closes[-1 - win_long]) - 1.0) * 100.0, 2) if len(aligned) > win_long else None
        if idx_5d_ref is None and i_5d is not None:
            idx_5d_ref = i_5d
        if idx_21d_ref is None and i_21d is not None:
            idx_21d_ref = i_21d

        # Trailing lookback shock days where factor <= shock_threshold_pct
        tail = aligned[-(lookback + 1) :] if len(aligned) > lookback + 1 else aligned
        shock_idx_rets: list[float] = []
        for k in range(1, len(tail)):
            f_ret = ((tail[k][1] / tail[k - 1][1]) - 1.0) * 100.0
            i_ret = ((tail[k][2] / tail[k - 1][2]) - 1.0) * 100.0
            if f_ret <= shock_threshold_pct:
                shock_idx_rets.append(i_ret)
        avg_idx_on_shock = round(sum(shock_idx_rets) / len(shock_idx_rets), 2) if shock_idx_rets else None

        if (f_5d is not None and f_5d <= -5.0) or (f_21d is not None and f_21d <= -10.0):
            any_factor_down = True

        factors[sym] = {
            "ret_5d": f_5d,
            "ret_21d": f_21d,
            "spread_5d": round(f_5d - i_5d, 2) if (f_5d is not None and i_5d is not None) else None,
            "spread_21d": round(f_21d - i_21d, 2) if (f_21d is not None and i_21d is not None) else None,
            "shock_days_60d": len(shock_idx_rets),
            "avg_index_on_shock_pct": avg_idx_on_shock,
        }

    if not factors:
        state = "UNAVAILABLE"
    elif any_factor_down:
        idx_breaking = bool(
            (idx_5d_ref is not None and idx_5d_ref <= -2.5)
            or (idx_21d_ref is not None and idx_21d_ref <= -5.0)
        )
        idx_contained = bool(
            (idx_5d_ref is None or idx_5d_ref >= -1.5)
            and (idx_21d_ref is None or idx_21d_ref >= -3.0)
        )
        if idx_breaking:
            state = "SYSTEMIC CONTAGION"
        elif idx_contained:
            state = "CONTAINED FACTOR SHOCK"
        else:
            state = "PARTIAL SPILLOVER"
    else:
        state = "ALIGNED / CALM"

    return {
        "factors": factors,
        "index_ret_5d": idx_5d_ref,
        "index_ret_21d": idx_21d_ref,
        "state": state,
    }
