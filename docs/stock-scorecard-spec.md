# Stock Monitor (`v3`) — Setup Classification & PM Sizing Scorecard Spec

**Document Version:** `3.0`  
**Effective Date:** `2026-12-28`  
**Status:** Normative logic specification for [`evaluate_stock_scorecard`](../scripts/monitor_stock.py) and [`synthesize_stock_scorecard`](../scripts/monitor_stock.py)  
**Verified By:** [`tests/test_monitor_stock_institutional.py`](../tests/test_monitor_stock_institutional.py) (`test_wave3_pm_sizing_scorecard_directives_and_vetoes`)  
**Consumer Contract:** [`web/server.js`](../web/server.js) extracts `setupTrend` via `/\*\*Setup Trend:\s*`([^`]+)`\*\*/` and `sizingDirective` via `/\*\*PM Sizing Directive:\s*`([^`]+)`\*\*/`; [`web/app.js`](../web/app.js) renders compact sizing/trend context on stock cards.

---

## 1. Single Purpose & Non-Goals

This spec governs the **pure, zero-I/O single-stock setup & PM position-sizing synthesis**: taking pre-computed technicals, execution/volatility metrics, earnings event risk, SEC insider/dilution signals, and freshness-guarded cross-monitor macro backdrops, and producing:
1. Canonical **`Setup Trend`** (`5` labels)
2. Bounded **`PM Sizing Score`** (`-12..+5` integer) and **`PM Sizing Directive`** (`5` canonical sizing bands)
3. Prioritized, non-redundant **`Desk Alerts`** banner

It is intentionally separate from:
- **Upstream CSV loading & staleness TTLs** (`docs/stock-cross-monitor-spec.md`).
- **SEC XML/iXBRL parsing** (`docs/stock-sec-filings-spec.md`).
- **Execution/DMA/RV/earnings math** (`docs/stock-execution-vol-options-spec.md`).

> **Parameter Calibration Disclosure:** All numeric cutoffs and point weights below are **Tier C discretionary PM sizing guardrails** (not ML/backtest fitted). Missing (`None`) inputs **MUST** contribute `0` points and **NEVER** satisfy a positive risk or bull trigger.

---

## 2. Canonical `Setup Trend` Classification (5 Labels)

