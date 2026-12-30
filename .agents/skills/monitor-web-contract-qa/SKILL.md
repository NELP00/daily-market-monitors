---
name: monitor-web-contract-qa
description: Cross-layer QA verification runbook for validating Markdown-to-dashboard regex contracts, SVG allowlists, .gitignore CSV allowlists, cron schedules, dependency allowlist, and Python/Node test suites before merging.
---
# Cross-Layer Contract & Regression QA Runbook

Use this skill as the **read-only QA verifier** before any commit/push or at the close of a `/swarm` wave. Its job is to catch silent contract drift between `scripts/`, `data/`, `.github/workflows/`, `.github/actions/`, and `web/`.

## 1. Run the Executable Gates (do NOT re-type or paste checks)

```bash
uv sync --frozen
uv run python -m py_compile scripts/monitors/*.py scripts/monitors/*/*.py scripts/common/*.py scripts/ops/*.py
uv run ruff check scripts tests
uv run mypy scripts/common scripts/ops
uv run pytest -v
python3 scripts/ops/verify_gates.py             # add --strict-reports once every monitor has re-run since a format change
node --check web/server.js && node --check web/app.js
node tests/web/check_summary_contract.js        # executes the REAL extractSummaryMetrics sliced from web/server.js
node tests/web/test_portfolio_reconciliation.js # client-side IBKR CSV reconciliation & PM compliance suite
```

The same commands run in CI (`.github/workflows/ci.yml`) on every PR and non-data push to `main`.

`scripts/ops/verify_gates.py` gates (each prints `PASS` / `WARN` / `FAIL`; any `FAIL` blocks the merge):

| Gate | What it proves |
| :--- | :--- |
| `coverage-boundary` | Each `scripts/monitors/monitor_*.py` (or its referenced `scripts/templates/*.j2`) emits a `### Coverage Boundary` heading **and** a unit test asserts it; published `data/reports/*.md` carry it (`WARN` while stale, `FAIL` with `--strict-reports`). |
| `gitignore-csv` | Every `data/*.csv` a workflow `git add`s survives the root `*.csv` ignore (`git check-ignore`). |
| `svg-chain` | workflow chart → `server.js` raw loader → `app.js formatInline` allowlist → `/api/...svg` route all exist. |
| `workflows` | Single daily cron in `daily-monitors-dag.yml` (`22:00`–`22:45 UTC`), mirrors `MACRO_MONITORS` + `stockMonitors` `scheduleHkt`, zero duplicate crons on `workflow_dispatch`-only `*-daily-monitor.yml`, no raw `pip install`, `[skip ci]` and **push retry loop** (via `.github/actions/commit-monitor-data/action.yml`). |
| `dependency-policy` | Every Python import in `scripts/` is stdlib, `scripts.*`, or allowlisted in `pyproject.toml` `[project].dependencies` with `uv.lock` present; `scripts/ops/verify_gates.py` is stdlib-only; zero npm deps in `web/package.json`; no `Dockerfile`. |
| `secrets` | No PAT / Google API key / Slack / Discord webhook patterns in tracked files. |
| `skills-catalog` | Every skill has valid frontmatter and is listed in `AGENTS.md` and `README.md`; no dangling skill references. |
| `brief-hubs` | Every id in `hubDefs` is a published monitor. |
| `agents-md` | Repo paths cited in `AGENTS.md` exist and every command in its verification block is run by `ci.yml`. |

## 2. Judgment Checks the Scripts Cannot Do

- **Published-report staleness:** a `WARN` from `coverage-boundary` is expected only until the next scheduled run. If the warning persists past one cron cycle, check Actions health: `gh run list --workflow <id>-daily-monitor.yml --limit 3` and `gh run view <run> --log-failed`. A failed `git push` ("cannot lock ref") means a lost data commit — the run must be re-dispatched (`gh workflow run`).
- **Summary-contract coverage:** when a monitor's headline fields change, update `REQUIRED` in `tests/web/check_summary_contract.js` in the same PR; a monitor missing there only gets generic stock-key checks.
- **Diff review for privacy:** `git diff` must show no server-side handling of IBKR CSV uploads in `web/` (analyzer stays 100% client-side), no new Starter-Tier-budget GCP resources in `DEPLOY.md` / `gcloud` commands, and no removed comments/docstrings unrelated to the change.

## 3. Reporting

Return a table of gate → `PASS`/`WARN`/`FAIL` with the exact failing line, then a single verdict: **MERGE** (no `FAIL`) or **BLOCK** (list each `FAIL` with its fix). Never edit files in this role.
