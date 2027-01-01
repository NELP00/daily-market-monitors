"""Layer 0 provider-neutral OHLCV bar analysis and realized-volatility math (stdlib only)."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from scripts.common.core_analysis.timeseries import rms_annualized_vol


@dataclass(frozen=True, slots=True)
class OhlcvBar:
    """Canonical single-session OHLCV observation independent of upstream provider."""

    date: str
    close: float
    open: float | None = None
    high: float | None = None
    low: float | None = None
    volume: int = 0


@dataclass(frozen=True, slots=True)
class OhlcvSnapshot:
    """Canonical point-in-time return, moving-average, RSI, and range-volatility snapshot."""

    as_of: str
    price: float
    change_pct: float | None = None
    perf_1w_pct: float | None = None
    perf_1m_pct: float | None = None
    perf_ytd_pct: float | None = None
    perf_52w_pct: float | None = None
    high_52w_pct: float | None = None
    sma20_pct: float | None = None
    sma50_pct: float | None = None
    sma200_pct: float | None = None
    rsi_14: float | None = None
    volatility_1w_pct: float | None = None
    volatility_4w_pct: float | None = None
    relative_volume: float | None = None


def _clean_ohlcv_bars(
    bars: Sequence[OhlcvBar],
) -> list[tuple[str, float, float | None, float | None, float | None, int]]:
    ordered = sorted((b for b in bars if b.date.strip()), key=lambda b: b.date[:10])
    cleaned: list[tuple[str, float, float | None, float | None, float | None, int]] = []
    seen: set[str] = set()
    for b in ordered:
        d = b.date[:10]
        c = b.close
        if not d or d in seen or not math.isfinite(c) or c <= 0:
            continue
        seen.add(d)
        o = b.open if (b.open is not None and math.isfinite(b.open)) else None
        h = b.high if (b.high is not None and math.isfinite(b.high)) else None
        lo = b.low if (b.low is not None and math.isfinite(b.low)) else None
        cleaned.append((d, c, o, h, lo, int(b.volume)))
    return cleaned


def _pct_return(latest: float, base: float) -> float | None:
    if base <= 0:
        return None
    return round(((latest / base) - 1.0) * 100.0, 2)


def _sma_distance_pct(closes: Sequence[float], window: int) -> float | None:
    if len(closes) < window:
        return None
    avg = sum(closes[-window:]) / window
    return _pct_return(closes[-1], avg)


def _mean_range_pct(
    rows: Sequence[tuple[str, float, float | None, float | None, float | None, int]],
    window: int,
) -> float | None:
    vals: list[float] = []
    for _, _, _, h, lo, _ in rows[-window:]:
        if h is not None and lo is not None and lo > 0 and h >= lo:
            vals.append(((h - lo) / lo) * 100.0)
    if not vals:
        return None
    return round(sum(vals) / len(vals), 2)


def _wilder_rsi(closes: Sequence[float], period: int = 14) -> float | None:
    """Compute Wilder's RSI(period) from chronological closes."""
    if len(closes) < period + 1:
        return None
    gains: list[float] = []
    losses: list[float] = []
    for i in range(1, len(closes)):
        delta = closes[i] - closes[i - 1]
        gains.append(max(delta, 0.0))
        losses.append(max(-delta, 0.0))
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for i in range(period, len(gains)):
        avg_gain = ((avg_gain * (period - 1)) + gains[i]) / period
        avg_loss = ((avg_loss * (period - 1)) + losses[i]) / period
    if avg_loss == 0.0:
        return 100.0 if avg_gain > 0.0 else 50.0
    rs = avg_gain / avg_loss
    return round(100.0 - (100.0 / (1.0 + rs)), 2)


