"""Threat-telemetry analyzers & fetchers (CISA KEV, Ransomware.live, SEC EFTS 8-K) for Cybersecurity Monitor.

Extracted from ``scripts/monitors/monitor_cybersecurity.py`` for Single Responsibility (SRP)
and Dependency Inversion (DIP): HTTP transport, User-Agent strings, and CSV cache upsert are
injected via ``CyberThreatsDeps`` so this module has zero circular imports back into the monitor.
"""

from __future__ import annotations

import csv
import datetime as dt
import json
import re
import sys
import time
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class CyberThreatsDeps:
    """Injected transport and persistence helpers keeping threat telemetry acyclic."""

    http_get: Callable[..., bytes]
    api_user_agent: str
    sec_user_agent: str
    upsert_rows: Callable[..., list[dict[str, str]]]


CISA_KEV_URL = "https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json"
SEC_EFTS_URL = "https://efts.sec.gov/LATEST/search-index"
RANSOMWARE_MONTH_URL = "https://api.ransomware.live/v2/victims/{year}/{month:02d}"

# KEV vendorProject regex -> (ticker tag, is covered by the 14-stock universe)
TRACKED_VENDORS: list[tuple[str, str, bool]] = [
    (r"palo alto", "PANW", True),
    (r"fortinet", "FTNT", True),
    (r"check point", "CHKP", True),
    (r"crowdstrike", "CRWD", True),
    (r"zscaler", "ZS", True),
    (r"cloudflare", "NET", True),
    (r"netskope", "NTSK", True),
    (r"okta", "OKTA", True),
    (r"sailpoint", "SAIL", True),
    (r"rubrik", "RBRK", True),
    (r"varonis", "VRNS", True),
    (r"sentinelone", "S", True),
    (r"qualys", "QLYS", True),
    (r"tenable", "TENB", True),
    (r"cisco", "CSCO", False),
    (r"microsoft", "MSFT", False),
    (r"^f5\b", "FFIV", False),
    (r"juniper", "HPE (Juniper)", False),
    (r"ivanti", "Ivanti (Private)", False),
    (r"citrix", "Citrix (Private)", False),
    (r"sonicwall", "SonicWall (Private)", False),
    (r"vmware|broadcom", "AVGO (VMware)", False),
]

# Internet-facing perimeter vendors: exploitation waves here drive firewall-refresh / SASE-displacement narratives
EDGE_VENDOR_RE = re.compile(
    r"fortinet|palo alto|cisco|ivanti|citrix|sonicwall|^f5\b|juniper|check point|zyxel|watchguard|sophos|"
    r"barracuda|array networks|versa|netscaler|pulse secure|forcepoint|sangfor",
    re.I,
)

RANSOM_CACHE_COLUMNS = ["month", "victims", "us_victims", "fetched_at"]


def _months_back(ref_date: dt.date, n: int) -> list[str]:
    """Return n YYYY-MM keys ending at ref_date's month (oldest first)."""
    out: list[str] = []
    y, m = ref_date.year, ref_date.month
    for _ in range(n):
        out.append(f"{y:04d}-{m:02d}")
        m -= 1
        if m == 0:
            m, y = 12, y - 1
    out.reverse()
    return out


def _tracked_vendor(vendor: str) -> tuple[str, bool] | None:
    vl = vendor.lower().strip()
    for pattern, tag, covered in TRACKED_VENDORS:
        if re.search(pattern, vl):
            return tag, covered
    return None


