"""Ornn AI OCPI (transacted GPU rental index) & OTPI (inference token pricing) API adapters.

Extracted from ``scripts/monitors/monitor_gpu_rent.py`` for Single Responsibility (SRP) and
Dependency Inversion (DIP): ``http_request`` and Ornn universe constants are injected via
``GpuRentOrnnDeps`` so this module has zero circular imports back into the monitor script and
test patches on ``monitor_gpu_rent.http_request`` continue to intercept calls cleanly.
"""

from __future__ import annotations

import datetime as dt
import json
import statistics
import sys
import urllib.parse
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from scripts.common.core_analysis.parsing import parse_float
from scripts.common.transport.feed_state import classify_fetch_error, make_feed_state


@dataclass(frozen=True)
class GpuRentOrnnDeps:
    """Injected HTTP transport and Ornn catalog metadata keeping adapters acyclic."""

    http_request: Callable[..., bytes]
    ornn_api_base: str
    ornn_core_gpus: Sequence[tuple[str, str, str]]
    ornn_all_gpus: Sequence[tuple[str, str, str]]
    ornn_api_to_canon: Mapping[str, str]
    ornn_otpi_classes: Sequence[tuple[str, str, str]]
    ornn_otpi_labs: Sequence[tuple[str, str, str]]


def _compute_series_pct_chg(series: list[tuple[str, float]], lookback_days: int) -> float | None:
    """Compute % change from nearest point within a tight tolerance window around `lookback_days`."""
    if len(series) < 2:
        return None
    try:
        lat_d = dt.date.fromisoformat(series[-1][0])
    except ValueError:
        return None
    lat_v = series[-1][1]
    if lat_v <= 0:
        return None
    if lookback_days == 1:
        prev_v = series[-2][1]
        return ((lat_v / prev_v) - 1.0) * 100.0 if prev_v > 0 else None
    min_age = max(lookback_days - 2, 1) if lookback_days <= 10 else max(lookback_days - 5, 1)
    max_age = lookback_days + 5 if lookback_days <= 10 else lookback_days + 15
    cands: list[tuple[int, float]] = []
    for ds, val in series[:-1]:
        if val <= 0:
            continue
        try:
            age = (lat_d - dt.date.fromisoformat(ds)).days
        except ValueError:
            continue
        if min_age <= age <= max_age:
            cands.append((abs(age - lookback_days), val))
    if not cands:
        return None
    _, prev_v = min(cands, key=lambda x: x[0])
    return ((lat_v / prev_v) - 1.0) * 100.0 if prev_v > 0 else None


def fetch_ornn_ocpi(*, deps: GpuRentOrnnDeps, feed_states: dict[str, dict[str, Any]] | None = None) -> dict[str, dict[str, Any]]:
    """Fetch Ornn Compute Price Index (OCPI) settled prices & 90d history (zero-key public API)."""
    out: dict[str, dict[str, Any]] = {}
    errors: list[tuple[str, bool]] = []
    try:
        raw = deps.http_request(f"{deps.ornn_api_base}/api/daily-index/all", timeout=15)
        payload = json.loads(raw.decode("utf-8"))
        for row in payload.get("data") or []:
            api_name = str(row.get("gpu_type") or "").strip()
            canon = deps.ornn_api_to_canon.get(api_name)
            val = parse_float(row.get("index_value"))
            if not canon or val is None or val <= 0:
                continue
            settle_date = str(row.get("date") or payload.get("date") or "")[:10]
            bbg = next((b for c, _a, b in deps.ornn_all_gpus if c == canon), "")
            out[canon] = {
                "api_name": api_name,
                "settle": val,
                "date": settle_date,
                "bloomberg": bbg,
                "history": [],
                "chg_1d": None,
                "chg_7d": None,
                "chg_30d": None,
                "chg_90d": None,
            }
    except Exception as exc:
        print(f"[warn] Ornn OCPI daily index unavailable: {exc}", file=sys.stderr)
        errors.append(classify_fetch_error(exc))

    def _fetch_hist(item: tuple[str, str, str]) -> tuple[str, list[tuple[str, float]]]:
        canon, api_name, _bbg = item
        url = f"{deps.ornn_api_base}/api/gpu/{urllib.parse.quote(api_name, safe='')}/index-history"
        raw_h = deps.http_request(url, timeout=15)
        data_h = json.loads(raw_h.decode("utf-8"))
        pts: list[tuple[str, float]] = []
        for entry in data_h.get("data") or []:
            ts = str(entry.get("timestamp") or "")[:10]
            v = parse_float(entry.get("index_value"))
            if ts and v is not None and v > 0:
                pts.append((ts, v))
        pts.sort(key=lambda x: x[0])
        return canon, pts

    if out:
        hist_errors = 0
        # Sequential across all 6 institutional GPUs to stay polite to anonymous per-IP rate limits.
        for canon, api_name, bbg in deps.ornn_all_gpus:
            if canon not in out:
                continue
            try:
                _c, pts = _fetch_hist((canon, api_name, bbg))
                if pts:
                    out[canon]["history"] = pts
                    out[canon]["chg_1d"] = _compute_series_pct_chg(pts, 1)
                    out[canon]["chg_7d"] = _compute_series_pct_chg(pts, 7)
                    out[canon]["chg_30d"] = _compute_series_pct_chg(pts, 30)
                    out[canon]["chg_90d"] = _compute_series_pct_chg(pts, 90)
            except Exception as exc:
                hist_errors += 1
                print(f"[warn] Ornn OCPI history unavailable for {canon}: {exc}", file=sys.stderr)
                errors.append(classify_fetch_error(exc))

        if feed_states is not None:
            core_loaded = sum(1 for c, _a, _b in deps.ornn_core_gpus if c in out)
            as_of = next((v["date"] for v in out.values() if v.get("date")), "")
            status = "ok" if core_loaded == len(deps.ornn_core_gpus) and hist_errors == 0 else "degraded"
            detail = f"{len(out)} GPUs settled" + (f" ({hist_errors} hist err)" if hist_errors else "")
            feed_states["ornn"] = make_feed_state(
                "Ornn OCPI (`api.ornnai.com`)",
                status,
                as_of=as_of,
                detail=detail,
                reason=errors[0][0] if errors else "",
                retryable=any(r for _, r in errors),
            )
    elif feed_states is not None:
        feed_states["ornn"] = make_feed_state(
            "Ornn OCPI (`api.ornnai.com`)",
            "unavailable",
            reason=errors[0][0] if errors else "empty_index",
            retryable=any(r for _, r in errors) if errors else True,
        )
    return out


