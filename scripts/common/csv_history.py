"""Shared CSV history persistence helpers (delegating parse_float to Layer 0 parsing)."""

from __future__ import annotations

import csv
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from scripts.common.parsing import parse_float

__all__ = ["load_csv_by_date", "parse_float", "upsert_csv_rows", "write_csv_rows"]


def write_csv_rows(
    path: Path,
    columns: Sequence[str],
    rows: Sequence[dict[str, Any]],
) -> list[dict[str, str]]:
    """Normalize rows to columns, write CSV atomically creating parent dirs, and return normalized rows."""
    normalized = [
        {col: str(r.get(col, "") if r.get(col) is not None else "") for col in columns}
        for r in rows
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(columns))
        writer.writeheader()
        writer.writerows(normalized)
    return normalized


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
    return write_csv_rows(path, columns, ordered)


def load_csv_by_date(
    path: Path,
    date_col: str = "date",
    *,
    columns: Sequence[str] | None = None,
    strip_values: bool = False,
) -> dict[str, dict[str, str]]:
    """Load a dated CSV file into a dict keyed by date_col (optionally projected to columns)."""
    rows: dict[str, dict[str, str]] = {}
    if not path.exists():
        return rows
    with path.open("r", encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            d = (r.get(date_col) or "").strip()
            if not d:
                continue
            if columns is not None:
                if strip_values:
                    rows[d] = {col: str(r.get(col) or "").strip() for col in columns}
                else:
                    rows[d] = {col: str(r.get(col) or "") for col in columns}
            elif strip_values:
                rows[d] = {k: str(v or "").strip() for k, v in r.items()}
            else:
                rows[d] = dict(r)
    return rows
