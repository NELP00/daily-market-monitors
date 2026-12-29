# Portfolio-Level PM & Trader Decision Specification

**Document Version:** `1.3`  
**Effective Date:** `2026-12-29`  
**Status:** Normative cross-monitor decision, capital-allocation, trade-lifecycle, and client-side IBKR reconciliation specification  
**Companion Domain Specs:**
- Systematic Positioning: [`scorecard.md`](./positioning/scorecard.md), [`regime.md`](./positioning/regime.md), [`vol-options.md`](./positioning/vol-options.md)
- AI Credit Stress: [`regime-scorecard.md`](./ai-credit/regime-scorecard.md)
- FedWatch & US Rates: [`architecture-and-methodology.md`](./fedwatch/architecture-and-methodology.md)
- Cloud GPU Rental Pricing: [`architecture-and-methodology.md`](./gpu-rent/architecture-and-methodology.md)
- Cybersecurity Theme: [`architecture-and-methodology.md`](./cybersecurity/architecture-and-methodology.md)
- Stocks Watchlist: [`scorecard.md`](./stock/scorecard.md), [`execution-vol-options.md`](./stock/execution-vol-options.md), [`cross-monitor.md`](./stock/cross-monitor.md)
- System Architecture & CI Gates: [`workflow-loops-and-architecture-spec.md`](../architecture/workflow-loops-and-architecture-spec.md), [`verify_gates.py`](../../scripts/ops/verify_gates.py)

**Consumer & Reconciliation Surface:**
- Client-side web dashboard: [`web/app.js`](../../web/app.js)
- Local .NET core analyzer: [`PortfolioAnalyzer.cs`](../../src/IbkrPortfolioAnalyzer/Analysis/PortfolioAnalyzer.cs)
- Manual research & debrief workflows: [`04-gemini-notebooks-and-thesis-hubs.md`](../../playbooks/04-gemini-notebooks-and-thesis-hubs.md)

> **Normative Language:** The key words **MUST**, **MUST NOT**, **REQUIRED**, **SHOULD**, **SHOULD NOT**, and **MAY** in this document are to be interpreted as described in RFC 2119.

---

## 1. Purpose, Mandate Profile, Model Tiers, Non-Goals & Privacy Invariant

This specification unifies the 6 individual daily market monitors into a single deterministic **portfolio-level decision contract**. Where monitor specs emit isolated labels and relative multipliers (e.g., `0.25x`, `0.5x`, `MAX DEFENSIVE`, `CAUTIOUS`), this document defines **how those signals compose** into:
1. Binding **Gross, Net, and Cash `% NAV` book envelopes**.
2. **Correlated theme and sector risk caps** across overlapping AI, Power, Cyber, and Rates exposures.
3. **Volatility-normalized single-name `% NAV` targets** and options/pair-hedge accounting rules.
4. **Asymmetric hysteresis**, **entry tranching**, **profit-taking**, and **3-trigger invalidation stops**.
5. **100% client-side IBKR portfolio reconciliation** rules using exact fields from [`PortfolioAnalyzer.cs`](../../src/IbkrPortfolioAnalyzer/Analysis/PortfolioAnalyzer.cs) and [`web/app.js`](../../web/app.js).

### 1.1 Target Desk & Mandate Profile (Low-Frequency Long-Biased Thematic Pod)

- **Trading Frequency & Holding Horizon:** Low-frequency discretionary (`06:20–06:45 HKT` settled EOD batch cadence; multi-week to multi-quarter core thesis holding period; weekly/tactical sizing adjustments; low portfolio turnover).
- **Pod Archetype:** **Long-biased thematic pod** — concentrated high-conviction core equity themes (AI Infra/Neocloud, AI Power Grid, Cybersecurity, US Rates/Mortgage Beta) managed inside a dynamic `40%–140%` Gross / `10%–115%` Net envelope using cash buffers, vol-surface index hedges (`SPX`/`QQQ`/`VIX`), and selective OLS theme ETF pair hedges (`SMH`/`GRID`/`XLF`/`IGV`) rather than a high-turnover single-name short book.
- **Signal-to-Horizon Alignment:** Settled EOD macro, credit (`5Y CDS` / TRACE), GPU clearing settles, SEC XBRL cash quality, Treasury nominal/real curves, and 21D Vol-Control roll-offs act as an intentional **noise filter** for multi-week/multi-quarter decisions where intraday ticks add churn rather than fundamental edge.
- **Distinction vs. Market-Neutral Multi-Manager Pods:** This mandate is **not** a tight-stop market-neutral pod (`200%–350%` gross, `±5%–10%` net, `-3%` to `-5%` stop-out, active single-name borrow book). Adapting this framework to a market-neutral pod would require tightening Tier C Gross/Net/drawdown budgets (Sections 3, 5, 7.4) and adding paid stock-loan (`CTB`) and prime-brokerage feeds.

### 1.2 Model-Tier Classification & Calibration Disclosure

| Tier | Definition | Examples in This Specification |
| :--- | :--- | :--- |
| **Tier A — Exact Identities** | Zero-parameter mathematical, accounting, or canonical contract rules | IBKR NAV, Gross/Net, `HHI`, `Top-N` concentration arithmetic; exact monitor regime/directive strings; exact DMA trigger prices; `<= 7d` cross-CSV freshness TTL checks. |
| **Tier B — Street-Standard Quantitative Rules** | Established institutional risk-scaling conventions | Volatility-targeted single-name scaling (`sigma_target / sigma_eff`); `1σ` weekly NAV risk cap (`1.0% NAV`); 60D OLS pair-hedge notional (`hedge_per_100`, gated on `R² >= 0.25`); `ATR(14)`-anchored stop and extension bands. |
| **Tier C — Discretionary PM Risk Guardrails** | Auditable, mandate-configurable risk limits (not fitted via ML/regression) | `% NAV` Gross/Net envelopes; base conviction weights (`W_base`); correlated theme caps; asymmetric hysteresis confirmation periods; rebalance drift deadband; trailing 20-session drawdown circuit breakers. |

> **Validation Status Disclosure:** All Tier C parameters in this specification are transparent, auditable **discretionary PM risk guardrails**, **not** historically backtested or statistically optimized alphas. Desk mandates **MAY** tighten or override numeric caps explicitly in writing before trading, provided the conflict precedence (`min()`), fail-closed hygiene gates, and privacy rules remain intact.

### 1.3 Hard Client-Side Privacy Invariant (`INV-PM-1`)

Raw IBKR brokerage CSV exports, account numbers, trade confirmations, and dollar NAV figures **MUST** remain 100% client-side inside [`web/app.js`](../../web/app.js) or the local .NET [`PortfolioAnalyzer.cs`](../../src/IbkrPortfolioAnalyzer/Analysis/PortfolioAnalyzer.cs) process. They **MUST NOT** be transmitted to Cloud Run, committed to GitHub, logged in `data/`, or pasted into external LLMs. Manual Gemini prompts in [`04-gemini-notebooks-and-thesis-hubs.md`](../../playbooks/04-gemini-notebooks-and-thesis-hubs.md) **MUST** receive anonymized `% NAV` weights only (no dollar totals or account identifiers).