Evaluated from `dist_dma50_pct` / `SMA50` and `dist_dma200_pct` / `SMA200`:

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
| | | `VRP <= -5.0%` (cheap options vs. RV) | `+1` | No | *(constructive vol carry)* |
| | | `VRP >= +15.0%` (rich options vs. RV) | `-1` | No | *(elevated vol premium)* |
| **3** | **Binary Earnings** | `earnings_info["upcoming_binary"] == True` (`0 <= delta <= 14d`) | `-2` | Caps max at `HALF WEIGHT` | `**BINARY EARNINGS IN <d>d — size for gap risk**` |
| **4** | **Short Crowding** | `Short Float >= 30.0%` | `-2` | No | `**EXTREME SHORT CROWDING (<si>% SI)** — high squeeze/gap risk` |
| | | `18.0% <= Short Float < 30.0%` | `-1` | No | `**HEAVY SHORT INTEREST (<si>% SI)** — elevated battleground tape` |
| **5** | **SEC Insider & Dilution** | `cluster_discretionary == True` (`>=2` distinct discretionary sellers or `>=3` sales w/ discretionary in 14d) | `-2` | No | `**CLUSTER INSIDER SELLING (<n> Form 4 sales, <k> discretionary in 14d)**` |
| | | `cluster_10b5_1_only == True` (`>=3` sales, all 10b5-1) | `0` | No | `10b5-1 scheduled insider selling (<n> Form 4s in 14d)` *(info)* |
| | | `material_dilution_forms` non-empty (`S-3`/`F-3`/`424B4`/`424B5`/`S-1`/`F-1` in 30d) | `-2` | Caps max at `HALF WEIGHT` | `**MATERIAL DILUTION / OFFERING (\`<forms>\` in 30d)**` |
| | | `routine_equity_forms` (`S-8` only) | `0` | No | *(informational only — NEVER red-flag penalty)* |
| | | `len(buy_insiders) >= 1` (open-market Form 4 `P` buys in 14d) | `+1` | No | `Insider open-market buying (<k> buyer(s) in 14d)` |
| **6** | **Execution & Liquidity** | `cliff_breach` non-empty (`-2.0% <= dist < 0` on 50D/200D) | `-1` | No | `**TRIGGER CLIFF BREACH (<levels>)**` |
| | | `cliff_support` non-empty (`0 <= dist <= +2.0%` on 50D/200D) | `0` | No | `**SUPPORT CLIFF WATCH (<levels>)**` |
| | | `thin_tape == True` (`Rel Vol < 0.65x`) | `-1` | No | `**THIN TAPE (\`Rel Vol <rv>x\`) — avoid chasing illiquid moves**` |
| **7** | **Rates & Sector Credit** | `rate_sensitivity == "nominal_10y_mortgage"` and `us10y >= 4.75%` | `-2` | No | `**REFI FREEZE HEADWIND (\`10Y UST <val>%\`)**` |
| | | `rate_sensitivity == "real_10y"` and `real10 >= 2.50%` | `-1` | No | `**REAL-RATE HEADWIND (\`10Y Real <val>%\`)**` |
| | | `credit_exposure == "neocloud_crwv"` and `crwv_5y_bp >= 1300` | `-2` | No | `**NEOCLOUD CREDIT ACUTE STRESS (\`CRWV CDS <val> bp\`)**` |
| | | `credit_exposure == "neocloud_crwv"` and `1000 <= crwv_5y_bp < 1300` | `-1` | No | `**NEOCLOUD CREDIT OVERHANG (\`CRWV CDS <val> bp\`)**` |
| **8** | **Macro Positioning Gate** | `regime == "MECHANICAL FLUSH"` | `-2` | Caps max at `QUARTER WEIGHT` | `**MACRO FLOWS: \`MECHANICAL FLUSH\`**` |
| | | `regime in ("FRAGILE / TRIGGER CLIFF", "CROWDED / AIR-POCKET")` | `-1` | No | `**MACRO FLOWS: \`<regime>\`**` |
| | | `regime == "ASYMMETRIC LONG"` | `+1` | No | *(constructive macro tailwind)* |
| | | `pm_score is not None and pm_score <= -8` | `-1` | No | *(appends `PM <score>` to macro alert)* |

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

## 5. Mandatory Logic Audit Invariants & Test Traceability

| ID | Invariant | Enforcing Unit Test (`tests/test_monitor_stock_institutional.py`) |
| :--- | :--- | :--- |
| **INV-SC-1** | **Routine `S-8` Non-Escalation:** An `S-8` filing alone contributes `0` points and does **NOT** trigger `MATERIAL DILUTION / OFFERING`. | `test_wave3_pm_sizing_scorecard_directives_and_vetoes` |
| **INV-SC-2** | **Binary Earnings & Extreme Vol Hard Caps:** Even in a clean `UPTREND`, `upcoming_binary=True` or `30d IV >= 100%` caps `PM Sizing Directive` at `HALF WEIGHT / TACTICAL ONLY (0.5x)` or lower and emits the alert. | `test_wave3_pm_sizing_scorecard_directives_and_vetoes` |
| **INV-SC-3** | **Thin-Tape, Trigger-Cliff & Neocloud Credit Wiring:** `Rel Vol < 0.65x`, `cliff_breach`, and `CRWV 5Y CDS >= 1000 bp` on `NBIS` all enter `Desk Alerts` and deduct points. | `test_wave3_pm_sizing_scorecard_directives_and_vetoes` |
| **INV-SC-4** | **`MECHANICAL FLUSH` & Deep Negative Score Veto:** `regime="MECHANICAL FLUSH"` caps sizing at `QUARTER WEIGHT / DEFENSIVE (0.25x)` or lower; combined vetoes (`score <= -7`) return `NO NEW ADDS / MACRO & EVENT VETO`. | `test_wave3_pm_sizing_scorecard_directives_and_vetoes` |
| **INV-SC-5** | **All-Missing / Clean Uptrend Boundaries:** All-empty inputs return `UNCLASSIFIED TREND` + `STANDARD WEIGHT (0.75x–1.0x)` (`score=0`); clean uptrend + constructive vol + `ASYMMETRIC LONG` returns `FULL WEIGHT / CORE ADD (1.0x)`. | `test_wave3_pm_sizing_scorecard_directives_and_vetoes` |
