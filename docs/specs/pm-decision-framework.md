# Portfolio-Level PM & Trader Decision Specification

Normative cross-monitor decision, sizing, trade-lifecycle, and client-side IBKR reconciliation contract (`MUST`/`MUST NOT`/`SHOULD`/`MAY` per RFC 2119). Domain specs: positioning ([`scorecard.md`](./positioning/scorecard.md), [`regime.md`](./positioning/regime.md), [`vol-options.md`](./positioning/vol-options.md)), [`ai-credit/regime-scorecard.md`](./ai-credit/regime-scorecard.md), [`fedwatch`](./fedwatch/architecture-and-methodology.md), [`gpu-rent`](./gpu-rent/architecture-and-methodology.md), [`cybersecurity`](./cybersecurity/architecture-and-methodology.md), stock ([`scorecard.md`](./stock/scorecard.md), [`execution-vol-options.md`](./stock/execution-vol-options.md), [`cross-monitor.md`](./stock/cross-monitor.md)), [`workflow-loops-and-architecture-spec.md`](../architecture/workflow-loops-and-architecture-spec.md). Surfaces: [`web/app.js`](../../web/app.js), [`04-gemini-notebooks-and-thesis-hubs.md`](../../playbooks/04-gemini-notebooks-and-thesis-hubs.md), [`socratic-ic-grill`](../../.agents/skills/socratic-ic-grill/SKILL.md).

## 1. Mandate, Model Tiers, Privacy & Non-Goals

- **Mandate:** Low-frequency discretionary **long-biased thematic equity pod** on a settled EOD cadence (`06:20 HKT` DAG; multi-week to multi-quarter holding horizon). Operates inside a dynamic `40%–140%` Gross / `10%–115%` Net envelope using cash buffers, index options (`SPX`/`QQQ`/`VIX`), and selective OLS ETF pair hedges (`SMH`/`GRID`/`XLF`/`IGV`) — **not** a tight-stop market-neutral multi-manager pod (`200%–350%` gross, active borrow book).
- **Model Tiers (Repo-Wide Taxonomy SSoT):** All monitor specs use these three tiers without redefining them; **no multi-year out-of-sample backtest of Tier C cutoffs has been performed** (treat Tier C values as auditable risk guardrails, not fitted alphas):
  - **Tier A (Exact Identities & Direct Telemetry):** Accounting/market identities (`NAV`, Gross/Net, `HHI`, `Top-N`, `EV/Sales`, C2C RMS RV, 60D OLS $\beta$/$R^2$, exact exchange/filing/curve prints, verbatim monitor labels, `<= 7d` CSV freshness TTL).
  - **Tier B (Street-Standard Conventions & Proxies):** Weekly `1σ` risk cap (`1.0% NAV`), 60D OLS pair-hedge notional (`R² >= 0.25`), `ATR(14)`, Parkinson RV, Vol-Control/TSMOM blends, unsigned OI/GEX proxies, ISDA upfront approximations.
  - **Tier C (Discretionary PM Guardrails — not backtested):** `% NAV` envelopes, cluster caps, `W_max_entry`/`W_max_single`, hysteresis streaks, drift deadband, 20D drawdown circuit breakers, and scorecard/regime cutoffs. Mandates **MAY** tighten Tier C caps in writing while preserving `min()` precedence, fail-closed gates, and privacy.
- **Hard Client-Side Privacy (`INV-PM-1`):** Raw IBKR CSVs, account IDs, trades, and dollar NAV **MUST** stay 100% client-side in [`web/app.js`](../../web/app.js) — never transmitted to Cloud Run, committed to Git, logged in `data/`, or pasted into LLMs. Prompts receive anonymized `% NAV` weights only.
- **Non-Goals:** No automated order routing; no intraday/0DTE market-making; no substitute for paid PB/stock-loan/signed-GEX feeds (§10.2).

### 1.1 Cross-Monitor Threshold & Freshness TTL Reference *(SSoT)*

Executable constants live once in [`scripts/common/core_analysis/thresholds.py`](../../scripts/common/core_analysis/thresholds.py) (enforced by [`test_core_analysis_thresholds.py`](../../tests/python/test_core_analysis_thresholds.py)):

