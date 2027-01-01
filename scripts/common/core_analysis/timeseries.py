"""Layer 0 provider-neutral time-series and volatility statistics (stdlib only)."""

from __future__ import annotations

import datetime as dt
import math
from collections.abc import Mapping, Sequence


def compute_percentile(value: float, series: Sequence[float]) -> float | None:
    """Return empirical percentile in [0.0, 100.0], or None if series is empty."""
    if not series:
        return None
    below = sum(1 for x in series if x <= value)
    return round((below / len(series)) * 100.0, 1)


def rms_annualized_vol(window_lrs: Sequence[float], *, decimals: int = 2) -> float | None:
    """Compute annualized RMS volatility (%) from daily log returns."""
    if not window_lrs:
        return None
    return round(
        math.sqrt(sum(r * r for r in window_lrs) / len(window_lrs)) * math.sqrt(252.0) * 100.0,
        decimals,
    )


def calendar_delta(
    series: Mapping[str, float],
    ref_iso: str,
    min_days: int,
    max_days: int,
    target_days: int,
    *,
    decimals: int = 1,
) -> float | None:
    """Compute value change relative to the observation closest to ``target_days`` within ``[min_days, max_days]``."""
    if not series or not ref_iso or ref_iso[:10] not in series:
        return None
    cur_v = series[ref_iso[:10]]
    try:
        ref_d = dt.date.fromisoformat(ref_iso[:10])
    except ValueError:
        return None
    cands: list[tuple[int, float]] = []
    for d_s, v in series.items():
        try:
            delta = (ref_d - dt.date.fromisoformat(d_s[:10])).days
        except ValueError:
            continue
        if min_days <= delta <= max_days:
            cands.append((abs(delta - target_days), v))
    if not cands:
        return None
    cands.sort(key=lambda x: x[0])
    return round(cur_v - cands[0][1], decimals)


def history_has_recent_values(
    existing_history: Mapping[str, Mapping[str, object]] | None,
    ref_date: str,
    *,
    cols: Sequence[tuple[str, str]],
    max_gap_days: int = 4,
    wow_min_days: int = 5,
    wow_max_days: int = 10,
) -> bool:
    """Return True if local history covers all ``cols`` with a WoW anchor and no gap exceeding ``max_gap_days``."""
    from scripts.common.core_analysis.parsing import parse_float

    if not existing_history or not ref_date:
        return False
    try:
        lat_d = dt.date.fromisoformat(ref_date[:10])
    except ValueError:
        return False
    for _, col in cols:
        valid_dates: list[dt.date] = []
        for d_s, row in existing_history.items():
            if not isinstance(row, Mapping) or parse_float(row.get(col)) is None:
                continue
            try:
                d_obj = dt.date.fromisoformat(d_s[:10])
            except ValueError:
                continue
            if d_obj <= lat_d:
                valid_dates.append(d_obj)
        if not valid_dates:
            return False
        has_wow_anchor = any(wow_min_days <= (lat_d - d_obj).days <= wow_max_days for d_obj in valid_dates)
        latest_gap = (lat_d - max(valid_dates)).days
        if not has_wow_anchor or latest_gap > max_gap_days:
            return False
    return True