def analyze_cisa_kev(vulns: list[dict[str, Any]], ref_date: dt.date) -> dict[str, Any]:
    """KEV velocity (raw & batch-adjusted), fresh vs. backlog, edge share, ransomware & vendor attack surface.

    Windows: 7D = last 7 days, 30D = last 30 days (inclusive of today). Baseline = trailing 12 *completed*
    calendar months (current partial month excluded), scaled to a 30-day window.
    """
    months = _months_back(ref_date, 13)  # 12 completed + current
    baseline_months = months[:-1]
    monthly_counts = {mk: 0 for mk in months}
    monthly_clusters: dict[str, set[tuple[str, str]]] = {mk: set() for mk in months}

    v7: list[dict[str, Any]] = []
    v30: list[dict[str, Any]] = []
    surface: dict[str, dict[str, Any]] = {}

    for v in vulns:
        d_raw = str(v.get("dateAdded") or "")[:10]
        try:
            d_obj = dt.date.fromisoformat(d_raw)
        except ValueError:
            continue
        delta = (ref_date - d_obj).days
        vendor = str(v.get("vendorProject") or "Unknown").strip()
        if 0 <= delta < 7:
            v7.append(v)
        if 0 <= delta < 30:
            v30.append(v)
        mk = d_raw[:7]
        if mk in monthly_counts:
            monthly_counts[mk] += 1
            monthly_clusters[mk].add((d_raw, vendor.lower()))
        tv = _tracked_vendor(vendor)
        if tv and 0 <= delta < 365:
            tag, covered = tv
            s = surface.setdefault(tag, {"ticker": tag, "covered": covered, "c30": 0, "c90": 0, "c365": 0, "last_date": "", "last_cve": "", "last_product": ""})
            s["c365"] += 1
            if delta < 90:
                s["c90"] += 1
            if delta < 30:
                s["c30"] += 1
            if d_raw > s["last_date"]:
                s["last_date"], s["last_cve"], s["last_product"] = d_raw, str(v.get("cveID") or ""), str(v.get("product") or "")

    base_counts = [monthly_counts[mk] for mk in baseline_months]
    avg_monthly = round(sum(base_counts) / len(base_counts), 1) if base_counts else 0.0
    window_scale = 30.0 / 30.44
    velocity_ratio = round(len(v30) / (avg_monthly * window_scale), 2) if avg_monthly > 0 else 1.0

    clusters_30 = {(str(v.get("dateAdded") or "")[:10], str(v.get("vendorProject") or "").strip().lower()) for v in v30}
    base_clusters = [len(monthly_clusters[mk]) for mk in baseline_months]
    avg_clusters = round(sum(base_clusters) / len(base_clusters), 1) if base_clusters else 0.0
    cluster_velocity = round(len(clusters_30) / (avg_clusters * window_scale), 2) if avg_clusters > 0 else 1.0

    def cve_year(v: dict[str, Any]) -> int | None:
        m = re.match(r"CVE-(\d{4})-", str(v.get("cveID") or ""))
        return int(m.group(1)) if m else None

    fresh_30d = sum(1 for v in v30 if (y := cve_year(v)) is not None and y >= ref_date.year - 1)
    edge_30d = sum(1 for v in v30 if EDGE_VENDOR_RE.search(str(v.get("vendorProject") or "")))
    ransom_30d = sum(1 for v in v30 if str(v.get("knownRansomwareCampaignUse") or "").lower() == "known")

    vendor_counts: dict[str, int] = {}
    cyber_vendor_hits: list[dict[str, str]] = []
    for v in v30:
        vp = str(v.get("vendorProject") or "Unknown").strip()
        vendor_counts[vp] = vendor_counts.get(vp, 0) + 1
        tv = _tracked_vendor(vp)
        if tv:
            cyber_vendor_hits.append(
                {
                    "date": str(v.get("dateAdded") or "")[:10],
                    "cve": str(v.get("cveID") or ""),
                    "vendor": vp,
                    "product": str(v.get("product") or ""),
                    "ticker": tv[0],
                    "covered": "yes" if tv[1] else "no",
                    "ransomware": str(v.get("knownRansomwareCampaignUse") or "Unknown"),
                }
            )
    cyber_vendor_hits.sort(key=lambda h: h["date"], reverse=True)

    return {
        "total": len(vulns),
        "count_7d": len(v7),
        "count_30d": len(v30),
        "avg_monthly_12m": avg_monthly,
        "velocity_ratio": velocity_ratio,
        "clusters_30d": len(clusters_30),
        "avg_clusters_12m": avg_clusters,
        "cluster_velocity": cluster_velocity,
        "fresh_30d": fresh_30d,
        "backlog_30d": len(v30) - fresh_30d,
        "edge_30d": edge_30d,
        "ransom_30d": ransom_30d,
        "monthly_series": [(mk, monthly_counts[mk]) for mk in months[1:]],
        "top_vendors": sorted(vendor_counts.items(), key=lambda x: (-x[1], x[0]))[:6],
        "cyber_vendor_hits": cyber_vendor_hits,
        "vendor_surface": sorted(surface.values(), key=lambda s: (-s["c90"], -s["c365"], s["ticker"])),
        "recent_kevs": sorted(v30, key=lambda x: str(x.get("dateAdded") or ""), reverse=True)[:5],
    }