| Constant | Value | Cross-Monitor Consumers & Meaning |
| :--- | :---: | :--- |
| `CROSS_CONTEXT_MAX_AGE_DAYS` | `7` days | All cross-monitor CSV reads (`fedwatch`, `ai-credit`, `positioning`, `cybersecurity`, `stock`); stale `> 7d` strips numerics & fails closed. |
| `REAL_10Y_STRESS_PCT` | `2.50%` | Discount-rate / real-yield headwind across `fedwatch`, `ai-credit`, `positioning`, `cybersecurity`, and `stock`. |
| `US10Y_SQUEEZE_PCT` / `US10Y_SHOCK_PCT` | `4.75%` / `5.00%` | `4.75%`: funding/mortgage-refi squeeze (`ai-credit`, `stock` `RKT`); `5.00%`: headline `REAL-RATE SHOCK (5%+ UST)` regime (`fedwatch`). |
| `ORCL_CDS_{WATCH,ELEVATED,ACUTE}_BP` | `250 / 300 / 400 bp` | `250`: early overhang (`positioning`, `stock` `dc_offtaker`); `300`: `ai-credit` `ELEVATED`; `400`: `ACUTE STRESS` / fallen-angel (`ai-credit`, `fedwatch`, `stock`). |
| `CRWV_CDS_{WATCH,ELEVATED,ACUTE}_BP` | `800 / 1,000 / 1,300 bp` | `800`: early `positioning` veto; `1,000`: `ai-credit` `ELEVATED` & `stock` `neocloud_crwv` overhang; `1,300`: `ACUTE STRESS` (`ai-credit`, `fedwatch`, `stock`). |
| `HYPERSCALER_BOND_CONTAGION_BP` | `85 bp` | Hyperscaler 5Y cash bond contagion cutoff (`ai-credit`, `fedwatch`, `stock` quarter-weight cap). |
| `CCC_OAS_DISTRESSED_BP` | `1,000 bp` | Broad `CCC` OAS distressed / tail-decompression cutoff (aliased from `core_analysis.credit_oas.CREDIT_CCC_TAIL_BP`; consumed by `fedwatch`, `positioning`, and `ai-credit`; `stock` narrative tag triggers at `>= 1,100 bp`). |

## 2. 5-Level Decision Waterfall & Conflict Precedence

Every sizing or trade decision **MUST** pass top-to-bottom through Levels 0–4:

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

**Binding `Most-Restrictive-Wins` (`min()`) Rule:** Tighter upstream caps **ALWAYS** override constructive downstream signals:

`W_target(i) = min(W_vol(i) * m_stock(i), W_theme_rem(i), W_book_rem)`

| # | Conflict Scenario | Winning Rule & Mandatory Action |
| :-: | :--- | :--- |
| **1** | Stock `UPTREND` (`0.5x–1.0x`) vs. `positioning` `MAX DEFENSIVE` or `MECHANICAL FLUSH` | **L1 wins:** Freeze net-new gross long adds; cap/hedge core within `MAX DEFENSIVE` Gross/Net. |
| **2** | `BE`/`EROC`/`NVDA`/`AVGO` constructive vs. `ai-credit` `DEFENSIVE / CUT LEVERAGED AI BETA` or `SYSTEMIC HYPERSCALER CONTAGION` | **L2 wins:** Cut AI/Power cluster to `0.25×` (`<= 7.5% NAV` unhedged net) or pair-hedge via OLS `SMH`/`GRID` (`R² >= 0.25`). |
| **3** | `cybersecurity` `PARABOLIC / CROWDED BREAKOUT` (`NEUTRAL / NO NEW GROSS — TRIM EXTENDED`) vs. `positioning` `CONSTRUCTIVE` | **L2 wins:** Cap Cyber at `<= 10% NAV`; trim extended longs or pair `Long Cyber / Short IGV`. |
| **4** | `gpu-rent` `IMPAIRED` (`<= -8%` 30D settle or `<= -30%` List→Settle) vs. `NBIS` bounce | **L2 wins:** Apply `0.75×` haircut to `ai_neocloud` sub-cap (`15% → 11.25%`) and cap `NBIS` at `HALF WEIGHT` (`-1` pt). |
| **5** | Cheap VRP (`<= -5%`) vs. illiquid/unverified options (`< 1,000` contracts, ATM spread `>= 12%`, or `opt_unverified`/`iv_stale`) | **L0 / Priority 1 veto wins:** Execute **Cash delta only**; multi-leg options prohibited. |
| **6** | `DATA UNAVAILABLE` / `HOLD / VERIFY ... FEEDS` or upstream CSV `> 7d` stale | **L0 fail-closed gate wins:** Freeze new adds in affected scope until feeds recover (`<= 7d`). |
| **7** | `$0` zero-key mode (`TAURIC_API_KEY` unset) | **Conservative degradation:** Apply `0.85×` single-name sizing cap where options Greeks/chain liquidity or C2C RV are missing; suppress unverified options structures. |

## 3. Portfolio Book Envelope (`positioning` & `fedwatch`)

Bracketed values indicate a strict **Long-Only Cash-Buffered (LO)** variant where different.

### 3.1 Five Canonical `positioning` PM Book Directives

Synced verbatim with [`docs/specs/positioning/scorecard.md`](./positioning/scorecard.md):