### 1.4 Non-Goals

- **No automated order routing:** This spec governs human-reviewed PM sizing and trader execution; it does **not** authorize live TWS/IBKR API order placement.
- **No intraday HFT / 0DTE market-making:** Signal cadence is daily (`06:20–06:45 HKT`) anchored to settled EOD data, not tick-level execution algorithms.
- **No substitute for paid institutional risk feeds:** Free/public and optional Tauric feeds cannot observe prime-brokerage Gross/Net leverage, live stock-borrow `CTB`/utilization, or signed customer-origin dealer `GEX` (see Section 11.2).

---

## 2. 5-Level Decision Waterfall & Cross-Monitor Conflict Precedence

Every sizing or trade decision **MUST** pass top-to-bottom through Levels 0–4.

```mermaid
flowchart TD
    L0["Level 0: Data Hygiene & Staleness Gate (<=7d TTL, Feed Provenance, Liquidity Vetoes)"]
    L1["Level 1: Portfolio Book Envelope (positioning Directive, forced_unwind & fedwatch Overlay)"]
    L2["Level 2: Correlated Theme & Sector Caps (ai-credit, gpu-rent, cybersecurity & fedwatch)"]
    L3["Level 3: Single-Name Sizing & Hard Vetoes (stock Directive, Hard Caps & Vol Normalization)"]
    L4["Level 4: Instrument Expression, Pair Hedge & Lifecycle (Options, OLS Hedge, Hysteresis & Stops)"]

    L0 --> L1 --> L2 --> L3 --> L4
    L0 -. "FAIL-CLOSED: Freeze New Adds" .-> HALT["Hold / Reduce / Verify Feeds Only"]
```

### 2.1 Binding Precedence Rule (`Most-Restrictive-Wins` / `min()` Composition)

Tighter upstream caps **ALWAYS** override constructive downstream signals. No single-stock setup, options cheapness metric, or theme breakout **MAY** expand exposure above a binding Level 0–2 constraint:

`W_target(i) = min(W_vol(i) * m_stock(i), W_theme_rem(i), W_book_rem)`

### 2.2 Cross-Monitor Conflict Resolution Table

| # | Conflict Scenario | Winning Rule & Mandatory Action |
| :-: | :--- | :--- |
| **1** | Single-stock `UPTREND` (`0.5x`–`1.0x`) vs. `positioning` `MAX DEFENSIVE / DE-GROSS — FORCED LIQUIDATION GUARD` or `MECHANICAL FLUSH` | **Level 1 book envelope wins:** Freeze net-new gross long adds; cap or hedge existing core positions so aggregate portfolio Gross/Net stays inside the `MAX DEFENSIVE` envelope. |
| **2** | `stock` `BE`/`EROC` constructive setup vs. `ai-credit` `DEFENSIVE / CUT LEVERAGED AI BETA` or `transmission_stage == SYSTEMIC HYPERSCALER CONTAGION` | **Level 2 credit cap wins:** Cut `AI Datacenter & Power Super-Cluster` to `0.25×` (`<= 7.5% NAV` unhedged net) or neutralize factor exposure via OLS `GRID` pair-hedge (`R² >= 0.25`). |
| **3** | `cybersecurity` `PARABOLIC / CROWDED BREAKOUT` (`NEUTRAL / NO NEW GROSS — TRIM EXTENDED`) vs. `positioning` `CONSTRUCTIVE` | **Level 2 theme cap wins:** Cap Cyber exposure at `<= 10% NAV`; trim extended longs above 20-DMA or pair `Long Cyber Leaders / Short IGV`. |
| **4** | `gpu-rent` clearing settle drops `<= -8%` (30D/MoM) vs. `NBIS` price bounce | **Level 2 collateral modifier wins:** Apply `0.75×` haircut to `ai_neocloud` sub-cap and require an explicit thesis check before any add. |
| **5** | `stock` cheap VRP (`<= -5%`) vs. illiquid options (`< 1,000` daily contracts or front ATM bid-ask `>= 12%`) | **Level 0 / Priority 1 liquidity veto wins:** Execute **Cash delta only**; multi-leg options structures are prohibited due to slippage. |
| **6** | Core feed `DATA UNAVAILABLE` / `HOLD / VERIFY CREDIT FEEDS` or upstream CSV `> 7d` stale | **Level 0 fail-closed gate wins:** Freeze new adds in the affected scope until feeds recover and freshness returns to `<= 7d`. |
| **7** | Pure `$0` zero-key mode (`TAURIC_API_KEY` unset) vs. full mode | **Conservative degradation:** Apply a `0.85×` confidence cap on single-stock sizing where options Greeks/chain liquidity or C2C RV are unavailable, suppress unverified option-Greeks expressions, and rely on `$0` Yahoo/CBOE/Finviz/FINRA fallbacks. |

---

## 3. Portfolio Book Envelope (Mapping `positioning` & `fedwatch`)

**Reference Mandate Profile:** Low-Frequency Long-Biased Thematic Pod (concentrated core longs with tactical cash, ETF pair-hedge, and index-options overlays). Bracketed values indicate a strict **Long-Only Cash-Buffered** variant where different.

### 3.1 Five Canonical `positioning` PM Book Directives

Synced verbatim with [`docs/specs/positioning/scorecard.md`](./positioning/scorecard.md):

| `positioning` PM Book Directive | Score / Breaker | Gross `% NAV` | Net `% NAV` | Min Cash | Index Hedge Policy (`vol-options.md`) | New Long Adds |
| :--- | :--- | :---: | :---: | :---: | :--- | :--- |
| `HOLD / VERIFY POSITIONING FEEDS` *(or `DATA UNAVAILABLE`)* | Core feeds missing | Hold prior cap | Hold prior cap | Preserve cash | Maintain existing hedges | **Freeze net-new gross long adds** *(fail-closed, `INV-PM-2`)* |
| `MAX DEFENSIVE / DE-GROSS — FORCED LIQUIDATION GUARD` | `forced_unwind` or `<= -10` | `40%–65%` *(LO `<= 50%`)* | `10%–35%` *(beta-adj `<= 0.35`)* | `>= 35%` | Mandatory per `recommend_hedge_structure` | **Freeze net-new gross long adds** |
| `DEFENSIVE / HEDGED — TRIM HIGH-BETA GROSS, TIGHT NET, OWN CHEAP INDEX PUTS` | `-9..-3` | `65%–90%` | `35%–55%` | `>= 20%` | Index hedges covering `25%–50%` of high-beta net | Tactical `<= 0.5x` at support only |
| `NEUTRAL / SELECTIVE — CAP GROSS, TIGHT NET, OWN INDEX HEDGES` | `-2..+1` | `85%–110%` | `55%–75%` | `>= 10%` | Opportunistic hedges on rich skew / cheap VRP | Standard `<= 0.85x–1.0x` on clean setups |
| `CONSTRUCTIVE — HOLD CORE GROSS, ADD ON 20D PULLBACKS` | `+2..+4` | `100%–125%` *(LO `85%–95%`)* | `75%–95%` | `>= 5%` | Light tail carry only if `VIX <= 16` & flat skew | Stage core adds on 20D pullbacks |
| `EXPAND GROSS & NET (+15-25% BETA) — PRESS BREAKOUTS` | `>= +5` | `115%–140%` *(LO `95%–100%`)* | `90%–115%` *(LO `95%–100%`)* | `0%–5%` | Optional cheap OTM puts if flat skew | Press breakouts on `1.0x` names |

