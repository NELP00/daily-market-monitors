# Daily Market Monitors

Agent-powered institutional daily market intelligence — built and maintained with AI coding agents ([`AGENTS.md`](./AGENTS.md), [`.agents/skills/`](./.agents/skills)), automated via **GitHub Actions** (Python 3.12 + locked `uv` allowlist), and served on **Google Cloud Run** (**[daily-market-monitors.cloud.run](https://daily-market-monitors.cloud.run)**).

> **Target Desk & Mandate:** Built for a **low-frequency, long-biased thematic pod** (EOD `06:20 HKT` cadence, multi-week to multi-quarter holding horizon, concentrated thematic longs with cash/ETF/options risk overlays — not intraday, HFT, or tight-stop market-neutral trading). See the normative [Portfolio-Level PM & Trader Decision Specification](./docs/specs/pm-decision-framework.md).

---

## 1. Automated Daily Monitors (HKT Schedule)

All 6 monitors run daily inside a single deterministic 5-wave DAG workflow ([`daily-monitors-dag.yml`](./.github/workflows/daily-monitors-dag.yml) at **06:20 HKT** / `22:20 UTC`), post to rolling GitHub Issues, and publish Markdown briefings + CSV/SVG artifacts to [`data/reports/`](./data/reports) for the dashboard. Individual `*-daily-monitor.yml` workflows remain available for manual `workflow_dispatch` re-runs.

| Monitor | Time (HKT) | Tracks (Institutional) | Script & Manual Dispatch |
| :--- | :--- | :--- | :--- |
| **GPU Rental Pricing** | **06:20 (DAG W1)** | Ornn OCPI (`B300`, `B200`, `H200`, `H100`, `A100`, `RTX PRO 6000 WS`) + Ornn OTPI (`Closed vs. Open` inference token pricing, 4 frontier labs) + Gloom GPU Index & Daily Settle vs. Nebius & CoreWeave (`gpu-rent-trend.svg`) | [`monitor_gpu_rent.py`](./scripts/monitors/monitor_gpu_rent.py) · [manual](./.github/workflows/gpu-rent-daily-monitor.yml) |
| **FedWatch & US Rates** | **06:20 (DAG W1)** | Kalshi FOMC odds + liquidity & Polymarket cross-venue check, U.S. Treasury Nominal + TIPS Real Yields, Breakevens & `5Y5Y`, NY Fed `EFFR`/`SOFR`/`ON RRP`, optional Tauric ICE BofA `MOVE`, `RKT`/MBS tape & Feed Provenance (`fedwatch-trend.svg`) | [`monitor_fedwatch.py`](./scripts/monitors/monitor_fedwatch.py) · [manual](./.github/workflows/fedwatch-daily-monitor.yml) |
| **AI Credit Stress** | **06:20 (DAG W2)** | **v3 Institutional:** 8-signal `Credit Scorecard` (`-10..+5`) & `PM Directive`, fail-closed regime, resilient `CRWV`/`ORCL`/`Ford`/Hyperscaler 5Y CDS + `60D Pctl` + DTCC liquidity tiers + ISDA `500c` upfront points, all-tenor Winsorized FINRA TRACE `2Y/3.5Y/5Y/10Y` & `CRWV` Conv framing, strict `<=2d` excess basis, Finviz `Short Float`/`Rel Vol` + dual YTD/200D SPV/ETF guards, T+0 SEC EDGAR `8-K`/`424B` debt radar, fresh (`<=7d`) FedWatch/GPU collateral context, optional Tauric `AAA–CCC` OAS & risk radars, 38-col CSV & 11-feed Provenance (`ai-credit-trend.svg`) | [`monitor_ai_credit.py`](./scripts/monitors/monitor_ai_credit.py) · [manual](./.github/workflows/ai-credit-daily-monitor.yml) |
| **Systematic Positioning** | **06:20 (DAG W3)** | CBOE `VIX1D`–`VIX6M` (+ optional Tauric `VIX1Y`), `COR1M`/`DSPX` dispersion pinch, `VXN`/`RVX`, official CBOE Options Put/Call & OI split, Vol-Control & CTA cliffs/shock matrix, style/breadth tape (`SMH`/`MTUM`/`SPHB`/`IWF`/`FXY`), optional Tauric ICE BofA `MOVE` & `AAA–CCC` Corporate OAS ladder, 6-contract CFTC COT (`ES`/`NQ`/`RTY`/`ZN`/`VIX`/`JPY`), 9-signal PM Gross/Net scorecard & Feed Provenance (`positioning-trend.svg`) | [`monitor_positioning.py`](./scripts/monitors/monitor_positioning.py) · [manual](./.github/workflows/positioning-daily-monitor.yml) |
| **Cybersecurity Theme** | **06:20 (DAG W4)** | `CIBR`/`HACK`/`BUG` vs. `IGV`/`QQQ`, 14-stock Rule-of-40 & growth-adjusted comps, batch-adjusted CISA KEV velocity & vendor attack-surface risk, `ransomware.live` extortion velocity, SEC 8-K Items 1.05/8.01 & PM scorecard (`cybersecurity-trend.svg`) | [`monitor_cybersecurity.py`](./scripts/monitors/monitor_cybersecurity.py) · [manual](./.github/workflows/cybersecurity-daily-monitor.yml) |
| **Stocks Watchlist** (`NBIS`, `BE`, `EROC`, `RKT`, `NVDA`, `AVGO`, …) | **06:20 (DAG W5)** | **v3 Institutional:** 8-signal `PM Sizing Directive` + `Setup Trend`, Up-C/financials fundamental guards, Finviz batch peers + ETF benchmark alpha, DMA trigger-cliffs, optional Tauric 260D OHLCV C2C RV / Options OI Walls / Digest / Thesis / Stance / Calendar / Analyst Dispersion, Form 4 (10b5-1 & non-derivative) / `13D` / iXBRL `8-K`, fresh (`<=7d`) macro read-across, `stocks-history.csv` WoW deltas & 15-feed Provenance | [`monitor_stock.py`](./scripts/monitors/monitor_stock.py) · [manual](./.github/workflows/stocks-daily-monitor.yml) |

**Repo Secrets:** `FINNHUB_API_KEY` *(for stock quotes/filings/consensus)* · `TAURIC_API_KEY` *(optional, for stock 260D OHLCV C2C RV, options OI walls, AI digest/thesis/stance/calendar/analyst dispersion, AI credit `AAA–CCC` OAS & `CRWV`/`ORCL` risk radar, ICE BofA `MOVE`, and `VIX1Y`)* · `ALERT_WEBHOOK_URL` *(optional Discord/Slack push)*.

---

## 2. Hosted Web Dashboard & Gemini Brief Hubs (`web/`)

- **Live Dashboard:** **[https://daily-market-monitors.cloud.run](https://daily-market-monitors.cloud.run)** *(Node.js 22 built-ins only; reads GitHub raw artifacts to avoid API rate limits — deploy guide in [`DEPLOY.md`](./DEPLOY.md))*
- **Manage Tickers:** Add/remove stocks in [`data/watchlist.json`](./data/watchlist.json) directly from the UI (uses a Fine-Grained GitHub PAT saved only in browser `localStorage`).
- **IBKR Portfolio Analyzer:** Drag-and-drop IBKR CSV exports run **100% client-side** in the browser — brokerage data never leaves your device.
- **Server-Rendered Gemini Brief Hubs (`/brief/<hub>`):**
  - [`/brief/ai-infra`](https://daily-market-monitors.cloud.run/brief/ai-infra) · [`/brief/power-grid`](https://daily-market-monitors.cloud.run/brief/power-grid) · [`/brief/rates-housing`](https://daily-market-monitors.cloud.run/brief/rates-housing) · [`/brief/positioning`](https://daily-market-monitors.cloud.run/brief/positioning) · [`/brief/cybersecurity`](https://daily-market-monitors.cloud.run/brief/cybersecurity) · [`/brief/all`](https://daily-market-monitors.cloud.run/brief/all)

---

## 3. Repository Layout, Agent Skills & Quality Gates

```text
scripts/
  monitors/   # 6 daily monitor entrypoints (monitor_*.py)
  common/     # Layer 0 protocols/models/analytics + Layer 1 httpx, Tauric, Finviz, RSS, CSV, SVG & I/O adapters
  ops/        # run_daily_dag.py, run_stocks_watchlist.py, github_issues.py, publish_report.py, verify_gates.py (stdlib-only)
  templates/  # Shared Jinja2 Markdown & SVG templates (*.j2)
tests/
  python/     # Shared helper & gate tests + monitors/ unit tests (pytest)
  web/        # check_summary_contract.js (real extractSummaryMetrics vs data/reports/)
docs/
  README.md   # Full architecture & domain spec index
  architecture/                  # Cross-cutting workflow loops & runtime specs
  specs/{ai-credit,positioning,stock}/
data/         # Bot-owned CSV histories, SVG charts, watchlist.json & reports/
web/          # Zero-dep Node.js 22 dashboard (Cloud Run Starter Tier)
playbooks/    # Manual Gemini playbooks & Google Sheets comps template
.github/      # Daily monitor workflows, ci.yml & reusable composite actions/
.agents/skills/                  # Agent runbooks (catalog below)
```

Coding agents (Antigravity, `/swarm` workers, and compatible agents) automatically discover [`AGENTS.md`](./AGENTS.md) and load specialized runbooks from [`.agents/skills/`](./.agents/skills) across a 5-stage lifecycle:

```text
1. Pick $0 Feeds          2. Build / Upgrade        3. Buy-Side PM Audit       4. Contract QA Gate        5. Wire & Deploy
free-market-data-sources ─▶ market-monitor-dev ───▶ institutional-report- ───▶ monitor-web-contract-qa ─▶ dashboard-wire-and-deploy
                                                    auditor (5 gates, incl.    (regexes, SVGs, CSVs,      + playbooks-and-gemini-briefs
                                                    Coverage Boundary)         Coverage Boundary grep)    (or parallel swarm-repo-workflow)
```

| Stage | Skill | Purpose |
| :--- | :--- | :--- |
| **Data** | [`free-market-data-sources`](./.agents/skills/free-market-data-sources/SKILL.md) | Verified `$0` cloud-IP endpoints (CBOE, U.S. Treasury, NY Fed, CFTC, FINRA TRACE, CISA KEV, SEC EDGAR, Kalshi, Polymarket, Finviz batch, optional Tauric API) and blocked-source list. |
| **Build** | [`market-monitor-dev`](./.agents/skills/market-monitor-dev/SKILL.md) | Shared `scripts/common/` + `scripts/templates/` architecture, locked `uv` dependency allowlist, composite actions, report publishing, CSV `.gitignore` allowlisting, SVG charts, staggered crons, and mandatory **Coverage Boundary** section. |
| **Audit** | [`institutional-report-auditor`](./.agents/skills/institutional-report-auditor/SKILL.md) | Read-only 5-gate buy-side PM review (relative benchmarks, flow convexity, data hygiene, sizing transmission, and blocking **Gate 5: Free-vs-Paid Coverage Boundary**). |
| **QA** | [`monitor-web-contract-qa`](./.agents/skills/monitor-web-contract-qa/SKILL.md) | Pre-merge cross-layer verification of Markdown-to-dashboard regexes, SVG/CSV allowlists, `Coverage Boundary` gate, push-retry workflow check, dependency allowlist, and Python/Node tests — all driven by [`scripts/ops/verify_gates.py`](./scripts/ops/verify_gates.py) and [`tests/web/check_summary_contract.js`](./tests/web/check_summary_contract.js). |
| **Deploy** | [`dashboard-wire-and-deploy`](./.agents/skills/dashboard-wire-and-deploy/SKILL.md) | 7-point `web/server.js` + `web/app.js` integration (Node.js 22 built-ins, 100% client-side IBKR CSV) and Cloud Run Starter Tier deploy (`--no-build --run-upload`). |
| **Docs** | [`playbooks-and-gemini-briefs`](./.agents/skills/playbooks-and-gemini-briefs/SKILL.md) | Syncing `playbooks/`, `README.md`, `/brief/<hub>` endpoints, and Google Sheets URLs. |
| **IC / Drill** | [`socratic-ic-grill`](./.agents/skills/socratic-ic-grill/SKILL.md) | Interactive Socratic IC pre-mortem grill, weekly thesis-drift review (`save state` / `resume from:`), and PM/domain mastery tutor adapted from `janestreet/agent_skills` (MIT; never gates `T+0` de-risk). |
| **Parallel** | [`swarm-repo-workflow`](./.agents/skills/swarm-repo-workflow/SKILL.md) | File-ownership boundaries and handoff gates for parallel `/swarm` agent runs across `scripts/`, `web/`, and `docs/`. |

- **Dependency Policy Invariants:** Locked Python 3.12 allowlist via `pyproject.toml` + `uv.lock` (`httpx`, `tenacity`, `pydantic`, `beautifulsoup4`, `jinja2`) for `scripts/` (`scripts/ops/verify_gates.py` remains stdlib-only); Node.js 22 built-ins only (`web/`).
- **Specifications Index:** Full index in [`docs/README.md`](./docs/README.md) — covering [PM Decision Framework (`v1.3`)](./docs/specs/pm-decision-framework.md), [`architecture/clean-architecture-and-code-standards.md`](./docs/architecture/clean-architecture-and-code-standards.md) (`v1.4`), [`architecture/workflow-loops-and-architecture-spec.md`](./docs/architecture/workflow-loops-and-architecture-spec.md) (`v1.6`), [AI Credit (`v4.1`)](./docs/specs/ai-credit/architecture-provenance.md), [Positioning (`v4.1`)](./docs/specs/positioning/architecture-provenance.md), and [Stocks Watchlist (`v4.1`)](./docs/specs/stock/architecture-provenance.md).

```bash
# Full verification (also runs in CI: .github/workflows/ci.yml)
uv sync --frozen
uv run python -m py_compile scripts/monitors/*.py scripts/monitors/*/*.py scripts/common/*.py scripts/common/core_analysis/*.py scripts/ops/*.py
uv run ruff check scripts tests
uv run mypy scripts/common scripts/ops
uv run pytest -v
python3 scripts/ops/verify_gates.py      # Coverage Boundary, CSV allowlist, SVG chain, crons + push-retry, dependency-policy, secrets, skills catalog, /brief hubs, AGENTS.md drift
node --check web/server.js && node --check web/app.js && node tests/web/check_summary_contract.js
node tests/web/test_portfolio_reconciliation.js
```

---

## 4. Using Gemini Skills & Playbooks (`playbooks/`)

1. Open **[gemini.google.com](https://gemini.google.com)** *(works in Hong Kong)* → **Skills** (or **Gems**) and paste a prompt from [`playbooks/04-gemini-notebooks-and-thesis-hubs.md`](./playbooks/04-gemini-notebooks-and-thesis-hubs.md) *(includes adversarial pre-mortem, risk-panel, and Socratic IC grill prompts)* or [`playbooks/02-chrome-skills-prompts.md`](./playbooks/02-chrome-skills-prompts.md).
2. On **[daily-market-monitors.cloud.run](https://daily-market-monitors.cloud.run)**, click a **✨ Copy for Gemini** button (or open a `/brief/<hub>` URL) and paste straight into Gemini — 100% of your live numbers intact, no file uploads needed.
3. Optional Google Sheets live comps & intraday alerts: [`playbooks/01-google-sheets-ai-comps.md`](./playbooks/01-google-sheets-ai-comps.md) · [`playbooks/03-search-alerts-and-calendar-agent.md`](./playbooks/03-search-alerts-and-calendar-agent.md).

> **Privacy:** Never upload raw IBKR brokerage CSVs to Gemini, Google Sheets, or any external tool.