| `positioning` PM Book Directive | Score / Breaker | Gross `% NAV` | Net `% NAV` | Min Cash | Index Hedge Policy (`vol-options.md`) | New Long Adds |
| :--- | :--- | :---: | :---: | :---: | :--- | :--- |
| `HOLD / VERIFY POSITIONING FEEDS` *(or `DATA UNAVAILABLE`)* | Core feeds missing | Hold prior cap *(UI: `<= 65%`)* | Hold prior cap *(UI: `<= 35%`)* | Preserve cash *(UI: `>= 35%`)* | Maintain existing hedges | **Freeze net-new gross long adds** *(fail-closed, `INV-PM-2`)* |
| `MAX DEFENSIVE / DE-GROSS — FORCED LIQUIDATION GUARD` | `forced_unwind` or `<= -10` | `40%–65%` *(LO `<= 50%`)* | `10%–35%` *(beta-adj `<= 0.35`)* | `>= 35%` | Mandatory per `recommend_hedge_structure` | **Freeze net-new gross long adds** |
| `DEFENSIVE / HEDGED — TRIM HIGH-BETA GROSS, TIGHT NET, OWN CHEAP INDEX PUTS` | `-9..-3` | `65%–90%` | `35%–55%` | `>= 20%` | Cover `25%–50%` of high-beta net | Tactical `<= 0.5x` at support only |
| `NEUTRAL / SELECTIVE — CAP GROSS, TIGHT NET, OWN INDEX HEDGES` | `-2..+1` | `85%–110%` | `55%–75%` | `>= 10%` | Opportunistic on rich skew / cheap VRP | Standard `<= 0.85x–1.0x` on clean setups |
| `CONSTRUCTIVE — HOLD CORE GROSS, ADD ON 20D PULLBACKS` | `+2..+4` | `100%–125%` *(LO `85%–95%`)* | `75%–95%` | `>= 5%` | Light tail carry only if `VIX <= 16` & flat skew | Stage core adds on 20D pullbacks |
| `EXPAND GROSS & NET (+15-25% BETA) — PRESS BREAKOUTS` | `>= +5` | `115%–140%` *(LO `95%–100%`)* | `90%–115%` *(LO `95%–100%`)* | `0%–5%` | Optional cheap OTM puts if flat skew | Press breakouts on `1.0x` names |

### 3.2 Seven Canonical `fedwatch` Rates Regime Overlays plus Fail-Closed `DATA UNAVAILABLE`

Synced verbatim with `classify_rates_regime` in [`docs/specs/fedwatch/architecture-and-methodology.md`](./fedwatch/architecture-and-methodology.md):

| `fedwatch` Rates Regime | Net Ceiling Adj. | Duration / Rate-Sensitive (`mortgage_fintech` / `RKT`) Overlay |
| :--- | :---: | :--- |
| `DATA UNAVAILABLE` | `0 pp` *(freeze adds)* | Fail-closed: freeze rate-sensitive adds (`INV-PM-2`). |
| `INFLATION UNANCHORING` | **`-10 pp`** | Hard cap `RKT` at `<= 0.5x` until `10Y < 4.75%` or `10Y Real < 2.50%` and breakevens re-anchor. |
| `REAL-RATE SHOCK (5%+ UST)` | **`-10 pp`** | Hard cap `RKT` at `<= 0.5x` until `10Y < 4.75%` or `10Y Real < 2.50%`. |
| `HAWKISH REPRICING` | `0 pp` | Freeze gross/leverage expansion in rate-sensitive/housing names. |
| `EASING / RECESSIONARY FLIGHT-TO-SAFETY` | **`-10 pp`** | Cap cyclical/high-beta adds (`RKT`, `NBIS`, `BE`) during stress-driven cuts. |
| `RESTRICTIVE / HIGHER-FOR-LONGER` | `0 pp` | Neutral; require fundamental/earnings execution for adds. |
| `EASING / CUT CYCLE` *(disinflationary)* | `0 pp` | Full duration/rate-sensitive budget unlocked. |
| `GOLDILOCKS / CONSTRUCTIVE` | `0 pp` | Full budget unlocked *(requires `real10y < 2.00%` known, no credit stress, `MOVE < 110`)*. |

## 4. Correlated Theme & Sector Risk Caps

Exposures mapped via `TICKER_PROFILES` ([`cross-monitor.md`](./stock/cross-monitor.md)) and [`cybersecurity`](./cybersecurity/architecture-and-methodology.md) **MUST** roll up into 3 risk clusters (evaluated on **net signed** delta exposure so OLS pair hedges offset gross legs):

### 4.1 `AI Datacenter & Power Super-Cluster` (`NBIS`, `BE`, `EROC`, `NVDA`, `AVGO`)

