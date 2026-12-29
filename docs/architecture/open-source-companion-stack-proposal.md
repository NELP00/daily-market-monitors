# Open-Source Companion Trading & Research Stack — Peer-Review RFC

**Document Version:** `1.2`  
**Effective Date:** `2026-12-29`  
**Status:** Proposal / RFC for Peer Review *(Non-Normative — No Runtime Dependency Changes Approved Yet)*  
**Companion Docs:** [`clean-architecture-and-code-standards.md`](./clean-architecture-and-code-standards.md), [`workflow-loops-and-architecture-spec.md`](./workflow-loops-and-architecture-spec.md), [`pm-decision-framework.md`](../specs/pm-decision-framework.md)  
**Verification Gate:** [`scripts/ops/verify_gates.py`](../../scripts/ops/verify_gates.py) (`architecture-and-docs`, `dependency-policy`)

---

## 1. Purpose, Pod Mandate Alignment & Hard Architecture Guardrails

This RFC catalogs popular open-source trading, filings, portfolio-risk, and AI equity-research projects evaluated for a **low-frequency, long-biased thematic equity pod** operating on Interactive Brokers (IBKR):

- **Holding horizon & cadence:** Multi-week to multi-quarter theses; EOD decision cycle (`06:20 HKT` DAG), not intraday or tick-level trading.
- **Book profile:** `40%–140%` Gross / `10%–115%` Net equity exposure hedged with cash, sector/index ETF pairs (`SMH`, `GRID`, `SPY`, `QQQ`), and index/single-name options overlays.
- **Active focus names:** Thematic AI infrastructure, power grid, and rate-sensitive equities (e.g., `NBIS`, `BE`, `EROC`, `RKT`).

> **Hard Repository Guardrails (Non-Negotiable):** Adopting any tool below **MUST NOT** violate the repository invariants enforced by [`verify_gates.py`](../../scripts/ops/verify_gates.py) and [`clean-architecture-and-code-standards.md`](./clean-architecture-and-code-standards.md):
> 1. **CI Python allowlist stays frozen:** `pyproject.toml` / `uv.lock` remain restricted to the 5 curated runtime dependencies (`httpx`, `tenacity`, `pydantic`, `beautifulsoup4`, `jinja2`). Companion OSS tools run **locally** in a separate environment or companion repository — never added to the GitHub Actions daily monitor DAG without explicit architecture approval.
> 2. **Zero-dependency dashboard & client-side privacy:** `web/` stays Node.js 22 built-ins only; IBKR brokerage CSV analysis remains **100% client-side**. Never upload brokerage statements or live positions to third-party SaaS endpoints or external LLM APIs without explicit compliance/data-privacy approval.
> 3. **No autonomous execution:** All monitor and AI research outputs remain **decision-support inputs** to a human PM following [`pm-decision-framework.md`](../specs/pm-decision-framework.md).

---

## 2. Tier 1 — High-ROI Direct Complements (Gap-to-Tool Matrix)

These projects close concrete blind spots documented in our monitors' `Coverage Boundary` sections without duplicating the daily EOD pipeline.

