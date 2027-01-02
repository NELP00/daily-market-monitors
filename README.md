# Daily Market Monitors

Automated institutional market briefings for a **low-frequency, long-biased thematic pod** — built with AI coding agents ([`AGENTS.md`](./AGENTS.md)), scheduled via **GitHub Actions** (`06:20 HKT` / `22:20 UTC`), and served at **[daily-market-monitors.cloud.run](https://daily-market-monitors.cloud.run)**.

> **Mandate:** Multi-week to multi-quarter holding horizon using concentrated thematic longs with cash/ETF/options risk overlays (not intraday or tight-stop market-neutral). See the [PM Decision Framework](./docs/specs/pm-decision-framework.md).
>
> **Disclaimer:** Automated informational research only — not investment, financial, legal, tax, or accounting advice. Outputs may contain delayed, incomplete, third-party, or AI-generated errors; verify all figures against primary filings before acting.

---

## 1. Daily Monitors

All 6 monitors run daily inside one unified DAG ([`daily-monitors-dag.yml`](./.github/workflows/daily-monitors-dag.yml); wave order & schedule in [`workflow-loops-and-architecture-spec.md`](./docs/architecture/workflow-loops-and-architecture-spec.md) §2.1), updating rolling GitHub Issues and syncing Markdown reports, CSVs, and SVGs to **Firestore** ([`sync-monitor-firestore`](./.github/actions/sync-monitor-firestore/action.yml)). Individual workflows stay available for manual `workflow_dispatch` re-runs.

| Monitor | Focus | Links |
| :--- | :--- | :--- |
| **GPU Rental Pricing** | Ornn OCPI/OTPI GPU & token pricing, Gloom index vs. Nebius/CoreWeave | [script](./scripts/monitors/monitor_gpu_rent.py) · [manual](./.github/workflows/gpu-rent-daily-monitor.yml) · [spec](./docs/specs/gpu-rent/architecture-and-methodology.md) |
| **FedWatch & US Rates** | Kalshi/Polymarket FOMC odds, Treasury nominal + real yields, NY Fed plumbing, optional `MOVE` | [script](./scripts/monitors/monitor_fedwatch.py) · [manual](./.github/workflows/fedwatch-daily-monitor.yml) · [spec](./docs/specs/fedwatch/architecture-and-methodology.md) |
| **AI Credit Stress** | 5Y CDS, FINRA TRACE bonds, SEC `8-K`/`424B` debt radar, optional `AAA–CCC` OAS & 8-signal `PM Directive` | [script](./scripts/monitors/monitor_ai_credit.py) · [manual](./.github/workflows/ai-credit-daily-monitor.yml) · [spec](./docs/specs/ai-credit/architecture-provenance.md) |
| **Systematic Positioning** | CBOE vol curve & options skew, CTA/Vol-Control cliffs, CFTC COT, 9-signal Gross/Net scorecard | [script](./scripts/monitors/monitor_positioning.py) · [manual](./.github/workflows/positioning-daily-monitor.yml) · [spec](./docs/specs/positioning/architecture-provenance.md) |
| **Cybersecurity Theme** | Sector ETFs vs. `IGV`/`QQQ`, 14-stock comps, CISA KEV & ransomware velocity, SEC `8-K` Item 1.05 | [script](./scripts/monitors/monitor_cybersecurity.py) · [manual](./.github/workflows/cybersecurity-daily-monitor.yml) · [spec](./docs/specs/cybersecurity/architecture-and-methodology.md) |
| **Stocks Watchlist** ([`data/watchlist.json`](./data/watchlist.json)) | Fundamentals, peer comps, DMA cliffs, Form 4/`13D`/`8-K`, optional Tauric vol/options/consensus & `PM Sizing Directive` | [script](./scripts/monitors/monitor_stock.py) · [manual](./.github/workflows/stocks-daily-monitor.yml) · [spec](./docs/specs/stock/architecture-provenance.md) |

**Secrets:** `FINNHUB_API_KEY` *(stock quotes, filings & consensus)* · `TAURIC_API_KEY` *(optional: `OHLCV`, options walls, enrichment, `MOVE`, `AAA–CCC` OAS, `VIX1Y`)* · `MONITOR_INGEST_TOKEN` *(Firestore sync)* · `ALERT_WEBHOOK_URL` *(optional Discord/Slack)*.

---

## 2. Web Dashboard & Brief Hubs

- **Dashboard:** **[daily-market-monitors.cloud.run](https://daily-market-monitors.cloud.run)** — zero-dependency Node.js 22 server serving live reports, CSVs, and SVGs from **Firestore** ([`DEPLOY.md`](./DEPLOY.md)).
- **Watchlist Editor:** Manage [`data/watchlist.json`](./data/watchlist.json) in-browser using a Fine-Grained GitHub PAT stored only in `localStorage`.
- **IBKR Portfolio Analyzer:** Drag-and-drop CSV analysis runs **100% client-side**; brokerage files never leave your device.
- **Gemini Brief Hubs:** [`/brief/ai-infra`](https://daily-market-monitors.cloud.run/brief/ai-infra) · [`/brief/power-grid`](https://daily-market-monitors.cloud.run/brief/power-grid) · [`/brief/rates-housing`](https://daily-market-monitors.cloud.run/brief/rates-housing) · [`/brief/positioning`](https://daily-market-monitors.cloud.run/brief/positioning) · [`/brief/cybersecurity`](https://daily-market-monitors.cloud.run/brief/cybersecurity) · [`/brief/all`](https://daily-market-monitors.cloud.run/brief/all)

---

## 3. Gemini Playbooks

1. Open **[gemini.google.com](https://gemini.google.com)** *(works in Hong Kong)* → **Skills/Gems** and paste a prompt from [`playbooks/04-gemini-notebooks-and-thesis-hubs.md`](./playbooks/04-gemini-notebooks-and-thesis-hubs.md) or [`playbooks/02-chrome-skills-prompts.md`](./playbooks/02-chrome-skills-prompts.md).
2. Click **✨ Copy for Gemini** on the dashboard (or open a `/brief/<hub>` URL) and paste the live numbers straight into Gemini.
3. Optional Google Sheets comps & alerts: [`playbooks/01-google-sheets-ai-comps.md`](./playbooks/01-google-sheets-ai-comps.md) · [`playbooks/03-search-alerts-and-calendar-agent.md`](./playbooks/03-search-alerts-and-calendar-agent.md).

> **Privacy:** Never upload raw IBKR brokerage CSVs to Gemini, Google Sheets, or any external tool.

---

## 4. Repository Layout & Verification

```text
scripts/
  monitors/   # 6 daily monitor entrypoints (monitor_*.py)
  common/     # core_analysis/ (L0) + tauric/, adapters/, transport/, io/ (L1)
  ops/        # DAG runner, GitHub issue publisher, report writer & stdlib-only verify_gates.py
  templates/  # Jinja2 Markdown & SVG templates (*.j2)
tests/
  python/     # Shared helper, gate & monitor unit tests (pytest)
  web/        # check_summary_contract.js & test_portfolio_reconciliation.js
data/         # Dynamic watchlist.json (generated CSVs, SVGs & reports live in Firestore)
web/          # Zero-dep Node.js 22 dashboard (Cloud Run Starter Tier)
docs/         # Full architecture & domain spec index (see docs/README.md)
playbooks/    # Manual Gemini playbooks & Google Sheets comps template
.github/      # Daily DAG, manual dispatch workflows, ci.yml & composite actions/
.agents/      # Agent runbooks (skills catalog below)
```

**Invariants:** Python 3.12 locked via `pyproject.toml` + `uv.lock` (`httpx`, `tenacity`, `pydantic`, `beautifulsoup4`, `jinja2`); `scripts/ops/verify_gates.py` is stdlib-only; `web/` uses Node.js 22 built-ins only. Full specs live in [`docs/README.md`](./docs/README.md) (including [Clean Architecture](./docs/architecture/clean-architecture-and-code-standards.md), [Workflow Loops](./docs/architecture/workflow-loops-and-architecture-spec.md), and [Tauric API Usage](./docs/architecture/tauric-api-usage-spec.md)).

```bash
# Same checks as CI (.github/workflows/ci.yml)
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

---

## 5. Agent Skills

Coding agents discover [`AGENTS.md`](./AGENTS.md) and load runbooks from [`.agents/skills/`](./.agents/skills):

| Skill | Purpose |
| :--- | :--- |
| [`free-market-data-sources`](./.agents/skills/free-market-data-sources/SKILL.md) | Verified `$0` cloud-IP endpoints, optional Tauric API, and blocked-source list. |
| [`market-monitor-dev`](./.agents/skills/market-monitor-dev/SKILL.md) | Shared monitor architecture, `uv` allowlist, CSV/SVG rules, and mandatory **Coverage Boundary**. |
| [`institutional-report-auditor`](./.agents/skills/institutional-report-auditor/SKILL.md) | Read-only 5-gate buy-side PM audit (incl. free-vs-paid Coverage Boundary). |
| [`monitor-web-contract-qa`](./.agents/skills/monitor-web-contract-qa/SKILL.md) | Cross-layer QA runbook backed by `verify_gates.py` and `check_summary_contract.js`. |
| [`dashboard-wire-and-deploy`](./.agents/skills/dashboard-wire-and-deploy/SKILL.md) | 7-point `web/` wiring and Cloud Run Starter Tier deploy (`--no-build --run-upload`). |
| [`playbooks-and-gemini-briefs`](./.agents/skills/playbooks-and-gemini-briefs/SKILL.md) | Sync `playbooks/`, `README.md`, `/brief/<hub>` hubs, and Google Sheets URLs. |
| [`socratic-ic-grill`](./.agents/skills/socratic-ic-grill/SKILL.md) | Interactive IC pre-mortem grill, thesis-drift review, and PM mastery tutor. |
| [`swarm-repo-workflow`](./.agents/skills/swarm-repo-workflow/SKILL.md) | File-ownership boundaries and handoff gates for parallel `/swarm` runs. |
