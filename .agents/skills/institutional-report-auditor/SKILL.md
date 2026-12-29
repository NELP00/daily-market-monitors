---
name: institutional-report-auditor
description: Read-only buy-side PM audit rubric for reviewing any daily market monitor report and script before shipping, checking relative benchmarks, flow convexity, data hygiene, portfolio transmission, and free-vs-paid boundaries.
---

# Institutional Market Report Auditor (Buy-Side Quality Gate)

Use this skill as a **read-only reviewer** (or QA subagent) whenever a new daily monitor is built or an existing monitor is upgraded. Audit both the **generated Markdown report (`data/reports/<id>.md`)** and the **source script (`scripts/monitors/monitor_*.py`)**.

> **Target Mandate Scope:** Audit every monitor for a **low-frequency, long-biased thematic pod** (EOD cadence, multi-week to multi-quarter holding horizon — see `docs/specs/pm-decision-framework.md`). Focus on multi-day/multi-quarter thesis, credit, macro, and sizing transmission rather than treating missing HFT/intraday microstructure as defects (while still disclosing those blind spots honestly in Gate 5).

## Five Mandatory Buy-Side Audit Gates

### Gate 1: Relative Benchmark & Driver Decomposition
Never accept raw standalone numbers without context that separates **idiosyncratic signal from broad market beta**:
- **Credit:** Compare issuer spread against a non-AI / broad-market benchmark (e.g., `ORCL` vs. `Ford` non-AI BBB-/BB+, `CRWV` vs. Hyperscalers, Excess Basis stripping out UST–SOFR swap spread).
- **Rates:** Decompose nominal yields into **Real Yields (TIPS) + Breakeven Inflation + 5Y5Y Forward** and state current **EFFR / Implied Terminal Rate**.
- **Themes / Equities:** Compare against sector/style benchmarks (`CIBR` vs. `IGV` Software & `QQQ`; single stocks vs. curated live peer comps with `EV/Sales`, `Fwd P/E`, `Sales Q/Q`, `GM`).

### Gate 2: Flow Direction, Curve Slope & Trigger Convexity
Static scores mask inflection points. Verify the report captures **direction and cliffs**:
- **Positioning:** `1W RV` vs. `1M RV` (Vol-Control buying vs. selling), `VIX9D`/`VVIX`/`SKEW`, exact 20/50/200-DMA trigger prices, Trigger-Cliff alerts (`±1.5%` of 50D/200D), and 1-week shock scenarios.
- **Credit / Rates:** Curve slope (`2s5s`, `5s10s`, `3M10Y`, `5s30s`), curve-move classification (`Bear Flattener`, `Bear Steepener`, etc.), and trend-aware regimes (`WIDENING` vs. `TIGHTENING`).
- **Single Stocks:** Exact 20/50/200-DMA dollar triggers, `1σ` weekly move, `IV − 1M RV` (VRP), and `%` upside/downside to mean target.

### Gate 3: Data Hygiene, Liquidity & Distortion Guards
Inspect the live output for subtle traps:
- **Liquidity / Staleness:** Surface zero-trade CDS marks, Kalshi open interest/spread width, and thin-volume holiday tape (`SPY RelVol < 0.65x`).
- **Noise Guards:** Flag TRACE odd-lot retail spikes (`3D median` + `⚠️`), quarterly COT roll-week noise & `ZN`/`ES` basis-trade distortion, and non-US ticker collisions (`LSE:RKT` Reckitt vs. `NYSE:RKT` Rocket).
- **Filing & Calendar Accuracy:** Verify `13D` = **active/control stake** (never passive), `13G` = passive, past Finviz earnings dates are labeled `(past)`, and SEC HTML cover-page boilerplate is stripped.
- **Live Universe Hygiene:** Confirm no acquired/delisted tickers (e.g. `CYBR`, `COOP`) remain hardcoded in peer or theme lists.

### Gate 4: Actionable Portfolio Transmission
Every report must explicitly answer **"So what for sizing?"**:
- Top-line **Regime / Setup Banner** + concise **Desk Stance / Alerts** (cluster insider selling, dilution filings, extreme short crowding, macro veto).
- Explicit read-across to active watchlist themes (`NBIS`, `BE`, `EROC`, `RKT`) via local repo CSVs (`gpu-rent-history.csv`, `ai-credit-history.csv`, `fedwatch-history.csv`, `positioning-history.csv`).

### Gate 5: Honest Free-vs-Paid Coverage Boundary (Blocking Gate)
Every generated report (`data/reports/<id>.md`) MUST contain an explicit, domain-specific **`Coverage Boundary`** Markdown section before the footer — **fail the audit** if it is missing or reduced to generic boilerplate. Verify it concretely states:
- What the free public feeds **cannot** observe (e.g., prime-brokerage gross/net leverage, bilateral private GPU-SPV covenants, signed 0DTE dealer GEX, live stock-borrow `CTB`/utilization, FactSet forward consensus revisions, private cluster take-or-pay discounts, live UMBS OAS/`MOVE`).
- Structural lag or distortion in the free proxies actually used (e.g., 3–5d CFTC COT lag, unsigned options volume, bi-monthly Short Interest lag, TRACE block-size caps).

Mechanical precheck (run first, then judge quality yourself): `python3 scripts/ops/verify_gates.py` (`coverage-boundary` gate). It proves presence only — the script heading plus a unit test — not that the content is domain-specific, which stays your call. A published report that predates the gate shows as `WARN` (stale); audit the **script's rendered output** (its unit test fixture) in that case and say so in the verdict rather than failing a report that simply has not re-run yet.

## Scoring & Verdict Rules

Score each gate `PASS` / `PARTIAL` / `FAIL` with a cited line or value as evidence — no evidence, no `PASS`.
- **Gate 5 `FAIL` or any gate `FAIL` on a number that could mislead sizing (stale mark, wrong filing type, collision ticker) ⇒ verdict `BLOCK`.**
- Only `PARTIAL`s ⇒ `SHIP WITH FOLLOW-UPS` (list them as free upgrades).
- All `PASS` ⇒ `SHIP`.
- Institutional readiness % = share of gates `PASS` (a `PARTIAL` counts half). State plainly whether the report is sufficient on its own for sizing (it almost never is for credit/positioning without the paid gaps below).

## Audit Output Format
Return:
1. **Gate table** — Gates 1–5 with `PASS`/`PARTIAL`/`FAIL` and cited evidence, then the **Verdict** (`SHIP` / `SHIP WITH FOLLOW-UPS` / `BLOCK`) and readiness %.
2. **Concrete Flaws Visible in Today's Live Numbers** (cite exact lines/values).
3. **Free ($0) Actionable Upgrades** vs. **Highest-ROI Paid Data Gaps**.
