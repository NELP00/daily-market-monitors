"""Layer 0 provider-neutral ICE BofA MOVE Index analysis and regime classification (stdlib only)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from scripts.common.core_analysis.timeseries import calendar_delta, compute_percentile

MOVE_SERIES_ID = "ice_bofa_move"

# Lower-inclusive regime cutoffs in index points (Option A: L0 owns cutoffs, L2 owns narrative).
MOVE_MODERATE_CUTOFF = 85.0
MOVE_ELEVATED_CUTOFF = 100.0
MOVE_ACUTE_CUTOFF = 120.0
MOVE_REGIME_CUTOFFS: tuple[tuple[float, str], ...] = (
    (MOVE_ACUTE_CUTOFF, "ACUTE"),
    (MOVE_ELEVATED_CUTOFF, "ELEVATED"),
    (MOVE_MODERATE_CUTOFF, "MODERATE"),
)


class MoveRegime(StrEnum):
    """Canonical rates-volatility regime buckets for the ICE BofA MOVE Index."""

    CONTAINED = "CONTAINED"
    MODERATE = "MODERATE"
    ELEVATED = "ELEVATED"
    ACUTE = "ACUTE"


@dataclass(frozen=True, slots=True)
class MoveObservation:
    """Canonical single-session ICE BofA MOVE observation independent of data vendor."""

    date: str
    level: float


@dataclass(frozen=True, slots=True)
class MoveSummary:
    """Provider-neutral summary statistics for an ICE BofA MOVE history series.

    Preserves both 1W change definitions (decision D3):
    - ``chg_1w_bars``: 5-bar delta rounded to 2 dp.
    - ``chg_1w_calendar``: closest observation in the 5-10 calendar-day window (target 7d), rounded to 1 dp.
    """

    date: str
    spot: float
    chg_1w_bars: float | None
    chg_1w_calendar: float | None
    chg_1m_bars: float | None
    pct_60d: float | None
    bars: int
    regime: MoveRegime
    pts: tuple[tuple[str, float], ...]


def classify_move_regime(level: float) -> MoveRegime:
    """Classify an ICE BofA MOVE level into its canonical regime."""
    if level >= MOVE_ACUTE_CUTOFF:
        return MoveRegime.ACUTE
    if level >= MOVE_ELEVATED_CUTOFF:
        return MoveRegime.ELEVATED
    if level >= MOVE_MODERATE_CUTOFF:
        return MoveRegime.MODERATE
    return MoveRegime.CONTAINED


def summarize_move(observations: Sequence[MoveObservation]) -> MoveSummary:
    """Sort canonical MOVE observations chronologically and compute summary metrics."""
    ordered = sorted(observations, key=lambda o: o.date)
    if not ordered:
        raise ValueError("MOVE observations cannot be empty")
    vals = [o.level for o in ordered]
    last = ordered[-1]
    spot_val = last.level
    spot_rounded = round(spot_val, 2)
    prev_1w = vals[-6] if len(vals) >= 6 else (vals[0] if len(vals) > 1 else None)
    prev_1m = vals[-22] if len(vals) >= 22 else (vals[0] if len(vals) > 1 else None)
    chg_1w_bars = round(spot_val - prev_1w, 2) if prev_1w is not None else None
    chg_1m_bars = round(spot_val - prev_1m, 2) if prev_1m is not None else None
    pct_60d = compute_percentile(spot_val, vals) if len(vals) >= 5 else None
    pts = tuple((o.date, o.level) for o in ordered)
    date_map = {o.date[:10]: o.level for o in ordered}
    chg_1w_calendar = calendar_delta(date_map, last.date[:10], 5, 10, 7, decimals=1)
    return MoveSummary(
        date=last.date,
        spot=spot_rounded,
        chg_1w_bars=chg_1w_bars,
        chg_1w_calendar=chg_1w_calendar,
        chg_1m_bars=chg_1m_bars,
        pct_60d=pct_60d,
        bars=len(ordered),
        regime=classify_move_regime(spot_rounded),
        pts=pts,
    )
