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
2. Bounded **`PM Sizing Score`** (`-12..+7` integer) and **`PM Sizing Directive`** (`5` canonical sizing bands)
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
| | | `VRP <= -5.0%` **AND** `(iv30 is None or iv30 < 85.0)` **AND** `not iv_stale` *(v4.3)* | `+1` | No | *(constructive vol carry — suppressed when `IV >= 85%` or stale)* |
| | | `VRP >= +15.0%` (rich options vs. RV) | `-1` | No | *(elevated vol premium)* |
| **3** | **Binary Earnings** | `earnings_info["upcoming_binary"] == True` (`0 <= delta <= 14d`) | `-2` | Caps max at `HALF WEIGHT` | `**BINARY EARNINGS TODAY / IN <d>d — size for gap risk**` |
| **4** | **Short Crowding** | `Short Float >= 30.0%` | `-2` | No | `**EXTREME SHORT CROWDING (<si>% SI)** — high squeeze/gap risk` |
| | | `18.0% <= Short Float < 30.0%` | `-1` | No | `**HEAVY SHORT INTEREST (<si>% SI)** — elevated battleground tape` |
| **5** | **SEC Insider, Dilution & Audited XBRL Cash Quality** | `debt_default_8k_30d == True` (`8-K`/`8-K/A` `Item 2.04` in 30d) *(v4.3)* | `-3` | **Hard `NO NEW ADDS` veto (`cap_veto`)** | `**DEBT DEFAULT / ACCELERATION (\`8-K Item 2.04\`)**` |
| | | `cluster_discretionary == True` (`>=2` distinct discretionary sellers or `>=3` sales w/ `>=1` discretionary in 14d) | `-2` | No | `**CLUSTER INSIDER SELLING (<n> Form 4 sales, <k> discretionary[, ~$X] in 14d)**` |
| | | `sustained_discretionary_selling_90d == True` *(v4.2, when not already 14d cluster)* | `-1` | No | `**SUSTAINED 90D INSIDER SELLING (...)**` |
| | | `cluster_10b5_1_only == True` (`>=3` sales, all 10b5-1) | `0` | No | `10b5-1 scheduled insider selling (<n> Form 4s in 14d)` *(info)* |
| | | `material_dilution_forms` non-empty (`S-3`/`F-3`/`424B4`/`424B5`/`S-1`/`F-1` in 30d) | `-2` | **Hard `NO NEW ADDS` veto (`cap_veto`)** *(v4.3)* | `**MATERIAL DILUTION / OFFERING (\`<forms>\` in 30d)**` |
| | | `routine_equity_forms` (`S-8` only) | `0` | No | *(informational only — NEVER red-flag penalty)* |
| | | `len(buy_insiders) >= 1` (14d) **OR** `len(buy_insiders_90d) >= 2` (90d) *(v4.2)* | `+1` | No | `Insider open-market buying (<k> buyer(s) in 14d/90d)` *(info)* |
| | | `sec_xbrl` non-lagged (`age_days <= 180`, incl. fresh `20-F`) and `cash_runway_q < 6.0` *(v4.3)* | `-2` | **Hard `NO NEW ADDS` veto (`cap_veto`)** | `**SHORT CASH RUNWAY (<q>Q at XBRL FCF burn)** — financing risk` |
| | | `sec_xbrl` non-lagged, `net_income >= $10M`, and `cash_conversion_pct < 60.0%` *(v4)* | `0` | No | `Working-capital drag (XBRL OCF/NI <pct>% — cash conversion lags GAAP)` *(info)* |
| | | `sec_xbrl` non-lagged and `shares_yoy_pct >= 12.0%` *(v4.2)* | `-1` | No | `**HEAVY SHARE DILUTION (+<x>% YoY XBRL)**` |
| | | `sec_xbrl` non-lagged and (`rpo_yoy_pct >= 25%` or (`gm_yoy_bps >= 200` & `rev_yoy_pct >= 15%`)) *(v4.2)* | `+1` | No | `XBRL fundamental inflection (...)` *(info)* |
| | | `1M`/`3M` consensus revisions *(v4.2)*: `tgt_pct <= -8%` or `fwd_eps_pct <= -5%` → `-1`; `tgt_pct >= +5%` or `fwd_eps_pct >= +3%` → `+1` | `-1 / +1` | No | `NEGATIVE <H> REVISIONS` / `Positive <H> revisions` |
| **6** | **Execution, Liquidity & Idiosyncratic Shock** | `cliff_breach` non-empty (`-2.0% <= dist < 0` on 50D/200D) | `-1` | No | `**TRIGGER CLIFF BREACH (<levels>)**` |
| | | `cliff_support` non-empty (`0 <= dist <= +2.0%` on 50D/200D) | `0` | No | `SUPPORT CLIFF WATCH (<levels>)` *(info + `execution_flags`)* |
| | | `thin_tape == True` (`Rel Vol < 0.65x`) *(v4.2 decoupled from sizing)* | `0` | No | `**THIN TAPE (\`Rel Vol <rv>x\`) — limit orders only, avoid chasing illiquid moves**` *(`execution_flags` + info)* |
| | | `factor_beta["primary"]["idio_z_1d"]` has `|z| >= 2.2` *(v4.2)* | `0` | No | `IDIOSYNCRATIC SHOCK (1D resid <r>%, <z>σ vs \`<etf>\`)` *(info + `execution_flags`)* |
| **7** | **Rates, Sector Credit & GPU Collateral** | `rate_sensitivity == "nominal_10y_mortgage"` and `us10y >= 4.75%` | `-2` | No | `**REFI FREEZE HEADWIND (\`10Y UST <val>%\`)**` |
| | | `rate_sensitivity == "real_10y"` and `real10 >= 2.50%` | `-1` | No | `**REAL-RATE HEADWIND (\`10Y Real <val>%\`)**` |
| | | `credit_exposure == "neocloud_crwv"` and `crwv_5y_bp >= 1300` | `-2` | No | `**NEOCLOUD CREDIT ACUTE STRESS (\`CRWV CDS <val> bp\`)**` |
| | | `credit_exposure == "neocloud_crwv"` and `1000 <= crwv_5y_bp < 1300` | `-1` | No | `**NEOCLOUD CREDIT OVERHANG (\`CRWV CDS <val> bp\`)**` |
| | | `credit_exposure == "dc_offtaker"` and `orcl_5y_bp >= 400` *(v4)* | `-2` | No | `**OFFTAKER CREDIT ACUTE STRESS (\`ORCL CDS <val> bp\`)**` |
| | | `credit_exposure == "dc_offtaker"` and `250 <= orcl_5y_bp < 400` *(v4)* | `-1` | No | `**OFFTAKER CREDIT OVERHANG (\`ORCL CDS <val> bp\`)**` |
| | | *(v4.3)* AI cluster `hyperscaler_bond_5y_bp >= 85`, `SYSTEMIC HYPERSCALER CONTAGION`, `HYPERSCALER CONTAGION`, or `DEFENSIVE / CUT` | `>= -2` | Caps max at `QUARTER WEIGHT` | `**SYSTEMIC AI CREDIT CONTAGION**` |
| | | *(v4.3)* AI cluster `CAUTIOUS / NO NEW NEOCLOUD ADDS` | `0` | **Hard `NO NEW ADDS` veto (`cap_veto`)** | `**AI CREDIT NEOCLOUD ADD FREEZE**` |
| | | *(v4.3)* `ai_neocloud` `gpu["collateral_impairment"]` (`B300`/`B200`/`H100` `<= -8%` or `List→Settle <= -30%`) | `-1` | Caps max at `HALF WEIGHT` | `**GPU COLLATERAL IMPAIRMENT**` |
| | | *(v4.3)* Any upstream macro CSV stale (`> 7d`) | `0` | **Hard `NO NEW ADDS` veto (`cap_veto`)** | `**STALE UPSTREAM CSV (>7d)**` |
| **8** | **Macro Positioning Gate** | `regime == "MECHANICAL FLUSH"` **OR** `pm_score <= -10` **OR** `MAX DEFENSIVE` call *(v4.3)* | `-2` *(deduped)* | **Hard `NO NEW ADDS` veto (`cap_veto`)** | `**MACRO FLOWS: \`<regime>\` [· PM <score>]**` |
| | | `regime in ("FRAGILE / TRIGGER CLIFF", "CROWDED / AIR-POCKET")` | `-1` | No | `**MACRO FLOWS: \`<regime>\` [· PM <score>]**` |
| | | `regime == "ASYMMETRIC LONG"` | `+1` | No | *(constructive macro tailwind)* |
| | | `pm_score <= -8` *(v4.2: ONLY when `s7_deducted == 0` and `regime != "MECHANICAL FLUSH"`)* | `-1` | No | *(prevents double-counting rates/CDS via Signal 7 + `pm_score`)* |