- **Base Cap:** `30.0% NAV` (hard ceiling `35.0%`; [`web/app.js`](../../web/app.js) also includes `CRWV`, `ORCL`, `SMH`, `GRID`).
- **Sub-Caps (before `creditMult` scaling):** `ai_neocloud` (`NBIS`, `CRWV`) `<= 15.0% NAV`; `ai_power_grid` (`BE`, `EROC`, `GRID`) `<= 20.0% NAV`; `ai_semis` (`NVDA`, `AVGO`) count inside the cluster total.
- **Scaling via `ai-credit` Directives & `transmission_stage`** (verbatim from [`regime-scorecard.md`](./ai-credit/regime-scorecard.md)):

| `ai-credit` Directive / `transmission_stage` | Multiplier | Effective Cap | Operational Rule |
| :--- | :---: | :---: | :--- |
| `RISK-ON / FUNDING NORMALIZING` or `CONSTRUCTIVE / QUALITY AI INFRA ONLY` | `1.00×` | `30.0% NAV` | Full budget (subject to sub-caps & L1). |
| `SELECTIVE / HEDGE SPV & DURATION` | `0.75×` | `22.5% NAV` | Favor pair-hedges/collars on leveraged/duration names. |
| `CAUTIOUS / NO NEW NEOCLOUD ADDS` | `0.50×` | `15.0% NAV` | **`0%` new `ai_neocloud` adds**; `ai_power_grid` adds only if `transmission_stage == CONTAINED TO NEOCLOUD / SPV`. |
| `DEFENSIVE / CUT LEVERAGED AI BETA` or `transmission_stage == SYSTEMIC HYPERSCALER CONTAGION` | `0.25×` | `<= 7.5% NAV` *(unhedged net)* | Mandatory trim or OLS pair-hedge (`SMH`/`GRID`). |
| `HOLD / VERIFY CREDIT FEEDS` | Fail-closed (`0.50×` UI cap) | Freeze adds | No new adds in cluster (`15.0%` conservative ceiling in `web/app.js`). |

- **`gpu-rent` Collateral Modifier (`evaluate_gpu_collateral_regime`):** Enforced across [`monitor_gpu_rent.py`](../../scripts/monitors/monitor_gpu_rent.py), [`monitor_ai_credit.py`](../../scripts/monitors/monitor_ai_credit.py), and [`monitor_stock.py`](../../scripts/monitors/monitor_stock.py). Prioritizes Ornn OCPI 5D-median 30D clearing drift (CSV settle fallback): if `B300`, `B200`, or `H100` declines `<= -8.0%` (30D/MoM) **OR** any `List→Settle` discount breaches `<= -30.0%` (`Collateral Regime: IMPAIRED`), apply an extra **`0.75×`** to `ai_neocloud` (`15.0% → 11.25%` before credit scaling) and cap `NBIS` at `HALF WEIGHT` (`-1` pt).

### 4.2 `Cybersecurity Theme` (`CIBR` / 14-Stock Universe)

Base Cap **`20.0% NAV`**, scaled verbatim by `cybersecurity` **PM Sizing Calls** ([`cybersecurity`](./cybersecurity/architecture-and-methodology.md)):
- `OVERWEIGHT / PRESS` → `1.00×` (`20.0%`)
- `CONSTRUCTIVE / HOLD CORE, ADD ON DIPS` → `0.75×` (`15.0%`)
- `NEUTRAL / NO NEW GROSS — TRIM EXTENDED` or `NEUTRAL / NO NEW GROSS — STALE MACRO CSV` → `0.50×` (`10.0%`; prefer `Long Cyber / Short IGV`)
- `UNDERWEIGHT / DE-GROSS` → `0.25×` (`5.0%`)
- `HOLD / VERIFY CYBER FEEDS` → Fail-closed: freeze new adds (`10.0%` default ceiling in `web/app.js`)

### 4.3 `Rates & Mortgage/Housing Beta` (`mortgage_fintech`: `RKT`; `web/app.js`: `RKT`, `UWMC`, `COOP`, `PFSI`, `ITB`, `XHB`, `MBB`)

Base Cap **`15.0% NAV`**, scaled by `fedwatch` regime:
- `GOLDILOCKS / CONSTRUCTIVE` or disinflationary `EASING / CUT CYCLE` → `1.00×` (`15.0%`)
- `RESTRICTIVE / HIGHER-FOR-LONGER` or `HAWKISH REPRICING` → `0.75×` (`11.25%`; no leverage expansion on `HAWKISH REPRICING`)
- `REAL-RATE SHOCK (5%+ UST)`, `INFLATION UNANCHORING`, `EASING / RECESSIONARY FLIGHT-TO-SAFETY`, or `DATA UNAVAILABLE` → `0.50×` (`7.5%`; freeze adds on `DATA UNAVAILABLE`)

