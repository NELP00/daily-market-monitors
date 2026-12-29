# Daily Market Monitors

Agent-powered institutional daily market intelligence — built and maintained with AI coding agents ([`AGENTS.md`](./AGENTS.md), [`.agents/skills/`](./.agents/skills)), automated via **GitHub Actions** (Python 3.12 stdlib only), and served on **Google Cloud Run** (**[daily-market-monitors.cloud.run](https://daily-market-monitors.cloud.run)**).

---

## 1. Automated Daily Monitors (HKT Schedule)

All 6 monitors run daily on GitHub Actions, post to rolling GitHub Issues, and publish Markdown briefings + CSV/SVG artifacts to [`data/reports/`](./data/reports) for the dashboard.

| Monitor | Time (HKT) | Tracks (Institutional) | Script & Workflow |
| :--- | :--- | :--- | :--- |
| **GPU Rental Pricing** | **06:20** | Gloom GPU Index (`B300`, `B200`, `H200`, `H100`, …) + Daily Clearing Settle vs. Nebius, CoreWeave, Lambda, RunPod & Vast.ai (`gpu-rent-trend.svg`) | [`monitor_gpu_rent.py`](./scripts/monitor_gpu_rent.py) · [workflow](./.github/workflows/gpu-rent-daily-monitor.yml) |
| **FedWatch & US Rates** | **06:25** | Kalshi FOMC odds + liquidity & Polymarket cross-venue check, U.S. Treasury Nominal + TIPS Real Yields, Breakevens & `5Y5Y`, NY Fed `EFFR`/`SOFR`/`ON RRP`, optional Tauric ICE BofA `MOVE`, `RKT`/MBS tape & Feed Provenance (`fedwatch-trend.svg`) | [`monitor_fedwatch.py`](./scripts/monitor_fedwatch.py) · [workflow](./.github/workflows/fedwatch-daily-monitor.yml) |
| **AI Credit Stress** | **06:30** | **v3 Institutional:** 8-signal `Credit Scorecard` (`-10..+5`) & `PM Directive`, fail-closed regime, resilient `CRWV`/`ORCL`/`Ford`/Hyperscaler 5Y CDS + `60D Pctl` + DTCC liquidity tiers + ISDA `500c` upfront points, all-tenor Winsorized FINRA TRACE `2Y/3.5Y/5Y/10Y` & `CRWV` Conv framing, strict `<=2d` excess basis, Finviz `Short Float`/`Rel Vol` + dual YTD/200D SPV/ETF guards, T+0 SEC EDGAR `8-K`/`424B` debt radar, fresh (`<=7d`) FedWatch/GPU collateral context, optional Tauric `AAA–CCC` OAS & risk radars, 38-col CSV & 11-feed Provenance (`ai-credit-trend.svg`) | [`monitor_ai_credit.py`](./scripts/monitor_ai_credit.py) · [workflow](./.github/workflows/ai-credit-daily-monitor.yml) |
| **Systematic Positioning** | **06:35** | CBOE `VIX1D`–`VIX6M` (+ optional Tauric `VIX1Y`), `COR1M`/`DSPX` dispersion pinch, `VXN`/`RVX`, official CBOE Options Put/Call & OI split, Vol-Control & CTA cliffs/shock matrix, style/breadth tape (`SMH`/`MTUM`/`SPHB`/`IWF`/`FXY`), optional Tauric ICE BofA `MOVE` & `AAA–CCC` Corporate OAS ladder, 6-contract CFTC COT (`ES`/`NQ`/`RTY`/`ZN`/`VIX`/`JPY`), 9-signal PM Gross/Net scorecard & Feed Provenance (`positioning-trend.svg`) | [`monitor_positioning.py`](./scripts/monitor_positioning.py) · [workflow](./.github/workflows/positioning-daily-monitor.yml) |
| **Cybersecurity Theme** | **06:40** | `CIBR`/`HACK`/`BUG` vs. `IGV`/`QQQ`, 14-stock Rule-of-40 & growth-adjusted comps, batch-adjusted CISA KEV velocity & vendor attack-surface risk, `ransomware.live` extortion velocity, SEC 8-K Items 1.05/8.01 & PM scorecard (`cybersecurity-trend.svg`) | [`monitor_cybersecurity.py`](./scripts/monitor_cybersecurity.py) · [workflow](./.github/workflows/cybersecurity-daily-monitor.yml) |
| **Stocks Watchlist** (`NBIS`, `BE`, `EROC`, `RKT`, …) | **06:45** | **v3 Institutional:** 8-signal `PM Sizing Directive` + `Setup Trend`, Up-C/financials fundamental guards, Finviz batch peers + ETF benchmark alpha, DMA trigger-cliffs, optional Tauric 260D OHLCV C2C RV / Options OI Walls / Digest / Thesis / Stance / Calendar / Analyst Dispersion, Form 4 (10b5-1 & non-derivative) / `13D` / iXBRL `8-K`, fresh (`<=7d`) macro read-across, `stocks-history.csv` WoW deltas & 15-feed Provenance | [`monitor_stock.py`](./scripts/monitor_stock.py) · [workflow](./.github/workflows/stocks-daily-monitor.yml) |

**Repo Secrets:** `FINNHUB_API_KEY` *(for stock quotes/filings/consensus)* · `TAURIC_API_KEY` *(optional, for stock 260D OHLCV C2C RV, options OI walls, AI digest/thesis/stance/calendar/analyst dispersion, AI credit `AAA–CCC` OAS & `CRWV`/`ORCL` risk radar, ICE BofA `MOVE`, and `VIX1Y`)* · `ALERT_WEBHOOK_URL` *(optional Discord/Slack push)*.

---

## 2. Hosted Web Dashboard & Gemini Brief Hubs (`web/`)

- **Live Dashboard:** **[https://daily-market-monitors.cloud.run](https://daily-market-monitors.cloud.run)** *(Node.js 22 built-ins only; reads GitHub raw artifacts to avoid API rate limits — deploy guide in [`DEPLOY.md`](./DEPLOY.md))*
- **Manage Tickers:** Add/remove stocks in [`data/watchlist.json`](./data/watchlist.json) directly from the UI (uses a Fine-Grained GitHub PAT saved only in browser `localStorage`).
- **IBKR Portfolio Analyzer:** Drag-and-drop IBKR CSV exports run **100% client-side** in the browser — brokerage data never leaves your device.
- **Server-Rendered Gemini Brief Hubs (`/brief/<hub>`):**
  - [`/brief/ai-infra`](https://daily-market-monitors.cloud.run/brief/ai-infra) · [`/brief/power-grid`](https://daily-market-monitors.cloud.run/brief/power-grid) · [`/brief/rates-housing`](https://daily-market-monitors.cloud.run/brief/rates-housing) · [`/brief/positioning`](https://daily-market-monitors.cloud.run/brief/positioning) · [`/brief/cybersecurity`](https://daily-market-monitors.cloud.run/brief/cybersecurity) · [`/brief/all`](https://daily-market-monitors.cloud.run/brief/all)

---

## 3. Agent Skills Workflow & Quality Gates (`.agents/skills/`)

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
| **Build** | [`market-monitor-dev`](./.agents/skills/market-monitor-dev/SKILL.md) | Python 3.12 stdlib invariants, report publishing, CSV `.gitignore` allowlisting, SVG charts, staggered crons, and mandatory **Coverage Boundary** section. |
| **Audit** | [`institutional-report-auditor`](./.agents/skills/institutional-report-auditor/SKILL.md) | Read-only 5-gate buy-side PM review (relative benchmarks, flow convexity, data hygiene, sizing transmission, and blocking **Gate 5: Free-vs-Paid Coverage Boundary**). |
| **QA** | [`monitor-web-contract-qa`](./.agents/skills/monitor-web-contract-qa/SKILL.md) | Pre-merge cross-layer verification of Markdown-to-dashboard regexes, SVG/CSV allowlists, `Coverage Boundary` gate, push-retry workflow check, and Python/Node/.NET tests — all driven by [`scripts/verify_gates.py`](./scripts/verify_gates.py) and [`tests/check_summary_contract.js`](./tests/check_summary_contract.js). |
| **Deploy** | [`dashboard-wire-and-deploy`](./.agents/skills/dashboard-wire-and-deploy/SKILL.md) | 7-point `web/server.js` + `web/app.js` integration (Node.js 22 built-ins, 100% client-side IBKR CSV) and Cloud Run Starter Tier deploy (`--no-build --run-upload`). |
| **Docs** | [`playbooks-and-gemini-briefs`](./.agents/skills/playbooks-and-gemini-briefs/SKILL.md) | Syncing `playbooks/`, `README.md`, `/brief/<hub>` endpoints, and Google Sheets URLs. |
| **Parallel** | [`swarm-repo-workflow`](./.agents/skills/swarm-repo-workflow/SKILL.md) | File-ownership boundaries and handoff gates for parallel `/swarm` agent runs across `scripts/`, `web/`, `docs/`, and `src/`. |

- **Zero-Dependency Invariants:** Python 3.12 stdlib (`scripts/`), Node.js 22 built-ins (`web/`), C#/.NET core (`src/IbkrPortfolioAnalyzer/`).
- **Positioning Audit & Logic Specs (`v4`):** [`docs/positioning-architecture-provenance-spec.md`](./docs/positioning-architecture-provenance-spec.md) (system architecture, 50-col CSV schema, 11-feed provenance, FMEA & worked trace), [`docs/positioning-scorecard-spec.md`](./docs/positioning-scorecard-spec.md) (9-signal PM scorecard), [`docs/positioning-regime-spec.md`](./docs/positioning-regime-spec.md) (headline regime classification & parity), [`docs/positioning-cta-shock-spec.md`](./docs/positioning-cta-shock-spec.md) (CTA trend, directional cliffs, TSMOM & 5-scenario shock matrix), [`docs/positioning-vol-control-spec.md`](./docs/positioning-vol-control-spec.md) (exact 21D C2C roll-off Vol-Control & Risk-Parity), [`docs/positioning-vol-options-spec.md`](./docs/positioning-vol-options-spec.md) (19-series CBOE vol curve, live-VIX guard, VRP, hedge selector & options walls), [`docs/positioning-cot-calendar-spec.md`](./docs/positioning-cot-calendar-spec.md) (CFTC COT caveats, VIXpiration/US-market calendar & cross-CSV staleness), and [`docs/positioning-data-audit-and-paid-roadmap.md`](./docs/positioning-data-audit-and-paid-roadmap.md) (source grades & free-vs-paid roadmap).
- **Stock Monitor Audit & Logic Specs (`v3`):** [`docs/stock-architecture-provenance-spec.md`](./docs/stock-architecture-provenance-spec.md) (`StockConfig`, 26-col `stocks-history.csv`, 15-feed provenance & `06:45 HKT` schedule), [`docs/stock-cross-monitor-spec.md`](./docs/stock-cross-monitor-spec.md) (row-coherent `<=7d` macro CSV linking & v4 positioning fields), [`docs/stock-sec-filings-spec.md`](./docs/stock-sec-filings-spec.md) (non-derivative Form 4 / `10b5-1` / `SCHEDULE_13D_X01` / iXBRL `8-K` & tiered dilution), [`docs/stock-execution-vol-options-spec.md`](./docs/stock-execution-vol-options-spec.md) (OHLCV C2C RV, DMA cliffs, earnings countdown & options liquidity/OI walls), [`docs/stock-fundamentals-peers-spec.md`](./docs/stock-fundamentals-peers-spec.md) (Up-C/financials guards, Finviz batch peers, ETF benchmark alpha & consensus divergence), [`docs/stock-news-catalyst-spec.md`](./docs/stock-news-catalyst-spec.md) (entity anti-collision, suffix dedup, peer read-throughs & Tauric staleness), [`docs/stock-scorecard-spec.md`](./docs/stock-scorecard-spec.md) (8-signal `PM Sizing Directive` & hard vetoes), and [`docs/stock-data-audit-and-paid-roadmap.md`](./docs/stock-data-audit-and-paid-roadmap.md) (15-feed audit, mode-/sector-aware Coverage Boundary & paid-data ROI roadmap).
- **AI Credit Audit & Logic Specs (`v3`):** [`docs/ai-credit-architecture-provenance-spec.md`](./docs/ai-credit-architecture-provenance-spec.md) (`AiCreditConfig`, resilient per-issuer CDS fetch, 38-col `ai-credit-history.csv`, 11-feed provenance & dual/compact SVG), [`docs/ai-credit-cross-monitor-spec.md`](./docs/ai-credit-cross-monitor-spec.md) (row-coherent `<=7d` FedWatch rates & GPU collateral CSV ingestion), [`docs/ai-credit-cds-hygiene-spec.md`](./docs/ai-credit-cds-hygiene-spec.md) (deterministic `1D`/`1W`/`1M`/`60D Pctl`, DTCC liquidity tiers, ISDA `500c` upfront points & `ORCL − Ford` decomposition), [`docs/ai-credit-trace-bonds-spec.md`](./docs/ai-credit-trace-bonds-spec.md) (all-tenor TRACE odd-lot Winsorization, strict `<=2d` CDS–bond basis, staleness/roll-down guards & `CRWV` Conv framing), [`docs/ai-credit-equity-spv-filings-spec.md`](./docs/ai-credit-equity-spv-filings-spec.md) (Finviz `Short Float`/`Rel Vol`, dual YTD+200D SPV/ETF guard, T+0 SEC EDGAR `ORCL`/`CRWV` debt radar, Tauric staleness & tagged RSS), [`docs/ai-credit-regime-scorecard-spec.md`](./docs/ai-credit-regime-scorecard-spec.md) (fail-closed regime, 8-signal `-10..+5` scorecard, 5 `PM Directives` & `web/` contract), and [`docs/ai-credit-data-audit-and-paid-roadmap.md`](./docs/ai-credit-data-audit-and-paid-roadmap.md) (11-feed audit, mode-aware Coverage Boundary & institutional paid-data ROI roadmap).

```bash
# Full verification (also runs in CI: .github/workflows/ci.yml)
python3 -m py_compile scripts/*.py && python3 -m unittest discover -s tests -p "test_*.py" -v
python3 scripts/verify_gates.py          # Coverage Boundary, CSV allowlist, SVG chain, crons + push-retry, zero-dep, secrets, skills catalog, /brief hubs, AGENTS.md drift
node --check web/server.js && node --check web/app.js && node tests/check_summary_contract.js
dotnet test
```

---

## 4. Using Gemini Skills & Playbooks (`playbooks/`)

1. Open **[gemini.google.com](https://gemini.google.com)** *(works in Hong Kong)* → **Skills** (or **Gems**) and paste a prompt from [`playbooks/04-gemini-notebooks-and-thesis-hubs.md`](./playbooks/04-gemini-notebooks-and-thesis-hubs.md) *(includes adversarial pre-mortem & risk-panel prompts)* or [`playbooks/02-chrome-skills-prompts.md`](./playbooks/02-chrome-skills-prompts.md).
2. On **[daily-market-monitors.cloud.run](https://daily-market-monitors.cloud.run)**, click a **✨ Copy for Gemini** button (or open a `/brief/<hub>` URL) and paste straight into Gemini — 100% of your live numbers intact, no file uploads needed.
3. Optional Google Sheets live comps & intraday alerts: [`playbooks/01-google-sheets-ai-comps.md`](./playbooks/01-google-sheets-ai-comps.md) · [`playbooks/03-search-alerts-and-calendar-agent.md`](./playbooks/03-search-alerts-and-calendar-agent.md).

> **Privacy:** Never upload raw IBKR brokerage CSVs to Gemini, Google Sheets, or any external tool.
