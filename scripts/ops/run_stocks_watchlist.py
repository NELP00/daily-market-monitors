#!/usr/bin/env python3
"""Run scripts/monitors/monitor_stock.py for each target in data/watchlist.json and publish reports."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts.common.models import WatchlistItem


def load_watchlist(watchlist_path: Path) -> list[dict[str, object]]:
    """Load and validate watchlist entries from JSON."""
    data = json.loads(watchlist_path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError(f"Expected list in {watchlist_path}")
    return [WatchlistItem.model_validate(item).model_dump() for item in data]


def select_watchlist_targets(
    watchlist: list[dict[str, object]],
    only_ticker: str = "",
) -> list[dict[str, object]]:
    """Filter validated watchlist items by optional single-ticker override."""
    only = only_ticker.strip().upper()
    return [w for w in watchlist if not only or str(w.get("ticker", "")).strip().upper() == only]


def build_stock_monitor_env(
    item: dict[str, object],
    base_env: dict[str, str] | None = None,
) -> dict[str, str]:
    """Construct the subprocess environment for running monitor_stock.py on one ticker."""
    ticker = str(item.get("ticker", "")).strip().upper()
    company = str(item.get("companyName") or ticker).strip()
    cik = str(item.get("cik") or "").strip()
    env = dict(base_env if base_env is not None else os.environ)
    env["MONITOR_TICKER"] = ticker
    env["COMPANY_NAME"] = company
    env["SEC_CIK"] = cik
    env["NEWS_LOOKBACK_HOURS"] = "36"
    return env


def _find_or_create_issue(
    ticker: str,
    company: str,
    env: dict[str, str],
) -> str:
    issue_title = f"{ticker} Daily News & Catalyst Monitor"
    issues_raw = subprocess.check_output(
        ["gh", "issue", "list", "--state", "open", "--limit", "100", "--json", "number,title"],
        env=env,
        text=True,
    )
    issues = json.loads(issues_raw)
    matches = sorted(i["number"] for i in issues if i["title"] == issue_title)
    if matches:
        return str(matches[0])

    body = (
        f"Automated daily briefing thread for **{ticker} ({company})** "
        "price, positioning, options flow, sentiment, SEC EDGAR filings, and news catalysts. "
        "Subscribe to this issue to receive daily notifications at 6:45 AM HKT."
    )
    url = subprocess.check_output(
        ["gh", "issue", "create", "--title", issue_title, "--body", body],
        env=env,
        text=True,
    ).strip()
    return url.rstrip("/").split("/")[-1]


def run_ticker_pipeline(
    item: dict[str, object],
    *,
    history_csv: str,
    repo: str,
    summary_path: str = "",
    py_exe: str = sys.executable,
    base_env: dict[str, str] | None = None,
    runner: Callable[..., Any] = subprocess.run,
    issue_resolver: Callable[[str, str, dict[str, str]], str] = _find_or_create_issue,
) -> str:
    """Execute monitor_stock.py, post the rolling GitHub Issue comment, and publish one ticker report."""
    ticker = str(item.get("ticker", "")).strip().upper()
    company = str(item.get("companyName") or ticker).strip()
    out_file = f"{ticker.lower()}-digest.md"

    print(f"=== Running monitor for {ticker} ({company}) ===", flush=True)
    env = build_stock_monitor_env(item, base_env=base_env)

    runner(
        [
            py_exe,
            "scripts/monitors/monitor_stock.py",
            "--output",
            out_file,
            "--history-csv",
            history_csv,
        ],
        env=env,
        check=True,
    )

    if summary_path:
        digest_text = Path(out_file).read_text(encoding="utf-8")
        with open(summary_path, "a", encoding="utf-8") as sf:
            sf.write(digest_text + "\n")

    issue_num = issue_resolver(ticker, company, env)
    runner(
        ["gh", "issue", "comment", issue_num, "--body-file", out_file],
        env=env,
        check=True,
    )
    runner(
        [
            py_exe,
            "scripts/ops/publish_report.py",
            "--id",
            ticker.lower(),
            "--input",
            out_file,
            "--issue-number",
            issue_num,
            "--repo",
            repo,
        ],
        env=env,
        check=True,
    )
    print(f"Posted {ticker} briefing to Issue #{issue_num} and data/reports/{ticker.lower()}.md", flush=True)
    return issue_num


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--watchlist", default="data/watchlist.json", help="Path to watchlist JSON")
    parser.add_argument("--history-csv", default="data/stocks-history.csv", help="Path to stocks history CSV")
    parser.add_argument("--only-ticker", default="", help="Optional single ticker override")
    parser.add_argument("--repo", default="", help="owner/repo (defaults to GITHUB_REPOSITORY)")
    args = parser.parse_args(argv)

    only = (args.only_ticker or os.getenv("ONLY_TICKER") or "").strip().upper()
    repo = (args.repo or os.getenv("GITHUB_REPOSITORY") or "NELP00/daily-market-monitors").strip()
    watchlist = load_watchlist(Path(args.watchlist))

    targets = select_watchlist_targets(watchlist, only)
    if not targets:
        print(f"No matching ticker found in {args.watchlist} for '{only}'")
        return 0

    summary_path = os.getenv("GITHUB_STEP_SUMMARY", "")
    for item in targets:
        run_ticker_pipeline(
            item,
            history_csv=args.history_csv,
            repo=repo,
            summary_path=summary_path,
            py_exe=sys.executable,
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
