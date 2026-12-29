#!/usr/bin/env python3
"""Daily Cloud GPU Rental Pricing Monitor (Nebius AI Cloud, RunPod, Vast.ai).

Uses locked Python 3.12 runtime dependencies via `scripts/common/` (`httpx`, `tenacity`, `beautifulsoup4`, `jinja2`).
Tracks hourly $/GPU-hr rates for B300, B200, H200, H100, A100, and L40S across
Nebius AI Cloud (direct), RunPod (Secure & Community), and Vast.ai (live spot marketplace),
persists daily history to CSV, and generates a vector SVG trend chart.
"""

from __future__ import annotations

import argparse
import datetime as dt
import email.utils
import json
import os
import re
import statistics
import sys
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts.common.csv_history import load_csv_by_date, write_csv_rows
from scripts.common.feed_state import classify_fetch_error, make_feed_state, render_feed_provenance_markdown
from scripts.common.html_parsers import extract_html_tables, extract_visible_text
from scripts.common.http import http_request as _common_http_request
from scripts.common.http import run_parallel
from scripts.common.http import send_webhook as _common_send_webhook
from scripts.common.parsing import parse_float
from scripts.common.svg import render_svg_document
from scripts.common.templates import render_template
from scripts.common.time_utils import HKT

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

FEED_PROVENANCE_ORDER = ("gloom_index", "nebius", "coreweave", "lambda", "runpod", "vast", "gpu_news")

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
    "lambda_b300",
    "lambda_b200",
    "lambda_h100",
    "runpod_b300",
    "runpod_b200",
    "runpod_h200",
    "runpod_h100",
    "vast_b300",
    "vast_b200",
    "vast_h200",
    "vast_h100",
    "settle_b300",
    "settle_b200",
    "settle_h200",
    "settle_h100",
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


def fetch_runpod_prices(*, feed_states: dict[str, dict[str, Any]] | None = None) -> dict[str, dict[str, float | None]]:
    """Fetch live Secure & Community GPU pricing from RunPod public GraphQL API."""
    out: dict[str, dict[str, float | None]] = {}
    name_map = {
        "B300": "B300",
        "B200": "B200",
        "H200 SXM": "H200 SXM",
        "H100 SXM": "H100 SXM",
        "H100 PCIe": "H100 PCIe",
        "A100 SXM": "A100 SXM",
        "L40S": "L40S",
    }
    try:
        payload = json.dumps(
            {"query": "{ gpuTypes { displayName memoryInGb securePrice communityPrice } }"}
        ).encode("utf-8")
        raw = http_request(
            "https://api.runpod.io/graphql",
            data=payload,
            headers={"Content-Type": "application/json"},
        )
        data = json.loads(raw.decode("utf-8"))
        for g in data.get("data", {}).get("gpuTypes", []):
            disp = (g.get("displayName") or "").strip()
            if disp in name_map:
                sec = g.get("securePrice")
                com = g.get("communityPrice")
                out[name_map[disp]] = {
                    "secure": float(sec) if sec and float(sec) > 0 else None,
                    "community": float(com) if com and float(com) > 0 else None,
                    "vram_gb": g.get("memoryInGb"),
                }
        if feed_states is not None:
            feed_states["runpod"] = make_feed_state(
                "RunPod (`GraphQL`)",
                "ok" if out else "degraded",
                detail=f"{len(out)} GPU types" if out else "",
                reason="" if out else "empty_gpu_types",
                retryable=False,
            )
    except Exception as exc:
        print(f"[warn] RunPod pricing unavailable: {exc}", file=sys.stderr)
        if feed_states is not None:
            reason, retryable = classify_fetch_error(exc)
            feed_states["runpod"] = make_feed_state("RunPod (`GraphQL`)", "unavailable", reason=reason, retryable=retryable)
    return out


