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
| `monitors` | `scripts/*.py` (incl. `scripts/verify_gates.py`), `tests/test_monitor_*.py`, `tests/test_verify_gates.py`, `.github/workflows/*.yml`, `.gitignore`, `data/*` | `market-monitor-dev`, `free-market-data-sources` | `py_compile` + `unittest` pass; stdlib-only; CSV allowlisted in `.gitignore`. |
| `web` | `web/index.html`, `web/app.js`, `web/styles.css`, `web/server.js`, `tests/check_summary_contract.js` | `dashboard-wire-and-deploy` | `node --check web/server.js && node --check web/app.js`; IBKR CSV analyzer stays 100% client-side. |
| `docs` | `playbooks/**`, `README.md` | `playbooks-and-gemini-briefs` | All links/URLs use `NELP00/daily-market-monitors` & `https://daily-market-monitors.cloud.run`; HK & privacy rules intact. |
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
1. `python3 -m py_compile scripts/*.py && python3 -m unittest discover -s tests -p "test_*.py" -v`
2. `python3 scripts/verify_gates.py` — any `FAIL` blocks (it replaces the hand-run `.gitignore`/SVG/cron/secrets/dependency greps).
3. `node --check web/server.js && node --check web/app.js && node tests/check_summary_contract.js`
4. `dotnet test --nologo` (whenever C# files changed).
5. `git diff` review for what scripts cannot see: no removed unrelated comments/docstrings, no changes to `DEPLOY.md` Starter Tier constraints, no server-side IBKR CSV handling.
6. If `web/` changed, redeploy via `dashboard-wire-and-deploy` and confirm `Ready: True`.

The same checks run in CI (`.github/workflows/ci.yml`); a green CI run on the pushed commit is the final confirmation. If a push to `main` is rejected, `git pull --rebase --autostash origin main` and re-run steps 1–3 before retrying.