def fetch_cisa_kev(ref_date: dt.date, *, deps: CyberThreatsDeps) -> dict[str, Any] | None:
    """Fetch official CISA KEV JSON catalog and compute threat velocity telemetry."""
    try:
        raw = json.loads(deps.http_get(CISA_KEV_URL, timeout=25).decode("utf-8"))
        res = analyze_cisa_kev(raw.get("vulnerabilities") or [], ref_date)
        res["released"] = str(raw.get("dateReleased") or "")[:10]
        return res
    except Exception as exc:
        print(f"[warn] CISA KEV catalog unavailable: {exc}", file=sys.stderr)
        return None


# --------------------------------------------------------------------------------------
# 3. Ransomware leak-site telemetry (ransomware.live)
# --------------------------------------------------------------------------------------
def _dedupe_victims(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[tuple[str, str]] = set()
    out: list[dict[str, Any]] = []
    for r in records:
        k = (str(r.get("victim") or "").strip().lower(), str(r.get("group") or "").strip().lower())
        if not k[0] or k in seen:
            continue
        seen.add(k)
        out.append(r)
    return out


def analyze_ransomware(records: list[dict[str, Any]], monthly_counts: dict[str, int], ref_date: dt.date) -> dict[str, Any]:
    """30D/7D leak-site victim postings (by `discovered`) vs. trailing 12 completed attack-months baseline."""
    recs = _dedupe_victims(records)
    v30: list[dict[str, Any]] = []
    v7 = 0
    for r in recs:
        try:
            d = dt.date.fromisoformat(str(r.get("discovered") or r.get("attackdate") or "")[:10])
        except ValueError:
            continue
        delta = (ref_date - d).days
        if 0 <= delta < 30:
            v30.append(r)
            if delta < 7:
                v7 += 1
    months = _months_back(ref_date, 13)
    base = [monthly_counts[mk] for mk in months[:-1] if monthly_counts.get(mk)]
    avg = round(sum(base) / len(base), 1) if base else 0.0
    velocity = round(len(v30) / (avg * 30.0 / 30.44), 2) if avg > 0 else None
    us = sum(1 for r in v30 if str(r.get("country") or "").upper() == "US")

    def top(field: str, k: int = 4) -> list[tuple[str, int]]:
        c: dict[str, int] = {}
        for r in v30:
            val = str(r.get(field) or "").strip()
            if val and val.lower() not in ("not found", "unknown", "n/a"):
                c[val] = c.get(val, 0) + 1
        return sorted(c.items(), key=lambda x: (-x[1], x[0]))[:k]

    return {
        "count_30d": len(v30),
        "count_7d": v7,
        "avg_monthly_12m": avg,
        "baseline_months": len(base),
        "velocity": velocity,
        "us_share": round(100.0 * us / len(v30), 0) if v30 else None,
        "top_groups": top("group"),
        "top_sectors": top("activity"),
        "monthly_series": [(mk, monthly_counts.get(mk, 0)) for mk in months[1:]],
    }


def _read_ransom_cache(path: Path) -> dict[str, dict[str, str]]:
    if not path or not path.exists():
        return {}
    with path.open("r", encoding="utf-8", newline="") as f:
        return {r["month"]: r for r in csv.DictReader(f) if r.get("month")}


def fetch_ransomware(ref_date: dt.date, cache_path: Path | None, *, deps: CyberThreatsDeps) -> dict[str, Any] | None:
    """Fetch monthly leak-site victims; completed months >3 back are cached in CSV to stay polite to the API."""
    months = _months_back(ref_date, 13)
    refresh = set(months[-3:])
    cache = _read_ransom_cache(cache_path) if cache_path else {}
    recent: list[dict[str, Any]] = []
    for mk in months:
        if mk in cache and mk not in refresh:
            continue
        y, m = int(mk[:4]), int(mk[5:7])
        try:
            data = json.loads(deps.http_get(RANSOMWARE_MONTH_URL.format(year=y, month=m), headers={"User-Agent": deps.api_user_agent}, timeout=40).decode("utf-8"))
            if not isinstance(data, list):
                raise ValueError("unexpected payload")
            uniq = _dedupe_victims(data)
            cache[mk] = {
                "month": mk,
                "victims": str(len(uniq)),
                "us_victims": str(sum(1 for r in uniq if str(r.get("country") or "").upper() == "US")),
                "fetched_at": ref_date.isoformat(),
            }
            if mk in refresh:
                recent.extend(data)
        except Exception as exc:
            print(f"[warn] ransomware.live {mk} unavailable: {exc}", file=sys.stderr)
        time.sleep(1.0)
    if not recent:
        return None
    if cache_path:
        keep = sorted(cache.keys())[-36:]
        deps.upsert_rows(cache_path, RANSOM_CACHE_COLUMNS, [cache[k] for k in keep], ("month",))
    counts = {mk: int(r.get("victims") or 0) for mk, r in cache.items()}
    return analyze_ransomware(recent, counts, ref_date)


# --------------------------------------------------------------------------------------
# 4. SEC EDGAR cyber disclosures
# --------------------------------------------------------------------------------------
def _efts_hits(query: str, forms: str, start: dt.date, end: dt.date, *, deps: CyberThreatsDeps) -> list[dict[str, Any]]:
    q = urllib.parse.urlencode({"q": query, "forms": forms, "dateRange": "custom", "startdt": start.isoformat(), "enddt": end.isoformat()})
    raw = json.loads(
        deps.http_get(f"{SEC_EFTS_URL}?{q}", headers={"User-Agent": deps.sec_user_agent, "Accept": "application/json"}, timeout=18).decode("utf-8")
    )
    return (raw.get("hits") or {}).get("hits") or []


def parse_sec_hits(hits: list[dict[str, Any]], item: str) -> list[dict[str, str]]:
    """Normalize EFTS hits to filings with the requested Item; 8.01 matches must be in the primary 8-K document."""
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for hit in hits:
        src = hit.get("_source") or {}
        items = [str(x).strip() for x in (src.get("items") or [])]
        if item not in items:
            continue
        filename = str(hit.get("_id") or "").split(":", 1)[-1].lower()
        if item == "8.01":
            if "1.05" in items or re.search(r"(?:^|[^a-z])d?ex[-_]?\d|ex99|exhibit", filename):
                continue
        names = src.get("display_names") or []
        company = str(names[0]).strip() if names else "Unknown Issuer"
        adsh = str(src.get("adsh") or "")
        key = adsh or f"{src.get('file_date')}:{company[:35]}"
        if key in seen:
            continue
        seen.add(key)
        tk_m = re.search(r"\(([A-Z.\-]{1,6})(?:,|\))", company)
        ciks = src.get("ciks") or []
        cik_num = str(int(ciks[0])) if ciks and str(ciks[0]).isdigit() else ""
        link = (
            f"https://www.sec.gov/Archives/edgar/data/{cik_num}/{adsh.replace('-', '')}/{adsh}-index.htm"
            if (cik_num and adsh)
            else "https://www.sec.gov/edgar/searchedgar/companysearch"
        )
        out.append(
            {
                "date": str(src.get("file_date") or "")[:10],
                "company": re.sub(r"\s+\(CIK.*$", "", company).strip(),
                "ticker": tk_m.group(1) if tk_m else "",
                "form": str(src.get("form") or "8-K"),
                "item": item,
                "url": link,
            }
        )
    out.sort(key=lambda x: x["date"], reverse=True)
    return out


def fetch_sec_cyber_filings(ref_date: dt.date, lookback_days: int = 90, *, deps: CyberThreatsDeps) -> dict[str, list[dict[str, str]]]:
    """Item 1.05 material incidents (incl. 8-K/A updates) + Item 8.01 voluntary cyber-incident candidates."""
    start = ref_date - dt.timedelta(days=lookback_days)
    res: dict[str, list[dict[str, str]]] = {"item105": [], "item801": []}
    try:
        res["item105"] = parse_sec_hits(_efts_hits('"Item 1.05"', "8-K", start, ref_date, deps=deps), "1.05")
    except Exception as exc:
        print(f"[warn] SEC EDGAR Item 1.05 query unavailable: {exc}", file=sys.stderr)
    time.sleep(0.3)
    try:
        res["item801"] = parse_sec_hits(_efts_hits('"cybersecurity incident" "unauthorized"', "8-K", start, ref_date, deps=deps), "8.01")
    except Exception as exc:
        print(f"[warn] SEC EDGAR Item 8.01 cyber query unavailable: {exc}", file=sys.stderr)
    return res


def _normalize_sec(sec: Any) -> dict[str, list[dict[str, str]]]:
    if isinstance(sec, dict):
        return {"item105": list(sec.get("item105") or []), "item801": list(sec.get("item801") or [])}
    return {"item105": list(sec or []), "item801": []}


def _within(rows: list[dict[str, str]], ref_date: dt.date, days: int) -> list[dict[str, str]]:
    cutoff = (ref_date - dt.timedelta(days=days)).isoformat()
    return [r for r in rows if r.get("date", "") >= cutoff]

