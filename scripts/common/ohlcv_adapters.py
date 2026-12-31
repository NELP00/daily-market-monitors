"""Layer 1 vendor-neutral OHLCV ingestion adapters (coerces raw dict/string payloads into OhlcvBar)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from scripts.common.core_analysis.ohlcv import OhlcvBar
from scripts.common.parsing import parse_float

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