def _ornn_smoothed_pct_chg(
    series: list[tuple[str, float]],
    target_days: int,
    *,
    window: int = 5,
) -> float | None:
    """Compute 5D-median-smoothed % change over `target_days` to damp single-day model-mix spikes."""
    dated: list[tuple[dt.date, float]] = []
    for ds, val in series:
        if val <= 0:
            continue
        try:
            dated.append((dt.date.fromisoformat(ds[:10]), float(val)))
        except ValueError:
            continue
    dated.sort(key=lambda x: x[0])
    if len(dated) < 2:
        return None
    lat_d = dated[-1][0]
    min_age = max(target_days - 2, 1) if target_days <= 10 else max(target_days - 5, 1)
    max_age = target_days + 5 if target_days <= 10 else target_days + 15
    cands = [
        (abs((lat_d - d).days - target_days), i)
        for i, (d, _v) in enumerate(dated[:-1])
        if min_age <= (lat_d - d).days <= max_age
    ]
    if not cands:
        return None
    _, idx = min(cands, key=lambda x: x[0])
    if len(dated) >= window * 2:
        cur_med = statistics.median(v for _, v in dated[-window:])
        if idx >= window - 1:
            prev_slice = dated[idx - window + 1 : idx + 1]
        else:
            prev_slice = dated[0 : min(len(dated), window)]
        prev_med = statistics.median(v for _, v in prev_slice)
        if prev_med <= 0:
            return None
        return round(((cur_med / prev_med) - 1.0) * 100.0, 1)
    prev_v = dated[idx][1]
    if prev_v <= 0:
        return None
    return round(((dated[-1][1] / prev_v) - 1.0) * 100.0, 1)


def _summarize_otpi_series(
    pts_by_date: dict[str, float],
    *,
    labs_priced: int | None = None,
) -> dict[str, Any] | None:
    if not pts_by_date:
        return None
    pts = sorted(pts_by_date.items(), key=lambda x: x[0])
    entry: dict[str, Any] = {
        "latest": pts[-1][1],
        "date": pts[-1][0],
        "med_5d": statistics.median(v for _, v in pts[-5:]),
        "chg_7d": _ornn_smoothed_pct_chg(pts, 7, window=5),
        "chg_30d": _ornn_smoothed_pct_chg(pts, 30, window=5),
        "chg_90d": _ornn_smoothed_pct_chg(pts, 90, window=5),
        "history": pts,
    }
    if labs_priced is not None:
        entry["labs_priced"] = labs_priced
    return entry


