"""Shared CSV history persistence, dated-row loaders, and staleness-guarded snapshot helpers."""

from __future__ import annotations

import csv
import datetime as dt
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from scripts.common.core_analysis.parsing import parse_float
from scripts.common.core_analysis.time_utils import iso_date_age_days

__all__ = [
    "find_prior_csv_value",
    "load_csv_by_date",
    "load_dated_csv_rows",
    "load_latest_csv_snapshot",
    "parse_float",
    "upsert_csv_rows",
    "write_csv_rows",
]


def write_csv_rows(
    path: Path,
    columns: Sequence[str],
    rows: Sequence[Mapping[str, Any]],
) -> list[dict[str, str]]:
    """Normalize rows to columns, write CSV creating parent dirs, and return normalized rows."""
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
    columns: Sequence[str],
    rows_new: Sequence[Mapping[str, Any]],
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
    for row_new in rows_new:
        k = tuple(str(row_new.get(c) or "").strip() for c in key_cols)
        rows_by_key[k] = {col: str(row_new.get(col, "") if row_new.get(col) is not None else "") for col in columns}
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


def load_dated_csv_rows(
    csv_path: Path,
    *,
    date_col: str = "date",
    warn_on_error: bool = True,
) -> tuple[list[tuple[dt.date, str, dict[str, str]]], str]:
    """Read chronologically sorted (date_obj, iso_str, clean_nonempty_row) tuples plus status reason."""
    if not csv_path.exists():
        return [], "missing"
    dated: list[tuple[dt.date, str, dict[str, str]]] = []
    try:
        with csv_path.open("r", encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                d_raw = (row.get(date_col) or "").strip()[:10]
                if not d_raw:
                    continue
                try:
                    d_obj = dt.date.fromisoformat(d_raw)
                except ValueError:
                    continue
                clean = {
                    k.strip(): v.strip()
                    for k, v in row.items()
                    if k and v is not None and v.strip()
                }
                dated.append((d_obj, d_raw, clean))
    except Exception as exc:
        if warn_on_error:
            print(f"[warn] Failed to read {csv_path}: {exc}", file=sys.stderr)
        return [], f"read_error ({exc.__class__.__name__})"
    dated.sort(key=lambda x: x[0])
    return dated, "" if dated else "empty_csv"


def find_prior_csv_value(
    dated_rows: Sequence[tuple[dt.date, str, Mapping[str, str]]],
    latest_d: dt.date,
    col: str,
    *,
    min_days: int = 5,
    max_days: int = 10,
    target_days: int = 7,
) -> float | None:
    """Return the numeric value of col closest to target_days before latest_d within [min_days, max_days]."""
    cands: list[tuple[int, float]] = []
    for d_obj, _iso, row in dated_rows:
        delta = (latest_d - d_obj).days
        if min_days <= delta <= max_days:
            val = parse_float(row.get(col))
            if val is not None:
                cands.append((abs(delta - target_days), val))
    if not cands:
        return None
    cands.sort(key=lambda x: x[0])
    return cands[0][1]


def load_latest_csv_snapshot(
    csv_path: Path,
    *,
    ref_date: dt.date | None = None,
    max_age_days: int = 7,
    fallback_cols: Sequence[str] = (),
    wow_cols: Sequence[str] = (),
    clamp_non_negative: bool = True,
    warn_on_error: bool = True,
) -> dict[str, Any]:
    """Load the latest date-coherent row from a history CSV with staleness guard, fallbacks & WoW deltas."""
    dated_rows, err = load_dated_csv_rows(csv_path, warn_on_error=warn_on_error)
    if err == "missing" or err == "empty_csv":
        return {"_meta": {"date": "", "age_days": None, "stale": False, "missing": True, "col_dates": {}, "wow_deltas": {}}}
    if err:
        return {"_meta": {"date": "", "age_days": None, "stale": False, "error": err, "col_dates": {}, "wow_deltas": {}}}

    latest_d, latest_str, latest_row = dated_rows[-1]
    age = iso_date_age_days(latest_str, ref_date, clamp_non_negative=clamp_non_negative)
    if age is not None and age > max_age_days:
        return {
            "_meta": {
                "date": latest_str,
                "age_days": age,
                "stale": True,
                "missing": False,
                "col_dates": {},
                "wow_deltas": {},
            }
        }

    out: dict[str, Any] = dict(latest_row)
    col_dates: dict[str, str] = {k: latest_str for k in latest_row if k != "date"}

    if fallback_cols:
        for col in fallback_cols:
            if out.get(col):
                continue
            for _prev_d, prev_str, prev_row in reversed(dated_rows[:-1]):
                val = prev_row.get(col)
                if not val:
                    continue
                prev_age = iso_date_age_days(prev_str, ref_date, clamp_non_negative=clamp_non_negative)
                if prev_age is not None and prev_age > max_age_days:
                    break
                out[col] = val
                col_dates[col] = prev_str
                break

    wow_deltas: dict[str, float] = {}
    if wow_cols and len(dated_rows) >= 2:
        for col in wow_cols:
            cur_v = parse_float(out.get(col, ""))
            if cur_v is None:
                continue
            ref_val: float | None = None
            for prev_d, _, prev_row in reversed(dated_rows[:-1]):
                gap = (latest_d - prev_d).days
                if gap < 4:
                    continue
                if gap > 14:
                    break
                pv = parse_float(prev_row.get(col, ""))
                if pv is not None:
                    ref_val = pv
                    break
            if ref_val is not None:
                wow_deltas[col] = round(cur_v - ref_val, 3)

    out["_meta"] = {
        "date": latest_str,
        "age_days": age,
        "stale": False,
        "missing": False,
        "col_dates": col_dates,
        "wow_deltas": wow_deltas,
    }
    return out
