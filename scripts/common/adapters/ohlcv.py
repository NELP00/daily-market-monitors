"""Layer 1 vendor-neutral OHLCV ingestion adapters (coerces raw dict/string payloads into OhlcvBar)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from scripts.common.core_analysis.ohlcv import OhlcvBar, OhlcvSnapshot
from scripts.common.core_analysis.parsing import parse_float

_OHLCV_STRIP_TOKENS = (",", "$", "%")


def coerce_ohlcv_bars(raw: Sequence[Mapping[str, Any]]) -> list[OhlcvBar]:
    """Coerce raw OHLCV bar mappings (handling ``$``, ``%``, ``,`` strings) into sorted, deduplicated OhlcvBars."""
    valid_raw = [b for b in raw if isinstance(b, Mapping) and str(b.get("date") or "").strip()]
    valid_raw.sort(key=lambda b: str(b.get("date") or "")[:10])
    out: list[OhlcvBar] = []
    seen: set[str] = set()
    for b in valid_raw:
        d = str(b.get("date") or "")[:10]
        c = parse_float(b.get("close"), strip_tokens=_OHLCV_STRIP_TOKENS)
        if not d or d in seen or c is None or c <= 0:
            continue
        seen.add(d)
        o = parse_float(b.get("open"), strip_tokens=_OHLCV_STRIP_TOKENS)
        h = parse_float(b.get("high"), strip_tokens=_OHLCV_STRIP_TOKENS)
        lo = parse_float(b.get("low"), strip_tokens=_OHLCV_STRIP_TOKENS)
        vol = int(parse_float(b.get("volume"), strip_tokens=_OHLCV_STRIP_TOKENS) or 0)
        out.append(OhlcvBar(date=d, close=c, open=o, high=h, low=lo, volume=vol))
    return out


def ohlcv_snapshot_to_quote_fields(snap: OhlcvSnapshot) -> dict[str, str]:
    """Format a canonical ``OhlcvSnapshot`` into Finviz-compatible quote dict keys."""
    out: dict[str, str] = {
        "as_of": snap.as_of,
        "price": f"{snap.price:.2f}",
    }
    pct_fields = (
        ("change", snap.change_pct),
        ("perf1w", snap.perf_1w_pct),
        ("perf4w", snap.perf_1m_pct),
        ("perfYtd", snap.perf_ytd_pct),
        ("perf52w", snap.perf_52w_pct),
        ("high52w", snap.high_52w_pct),
        ("sma20", snap.sma20_pct),
        ("sma50", snap.sma50_pct),
        ("sma200", snap.sma200_pct),
        ("volatility1w", snap.volatility_1w_pct),
        ("volatility4w", snap.volatility_4w_pct),
    )
    for key, val in pct_fields:
        if val is not None:
            out[key] = f"{val:.2f}%"
    if snap.rsi_14 is not None:
        out["rsi"] = f"{snap.rsi_14:.2f}"
    if snap.relative_volume is not None:
        out["relativeVolume"] = f"{snap.relative_volume:.2f}"
    return out
