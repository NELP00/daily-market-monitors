#!/usr/bin/env python3
"""Daily Cloud GPU Rental Pricing Monitor (Ornn OCPI/OTPI, Gloom Index, Nebius, CoreWeave).

Uses locked Python 3.12 runtime dependencies via `scripts/common/` (`httpx`, `tenacity`, `beautifulsoup4`, `jinja2`).
Tracks hourly $/GPU-hr rates across Ornn OCPI (transacted neocloud settles), Ornn OTPI (volume-weighted inference
output pricing across Closed vs. Open weight classes and 4 frontier labs), Gloom Data GPU Index & Daily Settle
(13–20+ cloud list benchmark), Nebius AI Cloud (direct holding `NBIS`), and CoreWeave (credit-stress peer `CRWV`),
persists daily history to CSV, and generates a vector SVG trend chart.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import statistics
import sys
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts.common.concurrency import collect_feeds_parallel
from scripts.common.csv_history import load_csv_by_date, write_csv_rows
from scripts.common.feed_state import classify_fetch_error, make_feed_state, render_feed_provenance_markdown
from scripts.common.html_parsers import extract_html_tables, extract_visible_text
from scripts.common.http import http_request as _common_http_request
from scripts.common.http import send_webhook as _common_send_webhook
from scripts.common.monitor_io import dispatch_webhook_safe, emit_report_output
from scripts.common.parsing import parse_float
from scripts.common.svg import render_svg_document
from scripts.common.templates import render_template
from scripts.common.time_utils import HKT

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

FEED_PROVENANCE_ORDER = ("ornn", "ornn_otpi", "gloom_index", "nebius", "coreweave")

ORNN_API_BASE = "https://api.ornnai.com"
ORNN_CORE_GPUS = (
    ("B300", "B300", ""),
    ("B200", "B200", "ORNNB200"),
    ("H200 SXM", "H200", ""),
    ("H100 SXM", "H100 SXM", "ORNNH100"),
)
ORNN_EXTRA_GPUS = (
    ("A100 SXM4", "A100 SXM4", ""),
    ("RTX PRO 6000 WS", "RTX PRO 6000 WS", ""),
)
ORNN_ALL_GPUS = ORNN_CORE_GPUS + ORNN_EXTRA_GPUS
ORNN_API_TO_CANON = {api_name: canon for canon, api_name, _bbg in ORNN_ALL_GPUS}

ORNN_OTPI_CLASSES = (
    ("closed", "Closed Composite", "3 closed labs"),
    ("open", "Open Composite", "8 open-weight labs"),
)
ORNN_OTPI_LABS = (
    ("anthropic", "Anthropic", "Closed frontier"),
    ("google", "Google", "Closed frontier"),
    ("openai", "OpenAI", "Closed frontier"),
    ("deepseek", "DeepSeek", "Open-weight"),
)

HISTORY_COLUMNS = [
    "date",
    "nebius_b300",
    "nebius_b200",
    "nebius_h200",
    "nebius_h100",
    "coreweave_b300",
    "coreweave_b200",
    "coreweave_h200",
    "coreweave_h100",
    "settle_b300",
    "settle_b200",
    "settle_h200",
    "settle_h100",
    "ornn_b300",
    "ornn_b200",
    "ornn_h200",
    "ornn_h100",
    "otpi_closed",
    "otpi_open",
]

MARKET_INDEX_COLUMNS = [
    "date",
    "granularity",
    "b300_idx",
    "b200_idx",
    "h200_idx",
    "h100_idx",
]

GLOOM_GPU_SLUGS = {
    "B300": ("b300", "b300_idx"),
    "B200": ("b200", "b200_idx"),
    "H200 SXM": ("h200", "h200_idx"),
    "H100 SXM": ("h100", "h100_idx"),
}

MONTH_MAP = {
    "Jan": 1, "Feb": 2, "Mar": 3, "Apr": 4, "May": 5, "Jun": 6,
    "Jul": 7, "Aug": 8, "Sep": 9, "Oct": 10, "Nov": 11, "Dec": 12,
}

MARKET_CHART_SERIES = [
    ("b300_idx", "B300", "B300", "#a78bfa"),
    ("b200_idx", "B200", "B200", "#38bdf8"),
    ("h200_idx", "H200 SXM", "H200", "#34d399"),
    ("h100_idx", "H100 SXM", "H100", "#fbbf24"),
]


def http_request(
    url: str,
    data: bytes | None = None,
    headers: dict[str, str] | None = None,
    timeout: int = 15,
) -> bytes:
    hdrs = {"User-Agent": USER_AGENT, "Accept": "application/json, text/html, application/xml, */*"}
    if headers:
        hdrs.update(headers)
    return _common_http_request(
        url,
        data=data,
        headers=hdrs,
        timeout=timeout,
        method="POST" if data is not None else "GET",
    )


def fetch_nebius_prices(*, feed_states: dict[str, dict[str, Any]] | None = None) -> dict[str, dict[str, float | None]]:
    """Parse official GPU hourly pricing from https://nebius.com/prices."""
    out: dict[str, dict[str, float | None]] = {}
    try:
        html = http_request("https://nebius.com/prices").decode("utf-8", errors="replace")
        txt = " ".join(re.sub(r"<[^>]+>", " ", html).split())

        patterns = [
            ("B300", r"NVIDIA HGX B300\b[^\$]{0,40}from\s+\$(\d+\.\d+)\s+\$(\d+\.\d+)"),
            ("B200", r"NVIDIA HGX B200\b[^\$]{0,40}from\s+\$(\d+\.\d+)\s+\$(\d+\.\d+)"),
            ("H200 SXM", r"NVIDIA HGX H200\b[^\$]{0,40}from\s+\$(\d+\.\d+)\s+\$(\d+\.\d+)"),
            ("H100 SXM", r"NVIDIA HGX H100\b[^\$]{0,40}from\s+\$(\d+\.\d+)\s+\$(\d+\.\d+)"),
            ("L40S", r"NVIDIA L40S with Intel CPU\b[^\$]{0,50}from\s+\$(\d+\.\d+)\*{0,2}\s+from\s+\$(\d+\.\d+)"),
        ]
        for key, pat in patterns:
            m = re.search(pat, txt, re.IGNORECASE)
            if m:
                out[key] = {
                    "spot_from": float(m.group(1)),
                    "on_demand": float(m.group(2)),
                }
        if feed_states is not None:
            feed_states["nebius"] = make_feed_state(
                "Nebius (`nebius.com/prices`)",
                "ok" if out else "degraded",
                detail=f"{len(out)} GPU tiers parsed" if out else "",
                reason="" if out else "no_matching_tiers",
                retryable=False,
            )
    except Exception as exc:
        print(f"[warn] Nebius pricing unavailable: {exc}", file=sys.stderr)
        if feed_states is not None:
            reason, retryable = classify_fetch_error(exc)
            feed_states["nebius"] = make_feed_state("Nebius (`nebius.com/prices`)", "unavailable", reason=reason, retryable=retryable)
    return out


def _parse_price(raw: str | None) -> float | None:
    if not raw:
        return None
    m = re.search(r"\$([\d,]+(?:\.\d+)?)", raw)
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", ""))
    except ValueError:
        return None


def fetch_coreweave_prices(*, feed_states: dict[str, dict[str, Any]] | None = None) -> dict[str, dict[str, float | None]]:
    """Parse per-GPU On-Demand & Spot pricing from https://www.coreweave.com/pricing."""
    out: dict[str, dict[str, float | None]] = {}
    node_map = {
        "GB300 NVL72": ("GB300 NVL72", 4),
        "GB200 NVL72": ("GB200 NVL72", 4),
        "HGX B300": ("B300", 8),
        "HGX B200": ("B200", 8),
        "HGX H200": ("H200 SXM", 8),
        "HGX H100": ("H100 SXM", 8),
        "A100": ("A100 SXM", 8),
        "L40S": ("L40S", 8),
    }
    try:
        raw_html = http_request("https://www.coreweave.com/pricing", timeout=18).decode("utf-8", errors="ignore")
        txt = " ".join(re.sub(r"<[^>]+>", " ", raw_html).split())
        pat = (
            r"NVIDIA\s+([A-Z0-9\s-]+?)\s+On-Demand Price:\s*(\$[0-9.,]+|Contact sales)\s*/\s*Hour"
            r"(?:\s*Spot Price:\s*(\$[0-9.,]+|Contact sales))?"
        )
        for m in re.finditer(pat, txt):
            name = m.group(1).strip()
            if name not in node_map:
                continue
            gpu_key, gpu_cnt = node_map[name]
            od_node = _parse_price(m.group(2))
            sp_node = _parse_price(m.group(3))
            out[gpu_key] = {
                "on_demand": round(od_node / gpu_cnt, 2) if od_node is not None else None,
                "spot": round(sp_node / gpu_cnt, 2) if sp_node is not None else None,
            }
        if feed_states is not None:
            feed_states["coreweave"] = make_feed_state(
                "CoreWeave (`coreweave.com/pricing`)",
                "ok" if out else "degraded",
                detail=f"{len(out)} GPU tiers parsed" if out else "",
                reason="" if out else "no_matching_tiers",
                retryable=False,
            )
    except Exception as exc:
        print(f"[warn] CoreWeave pricing unavailable: {exc}", file=sys.stderr)
        if feed_states is not None:
            reason, retryable = classify_fetch_error(exc)
            feed_states["coreweave"] = make_feed_state("CoreWeave (`coreweave.com/pricing`)", "unavailable", reason=reason, retryable=retryable)
    return out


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


def fetch_ornn_ocpi(*, feed_states: dict[str, dict[str, Any]] | None = None) -> dict[str, dict[str, Any]]:
    """Fetch Ornn Compute Price Index (OCPI) settled prices & 90d history (zero-key public API)."""
    out: dict[str, dict[str, Any]] = {}
    errors: list[tuple[str, bool]] = []
    try:
        raw = http_request(f"{ORNN_API_BASE}/api/daily-index/all", timeout=15)
        payload = json.loads(raw.decode("utf-8"))
        for row in payload.get("data") or []:
            api_name = str(row.get("gpu_type") or "").strip()
            canon = ORNN_API_TO_CANON.get(api_name)
            val = parse_float(row.get("index_value"))
            if not canon or val is None or val <= 0:
                continue
            settle_date = str(row.get("date") or payload.get("date") or "")[:10]
            bbg = next((b for c, _a, b in ORNN_ALL_GPUS if c == canon), "")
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
        url = f"{ORNN_API_BASE}/api/gpu/{urllib.parse.quote(api_name, safe='')}/index-history"
        raw_h = http_request(url, timeout=15)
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
        for canon, api_name, bbg in ORNN_ALL_GPUS:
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
            core_loaded = sum(1 for c, _a, _b in ORNN_CORE_GPUS if c in out)
            as_of = next((v["date"] for v in out.values() if v.get("date")), "")
            status = "ok" if core_loaded == len(ORNN_CORE_GPUS) and hist_errors == 0 else "degraded"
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
        wc_url = f"{ORNN_API_BASE}/api/otpi/weight-class?startDate={start_iso}&endDate={end_iso}"
        wc_payload = json.loads(http_request(wc_url, timeout=15).decode("utf-8"))
        cls_pts: dict[str, dict[str, float]] = {}
        cls_labs_priced: dict[str, tuple[str, int]] = {}
        allowed_classes = {k for k, _lbl, _cov in ORNN_OTPI_CLASSES}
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
        for cls_key, _lbl, _cov in ORNN_OTPI_CLASSES:
            lp_val = cls_labs_priced[cls_key][1] if cls_key in cls_labs_priced else None
            entry = _summarize_otpi_series(cls_pts.get(cls_key) or {}, labs_priced=lp_val)
            if entry is not None:
                classes[cls_key] = entry
    except Exception as exc:
        print(f"[warn] Ornn OTPI weight-class unavailable: {exc}", file=sys.stderr)
        errors.append(classify_fetch_error(exc))

    try:
        lab_url = f"{ORNN_API_BASE}/api/otpi?startDate={start_iso}&endDate={end_iso}"
        lab_payload = json.loads(http_request(lab_url, timeout=15).decode("utf-8"))
        lab_pts: dict[str, dict[str, float]] = {}
        allowed_labs = {k for k, _lbl, _cov in ORNN_OTPI_LABS}
        for row in lab_payload.get("data") or []:
            lab_key = str(row.get("lab") or "").strip().lower()
            ds = str(row.get("date") or "")[:10]
            val = parse_float(row.get("indexPerMtok"))
            if lab_key not in allowed_labs or not ds or val is None or val <= 0:
                continue
            lab_pts.setdefault(lab_key, {})[ds] = float(val)
        for lab_key, _lbl, _cov in ORNN_OTPI_LABS:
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
            and len(classes) == len(ORNN_OTPI_CLASSES)
            and len(labs) == len(ORNN_OTPI_LABS)
        )
        status = "ok" if all_ok else "degraded"
        detail = f"{len(classes)}/{len(ORNN_OTPI_CLASSES)} classes · {len(labs)}/{len(ORNN_OTPI_LABS)} labs"
        feed_states["ornn_otpi"] = make_feed_state(
            "Ornn OTPI (`api.ornnai.com`)",
            status,
            as_of=as_of,
            detail=detail,
            reason=errors[0][0] if errors else ("" if all_ok else "partial_series"),
            retryable=any(r for _, r in errors),
        )
    return {"date": as_of, "classes": classes, "labs": labs}


