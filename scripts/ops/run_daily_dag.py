#!/usr/bin/env python3
"""Run all daily market monitors in deterministic DAG waves inside a single GitHub Actions runner."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts.common.tauric.client import format_tauric_run_stats, reset_tauric_run_stats
from scripts.common.transport.concurrency import run_parallel
from scripts.ops.github_issues import (
    GitHubIssueTracker,
    format_short_issue_comment,
    load_open_issues_map,
    make_cached_issue_resolver,
)
from scripts.ops.protocols import IssueTracker, MonitorStage, ReportPublisher
from scripts.ops.publish_report import publish_report
from scripts.ops.run_stocks_watchlist import (
    StockMonitorRunner,
    load_watchlist,
    run_ticker_pipeline,
    select_watchlist_targets,
)

DAG_WAVES: tuple[tuple[str, ...], ...] = (
    ("gpu-rent", "fedwatch"),  # Wave 1: disjoint hosts; fedwatch reads prior-day ai-credit CSV (<=7d stale guard)
    ("ai-credit",),  # Wave 2: reads fedwatch + gpu-rent + gpu-market-index CSVs
    ("positioning",),  # Wave 3: reads fedwatch + ai-credit CSVs
    ("cybersecurity",),  # Wave 4: reads fedwatch + positioning CSVs
    ("stocks",),  # Wave 5: reads gpu-rent + gpu-market-index + fedwatch + ai-credit + positioning CSVs
)


@dataclass(frozen=True)
class MacroMonitorSpec:
    """Declarative invocation and rolling-issue spec for one macro daily monitor."""

    monitor_id: str
    script_path: str
    digest_file: str
    cli_args: tuple[str, ...]
    chart_file: str
    issue_title: str
    issue_body: str
    extra_charts: tuple[tuple[str, str], ...] = ()


MACRO_SPECS: dict[str, MacroMonitorSpec] = {
    "gpu-rent": MacroMonitorSpec(
        monitor_id="gpu-rent",
        script_path="scripts/monitors/monitor_gpu_rent.py",
        digest_file="gpu-rent-digest.md",
        cli_args=(
            "--output",
            "gpu-rent-digest.md",
            "--history",
            "data/gpu-rent-history.csv",
            "--market-index",
            "data/gpu-market-index.csv",
            "--chart",
            "data/gpu-rent-trend.svg",
            "--otpi-chart",
            "data/gpu-rent-otpi-trend.svg",
        ),
        chart_file="data/gpu-rent-trend.svg",
        extra_charts=(("--otpi-chart-url", "data/gpu-rent-otpi-trend.svg"),),
        issue_title="GPU Rental Pricing Daily Monitor",
        issue_body=(
            "Automated daily briefing thread for **Cloud GPU Rental Pricing** "
            "(Ornn OCPI & OTPI, Gloom GPU Index & Daily Settle, Nebius AI Cloud, "
            "and CoreWeave OD/Spot/NVL72) with daily trend chart. Runs daily at 06:20 AM HKT (DAG Wave 1)."
        ),
    ),
    "fedwatch": MacroMonitorSpec(
        monitor_id="fedwatch",
        script_path="scripts/monitors/monitor_fedwatch.py",
        digest_file="fedwatch-digest.md",
        cli_args=(
            "--output",
            "fedwatch-digest.md",
            "--history",
            "data/fedwatch-history.csv",
            "--chart",
            "data/fedwatch-trend.svg",
        ),
        chart_file="data/fedwatch-trend.svg",
        issue_title="FedWatch & US Rates Daily Monitor",
        issue_body=(
            "Automated daily briefing thread for **FedWatch FOMC rate probabilities**, "
            "**US Treasury Nominal/Real (TIPS) yield curve**, **NY Fed liquidity plumbing**, "
            "and **rates-transmission tape**. Subscribe to this issue to receive daily updates at 06:20 AM HKT (DAG Wave 1)."
        ),
    ),
    "ai-credit": MacroMonitorSpec(
        monitor_id="ai-credit",
        script_path="scripts/monitors/monitor_ai_credit.py",
        digest_file="ai-credit-digest.md",
        cli_args=(
            "--output",
            "ai-credit-digest.md",
            "--history",
            "data/ai-credit-history.csv",
            "--chart",
            "data/ai-credit-trend.svg",
        ),
        chart_file="data/ai-credit-trend.svg",
        issue_title="AI Credit Stress Daily Monitor",
        issue_body=(
            "Automated daily briefing thread for **AI Credit Stress** "
            "(Oracle `ORCL`, CoreWeave `CRWV`, and Hyperscaler 5-Year CDS spreads + "
            "FINRA TRACE corporate bond G-spreads vs. U.S. Treasury + trend chart + credit headlines). "
            "Runs daily at 06:20 AM HKT (DAG Wave 2)."
        ),
    ),
    "positioning": MacroMonitorSpec(
        monitor_id="positioning",
        script_path="scripts/monitors/monitor_positioning.py",
        digest_file="positioning-digest.md",
        cli_args=(
            "--output",
            "positioning-digest.md",
            "--history",
            "data/positioning-history.csv",
            "--chart",
            "data/positioning-trend.svg",
        ),
        chart_file="data/positioning-trend.svg",
        issue_title="Systematic Flows & Positioning Daily Monitor",
        issue_body=(
            "Automated daily briefing thread for **Systematic Flows & Institutional Positioning** "
            "(CBOE VIX1D–VIX6M term structure, COR1M/DSPX dispersion pinch, official CBOE Options Put/Call & OI split, "
            "Vol-Control & CTA 20/50/200-DMA flip triggers, factor/style rotation, 6-contract CFTC COT incl. VIX/JPY, "
            "and PM Gross/Net scorecard). Runs daily at 06:20 AM HKT (DAG Wave 3)."
        ),
    ),
    "cybersecurity": MacroMonitorSpec(
        monitor_id="cybersecurity",
        script_path="scripts/monitors/monitor_cybersecurity.py",
        digest_file="cybersecurity-digest.md",
        cli_args=(
            "--output",
            "cybersecurity-digest.md",
            "--history",
            "data/cybersecurity-history.csv",
            "--comps-history",
            "data/cybersecurity-comps-history.csv",
            "--ransomware-cache",
            "data/cybersecurity-ransomware-monthly.csv",
            "--chart",
            "data/cybersecurity-trend.svg",
        ),
        chart_file="data/cybersecurity-trend.svg",
        issue_title="Cybersecurity Theme Daily Monitor",
        issue_body=(
            "Automated daily briefing thread for the **Cybersecurity Theme** "
            "(ETFs vs. IGV/QQQ, 14-stock sub-sector growth-adjusted valuation & positioning comps, "
            "batch-adjusted CISA KEV velocity, ransomware.live extortion velocity, SEC 8-K Items 1.05/8.01 disclosures, "
            "vendor attack-surface risk, and PM sizing scorecard). "
            "Subscribe to this issue to receive daily updates at 06:20 AM HKT (DAG Wave 4)."
        ),
    ),
}

ALL_MONITOR_IDS: tuple[str, ...] = tuple(mid for wave in DAG_WAVES for mid in wave)


@dataclass(frozen=True)
class MonitorRunResult:
    """Outcome record for one executed monitor or stock ticker."""

    monitor_id: str
    wave: int
    ok: bool
    elapsed_sec: float
    issue_number: str = ""
    error: str = ""


@dataclass
class DagExecutionContext:
    """Shared execution dependencies and synchronization locks for one DAG run."""

    repo: str
    env: dict[str, str]
    open_issues: dict[str, str]
    summary_path: str
    py_exe: str
    issue_tracker: IssueTracker
    publisher: ReportPublisher
    runner: Callable[..., Any]
    check_output: Callable[..., str]
    issue_lock: threading.Lock
    publish_lock: threading.Lock


class MacroMonitorStage:
    """OCP MonitorStage executing a single macro monitor subprocess and publishing it."""

    def __init__(self, spec: MacroMonitorSpec) -> None:
        self.spec = spec

    @property
    def stage_id(self) -> str:
        return self.spec.monitor_id

    def run(self, wave: int, ctx: DagExecutionContext) -> list[MonitorRunResult]:
        return [
            run_macro_monitor(
                self.spec,
                wave=wave,
                repo=ctx.repo,
                open_issues=ctx.open_issues,
                env=ctx.env,
                summary_path=ctx.summary_path,
                py_exe=ctx.py_exe,
                runner=ctx.runner,
                check_output=ctx.check_output,
                publisher=ctx.publisher,
                issue_lock=ctx.issue_lock,
                publish_lock=ctx.publish_lock,
                issue_tracker=ctx.issue_tracker,
            )
        ]


class StocksWatchlistStage:
    """OCP MonitorStage executing the watchlist stock monitor pipeline with fault isolation."""

    def __init__(
        self,
        watchlist_path: Path,
        history_csv: str,
        only_ticker: str,
        monitor_runner: StockMonitorRunner | None = None,
    ) -> None:
        self.watchlist_path = watchlist_path
        self.history_csv = history_csv
        self.only_ticker = only_ticker
        self.monitor_runner = monitor_runner

    @property
    def stage_id(self) -> str:
        return "stocks"

    def run(self, wave: int, ctx: DagExecutionContext) -> list[MonitorRunResult]:
        return run_stocks_stage(
            wave=wave,
            watchlist_path=self.watchlist_path,
            history_csv=self.history_csv,
            only_ticker=self.only_ticker,
            repo=ctx.repo,
            open_issues=ctx.open_issues,
            env=ctx.env,
            summary_path=ctx.summary_path,
            py_exe=ctx.py_exe,
            runner=ctx.runner,
            check_output=ctx.check_output,
            monitor_runner=self.monitor_runner,
            publisher=ctx.publisher,
            issue_lock=ctx.issue_lock,
            publish_lock=ctx.publish_lock,
        )


def build_stage_registry(
    *,
    watchlist_path: Path,
    history_csv: str,
    only_ticker: str,
    monitor_runner: StockMonitorRunner | None = None,
    macro_specs: Mapping[str, MacroMonitorSpec] = MACRO_SPECS,
) -> dict[str, MonitorStage]:
    """Construct the default polymorphic MonitorStage registry keyed by DAG stage ID."""
    registry: dict[str, MonitorStage] = {
        mid: MacroMonitorStage(spec) for mid, spec in macro_specs.items()
    }
    registry["stocks"] = StocksWatchlistStage(
        watchlist_path=watchlist_path,
        history_csv=history_csv,
        only_ticker=only_ticker,
        monitor_runner=monitor_runner,
    )
    return registry


def resolve_waves(only: str = "all") -> list[tuple[str, ...]]:
    """Return ordered DAG waves for all monitors or a single selected monitor ID."""
    selected = only.strip().lower() or "all"
    if selected == "all":
        return list(DAG_WAVES)
    if selected not in ALL_MONITOR_IDS:
        raise ValueError(f"Unknown monitor '{only}'. Expected 'all' or one of: {', '.join(ALL_MONITOR_IDS)}")
    return [(selected,)]


def run_macro_monitor(
    spec: MacroMonitorSpec,
    *,
    wave: int,
    repo: str,
    open_issues: dict[str, str],
    env: dict[str, str],
    summary_path: str = "",
    py_exe: str = sys.executable,
    runner: Callable[..., Any] = subprocess.run,
    check_output: Callable[..., str] = subprocess.check_output,
    publisher: ReportPublisher = publish_report,
    issue_lock: threading.Lock | None = None,
    publish_lock: threading.Lock | None = None,
    issue_tracker: IssueTracker | None = None,
) -> MonitorRunResult:
    """Run one macro monitor subprocess, comment on its rolling Issue, and publish report metadata."""
    i_lock = issue_lock if issue_lock is not None else threading.Lock()
    p_lock = publish_lock if publish_lock is not None else threading.Lock()
    tracker = issue_tracker or GitHubIssueTracker(
        open_issues,
        lock=i_lock,
        runner=runner,
        check_output=check_output,
    )
    t0 = time.monotonic()
    chart_url = f"https://raw.githubusercontent.com/{repo}/main/{spec.chart_file}"
    cmd = [py_exe, spec.script_path, *spec.cli_args, "--chart-url", chart_url]
    for flag, rel_path in spec.extra_charts:
        cmd.extend([flag, f"https://raw.githubusercontent.com/{repo}/main/{rel_path}"])
    print(f"=== [Wave {wave}] Running {spec.monitor_id} ===", flush=True)
    try:
        runner(cmd, env=env, check=True)
        digest_path = Path(spec.digest_file)
        if summary_path:
            with p_lock:
                with open(summary_path, "a", encoding="utf-8") as sf:
                    sf.write(format_short_issue_comment(spec.monitor_id, digest_path) + "\n")
        issue_num = tracker.resolve_or_create(spec.issue_title, spec.issue_body, env)
        tracker.comment(issue_num, Path(spec.digest_file), env)
        with p_lock:
            publisher(spec.monitor_id, digest_path, issue_number=int(issue_num), repo=repo)
        elapsed = time.monotonic() - t0
        print(f"Posted {spec.monitor_id} summary link to Issue #{issue_num} ({elapsed:.2f}s)", flush=True)
        return MonitorRunResult(spec.monitor_id, wave, True, elapsed, issue_number=issue_num)
    except Exception as exc:
        elapsed = time.monotonic() - t0
        print(f"::error::{spec.monitor_id} failed after {elapsed:.2f}s: {exc}", file=sys.stderr, flush=True)
        return MonitorRunResult(spec.monitor_id, wave, False, elapsed, error=str(exc))


def run_stocks_stage(
    *,
    wave: int,
    watchlist_path: Path,
    history_csv: str,
    only_ticker: str,
    repo: str,
    open_issues: dict[str, str],
    env: dict[str, str],
    summary_path: str = "",
    py_exe: str = sys.executable,
    runner: Callable[..., Any] = subprocess.run,
    check_output: Callable[..., str] = subprocess.check_output,
    monitor_runner: StockMonitorRunner | None = None,
    publisher: ReportPublisher = publish_report,
    issue_lock: threading.Lock | None = None,
    publish_lock: threading.Lock | None = None,
) -> list[MonitorRunResult]:
    """Run every selected watchlist ticker in-process with per-ticker fault isolation."""
    i_lock = issue_lock if issue_lock is not None else threading.Lock()
    p_lock = publish_lock if publish_lock is not None else threading.Lock()
    watchlist = load_watchlist(watchlist_path)
    targets = select_watchlist_targets(watchlist, only_ticker)
    if not targets:
        print(f"No matching ticker found in {watchlist_path} for '{only_ticker}'", flush=True)
        return []

    issue_resolver = make_cached_issue_resolver(open_issues, check_output=check_output, lock=i_lock)

    def _locked_publisher(monitor_id: str, input_path: Path, *, issue_number: int, repo: str) -> Any:
        with p_lock:
            return publisher(monitor_id, input_path, issue_number=issue_number, repo=repo)

    results: list[MonitorRunResult] = []
    for item in targets:
        tk = str(item.get("ticker") or "").strip().upper()
        mon_id = f"stocks:{tk.lower()}"
        t0 = time.monotonic()
        try:
            issue_num = run_ticker_pipeline(
                item,
                history_csv=history_csv,
                repo=repo,
                summary_path=summary_path,
                py_exe=py_exe,
                base_env=env,
                runner=runner,
                issue_resolver=issue_resolver,
                monitor_runner=monitor_runner,
                publisher=_locked_publisher,
            )
            results.append(MonitorRunResult(mon_id, wave, True, time.monotonic() - t0, issue_number=issue_num))
        except Exception as exc:
            elapsed = time.monotonic() - t0
            print(f"::error::{mon_id} failed after {elapsed:.2f}s: {exc}", file=sys.stderr, flush=True)
            results.append(MonitorRunResult(mon_id, wave, False, elapsed, error=str(exc)))
    return results


def run_dag(
    *,
    only: str = "all",
    only_ticker: str = "",
    watchlist_path: Path = Path("data/watchlist.json"),
    history_csv: str = "data/stocks-history.csv",
    repo: str = "NELP00/daily-market-monitors",
    summary_path: str = "",
    base_env: dict[str, str] | None = None,
    py_exe: str = sys.executable,
    runner: Callable[..., Any] = subprocess.run,
    check_output: Callable[..., str] = subprocess.check_output,
    monitor_runner: StockMonitorRunner | None = None,
    publisher: ReportPublisher = publish_report,
    stages: Mapping[str, MonitorStage] | None = None,
) -> list[MonitorRunResult]:
    """Fetch open issues once and execute all selected monitor waves via polymorphic MonitorStages."""
    waves = resolve_waves(only)
    env = dict(base_env if base_env is not None else os.environ)
    env.setdefault("GITHUB_REPOSITORY", repo)
    open_issues = load_open_issues_map(env, check_output=check_output)
    issue_lock = threading.Lock()
    publish_lock = threading.Lock()
    tracker = GitHubIssueTracker(open_issues, lock=issue_lock, runner=runner, check_output=check_output)
    ctx = DagExecutionContext(
        repo=repo,
        env=env,
        open_issues=open_issues,
        summary_path=summary_path,
        py_exe=py_exe,
        issue_tracker=tracker,
        publisher=publisher,
        runner=runner,
        check_output=check_output,
        issue_lock=issue_lock,
        publish_lock=publish_lock,
    )
    stage_registry = (
        dict(stages)
        if stages is not None
        else build_stage_registry(
            watchlist_path=watchlist_path,
            history_csv=history_csv,
            only_ticker=only_ticker,
            monitor_runner=monitor_runner,
        )
    )

    all_results: list[MonitorRunResult] = []
    for wave_idx, wave_ids in enumerate(waves, start=1):
        wave_map = run_parallel(
            {mid: (lambda m=mid, w=wave_idx: stage_registry[m].run(w, ctx)) for mid in wave_ids},
            max_workers=len(wave_ids),
        )
        for mid in wave_ids:
            all_results.extend(wave_map[mid])

    return all_results


def _print_summary(results: list[MonitorRunResult]) -> None:
    print("\n=== Daily DAG Summary ===", flush=True)
    for res in results:
        status = "OK" if res.ok else "FAIL"
        issue_bit = f" #{res.issue_number}" if res.issue_number else ""
        err_bit = f" — {res.error}" if res.error else ""
        print(f"  [W{res.wave}] {res.monitor_id:<18} {status:<4} {res.elapsed_sec:6.2f}s{issue_bit}{err_bit}", flush=True)
    tauric_line = format_tauric_run_stats()
    if tauric_line:
        print(f"  {tauric_line}", flush=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", default="all", help="Monitor id to run or 'all' for full DAG")
    parser.add_argument("--ticker", default="", help="Optional single ticker override for stocks stage")
    parser.add_argument("--watchlist", default="data/watchlist.json", help="Path to watchlist JSON")
    parser.add_argument("--history-csv", default="data/stocks-history.csv", help="Path to stocks history CSV")
    parser.add_argument("--repo", default="", help="owner/repo (defaults to GITHUB_REPOSITORY)")
    args = parser.parse_args(argv)

    repo = (args.repo or os.getenv("GITHUB_REPOSITORY") or "NELP00/daily-market-monitors").strip()
    only = (args.only or "all").strip().lower()
    only_ticker = (args.ticker or os.getenv("ONLY_TICKER") or "").strip().upper()
    summary_path = os.getenv("GITHUB_STEP_SUMMARY", "")

    reset_tauric_run_stats()
    results = run_dag(
        only=only,
        only_ticker=only_ticker,
        watchlist_path=Path(args.watchlist),
        history_csv=args.history_csv,
        repo=repo,
        summary_path=summary_path,
        py_exe=sys.executable,
    )
    _print_summary(results)
    return 1 if any(not r.ok for r in results) else 0


if __name__ == "__main__":
    raise SystemExit(main())
