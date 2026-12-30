"""Shared rolling GitHub Issue tracking and Actions step-summary helpers (Layer 3 ops)."""

from __future__ import annotations

import json
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any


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
    ) -> None:
        self.open_issues = open_issues
        self.lock = lock if lock is not None else threading.Lock()
        self._runner = runner
        self._check_output = check_output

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
        """Post a comment from body_file onto issue_number via gh CLI."""
        self._runner(
            ["gh", "issue", "comment", issue_number, "--body-file", str(body_file)],
            env=env,
            check=True,
        )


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
            "Subscribe to this issue to receive daily notifications at 6:45 AM HKT."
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
