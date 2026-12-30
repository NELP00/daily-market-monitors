"""Layer 0 provider-neutral OHLCV bar analysis and realized-volatility math (stdlib only)."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from scripts.common.core_analysis.stats import rms_annualized_vol


@dataclass(frozen=True, slots=True)
class OhlcvBar:
    """Canonical single-session OHLCV observation independent of upstream provider."""

    date: str
    close: float
    open: float | None = None
    high: float | None = None
    low: float | None = None
    volume: int = 0


def compute_ohlcv_core(
    bars: Sequence[OhlcvBar],
    *,
    rv_decimals: int = 2,
) -> dict[str, Any]:
    """Compute log returns, RMS realized vols, and overnight gap share from typed OHLCV bars."""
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
        "gap_vol_ratio": gap_vol_ratio,
        "rms_ann": _rms_ann,
    }
