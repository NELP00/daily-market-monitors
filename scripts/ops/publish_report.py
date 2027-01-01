#!/usr/bin/env python3
"""Save a monitor's latest Markdown briefing into data/reports/<id>.md and update data/reports/index.json."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts.common.core_analysis.models import ReportIndexEntry


def publish_report(
    monitor_id: str,
    input_path: Path,
    *,
    reports_dir: Path = Path("data/reports"),
    issue_number: int = 0,
    repo: str = "NELP00/daily-market-monitors",
    updated_at: str = "",
) -> ReportIndexEntry:
    """Publish a Markdown briefing to reports_dir/<id>.md and update reports_dir/index.json."""
    mon_id = monitor_id.strip().lower()
    reports_dir.mkdir(parents=True, exist_ok=True)

    md_text = input_path.read_text(encoding="utf-8")
    (reports_dir / f"{mon_id}.md").write_text(md_text, encoding="utf-8")

    index_path = reports_dir / "index.json"
    index: dict[str, Any] = {}
    if index_path.exists():
        try:
            loaded = json.loads(index_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                index = loaded
            else:
                print(f"[warn] Expected JSON object in {index_path}; resetting index", file=sys.stderr)
        except Exception as exc:
            print(f"[warn] Failed to parse existing {index_path}: {exc}; resetting index", file=sys.stderr)
            index = {}

    ts = updated_at.strip() or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    raw_existing = index.get(mon_id)
    existing: dict[str, Any] = raw_existing if isinstance(raw_existing, dict) else {}
    issue_num = int(issue_number or existing.get("issueNumber") or 0)
    issue_url = (
        f"https://github.com/{repo}/issues/{issue_num}"
        if issue_num
        else f"https://github.com/{repo}/issues"
    )

    entry = ReportIndexEntry(
        issueNumber=issue_num,
        issueUrl=issue_url,
        updatedAt=ts,
    )
    index[mon_id] = entry.model_dump()
    index_path.write_text(json.dumps(index, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return entry


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Publish latest monitor report to data/reports/")
    ap.add_argument("--id", required=True, help="Monitor ID (e.g. nbis, gpu-rent, fedwatch, ai-credit)")
    ap.add_argument("--input", required=True, help="Path to generated markdown file")
    ap.add_argument("--issue-number", type=int, default=0, help="GitHub Issue number")
    ap.add_argument("--repo", default="NELP00/daily-market-monitors", help="owner/repo")
    ap.add_argument("--updated-at", default="", help="ISO-8601 UTC timestamp (defaults to now)")
    args = ap.parse_args(argv)

    mon_id = args.id.strip().lower()
    entry = publish_report(
        mon_id,
        Path(args.input),
        issue_number=args.issue_number,
        repo=args.repo,
        updated_at=args.updated_at,
    )
    print(f"Published data/reports/{mon_id}.md (issue #{entry.issueNumber})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