## 5. Single-Name Position Sizing & Instrument Accounting

### 5.1 Core Sizing Parameters & Volatility-Normalized Formula

- `W_max_entry = 10.0% NAV` *(starter/speculative `5.0%`)* · `W_max_single = 12.0% NAV` *(hard MTM trim ceiling, common + delta-adjusted options)* · `sigma_floor = 25%` · `R_1sigma_wk_max = 1.0% NAV` *(starter `0.5%`)*.
- `wk_move_1sigma = max(rv_21d_c2c, iv_30d, 25%) / sqrt(52)` *(Finviz Parkinson `rv_1m` fallback if C2C RV unavailable)*.
- `W_vol(i) = min(R_1sigma_wk_max / wk_move_1sigma, W_max_entry)` and `W_target(i) = min(W_vol(i) * m_stock(i), W_theme_rem(i), W_book_rem)`.
  - *Example:* At `65%` effective vol (`wk_move_1sigma = 9.0%`), `1.0% / 9.0% = 11.1%` → capped at `W_vol = 10.0% NAV`; at `108%` vol (`15.0%` 1W `1σ`), `W_vol = 6.7%`, so `QUARTER WEIGHT (0.25x)` yields `W_target = 1.7% NAV` (clamped further by any tighter L1/L2 headroom). Remaining Net/Gross capacity may hold index ETFs or discretionary names inside L1 limits.

### 5.2 Verbatim `stock` PM Sizing Directive Multipliers ([`stock/scorecard.md`](./stock/scorecard.md))

| `stock` PM Sizing Directive | `m_stock` | New Adds? | Existing-Core Hold Policy |
| :--- | :---: | :---: | :--- |
| `FULL WEIGHT / CORE ADD (1.0x)` | `1.00` | Yes | Hold up to `W_target(i)` |
| `STANDARD WEIGHT (0.75x–1.0x)` | `0.85` *(`0.75` if `PULLBACK IN UPTREND` / `UNCLASSIFIED TREND`)* | Yes | Hold up to `W_target(i)` |
| `HALF WEIGHT / TACTICAL ONLY (0.5x)` | `0.50` | Yes *(within L1/L2)* | Hold up to `W_target(i)` |
| `QUARTER WEIGHT / DEFENSIVE (0.25x)` | `0.25` | Defensive only | Trim excess toward `W_target(i)` |
| `NO NEW ADDS / MACRO & EVENT VETO` or `NO NEW ADDS / DATA UNAVAILABLE` | `m_add = 0.00` | **No (`0%`)** | Hold `<= 0.25 * W_vol(i)` unhedged (or OLS pair-hedged / put-spread protected so net factor weight meets the cap) |

### 5.3 Instrument Selection, Options Caps & OLS Pair-Hedge Credit

- **Expression Selection (`recommend_stock_trade_expression`, [`execution-vol-options.md`](./stock/execution-vol-options.md)):** Priority 1 liquidity/verification veto (`< 1,000` daily contracts, `~30D` `exec_atm_ba_pct >= 12.0%` preferring `g_next`, **or** `opt_unverified`/`iv_stale`) forces **Cash delta only**.
- **Unhedged Long Option Premium Caps (`INV-PM-7`):** **`<= 2.0% NAV`** per underlying, **`<= 10.0% NAV`** book-wide; sum delta-adjusted option notional with stock equity for `W_target(i)` and `W_max_single` (`12.0%`).
- **OLS Pair-Hedge Credit:** When `hedge_per_100` is active (`R² >= 0.25`, capped at **`1.50×`** / `$150` per `$100` notional, raw ratio in `hedge_per_100_raw`), shorting `50%–100%` of the prescribed theme ETF (`SMH`, `GRID`, `XLF`, `QQQ`) offsets net beta-adjusted L1 Net and L2 Theme caps while still counting toward L1 Gross.

## 6. Asymmetric Hysteresis, Confirmation & Anti-Whipsaw

Risk reduction **MUST** be faster than risk expansion (enforced live by [`evaluate_hysteresis`](../../scripts/common/core_analysis/hysteresis.py) across `positioning`, `ai-credit`, `cybersecurity`, and `stock`, with `sizing_score` persisted in `stocks-history.csv`):