def fetch_vast_spot_prices(*, feed_states: dict[str, dict[str, Any]] | None = None) -> dict[str, dict[str, Any]]:
    """Fetch live verified GPU rental offers from Vast.ai public marketplace API."""
    out: dict[str, dict[str, Any]] = {}
    gpu_groups = {
        "B300": ["B300"],
        "B200": ["B200"],
        "H200 SXM": ["H200", "H200 SXM"],
        "H100 SXM": ["H100 SXM"],
        "H100 PCIe": ["H100 PCIE"],
        "A100 SXM": ["A100 SXM4", "A100 SXM"],
        "L40S": ["L40S"],
    }
    all_names = [n for names in gpu_groups.values() for n in names]
    try:
        payload = json.dumps(
            {
                "limit": 500,
                "verified": {"eq": True},
                "rentable": {"eq": True},
                "gpu_name": {"in": all_names},
            }
        ).encode("utf-8")
        raw = http_request(
            "https://console.vast.ai/api/v0/bundles/",
            data=payload,
            headers={"Content-Type": "application/json"},
        )
        offers = json.loads(raw.decode("utf-8")).get("offers", [])
        per_key_prices: dict[str, list[float]] = {k: [] for k in gpu_groups}
        per_key_gpus: dict[str, int] = {k: 0 for k in gpu_groups}

        for offer in offers:
            gname = (offer.get("gpu_name") or "").strip()
            num_gpus = int(offer.get("num_gpus") or 0)
            dph = offer.get("dph_total")
            if num_gpus <= 0 or dph is None or float(dph) <= 0:
                continue
            per_gpu = float(dph) / num_gpus
            if per_gpu < 0.20 or per_gpu > 25.0:
                continue
            for key, aliases in gpu_groups.items():
                if gname in aliases:
                    per_key_prices[key].append(per_gpu)
                    per_key_gpus[key] += num_gpus
                    break

        for key, prices in per_key_prices.items():
            if prices:
                out[key] = {
                    "min": min(prices),
                    "median": statistics.median(prices),
                    "offers": len(prices),
                    "avail_gpus": per_key_gpus[key],
                }
        if feed_states is not None:
            feed_states["vast"] = make_feed_state(
                "Vast.ai (`Spot Bundles`)",
                "ok" if out else "degraded",
                detail=f"{len(out)} GPU groups ({sum(per_key_gpus.values()):,} GPUs)" if out else "",
                reason="" if out else "no_offers",
                retryable=False,
            )
    except Exception as exc:
        print(f"[warn] Vast.ai spot pricing unavailable: {exc}", file=sys.stderr)
        if feed_states is not None:
            reason, retryable = classify_fetch_error(exc)
            feed_states["vast"] = make_feed_state("Vast.ai (`Spot Bundles`)", "unavailable", reason=reason, retryable=retryable)
    return out


