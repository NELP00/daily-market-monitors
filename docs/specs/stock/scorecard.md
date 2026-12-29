# Stock Monitor (`v4`) — Setup Classification & PM Sizing Scorecard Spec

**Document Version:** `4.0`  
**Effective Date:** `2026-12-28`  
**Status:** Normative logic specification for [`evaluate_stock_scorecard`](../../../scripts/monitors/monitor_stock.py) and [`synthesize_stock_scorecard`](../../../scripts/monitors/monitor_stock.py)  
**Verified By:** [`tests/python/monitors/test_monitor_stock_institutional.py`](../../../tests/python/monitors/test_monitor_stock_institutional.py) (`test_wave3_pm_sizing_scorecard_directives_and_vetoes`, `test_v4_scorecard_vol_guard_offtaker_cds_and_xbrl_runway`)  
**Consumer Contract:** [`web/server.js`](../../../web/server.js) extracts `setupTrend` via `/\*\*Setup Trend:\s*`([^`]+)`\*\*/` and `sizingDirective` via `/\*\*PM Sizing Directive:\s*`([^`]+)`\*\*/`; [`web/app.js`](../../../web/app.js) renders compact sizing/trend context on stock cards.

---

## 1. Single Purpose & Non-Goals

This spec governs the **pure, zero-I/O single-stock setup & PM position-sizing synthesis**: taking pre-computed technicals, execution/volatility metrics, factor-beta residuals, earnings event risk, SEC insider/dilution signals, audited SEC XBRL cash quality, and freshness-guarded cross-monitor macro/credit backdrops, and producing:
1. Canonical **`Setup Trend`** (`5` labels)
2. Bounded **`PM Sizing Score`** (`-12..+5` integer) and **`PM Sizing Directive`** (`5` canonical sizing bands)
3. Prioritized, non-redundant **`Desk Alerts`** banner (hard `risk_flags` first, then `info_notes`)

It is intentionally separate from:
- **Upstream CSV loading & staleness TTLs** (`docs/specs/stock/cross-monitor.md`).
- **SEC XML/iXBRL/XBRL parsing** (`docs/specs/stock/sec-filings.md`).
- **Execution/DMA/RV/factor-beta/options/trade-expression math** (`docs/specs/stock/execution-vol-options.md`).

> **Parameter Calibration Disclosure:** All numeric cutoffs and point weights below are **Tier C discretionary PM sizing guardrails** (not ML/backtest fitted). Missing (`None`) or stale (`stale=True` / `fpi_annual_lag=True`) inputs **MUST** contribute `0` points and **NEVER** satisfy a positive risk or bull trigger.

---

## 2. Canonical `Setup Trend` Classification (5 Labels)

Evaluated from `dist_dma50_pct` (fallback `SMA50`) and `dist_dma200_pct` (fallback `SMA200`):

| Condition | Canonical `Setup Trend` |
| :--- | :--- |
| `sma50 > 0` and `sma200 > 0` | `UPTREND (>50D & >200D)` |
| `sma50 < 0` and `sma200 < 0` | `DOWNTREND (<50D & <200D)` |
| `sma50 > 0` and `sma200 < 0` | `COUNTER-TREND BOUNCE (>50D, <200D)` |
| `sma50 <= 0` and `sma200 >= 0` (at least one non-zero) | `PULLBACK IN UPTREND (<50D, >200D)` |
| Either `sma50 is None` or `sma200 is None` | `UNCLASSIFIED TREND` |

---

## 3. Eight-Signal PM Sizing Truth Table (`evaluate_stock_scorecard`)

