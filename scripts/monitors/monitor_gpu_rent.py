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
import os
import re
import statistics
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts.common.adapters.html_parsers import extract_html_tables, extract_visible_text
from scripts.common.core_analysis.parsing import parse_float
from scripts.common.core_analysis.time_utils import HKT
from scripts.common.io.csv_history import load_csv_by_date, write_csv_rows
from scripts.common.io.monitor_io import dispatch_webhook_safe, emit_report_output
from scripts.common.io.templates import render_template
from scripts.common.transport.concurrency import collect_feeds_parallel
from scripts.common.transport.feed_state import classify_fetch_error, make_feed_state, render_feed_provenance_markdown
from scripts.common.transport.http import http_request as _common_http_request
from scripts.common.transport.http import send_webhook as _common_send_webhook
from scripts.monitors.gpu_rent.charts import _rolling_median_series as _rolling_median_series
from scripts.monitors.gpu_rent.charts import generate_otpi_trend_svg as _charts_generate_otpi_trend_svg
from scripts.monitors.gpu_rent.charts import generate_trend_svg as _charts_generate_trend_svg
from scripts.monitors.gpu_rent.ornn import GpuRentOrnnDeps
from scripts.monitors.gpu_rent.ornn import _compute_series_pct_chg as _compute_series_pct_chg
from scripts.monitors.gpu_rent.ornn import fetch_ornn_ocpi as _ornn_fetch_ornn_ocpi
from scripts.monitors.gpu_rent.ornn import fetch_ornn_otpi as _ornn_fetch_ornn_otpi
from scripts.monitors.gpu_rent.report_context import (
    GpuRentReportContextDeps,
    _build_gloom_index_rows,
    _build_ornn_rows,
    _build_otpi_section,
    _build_pricing_signals,
    _build_provider_rows,
    _build_reserved_lines,
)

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


def _make_ornn_deps() -> GpuRentOrnnDeps:
    """Bind HTTP transport at call time so test mocks on monitor_gpu_rent.http_request intercept calls."""
    return GpuRentOrnnDeps(
        http_request=http_request,
        ornn_api_base=ORNN_API_BASE,
        ornn_core_gpus=ORNN_CORE_GPUS,
        ornn_all_gpus=ORNN_ALL_GPUS,
        ornn_api_to_canon=ORNN_API_TO_CANON,
        ornn_otpi_classes=ORNN_OTPI_CLASSES,
        ornn_otpi_labs=ORNN_OTPI_LABS,
    )


def fetch_ornn_ocpi(*, feed_states: dict[str, dict[str, Any]] | None = None) -> dict[str, dict[str, Any]]:
    """Fetch Ornn OCPI daily index & 90D history across tracked GPU tiers."""
    return _ornn_fetch_ornn_ocpi(deps=_make_ornn_deps(), feed_states=feed_states)


def fetch_ornn_otpi(
    *,
    now_utc: dt.datetime | None = None,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Fetch Ornn OTPI inference token pricing history across weight classes and frontier labs."""
    return _ornn_fetch_ornn_otpi(deps=_make_ornn_deps(), now_utc=now_utc, feed_states=feed_states)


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


def generate_trend_svg(
    market_rows: list[dict[str, str]],
    nebius: dict[str, dict[str, float | None]],
    svg_path: Path,
    max_points: int = 90,
    ornn_index: dict[str, dict[str, Any]] | None = None,
) -> None:
    """Generate a dual-panel SVG (Ornn OCPI 90D daily + Gloom list index), falling back to single-panel."""
    _charts_generate_trend_svg(
        market_rows, nebius, svg_path, max_points=max_points, ornn_index=ornn_index,
        fmt_signed_pct=_fmt_signed_pct,
    )


def generate_otpi_trend_svg(
    ornn_otpi: dict[str, Any] | None,
    svg_path: Path,
    max_points: int = 90,
) -> bool:
    """Generate a dual-panel dark-theme SVG for Ornn OTPI (Closed Frontier top; Open-Weight + Moat bottom)."""
    return _charts_generate_otpi_trend_svg(
        ornn_otpi, svg_path, max_points=max_points, fmt_signed_pct=_fmt_signed_pct,
    )


COVERAGE_BOUNDARY = [
    "- **Multi-Year Reserved / Take-or-Pay Cluster Pricing (Invisible):** Ornn OCPI transacted neocloud settles (daily settle; free tier capped at 90D history), Gloom multi-cloud list/settle proxies, and Nebius/CoreWeave public rate cards do not observe hyperscaler or frontier-lab 3–5 year bare-metal cluster deals (10k+ GPUs) traded at negotiated discounts.",
    "- **Real Fleet Utilization, Queue Depth & Sell-Through (Invisible):** List prices can stay sticky even while actual cluster utilization softens (or firm only on thin spot inventory); true utilization, idle GPU hours, and GPU-hour gross margins only surface quarterly in earnings or channel checks.",
    "- **All-In Networking, Storage & Egress Bundling (Excluded):** Per-GPU-hour headline rates exclude InfiniBand/RoCE fabric, NVMe storage, egress fees, and managed Slurm/Kubernetes attach that drive realized neocloud ARPU.",
    "- **Financing Cost & Depreciation Spreads (Not Modeled):** Spot and transacted rental rates alone do not show neocloud ROIC without pairing against GPU-backed SPV debt coupons, power/PUE costs, and depreciation schedules (cross-check `ai-credit` for funding stress).",
    "- **Inference Token Mix, Volume & Direct Enterprise Spend (Ornn OTPI Blind Spots):** Ornn OTPI reflects OpenRouter paid API router activity (free tier: trailing 90D window, 4 frontier labs + 11-lab Closed/Open composites); it is **not mix-purged** (single-day swings reflect flagship vs. mini/flash routing or output/input share shifts rather than list-price cuts — monitor 5D-median trends), omits token volume and request intensity (paid `OTVI`/`WCI`), and does not observe direct enterprise AWS Bedrock / Azure / Vertex committed contracts or consumer subscriptions.",
]


def _make_report_context_deps() -> GpuRentReportContextDeps:
    """Bind Ornn metadata and _fmt_signed_pct for Jinja2 context builders."""
    return GpuRentReportContextDeps(
        ornn_all_gpus=ORNN_ALL_GPUS,
        ornn_otpi_classes=ORNN_OTPI_CLASSES,
        ornn_otpi_labs=ORNN_OTPI_LABS,
        fmt_signed_pct=_fmt_signed_pct,
    )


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
    ctx_deps = _make_report_context_deps()
    ornn_rows, ornn_as_of = _build_ornn_rows(ornn, gloom_index, nebius, deps=ctx_deps)
    otpi_rows, otpi_as_of, otpi_summary = _build_otpi_section(ornn_otpi, deps=ctx_deps)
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
        signals=_build_pricing_signals(nebius, coreweave, gloom_index, ornn, ornn_otpi, deps=ctx_deps),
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