### 3.2 Seven Canonical `fedwatch` Rates Regime Overlays

Synced verbatim with `classify_rates_regime` in [`docs/specs/fedwatch/architecture-and-methodology.md`](./fedwatch/architecture-and-methodology.md):

| `fedwatch` Rates Regime | Net Ceiling Adjustment | Duration / Rate-Sensitive (`mortgage_fintech` / `RKT`) Overlay |
| :--- | :---: | :--- |
| `DATA UNAVAILABLE` | `0 pp` *(freeze adds)* | Fail-closed: freeze new rate-sensitive adds until curve/Fed feeds recover (`INV-PM-2`). |
| `INFLATION UNANCHORING` | **`-10 pp`** | Hard cap `mortgage_fintech` (`RKT`) at `<= 0.5x` until `10Y UST < 4.75%` or `10Y Real < 2.50%` (and inflation breakevens re-anchor). |
| `REAL-RATE SHOCK (5%+ UST)` | **`-10 pp`** | Hard cap `mortgage_fintech` (`RKT`) at `<= 0.5x` until `10Y UST < 4.75%` or `10Y Real < 2.50%`. |
| `HAWKISH REPRICING` | `0 pp` | Freeze gross/leverage expansion in rate-sensitive and housing names. |
| `EASING / RECESSIONARY FLIGHT-TO-SAFETY` | **`-10 pp`** | Cuts paired with falling breakevens or bond/credit stress: cap cyclical/high-beta adds (`RKT`, `NBIS`, `BE`). |
| `RESTRICTIVE / HIGHER-FOR-LONGER` | `0 pp` | Neutral overlay; require positive fundamental/earnings execution for adds. |
| `EASING / CUT CYCLE` *(disinflationary)* | `0 pp` | Full duration/rate-sensitive budget unlocked (unless credit-recession driven). |
| `GOLDILOCKS / CONSTRUCTIVE` | `0 pp` | Full duration/rate-sensitive budget unlocked *(requires `real10y < 2.00%` known, no credit stress, `MOVE < 110`)*. |

---

## 4. Correlated Theme & Sector Risk Caps

To prevent hidden factor concentration across superficially distinct tickers, active exposures mapped via `TICKER_PROFILES` ([`docs/specs/stock/cross-monitor.md`](./stock/cross-monitor.md)) and [`cybersecurity`](./cybersecurity/architecture-and-methodology.md) **MUST** roll up into 3 explicit risk clusters:

### 4.1 `AI Datacenter & Power Super-Cluster` (`NBIS`, `BE`, `EROC`)

- **Base Cap:** `30.0% NAV` (hard ceiling `35.0% NAV`).
- **Sub-Caps:** `ai_neocloud` (`NBIS`) `<= 15.0% NAV`; `ai_power_grid` (`BE`, `EROC`) `<= 20.0% NAV`.
- **Scaling via `ai-credit` Directives & `transmission_stage`** (verbatim from [`docs/specs/ai-credit/regime-scorecard.md`](./ai-credit/regime-scorecard.md)):

| `ai-credit` Directive / `transmission_stage` | Cluster Multiplier | Effective Cluster Cap | Operational Rule |
| :--- | :---: | :---: | :--- |
| `RISK-ON / FUNDING NORMALIZING` or `CONSTRUCTIVE / QUALITY AI INFRA ONLY` | `1.00×` | `30.0% NAV` | Full budget available (subject to sub-caps & L1). |
| `SELECTIVE / HEDGE SPV & DURATION` | `0.75×` | `22.5% NAV` | Favor pair-hedges / collars on leveraged or duration-heavy names. |
| `CAUTIOUS / NO NEW NEOCLOUD ADDS` | `0.50×` | `15.0% NAV` | **`0%` new adds in `ai_neocloud` (`NBIS`)**; `ai_power_grid` adds permitted only if `transmission_stage == CONTAINED TO NEOCLOUD / SPV`. |
| `DEFENSIVE / CUT LEVERAGED AI BETA` or `transmission_stage == SYSTEMIC HYPERSCALER CONTAGION` | `0.25×` | `<= 7.5% NAV` *(unhedged net)* | Mandatory trim or OLS beta pair-hedge (`SMH` / `GRID`). |
| `HOLD / VERIFY CREDIT FEEDS` *(or missing v4.1 scorecard block)* | Fail-closed | Freeze adds | No new adds in cluster; apply conservative `0.50×` fallback if live CDS/bonds confirm `ELEVATED`. |

- **`gpu-rent` Collateral Modifier:** Enforced in **both** [`monitor_ai_credit.py`](../../scripts/monitors/monitor_ai_credit.py) and [`monitor_stock.py`](../../scripts/monitors/monitor_stock.py): if `B300`, `B200`, or `H100` clearing settle declines `<= -8.0%` (30D/MoM) **OR** any `List→Settle` discount breaches `<= -30.0%` (evaluated even when `<5d` settle drift history exists), apply an additional **`0.75×`** multiplier to the `ai_neocloud` sub-cap (`15.0% -> 11.25%` before credit scaling) and cap `NBIS` at `HALF WEIGHT` (`-1` pt).

### 4.2 `Cybersecurity Theme` (`CIBR` / 14-Stock Universe)

- **Base Cap:** `20.0% NAV`, scaled verbatim by `cybersecurity` **PM Sizing Calls** ([`docs/specs/cybersecurity/architecture-and-methodology.md`](./cybersecurity/architecture-and-methodology.md)):
  - `OVERWEIGHT / PRESS` → `1.00×` (`20.0% NAV`)
  - `CONSTRUCTIVE / HOLD CORE, ADD ON DIPS` → `0.75×` (`15.0% NAV`)
  - `NEUTRAL / NO NEW GROSS — TRIM EXTENDED` → `0.50×` (`10.0% NAV`; prefer `Long Cyber Leaders / Short IGV` pair)
  - `UNDERWEIGHT / DE-GROSS` → `0.25×` (`5.0% NAV`)

### 4.3 `Rates & Mortgage/Housing Beta` (`mortgage_fintech`: `RKT`)

- **Base Cap:** `15.0% NAV`, scaled by `fedwatch` regime:
  - `GOLDILOCKS / CONSTRUCTIVE` or disinflationary `EASING / CUT CYCLE` → `1.00×` (`15.0% NAV`)
  - `RESTRICTIVE / HIGHER-FOR-LONGER` or `HAWKISH REPRICING` → `0.75×` (`11.25% NAV`; no leverage expansion on `HAWKISH REPRICING`)
  - `REAL-RATE SHOCK (5%+ UST)` or `INFLATION UNANCHORING` → `0.50×` (`7.5% NAV`, subject to `<= 0.5x` per-name cap)