| Transition | Trigger | Confirmation & Timing |
| :--- | :--- | :--- |
| **Fast De-Risk (`T+0`)** | `forced_unwind`, `MECHANICAL FLUSH`, `DATA UNAVAILABLE`, `SYSTEMIC HYPERSCALER CONTAGION`, `8-K Item 2.04`, `MATERIAL DILUTION`, `BINARY EARNINGS <= 14d`, `30d IV >= 100%`, stop breach | **Immediate (`T+0`):** Freeze adds and execute required trim/hedge without waiting for a second close. |
| **Standard Downgrade** | Single-day score slip without hard breaker | **Freeze adds at `T+0`**; force trims after **`2` consecutive sessions** (or `T+0` if `W_current > 1.5 * W_target` or stop hits). |
| **Slow Re-Risk (Upgrade)** | Move to higher book/theme/name band | Require **`2` consecutive runs** in higher band **AND** `>= 1`-pt score buffer past cutoff (or explicit clearance, e.g., post-earnings `delta == -1`, `VIX/VIX3M < 0.95` × 2 sessions). |
| **Drift Deadband** | Minor MTM drift around `W_target(i)` | **Skip rebalance** when `|W_current - W_target| < max(1.0% NAV, 20% of W_target)`. |

## 7. Trade Lifecycle: Pre-Trade Gate, Tranching, Trims & Stops

### 7.1 Mandatory 5-Point Pre-Trade Gate
1. **Provenance & Freshness:** No `DEGRADED`/`UNAVAILABLE` blocker or `> 7d` stale CSV across feeding monitors.
2. **Multi-Level Caps:** Post-trade book satisfies L1, L2, and L3 (`W_target`, `W_max_single`) via `min()`.
3. **Events & Filings:** Verify earnings countdown (`0–14d`), Form 4 discretionary cluster selling / `10b5-1`, `13D`, and 30d dilution (`S-3`/`F-3`/`424B4`/`424B5`).
4. **Liquidity:** `Rel Vol < 0.65x` → **limit orders only**; obey Priority 1 options liquidity veto.
5. **Log & Pre-Mortem:** Record entry price, `% NAV`, invalidation trigger, and rationale; for any new add **`>= 5.0% NAV`**, run the Adversarial Thesis Pre-Mortem ([`Playbook 04 §C`](../../playbooks/04-gemini-notebooks-and-thesis-hubs.md)) or [`socratic-ic-grill`](../../.agents/skills/socratic-ic-grill/SKILL.md).

### 7.2 3-Tranche Entry Staging

| Tranche | Share of `W_target` | Entry Gate |
| :---: | :---: | :--- |
| **1** | `33%` | Near `20D`/`50D` support or confirmed reclaim close (within L1–L3 limits). |
| **2** | `33%` | `>= 2` sessions holding support, `Rel Vol >= 0.80x`, unrealized loss `>= -1.0 × ATR(14)`. |
| **3** | `34%` | `Setup Trend == UPTREND (>50D & >200D)` AND `positioning >= NEUTRAL` AND `stock >= STANDARD WEIGHT (0.75x–1.0x)`. |

> **No Averaging Down (`INV-PM-8`):** **MUST NOT** add to a losing position when `Setup Trend == DOWNTREND (<50D & <200D)` AND directive is `QUARTER WEIGHT / DEFENSIVE (0.25x)` or `NO NEW ADDS`.

### 7.3 Extension & Profit-Taking Trims
Trim **`25%–33%`** (or overwrite OTM calls when `VRP >= +10.0%` and options pass liquidity) if:
- Close `> 50-DMA + 2.5 × ATR(14)` with `RSI >= 72`;
- Underlying MTM weight exceeds **`W_max_single` (`12.0% NAV`)**; or
- Theme enters **`PARABOLIC / CROWDED BREAKOUT`**.

### 7.4 3-Trigger Invalidation & Stop Matrix (First Hit Wins)

| Trigger | Condition | Mandatory Action |
| :--- | :--- | :--- |
| **1. Technical Stop** | Close below invalidation DMA (`50D` tactical / `200D` core) by `>= 1.0 × ATR(14)` on `Rel Vol >= 0.80x`, **OR** trade loss hits **`-1.5% NAV`** (intraday emergency cap **`-2.0% NAV`**) | Exit or trim to `<= 0.25 * W_vol` hedged; log post-mortem before re-entry. |
| **2. Fundamental / Credit / Filing** | XBRL cash runway `< 6Q` without financing; `8-K Item 2.04` default/acceleration; surprise dilutive `424B5`/`S-3`; `CRWV 5Y CDS >= 1,300 bp` + impaired GPU settle (`NBIS`); or `ORCL 5Y CDS >= 400 bp` + `SYSTEMIC HYPERSCALER CONTAGION` (`BE`/`EROC`) | Immediate `T+0` risk-off (`m_add = 0.00`, trim/hedge per §5.2). |
| **3. Portfolio Drawdown Breaker** *(Trailing 20D Peak-to-Trough NAV)* | **`-5.0%`:** Net ceiling **`-15 pp`**; freeze `0.5x` tactical entries.<br>**`-8.0%`:** Force `DEFENSIVE / HEDGED` envelope (`<= 90%` gross / `<= 55%` net / `>= 20%` cash) + Weekly Thesis-Drift Audit (`Playbook 04 §B`).<br>**`-12.0%`:** Force `MAX DEFENSIVE` (`<= 65%` gross / `<= 35%` net / `>= 35%` cash) + **`5`-session gross-expansion cooldown**. | Mandatory book override until recovered or cooldown + audit complete. |