def _fmt_csv_val(val: float | None, decimals: int = 2) -> str:
    return f"{val:.{decimals}f}" if val is not None else ""


def update_history_csv(
    history_path: Path,
    date_str: str,
    nebius: dict[str, dict[str, float | None]],
    coreweave: dict[str, dict[str, float | None]],
    gloom_index: dict[str, dict[str, Any]],
    ornn_index: dict[str, dict[str, Any]] | None = None,
    ornn_otpi: dict[str, Any] | None = None,
) -> list[dict[str, str]]:
    """Load existing CSV history, upsert today's row, and save sorted by date."""
    rows_by_date = load_csv_by_date(history_path, columns=HISTORY_COLUMNS)

    ornn = ornn_index or {}
    otpi_classes = (ornn_otpi or {}).get("classes") or {}
    today_row = {
        "date": date_str,
        "nebius_b300": _fmt_csv_val(nebius.get("B300", {}).get("on_demand")),
        "nebius_b200": _fmt_csv_val(nebius.get("B200", {}).get("on_demand")),
        "nebius_h200": _fmt_csv_val(nebius.get("H200 SXM", {}).get("on_demand")),
        "nebius_h100": _fmt_csv_val(nebius.get("H100 SXM", {}).get("on_demand")),
        "coreweave_b300": _fmt_csv_val(coreweave.get("B300", {}).get("on_demand")),
        "coreweave_b200": _fmt_csv_val(coreweave.get("B200", {}).get("on_demand")),
        "coreweave_h200": _fmt_csv_val(coreweave.get("H200 SXM", {}).get("on_demand")),
        "coreweave_h100": _fmt_csv_val(coreweave.get("H100 SXM", {}).get("on_demand")),
        "settle_b300": _fmt_csv_val(gloom_index.get("B300", {}).get("settle_latest")),
        "settle_b200": _fmt_csv_val(gloom_index.get("B200", {}).get("settle_latest")),
        "settle_h200": _fmt_csv_val(gloom_index.get("H200 SXM", {}).get("settle_latest")),
        "settle_h100": _fmt_csv_val(gloom_index.get("H100 SXM", {}).get("settle_latest")),
        "ornn_b300": _fmt_csv_val(ornn.get("B300", {}).get("settle")),
        "ornn_b200": _fmt_csv_val(ornn.get("B200", {}).get("settle")),
        "ornn_h200": _fmt_csv_val(ornn.get("H200 SXM", {}).get("settle")),
        "ornn_h100": _fmt_csv_val(ornn.get("H100 SXM", {}).get("settle")),
        "otpi_closed": _fmt_csv_val(otpi_classes.get("closed", {}).get("latest"), decimals=4),
        "otpi_open": _fmt_csv_val(otpi_classes.get("open", {}).get("latest"), decimals=4),
    }
    rows_by_date[date_str] = today_row
    sorted_rows = [rows_by_date[d] for d in sorted(rows_by_date.keys())]
    return write_csv_rows(history_path, HISTORY_COLUMNS, sorted_rows)


def fetch_gloom_gpu_index(*, feed_states: dict[str, dict[str, Any]] | None = None) -> dict[str, dict[str, Any]]:
    """Fetch public GPU rental price index, monthly history & daily clearing settle from Gloom Data."""
    out: dict[str, dict[str, Any]] = {}
    errors: list[tuple[str, bool]] = []
    for gpu_key, (slug, _col) in GLOOM_GPU_SLUGS.items():
        url = f"https://gloom.sh/gpu-prices/{slug}"
        try:
            raw_html = http_request(url, timeout=20).decode("utf-8", errors="ignore")
            text = extract_visible_text(raw_html)

            monthly: dict[str, float] = {}
            for m in re.finditer(
                r"(202[3-9])\n((?:(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s*\n?\$[\d.]+\n?)+)",
                text,
            ):
                yr = int(m.group(1))
                for mo_str, px_str in re.findall(
                    r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s*\n?\$([\d.]+)",
                    m.group(2),
                ):
                    mo = MONTH_MAP[mo_str]
                    monthly[f"{yr:04d}-{mo:02d}-01"] = float(px_str)

            # Prefer the current month's headline price or latest monthly value
            latest_px: float | None = None
            head_m = re.search(r"\$(\d+\.\d{2})\s*(?:per GPU-hour|/hour|/hr)", text, re.IGNORECASE)
            if head_m:
                latest_px = float(head_m.group(1))
            elif monthly:
                latest_px = monthly[sorted(monthly.keys())[-1]]

            # Parse Daily Clearing Settle table (Table 0: Day | SXM | [PCIe] | Change)
            settle_latest: float | None = None
            settle_chg: str = ""
            settle_day: str = ""
            tables = extract_html_tables(raw_html)
            if tables and len(tables[0]) >= 2:
                hdr = [c.lower() for c in tables[0][0]]
                if "day" in hdr[0] and "sxm" in hdr[1]:
                    r1 = tables[0][1]
                    settle_day = r1[0].strip()
                    settle_latest = _parse_price(r1[1])
                    settle_chg = r1[-1].strip() if len(r1) >= 3 else ""

            out[gpu_key] = {
                "latest": latest_px,
                "monthly": monthly,
                "settle_latest": settle_latest,
                "settle_chg": settle_chg,
                "settle_day": settle_day,
                "url": url,
            }
        except Exception as exc:
            print(f"[warn] Gloom GPU index unavailable for {gpu_key}: {exc}", file=sys.stderr)
            errors.append(classify_fetch_error(exc))
    if feed_states is not None:
        if len(out) == len(GLOOM_GPU_SLUGS):
            feed_states["gloom_index"] = make_feed_state(
                "Gloom Data (`GPU Index & Settle`)",
                "ok",
                detail=f"{len(out)}/{len(GLOOM_GPU_SLUGS)} tiers loaded",
            )
        elif out:
            feed_states["gloom_index"] = make_feed_state(
                "Gloom Data (`GPU Index & Settle`)",
                "degraded",
                detail=f"{len(out)}/{len(GLOOM_GPU_SLUGS)} tiers loaded",
                reason=errors[0][0] if errors else "partial_scrape",
                retryable=any(r for _, r in errors),
            )
        else:
            feed_states["gloom_index"] = make_feed_state(
                "Gloom Data (`GPU Index & Settle`)",
                "unavailable",
                reason=errors[0][0] if errors else "empty_index",
                retryable=any(r for _, r in errors) if errors else True,
            )
    return out


def update_market_index_csv(
    index_path: Path,
    date_str: str,
    gloom_index: dict[str, dict[str, Any]],
) -> list[dict[str, str]]:
    """Backfill monthly public history (2025+) and upsert today's daily market index."""
    rows_by_date = load_csv_by_date(index_path, columns=MARKET_INDEX_COLUMNS, strip_values=True)

    cur_month_prefix = date_str[:7]  # e.g. "2026-12"
    # Backfill monthly points from 2025-01 through the month before current month
    for gpu_key, (_slug, col) in GLOOM_GPU_SLUGS.items():
        monthly = gloom_index.get(gpu_key, {}).get("monthly", {})
        for m_date, px in monthly.items():
            if m_date < "2025-01-01" or m_date[:7] >= cur_month_prefix:
                continue
            rec = rows_by_date.get(
                m_date,
                {c: "" for c in MARKET_INDEX_COLUMNS} | {"date": m_date, "granularity": "monthly"},
            )
            if not rec.get(col):
                rec[col] = f"{px:.2f}"
            rows_by_date[m_date] = rec

    # Upsert today's daily snapshot from latest public index
    has_any_today = any(gloom_index.get(k, {}).get("latest") is not None for k in GLOOM_GPU_SLUGS)
    if has_any_today:
        today_rec = rows_by_date.get(
            date_str,
            {c: "" for c in MARKET_INDEX_COLUMNS} | {"date": date_str, "granularity": "daily"},
        )
        today_rec["granularity"] = "daily"
        for gpu_key, (_slug, col) in GLOOM_GPU_SLUGS.items():
            px = gloom_index.get(gpu_key, {}).get("latest")
            if px is not None:
                today_rec[col] = f"{px:.2f}"
        rows_by_date[date_str] = today_rec

    sorted_rows = [rows_by_date[d] for d in sorted(rows_by_date.keys())]
    return write_csv_rows(index_path, MARKET_INDEX_COLUMNS, sorted_rows)


def _fmt_signed_pct(val: float | None) -> str:
    return f"{val:+.1f}%" if val is not None else "—"


def _delta_color(val: float | None) -> str:
    if val is None:
        return "#94a3b8"
    if val <= -8.0:
        return "#f87171"
    if val < 0.0:
        return "#f59e0b"
    return "#34d399"