| Project | Category | Pod / `Coverage Boundary` Gap Closed | License | Proposed Boundary | Key Caveats & Review Notes |
| :--- | :--- | :--- | :--- | :--- | :--- |
| [**`dgunning/edgartools`**](https://github.com/dgunning/edgartools) | SEC Filings & XBRL Deep-Dive | Goes beyond lightweight `companyfacts` JSON: parses full as-filed `10-K`/`10-Q` statements (`v6.3` reports 98.0% SEC page-cell fidelity on its benchmark sample), `DEF 14A` proxy/comp tables, `13F` institutional holdings, footnotes, and MD&A into DataFrames (e.g., `BE` backlog footnotes, `NBIS` `20-F` schedules, `EROC` Up-C structure). | Verify upstream | Local research notebooks / CLI | Requires SEC-compliant `User-Agent` and local request pacing; heavy dependency tree (`pandas`/`pyarrow`) keeps it outside CI monitors. |
| [**`ib-api-reloaded/ib_async`**](https://github.com/ib-api-reloaded/ib_async) | Live IBKR TWS / Gateway API *(**Low Priority / Deferred**)* | Actively maintained successor to `ib_insync` (`v3.x` / `3.1.0`, Python `3.11+`, updated Dec 2026 for IBKR's mandatory Dec 15, 2026 protobuf API — `TWS/Gateway 10.50.1+`, server versions `226–228`). Includes built-in `FlexReport` (HTTPS EOD NAV/P&L without TWS uptime), live positions/margin/excess liquidity, live option Greeks, and **short-borrow availability & fee rates (`SLB`)**. | **`BSD-2-Clause`** | Local read-only workstation script *(deferred)* | **Current priority: Low / Deferred.** Existing C# client (`src/IbkrPortfolioAnalyzer`, legacy `OpenTws.IbApi 9.79.1`) is in low-priority maintenance mode; browser CSV upload in `web/app.js` covers active reconciliation today. When revisited, keep strictly read-only (disable order placement in TWS/Gateway) and never expose ports or credentials. |
| [**`skfolio/skfolio`**](https://github.com/skfolio/skfolio) | Portfolio Construction & Factor Risk | `scikit-learn`-compatible framework for factor risk models, CVaR/CDaR drawdown budgeting, Hierarchical Risk Parity, Black-Litterman views, and walk-forward cross-validation. Bridges single-stock scorecards + ETF pair hedges into portfolio-level Gross/Net sizing. | `3-Clause BSD` | Local weekly/monthly risk script | Optimization inputs (expected returns, covariance) are sensitive to regime shifts — use primarily for **risk decomposition & constraints**, not blind return-maximizing weights. |
| [**`dcajasn/Riskfolio-Lib`**](https://github.com/dcajasn/Riskfolio-Lib) | Factor Risk Budgets & Tail Risk | Inequality constraints on **factor risk contributions** plus tail-risk measures (CVaR, EVaR, Ulcer Index, worst-case mean-variance). Useful for capping hidden AI/real-rate factor concentration across `NBIS`, `BE`, `EROC`, and `RKT`. | Verify upstream | Local risk modeling (alternative/complement to `skfolio`) | Overlapping scope with `skfolio` — pick **one** primary optimizer (`skfolio` recommended for cleaner `sklearn` API and `BSD` terms) to avoid duplicated maintenance. |
| [**`openbq-org/OpenBB`**](https://github.com/openbq-org/OpenBB) | Unified Financial Data + MCP (`77.1k+` ★) | Official OpenBB Open Data Platform (`ODP`) stewarded by the OpenBQ non-profit (`OpenBB-finance/OpenBB` redirects here). `V5` (`uv.lock` + `hatchling`, native FastMCP `openbb-mcp-server`) ships **17 public/institutional provider dirs** (`bls`, `cboe`, `cftc`, `deribit`, `ecb`, `eia`, `famafrench`, `federal_reserve`, `finra`, `fred`, `government_us`, `imf`, `jodi`, `nasdaq`, `oecd`, `sec`, `tmx`) plus `openbb-technical`, `openbb-quantitative`, and `openbb-econometrics`. Net-new high-ROI pod datasets: **`eia` + `jodi`** (power/natgas/grid for `BE`/`EROC`), **`famafrench`** (factor attribution), and **`fred`/`bls`/`federal_reserve`/`oecd`/`imf`/`ecb`** (macro deep dives for `FedWatch`/`RKT`). | **`Apache-2.0`** *(V5, PR `#7677`)* | Local MCP server / research workbench | Relicensed from `AGPL-3.0-only` to `Apache-2.0` in `v5.0.0` (Sept 2026) — pin `>= 5.0.0`. **Do NOT** embed in `scripts/monitors/` CI: heavy `fastapi`/`pandas`/`scipy`/`statsmodels`/`scikit-learn` stack violates `dependency-policy`, and V5 pruned 16 commercial wrappers while still lacking `Tauric`, `Finviz`, `OptionCharts`, `GPU rent`, `Kalshi`, `CISA KEV`, and live IBKR `SLB` borrow fees. Optional future UI via `backends-for-openbb` / OpenBB Workspace. |
| [**`ranaroussi/quantstats`**](https://github.com/ranaroussi/quantstats) | PM Tearsheets & Attribution | Fast HTML tearsheets from IBKR NAV/return series vs. `SPY`/`QQQ`/`SMH` benchmarks (rolling beta, Sortino, tail ratio, underwater drawdown plots, monthly heatmaps) for periodic pod self-audits. | Verify upstream | Local monthly reporting script | Ensure return series adjusts for cash deposits/withdrawals (time-weighted return) before interpreting Sharpe/drawdown stats. |

---

## 3. Tier 2 — Multi-Agent AI Equity Research & Investment Committee Tools

These frameworks are **not** recommended for live signal generation or automated order execution. Their buy-side value is structured **pre-earnings memo drafting, bull/bear investment-committee debate, and filing cross-checks**.

| Project | Role in Pod Workflow | Notable Strength | License | Guardrails |
| :--- | :--- | :--- | :--- | :--- |
| [**`TauricResearch/TradingAgents`**](https://github.com/tauricresearch/tradingagents) (`80k+` ★) | Structured bull/bear investment-committee debate | Built by the same Tauric Research team behind the `TAURIC_API_KEY` data feed already integrated into this repo. Separates fundamental, news, sentiment, bull/bear, and risk-manager roles. | Verify upstream | Treat output as qualitative research hypotheses; cross-check every cited figure against primary SEC filings or deterministic XBRL output. |
| [**`AI4Finance-Foundation/FinRobot`**](https://github.com/ai4finance-foundation/finrobot) (`7k+` ★) | Bounded equity-research memo generation | `v2` architecture explicitly separates **deterministic pure-Python computation** (DCF/DDM/LBO/comps) from LLM narrative synthesis, with provenance/audit caveats and a native desktop cockpit. | `Apache-2.0` | Strongest alignment for large-cap US equities; verify coverage gaps on smaller-cap or FPI (`20-F`) issuers like `NBIS`. |
| [**`virattt/dexter`**](https://github.com/virattt/dexter) | Autonomous filing & financials QA | Task decomposition, step/loop limits, and self-validation checks across income statements, balance sheets, and cash flows. | Verify upstream | Useful for ad-hoc deep-dive queries; audit external data-provider API costs and data terms before connecting. |
| [**`virattt/ai-hedge-fund`**](https://github.com/virattt/ai-hedge-fund) (`59k+` ★) | Devil's-advocate / red-team lens | Runs value, growth, contrarian, and risk personas over a single ticker to surface blind spots before sizing up a theme. | Verify upstream | Upstream explicitly notes it is **not intended for real trading**. Never wire into execution or replace [`pm-decision-framework.md`](../specs/pm-decision-framework.md). |

**Hong Kong Regional API Note:** Per repository guidelines, Google AI Studio (`generativelanguage.googleapis.com`) is unavailable from Hong Kong IPs. Any agent tool run locally from Hong Kong should support Vertex AI / Google Cloud Gemini (`aiplatform.googleapis.com`, `locations/global`) or another regionally compliant model endpoint.

---

## 4. Tier 3 — Options Hedging & Low-Frequency Strategy Validation

| Project | Pod Use Case | Fit Notes | Caveats |
| :--- | :--- | :--- | :--- |
| [**`vollib/py_vollib`**](https://github.com/vollib/py_vollib) / **`QuantLib-Python`** | Options overlay pricing & shock stress-testing | When `monitor_positioning.py` or `monitor_stock.py` recommends ATM/25Δ `SPX`/`QQQ` put spreads or covered-call overwrites, lets the PM compute exact Greeks, roll-down carry, and book-level P&L across spot/vol shocks (e.g., `-5%` spot / `+5` VIX pts). | American single-stock options with dividends/borrow costs require tree/PDE models (`QuantLib`) rather than plain European Black-Scholes (`py_vollib`). |
| [**`microsoft/qlib`**](https://github.com/microsoft/qlib) *(+ `RD-Agent`)* | Historical validation of `v4.2` scorecard rules | Best-suited OSS framework for cross-sectional / multi-factor backtesting over 5–10 years of daily data — e.g., testing whether `1M`/`3M` revision momentum, `90d` Form 4 selling, and XBRL dilution thresholds actually improve Sharpe and max drawdown (addressing our Tier C calibration disclosure). | Requires clean, survivorship-bias-free historical data (free Yahoo/CSV snapshots alone are insufficient for institutional-grade backtests). |
| [**`QuantConnect/Lean`**](https://github.com/QuantConnect/Lean) (`~16k` ★) | C#/.NET + Python portfolio & options backtester | Matches this repo's C#/.NET core (`src/IbkrPortfolioAnalyzer`) and natively models equities + options overlays + IBKR brokerage rules — though C# alignment is secondary while the C# IBKR codebase remains **Low Priority / maintenance mode**. | Higher setup/data-ingestion effort than pure Python analytics; defer until Tier 1 companion scripts are running smoothly. |

---

## 5. Explicitly Rejected / Out-of-Scope Projects (Style Mismatch)

To avoid wasted engineering effort, the following popular repositories are **intentionally out of scope** for a low-frequency, long-biased thematic equity pod:

- **`Freqtrade` / `Hummingbot` / `CCXT`:** Crypto-centric intraday, arbitrage, and market-making stacks with no relevance to US equity filings, options overlays, or IBKR equities.
- **`NautilusTrader`** *(execution engine, `2.0` released Dec 2026)*: Strong Rust/Python event-driven engineering, **but optimized for tick-level / high-frequency execution**. Unnecessary operational complexity for multi-week holding periods and staged daily limit orders.
- **Candlestick / short-horizon RL frameworks (`FinRL`, `Kronos`):** Prone to overfitting short-term price noise while remaining blind to fundamental catalysts, SEC dilution, XBRL cash conversion, and credit-spread transmission.

---

## 6. Recommended 3-Phase Companion Stack & Isolation Architecture

Rather than expanding the lean `daily-market-monitors` CI runtime, deploy approved tools in a **separate local pod workbench** that consumes published CSV/Markdown outputs read-only:

```mermaid
flowchart LR
    subgraph CI["Production Repo — NELP00/daily-market-monitors (Frozen Deps)"]
        DAG["GitHub Actions 5-Wave DAG\n(06:20 HKT, 5-pkg uv allowlist)"]
        DATA["data/reports/*.md & data/*.csv"]
        WEB["web/ Dashboard (Node built-ins,\n100% client-side IBKR CSV)"]
        DAG --> DATA
        DATA --> WEB
    end

    subgraph LOCAL["Proposed Local Pod Workbench (Separate Repo / venv)"]
        P1["Phase 1 (Near-Term): edgartools + OpenBB V5 MCP\n10-K/10-Q/20-F/13F, eia, jodi, famafrench, fred"]
        P2["Phase 2 (Near-Term): skfolio + QuantStats\nFactor risk budgets, CVaR, NAV tearsheet (CSV)"]
        P3["Phase 3 (Low Priority / Deferred): IBKR Bridge\nib_async 3.x read-only OR C# TWS upgrade"]
    end

    DATA -. "read-only reports & CSVs" .-> LOCAL
    SEC["SEC EDGAR\n(Paced, Compliant UA)"] --> P1
    CSV["Local Manual CSV / NAV\n(100% Client-Side)"] --> P2
    TWS["IBKR TWS / Gateway\n(Deferred, Read-Only API)"] -. "deferred" .-> P3
    P3 -. "optional feed" .-> P2
```

| Phase | Priority | Deliverable | Scope & Exit Criteria | Dependencies / Security Gate |
| :-: | :--- | :--- | :--- | :--- |
| **Phase 1** | **Near-Term** | Local `edgartools` deep-dive template + optional `OpenBB V5` MCP (`openbb >= 5.0.0`, `Apache-2.0`) | Repeatable notebook/script extracting comparative `10-K`/`10-Q`/`20-F` statement tables, backlog/debt footnotes, and QoQ `13F` holder shifts, paired with local MCP access to `eia`, `jodi`, `famafrench`, `fred`, and `bls`. | Compliant `SEC_USER_AGENT`, local caching to respect EDGAR rate limits, zero credentials required. |
| **Phase 2** | **Near-Term** | Local `skfolio` + `QuantStats` review pack | Monthly portfolio attribution pack: realized TWR vs. `SPY`/`QQQ`/`SMH`/`GRID`, factor risk contribution vs. budgets in [`pm-decision-framework.md`](../specs/pm-decision-framework.md), and CVaR shock report (`-5%` / `-10%` equity, `+5` VIX). | Uses local manual IBKR CSV/NAV exports only (zero live TWS dependency); **never** commits account statements or NAV history to GitHub. |
| **Phase 3** | **Low Priority / Deferred** | Programmatic IBKR integration (`ib_async` `3.x`, `BSD-2-Clause` **or** C# `src/IbkrPortfolioAnalyzer` upgrade) | Pulls automated EOD `FlexReport` NAV/P&L, live positions, margin/excess liquidity, option Greeks, and **live `SLB` short-borrow fees & availability**. Currently deferred while browser CSV upload (`web/app.js`) meets active needs and the C# IBKR TWS codebase (`OpenTws.IbApi 9.79.1`) stays in low-priority maintenance mode. | Dedicated read-only TWS/Gateway `10.50.1+` API profile (or Flex token stored locally only); no order placement enabled; output excluded from git. |

> **Optional Sidecar — `openbq-org/OpenBB` `V5` (`openbb-mcp-server`):** Can be deployed in its own local `uv` environment (`openbb >= 5.0.0`, `Apache-2.0`) during Phase 1 to give local AI research sessions unified MCP access to `eia`, `jodi`, `famafrench`, `fred`, `bls`, and `openbb-quantitative` analytics without displacing `edgartools` for deep SEC footnote tables.

---

## 7. Peer-Review Checklist & Sign-Off

Reviewers should resolve the open questions below before approving Phase 1 prototyping:

### Review Questions
- **PM / Risk:**
  1. Confirm the updated 3-phase ordering (`edgartools` + `OpenBB V5` MCP → `skfolio` + `QuantStats` from manual CSVs → **deferred** IBKR programmatic / C# integration) matches the pod's current priorities.
  2. Confirm `skfolio` (over `Riskfolio-Lib`) is acceptable as the single risk-budgeting library, and specify desired benchmark set (`SPY`, `QQQ`, `SMH`, `GRID`, `XLU`).
  3. Decide whether Tier 2 (`TradingAgents` / `FinRobot`) should be piloted as a manual pre-earnings red-team memo workflow or deferred.
- **Quant / Research:**
  4. Are historical daily snapshots sufficient for initial descriptive attribution, or do we want to budget a survivorship-bias-free EOD dataset before attempting `qlib` / `LEAN` scorecard backtesting?
  5. Confirm options stress-test scope: European proxy (`py_vollib`) vs. American + dividend/borrow (`QuantLib-Python`).
- **Engineering / Security:**
  6. Confirm companion tools live in a **separate local repository** (or strictly untracked local `venv`) so `NELP00/daily-market-monitors` keeps its 5-package CI allowlist and zero-dep `web/`.
  7. Verify licenses on all remaining shortlisted repos marked *Verify upstream* before adoption. For OpenBB, note that `openbq-org/OpenBB` V5 (`>= 5.0.0`) is **`Apache-2.0`** (relicensed from `AGPL-3.0-only` in PR `#7677`) — pin `openbb >= 5.0.0` to avoid pre-V5 `AGPLv3` releases. (`ib_async` is verified **`BSD-2-Clause`**.)
  8. When Phase 3 (IBKR integration) is eventually un-deferred, decide whether to adopt `ib_async 3.x` (Python, protobuf/FlexReport) or upgrade `src/IbkrPortfolioAnalyzer` (`OpenTws.IbApi 9.79.1` → IBKR `10.50+` C# API), and sign off on a strictly **read-only** API configuration with zero account statements, tokens, or `SLB` snapshots entering version control.

### Reviewer Sign-Off

| Role | Reviewer | Decision (`Approve` / `Approve w/ Changes` / `Defer`) | Date | Notes |
| :--- | :--- | :--- | :--- | :--- |
| **PM / Risk** | _TBD_ | _Pending_ | _YYYY-MM-DD_ | — |
| **Quant / Research** | _TBD_ | _Pending_ | _YYYY-MM-DD_ | — |
| **Engineering / Security** | _TBD_ | _Pending_ | _YYYY-MM-DD_ | — |