## 8. Client-Side IBKR Portfolio Reconciliation Contract

Runs **100% locally** in [`web/app.js`](../../web/app.js) (`#pmComplianceBox`, `#cashUsdInput`, in-memory `#peakNavUsdInput`, `#portfolioWarnings`), joining Firestore-backed **`/api/monitors`** summaries with browser-parsed IBKR Flex or non-Flex USD CSVs (zero server upload; dollar NAV/cash/`peakNavUsd` never persisted in `localStorage`).

| Risk Dimension | `web/app.js` Variables | Target Limit | Hard Cap |
| :--- | :--- | :---: | :---: |
| **Single Underlying** | `underlyings[].pct`, `deltaExposure` | `<= W_target(i)` | `<= 12.0% NAV` |
| **Concentration** | `hhi` (`0..10,000`, grouped by underlying) / `effN` | `<= 1,800` (`Eff N >= 5.5`) | `<= 2,500` (`Eff N >= 4.0`) |
| **Top-N** | `top3Pct` | `<= 40%` | `<= 50%` |
| **Gross / Net / Cash** | `grossPctNav`, `netPctNav`, `deltaGrossPctNav`, `deltaNetPctNav`, `cashPctNav`, `freeCashPctNav` *(net of short proceeds)* | Per §3 envelope | Envelope bounds |
| **Options & Pin Risk** | `optVal`, `longOptPrem`, `curBe`, `notionalShares`, `retPct`, `precomputedDeltaExp` | Prem `<= 10%` book / `<= 2%` name | Flag `<= 14 DTE` pin risk |
| **Non-USD FX** | `FXRateToBase` / `FxRateToUSD` *(no double-conversion on USD exports)* + `warnings` | `<= 15% NAV` unhedged | Check vs. `JPY` carry alert |

**Live overlay rules (`INV-PM-9`):** Checks L1 cash floors against `freeCashPctNav` when shorts are held; clamps `HOLD / VERIFY POSITIONING FEEDS` to `65%` gross / `35%` net / `35%` cash; evaluates L2/L3 cluster caps on **net signed** delta exposure (`neocloudCap`/`powerCap` scaled by `creditMult` + GPU-impaired `11.25%` base); warns on missing-`Delta` options legs and held `NO NEW ADDS` vetoes; applies in-memory §7.4 drawdown clamps (`-5%/-8%/-12%`) and verifies cash balances omitted from positions-only CSVs.

## 9. Operational Daily & Weekly Cadence (HKT ↔ US Eastern)

| Window (HKT) | Window (US ET) | Action / Artifact |
| :--- | :--- | :--- |
| **`06:20 HKT`** | `18:20 ET` *(prev evening)* | Daily DAG ([`workflow-loops-and-architecture-spec.md`](../architecture/workflow-loops-and-architecture-spec.md) §2.1) runs all monitors and syncs CSVs/SVGs/reports to Firestore. |
| **`06:50 HKT`** | Morning review | Open **`📋 Full Desk`** (`/brief/<hub>`); check L0 freshness, L1–L3 caps, and hysteresis streaks. |
| **`20:00–21:30` (EDT) / `21:00–22:30` (EST)** | `08:00–09:30 ET` *(Pre-Market)* | Review overnight gaps, `8-K`s, `CRWV`/`ORCL` credit news, and limit prices. |
| **`21:30–21:45` (EDT) / `22:30–22:45` (EST)** | `09:30–09:45 ET` *(Open Auction)* | Avoid execution on gap or thin-tape (`Rel Vol < 0.65x`) sessions except `-2.0% NAV` emergency stop. |
| **`03:30–04:00` (EDT) / `04:30–05:00` (EST)** | `15:30–16:00 ET` *(Close Window)* | Confirm DMA holds/breaks; execute staged tranches and rebalances with limit orders. |
| **Post-Market / Sunday (HKT)** | Debrief & Audit | 5-min post-market debrief (`Playbook 04 §A`); Sunday Thesis-Drift Audit (`§B` / `socratic-ic-grill`) and 20D drawdown check. |

## 10. FMEA, Coverage Boundary & Normative Invariants

### 10.1 Failure Modes & Mitigations