### 3.1 Rationale for `v4.0`, `v4.2` & `v4.3` Signal Hardening
- **Signal 2 Extreme-Vol Chaos Guard (`iv30 < 85.0`):** In `v3`, a stock crashing at `113% IV` with `121% RV` (`VRP = -8%`) received `+1` constructive VRP carry while simultaneously triggering `-2` `EXTREME VOL`. In `v4`, negative VRP only awards `+1` when `30d IV < 85%` (and `v4.3` suppresses `+1` when `iv_stale=True`).
- **Signal 5 XBRL Cash Quality & `v4.2`/`v4.3` Low-Frequency Signals:** Adds `90d` sustained discretionary selling (`-1`), multi-buyer `90d` buying (`+1`), heavy YoY share dilution (`>= 12%` → `-1`), RPO/GM+Rev fundamental inflection (`+1`), `1M`/`3M` consensus revision momentum (`±1`), and `8-K Item 2.04` debt default (`-3`, `cap_veto`). In `v4.3`, `fpi_annual_lag` is purely `age_days > 180` (with `is_fpi_20f` retained for the Coverage Boundary disclosure), while `<6Q` runway and material dilution escalate to `cap_veto`.
- **Signal 6 Decoupling (`v4.2`):** `thin_tape` (`Rel Vol < 0.65x`) moves to `execution_flags` (`0` pts) so holiday volume cannot falsely knock healthy setups into `NO NEW ADDS`.
- **Signal 7/8 Macro De-Duplication (`v4.2`) & Hard Cap Veto (`v4.3`):** Tracks `s7_deducted` so `10Y Real` and `ORCL`/`CRWV` CDS are not penalized twice (preserving deduplicated integer score), while `MECHANICAL FLUSH`, `pm_score <= -10`, `MAX DEFENSIVE`, stale upstream CSVs, and `CAUTIOUS / NO NEW NEOCLOUD ADDS` still enforce `cap_veto` (`INV-PM-3`).

