# AGENTS.md — IBKR Market Desk & Daily Market Monitors

Project-level instructions automatically discovered by Antigravity, `/swarm` workers, and compatible coding agents.

## 1. Repository Architecture & Stack Invariants

| Area | Path | Runtime / Stack | Hard Constraints |
| :--- | :--- | :--- | :--- |
| **Daily Monitors** | `scripts/monitors/`, `scripts/common/`, `scripts/ops/`, `scripts/templates/`, `.github/workflows/*.yml`, `.github/actions/` | Python 3.12 + locked `uv` allowlist (`pyproject.toml`, `uv.lock`) | Curated runtime deps only (`httpx`, `tenacity`, `pydantic`, `beautifulsoup4`, `jinja2`). `scripts/ops/verify_gates.py` stays **stdlib only**. Publish reports via `scripts/ops/publish_report.py` to `data/reports/`. |
| **Web Dashboard** | `web/` (`server.js`, `app.js`, `index.html`, `styles.css`) | Node.js 22 **built-ins only** | Zero runtime `npm` dependencies. **IBKR CSV Portfolio Analyzer must remain 100% client-side** (never transmit brokerage CSVs to any server). |
| **Published Data** | `data/reports/`, `data/*.csv`, `data/*.svg`, `data/watchlist.json` | Static artifacts | Dashboard reads `raw.githubusercontent.com/.../main/data/reports/` to avoid GitHub API rate limits. |

Cross-cutting rules (Coverage Boundary, cron window/HKT mirror, CSV allowlist, and `[skip ci]`/push-retry are enforced by `scripts/ops/verify_gates.py` and CI; the rest rely on you):
- **Coverage Boundary:** every `scripts/monitors/monitor_*.py` report ends with a domain-specific `### Coverage Boundary — What Free Public Data Cannot Observe` section (inline or in its referenced `scripts/templates/` `.j2` template), asserted by a unit test. No generic boilerplate.
- **Timestamps** in reports are Hong Kong Time (HKT, UTC+8); scheduled daily runs execute via the unified 5-wave DAG in `.github/workflows/daily-monitors-dag.yml` (`22:20 UTC` / `06:20 HKT`), mirrored by `MACRO_MONITORS[].scheduleHkt` and `stockMonitors` in `web/server.js`. Individual `*-daily-monitor.yml` files stay `workflow_dispatch`-only (zero duplicate crons).
- **CSV allowlist:** root `.gitignore` ignores `*.csv`; every history CSV a workflow commits needs an explicit `!data/<file>.csv` entry.
- **Bot-owned data:** `data/` is written by the scheduled workflows. Never hand-edit `data/reports/*` or history CSVs to "fix" output — fix the script and let the next run regenerate it.
- **Workflow commits:** automated commits carry `[skip ci]` and use the `pull --rebase` + `push` retry loop via `.github/actions/commit-monitor-data/action.yml` (prevents push races between scheduled DAG runs and manual dispatches). `main` moves under you: `git pull --rebase --autostash origin main` before pushing.
- **Clean Architecture boundaries:** follow `docs/architecture/clean-architecture-and-code-standards.md` — provider-neutral Layer 0 analysis lives in `scripts/common/core_analysis/` (with `HysteresisPolicy` in `scripts/common/protocols.py`), Tauric transport ports live in `scripts/common/tauric_ports.py`, ops protocols live in `scripts/ops/protocols.py`, AST checks in `scripts/ops/verify_gates.py` enforce Layer 0 purity/provider-neutrality (`INV-CA-9`), Layer 1 inward imports, and exhaustive `scripts/common/` classification (`INV-CA-10`), and rolling GitHub Issue tracking lives in `scripts/ops/github_issues.py`.

## 2. Deployment & Security Guardrails

- **Cloud Run Starter Tier (`synthetic-ocean-r3zd3`, `asia-east1`, service `ibkr-portfolio-analyzer`, live at `https://daily-market-monitors.cloud.run`):** Deploy via `--no-build --run-upload` per `DEPLOY.md`, which also documents that Starter Tier deploys only work from an Antigravity session with the Google Cloud plugin connected (Cloud Shell/local end-user credentials get `PERMISSION_DENIED`). Never introduce a `Dockerfile`, Cloud Build step, or paid GCP resource without explicit user approval.
- **Secrets:** Never hardcode API keys, GitHub PATs, or webhooks. Use GitHub Actions secrets (`FINNHUB_API_KEY`, `ALERT_WEBHOOK_URL`, etc.) or browser `localStorage` for user-supplied Fine-Grained PATs. The web server reads `GITHUB_TOKEN`, `GITHUB_REPO`, and `AUTHORIZED_GITHUB_USERS` from the environment only.
- **Documentation Integrity:** Preserve existing comments, docstrings, and `DEPLOY.md` notes unrelated to your change.

## 3. Gemini API & Docs MCP Guidelines