def _render_single_panel_svg(
    market_rows: list[dict[str, str]],
    nebius: dict[str, dict[str, float | None]],
    ornn: dict[str, dict[str, Any]],
    svg_path: Path,
    max_points: int = 90,
) -> None:
    """Fallback single-panel SVG (880x390) when Ornn 90D history is unavailable."""
    recent = market_rows[-max_points:]
    dates = [r["date"] for r in recent]
    n = len(dates)

    width, height = 880, 390
    pad_l, pad_r, pad_t, pad_b = 62, 210, 56, 52
    plot_w = width - pad_l - pad_r
    plot_h = height - pad_t - pad_b

    all_vals: list[float] = []
    series_points: list[tuple[str, str, str, str, list[tuple[int, float]]]] = []
    for col, gpu_key, short_lbl, color in MARKET_CHART_SERIES:
        pts: list[tuple[int, float]] = []
        for idx, r in enumerate(recent):
            raw = (r.get(col) or "").strip()
            if raw:
                try:
                    v = float(raw)
                    pts.append((idx, v))
                    all_vals.append(v)
                except ValueError:
                    pass
        nb_px = nebius.get(gpu_key, {}).get("on_demand")
        if nb_px is not None:
            all_vals.append(nb_px)
        ornn_px = ornn.get(gpu_key, {}).get("settle")
        if ornn_px is not None:
            all_vals.append(float(ornn_px))
        if pts:
            series_points.append((col, gpu_key, short_lbl, color, pts))

    y_max = max(all_vals) if all_vals else 11.0
    y_top = max(4.0, float(int(y_max) + 2))
    y_min = 0.0

    def x_pos(i: int) -> float:
        if n <= 1:
            return pad_l + plot_w / 2.0
        return pad_l + (i / (n - 1)) * plot_w

    def y_pos(val: float) -> float:
        return pad_t + plot_h - ((val - y_min) / (y_top - y_min)) * plot_h

    def fmt_date_lbl(iso: str, gran: str) -> str:
        try:
            d = dt.datetime.strptime(iso, "%Y-%m-%d")
            return d.strftime("%b '%y") if gran == "monthly" else d.strftime("%b %d")
        except ValueError:
            return iso[5:] if len(iso) >= 10 else iso

    span_lbl = f"{dates[0][:7]} to {dates[-1]}" if n >= 2 else (dates[0] if dates else "N/A")
    svg: list[str] = [
        f'<text x="{pad_l}" y="28" fill="#f8fafc" font-size="16" font-weight="700">Cloud GPU Rental Market Index Trend ($/GPU-hr)</text>',
        f'<text x="{pad_l}" y="44" fill="#94a3b8" font-size="11">Window: {span_lbl} ({n} pts) · Gloom List Index vs. Ornn OCPI &amp; Nebius</text>',
    ]

    y_steps = 5
    for step in range(y_steps + 1):
        val = y_min + (y_top - y_min) * (step / y_steps)
        yp = y_pos(val)
        dash = "" if step == 0 else ' stroke-dasharray="3,4"'
        svg.append(f'<line x1="{pad_l}" y1="{yp:.1f}" x2="{pad_l + plot_w}" y2="{yp:.1f}" stroke="#1e293b" stroke-width="1"{dash}/>')
        svg.append(f'<text x="{pad_l - 10}" y="{yp + 4:.1f}" fill="#94a3b8" font-size="11" text-anchor="end">${val:.0f}</text>')

    svg.append(f'<line x1="{pad_l}" y1="{pad_t}" x2="{pad_l}" y2="{pad_t + plot_h}" stroke="#334155" stroke-width="1.2"/>')
    svg.append(f'<line x1="{pad_l}" y1="{pad_t + plot_h}" x2="{pad_l + plot_w}" y2="{pad_t + plot_h}" stroke="#334155" stroke-width="1.2"/>')

    if n == 1:
        tick_indices = [0]
    else:
        max_ticks = min(6, n)
        tick_indices = sorted({round(i * (n - 1) / (max_ticks - 1)) for i in range(max_ticks)})
    for idx in tick_indices:
        xp = x_pos(idx)
        d_lbl = fmt_date_lbl(dates[idx], recent[idx].get("granularity", "daily"))
        svg.append(f'<line x1="{xp:.1f}" y1="{pad_t + plot_h}" x2="{xp:.1f}" y2="{pad_t + plot_h + 5}" stroke="#475569" stroke-width="1"/>')
        svg.append(f'<text x="{xp:.1f}" y="{pad_t + plot_h + 20}" fill="#94a3b8" font-size="11" text-anchor="middle">{d_lbl}</text>')

    legend_x = pad_l + plot_w + 18
    legend_y = pad_t + 16
    svg.append(f'<text x="{legend_x}" y="{legend_y - 6}" fill="#94a3b8" font-size="10" font-weight="600">MARKET INDEX · OCPI · NEBIUS</text>')

    for s_idx, (_col, gpu_key, short_lbl, color, pts) in enumerate(series_points):
        if len(pts) >= 2:
            poly = " ".join(f"{x_pos(i):.1f},{y_pos(v):.1f}" for i, v in pts)
            svg.append(f'<polyline fill="none" stroke="{color}" stroke-width="2.5" stroke-linejoin="round" stroke-linecap="round" points="{poly}"/>')

        last_i, last_val = pts[-1]
        svg.append(f'<circle cx="{x_pos(last_i):.1f}" cy="{y_pos(last_val):.1f}" r="4.0" fill="{color}" stroke="#f8fafc" stroke-width="1.2"/>')

        nx = x_pos(n - 1)
        ornn_raw = ornn.get(gpu_key, {}).get("settle")
        ornn_px = float(ornn_raw) if ornn_raw is not None else None
        if ornn_px is not None:
            oy = y_pos(ornn_px)
            svg.append(
                f'<rect x="{nx - 3.8:.1f}" y="{oy - 3.8:.1f}" width="7.6" height="7.6" '
                f'fill="#0f172a" stroke="{color}" stroke-width="1.8"/>'
            )

        nb_px = nebius.get(gpu_key, {}).get("on_demand")
        if nb_px is not None:
            ny = y_pos(nb_px)
            svg.append(
                f'<polygon points="{nx:.1f},{ny - 4.5:.1f} {nx + 4.5:.1f},{ny:.1f} {nx:.1f},{ny + 4.5:.1f} {nx - 4.5:.1f},{ny:.1f}" '
                f'fill="#0f172a" stroke="{color}" stroke-width="1.8"/>'
            )

        ly = legend_y + 20 + s_idx * 48
        svg.append(f'<line x1="{legend_x}" y1="{ly}" x2="{legend_x + 18}" y2="{ly}" stroke="{color}" stroke-width="2.6"/>')
        svg.append(f'<text x="{legend_x + 24}" y="{ly + 4}" fill="#f8fafc" font-size="12" font-weight="700">{short_lbl}</text>')
        svg.append(f'<text x="{width - 16}" y="{ly + 4}" fill="#f8fafc" font-size="12" font-weight="700" text-anchor="end">${last_val:.2f}</text>')
        if ornn_px is not None and nb_px is not None:
            diff_pct = (nb_px / ornn_px - 1.0) * 100.0
            diff_color = "#34d399" if diff_pct <= 0 else "#f59e0b"
            svg.append(
                f'<text x="{legend_x + 24}" y="{ly + 19}" fill="#94a3b8" font-size="9.5">OCPI ${ornn_px:.2f} · NBIS ${nb_px:.2f} '
                f'<tspan fill="{diff_color}">({diff_pct:+.0f}%)</tspan></text>'
            )
        elif ornn_px is not None:
            svg.append(
                f'<text x="{legend_x + 24}" y="{ly + 19}" fill="#94a3b8" font-size="10">OCPI: ${ornn_px:.2f}</text>'
            )
        elif nb_px is not None:
            diff_pct = (nb_px / last_val - 1.0) * 100.0
            diff_color = "#34d399" if diff_pct <= 0 else "#f59e0b"
            svg.append(
                f'<text x="{legend_x + 24}" y="{ly + 19}" fill="#94a3b8" font-size="10">Nebius: ${nb_px:.2f} '
                f'<tspan fill="{diff_color}">({diff_pct:+.1f}%)</tspan></text>'
            )

    svg.append(
        f'<text x="{pad_l + plot_w / 2:.1f}" y="{height - 12}" fill="#64748b" font-size="11" text-anchor="middle">'
        "Lines: Gloom Public GPU Index · Squares: Ornn OCPI today · Diamonds: Nebius OD today</text>"
    )

    doc = render_svg_document(
        width,
        height,
        svg,
        background="#0f172a",
        radius=12,
        stroke="#1e293b",
        extra_attrs='font-family="-apple-system, BlinkMacSystemFont, \'Segoe UI\', Roboto, sans-serif"',
    )
    svg_path.parent.mkdir(parents=True, exist_ok=True)
    svg_path.write_text(doc, encoding="utf-8")