---

## 4. Five Canonical `PM Sizing Directive` Bands (+ Fail-Closed Data Gate)

Given `score` (clamped to `[-12, +7]` in `v4.2`/`v4.3`, expanded from `[-12, +5]`) and active hard caps:

| Priority / Score Band | Canonical `PM Sizing Directive` | Web Pill Class |
| :--- | :--- | :---: |
| `data_unavailable` (no active signals) | `NO NEW ADDS / DATA UNAVAILABLE` *(fail-closed, `INV-PM-2`)* | `pill-neg` |
| `score <= -7` **OR** `cap_veto` | `NO NEW ADDS / MACRO & EVENT VETO` | `pill-neg` |
| `-6 <= score <= -4` (or `QUARTER WEIGHT` cap from systemic AI credit contagion) | `QUARTER WEIGHT / DEFENSIVE (0.25x)` | `pill-neg` |
| `-3 <= score <= -1` (or `HALF WEIGHT` cap from Extreme Vol / Binary Earnings / GPU impairment) | `HALF WEIGHT / TACTICAL ONLY (0.5x)` | `pill-neu` |
| `0 <= score <= +2` (no hard cap) | `STANDARD WEIGHT (0.75x–1.0x)` | `pill-pos` |
| `score >= +3` (no hard cap) | `FULL WEIGHT / CORE ADD (1.0x)` | `pill-pos` |

*(Daily `stocks-history.csv` persists `sizing_score` alongside `sizing_directive` so `evaluate_hysteresis` renders `> **Hysteresis / Confirmation:** ...` below `> **Trade Expression:**`.)*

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
| **INV-SC-3** | **Thin-Tape, Trigger-Cliff & Neocloud Credit Wiring:** `cliff_breach` and `CRWV 5Y CDS >= 1000 bp` on `NBIS` enter `Desk Alerts` and deduct points; `Rel Vol < 0.65x` enters `execution_flags` & `Desk Alerts` with `0` pt deduction (`v4.2`). | `test_wave3_pm_sizing_scorecard_directives_and_vetoes` |
| **INV-SC-4** | **`MECHANICAL FLUSH` & Deep Negative Score Veto:** `regime="MECHANICAL FLUSH"` caps sizing at `QUARTER WEIGHT / DEFENSIVE (0.25x)` or lower; combined vetoes (`score <= -7`) return `NO NEW ADDS / MACRO & EVENT VETO`. | `test_wave3_pm_sizing_scorecard_directives_and_vetoes` |
| **INV-SC-5** | **All-Missing / Clean Uptrend Boundaries:** All-empty inputs return `UNCLASSIFIED TREND` + `STANDARD WEIGHT (0.75x–1.0x)` (`score=0`); clean uptrend + constructive vol + `ASYMMETRIC LONG` returns `FULL WEIGHT / CORE ADD (1.0x)`. | `test_wave3_pm_sizing_scorecard_directives_and_vetoes` |
| **INV-SC-6** | **Extreme-Vol VRP Chaos Guard (`v4`):** `VRP <= -5.0%` awards `+1` when `iv30 < 85%` (or `None`), and awards `0` when `iv30 >= 85%` (preventing false bull credit during `90–120% IV` blowups). | `test_v4_scorecard_vol_guard_offtaker_cds_and_xbrl_runway` |
| **INV-SC-7** | **AI Offtaker Credit & XBRL Cash Quality (`v4`):** `dc_offtaker` (`BE`/`EROC`) deducts `-1` at `ORCL CDS >= 250 bp` and `-2` at `>= 400 bp`; non-lagged XBRL `<6Q` runway deducts `-1` (`fpi_annual_lag=True` suppressed); `OCF/NI < 60%` (`NI >= $10M`) and `|idio_z_1d| >= 2.2σ` emit clean info alerts. | `test_v4_scorecard_vol_guard_offtaker_cds_and_xbrl_runway` |
| **INV-SC-8** | **Low-Frequency Alignment (`v4.2`):** Signal 5 incorporates `90d` sustained discretionary selling, multi-buyer `90d` buying, XBRL YoY share dilution/inflection (suppressed when `fpi_annual_lag=True`), and `1M`/`3M` consensus revisions; Signal 6 decouples `thin_tape` (`0` pts); Signal 8 suppresses the extra `pm_score <= -8` deduction when `s7_deducted > 0`; score clamps to `[-12, +7]`. | `test_v42_xbrl_trajectories_revisions_own_valuation_90d_insider_and_dedup` |
