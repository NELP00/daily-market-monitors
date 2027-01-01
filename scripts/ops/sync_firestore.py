#!/usr/bin/env python3
"""Sync daily monitor CSVs, SVGs, and reports with Cloud Run / Firestore (stdlib-only)."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

DEFAULT_DASHBOARD_URL = "https://daily-market-monitors.cloud.run"
CSV_FILE_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,60}\.csv$")
SVG_FILE_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,60}\.svg$")
REPORT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,30}$")


def _http_json(
    url: str,
    *,
    method: str = "GET",
    token: str,
    payload: dict[str, Any] | None = None,
    timeout: int = 30,
) -> dict[str, Any]:
    headers = {
        "Authorization": f"Bearer {token}",
        "User-Agent": "daily-market-monitors-sync/1.0",
    }
    data: bytes | None = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            parsed = json.loads(raw) if raw.strip() else {}
            if not isinstance(parsed, dict):
                raise ValueError(f"Expected JSON object from {url}")
            return parsed
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "ignore")[:240]
        raise RuntimeError(f"{method} {url} failed: HTTP {exc.code} {body}") from exc


def pull_csvs(
    *,
    dashboard_url: str,
    token: str,
    data_dir: Path = Path("data"),
) -> int:
    """Download prior history CSVs from Cloud Run / Firestore into data_dir."""
    base = dashboard_url.rstrip("/")
    resp = _http_json(f"{base}/internal/sync/export", method="GET", token=token)
    csvs = resp.get("csvs") or {}
    if not isinstance(csvs, dict):
        raise ValueError("Invalid export payload: 'csvs' must be an object")
    data_dir.mkdir(parents=True, exist_ok=True)
    count = 0
    for name, content in csvs.items():
        if not CSV_FILE_RE.match(name):
            continue
        if isinstance(content, str):
            (data_dir / name).write_text(content, encoding="utf-8")
            count += 1
    print(f"Pulled {count} CSV file(s) from Firestore into {data_dir}/", flush=True)
    return count


def collect_artifacts(data_dir: Path = Path("data")) -> dict[str, Any]:
    """Collect regex-validated CSVs, SVGs, reports, and index.json from data_dir."""
    csvs: dict[str, str] = {}
    charts: dict[str, str] = {}
    if data_dir.exists():
        for p in sorted(data_dir.iterdir()):
            if not p.is_file():
                continue
            if CSV_FILE_RE.match(p.name):
                csvs[p.name] = p.read_text(encoding="utf-8")
            elif SVG_FILE_RE.match(p.name):
                charts[p.name] = p.read_text(encoding="utf-8")

    reports: dict[str, dict[str, str]] = {}
    reports_index: dict[str, Any] = {}
    reports_dir = data_dir / "reports"
    if reports_dir.exists():
        idx_path = reports_dir / "index.json"
        if idx_path.exists():
            parsed = json.loads(idx_path.read_text(encoding="utf-8"))
            if isinstance(parsed, dict):
                reports_index = parsed
        for md_path in sorted(reports_dir.glob("*.md")):
            mon_id = md_path.stem.lower()
            if not REPORT_ID_RE.match(mon_id):
                continue
            meta = reports_index.get(mon_id) if isinstance(reports_index.get(mon_id), dict) else {}
            updated_at = str((meta or {}).get("updatedAt") or "")
            entry: dict[str, str] = {"markdown": md_path.read_text(encoding="utf-8")}
            if updated_at:
                entry["updatedAt"] = updated_at
            reports[mon_id] = entry

    return {
        "csvs": csvs,
        "charts": charts,
        "reports": reports,
        "reportsIndex": reports_index,
        "mergeIndex": True,
    }


def push_artifacts(
    *,
    dashboard_url: str,
    token: str,
    data_dir: Path = Path("data"),
    merge_index: bool = True,
) -> dict[str, Any]:
    """Upload updated CSVs, SVGs, reports, and index one request per artifact to avoid batch-size limits."""
    collected = collect_artifacts(data_dir)
    if (
        not collected["csvs"]
        and not collected["charts"]
        and not collected["reports"]
        and not collected["reportsIndex"]
    ):
        print("No artifacts found to push.", flush=True)
        return {"ok": True, "written": {"csvs": 0, "charts": 0, "reports": 0, "index": False}}

    url = f"{dashboard_url.rstrip('/')}/internal/sync/ingest"
    totals: dict[str, Any] = {"csvs": 0, "charts": 0, "reports": 0, "index": False}
    last_updated_at = ""

    batches: list[dict[str, Any]] = []
    for name, content in collected["csvs"].items():
        batches.append({"csvs": {name: content}})
    for name, content in collected["charts"].items():
        batches.append({"charts": {name: content}})
    for mon_id, entry in collected["reports"].items():
        batches.append({"reports": {mon_id: entry}})
    if collected["reportsIndex"]:
        batches.append({"reportsIndex": collected["reportsIndex"], "mergeIndex": merge_index})

    for payload in batches:
        resp = _http_json(url, method="POST", token=token, payload=payload, timeout=60)
        written = resp.get("written") or {}
        if isinstance(written, dict):
            totals["csvs"] += int(written.get("csvs", 0))
            totals["charts"] += int(written.get("charts", 0))
            totals["reports"] += int(written.get("reports", 0))
            if written.get("index"):
                totals["index"] = True
        if resp.get("updatedAt"):
            last_updated_at = str(resp["updatedAt"])

    print(f"Pushed artifacts to Firestore ({len(batches)} request(s)): {totals}", flush=True)
    return {"ok": True, "written": totals, "requests": len(batches), "updatedAt": last_updated_at}


def format_short_comment(
    label: str,
    digest_path: Path | None = None,
    *,
    dashboard_url: str = DEFAULT_DASHBOARD_URL,
) -> str:
    """Build a concise GitHub Issue pointer without publishing full report data to GitHub."""
    date_note = ""
    if digest_path is not None and digest_path.exists():
        first_chunk = digest_path.read_text(encoding="utf-8")[:400]
        m_date = re.search(r"(20\d{2}-\d{2}-\d{2})", first_chunk)
        if m_date:
            date_note = f" _({m_date.group(1)})_"
    clean_url = dashboard_url.rstrip("/")
    return (
        f"**Daily Monitor Updated — {label}**{date_note}\n\n"
        f"Full briefing, trend charts, and history CSVs are stored outside Git and available on the dashboard:\n"
        f"- {clean_url}\n"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    for name in ("pull", "push"):
        sp = sub.add_parser(name)
        sp.add_argument("--data-dir", default="data", help="Local data directory (default: data)")
        sp.add_argument(
            "--dashboard-url",
            default=os.getenv("DASHBOARD_URL", DEFAULT_DASHBOARD_URL),
            help="Cloud Run dashboard base URL",
        )
        if name == "push":
            sp.add_argument("--replace-index", action="store_true", help="Replace reports_index instead of merging")

    sp_short = sub.add_parser("short-comment")
    sp_short.add_argument("--label", required=True, help="Monitor label or ticker")
    sp_short.add_argument("--digest", default="", help="Optional digest Markdown path to read date stamp")
    sp_short.add_argument(
        "--dashboard-url",
        default=os.getenv("DASHBOARD_URL", DEFAULT_DASHBOARD_URL),
    )

    args = parser.parse_args(argv)
    if args.command == "short-comment":
        digest = Path(args.digest) if args.digest else None
        sys.stdout.write(format_short_comment(args.label, digest, dashboard_url=args.dashboard_url))
        return 0

    token = os.getenv("MONITOR_INGEST_TOKEN", "").strip()
    if not token:
        print("Error: MONITOR_INGEST_TOKEN environment variable is required.", file=sys.stderr)
        return 1

    if args.command == "pull":
        pull_csvs(dashboard_url=args.dashboard_url, token=token, data_dir=Path(args.data_dir))
    else:
        push_artifacts(
            dashboard_url=args.dashboard_url,
            token=token,
            data_dir=Path(args.data_dir),
            merge_index=not args.replace_index,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