def generate_trend_svg(
    market_rows: list[dict[str, str]],
    nebius: dict[str, dict[str, float | None]],
    svg_path: Path,
    max_points: int = 90,
    ornn_index: dict[str, dict[str, Any]] | None = None,
) -> None:
    """Generate a dual-panel SVG (Ornn OCPI 90D daily + Gloom list index), falling back to single-panel."""
    ornn = ornn_index or {}
    has_ornn_hist = any(
        len(ornn.get(gpu_key, {}).get("history") or []) >= 2
        for _col, gpu_key, _lbl, _color in MARKET_CHART_SERIES
    )
    if not has_ornn_hist:
        _render_single_panel_svg(market_rows, nebius, ornn, svg_path, max_points=max_points)
        return

    width, height = 920, 640
    pad_l, pad_r = 62, 258
    plot_w = width - pad_l - pad_r
    legend_x = pad_l + plot_w + 18

    def _fmt_short_date(iso: str, monthly: bool = False) -> str:
        try:
            d = dt.datetime.strptime(iso, "%Y-%m-%d")
            return d.strftime("%b '%y") if monthly else d.strftime("%b %d")
        except ValueError:
            return iso[5:] if len(iso) >= 10 else iso

    svg: list[str] = []

    # ---- Top Panel: Ornn OCPI 90-Day Daily Transacted Trend ----
    top_y, top_h = 56, 236
    ornn_dates = sorted(
        {
            ts
            for _col, gpu_key, _lbl, _color in MARKET_CHART_SERIES
            for ts, _v in (ornn.get(gpu_key, {}).get("history") or [])
        }
    )[-max_points:]
    ornn_n = len(ornn_dates)
    ornn_date_idx = {d: i for i, d in enumerate(ornn_dates)}

    top_vals: list[float] = []
    top_series: list[tuple[str, str, str, list[tuple[int, float]]]] = []
    for _col, gpu_key, short_lbl, color in MARKET_CHART_SERIES:
        pts: list[tuple[int, float]] = []
        for ts, v in (ornn.get(gpu_key, {}).get("history") or []):
            if ts in ornn_date_idx and v is not None and v > 0:
                fv = float(v)
                pts.append((ornn_date_idx[ts], fv))
                top_vals.append(fv)
        nb_px = nebius.get(gpu_key, {}).get("on_demand")
        if nb_px is not None:
            top_vals.append(float(nb_px))
        if pts:
            top_series.append((gpu_key, short_lbl, color, pts))

    top_ymax = max(top_vals) if top_vals else 12.0
    top_ytop = max(4.0, float(int(top_ymax) + 2))

    def top_x(i: int) -> float:
        return pad_l + plot_w / 2.0 if ornn_n <= 1 else pad_l + (i / (ornn_n - 1)) * plot_w

    def top_y_pos(val: float) -> float:
        return top_y + top_h - (val / top_ytop) * top_h

    ornn_span = f"{ornn_dates[0]} to {ornn_dates[-1]}" if ornn_n >= 2 else (ornn_dates[0] if ornn_dates else "N/A")
    svg.append(f'<text x="{pad_l}" y="26" fill="#f8fafc" font-size="16" font-weight="700">Ornn OCPI 90-Day Transacted GPU Clearing Trend ($/GPU-hr)</text>')
    svg.append(f'<text x="{pad_l}" y="43" fill="#94a3b8" font-size="11">Window: {ornn_span} ({ornn_n}d settled trades) · Diamonds: Nebius OD today</text>')

    for step in range(6):
        val = top_ytop * (step / 5)
        yp = top_y_pos(val)
        dash = "" if step == 0 else ' stroke-dasharray="3,4"'
        svg.append(f'<line x1="{pad_l}" y1="{yp:.1f}" x2="{pad_l + plot_w}" y2="{yp:.1f}" stroke="#1e293b" stroke-width="1"{dash}/>')
        svg.append(f'<text x="{pad_l - 10}" y="{yp + 4:.1f}" fill="#94a3b8" font-size="11" text-anchor="end">${val:.0f}</text>')

    svg.append(f'<line x1="{pad_l}" y1="{top_y}" x2="{pad_l}" y2="{top_y + top_h}" stroke="#334155" stroke-width="1.2"/>')
    svg.append(f'<line x1="{pad_l}" y1="{top_y + top_h}" x2="{pad_l + plot_w}" y2="{top_y + top_h}" stroke="#334155" stroke-width="1.2"/>')

    top_ticks = [0] if ornn_n == 1 else sorted({round(i * (ornn_n - 1) / (min(6, ornn_n) - 1)) for i in range(min(6, ornn_n))})
    for idx in top_ticks:
        xp = top_x(idx)
        svg.append(f'<line x1="{xp:.1f}" y1="{top_y + top_h}" x2="{xp:.1f}" y2="{top_y + top_h + 5}" stroke="#475569" stroke-width="1"/>')
        svg.append(f'<text x="{xp:.1f}" y="{top_y + top_h + 20}" fill="#94a3b8" font-size="11" text-anchor="middle">{_fmt_short_date(ornn_dates[idx])}</text>')

    top_leg_y = top_y + 18
    svg.append(f'<text x="{legend_x}" y="{top_leg_y - 6}" fill="#94a3b8" font-size="10" font-weight="600">ORNN OCPI (1D / 1W / 1M)</text>')
    for s_idx, (gpu_key, short_lbl, color, pts) in enumerate(top_series):
        if len(pts) >= 2:
            poly = " ".join(f"{top_x(i):.1f},{top_y_pos(v):.1f}" for i, v in pts)
            svg.append(f'<polyline fill="none" stroke="{color}" stroke-width="2.4" stroke-linejoin="round" stroke-linecap="round" points="{poly}"/>')
        last_i, last_val = pts[-1]
        svg.append(f'<circle cx="{top_x(last_i):.1f}" cy="{top_y_pos(last_val):.1f}" r="4.0" fill="{color}" stroke="#f8fafc" stroke-width="1.2"/>')

        nb_px = nebius.get(gpu_key, {}).get("on_demand")
        if nb_px is not None:
            nx = top_x(ornn_n - 1)
            ny = top_y_pos(float(nb_px))
            svg.append(
                f'<polygon points="{nx:.1f},{ny - 4.5:.1f} {nx + 4.5:.1f},{ny:.1f} {nx:.1f},{ny + 4.5:.1f} {nx - 4.5:.1f},{ny:.1f}" '
                f'fill="#0f172a" stroke="{color}" stroke-width="1.8"/>'
            )

        od = ornn.get(gpu_key) or {}
        d1_s = _fmt_signed_pct(od.get("chg_1d"))
        d7_s = _fmt_signed_pct(od.get("chg_7d"))
        d30_v = od.get("chg_30d")
        d30_s = _fmt_signed_pct(d30_v)
        d30_col = _delta_color(d30_v)

        ly = top_leg_y + 20 + s_idx * 50
        svg.append(f'<line x1="{legend_x}" y1="{ly}" x2="{legend_x + 18}" y2="{ly}" stroke="{color}" stroke-width="2.6"/>')
        svg.append(f'<text x="{legend_x + 24}" y="{ly + 4}" fill="#f8fafc" font-size="12" font-weight="700">{short_lbl}</text>')
        svg.append(f'<text x="{width - 16}" y="{ly + 4}" fill="#f8fafc" font-size="12" font-weight="700" text-anchor="end">${last_val:.2f}</text>')
        svg.append(
            f'<text x="{legend_x + 24}" y="{ly + 19}" fill="#94a3b8" font-size="9.5">1D {d1_s} · 1W {d7_s} · 1M '
            f'<tspan fill="{d30_col}" font-weight="600">{d30_s}</tspan></text>'
        )

    # Panel divider
    svg.append('<line x1="20" y1="330" x2="900" y2="330" stroke="#1e293b" stroke-width="1"/>')

    # ---- Bottom Panel: Gloom Long-Horizon Posted List Index ----
    bot_y, bot_h = 382, 204
    recent = market_rows[-max_points:]
    m_dates = [r["date"] for r in recent]
    m_n = len(m_dates)

    bot_vals: list[float] = []
    bot_series: list[tuple[str, str, str, list[tuple[int, float]]]] = []
    for col, gpu_key, short_lbl, color in MARKET_CHART_SERIES:
        pts = []
        for idx, r in enumerate(recent):
            raw = (r.get(col) or "").strip()
            if raw:
                try:
                    v = float(raw)
                    pts.append((idx, v))
                    bot_vals.append(v)
                except ValueError:
                    pass
        nb_px = nebius.get(gpu_key, {}).get("on_demand")
        if nb_px is not None:
            bot_vals.append(float(nb_px))
        ornn_px = ornn.get(gpu_key, {}).get("settle")
        if ornn_px is not None:
            bot_vals.append(float(ornn_px))
        if pts:
            bot_series.append((gpu_key, short_lbl, color, pts))

    bot_ymax = max(bot_vals) if bot_vals else 11.0
    bot_ytop = max(4.0, float(int(bot_ymax) + 2))

    def bot_x(i: int) -> float:
        return pad_l + plot_w / 2.0 if m_n <= 1 else pad_l + (i / (m_n - 1)) * plot_w

    def bot_y_pos(val: float) -> float:
        return bot_y + bot_h - (val / bot_ytop) * bot_h

    m_span = f"{m_dates[0][:7]} to {m_dates[-1]}" if m_n >= 2 else (m_dates[0] if m_dates else "N/A")
    svg.append(f'<text x="{pad_l}" y="356" fill="#f8fafc" font-size="14" font-weight="700">Gloom Multi-Cloud Posted List Index (Long-Horizon Backdrop)</text>')
    svg.append(f'<text x="{pad_l}" y="372" fill="#94a3b8" font-size="11">Window: {m_span} ({m_n} pts) · Gloom List Index vs. Ornn OCPI &amp; Nebius</text>')

    for step in range(5):
        val = bot_ytop * (step / 4)
        yp = bot_y_pos(val)
        dash = "" if step == 0 else ' stroke-dasharray="3,4"'
        svg.append(f'<line x1="{pad_l}" y1="{yp:.1f}" x2="{pad_l + plot_w}" y2="{yp:.1f}" stroke="#1e293b" stroke-width="1"{dash}/>')
        svg.append(f'<text x="{pad_l - 10}" y="{yp + 4:.1f}" fill="#94a3b8" font-size="11" text-anchor="end">${val:.0f}</text>')

    svg.append(f'<line x1="{pad_l}" y1="{bot_y}" x2="{pad_l}" y2="{bot_y + bot_h}" stroke="#334155" stroke-width="1.2"/>')
    svg.append(f'<line x1="{pad_l}" y1="{bot_y + bot_h}" x2="{pad_l + plot_w}" y2="{bot_y + bot_h}" stroke="#334155" stroke-width="1.2"/>')

    if m_n > 0:
        bot_ticks = [0] if m_n == 1 else sorted({round(i * (m_n - 1) / (min(6, m_n) - 1)) for i in range(min(6, m_n))})
        for idx in bot_ticks:
            xp = bot_x(idx)
            d_lbl = _fmt_short_date(m_dates[idx], recent[idx].get("granularity", "daily") == "monthly")
            svg.append(f'<line x1="{xp:.1f}" y1="{bot_y + bot_h}" x2="{xp:.1f}" y2="{bot_y + bot_h + 5}" stroke="#475569" stroke-width="1"/>')
            svg.append(f'<text x="{xp:.1f}" y="{bot_y + bot_h + 20}" fill="#94a3b8" font-size="11" text-anchor="middle">{d_lbl}</text>')

    bot_leg_y = bot_y + 18
    svg.append(f'<text x="{legend_x}" y="{bot_leg_y - 6}" fill="#94a3b8" font-size="10" font-weight="600">MARKET INDEX · OCPI · NEBIUS</text>')
    for s_idx, (gpu_key, short_lbl, color, pts) in enumerate(bot_series):
        if len(pts) >= 2:
            poly = " ".join(f"{bot_x(i):.1f},{bot_y_pos(v):.1f}" for i, v in pts)
            svg.append(f'<polyline fill="none" stroke="{color}" stroke-width="2.2" stroke-linejoin="round" stroke-linecap="round" points="{poly}"/>')
        last_i, last_val = pts[-1]
        svg.append(f'<circle cx="{bot_x(last_i):.1f}" cy="{bot_y_pos(last_val):.1f}" r="3.8" fill="{color}" stroke="#f8fafc" stroke-width="1.2"/>')

        nx = bot_x(m_n - 1)
        ornn_raw = ornn.get(gpu_key, {}).get("settle")
        ornn_px = float(ornn_raw) if ornn_raw is not None else None
        if ornn_px is not None:
            oy = bot_y_pos(ornn_px)
            svg.append(f'<rect x="{nx - 3.6:.1f}" y="{oy - 3.6:.1f}" width="7.2" height="7.2" fill="#0f172a" stroke="{color}" stroke-width="1.8"/>')
        nb_px = nebius.get(gpu_key, {}).get("on_demand")
        if nb_px is not None:
            ny = bot_y_pos(float(nb_px))
            svg.append(
                f'<polygon points="{nx:.1f},{ny - 4.2:.1f} {nx + 4.2:.1f},{ny:.1f} {nx:.1f},{ny + 4.2:.1f} {nx - 4.2:.1f},{ny:.1f}" '
                f'fill="#0f172a" stroke="{color}" stroke-width="1.8"/>'
            )

        ly = bot_leg_y + 20 + s_idx * 44
        svg.append(f'<line x1="{legend_x}" y1="{ly}" x2="{legend_x + 18}" y2="{ly}" stroke="{color}" stroke-width="2.4"/>')
        svg.append(f'<text x="{legend_x + 24}" y="{ly + 4}" fill="#f8fafc" font-size="12" font-weight="700">{short_lbl}</text>')
        svg.append(f'<text x="{width - 16}" y="{ly + 4}" fill="#f8fafc" font-size="12" font-weight="700" text-anchor="end">${last_val:.2f}</text>')
        if ornn_px is not None and nb_px is not None:
            diff_pct = (float(nb_px) / ornn_px - 1.0) * 100.0
            diff_color = "#34d399" if diff_pct <= 0 else "#f59e0b"
            svg.append(
                f'<text x="{legend_x + 24}" y="{ly + 19}" fill="#94a3b8" font-size="9.5">OCPI ${ornn_px:.2f} · NBIS ${float(nb_px):.2f} '
                f'<tspan fill="{diff_color}">({diff_pct:+.0f}%)</tspan></text>'
            )
        elif ornn_px is not None:
            svg.append(f'<text x="{legend_x + 24}" y="{ly + 19}" fill="#94a3b8" font-size="9.5">OCPI: ${ornn_px:.2f}</text>')
        elif nb_px is not None:
            diff_pct = (float(nb_px) / last_val - 1.0) * 100.0
            diff_color = "#34d399" if diff_pct <= 0 else "#f59e0b"
            svg.append(
                f'<text x="{legend_x + 24}" y="{ly + 19}" fill="#94a3b8" font-size="9.5">Nebius: ${float(nb_px):.2f} '
                f'<tspan fill="{diff_color}">({diff_pct:+.1f}%)</tspan></text>'
            )

    svg.append(
        f'<text x="{pad_l + plot_w / 2:.1f}" y="{height - 12}" fill="#64748b" font-size="11" text-anchor="middle">'
        "Top: Ornn OCPI daily transacted settles · Bottom: Gloom list index · Squares: OCPI · Diamonds: Nebius OD</text>"
    )

    doc = render_svg_document(
        width,
        height,
        svg,
        background="#0f172a",
        radius=12,
        stroke="#1e293b",
        extra_attrs='font-family="-apple-system, BlinkMacSystemFont, \'Segoe UI\', Roboto, sans-serif"',
    )
    svg_path.parent.mkdir(parents=True, exist_ok=True)
    svg_path.write_text(doc, encoding="utf-8")


OTPI_CLOSED_CHART_SERIES: tuple[tuple[str, str, str, str], ...] = (
    ("classes", "closed", "Closed Comp", "#a78bfa"),
    ("labs", "anthropic", "Anthropic", "#fb923c"),
    ("labs", "google", "Google", "#38bdf8"),
    ("labs", "openai", "OpenAI", "#34d399"),
)

OTPI_OPEN_CHART_SERIES: tuple[tuple[str, str, str, str], ...] = (
    ("classes", "open", "Open Comp", "#22d3ee"),
    ("labs", "deepseek", "DeepSeek", "#f472b6"),
)

_OTPI_MOAT_COLOR = "#fbbf24"


def _rolling_median_series(
    pts: list[tuple[str, float]],
    window: int = 5,
) -> list[tuple[str, float]]:
    """Compute trailing window-day median series for daily (iso_date, value) pairs."""
    if not pts:
        return []
    ordered = sorted(pts, key=lambda x: x[0])
    out: list[tuple[str, float]] = []
    for i, (ds, _v) in enumerate(ordered):
        vals = [v for _, v in ordered[max(0, i - window + 1) : i + 1] if v is not None and v > 0]
        if vals:
            out.append((ds, float(statistics.median(vals))))
    return out


def _nice_axis_top(raw_max: float, steps: int = 4) -> float:
    """Choose a clean rounded upper axis bound for fractional $/Mtok or ratio series."""
    if raw_max <= 0:
        return 1.0
    padded = raw_max * 1.12
    for inc in (0.01, 0.02, 0.025, 0.05, 0.1, 0.2, 0.25, 0.5, 1.0, 2.0, 5.0, 10.0, 20.0):
        step_raw = padded / steps
        if step_raw <= inc:
            return round(inc * steps, 4)
    return float(int(padded) + 4)


def _fmt_otpi_axis_dollar(val: float) -> str:
    if val >= 1.0 or val == 0.0:
        return f"${val:.2f}"
    if val < 0.05:
        return f"${val:.3f}"
    return f"${val:.2f}"