def compute_ohlcv_snapshot(bars: Sequence[OhlcvBar]) -> OhlcvSnapshot | None:
    """Compute a provider-neutral return/DMA/RSI/range-vol snapshot from OHLCV bars."""
    cleaned = _clean_ohlcv_bars(bars)
    if not cleaned:
        return None
    closes = [x[1] for x in cleaned]
    last_date, last_close, _, _, _, last_vol = cleaned[-1]
    last_year = last_date[:4]
    prior_year_closes = [x[1] for x in cleaned if len(x[0]) >= 4 and x[0][:4] < last_year]
    ytd_pct = _pct_return(last_close, prior_year_closes[-1]) if prior_year_closes else None

    trail_252 = cleaned[-252:]
    highs_252 = [h if (h is not None and h > 0) else c for _, c, _, h, _, _ in trail_252]
    max_high = max(highs_252) if highs_252 else None
    high_52w_pct = _pct_return(last_close, max_high) if (max_high is not None and max_high > 0) else None

    prior_vols = [x[5] for x in cleaned[-21:-1] if x[5] > 0]
    rel_vol = round(last_vol / (sum(prior_vols) / len(prior_vols)), 2) if (last_vol > 0 and prior_vols) else None

    return OhlcvSnapshot(
        as_of=last_date,
        price=round(last_close, 2),
        change_pct=_pct_return(last_close, closes[-2]) if len(closes) >= 2 else None,
        perf_1w_pct=_pct_return(last_close, closes[-6]) if len(closes) >= 6 else None,
        perf_1m_pct=_pct_return(last_close, closes[-22]) if len(closes) >= 22 else None,
        perf_ytd_pct=ytd_pct,
        perf_52w_pct=_pct_return(last_close, closes[-253]) if len(closes) >= 253 else None,
        high_52w_pct=high_52w_pct,
        sma20_pct=_sma_distance_pct(closes, 20),
        sma50_pct=_sma_distance_pct(closes, 50),
        sma200_pct=_sma_distance_pct(closes, 200),
        rsi_14=_wilder_rsi(closes, 14),
        volatility_1w_pct=_mean_range_pct(cleaned, 5),
        volatility_4w_pct=_mean_range_pct(cleaned, 21),
        relative_volume=rel_vol,
    )


def ewma_annualized_vol(
    log_rets: Sequence[float],
    *,
    lam: float = 0.94,
    decimals: int = 2,
) -> float | None:
    """Compute RiskMetrics EWMA annualized volatility (%) from chronological log returns."""
    if len(log_rets) < 5 or not (0.0 < lam < 1.0):
        return None
    seed_n = min(20, len(log_rets))
    var = sum(r * r for r in log_rets[:seed_n]) / seed_n
    one_minus_lam = 1.0 - lam
    for r in log_rets:
        var = lam * var + one_minus_lam * (r * r)
    if var < 0.0:
        return None
    return round(math.sqrt(var * 252.0) * 100.0, decimals)


def compute_ohlcv_core(
    bars: Sequence[OhlcvBar],
    *,
    rv_decimals: int = 2,
) -> dict[str, Any]:
    """Compute log returns, RMS realized vols, EWMA vol, and overnight gap share from typed OHLCV bars."""
    cleaned = _clean_ohlcv_bars(bars)

    if len(cleaned) < 2:
        return {}

    closes = [x[1] for x in cleaned]
    log_rets: list[tuple[str, float, float]] = []  # (date, pct_ret, log_ret)
    gap_lrs: list[float] = []
    for i in range(1, len(cleaned)):
        d, c1, o1, _, _, _ = cleaned[i]
        c0 = cleaned[i - 1][1]
        lr = math.log(c1 / c0)
        pct = ((c1 / c0) - 1.0) * 100.0
        log_rets.append((d, pct, lr))
        if o1 is not None and o1 > 0:
            gap_lrs.append(math.log(o1 / c0))

    def _rms_ann(window_lrs: Sequence[float]) -> float | None:
        return rms_annualized_vol(window_lrs, decimals=rv_decimals)

    all_lrs = [x[2] for x in log_rets]
    rv_5d = _rms_ann(all_lrs[-5:]) if len(all_lrs) >= 5 else None
    rv_10d = _rms_ann(all_lrs[-10:]) if len(all_lrs) >= 10 else None
    rv_21d = _rms_ann(all_lrs[-21:]) if len(all_lrs) >= 21 else None
    rv_63d = _rms_ann(all_lrs[-63:]) if len(all_lrs) >= 63 else None
    rv_ewma = ewma_annualized_vol(all_lrs[-120:], lam=0.94, decimals=rv_decimals) if len(all_lrs) >= 21 else None

    gap_vol_ratio: float | None = None
    if len(gap_lrs) >= 21 and rv_21d and rv_21d > 0:
        gap_rv_21d = _rms_ann(gap_lrs[-21:])
        if gap_rv_21d is not None:
            gap_vol_ratio = round(gap_rv_21d / rv_21d, 2)

    return {
        "cleaned": cleaned,
        "closes": closes,
        "log_rets": log_rets,
        "all_lrs": all_lrs,
        "gap_lrs": gap_lrs,
        "rv_5d": rv_5d,
        "rv_10d": rv_10d,
        "rv_21d": rv_21d,
        "rv_63d": rv_63d,
        "rv_ewma": rv_ewma,
        "gap_vol_ratio": gap_vol_ratio,
        "rms_ann": _rms_ann,
    }