| # | Signal Domain | Condition | Points | Hard Veto / Cap? | Desk Alert Fragment |
| :-: | :--- | :--- | :---: | :---: | :--- |
| **1** | **Trend Regime** | `UPTREND` / `PULLBACK` / `BOUNCE` / `DOWNTREND` / `UNCLASSIFIED` | `+2 / +1 / -1 / -2 / 0` | No | *(shown in `Setup Trend`)* |
| **2** | **Volatility & VRP** | `30d IV >= 100%` | `-2` | Caps max at `HALF WEIGHT` | `**EXTREME VOL (\`30d IV <val>%\`) — size half-weight**` |
| | | `VRP <= -5.0%` **AND** `(iv30 is None or iv30 < 85.0)` *(v4 chaos guard)* | `+1` | No | *(constructive vol carry — suppressed when `IV >= 85%`)* |
| | | `VRP >= +15.0%` (rich options vs. RV) | `-1` | No | *(elevated vol premium)* |
| **3** | **Binary Earnings** | `earnings_info["upcoming_binary"] == True` (`0 <= delta <= 14d`) | `-2` | Caps max at `HALF WEIGHT` | `**BINARY EARNINGS TODAY / IN <d>d — size for gap risk**` |
| **4** | **Short Crowding** | `Short Float >= 30.0%` | `-2` | No | `**EXTREME SHORT CROWDING (<si>% SI)** — high squeeze/gap risk` |
| | | `18.0% <= Short Float < 30.0%` | `-1` | No | `**HEAVY SHORT INTEREST (<si>% SI)** — elevated battleground tape` |
| **5** | **SEC Insider, Dilution & Audited XBRL Cash Quality** | `cluster_discretionary == True` (`>=2` distinct discretionary sellers or `>=3` sales w/ `>=1` discretionary in 14d) | `-2` | No | `**CLUSTER INSIDER SELLING (<n> Form 4 sales, <k> discretionary[, ~$X] in 14d)**` |
| | | `cluster_10b5_1_only == True` (`>=3` sales, all 10b5-1) | `0` | No | `10b5-1 scheduled insider selling (<n> Form 4s in 14d)` *(info)* |
| | | `material_dilution_forms` non-empty (`S-3`/`F-3`/`424B4`/`424B5`/`S-1`/`F-1` in 30d) | `-2` | Caps max at `HALF WEIGHT` | `**MATERIAL DILUTION / OFFERING (\`<forms>\` in 30d)**` |
| | | `routine_equity_forms` (`S-8` only) | `0` | No | *(informational only — NEVER red-flag penalty)* |
| | | `len(buy_insiders) >= 1` (open-market Form 4 `P` buys in 14d) | `+1` | No | `Insider open-market buying (<k> buyer(s) in 14d)` *(info)* |
| | | `sec_xbrl` non-lagged (`not fpi_annual_lag`) and `cash_runway_q < 6.0` *(v4)* | `-1` | No | `**SHORT CASH RUNWAY (<q>Q at XBRL FCF burn)** — financing risk` |
| | | `sec_xbrl` non-lagged, `net_income >= $10M`, and `cash_conversion_pct < 60.0%` *(v4)* | `0` | No | `Working-capital drag (XBRL OCF/NI <pct>% — cash conversion lags GAAP)` *(info)* |
| **6** | **Execution, Liquidity & Idiosyncratic Shock** | `cliff_breach` non-empty (`-2.0% <= dist < 0` on 50D/200D) | `-1` | No | `**TRIGGER CLIFF BREACH (<levels>)**` |
| | | `cliff_support` non-empty (`0 <= dist <= +2.0%` on 50D/200D) | `0` | No | `SUPPORT CLIFF WATCH (<levels>)` *(info)* |
| | | `thin_tape == True` (`Rel Vol < 0.65x`) | `-1` | No | `**THIN TAPE (\`Rel Vol <rv>x\`) — avoid chasing illiquid moves**` |
| | | `factor_beta["primary"]["idio_z_1d"]` has `|z| >= 2.2` *(v4)* | `0` | No | `IDIOSYNCRATIC SHOCK (1D resid <r>%, <z>σ vs \`<etf>\`)` *(info)* |
| **7** | **Rates & Sector Credit** | `rate_sensitivity == "nominal_10y_mortgage"` and `us10y >= 4.75%` | `-2` | No | `**REFI FREEZE HEADWIND (\`10Y UST <val>%\`)**` |
| | | `rate_sensitivity == "real_10y"` and `real10 >= 2.50%` | `-1` | No | `**REAL-RATE HEADWIND (\`10Y Real <val>%\`)**` |
| | | `credit_exposure == "neocloud_crwv"` and `crwv_5y_bp >= 1300` | `-2` | No | `**NEOCLOUD CREDIT ACUTE STRESS (\`CRWV CDS <val> bp\`)**` |
| | | `credit_exposure == "neocloud_crwv"` and `1000 <= crwv_5y_bp < 1300` | `-1` | No | `**NEOCLOUD CREDIT OVERHANG (\`CRWV CDS <val> bp\`)**` |
| | | `credit_exposure == "dc_offtaker"` and `orcl_5y_bp >= 400` *(v4)* | `-2` | No | `**OFFTAKER CREDIT ACUTE STRESS (\`ORCL CDS <val> bp\`)**` |
| | | `credit_exposure == "dc_offtaker"` and `250 <= orcl_5y_bp < 400` *(v4)* | `-1` | No | `**OFFTAKER CREDIT OVERHANG (\`ORCL CDS <val> bp\`)**` |
| **8** | **Macro Positioning Gate** | `regime == "MECHANICAL FLUSH"` | `-2` | Caps max at `QUARTER WEIGHT` | `**MACRO FLOWS: \`MECHANICAL FLUSH\` [· PM <score>]**` |
| | | `regime in ("FRAGILE / TRIGGER CLIFF", "CROWDED / AIR-POCKET")` | `-1` | No | `**MACRO FLOWS: \`<regime>\` [· PM <score>]**` |
| | | `regime == "ASYMMETRIC LONG"` | `+1` | No | *(constructive macro tailwind)* |
| | | `pm_score is not None and pm_score <= -8` | `-1` | No | *(appends `PM <score>` to macro alert)* |

