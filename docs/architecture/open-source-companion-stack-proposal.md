# Open-Source Companion Trading & Research Stack — RFC

Non-normative proposal *(no CI runtime dependency changes approved)* — updated `2027-01-02`. Companion docs: [`clean-architecture-and-code-standards.md`](./clean-architecture-and-code-standards.md), [`workflow-loops-and-architecture-spec.md`](./workflow-loops-and-architecture-spec.md), [`pm-decision-framework.md`](../specs/pm-decision-framework.md). Gates: [`verify_gates.py`](../../scripts/ops/verify_gates.py) (`architecture-and-docs`, `dependency-policy`).

## 1. Mandate Fit & Hard Guardrails

Evaluates companion OSS tools for a **low-frequency, long-biased thematic equity pod** on IBKR:
- **Horizon & book:** Multi-week to multi-quarter theses on an EOD cadence (`06:20 HKT` DAG); `40%–140%` Gross / `10%–115%` Net hedged with cash, ETF pairs (`SMH`, `GRID`, `SPY`, `QQQ`), and index/single-name options.
- **Active focus names ([`watchlist.json`](../../data/watchlist.json)):** `NBIS`, `BE`, `EROC`, `RKT`, `NVDA`, `AVGO`.

**Non-negotiable guardrails:**
1. **Frozen CI allowlist:** [`pyproject.toml`](../../pyproject.toml) / [`uv.lock`](../../uv.lock) stay restricted to the 5 runtime packages (`httpx`, `tenacity`, `pydantic`, `beautifulsoup4`, `jinja2`). Companion tools run strictly **locally** in a separate repo or untracked `venv`.
2. **Client-side privacy & zero-dep `web/`:** `web/` stays Node.js 22 built-ins only; IBKR CSV reconciliation stays 100% client-side. Never upload brokerage statements/positions to external SaaS or LLM APIs, and never commit account statements, NAV series, or tokens to Git.
3. **Human PM execution only:** All outputs are decision-support inputs under [`pm-decision-framework.md`](../specs/pm-decision-framework.md) — no autonomous order placement. Any local Gemini integration from Hong Kong must use Vertex AI (`aiplatform.googleapis.com`, `locations/global`) with `google-genai` / Gemini 4 (not AI Studio or deprecated SDKs).

## 2. Shortlisted Companion Stack

Tools below close remaining `Coverage Boundary` gaps not addressed by the daily monitors, [`eval_positioning_signals.py`](../../scripts/ops/eval_positioning_signals.py), or [`socratic-ic-grill`](../../.agents/skills/socratic-ic-grill/SKILL.md).

### 2.1 Core Complements (Phased Rollout)