def fetch_ornn_otpi(
    *,
    deps: GpuRentOrnnDeps,
    now_utc: dt.datetime | None = None,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Fetch Ornn Token Price Index (OTPI) weight-class composites and 4 free frontier labs (90D trailing)."""
    ref_date = (now_utc or dt.datetime.now(dt.timezone.utc)).date()
    # delta=95 clamps cleanly to the free 91-day trailing window on api.ornnai.com, guaranteeing exact 90D lookback.
    start_iso = (ref_date - dt.timedelta(days=95)).isoformat()
    end_iso = ref_date.isoformat()

    classes: dict[str, dict[str, Any]] = {}
    labs: dict[str, dict[str, Any]] = {}
    errors: list[tuple[str, bool]] = []

    try:
        wc_url = f"{deps.ornn_api_base}/api/otpi/weight-class?startDate={start_iso}&endDate={end_iso}"
        wc_payload = json.loads(deps.http_request(wc_url, timeout=15).decode("utf-8"))
        cls_pts: dict[str, dict[str, float]] = {}
        cls_labs_priced: dict[str, tuple[str, int]] = {}
        allowed_classes = {k for k, _lbl, _cov in deps.ornn_otpi_classes}
        for row in wc_payload.get("data") or []:
            cls_key = str(row.get("class") or "").strip().lower()
            ds = str(row.get("date") or "")[:10]
            val = parse_float(row.get("indexPerMtok"))
            if cls_key not in allowed_classes or not ds or val is None or val <= 0:
                continue
            cls_pts.setdefault(cls_key, {})[ds] = float(val)
            raw_lp = row.get("labsPriced")
            if raw_lp is not None:
                try:
                    lp_int = int(raw_lp)
                except (TypeError, ValueError):
                    lp_int = 0
                prev = cls_labs_priced.get(cls_key)
                if lp_int > 0 and (prev is None or ds >= prev[0]):
                    cls_labs_priced[cls_key] = (ds, lp_int)
        for cls_key, _lbl, _cov in deps.ornn_otpi_classes:
            lp_val = cls_labs_priced[cls_key][1] if cls_key in cls_labs_priced else None
            entry = _summarize_otpi_series(cls_pts.get(cls_key) or {}, labs_priced=lp_val)
            if entry is not None:
                classes[cls_key] = entry
    except Exception as exc:
        print(f"[warn] Ornn OTPI weight-class unavailable: {exc}", file=sys.stderr)
        errors.append(classify_fetch_error(exc))

    try:
        lab_url = f"{deps.ornn_api_base}/api/otpi?startDate={start_iso}&endDate={end_iso}"
        lab_payload = json.loads(deps.http_request(lab_url, timeout=15).decode("utf-8"))
        lab_pts: dict[str, dict[str, float]] = {}
        allowed_labs = {k for k, _lbl, _cov in deps.ornn_otpi_labs}
        for row in lab_payload.get("data") or []:
            lab_key = str(row.get("lab") or "").strip().lower()
            ds = str(row.get("date") or "")[:10]
            val = parse_float(row.get("indexPerMtok"))
            if lab_key not in allowed_labs or not ds or val is None or val <= 0:
                continue
            lab_pts.setdefault(lab_key, {})[ds] = float(val)
        for lab_key, _lbl, _cov in deps.ornn_otpi_labs:
            entry = _summarize_otpi_series(lab_pts.get(lab_key) or {})
            if entry is not None:
                labs[lab_key] = entry
    except Exception as exc:
        print(f"[warn] Ornn OTPI per-lab index unavailable: {exc}", file=sys.stderr)
        errors.append(classify_fetch_error(exc))

    if not classes and not labs:
        if feed_states is not None:
            feed_states["ornn_otpi"] = make_feed_state(
                "Ornn OTPI (`api.ornnai.com`)",
                "unavailable",
                reason=errors[0][0] if errors else "empty_index",
                retryable=any(r for _, r in errors) if errors else True,
            )
        return {}

    all_dates = [str(v.get("date") or "") for v in (*classes.values(), *labs.values()) if v.get("date")]
    as_of = str((classes.get("closed") or {}).get("date") or (max(all_dates) if all_dates else ""))

    if feed_states is not None:
        all_ok = (
            not errors
            and len(classes) == len(deps.ornn_otpi_classes)
            and len(labs) == len(deps.ornn_otpi_labs)
        )
        status = "ok" if all_ok else "degraded"
        detail = f"{len(classes)}/{len(deps.ornn_otpi_classes)} classes · {len(labs)}/{len(deps.ornn_otpi_labs)} labs"
        feed_states["ornn_otpi"] = make_feed_state(
            "Ornn OTPI (`api.ornnai.com`)",
            status,
            as_of=as_of,
            detail=detail,
            reason=errors[0][0] if errors else ("" if all_ok else "partial_series"),
            retryable=any(r for _, r in errors),
        )
    return {"date": as_of, "classes": classes, "labs": labs}
