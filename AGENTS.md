# AGENTS.md — Daily Market Monitors

Project instructions for coding agents working on `NELP00/daily-market-monitors`.

## 1. Stack & Repo Invariants

| Area | Paths | Stack | Hard Constraints |
| :--- | :--- | :--- | :--- |
| **Monitors & Ops** | `scripts/{monitors,common,ops,templates}/`, `.github/{workflows,actions}/` | Python 3.12 + locked `uv` (`pyproject.toml`, `uv.lock`) | Allowlist only (`httpx`, `tenacity`, `pydantic`, `beautifulsoup4`, `jinja2`). `scripts/ops/verify_gates.py` is **stdlib-only**. Publish via `scripts/ops/publish_report.py`. |
| **Web Dashboard** | `web/` (`server.js`, `app.js`, `index.html`, `styles.css`) | Node.js 22 **built-ins only** | Zero `npm` dependencies. **IBKR CSV Analyzer stays 100% client-side** (never transmit brokerage CSVs). |
| **Published Data** | Firestore `ibkr-portfolio-db` (`monitor_*` collections); `data/watchlist.json` in Git | Bot-owned runtime artifacts | Never hand-edit Firestore reports/CSVs — fix the script. GitHub Actions syncs via `scripts/ops/sync_firestore.py` and Cloud Run serves them live (no generated reports/CSVs/SVGs in Git). |

- **Clean Architecture (`docs/architecture/clean-architecture-and-code-standards.md`):** Provider-neutral Layer 0 lives exclusively in `scripts/common/core_analysis/`; Layer 1 lives in `scripts/common/{tauric,adapters,transport,io}/` (ports in `scripts/common/tauric/ports.py`); ops protocols live in `scripts/ops/protocols.py`. `verify_gates.py` enforces L0 purity/provider-neutrality (`INV-CA-9`), L1 inward imports, and exhaustive package classification (`INV-CA-10`).
- **Coverage Boundary:** Every `scripts/monitors/monitor_*.py` (or its `.j2` template) must end with a domain-specific `### Coverage Boundary — What Free Public Data Cannot Observe` section, asserted by a unit test.
- **Schedule & Git Hygiene:** Reports use HKT (UTC+8). Daily runs execute via `.github/workflows/daily-monitors-dag.yml` (`22:20 UTC` / `06:20 HKT`), mirrored in `web/server.js`; individual `*-daily-monitor.yml` files stay `workflow_dispatch`-only. Monitor workflows sync CSVs/SVGs/reports via `.github/actions/sync-monitor-firestore/action.yml` (not Git); root `.gitignore` ignores `*.csv` (add `!<path>.csv` only for intentionally tracked static CSVs). Run `git pull --rebase --autostash origin main` before pushing.

## 2. Deployment & Security

- **Cloud Run Starter Tier:** Project `synthetic-ocean-r3zd3`, region `asia-east1`, service `ibkr-portfolio-analyzer` (`https://daily-market-monitors.cloud.run`). Deploy via `--no-build --run-upload` per `DEPLOY.md` (requires an Antigravity session with the Google Cloud plugin connected). Never add a `Dockerfile`, Cloud Build step, or paid GCP resource without explicit user approval.
- **Secrets:** Never hardcode keys, PATs, or webhooks. Use GitHub Actions secrets (`FINNHUB_API_KEY`, `TAURIC_API_KEY`, `ALERT_WEBHOOK_URL`, `MONITOR_INGEST_TOKEN`), Cloud Run env vars (`DATA_STORE`, `MONITOR_INGEST_TOKEN`, `DASHBOARD_AUTH_USER`, `DASHBOARD_AUTH_PASS`, `GITHUB_TOKEN`, `GITHUB_REPO`, `AUTHORIZED_GITHUB_USERS`), or browser `localStorage` for user PATs.
- **Doc Integrity:** Preserve unrelated comments, docstrings, and `DEPLOY.md` notes.

## 3. Gemini API Guidelines