---

## 5. Single-Name Position Sizing Formula & Instrument Accounting

### 5.1 Core Sizing Parameters

| Parameter | Default Value | Description |
| :--- | :---: | :--- |
| `W_max_entry` | `10.0% NAV` *(starter/speculative: `5.0% NAV`)* | Maximum initial entry weight for a single underlying (before MTM appreciation) |
| `W_max_single` | `12.0% NAV` | Hard MTM trim ceiling per underlying (common stock + delta-adjusted options) |
| `sigma_floor` | `25%` annualized | Volatility floor inside `wk_move_1sigma` |
| `R_1sigma_wk_max` | `1.0% NAV` *(starter/speculative: `0.5% NAV`)* | Hard `1σ` weekly NAV risk budget per position (`W * wk_move_1sigma <= R_1sigma_wk_max`) |

*(Reconciliation note: Single-name watchlist targets sit inside the Section 3 book envelope; remaining Net/Gross capacity may be allocated to core index ETFs or unmonitored discretionary holdings subject to the same Level 1 envelope and cash floors.)*

### 5.2 Volatility-Normalized Weight (`W_vol`) & Directive Multipliers

- **Weekly `1σ` effective move:** `wk_move_1sigma = max(rv_21d_c2c, iv_30d, 25%) / sqrt(52)` *(falling back to Finviz Parkinson `rv_1m` if C2C RV is unavailable)*.
- **Unified non-redundant vol-normalized base weight:**

  `W_vol(i) = min(R_1sigma_wk_max / wk_move_1sigma, W_max_entry)`

  *(Replaces the redundant `W_base * sigma_target / sigma_eff` dual cap from `v1.1` so risk budgeting binds cleanly via one weekly `1σ` NAV loss limit and one entry ceiling; MTM appreciation above `W_max_single = 12.0% NAV` triggers Section 7.3 trims.)*

- **Verbatim `stock` PM Sizing Directive Multipliers** ([`docs/specs/stock/scorecard.md`](./stock/scorecard.md)):

| `stock` PM Sizing Directive | `m_stock` Multiplier | New Adds? | Existing-Core Hold Policy |
| :--- | :---: | :---: | :--- |
| `FULL WEIGHT / CORE ADD (1.0x)` | `1.00` | Yes | Hold up to `W_target(i)` |
| `STANDARD WEIGHT (0.75x–1.0x)` | `0.85` *(`0.75` if `PULLBACK IN UPTREND` or `UNCLASSIFIED TREND`)* | Yes | Hold up to `W_target(i)` |
| `HALF WEIGHT / TACTICAL ONLY (0.5x)` | `0.50` | Yes *(within L1/L2)* | Hold up to `W_target(i)` |
| `QUARTER WEIGHT / DEFENSIVE (0.25x)` | `0.25` | Defensive only | Trim excess toward `W_target(i)` |
| `NO NEW ADDS / MACRO & EVENT VETO` *(or `DATA UNAVAILABLE`)* | `m_add = 0.00` | **No (`0%`)** | **Existing-Core Hold Ceiling:** `<= 0.25 * W_vol(i)` unhedged *(or hedged via OLS pair-hedge / protective put spreads so net factor-adjusted weight meets the cap, avoiding forced bottom-tick liquidation of intact long-term theses)* |

- **Binding Target Weight:** `W_target(i) = min(W_vol(i) * m_stock(i), W_theme_rem(i), W_book_rem)`.

### 5.3 Instrument Selection, Options Risk Caps & Pair-Hedge Credit

- **Expression Selection:** Traders **MUST** obey `recommend_stock_trade_expression` ([`docs/specs/stock/execution-vol-options.md`](./stock/execution-vol-options.md)). Priority 1 liquidity/verification veto (`< 1,000` daily option contracts, `~30D` `exec_atm_ba_pct >= 12.0%` preferring `g_next` over `g_front`, **or** `opt_unverified` / `iv_stale` with no verified spread) unconditionally restricts execution to **Cash delta only**.
- **Unhedged Long Option Premium Caps:**
  - Single-name unhedged long option premium-at-risk: **`<= 2.0% NAV`**.
  - Aggregate book unhedged long option premium-at-risk: **`<= 10.0% NAV`**.
  - Delta-adjusted option notional **MUST** be summed with underlying stock equity when checking `W_target(i)` and `W_max_single` (`12.0% NAV`).
- **OLS Pair-Hedge Offset Credit:** When `hedge_per_100` is non-null (`R² >= 0.25` per [`execution-vol-options.md`](./stock/execution-vol-options.md), capped at **`1.50×`** / `$150` per `$100` stock notional with raw ratio preserved in `hedge_per_100_raw`), shorting `50%–100%` of the prescribed theme ETF hedge (`SMH`, `GRID`, `XLF`, or `QQQ`) **MAY** offset net beta-adjusted exposure toward Level 1 Net and Level 2 Theme caps. Gross notional of the pair leg **MUST** still fit inside the Level 1 Gross `% NAV` ceiling.

---

## 6. Asymmetric Hysteresis, Confirmation & Anti-Whipsaw Rules

Daily scores oscillate around discrete band boundaries (e.g., `-3` vs. `-2`). Risk reduction **MUST** be faster than risk expansion:

| Transition Type | Trigger Examples | Confirmation & Execution Timing |
| :--- | :--- | :--- |
| **Fast De-Risk (`T+0`, immediate)** | `forced_unwind`, `MECHANICAL FLUSH`, `DATA UNAVAILABLE`, `SYSTEMIC HYPERSCALER CONTAGION`, `8-K Item 2.04`, `MATERIAL DILUTION`, `BINARY EARNINGS <= 14d`, `30d IV >= 100%`, stop-loss breach | **Apply immediately (`T+0`).** Freeze adds and execute required hedge/trim without waiting for a second close. |
| **Standard Downgrade** | Single-day score slip into a lower band without a hard breaker | **Freeze new adds at `T+0`**. Execute forced trims after **`2` consecutive sessions** in the lower band — or at `T+0` if `W_current > 1.5 * W_target` or an invalidation stop triggers. |
| **Slow Re-Risk (Upgrade)** | Moving up to a higher book, theme, or single-name sizing band | Require **`2` consecutive daily runs** in the higher band **AND** either a **`>= 1`-point score buffer** past the cutoff (deadband) or explicit clearance of the triggering event/cap (e.g., post-earnings `delta == -1`, `VIX/VIX3M < 0.95` for 2 consecutive sessions). |
| **Rebalance Drift Deadband** | Small mark-to-market drift around `W_target(i)` | **Skip rebalance trade** when `|W_current - W_target| < max(1.0% NAV, 20% of W_target)` to suppress churn and thin-tape slippage. |

