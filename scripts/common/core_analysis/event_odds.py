"""Layer 0 provider-neutral binary event odds & survival-curve math (stdlib only).

Computes market-implied medians, interquartile ranges, and tail probabilities
across monotone threshold ladders ``P(X > threshold)`` and gates binary event
quotes on book liquidity/spread width without any vendor-specific assumptions.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from scripts.common.core_analysis.parsing import safe_median

DEFAULT_LIQUID_MIN_OI = 50_000.0
DEFAULT_LIQUID_MAX_SPREAD_CENTS = 3.0


def _is_finite(val: object) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))


def format_book_liquidity_tag(
    open_interest: float,
    spread_cents: float | None = None,
) -> str:
    """Format a compact liquidity badge (`Liquid` / `Mod` / `Thin` + wide-spread warning)."""
    oi = float(open_interest) if _is_finite(open_interest) and open_interest > 0 else 0.0
    sp = float(spread_cents) if (_is_finite(spread_cents) and spread_cents is not None and spread_cents >= 0) else None
    oi_s = f"{oi / 1000.0:.0f}k OI" if oi >= 1000.0 else f"{oi:.0f} OI"
    if oi >= 100_000.0 and (sp is None or sp <= 2.5):
        tag = f"Liquid ({oi_s})"
    elif oi >= 25_000.0 and (sp is None or sp <= 5.0):
        tag = f"Mod ({oi_s})"
    else:
        tag = f"Thin ({oi_s})"
    if sp is not None and sp >= 4.0:
        tag += f" · {sp:.0f}¢ spd"
    return tag


def is_liquid_event_quote(
    open_interest: float,
    spread_cents: float | None,
    *,
    min_oi: float = DEFAULT_LIQUID_MIN_OI,
    max_spread_cents: float = DEFAULT_LIQUID_MAX_SPREAD_CENTS,
) -> bool:
    """Return True when an event contract has enough open interest and a tight enough spread for regime gating."""
    if not _is_finite(open_interest) or float(open_interest) < min_oi:
        return False
    if spread_cents is None:
        return True
    return _is_finite(spread_cents) and 0.0 <= float(spread_cents) <= max_spread_cents


@dataclass(frozen=True, slots=True)
class BinaryEventQuote:
    """Canonical single-outcome binary event quote independent of trading venue."""

    label: str
    event_id: str
    prob_pct: float
    spread_cents: float | None = None
    open_interest: float = 0.0
    volume_24h: float = 0.0
    close_date: str = ""
    liquidity_tag: str = ""

    @property
    def is_liquid(self) -> bool:
        return is_liquid_event_quote(self.open_interest, self.spread_cents)


@dataclass(frozen=True, slots=True)
class ThresholdQuote:
    """Single point on a market-implied survival curve: ``prob_above = P(X > threshold)`` in ``[0, 1]``."""

    threshold: float
    prob_above: float
    spread_cents: float | None = None
    open_interest: float = 0.0
    volume_24h: float = 0.0


@dataclass(frozen=True, slots=True)
class SurvivalCurveSummary:
    """Provider-neutral summary derived from a threshold ladder ``P(X > threshold)``."""

    implied_median: float | None
    iqr_low: float | None
    iqr_high: float | None
    tail_above: dict[float, float]
    tail_below: dict[float, float]
    quote_count: int
    total_open_interest: float
    total_volume_24h: float
    median_spread_cents: float | None
    liquidity_tag: str


def enforce_monotone_survival(
    points: Sequence[tuple[float, float]],
) -> list[tuple[float, float]]:
    """Project ``(threshold, prob_above)`` pairs onto a non-increasing survival curve via PAVA."""
    cleaned: list[tuple[float, float]] = []
    for x, p in points:
        if _is_finite(x) and _is_finite(p):
            clamped = max(0.0, min(1.0, float(p)))
            cleaned.append((float(x), clamped))
    if not cleaned:
        return []
    cleaned.sort(key=lambda item: item[0])

    # Pool-Adjacent-Violators Algorithm for non-increasing y values
    blocks: list[list[float]] = []  # [sum_y, count]
    for _x, p in cleaned:
        blocks.append([p, 1.0])
        while len(blocks) >= 2 and (blocks[-2][0] / blocks[-2][1]) < (blocks[-1][0] / blocks[-1][1]):
            prev_sum, prev_cnt = blocks[-2]
            cur_sum, cur_cnt = blocks.pop()
            blocks[-1] = [prev_sum + cur_sum, prev_cnt + cur_cnt]

    out: list[tuple[float, float]] = []
    idx = 0
    for total_y, cnt in blocks:
        mean_y = total_y / cnt
        for _ in range(int(cnt)):
            out.append((cleaned[idx][0], mean_y))
            idx += 1
    return out


def interpolate_survival_quantile(
    curve: Sequence[tuple[float, float]],
    target_prob_above: float,
) -> float | None:
    """Linearly interpolate ``x`` where ``S(x) = target_prob_above`` on a non-increasing curve.

    Returns ``None`` if ``target_prob_above`` falls outside the bracketed probability range
    to avoid extrapolating beyond quoted thresholds.
    """
    if not curve or not _is_finite(target_prob_above):
        return None
    target = float(target_prob_above)
    if target < 0.0 or target > 1.0:
        return None

    for x, p in curve:
        if abs(p - target) <= 1e-12:
            return x

    for i in range(len(curve) - 1):
        x0, p0 = curve[i]
        x1, p1 = curve[i + 1]
        if p0 >= target >= p1 and p0 > p1:
            frac = (p0 - target) / (p0 - p1)
            return x0 + frac * (x1 - x0)
    return None


def _eval_survival_prob(curve: Sequence[tuple[float, float]], threshold: float) -> float | None:
    """Evaluate ``P(X > threshold)`` in ``[0, 1]`` on a sorted non-increasing curve without extrapolating."""
    if not curve or not _is_finite(threshold):
        return None
    t = float(threshold)
    if t < curve[0][0] - 1e-12 or t > curve[-1][0] + 1e-12:
        return None
    for x, p in curve:
        if abs(x - t) <= 1e-12:
            return p
    for i in range(len(curve) - 1):
        x0, p0 = curve[i]
        x1, p1 = curve[i + 1]
        if x0 <= t <= x1 and x1 > x0:
            frac = (t - x0) / (x1 - x0)
            return p0 + frac * (p1 - p0)
    return None


def summarize_survival_curve(
    quotes: Sequence[ThresholdQuote],
    *,
    above_thresholds: Sequence[float] = (),
    below_thresholds: Sequence[float] = (),
    max_quote_spread_cents: float = 25.0,
) -> SurvivalCurveSummary:
    """Summarize a market-implied threshold ladder into median, IQR, tails, and liquidity."""
    valid: dict[float, ThresholdQuote] = {}
    total_oi = 0.0
    total_vol24 = 0.0

    for q in quotes:
        if not (_is_finite(q.threshold) and _is_finite(q.prob_above)):
            continue
        oi = float(q.open_interest) if (_is_finite(q.open_interest) and q.open_interest > 0) else 0.0
        vol24 = float(q.volume_24h) if (_is_finite(q.volume_24h) and q.volume_24h > 0) else 0.0
        total_oi += oi
        total_vol24 += vol24
        sp = float(q.spread_cents) if (_is_finite(q.spread_cents) and q.spread_cents is not None and q.spread_cents >= 0) else None
        key = float(q.threshold)
        prev = valid.get(key)
        if prev is None:
            valid[key] = ThresholdQuote(
                threshold=key,
                prob_above=max(0.0, min(1.0, float(q.prob_above))),
                spread_cents=sp,
                open_interest=oi,
                volume_24h=vol24,
            )
        else:
            prev_sp = prev.spread_cents if prev.spread_cents is not None else float("inf")
            cur_sp = sp if sp is not None else float("inf")
            if cur_sp < prev_sp or (cur_sp == prev_sp and oi > prev.open_interest):
                valid[key] = ThresholdQuote(
                    threshold=key,
                    prob_above=max(0.0, min(1.0, float(q.prob_above))),
                    spread_cents=sp,
                    open_interest=oi,
                    volume_24h=vol24,
                )

    all_quotes = sorted(valid.values(), key=lambda q: q.threshold)
    tight = [q for q in all_quotes if q.spread_cents is None or q.spread_cents <= max_quote_spread_cents]
    usable = tight if len(tight) >= 2 else all_quotes

    curve = enforce_monotone_survival([(q.threshold, q.prob_above) for q in usable])
    median = interpolate_survival_quantile(curve, 0.50)
    iqr_low = interpolate_survival_quantile(curve, 0.75)
    iqr_high = interpolate_survival_quantile(curve, 0.25)

    tail_above: dict[float, float] = {}
    for th in above_thresholds:
        p = _eval_survival_prob(curve, th)
        if p is not None:
            tail_above[float(th)] = round(p * 100.0, 1)

    tail_below: dict[float, float] = {}
    for th in below_thresholds:
        p = _eval_survival_prob(curve, th)
        if p is not None:
            tail_below[float(th)] = round((1.0 - p) * 100.0, 1)

    body_spreads = [q.spread_cents for q in usable if q.spread_cents is not None and 0.05 <= q.prob_above <= 0.95]
    all_spreads = [q.spread_cents for q in usable if q.spread_cents is not None]
    med_spread = safe_median(body_spreads or all_spreads)
    med_spread_r = round(med_spread, 1) if med_spread is not None else None

    return SurvivalCurveSummary(
        implied_median=median,
        iqr_low=iqr_low,
        iqr_high=iqr_high,
        tail_above=tail_above,
        tail_below=tail_below,
        quote_count=len(usable),
        total_open_interest=total_oi,
        total_volume_24h=total_vol24,
        median_spread_cents=med_spread_r,
        liquidity_tag=format_book_liquidity_tag(total_oi, med_spread_r),
    )