When writing or reviewing any Gemini API code in this repository:
- Consult the **Gemini Docs MCP server** (`gemini_search_docs` / `gemini_get_doc` via `https://gemini-api-docs-mcp.dev`) or `https://aistudio.google.com/llms.txt` before guessing schemas or model names.
- Never use deprecated SDKs (`google-generativeai`, `@google/generative-ai`) or legacy Gemini 1.x/2.0 models. Prefer current Gemini 4 models — as verified against the docs MCP: `gemini-4-hydrogen` (fast, default for coding/agentic/multimodal), `gemini-4-neon` and `gemini-4-carbon` (deep reasoning) — and either zero-dependency REST or `google-genai` / `@google/genai`. Model IDs change; re-check the docs before hardcoding one, and read it from config/env rather than scattering literals.
- No Gemini API calls exist in `scripts/` or `web/` today (Gemini is used through the manual playbooks in `playbooks/`); keep it that way unless the user asks, and keep the dependency-allowlist / zero-npm-dep invariants if you add one.
- **Region awareness (Hong Kong):** Google AI Studio (`generativelanguage.googleapis.com`) is unavailable in Hong Kong; any Gemini API integration intended for local HK use must also support Google Cloud's Gemini platform (`aiplatform.googleapis.com`, `locations/global`).

## 4. Verification Commands (Run Before Finishing)

```bash
# Locked Python environment (matches ci.yml)
uv sync --frozen

# Python syntax, lint, type checks & tests
uv run python -m py_compile scripts/monitors/*.py scripts/monitors/*/*.py scripts/common/*.py scripts/common/core_analysis/*.py scripts/ops/*.py
uv run ruff check scripts tests
uv run mypy scripts/common scripts/ops
uv run pytest -v

# Cross-layer quality gates (stock Python 3.12 stdlib only): Coverage Boundary, CSV allowlist,
# SVG chain, cron slots + push-retry, dependency-policy, secrets, skills catalog, /brief hubs, AGENTS.md drift.
python3 scripts/ops/verify_gates.py

# Web dashboard syntax + Markdown -> dashboard summary contract (runs the real extractSummaryMetrics)
node --check web/server.js && node --check web/app.js
node tests/web/check_summary_contract.js
node tests/web/test_portfolio_reconciliation.js
```

Local run / dry-run helpers (not gates):

```bash
cd web && npm start                      # dashboard on http://localhost:8080 (check /health)
uv run --no-sync python scripts/monitors/monitor_<name>.py --output /tmp/<name>.md   # live dry-run of one monitor; needs network, never commit its output
```

The same checks run in CI (`.github/workflows/ci.yml`). **Definition of done:** all of the above pass locally, `git diff` removes no unrelated comments/docstrings, and (if `web/` changed) the Cloud Run deploy reports `Ready: True`. Do not re-implement these checks as pasted shell snippets in skills or docs — extend `scripts/ops/verify_gates.py` instead.

## 5. Repo Skills Catalog (`.agents/skills/`)

Agents working on this repository (`NELP00/daily-market-monitors`) should load the matching skill before making changes. Typical order for a monitor change: `free-market-data-sources` → `market-monitor-dev` → `institutional-report-auditor` → `monitor-web-contract-qa` → `dashboard-wire-and-deploy` (+ `playbooks-and-gemini-briefs`). `verify_gates.py` fails if a skill is missing from this catalog or the README.
- **`market-monitor-dev`:** Creating/modifying `scripts/monitors/monitor_*.py`, `scripts/common/`, `scripts/ops/`, `scripts/templates/`, workflows, composite actions, CSVs, and SVGs.
- **`free-market-data-sources`:** Verified $0 cloud-IP endpoints (CBOE, Treasury Nominal+Real, NY Fed, CFTC, FINRA TRACE, CISA KEV, SEC EDGAR, Kalshi, Finviz batch) and blocked-source list.
- **`dashboard-wire-and-deploy`:** 7-point `web/server.js` + `web/app.js` integration and Cloud Run Starter Tier deploy (`synthetic-ocean-r3zd3`, `asia-east1`).
- **`institutional-report-auditor`:** Read-only 5-gate buy-side PM quality review for monitor outputs.
- **`monitor-web-contract-qa`:** Read-only run of the executable gates (`scripts/ops/verify_gates.py`, `tests/web/check_summary_contract.js`) plus the diff-level privacy/dependency review the scripts cannot do.
- **`playbooks-and-gemini-briefs`:** Syncing `playbooks/`, `README.md`, `/brief/<hub>`, and Google Sheets URLs.
- **`socratic-ic-grill`:** Interactive Socratic IC pre-mortem grill, weekly thesis-drift audit (`save state` / `resume from:`), and PM/domain mastery tutor (adapted from `janestreet/agent_skills` MIT `socratic-tutor`; never gates `T+0` de-risk).
- **`swarm-repo-workflow`:** Parallel `/swarm` roster, cross-worker handoff contracts, and rebase/release gates.

## 6. Parallel `/swarm` File Ownership Boundaries

When coordinating parallel agents with `/swarm`, keep edits disjoint across these boundaries:
- **`monitors` worker:** `scripts/monitors/**`, `scripts/common/**`, `scripts/ops/**`, `scripts/templates/**`, `tests/python/**`, `pyproject.toml`, `uv.lock`, `.github/workflows/*.yml`, `.github/actions/**`, `.gitignore`, `data/*`
- **`web` worker:** `web/index.html`, `web/app.js`, `web/styles.css`, `web/server.js`, `tests/web/check_summary_contract.js`
- **`docs` worker:** `playbooks/**`, `docs/**`, `README.md`, `DEPLOY.md`
- **Coordinator only (not delegated to parallel workers):** `AGENTS.md`, `.agents/skills/**` — these define the contracts every worker follows, so change them serially.
- **`auditor` / `qa` verifiers (read-only):** Run `institutional-report-auditor` and `monitor-web-contract-qa` gates before merging.