*(Live enforcement: [`evaluate_hysteresis`](../../scripts/common/analytics.py) executes across prior dated CSV rows in [`monitor_positioning.py`](../../scripts/monitors/monitor_positioning.py), [`monitor_ai_credit.py`](../../scripts/monitors/monitor_ai_credit.py), [`monitor_cybersecurity.py`](../../scripts/monitors/monitor_cybersecurity.py), and [`monitor_stock.py`](../../scripts/monitors/monitor_stock.py) — with `sizing_score` persisted in `stocks-history.csv` — emitting `> **Hysteresis / Confirmation:**` banners directly in published briefings.)*

---

## 7. Trade Lifecycle: Pre-Trade Checklist, Entry Tranching, Profit-Taking & Invalidation Stops

### 7.1 Mandatory 5-Point Pre-Trade Gate

Before submitting any live order, the trader **MUST** verify:
1. **Provenance & Boundary:** Check `Feed Provenance & Health` and `Coverage Boundary` in every monitor feeding the trade; confirm no `DEGRADED`/`UNAVAILABLE` blocker or `> 7d` stale CSV.
2. **Multi-Level Cap Check:** Confirm post-trade portfolio satisfies Level 1 Book, Level 2 Theme, and Level 3 `W_target(i)` / `W_max_single` via `min()` composition.
3. **Event & Filing Check:** Verify earnings countdown (`0–14d` binary cap), recent Form 4 discretionary cluster selling, `10b5-1` context, `13D`, and 30d material dilution (`S-3`/`F-3`/`424B4`/`424B5`).
4. **Liquidity & Slippage Check:** If `Rel Vol < 0.65x`, use **limit orders only** (no market orders); obey options liquidity veto (`< 1,000` contracts or ATM bid-ask `>= 12%`).
5. **Thesis & Invalidation Log:** Record entry price, `% NAV`, exact invalidation trigger, and thesis rationale. For any new add **`>= 5.0% NAV`**, complete the Adversarial Thesis Pre-Mortem in [`04-gemini-notebooks-and-thesis-hubs.md`](../../playbooks/04-gemini-notebooks-and-thesis-hubs.md) (§C).

### 7.2 3-Tranche Entry Staging

| Tranche | Share of `W_target(i)` | Entry Gate |
| :---: | :---: | :--- |
| **Tranche 1** | `33%` | Near `20D` / `50D` support or confirmed reclaim close (within active L1–L3 limits). |
| **Tranche 2** | `33%` | After **`>= 2` sessions** holding support with `Rel Vol >= 0.80x` and unrealized loss **not worse than `-1.0 × ATR(14)`**. |
| **Tranche 3** | `34%` | Only when `Setup Trend == UPTREND (>50D & >200D)` **AND** `positioning >= NEUTRAL` **AND** `stock >= STANDARD WEIGHT (0.75x–1.0x)`. |

> **Hard No-Averaging-Down Prohibition (`INV-PM-8`):** Traders **MUST NOT** average down into a losing position when `Setup Trend == DOWNTREND (<50D & <200D)` **AND** `PM Sizing Directive` is `QUARTER WEIGHT / DEFENSIVE (0.25x)` or `NO NEW ADDS / MACRO & EVENT VETO`.

### 7.3 Extension & Profit-Taking Trims

Trim **`25%–33%`** of position size (or overwrite OTM calls when `VRP >= +10.0%` and options pass the liquidity gate) when any of the following triggers:
- Price closes above **`50-DMA + 2.5 × ATR(14)`** with **`RSI >= 72`**.
- Underlying weight breaches **`W_max_single` (`12.0% NAV`)** on mark-to-market appreciation.
- Theme regime enters **`PARABOLIC / CROWDED BREAKOUT`** (e.g., `cybersecurity` `CIBR` stretch).

### 7.4 3-Trigger Invalidation & Stop Matrix (First Hit Wins)

| Trigger Type | Condition | Mandatory Action |
| :--- | :--- | :--- |
| **1. Technical Stop** | Closing break below invalidation DMA (`50-DMA` tactical / `200-DMA` core) by `>= 1.0 × ATR(14)` on `Rel Vol >= 0.80x`, **OR** trade loss hits **`-1.5% NAV`** (hard intraday emergency cap **`-2.0% NAV`**) | Exit or trim immediately to `<= 0.25 * W_vol` hedged; log post-mortem before re-entry. |
| **2. Fundamental / Credit / Filing Invalidation** | Audited XBRL cash runway `< 6Q` without financing; `8-K Item 2.04` default/acceleration; surprise dilutive `424B5`/`S-3`; `CRWV 5Y CDS >= 1,300 bp` + impaired GPU settle (`NBIS`); or `ORCL 5Y CDS >= 400 bp` + `SYSTEMIC HYPERSCALER CONTAGION` (`BE`/`EROC`) | Immediate `T+0` risk-off (`m_add = 0.00`, trim or hedge per Section 5.2). |
| **3. Portfolio Equity-Curve Circuit Breaker** *(Trailing 20-Session Peak-to-Trough NAV Drawdown)* | **`-5.0%`:** Cut target Net ceiling by **`-15 pp`**; freeze tactical `0.5x` entries.<br>**`-8.0%`:** Force `DEFENSIVE / HEDGED` envelope regardless of `positioning` score; run mandatory Weekly Thesis-Drift Audit ([`Playbook 04 §B`](../../playbooks/04-gemini-notebooks-and-thesis-hubs.md)).<br>**`-12.0%`:** Force `MAX DEFENSIVE / DE-GROSS` envelope (`<= 35%` net) + **`5`-session gross-expansion cooldown**. | Mandatory book-level override until drawdown recovers or cooldown completes + audit signed off. |

---

## 8. Client-Side IBKR Portfolio Reconciliation Contract