def generate_otpi_trend_svg(
    ornn_otpi: dict[str, Any] | None,
    svg_path: Path,
    max_points: int = 90,
) -> bool:
    """Generate a dual-panel dark-theme SVG for Ornn OTPI (Closed Frontier top; Open-Weight + Moat bottom).

    Returns True when written, or False (without touching svg_path) if fewer than 2 points exist.
    """
    otpi = ornn_otpi or {}
    groups: dict[str, dict[str, Any]] = {
        "classes": otpi.get("classes") or {},
        "labs": otpi.get("labs") or {},
    }

    def _get_med_history(group: str, key: str) -> list[tuple[str, float]]:
        entry = groups.get(group, {}).get(key) or {}
        raw_hist = [
            (str(ts)[:10], float(v))
            for ts, v in (entry.get("history") or [])
            if ts and v is not None and float(v) > 0
        ]
        if not raw_hist:
            return []
        return _rolling_median_series(raw_hist, window=5)

    all_dates_set: set[str] = set()
    closed_med_map: dict[str, list[tuple[str, float]]] = {}
    open_med_map: dict[str, list[tuple[str, float]]] = {}
    for grp, key, _lbl, _col in OTPI_CLOSED_CHART_SERIES:
        med = _get_med_history(grp, key)
        if med:
            closed_med_map[key] = med
            all_dates_set.update(d for d, _v in med)
    for grp, key, _lbl, _col in OTPI_OPEN_CHART_SERIES:
        med = _get_med_history(grp, key)
        if med:
            open_med_map[key] = med
            all_dates_set.update(d for d, _v in med)

    dates = sorted(all_dates_set)[-max_points:]
    if len(dates) < 2:
        return False

    n = len(dates)
    date_idx = {d: i for i, d in enumerate(dates)}

    width, height = 920, 560
    pad_l, pad_r = 62, 258
    plot_w = width - pad_l - pad_r
    legend_x = pad_l + plot_w + 18

    def _fmt_short_date(iso: str) -> str:
        try:
            return dt.datetime.strptime(iso, "%Y-%m-%d").strftime("%b %d")
        except ValueError:
            return iso[5:] if len(iso) >= 10 else iso

    def x_pos(i: int) -> float:
        return pad_l + plot_w / 2.0 if n <= 1 else pad_l + (i / (n - 1)) * plot_w

    span_str = f"{dates[0]} to {dates[-1]} ({n}d)"
    ticks = [0] if n == 1 else sorted({round(i * (n - 1) / (min(6, n) - 1)) for i in range(min(6, n))})
    svg: list[str] = []

    # ---- Top Panel: Closed Frontier Output Pricing ($/Mtok, 5D Med) ----
    top_y, top_h = 56, 214
    top_vals: list[float] = []
    top_series: list[tuple[str, str, str, str, list[tuple[int, float]]]] = []
    for grp, key, short_lbl, color in OTPI_CLOSED_CHART_SERIES:
        pts = [(date_idx[d], v) for d, v in closed_med_map.get(key, []) if d in date_idx]
        if pts:
            top_vals.extend(v for _, v in pts)
            top_series.append((grp, key, short_lbl, color, pts))

    top_ytop = _nice_axis_top(max(top_vals) if top_vals else 1.0, steps=4)

    def top_y_pos(val: float) -> float:
        return top_y + top_h - (val / top_ytop) * top_h

    svg.append(
        f'<text x="{pad_l}" y="26" fill="#f8fafc" font-size="16" font-weight="700">'
        "Ornn OTPI 90-Day Closed Frontier Output Pricing ($/Mtok · 5D Med)</text>"
    )
    svg.append(
        f'<text x="{pad_l}" y="43" fill="#94a3b8" font-size="11">'
        f"Window: {span_str} · 5-day trailing median smooths OpenRouter model-mix noise</text>"
    )

    for step in range(5):
        val = top_ytop * (step / 4)
        yp = top_y_pos(val)
        dash = "" if step == 0 else ' stroke-dasharray="3,4"'
        svg.append(f'<line x1="{pad_l}" y1="{yp:.1f}" x2="{pad_l + plot_w}" y2="{yp:.1f}" stroke="#1e293b" stroke-width="1"{dash}/>')
        svg.append(f'<text x="{pad_l - 10}" y="{yp + 4:.1f}" fill="#94a3b8" font-size="11" text-anchor="end">{_fmt_otpi_axis_dollar(val)}</text>')

    svg.append(f'<line x1="{pad_l}" y1="{top_y}" x2="{pad_l}" y2="{top_y + top_h}" stroke="#334155" stroke-width="1.2"/>')
    svg.append(f'<line x1="{pad_l}" y1="{top_y + top_h}" x2="{pad_l + plot_w}" y2="{top_y + top_h}" stroke="#334155" stroke-width="1.2"/>')

    for idx in ticks:
        xp = x_pos(idx)
        svg.append(f'<line x1="{xp:.1f}" y1="{top_y + top_h}" x2="{xp:.1f}" y2="{top_y + top_h + 5}" stroke="#475569" stroke-width="1"/>')
        svg.append(f'<text x="{xp:.1f}" y="{top_y + top_h + 20}" fill="#94a3b8" font-size="11" text-anchor="middle">{_fmt_short_date(dates[idx])}</text>')

    top_leg_y = top_y + 18
    svg.append(f'<text x="{legend_x}" y="{top_leg_y - 6}" fill="#94a3b8" font-size="10" font-weight="600">CLOSED FRONTIER (5D MED · Δ)</text>')
    for s_idx, (grp, key, short_lbl, color, pts) in enumerate(top_series):
        if len(pts) >= 2:
            poly = " ".join(f"{x_pos(i):.1f},{top_y_pos(v):.1f}" for i, v in pts)
            svg.append(f'<polyline fill="none" stroke="{color}" stroke-width="2.3" stroke-linejoin="round" stroke-linecap="round" points="{poly}"/>')
        last_i, last_val = pts[-1]
        svg.append(f'<circle cx="{x_pos(last_i):.1f}" cy="{top_y_pos(last_val):.1f}" r="3.8" fill="{color}" stroke="#f8fafc" stroke-width="1.2"/>')

        entry = groups.get(grp, {}).get(key) or {}
        d7_s = _fmt_signed_pct(entry.get("chg_7d"))
        d30_v = entry.get("chg_30d")
        d30_s = _fmt_signed_pct(d30_v)
        d90_s = _fmt_signed_pct(entry.get("chg_90d"))
        d30_col = _delta_color(d30_v)

        ly = top_leg_y + 20 + s_idx * 46
        svg.append(f'<line x1="{legend_x}" y1="{ly}" x2="{legend_x + 18}" y2="{ly}" stroke="{color}" stroke-width="2.6"/>')
        svg.append(f'<text x="{legend_x + 24}" y="{ly + 4}" fill="#f8fafc" font-size="12" font-weight="700">{short_lbl}</text>')
        svg.append(f'<text x="{width - 16}" y="{ly + 4}" fill="#f8fafc" font-size="12" font-weight="700" text-anchor="end">${last_val:.4f}</text>')
        svg.append(
            f'<text x="{legend_x + 24}" y="{ly + 19}" fill="#94a3b8" font-size="9.5">1W {d7_s} · 1M '
            f'<tspan fill="{d30_col}" font-weight="600">{d30_s}</tspan> · 3M {d90_s}</text>'
        )

    # Panel divider
    svg.append('<line x1="20" y1="310" x2="900" y2="310" stroke="#1e293b" stroke-width="1"/>')

    # ---- Bottom Panel: Open-Weight Deflation ($/Mtok, Left) vs. Closed/Open Moat (x, Right) ----
    bot_y, bot_h = 356, 158
    bot_vals: list[float] = []
    bot_series: list[tuple[str, str, str, str, list[tuple[int, float]]]] = []
    for grp, key, short_lbl, color in OTPI_OPEN_CHART_SERIES:
        pts = [(date_idx[d], v) for d, v in open_med_map.get(key, []) if d in date_idx]
        if pts:
            bot_vals.extend(v for _, v in pts)
            bot_series.append((grp, key, short_lbl, color, pts))

    closed_by_d = dict(closed_med_map.get("closed", []))
    open_by_d = dict(open_med_map.get("open", []))
    moat_pts: list[tuple[int, float]] = []
    for d in dates:
        cv = closed_by_d.get(d)
        ov = open_by_d.get(d)
        if cv is not None and ov is not None and ov > 0:
            moat_pts.append((date_idx[d], cv / ov))

    bot_ytop = _nice_axis_top(max(bot_vals) if bot_vals else 0.12, steps=4)
    moat_ytop = _nice_axis_top(max((v for _, v in moat_pts), default=20.0), steps=4)

    def bot_y_pos(val: float) -> float:
        return bot_y + bot_h - (val / bot_ytop) * bot_h

    def moat_y_pos(val: float) -> float:
        return bot_y + bot_h - (val / moat_ytop) * bot_h

    svg.append(
        f'<text x="{pad_l}" y="334" fill="#f8fafc" font-size="14" font-weight="700">'
        "Open-Weight Output Deflation ($/Mtok) vs. Closed/Open Frontier Moat (×)</text>"
    )
    svg.append(
        f'<text x="{pad_l}" y="349" fill="#94a3b8" font-size="11">'
        "Left axis: Open-weight 5D Med ($/Mtok) · Right axis (dashed): Closed/Open price multiple (×)</text>"
    )

    for step in range(5):
        l_val = bot_ytop * (step / 4)
        yp = bot_y_pos(l_val)
        dash = "" if step == 0 else ' stroke-dasharray="3,4"'
        svg.append(f'<line x1="{pad_l}" y1="{yp:.1f}" x2="{pad_l + plot_w}" y2="{yp:.1f}" stroke="#1e293b" stroke-width="1"{dash}/>')
        svg.append(f'<text x="{pad_l - 10}" y="{yp + 4:.1f}" fill="#94a3b8" font-size="11" text-anchor="end">{_fmt_otpi_axis_dollar(l_val)}</text>')
        if moat_pts:
            r_val = moat_ytop * (step / 4)
            svg.append(f'<text x="{pad_l + plot_w + 8}" y="{yp + 4:.1f}" fill="{_OTPI_MOAT_COLOR}" font-size="10.5" text-anchor="start">{r_val:.0f}×</text>')

    svg.append(f'<line x1="{pad_l}" y1="{bot_y}" x2="{pad_l}" y2="{bot_y + bot_h}" stroke="#334155" stroke-width="1.2"/>')
    svg.append(f'<line x1="{pad_l}" y1="{bot_y + bot_h}" x2="{pad_l + plot_w}" y2="{bot_y + bot_h}" stroke="#334155" stroke-width="1.2"/>')
    if moat_pts:
        svg.append(f'<line x1="{pad_l + plot_w}" y1="{bot_y}" x2="{pad_l + plot_w}" y2="{bot_y + bot_h}" stroke="#334155" stroke-width="1"/>')

    for idx in ticks:
        xp = x_pos(idx)
        svg.append(f'<line x1="{xp:.1f}" y1="{bot_y + bot_h}" x2="{xp:.1f}" y2="{bot_y + bot_h + 5}" stroke="#475569" stroke-width="1"/>')
        svg.append(f'<text x="{xp:.1f}" y="{bot_y + bot_h + 20}" fill="#94a3b8" font-size="11" text-anchor="middle">{_fmt_short_date(dates[idx])}</text>')

    # Shift legend right of the right-axis tick labels
    bot_leg_x = legend_x + 22
    bot_leg_y = bot_y + 18
    svg.append(f'<text x="{bot_leg_x}" y="{bot_leg_y - 6}" fill="#94a3b8" font-size="10" font-weight="600">OPEN-WEIGHT &amp; MOAT</text>')

    for s_idx, (grp, key, short_lbl, color, pts) in enumerate(bot_series):
        if len(pts) >= 2:
            poly = " ".join(f"{x_pos(i):.1f},{bot_y_pos(v):.1f}" for i, v in pts)
            svg.append(f'<polyline fill="none" stroke="{color}" stroke-width="2.3" stroke-linejoin="round" stroke-linecap="round" points="{poly}"/>')
        last_i, last_val = pts[-1]
        svg.append(f'<circle cx="{x_pos(last_i):.1f}" cy="{bot_y_pos(last_val):.1f}" r="3.8" fill="{color}" stroke="#f8fafc" stroke-width="1.2"/>')

        entry = groups.get(grp, {}).get(key) or {}
        d30_v = entry.get("chg_30d")
        d30_s = _fmt_signed_pct(d30_v)
        d90_s = _fmt_signed_pct(entry.get("chg_90d"))
        d30_col = _delta_color(d30_v)

        ly = bot_leg_y + 20 + s_idx * 44
        svg.append(f'<line x1="{bot_leg_x}" y1="{ly}" x2="{bot_leg_x + 18}" y2="{ly}" stroke="{color}" stroke-width="2.6"/>')
        svg.append(f'<text x="{bot_leg_x + 24}" y="{ly + 4}" fill="#f8fafc" font-size="12" font-weight="700">{short_lbl}</text>')
        svg.append(f'<text x="{width - 16}" y="{ly + 4}" fill="#f8fafc" font-size="12" font-weight="700" text-anchor="end">${last_val:.4f}</text>')
        svg.append(
            f'<text x="{bot_leg_x + 24}" y="{ly + 19}" fill="#94a3b8" font-size="9.5">1M '
            f'<tspan fill="{d30_col}" font-weight="600">{d30_s}</tspan> · 3M {d90_s}</text>'
        )

    if moat_pts:
        if len(moat_pts) >= 2:
            poly = " ".join(f"{x_pos(i):.1f},{moat_y_pos(v):.1f}" for i, v in moat_pts)
            svg.append(
                f'<polyline fill="none" stroke="{_OTPI_MOAT_COLOR}" stroke-width="2.1" '
                f'stroke-dasharray="5,3" stroke-linejoin="round" stroke-linecap="round" points="{poly}"/>'
            )
        last_mi, last_mv = moat_pts[-1]
        svg.append(f'<circle cx="{x_pos(last_mi):.1f}" cy="{moat_y_pos(last_mv):.1f}" r="3.6" fill="{_OTPI_MOAT_COLOR}" stroke="#f8fafc" stroke-width="1.2"/>')
        first_mv = moat_pts[0][1]
        ly = bot_leg_y + 20 + len(bot_series) * 44
        svg.append(f'<line x1="{bot_leg_x}" y1="{ly}" x2="{bot_leg_x + 18}" y2="{ly}" stroke="{_OTPI_MOAT_COLOR}" stroke-width="2.2" stroke-dasharray="4,2"/>')
        svg.append(f'<text x="{bot_leg_x + 24}" y="{ly + 4}" fill="#f8fafc" font-size="12" font-weight="700">C/O Moat</text>')
        svg.append(f'<text x="{width - 16}" y="{ly + 4}" fill="{_OTPI_MOAT_COLOR}" font-size="12" font-weight="700" text-anchor="end">{last_mv:.1f}×</text>')
        svg.append(f'<text x="{bot_leg_x + 24}" y="{ly + 19}" fill="#94a3b8" font-size="9.5">Start: {first_mv:.1f}× ({_fmt_short_date(dates[moat_pts[0][0]])})</text>')

    svg.append(
        f'<text x="{width / 2:.1f}" y="{height - 10}" fill="#64748b" font-size="10.5" text-anchor="middle">'
        "Source: Ornn OTPI (api.ornnai.com, 5D trailing median of OpenRouter output pricing) · Solid: $/Mtok (left) · Dashed: Closed/Open Moat × (right)</text>"
    )

    doc = render_svg_document(
        width,
        height,
        svg,
        background="#0f172a",
        radius=12,
        stroke="#1e293b",
        extra_attrs='font-family="-apple-system, BlinkMacSystemFont, \'Segoe UI\', Roboto, sans-serif"',
    )
    svg_path.parent.mkdir(parents=True, exist_ok=True)
    svg_path.write_text(doc, encoding="utf-8")
    return True