| Failure Mode | Mitigation / Guard |
| :--- | :--- |
| Upstream CSV `> 7d` stale or feed `DATA UNAVAILABLE` | L0 fail-closed gate freezes new adds (`INV-PM-2`). |
| Thin-tape stop-hunt (`Rel Vol < 0.65x`) | Limit orders only; DMA stop requires `Rel Vol >= 0.80x` close (`-2.0% NAV` cap still binds). |
| Single-day threshold whipsaw | Asymmetric hysteresis (§6): `T+0` de-risk, 2-session + 1-pt deadband upgrade, drift deadband. |
| Hidden AI-factor correlation | §4.1 AI/Power cluster cap (`30%` base, scaled by `ai-credit` + `gpu-rent`). |
| Options slippage | Priority 1 veto (`< 1,000` vol or `>= 12%` spread) forces cash delta (`INV-PM-7`). |
| Positions-only CSV missing Cash | `#cashUsdInput` + `freeCashPctNav` warning (`INV-PM-9`). |
| Paid-data blind spots (PB / CTB / signed GEX) | §10.2 Coverage Boundary + `1.0%` weekly `1σ` cap + §7.4 drawdown breakers. |

### 10.2 Coverage Boundary — What Free Public Data Cannot Observe

Even when all 6 monitors are `OK`, this framework cannot observe:
- **Live stock-borrow utilization, `CTB` fee spikes, and recall squeezes** (public SI lags 10–18d; critical for `EROC`, `NBIS`).
- **Signed customer-origin 0DTE/1DTE dealer gamma (`GEX`), Vanna, and Charm** (Tauric supplies unsigned OI-convention proxies only).
- **Prime-brokerage Gross/Net leverage percentiles and multi-manager VIP crowding alerts**.
- **Corporate `10b5-1` buyback desk execution, dark-pool block direction, and `15:50 ET` MOC imbalances**.
- **Intraday order-book depth, private GPU-SPV covenants, and exact IBKR tax-lot/margin liquidation thresholds**.

### 10.3 Normative Invariants (`INV-PM-1` through `INV-PM-10`)

| ID | Requirement | Enforcement |
| :--- | :--- | :--- |
| **`INV-PM-1`** | **Client-Side Privacy:** Raw IBKR CSVs, account IDs, and dollar NAV stay on-device; LLM prompts use `% NAV` only. | `web/app.js` + `AGENTS.md` + Playbook 04 |
| **`INV-PM-2`** | **Fail-Closed L0 Gate:** `DATA UNAVAILABLE`, `PARTIAL DATA / VERIFY CDS`, `HOLD / VERIFY {POSITIONING,CREDIT,CYBER} FEEDS`, or `> 7d` stale CSV freezes new adds in scope. | All 6 monitors (§2, §3, §4) |
| **`INV-PM-3`** | **Most-Restrictive-Wins (`min()`):** Tighter L0–L2 caps always override constructive L3–L4 signals. | §2 formula & conflict table |
| **`INV-PM-4`** | **Vol-Normalized Risk Budget:** `W_vol = min(R_1sigma_wk_max / wk_move_1sigma, W_max_entry)` (`1.0%` core / `0.5%` starter; `W_max_entry = 10%`, `W_max_single = 12%`, `sigma_floor = 25%`). | §5.1–5.2 & `monitor_stock.py` |
| **`INV-PM-5`** | **Asymmetric Hysteresis:** Hard breakers de-risk at `T+0`; upgrades require `2` runs + `>= 1`-pt buffer (or event clearance); drift deadband suppresses churn. | §6 & `core_analysis/hysteresis.py` |
| **`INV-PM-6`** | **Correlated Theme Caps:** AI/Power (`NBIS`/`BE`/`EROC`/`NVDA`/`AVGO`), Cyber (`CIBR`), and Rates/Housing (`RKT`) roll up to §4 scaled limits. | §4.1–4.3 & `web/app.js` |
| **`INV-PM-7`** | **Options Liquidity & Premium Caps:** `< 1,000` contracts, `>= 12%` ATM spread, or unverified chain forces cash delta; long option premium `<= 2.0%` name / `<= 10.0%` book. | §5.3, §7.1 & `web/app.js` |
| **`INV-PM-8`** | **No Averaging Down:** Never add to a losing `DOWNTREND` position with `QUARTER WEIGHT` or `NO NEW ADDS`. | §7.2 & `web/app.js` |
| **`INV-PM-9`** | **Client-Side IBKR Reconciliation:** [`web/app.js`](../../web/app.js) (`hhi` `0..10,000`, `freeCashPctNav`, `FXRateToBase`, delta Gross/Net, `#pmComplianceBox`) enforces live compliance. | §8 & [`test_portfolio_reconciliation.js`](../../tests/web/test_portfolio_reconciliation.js) |
| **`INV-PM-10`** | **Tier C Governance & Spec Indexing:** Discretionary parameters carry explicit Tier C disclosure; spec indexed in `docs/README.md` with valid relative links. | [`verify_gates.py`](../../scripts/ops/verify_gates.py) (`architecture-and-docs`) |