Reconciliation runs **100% locally** against either [`PortfolioAnalyzer.cs`](../../src/IbkrPortfolioAnalyzer/Analysis/PortfolioAnalyzer.cs) (C#/.NET) or the browser IBKR CSV analyzer in [`web/app.js`](../../web/app.js). *Note: The local C#/.NET IBKR TWS codebase (`src/IbkrPortfolioAnalyzer/`) is currently **Low Priority / maintenance mode** (unit tests remain active in CI, while browser CSV upload in `web/app.js` is the active day-to-day workflow).*

| Risk Dimension | `PortfolioAnalyzer.cs` Field | `web/app.js` Local Variable | Target Limit | Hard Cap |
| :--- | :--- | :--- | :---: | :---: |
| **Single Underlying Weight** | `AnalyzedPosition.WeightOfNavPercent`, `DeltaAdjustedExposureBase` | `underlyings[].pct`, `deltaExposure` *(delta-adjusted % NAV)* | `<= W_target(i)` | `<= 12.0% NAV` |
| **Concentration (`HHI` / `Eff N`)** | `UnderlyingHerfindahlIndex` *(`0..1`, grouped by underlying)*, `EffectiveUnderlyingCount` | `hhi` *(`0..10,000`, grouped by underlying)* / `effN` | `<= 0.18` *(`1,800`, `Eff N >= 5.5`)* | `<= 0.25` *(`2,500`, `Eff N >= 4.0`)* |
| **Top-N Concentration** | `Top5ConcentrationPercent` | `top3Pct` (`Top 3 Underlyings`) | Top-5 `<= 60%` / Top-3 `<= 40%` | Top-5 `<= 70%` / Top-3 `<= 50%` |
| **Gross / Net / Cash `% NAV`** | `LongExposureBase`, `ShortExposureBase`, `DeltaAdjusted*`, `TotalCashBase`, `NetLiquidation` | `grossPctNav`, `netPctNav`, `deltaGrossPctNav`, `deltaNetPctNav`, `cashPctNav`, `freeCashPctNav` *(unencumbered cash net of short proceeds)* | Per Section 3 envelope | Envelope upper/lower bound |
| **Options Mix & Pin Risk** | `AssetClass == "Options"`, `LongOptionPremiumBase` | `optVal`, `longOptPrem`, `curBe`, `notionalShares`, short-aware `retPct`, `precomputedDeltaExp` | Unhedged prem `<= 10%` book / `<= 2%` name | Review any `<= 14 DTE` pin risk |
| **Non-Base Currency FX** | `CurrencyExposure` (`WeightOfNavPercent`) | `FXRateToBase` / `FxRateToUSD` normalization (non-Flex USD rows never double-converted) + missing-FX `warnings` banner | `<= 15% NAV` unhedged non-base | Review against `positioning` `JPY` carry alert |

> **Dual-Scale Caveat (`INV-PM-9`):** [`PortfolioAnalyzer.cs`](../../src/IbkrPortfolioAnalyzer/Analysis/PortfolioAnalyzer.cs) reports `UnderlyingHerfindahlIndex` on the **`0..1`** scale and calculates `WeightOfNavPercent` against **`NetLiquidation` (including Cash)**. [`web/app.js`](../../web/app.js) reports `hhi` on the **`0..10,000`** scale, parses both IBKR Flex exports and non-Flex / C# `CsvReportExporter` USD exports (`ValueUSD`/`MarketValueUSD`/`DeltaAdjustedExposureUSD` without FX double-conversion), checks Level 1 cash floors against **unencumbered free cash** (`freeCashPctNav`, subtracting short-sale proceeds when shorts are held), evaluates Level 3 clusters on **net signed** delta exposure (so OLS pair hedges offset gross legs), scales AI sub-caps (`15%`/`11.25%`, `20%`) by `creditMult`, flags missing-`Delta` options fallback legs in `#portfolioWarnings`, and runs live client-side Level 1 / Level 2 / Level 3 / `INV-PM-7` / `INV-PM-3/8` compliance checks (`#pmComplianceBox`). Always confirm Cash reflects any cash balances omitted from a positions-only CSV export.

---

## 9. Operational Daily & Weekly Decision Cadence (HKT ↔ US Eastern)

| Window (HKT) | Window (US Eastern) | Mandatory Action / Artifact |
| :--- | :--- | :--- |
| **`06:20–06:45 HKT`** | `18:20–18:45 ET` *(prev evening EDT/EST)* | Automated 5-wave DAG (`daily-monitors-dag.yml`) updates `gpu-rent`, `fedwatch`, `ai-credit`, `positioning`, `cybersecurity`, and watchlist stocks. |
| **`06:50 HKT`** | Morning review | Click **`📋 Full Desk`** (or `/brief/<hub>`) on the dashboard; check Level 0 freshness, Level 1–3 caps, and hysteresis streaks. |
| **`20:00–21:30 HKT` *(EDT)* / `21:00–22:30 HKT` *(EST)*** | `08:00–09:30 ET` *(Pre-Market)* | Review overnight gaps, breaking `8-K`s, `CRWV`/`ORCL` credit headlines, and final limit order levels. |
| **`21:30–21:45 HKT` *(EDT)* / `22:30–22:45 HKT` *(EST)*** | `09:30–09:45 ET` *(Open Auction)* | **Avoid execution** during opening auctions on gap or thin-tape (`Rel Vol < 0.65x`) sessions unless firing a hard emergency stop (`-2.0% NAV`). |
| **`03:30–04:00 HKT` *(EDT)* / `04:30–05:00 HKT` *(EST)*** | `15:30–16:00 ET` *(Close Window)* | Confirm DMA holds/breaks, execute staged tranches and end-of-day rebalances using limit orders. |
| **Post-Market (5 min)** | After close | Log entry/trim/no-trade debrief in Gemini Live / Playbook 04 §A ([`04-gemini-notebooks-and-thesis-hubs.md`](../../playbooks/04-gemini-notebooks-and-thesis-hubs.md)). |
| **Sunday (HKT)** | Weekly audit | Run Weekly Thesis-Drift Audit (`Playbook 04 §B`) and verify trailing 20-session drawdown vs. Section 7.4 circuit breakers. |

---

## 10. Worked Live End-to-End Portfolio Trace (`2026-12-29 HKT` / `2026-12-28` US Close)

All figures below are quoted verbatim from the live published reports in `data/reports/` as of `2026-12-29 HKT` (`W_base = 8.0%`, `sigma_target = 45%`, `R_1sigma_wk_max = 1.0% NAV`).

> **Note (`v4.3 / v1.2` Code Refinements):** This worked trace reflects the published **`v4.1`** reports in `data/reports/` (which predate the next scheduled DAG run). Under **`v4.2`**, `Rel Vol < 0.65x` moves to execution-only flags (`0` pt sizing penalty), Signal 7/8 macro deductions are de-duplicated in `monitor_stock.py`, `monitor_positioning.py` smooths Options P/C to `5D` and requires broader stress corroboration on `VIX9D`, and `monitor_stock.py` adds multi-quarter XBRL trajectories, `1M`/`3M` revisions, own-history valuation percentiles, and 90D cumulative Form 4 stats. Under **`v4.3 / v1.2`**, fail-closed `DATA UNAVAILABLE` / `PARTIAL DATA / VERIFY CDS` guards, `MILD TRIMMING` low-vol floor, `evaluate_hysteresis` banners (`sizing_score` persisted), `B300` + `List→Settle <= -30%` checks, `8-K Item 2.04` / material dilution / `<6Q` runway / stale-CSV `cap_veto`, `1.50×` pair-hedge cap, ~30D `exec_atm_ba_pct` + unverified-options fail-closed rule, client-side `web/app.js` Cash/FX/delta-adjusted compliance overlay, and C# `DeltaAdjusted*` / `UnderlyingHerfindahlIndex` are all enforced in code and tests.

### 10.1 Upstream Level 0–2 Gates

- **`gpu-rent` (`2026-12-29 06:58 HKT`):** `B300` settle `$8.06` (`-0.2%`, `-24.6%` List→Settle), `B200` `$6.54` (`-0.5%`), `H200` `$4.23` (`+0.2%`). **No `-8%` collateral impairment** — `ai_neocloud` modifier = `1.00×`.
- **`fedwatch` (`2026-12-29 06:58 HKT`):** **`REAL-RATE SHOCK (5%+ UST)`** — `10Y UST 5.04%`, `10Y Real 2.87%`, `BE 2.17%`, `EFFR 4.14%`, Kalshi peak `4.61%` (`+47 bp`). Triggers **`-10 pp` Net ceiling overlay** and hard cap `RKT <= 0.5x`.
- **`ai-credit` (`2026-12-29 06:30 HKT`):** **`ELEVATED`** — `ORCL 5Y CDS 356.6 bp` (`+183.6 bp` vs. `Ford`, `0 trd 5D`), `CRWV 5Y CDS 1,155.4 bp` (`0 trd 5D`), `CRWV 5Y bond 82.01` (`1,031.7 bp`), `OWL -36.01% YTD`, `Hyperscaler Avg 54.5 bp` (`CONTAINED TO NEOCLOUD / SPV`). *Note:* Published `data/reports/ai-credit.md` predates the `v4.1` scorecard block; under Level 0 fail-closed rules, apply conservative **`CAUTIOUS / NO NEW NEOCLOUD ADDS`** (`0.50×` = **`15.0% NAV` AI cluster cap**, **`0%` new `NBIS` adds**).
- **`positioning` (`2026-12-29 07:08 HKT`):** **`FRAGILE / TRIGGER CLIFF`** · **`MAX DEFENSIVE / DE-GROSS — FORCED LIQUIDATION GUARD`** (`Scorecard -10`). Optimal Hedge: ATM/25Δ `SPX`/`QQQ` put spreads + `VIX` call spreads (`VRP -5.5 pts`, `SKEW 152.4`). **Locks Level 1 book envelope: Gross `40%–65%`, Net `10%–35%`, Cash `>= 35%`, freeze net-new gross long adds.**
- **`cybersecurity` (`2026-12-29 07:22 HKT`):** **`PARABOLIC / CROWDED BREAKOUT`** (`CIBR +25.5% 1M`, `100% > 50-DMA`, median `-8.0%` vs. target) · **`NEUTRAL / NO NEW GROSS — TRIM EXTENDED`** (`Scorecard +0`), add zone `CIBR <= $110.43`, risk-off `< $103.06`. **Level 2 Cyber cap = `<= 10.0% NAV`; trim extended longs or pair `Long Cyber / Short IGV`.**

### 10.2 Level 3–4 Watchlist Single-Name Synthesis

| Ticker | Setup Trend & Directive (Score) | Vol / `1σ` 1W / Liq | `W_vol` (`% NAV`) | Raw Dir. Cap | Binding Live Decision (After L1/L2/L0) | Expression / Pair Hedge |
| :--- | :--- | :--- | :---: | :---: | :--- | :--- |
| **`NBIS`** (`$93.86`) | `DOWNTREND` · `NO NEW ADDS` (`-7`) | `RV 108.2%` · `1σ 12.6%` · `Rel Vol 0.51x` | `3.3%` | `0%` adds / `<= 0.8%` core | **`0%` new adds**; unhedged existing core cap `<= 0.8% NAV` (credit + L1 veto; no averaging down). | Put spreads cheap (`VRP -17.4%`) or `~$160 SMH` per `$100` (`β=1.60`, `R²=72%`). |
| **`BE`** (`$214.14`) | `COUNTER-TREND BOUNCE` · `QUARTER WEIGHT (0.25x)` (`-6`) | `RV 108.7%` · `1σ 10.4%` · `Rel Vol 0.37x` | `3.3%` | `0.8%` | **L1 freezes new gross adds**; hold existing `<= 0.8% NAV` (cluster insider selling, `OCF/NI 52%`, thin tape). | Call spreads / protective puts cheap (`VRP -33.7%`, `IVR 4`) or `~$292 GRID` per `$100` (`β=2.92`, `R²=77%`). |
| **`EROC`** (`$8.41`) | `COUNTER-TREND BOUNCE` · `NO NEW ADDS` (`-9`) | `IV 130%` / `RV 121.0%` · `1σ 18.0%` · `56.7% SI` · `Rel Vol 0.58x` | `2.8%` | `0%` adds / `<= 0.7%` core | **`0%` new adds**; unhedged existing core cap `<= 0.7% NAV` (extreme vol + SI + L1 veto). | **Cash delta only** (`<1k` options veto) or `~$280 GRID` per `$100` (`β=2.80`, `R²=62%`). |
| **`RKT`** (`$15.63`) | `UPTREND` · `HALF WEIGHT (0.5x)` (`-3`) | `RV 38.0%` / `IV ~44.5%` · `1σ 6.2%` · `Rel Vol 0.47x` · `ATM spread 92%` | `8.0%` | `4.0%` | **L1 `MAX DEFENSIVE` + `REAL-RATE SHOCK` (`10Y 5.04%`)** → Hold existing `<= 4.0% NAV`, **no net-new gross long adds** until `positioning` exits `MAX DEFENSIVE` for 2 consecutive sessions. | **Cash delta only** (`92%` ATM bid-ask veto; limit orders only). |

*Aggregate Watchlist Unhedged Long Ceiling (existing core, zero new adds):* `<= 6.3% NAV` (`0.8 + 0.8 + 0.7 + 4.0`), well inside the `10%–35%` `MAX DEFENSIVE` Net envelope and `15.0%` AI cluster cap.

---

## 11. FMEA, Coverage Boundary, Normative Invariants & Roadmap

### 11.1 Failure Mode & Effects Analysis (FMEA)

| Failure Mode | Impact | Mitigation / Contract Guard |
| :--- | :--- | :--- |
| Upstream CSV `> 7d` stale | Phantom calm or stale macro veto | Level 0 fail-closed gate freezes new adds in affected scope until CSV refreshes (`<= 7d`). |
| Feed outage / `DATA UNAVAILABLE` | Misleading sizing directive | `HOLD / VERIFY CREDIT FEEDS` & `ai-credit` fallback keep sizing conservative (`INV-PM-2`). |
| Thin-tape stop-hunt (`Rel Vol < 0.65x`) | Adverse fill slippage / false break | Pre-trade gate mandates limit orders only; technical DMA stop requires `Rel Vol >= 0.80x` close (emergency `-2.0% NAV` cap still applies). |
| Single-day threshold whipsaw | Excessive turnover / costs | Asymmetric hysteresis (Section 6): fast `T+0` de-risk, slow 2-session + 1-pt deadband re-risk, drift deadband. |
| Hidden AI-factor correlation (`NBIS`/`BE`/`EROC`) | Simultaneous drawdown > sum of parts | Section 4.1 `AI Datacenter & Power Super-Cluster` cap (`30%` base, scaled by `ai-credit` + `gpu-rent`). |
| Options liquidity slippage | Multi-leg spread losses erode VRP edge | Priority 1 veto (`< 1,000` vol or `>= 12%` ATM spread) forces cash delta only (`INV-PM-7`). |
| Browser vs. C# HHI / Cash scale mismatch | False cap pass/fail in reconciliation | Dual-scale caveat (`INV-PM-9`) enforces manual IBKR Cash `% NAV` check on browser uploads. |
| Paid-data blind spots (PB / CTB / signed GEX) | Surprise short squeeze or intraday dealer flush | Section 11.2 Coverage Boundary + `1.0%` weekly `1σ` risk cap + drawdown circuit breakers. |

### 11.2 Coverage Boundary — What Free Public Data Cannot Observe

Even when all 6 daily monitors are green (`OK`), this decision framework **cannot** observe:
- **Live stock-borrow utilization, `CTB` fee spikes, and recall squeezes** (public Short Interest lags 10–18 days; critical for high-SI names like `EROC` and `NBIS`).
- **Signed customer-origin 0DTE/1DTE dealer gamma (`GEX`), Vanna, and Charm** (Tauric provides unsigned OI-convention proxies only).
- **Prime-brokerage L/S Gross/Net leverage percentiles and multi-manager VIP crowding alerts** (earliest warning before `MTUM`/`SMH` factor breaks).
- **Corporate 10b5-1 buyback desk execution, dark-pool block direction, and NYSE/Nasdaq 15:50 ET MOC imbalances**.
- **Intraday order-book depth, bilateral private GPU-SPV covenants, and exact IBKR tax-lot / margin maintenance liquidation thresholds**.

### 11.3 Normative Invariants (`INV-PM-1` through `INV-PM-10`)

| ID | Invariant Statement | Enforcement Mechanism |
| :--- | :--- | :--- |
| **`INV-PM-1`** | **Client-Side Privacy:** Raw IBKR CSVs, account IDs, and dollar NAV never leave the user's device; LLM prompts receive `% NAV` weights only. | `web/app.js` zero-upload design + `AGENTS.md` + Playbook 04 privacy gate. |
| **`INV-PM-2`** | **Fail-Closed Level 0 Gate:** `DATA UNAVAILABLE`, `PARTIAL DATA / VERIFY CDS`, `HOLD / VERIFY POSITIONING FEEDS`, `HOLD / VERIFY CREDIT FEEDS`, missing v4.1 scorecard block, or `> 7d` stale upstream CSV freezes new adds in affected scope. | Enforced in `positioning`, `ai-credit`, `fedwatch`, `cybersecurity`, and `stock` monitors (Section 2.2 Row 6 & Section 4.1). |
| **`INV-PM-3`** | **Most-Restrictive-Wins (`min()`):** Tighter upstream Level 0–2 caps always override constructive downstream Level 3–4 signals. | Section 2.1 formula & Section 2.2 table. |
| **`INV-PM-4`** | **Volatility-Normalized Risk Budget:** Single-name weight obeys `W_vol(i) = min(R_1sigma_wk_max / wk_move_1sigma, W_max_entry)` (`1.0% NAV` core / `0.5%` starter; `W_max_entry = 10.0% NAV`), with `1σ` weekly move floored via `max(rv_21d_c2c, iv_30d, 25%) / sqrt(52)` and MTM trim ceiling `W_max_single = 12.0% NAV`. | Section 5.1–5.2 & `monitor_stock.py` `compute_execution_metrics`. |
| **`INV-PM-5`** | **Asymmetric Hysteresis:** Hard breakers de-risk at `T+0`; upgrades require `2` consecutive runs + `>= 1`-pt score buffer (or explicit event clearance); drift deadband suppresses churn. | Section 6. |
| **`INV-PM-6`** | **Correlated Theme Caps:** Overlapping AI/Power (`NBIS`/`BE`/`EROC`), Cyber (`CIBR`), and Rates/Housing (`RKT`) holdings roll up to Section 4 cluster limits scaled by `ai-credit`, `gpu-rent`, `cybersecurity`, and `fedwatch`. | Section 4.1–4.3. |
| **`INV-PM-7`** | **Options Liquidity & Premium Caps:** `< 1,000` contracts or `>= 12%` ATM bid-ask forces cash delta only; unhedged long option premium capped at `<= 2.0% NAV` per name / `<= 10.0% NAV` book. | Section 5.3 & Section 7.1. |
| **`INV-PM-8`** | **No Averaging Down into Downtrend + Veto:** Never add to a losing position with `Setup Trend == DOWNTREND` and directive in `{QUARTER WEIGHT, NO NEW ADDS}`. | Section 7.2. |
| **`INV-PM-9`** | **Dual-Scale IBKR Reconciliation:** Reconciling across [`web/app.js`](../../web/app.js) (`hhi` `0..10,000`, CSV `CASH` + `#cashUsdInput` NAV, `FXRateToBase`, delta-adjusted Gross/Net, live compliance box) and [`PortfolioAnalyzer.cs`](../../src/IbkrPortfolioAnalyzer/Analysis/PortfolioAnalyzer.cs) (`UnderlyingHerfindahlIndex` `0..1`, `DeltaAdjusted*`, `LongOptionPremiumBase`, `NetLiquidation`) keeps underlying-grouped concentration and Cash `% NAV` aligned. | Section 8, `tests/web/test_portfolio_reconciliation.js` & `PortfolioAnalyzerTests.cs`. |
| **`INV-PM-10`** | **Tier C Governance & Spec Indexing:** All discretionary parameters carry explicit Tier C disclosure (not backtested), and this spec remains indexed in `docs/README.md` with valid relative links. | `python3 scripts/ops/verify_gates.py` (`architecture-and-docs`). |

### 11.4 Client-Side Compliance Overlay (Live as of `v1.3`)

As of `v1.3`, [`web/app.js`](../../web/app.js) implements the full **100% client-side compliance overlay** (`#pmComplianceBox`, `#cashUsdInput`, in-memory `#peakNavUsdInput`, `#portfolioWarnings`), joining public `/api/reports` summary directives (`positioning`, `fedwatch`, `ai-credit`, `gpu-rent`, `cybersecurity`, and watchlist stocks) with browser-parsed IBKR Flex **or** non-Flex / C# `CsvReportExporter` USD CSV holdings (without FX double-conversion) to display live Cash/FX-normalized `nav`, delta-adjusted Gross/Net/Cash/`freeCashPctNav` (unencumbered cash net of short-sale proceeds for Level 1 when shorts are held), net signed Level 3 cluster caps (so OLS pair hedges offset gross legs; AI/Power + credit-scaled `neocloudCap`/`powerCap` incl. GPU-impaired `11.25%` base, Cyber, Rates/Housing), non-USD FX exposure cap (`<= 15%`), missing-`Delta` options fallback warnings, `INV-PM-7` option premium caps + `<= 14 DTE` pin-risk warnings, `INV-PM-3/8` held-name veto flags, in-memory 20D Peak NAV drawdown circuit breakers (`-5% / -8% / -12%`), and per-ticker `W_target(i)` + drift deadband sizing guides — without ever transmitting brokerage data off-device or persisting dollar NAV/cash/`peakNavUsd` in `localStorage`. Remaining future enhancement: optional opt-in client-only historical NAV curve upload (never stored server-side).