### 3.1 Rationale for `v4.0` Signal Hardening
- **Signal 2 Extreme-Vol Chaos Guard (`iv30 < 85.0`):** In `v3`, a stock crashing at `113% IV` with `121% RV` (`VRP = -8%`) received `+1` constructive VRP carry while simultaneously triggering `-2` `EXTREME VOL`. In `v4`, negative VRP only awards `+1` when `30d IV < 85%` (normal-to-moderate vol regimes where buying options is genuinely cheap rather than distressed realized-vol chaos).
- **Signal 5 XBRL Cash Quality (`<6Q` runway & `<60%` OCF/NI):** Audited SEC EDGAR XBRL directly captures balance-sheet financing risk and working-capital divergence (`BE` 9M 2026 `OCF/NI = 52%`, `$273M / $522M`), guarded by `not fpi_annual_lag` so stale `20-F` annual numbers (`NBIS` FY2025) never trigger false current-quarter alerts.
- **Signal 7 `dc_offtaker` Offtaker Credit Wiring:** AI Power Grid names (`BE`, `EROC`) depend on hyperscaler/Oracle data-center capex solvency (e.g., Oracle Project Jupiter). `v4` wires `ORCL 5Y CDS >= 250 bp` (`-1`) and `>= 400 bp` (`-2`) directly into Signal 7 instead of printing ORCL CDS as passive text.

---

## 4. Five Canonical `PM Sizing Directive` Bands

Given `score` (clamped to `[-12, +5]`) and active hard caps:

| Priority / Score Band | Canonical `PM Sizing Directive` | Web Pill Class |
| :--- | :--- | :---: |
| `score <= -7` | `NO NEW ADDS / MACRO & EVENT VETO` | `pill-neg` |
| `-6 <= score <= -4` (or `MECHANICAL FLUSH` cap) | `QUARTER WEIGHT / DEFENSIVE (0.25x)` | `pill-neg` |
| `-3 <= score <= -1` (or `HALF WEIGHT` cap from Extreme Vol / Binary Earnings / Material Dilution) | `HALF WEIGHT / TACTICAL ONLY (0.5x)` | `pill-neu` |
| `0 <= score <= +2` (no hard cap) | `STANDARD WEIGHT (0.75x–1.0x)` | `pill-pos` |
| `score >= +3` (no hard cap) | `FULL WEIGHT / CORE ADD (1.0x)` | `pill-pos` |

- `synthesize_stock_scorecard(...)` remains available as a backward-compatible wrapper returning `(setup_trend, desk_alerts)`.

---

## 5. Worked Live Numerical Traces (`2026-12-28` Session)

