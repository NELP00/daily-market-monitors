"""Layer 0 pure text, numeric parsing, median, and formatting helpers (stdlib only)."""

from __future__ import annotations

import math
import re
import statistics
from collections.abc import Iterable
from typing import Any


def clean_text(val: Any) -> str:
    """Collapse internal whitespace and strip text."""
    if val is None:
        return ""
    return re.sub(r"\s+", " ", str(val)).strip()


def parse_float(
    val: object,
    *,
    strip_tokens: tuple[str, ...] = (",", "%", "$", "bp"),
    regex_extract: bool = False,
) -> float | None:
    """Parse numeric text into finite float, returning None for blanks, dashes, booleans, or NaN/Inf."""
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        num = float(val)
        return num if math.isfinite(num) else None
    text = str(val)
    if not text:
        return None
    cleaned = text
    for token in strip_tokens:
        cleaned = cleaned.replace(token, "")
    cleaned = cleaned.strip()
    if not cleaned or cleaned == "-":
        return None
    if regex_extract:
        m = re.search(r"[+-]?\d+(?:\.\d+)?", cleaned)
        if not m:
            return None
        cleaned = m.group(0)
    try:
        num = float(cleaned)
    except ValueError:
        return None
    return num if math.isfinite(num) else None


def safe_median(vals: Iterable[float | None]) -> float | None:
    """Return the median of non-None finite floats, or None when no valid values remain."""
    clean = [v for v in vals if v is not None and math.isfinite(v)]
    return float(statistics.median(clean)) if clean else None


def fmt_num(
    val: float | None,
    fmt: str = ".1f",
    suffix: str = "",
    default: str = "—",
) -> str:
    """Format a nullable finite float with an optional suffix, returning default for None/NaN/Inf."""
    if val is None or not math.isfinite(val):
        return default
    return f"{val:{fmt}}{suffix}"