COVERAGE_BOUNDARY = [
    "- **Multi-Year Reserved / Take-or-Pay Cluster Pricing (Invisible):** Ornn OCPI transacted neocloud settles (daily settle; free tier capped at 90D history), Gloom multi-cloud list/settle proxies, and Nebius/CoreWeave public rate cards do not observe hyperscaler or frontier-lab 3–5 year bare-metal cluster deals (10k+ GPUs) traded at negotiated discounts.",
    "- **Real Fleet Utilization, Queue Depth & Sell-Through (Invisible):** List prices can stay sticky even while actual cluster utilization softens (or firm only on thin spot inventory); true utilization, idle GPU hours, and GPU-hour gross margins only surface quarterly in earnings or channel checks.",
    "- **All-In Networking, Storage & Egress Bundling (Excluded):** Per-GPU-hour headline rates exclude InfiniBand/RoCE fabric, NVMe storage, egress fees, and managed Slurm/Kubernetes attach that drive realized neocloud ARPU.",
    "- **Financing Cost & Depreciation Spreads (Not Modeled):** Spot and transacted rental rates alone do not show neocloud ROIC without pairing against GPU-backed SPV debt coupons, power/PUE costs, and depreciation schedules (cross-check `ai-credit` for funding stress).",
    "- **Inference Token Mix, Volume & Direct Enterprise Spend (Ornn OTPI Blind Spots):** Ornn OTPI reflects OpenRouter paid API router activity (free tier: trailing 90D window, 4 frontier labs + 11-lab Closed/Open composites); it is **not mix-purged** (single-day swings reflect flagship vs. mini/flash routing or output/input share shifts rather than list-price cuts — monitor 5D-median trends), omits token volume and request intensity (paid `OTVI`/`WCI`), and does not observe direct enterprise AWS Bedrock / Azure / Vertex committed contracts or consumer subscriptions.",
]