- No Gemini API calls exist in `scripts/` or `web/` today (used manually via `playbooks/`); keep it that way unless requested, and preserve dependency invariants if added.
- Check the **Gemini Docs MCP** (`gemini_search_docs` / `gemini_get_doc`) or `https://aistudio.google.com/llms.txt` before hardcoding schemas or model IDs.
- Never use deprecated SDKs (`google-generativeai`, `@google/generative-ai`) or legacy 1.x/2.0 models; prefer Gemini 4 (`gemini-4-hydrogen`, `gemini-4-neon`, `gemini-4-carbon`) from config/env using zero-dep REST or `google-genai` / `@google/genai`.
- **Hong Kong:** AI Studio (`generativelanguage.googleapis.com`) is blocked in HK — local HK integrations must also support Vertex AI (`aiplatform.googleapis.com`, `locations/global`).

## 4. Verification Commands

Run before finishing (mirrors `.github/workflows/ci.yml`):

```bash
uv sync --frozen
uv run python -m py_compile scripts/monitors/*.py scripts/monitors/*/*.py scripts/common/*.py scripts/common/*/*.py scripts/ops/*.py
uv run ruff check scripts tests
uv run mypy scripts/common scripts/ops
uv run pytest -v
python3 scripts/ops/verify_gates.py
node --check web/server.js && node --check web/app.js
node tests/web/check_summary_contract.js
node tests/web/test_portfolio_reconciliation.js
```

Local helpers (not CI gates): `cd web && npm start` (check `/health`) · `uv run --no-sync python scripts/monitors/monitor_<name>.py --output /tmp/<name>.md` (never commit dry-run output).

**Definition of done:** All commands above pass, `git diff` drops no unrelated comments/docstrings, and (if `web/` changed) Cloud Run deploy reports `Ready: True`. Extend `scripts/ops/verify_gates.py` rather than pasting shell checks into docs/skills.

## 5. Repo Skills (`.agents/skills/`)

Load matching skills before editing. Monitor lifecycle: `free-market-data-sources` → `market-monitor-dev` → `institutional-report-auditor` → `monitor-web-contract-qa` → `dashboard-wire-and-deploy` (+ `playbooks-and-gemini-briefs`).

- `free-market-data-sources` — Verified `$0` cloud-IP endpoints, optional Tauric API, and blocked sources.
- `market-monitor-dev` — Monitor/common/ops/template architecture, `uv` allowlist, workflows, CSVs, and SVGs.
- `institutional-report-auditor` — Read-only 5-gate buy-side PM quality review (incl. Coverage Boundary).
- `monitor-web-contract-qa` — Read-only execution of gates + diff-level privacy/dependency audit.
- `dashboard-wire-and-deploy` — 7-point `web/` wiring and Cloud Run Starter Tier deploy.
- `playbooks-and-gemini-briefs` — Sync `playbooks/`, `README.md`, `/brief/<hub>`, and Google Sheets URLs.
- `socratic-ic-grill` — Interactive IC pre-mortem grill, thesis-drift audit, and PM mastery tutor (never gates `T+0` de-risk).
- `swarm-repo-workflow` — Parallel `/swarm` roster, handoff contracts, and rebase/release gates.

## 6. Parallel `/swarm` File Ownership

| Role | Owned Paths |
| :--- | :--- |
| **`monitors`** | `scripts/{monitors,common,ops,templates}/**`, `tests/python/**`, `pyproject.toml`, `uv.lock`, `.github/{workflows/*.yml,actions/**}`, `.gitignore`, `data/*` |
| **`web`** | `web/{index.html,app.js,styles.css,server.js}`, `tests/web/**` |
| **`docs`** | `playbooks/**`, `docs/**`, `README.md`, `DEPLOY.md` |
| **Coordinator only** | `AGENTS.md`, `.agents/skills/**` *(edit serially, never delegate)* |
| **`auditor` / `qa`** | Read-only (`institutional-report-auditor`, `monitor-web-contract-qa`) |
