"""Shared rolling GitHub Issue tracking and Actions step-summary helpers (Layer 3 ops)."""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

DEFAULT_DASHBOARD_URL = "https://daily-market-monitors.cloud.run"


def format_short_issue_comment(
    label: str,
    body_file: Path | None = None,
    *,
    dashboard_url: str = DEFAULT_DASHBOARD_URL,
) -> str:
    """Build a short status/link comment without duplicating full reports onto GitHub."""
    date_note = ""
    if body_file is not None and body_file.exists():
        head = body_file.read_text(encoding="utf-8")[:400]
        match = re.search(r"(20\d{2}-\d{2}-\d{2})", head)
        if match:
            date_note = f" _({match.group(1)})_"
    clean_url = dashboard_url.rstrip("/")
    return (
        f"**Daily Monitor Updated — {label}**{date_note}\n\n"
        f"Full briefing, trend charts, and history CSVs are stored outside Git and available on the dashboard:\n"
        f"- {clean_url}\n"
    )


def load_open_issues_map(
    env: dict[str, str],
    *,
    check_output: Callable[..., str] = subprocess.check_output,
) -> dict[str, str]:
    """Fetch open GitHub Issues once and map exact title -> lowest open issue number string."""
    issues_raw = check_output(
        ["gh", "issue", "list", "--state", "open", "--limit", "100", "--json", "number,title"],
        env=env,
        text=True,
    )
    issues = json.loads(issues_raw)
    mapping: dict[str, int] = {}
    for issue in issues:
        title = str(issue.get("title") or "")
        num = int(issue["number"])
        if title and (title not in mapping or num < mapping[title]):
            mapping[title] = num
    return {title: str(num) for title, num in mapping.items()}


class GitHubIssueTracker:
    """Thread-safe rolling GitHub Issue resolver and commenter implementing IssueTracker."""

    def __init__(
        self,
        open_issues: dict[str, str],
        *,
        lock: threading.Lock | None = None,
        runner: Callable[..., Any] = subprocess.run,
        check_output: Callable[..., str] = subprocess.check_output,
        dashboard_url: str = DEFAULT_DASHBOARD_URL,
    ) -> None:
        self.open_issues = open_issues
        self.lock = lock if lock is not None else threading.Lock()
        self._runner = runner
        self._check_output = check_output
        self._dashboard_url = dashboard_url

    def resolve_or_create(self, title: str, body: str, env: dict[str, str]) -> str:
        """Look up an open issue by exact title or create it, caching the resulting issue number."""
        with self.lock:
            if title in self.open_issues:
                return self.open_issues[title]
            url = self._check_output(
                ["gh", "issue", "create", "--title", title, "--body", body],
                env=env,
                text=True,
            ).strip()
            issue_num = url.rstrip("/").split("/")[-1]
            self.open_issues[title] = issue_num
            return issue_num

    def comment(self, issue_number: str, body_file: Path, env: dict[str, str]) -> None:
        """Post a short dashboard-pointer comment onto issue_number via gh CLI."""
        label = body_file.stem.replace("-digest", "") or "monitor"
        short_text = format_short_issue_comment(label, body_file, dashboard_url=self._dashboard_url)
        with tempfile.NamedTemporaryFile("w", suffix=".md", encoding="utf-8", delete=False) as tf:
            tf.write(short_text)
            tmp_path = Path(tf.name)
        try:
            self._runner(
                ["gh", "issue", "comment", issue_number, "--body-file", str(tmp_path)],
                env=env,
                check=True,
            )
        finally:
            tmp_path.unlink(missing_ok=True)


def make_cached_issue_resolver(
    open_issues: dict[str, str],
    *,
    check_output: Callable[..., str] = subprocess.check_output,
    lock: threading.Lock | None = None,
) -> Callable[[str, str, dict[str, str]], str]:
    """Return a stock-ticker issue resolver backed by one pre-fetched open-issues map."""
    tracker = GitHubIssueTracker(open_issues, lock=lock, check_output=check_output)

    def _resolve(ticker: str, company: str, env: dict[str, str]) -> str:
        issue_title = f"{ticker} Daily News & Catalyst Monitor"
        body = (
            f"Automated daily briefing thread for **{ticker} ({company})** "
            "price, positioning, options flow, sentiment, SEC EDGAR filings, and news catalysts. "
            "Subscribe to this issue to receive daily update links."
        )
        return tracker.resolve_or_create(issue_title, body, env)

    return _resolve


def append_step_summary(
    summary_path: str,
    digest_file: Path,
    *,
    lock: threading.Lock | None = None,
) -> None:
    """Append a Markdown digest file to GITHUB_STEP_SUMMARY (optionally serialized by lock)."""
    if not summary_path or not digest_file.exists():
        return
    text = digest_file.read_text(encoding="utf-8")
    if lock is not None:
        with lock:
            with open(summary_path, "a", encoding="utf-8") as sf:
                sf.write(text + "\n")
    else:
        with open(summary_path, "a", encoding="utf-8") as sf:
            sf.write(text + "\n")