def _build_gloom_index_rows(
    gloom_index: dict[str, dict[str, Any]],
    nebius: dict[str, dict[str, float | None]],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if not gloom_index:
        return rows
    for gpu_key in ["B300", "B200", "H200 SXM", "H100 SXM"]:
        gd = gloom_index.get(gpu_key, {})
        latest = gd.get("latest")
        monthly = gd.get("monthly", {})
        if latest is None:
            continue
        if "2025-12-01" in monthly:
            base_px = monthly["2025-12-01"]
            base_lbl = f"${base_px:.2f} (Dec '25)"
        elif monthly:
            first_k = sorted(monthly.keys())[0]
            base_px = monthly[first_k]
            mo_lbl = dt.datetime.strptime(first_k, "%Y-%m-%d").strftime("%b '%y")
            base_lbl = f"${base_px:.2f} ({mo_lbl})"
        else:
            base_px = None
            base_lbl = "—"
        chg_str = f"**{(latest / base_px - 1.0) * 100.0:+.1f}%**" if base_px else "—"

        settle = gd.get("settle_latest")
        settle_chg = gd.get("settle_chg", "")
        if settle is not None:
            settle_str = f"**${settle:.2f}** ({settle_chg})" if settle_chg else f"**${settle:.2f}**"
            spread_str = f"{(settle / latest - 1.0) * 100.0:+.1f}%"
        else:
            settle_str = "—"
            spread_str = "—"

        nb_od = nebius.get(gpu_key, {}).get("on_demand")
        vs_mkt = f"**{(nb_od / latest - 1.0) * 100.0:+.1f}%**" if nb_od else "—"
        rows.append(
            {
                "gpu": gpu_key,
                "base_lbl": base_lbl,
                "latest": latest,
                "chg_str": chg_str,
                "settle_str": settle_str,
                "spread_str": spread_str,
                "vs_mkt": vs_mkt,
            }
        )
    return rows


def _build_provider_rows(
    nebius: dict[str, dict[str, float | None]],
    coreweave: dict[str, dict[str, float | None]],
) -> list[dict[str, str]]:
    provider_rows: list[dict[str, str]] = []
    for gpu in ["B300", "B200", "H200 SXM", "H100 SXM", "A100 SXM", "L40S"]:
        nb = nebius.get(gpu, {})
        cw = coreweave.get(gpu, {})
        if not nb and not cw:
            continue
        nb_px = nb.get("on_demand")
        cw_od = cw.get("on_demand")
        nb_od = f"**${nb_px:.2f}**" if nb_px is not None else "—"
        if cw_od is not None:
            cw_str = f"${cw_od:.2f}" + (f" (${cw['spot']:.2f})" if cw.get("spot") is not None else "")
        elif cw.get("spot") is not None:
            cw_str = f"— (${cw['spot']:.2f} spot)"
        else:
            cw_str = "—"
        nb_vs_cw = f"**{(nb_px / cw_od - 1.0) * 100.0:+.1f}%**" if (nb_px is not None and cw_od) else "—"
        provider_rows.append(
            {
                "gpu": gpu,
                "nb_od": nb_od,
                "cw_str": cw_str,
                "nb_vs_cw": nb_vs_cw,
            }
        )
    return provider_rows


def _build_reserved_lines(coreweave: dict[str, dict[str, float | None]]) -> list[str]:
    gb200 = coreweave.get("GB200 NVL72", {})
    gb300 = coreweave.get("GB300 NVL72", {})
    res_lines: list[str] = []
    if gb200:
        od_s = f"**${gb200['on_demand']:.2f}/GPU-hr** OD" if gb200.get("on_demand") else "Contact sales OD"
        sp_s = f"**${gb200['spot']:.2f}/GPU-hr** Spot" if gb200.get("spot") else ""
        res_lines.append(f"- **CoreWeave `GB200 NVL72` (per GPU):** {od_s}" + (f" · {sp_s}" if sp_s else ""))
    if gb300 and gb300.get("spot"):
        res_lines.append(f"- **CoreWeave `GB300 NVL72` (per GPU):** Contact sales OD · **${gb300['spot']:.2f}/GPU-hr** Spot")
    return res_lines


def _build_ornn_rows(
    ornn_index: dict[str, dict[str, Any]],
    gloom_index: dict[str, dict[str, Any]],
    nebius: dict[str, dict[str, float | None]],
) -> tuple[list[dict[str, str]], str]:
    rows: list[dict[str, str]] = []
    if not ornn_index:
        return rows, ""
    as_of = next((str(v.get("date") or "") for v in ornn_index.values() if v.get("date")), "")
    for canon, _api_name, bbg in ORNN_ALL_GPUS:
        od = ornn_index.get(canon)
        if not od or od.get("settle") is None:
            continue
        settle = float(od["settle"])
        g_settle = gloom_index.get(canon, {}).get("settle_latest")
        nb_od = nebius.get(canon, {}).get("on_demand")
        vs_gloom = f"{(settle / g_settle - 1.0) * 100.0:+.1f}%" if g_settle else "—"
        vs_nb = f"**{(nb_od / settle - 1.0) * 100.0:+.1f}%**" if nb_od else "—"
        chg_30d = od.get("chg_30d")
        chg_30d_s = f"**{chg_30d:+.1f}%**" if chg_30d is not None else "—"
        # Include `/hr` inside `**...**` so web/server.js extractSummaryMetrics skips Ornn and matches Nebius.
        rows.append(
            {
                "gpu": canon,
                "settle": f"**${settle:.2f}/hr**",
                "chg_1d": _fmt_signed_pct(od.get("chg_1d")),
                "chg_7d": _fmt_signed_pct(od.get("chg_7d")),
                "chg_30d": chg_30d_s,
                "chg_90d": _fmt_signed_pct(od.get("chg_90d")),
                "vs_gloom": vs_gloom,
                "vs_nebius": vs_nb,
                "bbg": f"`{bbg}`" if bbg else "—",
            }
        )
    return rows, as_of


def _history_span_days(history: list[tuple[str, float]]) -> int:
    if len(history) < 2:
        return 0
    try:
        return (dt.date.fromisoformat(history[-1][0][:10]) - dt.date.fromisoformat(history[0][0][:10])).days
    except ValueError:
        return 0


def _build_otpi_section(ornn_otpi: dict[str, Any] | None) -> tuple[list[dict[str, str]], str, str]:
    if not ornn_otpi:
        return [], "", ""
    classes = ornn_otpi.get("classes") or {}
    labs = ornn_otpi.get("labs") or {}
    as_of = str(ornn_otpi.get("date") or "")
    rows: list[dict[str, str]] = []

    for cls_key, label, default_cov in ORNN_OTPI_CLASSES:
        entry = classes.get(cls_key)
        if not entry or entry.get("latest") is None:
            continue
        val = float(entry["latest"])
        med = float(entry.get("med_5d") if entry.get("med_5d") is not None else val)
        c30 = entry.get("chg_30d")
        lp = entry.get("labs_priced")
        if lp:
            cov = f"{lp} closed labs" if cls_key == "closed" else f"{lp} open-weight labs"
        else:
            cov = default_cov
        rows.append(
            {
                "name": label,
                "latest": f"**${val:.4f}/Mtok**",
                "med_5d": f"${med:.4f}",
                "chg_7d": _fmt_signed_pct(entry.get("chg_7d")),
                "chg_30d": f"**{c30:+.1f}%**" if c30 is not None else "—",
                "chg_90d": _fmt_signed_pct(entry.get("chg_90d")),
                "coverage": cov,
            }
        )

    for lab_key, label, cov in ORNN_OTPI_LABS:
        entry = labs.get(lab_key)
        if not entry or entry.get("latest") is None:
            continue
        val = float(entry["latest"])
        med = float(entry.get("med_5d") if entry.get("med_5d") is not None else val)
        c30 = entry.get("chg_30d")
        rows.append(
            {
                "name": label,
                "latest": f"**${val:.4f}/Mtok**",
                "med_5d": f"${med:.4f}",
                "chg_7d": _fmt_signed_pct(entry.get("chg_7d")),
                "chg_30d": f"**{c30:+.1f}%**" if c30 is not None else "—",
                "chg_90d": _fmt_signed_pct(entry.get("chg_90d")),
                "coverage": cov,
            }
        )

    otpi_summary = ""
    closed = classes.get("closed") or {}
    open_c = classes.get("open") or {}
    c_med5 = closed.get("med_5d")
    o_med5 = open_c.get("med_5d")
    c_lat = closed.get("latest")
    o_lat = open_c.get("latest")
    if c_med5 and o_med5 and c_lat and o_lat and float(o_med5) > 0 and float(o_lat) > 0:
        ratio_5d = float(c_med5) / float(o_med5)
        ratio_spot = float(c_lat) / float(o_lat)
        c_hist = closed.get("history") or []
        o_hist = open_c.get("history") or []
        ratio_3m: float | None = None
        if _history_span_days(c_hist) >= 85 and _history_span_days(o_hist) >= 85:
            c_base = statistics.median(v for _, v in c_hist[:5]) if len(c_hist) >= 10 else float(c_hist[0][1])
            o_base = statistics.median(v for _, v in o_hist[:5]) if len(o_hist) >= 10 else float(o_hist[0][1])
            if o_base > 0:
                ratio_3m = c_base / o_base

        c_30 = closed.get("chg_30d")
        o_30 = open_c.get("chg_30d")
        o_90 = open_c.get("chg_90d")
        if c_30 is not None and c_30 <= -15.0:
            regime_note = (
                "Frontier Warning — closed-lab token pricing compressing sharply alongside compute; "
                "verify frontier demand elasticity"
            )
        elif (
            c_30 is not None
            and c_30 >= -5.0
            and ((o_30 is not None and o_30 <= -8.0) or (o_90 is not None and o_90 <= -20.0))
        ):
            regime_note = (
                "Bifurcated — closed-lab frontier pricing resilient while open-weight inference deflates "
                "(supports Blackwell moat over legacy spot)"
            )
        elif c_30 is not None and c_30 >= 0.0:
            regime_note = "Firm — closed-lab inference pricing stable to rising"
        else:
            regime_note = "Softening — modest closed-lab token price drift; monitor alongside Blackwell OCPI"

        otpi_summary = (
            f"**Closed / Open Frontier Premium:** **{ratio_5d:.1f}×** (5D med; spot {ratio_spot:.1f}×"
            + (f", vs. **{ratio_3m:.1f}×** 3M ago" if ratio_3m else "")
            + f") — *{regime_note}.*"
        )

    return rows, as_of, otpi_summary


def _build_pricing_signals(
    nebius: dict[str, dict[str, float | None]],
    coreweave: dict[str, dict[str, float | None]],
    gloom_index: dict[str, dict[str, Any]],
    ornn_index: dict[str, dict[str, Any]] | None = None,
    ornn_otpi: dict[str, Any] | None = None,
) -> list[str]:
    signals: list[str] = []
    ornn = ornn_index or {}
    for gpu in ["B300", "B200", "H200 SXM", "H100 SXM"]:
        nb_od = nebius.get(gpu, {}).get("on_demand")
        cw_od = coreweave.get(gpu, {}).get("on_demand")
        mkt_idx = gloom_index.get(gpu, {}).get("latest")
        settle = gloom_index.get(gpu, {}).get("settle_latest")
        ornn_data = ornn.get(gpu, {})
        ornn_px = ornn_data.get("settle")
        parts: list[str] = []
        if nb_od and cw_od:
            parts.append(f"Nebius vs CoreWeave: **{(nb_od / cw_od - 1.0) * 100.0:+.1f}%**")
        if nb_od and ornn_px:
            parts.append(f"vs Ornn OCPI: **{(nb_od / ornn_px - 1.0) * 100.0:+.1f}%**")
        if nb_od and mkt_idx:
            parts.append(f"vs Gloom Index: **{(nb_od / mkt_idx - 1.0) * 100.0:+.1f}%**")
        if settle and mkt_idx:
            parts.append(f"Gloom List→Settle: **{(settle / mkt_idx - 1.0) * 100.0:+.1f}%**")
        delta_bits: list[str] = []
        if ornn_data.get("chg_1d") is not None:
            delta_bits.append(f"1D {ornn_data['chg_1d']:+.1f}%")
        if ornn_data.get("chg_7d") is not None:
            delta_bits.append(f"1W {ornn_data['chg_7d']:+.1f}%")
        if ornn_data.get("chg_30d") is not None:
            delta_bits.append(f"1M **{ornn_data['chg_30d']:+.1f}%**")
        if delta_bits:
            parts.append("Ornn Δ: " + " / ".join(delta_bits))
        if parts:
            signals.append(f"- **{gpu}:** " + " · ".join(parts))
    otpi_classes = (ornn_otpi or {}).get("classes") or {}
    closed = otpi_classes.get("closed") or {}
    open_c = otpi_classes.get("open") or {}
    c_med5 = closed.get("med_5d")
    o_med5 = open_c.get("med_5d")
    if c_med5 and o_med5 and float(o_med5) > 0:
        ratio_5d = float(c_med5) / float(o_med5)
        c30 = _fmt_signed_pct(closed.get("chg_30d"))
        c90 = _fmt_signed_pct(closed.get("chg_90d"))
        o30 = _fmt_signed_pct(open_c.get("chg_30d"))
        o90 = _fmt_signed_pct(open_c.get("chg_90d"))
        signals.append(
            f"- **Inference Output (Ornn OTPI 5D Med):** Closed **${float(c_med5):.4f}/Mtok** "
            f"(1M {c30} / 3M {c90}) vs Open **${float(o_med5):.4f}/Mtok** "
            f"(1M {o30} / 3M {o90}) · Closed/Open moat **{ratio_5d:.1f}×**"
        )
    return signals


def _pct_col_drift(
    rows: list[dict[str, str]],
    col: str,
    *,
    min_days: int = 14,
    max_days: int = 65,
    target_days: int = 30,
) -> float | None:
    """Compute ~30D % drift for a dated CSV column using the nearest prior row inside [min_days, max_days]."""
    pts: list[tuple[dt.date, float]] = []
    for r in rows:
        ds = str(r.get("date") or "").strip()[:10]
        v = parse_float(r.get(col))
        if not ds or v is None or v <= 0:
            continue
        try:
            pts.append((dt.date.fromisoformat(ds), v))
        except ValueError:
            continue
    if len(pts) < 2:
        return None
    pts.sort(key=lambda x: x[0])
    lat_d, lat_v = pts[-1]
    cands = [
        (abs((lat_d - d).days - target_days), d, v)
        for d, v in pts[:-1]
        if min_days <= (lat_d - d).days <= max_days
    ]
    if not cands:
        return None
    _, _pd, prev_v = min(cands, key=lambda x: x[0])
    if prev_v <= 0:
        return None
    return round(((lat_v / prev_v) - 1.0) * 100.0, 1)


def _ornn_smoothed_30d_drift(
    series: list[tuple[str, float]],
    *,
    target_days: int = 30,
    window: int = 5,
) -> float | None:
    """Compute 5D-median-smoothed ~30D % drift to suppress single-day holiday/thin-deal ticks."""
    dated: list[tuple[dt.date, float]] = []
    for ds, val in series:
        if val <= 0:
            continue
        try:
            dated.append((dt.date.fromisoformat(ds[:10]), float(val)))
        except ValueError:
            continue
    dated.sort(key=lambda x: x[0])
    if len(dated) >= 10:
        cur_med = statistics.median(v for _, v in dated[-window:])
        lat_d = dated[-1][0]
        cands = [
            (abs((lat_d - dated[i][0]).days - target_days), i)
            for i in range(len(dated) - window)
            if 14 <= (lat_d - dated[i][0]).days <= 65
        ]
        if not cands:
            return None
        _, idx = min(cands, key=lambda x: x[0])
        prev_slice = dated[max(0, idx - window + 1) : idx + 1]
        prev_med = statistics.median(v for _, v in prev_slice)
        if prev_med <= 0:
            return None
        return round(((cur_med / prev_med) - 1.0) * 100.0, 1)
    if len(dated) >= 2:
        raw = _compute_series_pct_chg([(d.isoformat(), v) for d, v in dated], target_days)
        return round(raw, 1) if raw is not None else None
    return None


def evaluate_gpu_collateral_regime(
    gloom_index: dict[str, dict[str, Any]],
    history_rows: list[dict[str, str]],
    market_rows: list[dict[str, str]],
    ornn_index: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Classify GPU rental collateral regime per docs/specs/pm-decision-framework.md §4.1."""
    ornn = ornn_index or {}
    benchmark_gpus = ("B300", "B200", "H100 SXM")
    settle_drifts: list[float] = []
    drift_source = ""

    # Priority 1: Ornn OCPI 5D-median smoothed 30D clearing drift (transacted neocloud deals)
    has_ornn_data = any(
        (ornn.get(k) or {}).get("settle") is not None and float((ornn.get(k) or {})["settle"]) > 0
        for k in benchmark_gpus
    )
    for gpu_key in benchmark_gpus:
        od = ornn.get(gpu_key) or {}
        hist = od.get("history") or []
        d: float | None = None
        if hist:
            d = _ornn_smoothed_30d_drift(hist, target_days=30, window=5)
        elif od.get("chg_30d") is not None:
            d = round(float(od["chg_30d"]), 1)
        if d is not None:
            settle_drifts.append(d)
    if settle_drifts:
        drift_source = "Ornn OCPI 30D"

    # Priority 2: CSV clearing drift (prefer ornn_* >= 5d, else Gloom settle_* >= 5d)
    if not settle_drifts and history_rows:
        ornn_cols = (("ornn_b300", "B300"), ("ornn_b200", "B200"), ("ornn_h100", "H100 SXM"))
        settle_cols = (("settle_b300", "B300"), ("settle_b200", "B200"), ("settle_h100", "H100 SXM"))
        valid_ornn_days = sum(1 for r in history_rows if any(parse_float(r.get(c)) for c, _ in ornn_cols))
        valid_settle_days = sum(1 for r in history_rows if any(parse_float(r.get(c)) for c, _ in settle_cols))
        cols_to_use = ornn_cols if valid_ornn_days >= 5 else (settle_cols if valid_settle_days >= 5 else ())
        for col, _lbl in cols_to_use:
            d = _pct_col_drift(history_rows, col, min_days=5, max_days=65, target_days=30)
            if d is not None:
                settle_drifts.append(d)
        if settle_drifts:
            drift_source = "CSV Settle 30D"

    # Priority 3: Gloom multi-cloud posted list index fallback
    if not settle_drifts and market_rows:
        for col in ("b300_idx", "b200_idx", "h100_idx"):
            d = _pct_col_drift(market_rows, col, min_days=14, max_days=65, target_days=30)
            if d is not None:
                settle_drifts.append(d)
        if settle_drifts:
            drift_source = "Gloom Index 30D"

    # Keep List→Settle strictly same-vendor (Gloom only) to avoid cross-vendor basis distortion
    lts_vals: list[float] = []
    has_gloom_data = False
    for gpu_key in benchmark_gpus:
        gd = gloom_index.get(gpu_key) or {}
        lat = gd.get("latest")
        st = gd.get("settle_latest")
        if lat is not None and lat > 0:
            has_gloom_data = True
        if st is not None and st > 0:
            has_gloom_data = True
            if lat is not None and lat > 0:
                lts_vals.append(round(((st / lat) - 1.0) * 100.0, 1))

    worst_drift = min(settle_drifts) if settle_drifts else None
    worst_lts = min(lts_vals) if lts_vals else None

    if not has_gloom_data and not has_ornn_data and not settle_drifts:
        return {
            "regime": "DATA UNAVAILABLE",
            "detail": "Freeze new ai_neocloud adds (fail-closed) — Ornn OCPI, Gloom index/settle, and history drifts unavailable.",
            "impaired": False,
            "worst_drift_pct": None,
            "worst_lts_pct": None,
            "drift_source": "",
        }

    parts: list[str] = []
    if worst_drift is not None:
        src_tag = f" [{drift_source}]" if drift_source else ""
        parts.append(f"worst ~30D drift {worst_drift:+.1f}%{src_tag}")
    if worst_lts is not None:
        parts.append(f"worst List→Settle {worst_lts:+.1f}%")
    metric_s = " · ".join(parts) if parts else "building ≥5d clearing-settle history"

    if (worst_drift is not None and worst_drift <= -8.0) or (worst_lts is not None and worst_lts <= -30.0):
        return {
            "regime": "IMPAIRED — 0.75x NEOCLOUD HAIRCUT",
            "detail": f"Apply 0.75× `ai_neocloud` sub-cap haircut ({metric_s}; triggers at drift ≤ -8% or List→Settle ≤ -30%).",
            "impaired": True,
            "worst_drift_pct": worst_drift,
            "worst_lts_pct": worst_lts,
            "drift_source": drift_source,
        }
    if (worst_drift is not None and worst_drift <= -5.0) or (worst_lts is not None and worst_lts <= -20.0):
        return {
            "regime": "SOFTENING — WATCH",
            "detail": f"Collateral softening ({metric_s}); watch -8% drift / -30% List→Settle impairment threshold.",
            "impaired": False,
            "worst_drift_pct": worst_drift,
            "worst_lts_pct": worst_lts,
            "drift_source": drift_source,
        }
    return {
        "regime": "STABLE / FIRM",
        "detail": f"No collateral impairment detected ({metric_s}).",
        "impaired": False,
        "worst_drift_pct": worst_drift,
        "worst_lts_pct": worst_lts,
        "drift_source": drift_source,
    }


def _derive_default_feed_states(
    nebius: dict[str, Any],
    coreweave: dict[str, Any],
    gloom_index: dict[str, Any],
    ornn_index: dict[str, Any] | None = None,
    ornn_otpi: dict[str, Any] | None = None,
) -> dict[str, dict[str, Any]]:
    ornn = ornn_index or {}
    otpi = ornn_otpi or {}
    otpi_classes = otpi.get("classes") or {}
    otpi_labs = otpi.get("labs") or {}
    if len(otpi_classes) == len(ORNN_OTPI_CLASSES) and len(otpi_labs) == len(ORNN_OTPI_LABS):
        otpi_status = "ok"
    elif otpi_classes or otpi_labs:
        otpi_status = "degraded"
    else:
        otpi_status = "unavailable"
    return {
        "ornn": make_feed_state(
            "Ornn OCPI (`api.ornnai.com`)",
            "ok" if len(ornn) >= len(ORNN_CORE_GPUS) else ("degraded" if ornn else "unavailable"),
            detail=f"{len(ornn)} GPUs settled" if ornn else "",
            reason="" if ornn else "unavailable",
        ),
        "ornn_otpi": make_feed_state(
            "Ornn OTPI (`api.ornnai.com`)",
            otpi_status,
            as_of=str(otpi.get("date") or ""),
            detail=(
                f"{len(otpi_classes)}/{len(ORNN_OTPI_CLASSES)} classes · {len(otpi_labs)}/{len(ORNN_OTPI_LABS)} labs"
                if otpi_status != "unavailable"
                else ""
            ),
            reason="" if otpi_status == "ok" else ("partial_series" if otpi_status == "degraded" else "unavailable"),
        ),
        "gloom_index": make_feed_state(
            "Gloom Data (`GPU Index & Settle`)",
            "ok" if len(gloom_index) == len(GLOOM_GPU_SLUGS) else ("degraded" if gloom_index else "unavailable"),
            detail=f"{len(gloom_index)}/{len(GLOOM_GPU_SLUGS)} tiers loaded" if gloom_index else "",
            reason="" if gloom_index else "unavailable",
        ),
        "nebius": make_feed_state(
            "Nebius (`nebius.com/prices`)",
            "ok" if nebius else "unavailable",
            detail=f"{len(nebius)} GPU tiers" if nebius else "",
            reason="" if nebius else "unavailable",
        ),
        "coreweave": make_feed_state(
            "CoreWeave (`coreweave.com/pricing`)",
            "ok" if coreweave else "unavailable",
            detail=f"{len(coreweave)} GPU tiers" if coreweave else "",
            reason="" if coreweave else "unavailable",
        ),
    }


def build_markdown(
    nebius: dict[str, dict[str, float | None]],
    coreweave: dict[str, dict[str, float | None]],
    gloom_index: dict[str, dict[str, Any]],
    market_rows: list[dict[str, str]],
    history_rows: list[dict[str, str]],
    now_utc: dt.datetime,
    chart_url: str | None = None,
    feed_states: dict[str, dict[str, Any]] | None = None,
    ornn_index: dict[str, dict[str, Any]] | None = None,
    ornn_otpi: dict[str, Any] | None = None,
    otpi_chart_url: str | None = None,
) -> str:
    now_hkt = now_utc.astimezone(HKT)
    ornn = ornn_index or {}
    collateral = evaluate_gpu_collateral_regime(gloom_index, history_rows, market_rows, ornn_index=ornn)
    resolved_states = (
        feed_states
        if feed_states is not None
        else _derive_default_feed_states(nebius, coreweave, gloom_index, ornn, ornn_otpi)
    )
    provenance_md = render_feed_provenance_markdown(
        resolved_states,
        preferred_order=FEED_PROVENANCE_ORDER,
        heading="### Feed Provenance & Health",
    ).strip()
    ornn_rows, ornn_as_of = _build_ornn_rows(ornn, gloom_index, nebius)
    otpi_rows, otpi_as_of, otpi_summary = _build_otpi_section(ornn_otpi)
    return render_template(
        "gpu_rent_report.md.j2",
        now_hkt_str=now_hkt.strftime("%Y-%m-%d %H:%M HKT"),
        collateral=collateral,
        provenance_md=provenance_md,
        chart_url=chart_url,
        otpi_chart_url=otpi_chart_url,
        market_rows_count=len(market_rows),
        history_rows_count=len(history_rows),
        ornn_rows=ornn_rows,
        ornn_as_of=ornn_as_of,
        gloom_rows=_build_gloom_index_rows(gloom_index, nebius),
        provider_rows=_build_provider_rows(nebius, coreweave),
        res_lines=_build_reserved_lines(coreweave),
        otpi_rows=otpi_rows,
        otpi_as_of=otpi_as_of,
        otpi_summary=otpi_summary,
        signals=_build_pricing_signals(nebius, coreweave, gloom_index, ornn, ornn_otpi),
        coverage_boundary=COVERAGE_BOUNDARY,
    )


def send_webhook(webhook_url: str, markdown: str) -> None:
    _common_send_webhook(webhook_url, markdown, user_agent=USER_AGENT, timeout=15, max_chars=1900)


@dataclass(frozen=True)
class GpuRentConfig:
    """Runtime configuration for one cloud GPU rental pricing monitor run."""

    output_path: str | None = None
    history_path: Path = Path("data/gpu-rent-history.csv")
    market_index_path: Path = Path("data/gpu-market-index.csv")
    chart_path: Path = Path("data/gpu-rent-trend.svg")
    chart_url: str = ""
    otpi_chart_path: Path = Path("data/gpu-rent-otpi-trend.svg")
    otpi_chart_url: str = ""
    webhook_url: str = ""


def config_from_env(
    *,
    output_path: str | None = None,
    history_path: Path | str = "data/gpu-rent-history.csv",
    market_index_path: Path | str = "data/gpu-market-index.csv",
    chart_path: Path | str = "data/gpu-rent-trend.svg",
    chart_url: str = "",
    otpi_chart_path: Path | str = "data/gpu-rent-otpi-trend.svg",
    otpi_chart_url: str = "",
    webhook_url: str | None = None,
) -> GpuRentConfig:
    """Build GpuRentConfig from CLI flags and runtime environment variables."""
    return GpuRentConfig(
        output_path=output_path,
        history_path=Path(history_path),
        market_index_path=Path(market_index_path),
        chart_path=Path(chart_path),
        chart_url=chart_url,
        otpi_chart_path=Path(otpi_chart_path),
        otpi_chart_url=otpi_chart_url,
        webhook_url=(webhook_url if webhook_url is not None else os.getenv("ALERT_WEBHOOK_URL", "")).strip(),
    )


def _collect_gpu_rent_feeds(
    now_utc: dt.datetime,
    feed_states: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Fetch all independent GPU rental pricing feeds concurrently with isolated provenance dicts."""
    fetched, merged_states = collect_feeds_parallel(
        {
            "ornn": lambda fs: fetch_ornn_ocpi(feed_states=fs),
            "ornn_otpi": lambda fs: fetch_ornn_otpi(now_utc=now_utc, feed_states=fs),
            "gloom": lambda fs: fetch_gloom_gpu_index(feed_states=fs),
            "nebius": lambda fs: fetch_nebius_prices(feed_states=fs),
            "coreweave": lambda fs: fetch_coreweave_prices(feed_states=fs),
        },
        max_workers=5,
    )
    feed_states.update(merged_states)
    return fetched


def main() -> int:
    parser = argparse.ArgumentParser(description="Daily cloud GPU rental pricing monitor")
    parser.add_argument("--output", "-o", help="Write markdown report to file")
    parser.add_argument("--history", default="data/gpu-rent-history.csv", help="Provider CSV history file path")
    parser.add_argument("--market-index", default="data/gpu-market-index.csv", help="Public GPU market index CSV path")
    parser.add_argument("--chart", default="data/gpu-rent-trend.svg", help="Output SVG trend chart path")
    parser.add_argument("--chart-url", default="", help="Optional raw GitHub URL for embedding the SVG chart")
    parser.add_argument("--otpi-chart", default="data/gpu-rent-otpi-trend.svg", help="Output OTPI SVG trend chart path")
    parser.add_argument("--otpi-chart-url", default="", help="Optional raw GitHub URL for embedding the OTPI SVG chart")
    args = parser.parse_args()

    cfg = config_from_env(
        output_path=args.output,
        history_path=args.history,
        market_index_path=args.market_index,
        chart_path=args.chart,
        chart_url=args.chart_url,
        otpi_chart_path=args.otpi_chart,
        otpi_chart_url=args.otpi_chart_url,
    )
    now_utc = dt.datetime.now(dt.timezone.utc)
    date_str = now_utc.astimezone(HKT).date().isoformat()
    feed_states: dict[str, dict[str, Any]] = {}
    fetched = _collect_gpu_rent_feeds(now_utc, feed_states)
    ornn_index = fetched["ornn"]
    ornn_otpi = fetched["ornn_otpi"]
    gloom_index = fetched["gloom"]
    nebius = fetched["nebius"]
    coreweave = fetched["coreweave"]

    history_rows = update_history_csv(
        cfg.history_path, date_str, nebius, coreweave, gloom_index, ornn_index, ornn_otpi
    )
    market_rows = update_market_index_csv(cfg.market_index_path, date_str, gloom_index)
    generate_trend_svg(market_rows, nebius, cfg.chart_path, ornn_index=ornn_index)
    otpi_svg_ok = generate_otpi_trend_svg(ornn_otpi, cfg.otpi_chart_path)

    chart_url = cfg.chart_url.strip() or None
    if chart_url:
        sep = "&" if "?" in chart_url else "?"
        chart_url = f"{chart_url}{sep}v={date_str}"

    otpi_chart_url = cfg.otpi_chart_url.strip() or None
    if otpi_chart_url and otpi_svg_ok:
        sep = "&" if "?" in otpi_chart_url else "?"
        otpi_chart_url = f"{otpi_chart_url}{sep}v={date_str}"
    else:
        otpi_chart_url = None

    md = build_markdown(
        nebius,
        coreweave,
        gloom_index,
        market_rows,
        history_rows,
        now_utc,
        chart_url=chart_url,
        feed_states=feed_states,
        ornn_index=ornn_index,
        ornn_otpi=ornn_otpi,
        otpi_chart_url=otpi_chart_url,
    )

    emit_report_output(md, cfg.output_path)
    dispatch_webhook_safe(cfg.webhook_url, md, sender=send_webhook)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