def fetch_gpu_pricing_news(limit: int = 5, *, feed_states: dict[str, dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    query = '("GPU rental" OR "H100 price" OR "H200" OR "B200" OR "neocloud") (pricing OR rent OR cloud OR compute) when:3d'
    url = f"https://news.google.com/rss/search?q={urllib.parse.quote(query)}&hl=en-US&gl=US&ceid=US:en"
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    try:
        root = ET.fromstring(http_request(url))
        for item in root.findall(".//item"):
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            pub_raw = (item.findtext("pubDate") or "").strip()
            source_el = item.find("source")
            source = source_el.text.strip() if source_el is not None and source_el.text else "Google News"
            pub_dt = None
            if pub_raw:
                try:
                    parsed = email.utils.parsedate_to_datetime(pub_raw)
                    pub_dt = parsed.astimezone(dt.timezone.utc) if parsed.tzinfo else parsed.replace(tzinfo=dt.timezone.utc)
                except Exception:
                    pub_dt = None
            norm = re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()[:55]
            if title and link and norm not in seen:
                seen.add(norm)
                items.append({"title": title, "link": link, "source": source, "published": pub_dt})
        if feed_states is not None:
            feed_states["gpu_news"] = make_feed_state(
                "Google News RSS (`GPU Pricing`)",
                "ok" if items else "degraded",
                as_of="3d rolling",
                detail=f"{min(len(items), limit)} headlines" if items else "",
                reason="" if items else "no_matching_headlines",
                retryable=False,
            )
    except Exception as exc:
        print(f"[warn] GPU rental news unavailable: {exc}", file=sys.stderr)
        if feed_states is not None:
            reason, retryable = classify_fetch_error(exc)
            feed_states["gpu_news"] = make_feed_state("Google News RSS (`GPU Pricing`)", "unavailable", reason=reason, retryable=retryable)

    items.sort(key=lambda x: x["published"] or dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc), reverse=True)
    return items[:limit]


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


def fetch_lambda_prices(*, feed_states: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    """Parse on-demand & reserved cluster GPU pricing from https://lambda.ai/pricing."""
    on_demand: dict[str, float] = {}
    reserved: dict[str, list[dict[str, str]]] = {}
    try:
        raw_html = http_request("https://lambda.ai/pricing", timeout=18).decode("utf-8", errors="ignore")
        for tb in extract_html_tables(raw_html):
            if len(tb) < 2:
                continue
            hdr = [c.lower() for c in tb[0]]
            # Reserved cluster tables: ['plan', 'duration', 'gpu count', 'price/gpu/hr*', ...]
            if len(hdr) >= 4 and "duration" in hdr[1] and "gpu count" in hdr[2]:
                for row in tb[1:]:
                    if len(row) < 4:
                        continue
                    px = _parse_price(row[3])
                    if px is None:
                        continue
                    plan = row[0].strip()
                    key = "B200" if "B200" in plan else ("H100 SXM" if "H100" in plan else plan)
                    reserved.setdefault(key, []).append(
                        {"duration": row[1].strip(), "gpus": row[2].strip(), "price": f"${px:.2f}"}
                    )
            # On-demand tables: ['plan', 'vram/gpu', ..., 'price/gpu/hr*']
            elif len(hdr) >= 6 and "vram" in hdr[1]:
                for row in tb[1:]:
                    if len(row) < 6:
                        continue
                    plan = row[0].strip()
                    vram = row[1].strip()
                    px = _parse_price(row[5])
                    if px is None:
                        continue
                    target = None
                    if "B300" in plan:
                        target = "B300"
                    elif "HGX B200" in plan or "B200 SXM" in plan:
                        target = "B200"
                    elif "HGX H200" in plan or "H200 SXM" in plan:
                        target = "H200 SXM"
                    elif "HGX H100" in plan or "H100 SXM" in plan:
                        target = "H100 SXM"
                    elif "H100 PCIe" in plan:
                        target = "H100 PCIe"
                    elif "HGX A100" in plan and "80" in vram:
                        target = "A100 SXM"
                    if target and (target not in on_demand or px < on_demand[target]):
                        on_demand[target] = px
        if feed_states is not None:
            feed_states["lambda"] = make_feed_state(
                "Lambda (`lambda.ai/pricing`)",
                "ok" if (on_demand or reserved) else "degraded",
                detail=f"{len(on_demand)} OD / {len(reserved)} reserved" if (on_demand or reserved) else "",
                reason="" if (on_demand or reserved) else "no_matching_tiers",
                retryable=False,
            )
    except Exception as exc:
        print(f"[warn] Lambda pricing unavailable: {exc}", file=sys.stderr)
        if feed_states is not None:
            reason, retryable = classify_fetch_error(exc)
            feed_states["lambda"] = make_feed_state("Lambda (`lambda.ai/pricing`)", "unavailable", reason=reason, retryable=retryable)
    return {"on_demand": on_demand, "reserved": reserved}


def fetch_gloom_overview() -> list[dict[str, Any]]:
    """Parse broader GPU yearly/current index table from https://gloom.sh/gpu-prices."""
    rows: list[dict[str, Any]] = []
    label_map = {
        "a100": ("A100 (80GB SXM)", "NVIDIA Ampere"),
        "mi300x": ("MI300X (192GB OAM)", "AMD Instinct"),
        "l40s": ("L40S (48GB PCIe)", "NVIDIA Inference"),
        "pro 6000": ("RTX PRO 6000 (96GB)", "NVIDIA Workstation/Inf"),
    }
    try:
        raw_html = http_request("https://gloom.sh/gpu-prices", timeout=18).decode("utf-8", errors="ignore")
        tables = extract_html_tables(raw_html)
        if not tables:
            return rows
        for r in tables[0][1:]:
            if len(r) < 5:
                continue
            low = r[0].lower()
            matched = None
            for k, meta in label_map.items():
                if k in low:
                    matched = meta
                    break
            if not matched:
                continue
            dec25 = _parse_price(r[3])
            now_px = _parse_price(r[4])
            if now_px is None:
                continue
            yoy = ((now_px / dec25) - 1.0) * 100.0 if dec25 else None
            rows.append(
                {
                    "gpu": matched[0],
                    "tier": matched[1],
                    "dec25": dec25,
                    "now": now_px,
                    "yoy": yoy,
                }
            )
    except Exception as exc:
        print(f"[warn] Gloom overview table unavailable: {exc}", file=sys.stderr)
    return rows


def _fmt_csv_val(val: float | None) -> str:
    return f"{val:.2f}" if val is not None else ""


def update_history_csv(
    history_path: Path,
    date_str: str,
    nebius: dict[str, dict[str, float | None]],
    coreweave: dict[str, dict[str, float | None]],
    lambda_data: dict[str, Any],
    runpod: dict[str, dict[str, float | None]],
    vast: dict[str, dict[str, Any]],
    gloom_index: dict[str, dict[str, Any]],
) -> list[dict[str, str]]:
    """Load existing CSV history, upsert today's row, and save sorted by date."""
    rows_by_date = load_csv_by_date(history_path, columns=HISTORY_COLUMNS)

    lam_od = lambda_data.get("on_demand", {})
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
        "lambda_b300": _fmt_csv_val(lam_od.get("B300")),
        "lambda_b200": _fmt_csv_val(lam_od.get("B200")),
        "lambda_h100": _fmt_csv_val(lam_od.get("H100 SXM")),
        "runpod_b300": _fmt_csv_val(runpod.get("B300", {}).get("secure")),
        "runpod_b200": _fmt_csv_val(runpod.get("B200", {}).get("secure")),
        "runpod_h200": _fmt_csv_val(runpod.get("H200 SXM", {}).get("secure")),
        "runpod_h100": _fmt_csv_val(runpod.get("H100 SXM", {}).get("secure")),
        "vast_b300": _fmt_csv_val(vast.get("B300", {}).get("median")),
        "vast_b200": _fmt_csv_val(vast.get("B200", {}).get("median")),
        "vast_h200": _fmt_csv_val(vast.get("H200 SXM", {}).get("median")),
        "vast_h100": _fmt_csv_val(vast.get("H100 SXM", {}).get("median")),
        "settle_b300": _fmt_csv_val(gloom_index.get("B300", {}).get("settle_latest")),
        "settle_b200": _fmt_csv_val(gloom_index.get("B200", {}).get("settle_latest")),
        "settle_h200": _fmt_csv_val(gloom_index.get("H200 SXM", {}).get("settle_latest")),
        "settle_h100": _fmt_csv_val(gloom_index.get("H100 SXM", {}).get("settle_latest")),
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


def generate_trend_svg(
    market_rows: list[dict[str, str]],
    nebius: dict[str, dict[str, float | None]],
    svg_path: Path,
    max_points: int = 90,
) -> None:
    """Generate a vector SVG trend chart of the public GPU Market Index + Nebius overlay."""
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
        f'<text x="{pad_l}" y="44" fill="#94a3b8" font-size="11">Window: {span_lbl} ({n} pts) · On-Demand SXM Index (13–20+ Clouds) vs. Nebius</text>',
    ]

    # Horizontal gridlines & Y ticks
    y_steps = 5
    for step in range(y_steps + 1):
        val = y_min + (y_top - y_min) * (step / y_steps)
        yp = y_pos(val)
        dash = "" if step == 0 else ' stroke-dasharray="3,4"'
        svg.append(f'<line x1="{pad_l}" y1="{yp:.1f}" x2="{pad_l + plot_w}" y2="{yp:.1f}" stroke="#1e293b" stroke-width="1"{dash}/>')
        svg.append(f'<text x="{pad_l - 10}" y="{yp + 4:.1f}" fill="#94a3b8" font-size="11" text-anchor="end">${val:.0f}</text>')

    # Plot axes
    svg.append(f'<line x1="{pad_l}" y1="{pad_t}" x2="{pad_l}" y2="{pad_t + plot_h}" stroke="#334155" stroke-width="1.2"/>')
    svg.append(f'<line x1="{pad_l}" y1="{pad_t + plot_h}" x2="{pad_l + plot_w}" y2="{pad_t + plot_h}" stroke="#334155" stroke-width="1.2"/>')

    # X-axis ticks (up to 6 evenly spaced labels)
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

    # Series lines, points & right-hand legend with Nebius comparison
    legend_x = pad_l + plot_w + 18
    legend_y = pad_t + 16
    svg.append(f'<text x="{legend_x}" y="{legend_y - 6}" fill="#94a3b8" font-size="10" font-weight="600">MARKET INDEX (vs NEBIUS)</text>')

    for s_idx, (_col, gpu_key, short_lbl, color, pts) in enumerate(series_points):
        if len(pts) >= 2:
            poly = " ".join(f"{x_pos(i):.1f},{y_pos(v):.1f}" for i, v in pts)
            svg.append(f'<polyline fill="none" stroke="{color}" stroke-width="2.5" stroke-linejoin="round" stroke-linecap="round" points="{poly}"/>')

        last_i, last_val = pts[-1]
        svg.append(f'<circle cx="{x_pos(last_i):.1f}" cy="{y_pos(last_val):.1f}" r="4.0" fill="{color}" stroke="#f8fafc" stroke-width="1.2"/>')

        # Overlay today's Nebius on-demand rate as a diamond on the right edge
        nb_px = nebius.get(gpu_key, {}).get("on_demand")
        if nb_px is not None:
            nx = x_pos(n - 1)
            ny = y_pos(nb_px)
            svg.append(
                f'<polygon points="{nx:.1f},{ny - 4.5:.1f} {nx + 4.5:.1f},{ny:.1f} {nx:.1f},{ny + 4.5:.1f} {nx - 4.5:.1f},{ny:.1f}" '
                f'fill="#0f172a" stroke="{color}" stroke-width="1.8"/>'
            )

        ly = legend_y + 20 + s_idx * 42
        svg.append(f'<line x1="{legend_x}" y1="{ly}" x2="{legend_x + 18}" y2="{ly}" stroke="{color}" stroke-width="2.6"/>')
        svg.append(f'<text x="{legend_x + 24}" y="{ly + 4}" fill="#f8fafc" font-size="12" font-weight="700">{short_lbl}</text>')
        svg.append(f'<text x="{width - 16}" y="{ly + 4}" fill="#f8fafc" font-size="12" font-weight="700" text-anchor="end">${last_val:.2f}</text>')
        if nb_px is not None:
            diff_pct = (nb_px / last_val - 1.0) * 100.0
            diff_color = "#34d399" if diff_pct <= 0 else "#f59e0b"
            svg.append(
                f'<text x="{legend_x + 24}" y="{ly + 19}" fill="#94a3b8" font-size="10">Nebius: ${nb_px:.2f} '
                f'<tspan fill="{diff_color}">({diff_pct:+.1f}%)</tspan></text>'
            )

    svg.append(
        f'<text x="{pad_l + plot_w / 2:.1f}" y="{height - 12}" fill="#64748b" font-size="11" text-anchor="middle">'
        "Lines: Gloom Public GPU Index (monthly backfill + daily) · Diamonds: Nebius On-Demand today</text>"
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


def _fmt_px(val: float | None) -> str:
    return f"${val:.2f}" if val is not None else "—"


COVERAGE_BOUNDARY = [
    "- **Multi-Year Reserved / Take-or-Pay Cluster Pricing (Invisible):** Public pages only show on-demand / spot list rates and Gloom clearing proxies; hyperscaler and frontier-lab 3–5 year bare-metal cluster deals (10k+ GPUs) trade at negotiated discounts that do not print publicly.",
    "- **Real Fleet Utilization, Queue Depth & Sell-Through (Invisible):** List prices can stay sticky even while actual cluster utilization softens (or firm only on thin spot inventory); true utilization, idle GPU hours, and GPU-hour gross margins only surface quarterly in earnings or channel checks.",
    "- **All-In Networking, Storage & Egress Bundling (Excluded):** Per-GPU-hour headline rates exclude InfiniBand/RoCE fabric, NVMe storage, egress fees, and managed Slurm/Kubernetes attach that drive realized neocloud ARPU.",
    "- **Financing Cost & Depreciation Spreads (Not Modeled):** Spot rental rates alone do not show neocloud ROIC without pairing against GPU-backed SPV debt coupons, power/PUE costs, and depreciation schedules (cross-check `ai-credit` for funding stress).",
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
    lambda_data: dict[str, Any],
    runpod: dict[str, dict[str, float | None]],
    vast: dict[str, dict[str, Any]],
) -> list[dict[str, str]]:
    lam_od = lambda_data.get("on_demand", {})
    provider_rows: list[dict[str, str]] = []
    for gpu in ["B300", "B200", "H200 SXM", "H100 SXM", "H100 PCIe", "A100 SXM", "L40S"]:
        nb = nebius.get(gpu, {})
        cw = coreweave.get(gpu, {})
        lam_px = lam_od.get(gpu)
        rp = runpod.get(gpu, {})
        va = vast.get(gpu, {})
        if not nb and not cw and lam_px is None and not rp and not va:
            continue
        nb_od = f"**${nb['on_demand']:.2f}**" if nb.get("on_demand") is not None else "—"
        if cw.get("on_demand") is not None:
            cw_str = f"${cw['on_demand']:.2f}" + (f" (${cw['spot']:.2f})" if cw.get("spot") is not None else "")
        elif cw.get("spot") is not None:
            cw_str = f"— (${cw['spot']:.2f} spot)"
        else:
            cw_str = "—"
        if va:
            va_px = f"**${va['median']:.2f}** (${va['min']:.2f})"
            va_cnt = f"{va['avail_gpus']:,} ({va['offers']})"
        else:
            va_px = "—"
            va_cnt = "—"
        provider_rows.append(
            {
                "gpu": gpu,
                "nb_od": nb_od,
                "cw_str": cw_str,
                "lam_str": _fmt_px(lam_px),
                "rp_sec": _fmt_px(rp.get("secure")),
                "va_px": va_px,
                "va_cnt": va_cnt,
            }
        )
    return provider_rows


def _build_reserved_lines(
    coreweave: dict[str, dict[str, float | None]],
    lambda_data: dict[str, Any],
) -> list[str]:
    lam_res = lambda_data.get("reserved", {})
    gb200 = coreweave.get("GB200 NVL72", {})
    gb300 = coreweave.get("GB300 NVL72", {})
    res_lines: list[str] = []
    if gb200:
        od_s = f"**${gb200['on_demand']:.2f}/GPU-hr** OD" if gb200.get("on_demand") else "Contact sales OD"
        sp_s = f"**${gb200['spot']:.2f}/GPU-hr** Spot" if gb200.get("spot") else ""
        res_lines.append(f"- **CoreWeave `GB200 NVL72` (per GPU):** {od_s}" + (f" · {sp_s}" if sp_s else ""))
    if gb300 and gb300.get("spot"):
        res_lines.append(f"- **CoreWeave `GB300 NVL72` (per GPU):** Contact sales OD · **${gb300['spot']:.2f}/GPU-hr** Spot")
    for gpu_k in ["B200", "H100 SXM"]:
        tiers = lam_res.get(gpu_k, [])
        if tiers:
            tier_str = " · ".join(f"{t['gpus']} GPUs: **{t['price']}**" for t in tiers)
            res_lines.append(f"- **Lambda Reserved `{gpu_k}` (2w–1yr):** {tier_str}")
    return res_lines


def _build_pricing_signals(
    nebius: dict[str, dict[str, float | None]],
    coreweave: dict[str, dict[str, float | None]],
    vast: dict[str, dict[str, Any]],
    gloom_index: dict[str, dict[str, Any]],
) -> list[str]:
    signals: list[str] = []
    for gpu in ["B300", "B200", "H200 SXM", "H100 SXM"]:
        nb_od = nebius.get(gpu, {}).get("on_demand")
        cw_od = coreweave.get(gpu, {}).get("on_demand")
        va_med = vast.get(gpu, {}).get("median")
        mkt_idx = gloom_index.get(gpu, {}).get("latest")
        settle = gloom_index.get(gpu, {}).get("settle_latest")
        parts: list[str] = []
        if nb_od and cw_od:
            parts.append(f"Nebius vs CoreWeave: **{(nb_od / cw_od - 1.0) * 100.0:+.1f}%**")
        if nb_od and mkt_idx:
            parts.append(f"vs Market Index: **{(nb_od / mkt_idx - 1.0) * 100.0:+.1f}%**")
        if settle and mkt_idx:
            parts.append(f"List→Settle: **{(settle / mkt_idx - 1.0) * 100.0:+.1f}%**")
        if nb_od and va_med:
            parts.append(f"Vast spot vs Nebius: **{(va_med / nb_od - 1.0) * 100.0:+.1f}%**")
        if parts:
            signals.append(f"- **{gpu}:** " + " · ".join(parts))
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


def evaluate_gpu_collateral_regime(
    gloom_index: dict[str, dict[str, Any]],
    history_rows: list[dict[str, str]],
    market_rows: list[dict[str, str]],
) -> dict[str, Any]:
    """Classify GPU rental collateral regime per docs/specs/pm-decision-framework.md §4.1."""
    settle_drifts: list[float] = []
    settle_cols = (("settle_b300", "B300"), ("settle_b200", "B200"), ("settle_h100", "H100 SXM"))
    valid_hist_days = sum(1 for r in history_rows if any(parse_float(r.get(c)) for c, _ in settle_cols))
    if valid_hist_days >= 5:
        for col, _lbl in settle_cols:
            d = _pct_col_drift(history_rows, col, min_days=5, max_days=65, target_days=30)
            if d is not None:
                settle_drifts.append(d)
    if not settle_drifts and market_rows:
        for col in ("b300_idx", "b200_idx", "h100_idx"):
            d = _pct_col_drift(market_rows, col, min_days=14, max_days=65, target_days=30)
            if d is not None:
                settle_drifts.append(d)

    lts_vals: list[float] = []
    has_gloom_data = False
    for gpu_key in ("B300", "B200", "H100 SXM"):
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

    if not has_gloom_data and not settle_drifts:
        return {
            "regime": "DATA UNAVAILABLE",
            "detail": "Freeze new ai_neocloud adds (fail-closed) — Gloom index/settle and history drifts unavailable.",
            "impaired": False,
            "worst_drift_pct": None,
            "worst_lts_pct": None,
        }

    parts: list[str] = []
    if worst_drift is not None:
        parts.append(f"worst ~30D drift {worst_drift:+.1f}%")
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
        }
    if (worst_drift is not None and worst_drift <= -5.0) or (worst_lts is not None and worst_lts <= -20.0):
        return {
            "regime": "SOFTENING — WATCH",
            "detail": f"Collateral softening ({metric_s}); watch -8% drift / -30% List→Settle impairment threshold.",
            "impaired": False,
            "worst_drift_pct": worst_drift,
            "worst_lts_pct": worst_lts,
        }
    return {
        "regime": "STABLE / FIRM",
        "detail": f"No collateral impairment detected ({metric_s}).",
        "impaired": False,
        "worst_drift_pct": worst_drift,
        "worst_lts_pct": worst_lts,
    }


def _derive_default_feed_states(
    nebius: dict[str, Any],
    coreweave: dict[str, Any],
    lambda_data: dict[str, Any],
    runpod: dict[str, Any],
    vast: dict[str, Any],
    gloom_index: dict[str, Any],
    news: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    return {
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
        "lambda": make_feed_state(
            "Lambda (`lambda.ai/pricing`)",
            "ok" if (lambda_data.get("on_demand") or lambda_data.get("reserved")) else "unavailable",
            detail=f"{len(lambda_data.get('on_demand') or {})} OD" if lambda_data.get("on_demand") else "",
            reason="" if (lambda_data.get("on_demand") or lambda_data.get("reserved")) else "unavailable",
        ),
        "runpod": make_feed_state(
            "RunPod (`GraphQL`)",
            "ok" if runpod else "unavailable",
            detail=f"{len(runpod)} GPU types" if runpod else "",
            reason="" if runpod else "unavailable",
        ),
        "vast": make_feed_state(
            "Vast.ai (`Spot Bundles`)",
            "ok" if vast else "unavailable",
            detail=f"{len(vast)} GPU groups" if vast else "",
            reason="" if vast else "unavailable",
        ),
        "gpu_news": make_feed_state(
            "Google News RSS (`GPU Pricing`)",
            "ok" if news else "degraded",
            detail=f"{len(news)} headlines" if news else "",
            reason="" if news else "no_matching_headlines",
        ),
    }


def build_markdown(
    nebius: dict[str, dict[str, float | None]],
    coreweave: dict[str, dict[str, float | None]],
    lambda_data: dict[str, Any],
    runpod: dict[str, dict[str, float | None]],
    vast: dict[str, dict[str, Any]],
    gloom_index: dict[str, dict[str, Any]],
    gloom_overview: list[dict[str, Any]],
    market_rows: list[dict[str, str]],
    news: list[dict[str, Any]],
    history_rows: list[dict[str, str]],
    now_utc: dt.datetime,
    chart_url: str | None = None,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> str:
    now_hkt = now_utc.astimezone(HKT)
    collateral = evaluate_gpu_collateral_regime(gloom_index, history_rows, market_rows)
    resolved_states = (
        feed_states
        if feed_states is not None
        else _derive_default_feed_states(nebius, coreweave, lambda_data, runpod, vast, gloom_index, news)
    )
    provenance_md = render_feed_provenance_markdown(
        resolved_states,
        preferred_order=FEED_PROVENANCE_ORDER,
        heading="### Feed Provenance & Health",
    ).strip()
    overview_rows = [
        {
            "gpu": row["gpu"],
            "tier": row["tier"],
            "dec25_str": _fmt_px(row["dec25"]),
            "now": row["now"],
            "yoy_str": f"**{row['yoy']:+.1f}%**" if row["yoy"] is not None else "—",
        }
        for row in gloom_overview
    ]
    news_items = [
        {
            "title": item["title"],
            "link": item["link"],
            "source": item["source"],
            "ts": item["published"].astimezone(HKT).strftime("%b %d %H:%M HKT") if item["published"] else "",
        }
        for item in news
    ]
    return render_template(
        "gpu_rent_report.md.j2",
        now_hkt_str=now_hkt.strftime("%Y-%m-%d %H:%M HKT"),
        collateral=collateral,
        provenance_md=provenance_md,
        chart_url=chart_url,
        market_rows_count=len(market_rows),
        history_rows_count=len(history_rows),
        gloom_rows=_build_gloom_index_rows(gloom_index, nebius),
        provider_rows=_build_provider_rows(nebius, coreweave, lambda_data, runpod, vast),
        res_lines=_build_reserved_lines(coreweave, lambda_data),
        overview_rows=overview_rows,
        signals=_build_pricing_signals(nebius, coreweave, vast, gloom_index),
        news_items=news_items,
        coverage_boundary=COVERAGE_BOUNDARY,
    )


def send_webhook(webhook_url: str, markdown: str) -> None:
    _common_send_webhook(webhook_url, markdown, user_agent=USER_AGENT, timeout=15, max_chars=1900)


def main() -> int:
    parser = argparse.ArgumentParser(description="Daily cloud GPU rental pricing monitor")
    parser.add_argument("--output", "-o", help="Write markdown report to file")
    parser.add_argument("--history", default="data/gpu-rent-history.csv", help="Provider CSV history file path")
    parser.add_argument("--market-index", default="data/gpu-market-index.csv", help="Public GPU market index CSV path")
    parser.add_argument("--chart", default="data/gpu-rent-trend.svg", help="Output SVG trend chart path")
    parser.add_argument("--chart-url", default="", help="Optional raw GitHub URL for embedding the SVG chart")
    args = parser.parse_args()

    now_utc = dt.datetime.now(dt.timezone.utc)
    hkt = dt.timezone(dt.timedelta(hours=8))
    date_str = now_utc.astimezone(hkt).date().isoformat()

    def _wrap(fn: Any, *fn_args: Any, **fn_kwargs: Any) -> Any:
        def _call() -> tuple[Any, dict[str, dict[str, Any]]]:
            fs: dict[str, dict[str, Any]] = {}
            return fn(*fn_args, feed_states=fs, **fn_kwargs), fs
        return _call

    def _fetch_gloom_pair() -> tuple[tuple[dict[str, dict[str, Any]], list[dict[str, Any]]], dict[str, dict[str, Any]]]:
        fs: dict[str, dict[str, Any]] = {}
        return (fetch_gloom_gpu_index(feed_states=fs), fetch_gloom_overview()), fs

    fetched = run_parallel(
        {
            "nebius": _wrap(fetch_nebius_prices),
            "coreweave": _wrap(fetch_coreweave_prices),
            "lambda_data": _wrap(fetch_lambda_prices),
            "runpod": _wrap(fetch_runpod_prices),
            "vast": _wrap(fetch_vast_spot_prices),
            "gloom": _fetch_gloom_pair,
            "news": _wrap(fetch_gpu_pricing_news, limit=5),
        },
        max_workers=7,
    )
    nebius, fs_nb = fetched["nebius"]
    coreweave, fs_cw = fetched["coreweave"]
    lambda_data, fs_lam = fetched["lambda_data"]
    runpod, fs_rp = fetched["runpod"]
    vast, fs_va = fetched["vast"]
    (gloom_index, gloom_overview), fs_gl = fetched["gloom"]
    news, fs_news = fetched["news"]
    feed_states: dict[str, dict[str, Any]] = {}
    for sub in (fs_nb, fs_cw, fs_lam, fs_rp, fs_va, fs_gl, fs_news):
        feed_states.update(sub)

    history_rows = update_history_csv(
        Path(args.history), date_str, nebius, coreweave, lambda_data, runpod, vast, gloom_index
    )
    market_rows = update_market_index_csv(Path(args.market_index), date_str, gloom_index)
    generate_trend_svg(market_rows, nebius, Path(args.chart))

    chart_url = args.chart_url.strip() or None
    if chart_url:
        sep = "&" if "?" in chart_url else "?"
        chart_url = f"{chart_url}{sep}v={date_str}"

    md = build_markdown(
        nebius,
        coreweave,
        lambda_data,
        runpod,
        vast,
        gloom_index,
        gloom_overview,
        market_rows,
        news,
        history_rows,
        now_utc,
        chart_url=chart_url,
        feed_states=feed_states,
    )

    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(md)
    else:
        print(md)

    webhook_url = os.getenv("ALERT_WEBHOOK_URL", "").strip()
    if webhook_url:
        try:
            send_webhook(webhook_url, md)
        except Exception as exc:
            print(f"[warn] Webhook delivery failed: {exc}", file=sys.stderr)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
