---
name: swarm-repo-workflow
description: Playbook for running parallel /swarm agents safely on NELP00/daily-market-monitors across Python monitors, Node.js web dashboard, playbooks/docs, and C#/.NET core without merge conflicts or contract drift.
---

# `/swarm` Playbook for `NELP00/daily-market-monitors`

Use this skill when the user invokes `/swarm` to tackle a multi-part feature, institutional upgrade, or audit spanning multiple layers of this repository.

## 1. Disjoint File-Ownership Roster & Paired Skills

Assign each editing worker an exclusive directory slice and its matching `.agents/skills/` runbook so parallel edits never collide:

| Worker Name | Owned Paths | Paired Skill(s) | Done Criteria |
| :--- | :--- | :--- | :--- |
| `monitors` | `scripts/monitors/**`, `scripts/common/**`, `scripts/ops/**`, `scripts/templates/**`, `tests/python/**`, `pyproject.toml`, `uv.lock`, `.github/workflows/*.yml`, `.github/actions/**`, `.gitignore`, `data/*` | `market-monitor-dev`, `free-market-data-sources` | `ruff` + `mypy` + `pytest` pass; `dependency-policy` allowlist clean; CSV allowlisted in `.gitignore`. |
| `web` | `web/index.html`, `web/app.js`, `web/styles.css`, `web/server.js`, `tests/web/check_summary_contract.js` | `dashboard-wire-and-deploy` | `node --check web/server.js && node --check web/app.js`; IBKR CSV analyzer stays 100% client-side. |
| `docs` | `playbooks/**`, `docs/**`, `README.md` | `playbooks-and-gemini-briefs` | All links/URLs use `NELP00/daily-market-monitors` & `https://daily-market-monitors.cloud.run`; HK & privacy rules intact. |
| `csharp` | `src/IbkrPortfolioAnalyzer/**`, `tests/IbkrPortfolioAnalyzer.Tests/**` | *(core analyzer)* | `dotnet test` passes with zero warnings/errors. |
| `auditor` | Read-only (no edits) | `institutional-report-auditor` | Audits live generated briefings against the 5 buy-side PM quality gates. |
| `qa` | Read-only (no edits) | `monitor-web-contract-qa` | Verifies `server.js` regexes against live `data/reports/*.md`, SVG allowlists, cron staggering, and full test suite. |

> **Workspace Mode Note:** In remote environments where `share`/`branch` workspaces are unavailable, keep `workspace: "inherit"` and strictly enforce the disjoint file ownership above in every worker brief.

## 2. Cross-Worker Handoff Contract (Preventing Silent Breakage)

Before launching `monitors` and `web` in parallel on a new or modified monitor `<id>`, the coordinator MUST lock these 4 strings in both worker briefs:
1. **Monitor ID & Schedule:** `<id>` (e.g., `cybersecurity`), HKT slot (e.g., `06:40 HKT`).
2. **Exact Markdown Summary Patterns:** e.g. `**Theme Regime: \`<REGIME>\`**` and headline metric table format so `web/server.js` `extractSummaryMetrics` regexes match on the first try.
3. **SVG & CSV Filenames:** `data/<id>-trend.svg` -> `/api/<id>-trend.svg` and `data/<id>-history.csv` (allowlisted in `.gitignore`).
4. **Brief Hub Membership:** Which `/brief/<hub>` routes include `<id>`.

## 3. Git Sync & Release Gate

Because GitHub Actions workflows push daily report commits to `main`, always rebase cleanly before pushing:

```bash
git pull --rebase --autostash origin main
```

Before landing `/swarm` output to `main`, the `qa` worker (read-only) runs, in order:
1. `uv sync --frozen && uv run python -m py_compile scripts/monitors/*.py scripts/common/*.py scripts/ops/*.py`
2. `uv run ruff check scripts tests && uv run mypy scripts/common scripts/ops && uv run pytest -v`
3. `python3 scripts/ops/verify_gates.py` — any `FAIL` blocks (it replaces the hand-run `.gitignore`/SVG/cron/secrets/dependency-policy greps).
4. `node --check web/server.js && node --check web/app.js && node tests/web/check_summary_contract.js`
5. `dotnet test --nologo` (whenever C# files changed).
6. `git diff` review for what scripts cannot see: no removed unrelated comments/docstrings, no changes to `DEPLOY.md` Starter Tier constraints, no server-side IBKR CSV handling.
7. If `web/` changed, redeploy via `dashboard-wire-and-deploy` and confirm `Ready: True`.

The same checks run in CI (`.github/workflows/ci.yml`); a green CI run on the pushed commit is the final confirmation. If a push to `main` is rejected, `git pull --rebase --autostash origin main` and re-run steps 1–4 before retrying.
