"""Shared float parsing and idempotent CSV history helpers."""

from __future__ import annotations

import csv
import re
from pathlib import Path
from typing import Any


def parse_float(
    val: object,
    *,
    strip_tokens: tuple[str, ...] = (",", "%", "$", "bp"),
    regex_extract: bool = False,
) -> float | None:
    """Parse numeric text into float, returning None for blanks, dashes, or booleans."""
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val)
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
        return float(cleaned)
    except ValueError:
        return None


def upsert_csv_rows(
    path: Path,
    columns: list[str],
    rows_new: list[dict[str, Any]],
    key_cols: tuple[str, ...] = ("date",),
) -> list[dict[str, str]]:
    """Idempotently upsert CSV rows keyed by key_cols and return all rows sorted by key."""
    rows_by_key: dict[tuple[str, ...], dict[str, str]] = {}
    if path.exists():
        with path.open("r", encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                k = tuple((r.get(c) or "").strip() for c in key_cols)
                if all(k):
                    rows_by_key[k] = {col: str(r.get(col) or "") for col in columns}
    for r in rows_new:
        k = tuple(str(r.get(c) or "").strip() for c in key_cols)
        rows_by_key[k] = {col: str(r.get(col, "") if r.get(col) is not None else "") for col in columns}
    ordered = [rows_by_key[k] for k in sorted(rows_by_key.keys())]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        writer.writerows(ordered)
    return ordered


def load_csv_by_date(path: Path, date_col: str = "date") -> dict[str, dict[str, str]]:
    """Load a dated CSV file into a dict keyed by date_col."""
    rows: dict[str, dict[str, str]] = {}
    if not path.exists():
        return rows
    with path.open("r", encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            d = (r.get(date_col) or "").strip()
            if d:
                rows[d] = dict(r)
    return rows