| Signal | `NBIS` (`ai_neocloud`) | `BE` (`ai_power_grid`) | `EROC` (`ai_power_grid`) | `RKT` (`mortgage_fintech`) |
| :--- | :---: | :---: | :---: | :---: |
| 1. Trend | `DOWNTREND` (`-2`) | `COUNTER-TREND BOUNCE` (`-1`) | `COUNTER-TREND BOUNCE` (`-1`) | `UPTREND` (`+2`) |
| 2. Vol & VRP | `IV 86.4%`, `VRP -22.1%` → **`0`** *(v4 `>=85%` guard)* | `IV 73.4%`, `VRP -35.6%` → **`+1`** | `IV 113.2%` (`-2`, half-cap), `VRP -7.9%` → **`-2`** *(guard blocks `+1`)* | `IV 42.9%`, `VRP -2.4%` → **`0`** |
| 3. Binary Earnings | `45d` (`0`) | `38d` (`0`) | `85d` (`0`) | `56d` (`0`) |
| 4. Short Crowding | `23.6%` (`-1`) | `8.6%` (`0`) | `56.7%` (`-2`) | `16.7%` (`0`) |
| 5. Insider / XBRL | `0` *(FPI lag guards XBRL)* | Cluster discr. sales (`-2`) + `OCF/NI 52%` *(info)* | `10b5-1` only (`0`), XBRL Cash `$549M` (`0`) | `S-8` only (`0`) |
| 6. Execution / Liq | `Rel Vol 0.57x` (`-1`) | `Rel Vol 0.35x` (`-1`) | `Rel Vol 0.56x` (`-1`) | `Rel Vol 0.33x` (`-1`) |
| 7. Rates & Credit | `Real 2.87%` (`-1`) + `CRWV 1,154 bp` (`-1`) | `Real 2.87%` (`-1`) + `ORCL 356 bp` (`-1`) | `Real 2.87%` (`-1`) + `ORCL 356 bp` (`-1`) | `10Y 5.04%` (`-2`) |
| 8. Macro Gate | `FRAGILE` (`-1`) + `PM -11` (`-1`) | `FRAGILE` (`-1`) + `PM -11` (`-1`) | `FRAGILE` (`-1`) + `PM -11` (`-1`) | `FRAGILE` (`-1`) + `PM -11` (`-1`) |
| **Total Score** | **`-8`** | **`-7`** | **`-10`** | **`-3`** |
| **Directive** | `NO NEW ADDS / MACRO & EVENT VETO` | `NO NEW ADDS / MACRO & EVENT VETO` | `NO NEW ADDS / MACRO & EVENT VETO` | `HALF WEIGHT / TACTICAL ONLY (0.5x)` |

---

## 6. Mandatory Logic Audit Invariants & Test Traceability

| ID | Invariant | Enforcing Unit Test (`tests/python/monitors/test_monitor_stock_institutional.py`) |
| :--- | :--- | :--- |
| **INV-SC-1** | **Routine `S-8` Non-Escalation:** An `S-8` filing alone contributes `0` points and does **NOT** trigger `MATERIAL DILUTION / OFFERING`. | `test_wave3_pm_sizing_scorecard_directives_and_vetoes` |
| **INV-SC-2** | **Binary Earnings & Extreme Vol Hard Caps:** Even in a clean `UPTREND`, `upcoming_binary=True` or `30d IV >= 100%` caps `PM Sizing Directive` at `HALF WEIGHT / TACTICAL ONLY (0.5x)` or lower and emits the alert. | `test_wave3_pm_sizing_scorecard_directives_and_vetoes` |
| **INV-SC-3** | **Thin-Tape, Trigger-Cliff & Neocloud Credit Wiring:** `Rel Vol < 0.65x`, `cliff_breach`, and `CRWV 5Y CDS >= 1000 bp` on `NBIS` all enter `Desk Alerts` and deduct points. | `test_wave3_pm_sizing_scorecard_directives_and_vetoes` |
| **INV-SC-4** | **`MECHANICAL FLUSH` & Deep Negative Score Veto:** `regime="MECHANICAL FLUSH"` caps sizing at `QUARTER WEIGHT / DEFENSIVE (0.25x)` or lower; combined vetoes (`score <= -7`) return `NO NEW ADDS / MACRO & EVENT VETO`. | `test_wave3_pm_sizing_scorecard_directives_and_vetoes` |
| **INV-SC-5** | **All-Missing / Clean Uptrend Boundaries:** All-empty inputs return `UNCLASSIFIED TREND` + `STANDARD WEIGHT (0.75x–1.0x)` (`score=0`); clean uptrend + constructive vol + `ASYMMETRIC LONG` returns `FULL WEIGHT / CORE ADD (1.0x)`. | `test_wave3_pm_sizing_scorecard_directives_and_vetoes` |
| **INV-SC-6** | **Extreme-Vol VRP Chaos Guard (`v4`):** `VRP <= -5.0%` awards `+1` when `iv30 < 85%` (or `None`), and awards `0` when `iv30 >= 85%` (preventing false bull credit during `90–120% IV` blowups). | `test_v4_scorecard_vol_guard_offtaker_cds_and_xbrl_runway` |
| **INV-SC-7** | **AI Offtaker Credit & XBRL Cash Quality (`v4`):** `dc_offtaker` (`BE`/`EROC`) deducts `-1` at `ORCL CDS >= 250 bp` and `-2` at `>= 400 bp`; non-lagged XBRL `<6Q` runway deducts `-1` (`fpi_annual_lag=True` suppressed); `OCF/NI < 60%` (`NI >= $10M`) and `|idio_z_1d| >= 2.2σ` emit clean info alerts. | `test_v4_scorecard_vol_guard_offtaker_cds_and_xbrl_runway` |