| Project | Phase | Gap Closed | License | Boundary & Key Caveats |
| :--- | :---: | :--- | :--- | :--- |
| [**`dgunning/edgartools`**](https://github.com/dgunning/edgartools) | **1** *(Near-Term)* | Full as-filed `10-K`/`10-Q`/`20-F` statements, footnotes (`BE` backlog, `NBIS` `20-F`, `EROC` Up-C, `NVDA`/`AVGO` segment & customer concentration), `DEF 14A` comp tables, and QoQ `13F` holdings beyond `companyfacts` JSON. | Verify upstream | Local notebooks/CLI; requires compliant `SEC_USER_AGENT` and local EDGAR pacing (`pandas`/`pyarrow` stay outside CI). |
| [**`skfolio/skfolio`**](https://github.com/skfolio/skfolio) | **2** *(Near-Term)* | `scikit-learn`-style factor risk decomposition, CVaR/CDaR drawdown budgets, HRP, and Black-Litterman constraints across `NBIS`/`BE`/`EROC`/`NVDA`/`AVGO`/`RKT` + ETF hedges. | `BSD-3-Clause` | Local monthly/weekly script over manual IBKR CSVs; use for **risk budgeting & constraints**, not blind return optimization. |
| [**`ranaroussi/quantstats`**](https://github.com/ranaroussi/quantstats) | **2** *(Near-Term)* | Monthly PM HTML tearsheets from IBKR NAV vs. `SPY`/`QQQ`/`SMH`/`GRID` (rolling beta, Sortino, tail ratio, underwater drawdowns). | Verify upstream | Local reporting script; compute cash-flow-adjusted time-weighted returns (TWR) first. |
| [**`ib-api-reloaded/ib_async`**](https://github.com/ib-api-reloaded/ib_async) | **3** *(Deferred)* | Active `ib_insync` successor (`v3.x`, Python `3.11+`, IBKR Dec 2026 protobuf / `TWS/Gateway 10.50.1+`): HTTPS `FlexReport` NAV/P&L, live positions/margin/Greeks, and **live `SLB` short-borrow fees & availability**. | `BSD-2-Clause` | Deferred while browser CSV upload in `web/app.js` covers active reconciliation (legacy C# client removed). Keep strictly **read-only** when adopted. |

### 2.2 Deferred Specialized Analytics

| Project | Use Case | Why Narrow / Deferred |
| :--- | :--- | :--- |
| [**`QuantLib-Python`**](https://github.com/lballabio/QuantLib-SWIG) / [**`vollib/py_vollib`**](https://github.com/vollib/py_vollib) | Multi-leg options overlay shock grids (`-5%` spot / `+5` VIX) and American dividend/borrow pricing. | Layer 0 [`valuation_earnings.py`](../../scripts/common/core_analysis/valuation_earnings.py) and [`vol_signals.py`](../../scripts/common/core_analysis/vol_signals.py) already cover variance-stripped earnings straddles and VRP diagnostics; `QuantLib` is only needed for book-level multi-leg P&L stress grids (use `QuantLib` over `py_vollib` for American single-stock options). |
| [**`microsoft/qlib`**](https://github.com/microsoft/qlib) | 5–10 year cross-sectional multi-factor backtesting of stock (`v4.2`/`v4.3`) and positioning (`Logic v2` + GMI Phases 1–5) scorecard rules. | Near-term 60–90 session diagnostic calibration is already handled in-repo by stdlib-only [`eval_positioning_signals.py`](../../scripts/ops/eval_positioning_signals.py); `qlib` requires a paid, survivorship-bias-free historical dataset before backtests are meaningful. |

## 3. Out of Scope or Superseded In-Repo

Excluded to prevent duplicated maintenance, heavy sidecars, or style mismatch:
- **Superseded in-repo:**
  - `OpenBB V5` — FRED `IORB`/`NFCI`, 5 Kalshi macro series, Ornn OCPI/OTPI, and Tauric 260D OHLCV are already live in `scripts/monitors/`; remaining `eia`/`jodi`/`famafrench` gaps do not justify maintaining a heavy FastAPI/scientific stack.
  - Multi-agent IC debate/memo frameworks (`TradingAgents`, `ai-hedge-fund`, `FinRobot`, `dexter`) — [`socratic-ic-grill`](../../.agents/skills/socratic-ic-grill/SKILL.md) + Playbook 04 Section E already cover interactive IC pre-mortem & bull/bear grilling with hard `T+0` fast-de-risk and client-side privacy guardrails; deterministic filing extraction belongs in `edgartools`.
- **Redundant with shortlisted tools:** `Riskfolio-Lib` (overlaps `skfolio`), `QuantConnect/Lean` (legacy C# project removed; `qlib` covers Python backtesting).
- **Style mismatch:** Crypto/intraday/HFT stacks (`Freqtrade`, `Hummingbot`, `CCXT`, `NautilusTrader`) and short-horizon price-RL frameworks (`FinRL`, `Kronos`).

## 4. Isolation Architecture & Rollout

Generated monitor CSVs, SVGs, and reports live in **Firestore** (`ibkr-portfolio-db`, synced by [`sync_firestore.py`](../../scripts/ops/sync_firestore.py)) rather than Git. The local workbench consumes them read-only via Cloud Run HTTP endpoints (`/api/history/<file>.csv`, `/brief/<hub>.md`) or `sync_firestore.py pull`:

```mermaid
flowchart LR
    subgraph PROD["Production — GitHub Actions + Cloud Run / Firestore (Frozen Deps)"]
        DAG["5-Wave DAG\n(06:20 HKT, 5-pkg uv allowlist)"]
        FS["Firestore + Cloud Run\n(/api/history/*.csv, /brief/*.md)"]
        WEB["web/ Dashboard\n(Node 22 built-ins, client-side IBKR CSV)"]
        DAG -- "sync_firestore.py push" --> FS
        FS --> WEB
    end

    subgraph LOCAL["Proposed Local Pod Workbench (Separate Repo / venv)"]
        P1["Phase 1 (Near-Term): edgartools\n10-K/10-Q/20-F footnotes, 13F, DEF 14A"]
        P2["Phase 2 (Near-Term): skfolio + QuantStats\nFactor risk budgets, CVaR, TWR tearsheets"]
        P3["Phase 3 (Deferred): ib_async 3.x\nRead-only FlexReport & live SLB fees"]
    end

    FS -. "read-only HTTP / sync_firestore.py pull" .-> LOCAL
    SEC["SEC EDGAR\n(Paced, Compliant UA)"] --> P1
    CSV["Local Manual IBKR CSV / NAV\n(100% Client-Side)"] --> P2
    TWS["IBKR TWS / Gateway 10.50+\n(Deferred, Read-Only)"] -. "deferred" .-> P3
    P3 -. "optional feed" .-> P2
```

| Phase | Deliverable | Exit Criteria | Security / Ops Gate |
| :-: | :--- | :--- | :--- |
| **1** | Local `edgartools` filing notebook/script | Repeatable extraction of `10-K`/`10-Q`/`20-F` statements, key footnotes, `DEF 14A`, and QoQ `13F` shifts for watchlist names. | Compliant `SEC_USER_AGENT`, local EDGAR disk cache, zero secrets. |
| **2** | Local `skfolio` + `QuantStats` monthly pack | Realized TWR vs. `SPY`/`QQQ`/`SMH`/`GRID`, factor risk contribution vs. [`pm-decision-framework.md`](../specs/pm-decision-framework.md) budgets, and CVaR shock report (`-5%`/`-10%` equity, `+5` VIX). | Manual local IBKR CSVs only; statements & NAV excluded from Git. |
| **3** | Read-only `ib_async 3.x` bridge *(deferred)* | Automated EOD `FlexReport` NAV/P&L, margin/excess liquidity, live Greeks, and `SLB` short-borrow fees. | Dedicated read-only TWS/Gateway `10.50.1+` profile or local Flex token; order placement disabled; zero outputs in Git. |

## 5. Open Decisions Before Prototyping

1. **Benchmarks & risk budget:** Confirm `skfolio` benchmark set (`SPY`, `QQQ`, `SMH`, `GRID`, `XLU`) and whether Phase 1 (`edgartools`) + Phase 2 (`skfolio` + `QuantStats`) should live in a dedicated private local repo.
2. **Licenses:** Verify upstream licenses for `edgartools` and `quantstats` before pinning (`skfolio` is `BSD-3-Clause`; `ib_async` is `BSD-2-Clause`).
3. **Deferred triggers:** Confirm we defer `QuantLib` (until multi-leg options overlays grow beyond single-spread heuristics), `qlib` (until budgeting a survivorship-bias-free EOD dataset), and `ib_async` (until live `SLB` fees or automated `FlexReport` are needed).
