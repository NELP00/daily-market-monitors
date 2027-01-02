# Stock Monitor — Setup Classification & PM Sizing Scorecard

Normative for `evaluate_stock_scorecard` and `synthesize_stock_scorecard` in [`monitor_stock.py`](../../../scripts/monitors/monitor_stock.py). Tests: [`test_monitor_stock_institutional.py`](../../../tests/python/monitors/test_monitor_stock_institutional.py) (`test_wave3_pm_sizing_scorecard_directives_and_vetoes`, `test_v4_scorecard_vol_guard_offtaker_cds_and_xbrl_runway`, `test_v42_xbrl_trajectories_revisions_own_valuation_90d_insider_and_dedup`, `test_p0_p1_vetoes_caps_greeks_hysteresis_and_history_score`, `test_audit_fixes_8k_item_204_rkt_cap_half_and_credit_scope`). Consumer: [`web/server.js`](../../../web/server.js) (`setupTrend`, `sizingDirective`) and [`web/app.js`](../../../web/app.js).

**Scope:** Pure, zero-I/O synthesis of `Setup Trend` (5 labels), bounded `PM Sizing Score` (`-12..+7`), `PM Sizing Directive` (5 bands + fail-closed `DATA UNAVAILABLE`), and prioritized `Desk Alerts` (`risk_flags` before `info_notes`). All cutoffs/weights are **Tier C discretionary PM guardrails** (not backtested); missing (`None`) or stale (`stale=True` / `fpi_annual_lag=True`) inputs contribute `0` pts and never trigger bullish branches.

## 1. Canonical `Setup Trend` (5 Labels)

Evaluated from `dist_dma50_pct` (fallback `SMA50`) and `dist_dma200_pct` (fallback `SMA200`):

| Condition | Canonical `Setup Trend` |
| :--- | :--- |
| `sma50 > 0` and `sma200 > 0` | `UPTREND (>50D & >200D)` |
| `sma50 < 0` and `sma200 < 0` | `DOWNTREND (<50D & <200D)` |
| `sma50 > 0` and `sma200 < 0` | `COUNTER-TREND BOUNCE (>50D, <200D)` |
| `sma50 <= 0` and `sma200 >= 0` (non-null) | `PULLBACK IN UPTREND (<50D, >200D)` |
| Either `None` | `UNCLASSIFIED TREND` |

## 2. Eight-Signal PM Sizing Truth Table (`evaluate_stock_scorecard`)

| # | Domain | Condition | Pts | Hard Cap / Veto | Alert / Note |
| :-: | :--- | :--- | :-: | :--- | :--- |
| **1** | **Trend** | `UPTREND` / `PULLBACK` / `BOUNCE` / `DOWNTREND` / `UNCLASSIFIED` | `+2 / +1 / -1 / -2 / 0` | — | *(in `Setup Trend`)* |
| **2** | **Vol & VRP** | `30d IV >= 100%` | `-2` | `cap_half` (`HALF WEIGHT`) | `EXTREME VOL` |
| | | `VRP <= -5.0%` AND (`iv30 is None` or `< 85%`) AND `not iv_stale` | `+1` | — | *(suppressed during `>= 85%` IV chaos or stale IV)* |
| | | `VRP >= +15.0%` | `-1` | — | *(rich vol premium)* |
| **3** | **Earnings** | `upcoming_binary == True` (`0 <= delta <= 14d`) | `-2` | `cap_half` (`HALF WEIGHT`) | `BINARY EARNINGS TODAY / IN <d>d` |
| **4** | **Short Crowding** | `Short Float >= 30.0%` / `18.0%–30.0%` | `-2 / -1` | — | `EXTREME SHORT CROWDING` / `HEAVY SHORT INTEREST` |
| **5** | **SEC, XBRL & Revisions** | `debt_default_8k_30d` (`8-K`/`8-K/A` `Item 2.04` in 30d) | `-3` | **`cap_veto` (`NO NEW ADDS`)** | `DEBT ACCELERATION / DEFAULT TRIGGER` |
| | | `cluster_discretionary` (14d) / elif `sustained_discretionary_selling_90d` | `-2 / -1` | — | `CLUSTER INSIDER SELLING` / `SUSTAINED 90D INSIDER SELLING` |
| | | `cluster_10b5_1_only` (14d) / `routine_equity_forms` (`S-8`) | `0` | — | `10b5-1` info note / `S-8` never penalized |
| | | `material_dilution_forms` (`S-3`/`F-3`/`424B4`/`424B5`/`S-1`/`F-1` in 30d) | `-2` | **`cap_veto` (`NO NEW ADDS`)** | `MATERIAL DILUTION / OFFERING` |
| | | `len(buy_insiders) >= 1` (14d) OR `len(buy_insiders_90d) >= 2` (90d) | `+1` | — | `Insider open-market buying` *(info)* |
| | | Non-lagged XBRL (`not fpi_annual_lag`): `cash_runway_q < 6.0` | `-2` | **`cap_veto` (`NO NEW ADDS`)** | `SHORT CASH RUNWAY` |
| | | Non-lagged XBRL: `shares_yoy_pct >= 12.0%` | `-1` | — | `HEAVY SHARE DILUTION` |
| | | Non-lagged XBRL: `rpo_yoy >= 25%` OR (`gm_yoy >= 200 bp` & `rev_yoy >= 15%`) | `+1` | — | `XBRL fundamental inflection` *(info)* |
| | | Non-lagged XBRL: `cash_conversion_pct < 60%` & `ni >= $10M` | `0` | — | `Working-capital drag` *(info)* |
| | | `1M` (fallback `3M`) revisions: `tgt <= -8%` or `fwd_eps <= -5%` / `tgt >= +5%` or `fwd_eps >= +3%` | `-1 / +1` | — | `NEGATIVE <H> REVISIONS` / `Positive <H> revisions` |
| **6** | **Execution & Shock** | `cliff_breach` (`-2% <= dist < 0` on 50D/200D) / `cliff_support` (`0..+2%`) | `-1 / 0` | — | `TRIGGER CLIFF BREACH` / `SUPPORT CLIFF WATCH` |
| | | `tape_regime` ∈ `{thin_tape, light_session_megacap, light_tape}` | `0` | — | `THIN TAPE` / `LIGHT SESSION VOLUME` / `LIGHT TAPE` *(`execution_flags`)* |
| | | `|idio_z_1d| >= 2.2` | `0` | — | `IDIOSYNCRATIC SHOCK` *(`execution_flags`)* |
| **7** | **Rates, Credit & GPU** | Any upstream macro CSV stale (`> 7d`) | `0` | **`cap_veto` (`NO NEW ADDS`)** | `STALE UPSTREAM CSV (>7d)` |
| | | `nominal_10y_mortgage` (`RKT`): `us10y >= 4.75%` OR `real10 >= 2.50%` OR `REAL-RATE SHOCK`/`INFLATION UNANCHORING` | `-2` | `cap_half` (`HALF WEIGHT`) | `REFI FREEZE HEADWIND` |
| | | `real_10y`: `real10 >= 2.50%` | `-1` | — | `REAL-RATE HEADWIND` |
| | | `neocloud_crwv` (`NBIS`): `CRWV CDS >= 1,300` / `1,000–1,300 bp` | `-2 / -1` | — | `NEOCLOUD CREDIT ACUTE STRESS` / `OVERHANG` |
| | | `neocloud_crwv` (`NBIS`): `CAUTIOUS / NO NEW NEOCLOUD ADDS` | `0` | **`cap_veto` (`NO NEW ADDS`)** | `CREDIT DIRECTIVE: CAUTIOUS / NO NEW NEOCLOUD ADDS` |
| | | `dc_offtaker` (`BE`/`EROC`): `ORCL CDS >= 400` / `250–400 bp` | `-2 / -1` | — | `OFFTAKER CREDIT ACUTE STRESS` / `OVERHANG` |
| | | `credit_exposure != "none"`: `hyp5 >= 85 bp`, `SYSTEMIC HYPERSCALER CONTAGION`, `HYPERSCALER CONTAGION`, or `DEFENSIVE / CUT` | `max(cred_ded, 2)` | `cap_quarter` (`QUARTER WEIGHT`) | `SYSTEMIC AI CREDIT CONTAGION` |
| | | `ai_neocloud` (`NBIS`): `gpu["collateral_impairment"]` (`<= -8%` drift or `<= -30%` List→Settle) | `-1` | `cap_half` (`HALF WEIGHT`) | `GPU COLLATERAL IMPAIRMENT` |
| **8** | **Macro Positioning** | `regime == "MECHANICAL FLUSH"` | `-2` | **`cap_veto` (`NO NEW ADDS`)** | `MACRO FLOWS: MECHANICAL FLUSH` |
| | | `regime in ("FRAGILE / TRIGGER CLIFF", "CROWDED / AIR-POCKET")` | `-1` | `cap_veto` if `is_max_def` | `MACRO FLOWS: <regime>` |
| | | `is_max_def` (`pm_score <= -10` or `"MAX DEFENSIVE"` in `pm_call`) | `0` *(extra)* | **`cap_veto` (`NO NEW ADDS`)** | `MACRO FLOWS: ... MAX DEFENSIVE` |
| | | `regime in ("ASYMMETRIC LONG", "SYSTEMATIC RE-RISKING")` | `+1` | — | *(macro tailwind)* |
| | | `pm_score <= -8` **only** when `s7_deducted == 0` and `regime != "MECHANICAL FLUSH"` | `-1` | — | *(deduplicates Signal 7 rates/CDS vs. `pm_score`)* |

## 3. Canonical `PM Sizing Directive` Bands (+ Fail-Closed Gate)

`score` clamps to `[-12, +7]`. Evaluated strictly top-down (`data_unavailable = not has_any_signal`):

| Priority / Condition | Canonical `PM Sizing Directive` | Web Pill |
| :--- | :--- | :---: |
| `data_unavailable` | `NO NEW ADDS / DATA UNAVAILABLE` *(fail-closed, `INV-PM-2`)* | `pill-neg` |
| `score <= -7` OR `cap_veto` | `NO NEW ADDS / MACRO & EVENT VETO` | `pill-neg` |
| `score <= -4` OR `cap_quarter` | `QUARTER WEIGHT / DEFENSIVE (0.25x)` | `pill-neg` |
| `score <= -1` OR `cap_half` | `HALF WEIGHT / TACTICAL ONLY (0.5x)` | `pill-neu` |
| `score >= +3` | `FULL WEIGHT / CORE ADD (1.0x)` | `pill-pos` |
| `0 <= score <= +2` | `STANDARD WEIGHT (0.75x–1.0x)` | `pill-pos` |

`stocks-history.csv` persists `sizing_score` alongside `sizing_directive` so `evaluate_hysteresis` emits `> **Hysteresis / Confirmation:**` below `> **Trade Expression:**`. `synthesize_stock_scorecard` remains a backward-compatible `(setup_trend, desk_alerts)` wrapper.

## 4. Invariants & Test Traceability (`test_monitor_stock_institutional.py`)

| ID | Invariant | Enforcing Test |
| :--- | :--- | :--- |
| **INV-SC-1** | Routine `S-8` contributes `0` pts and never triggers `MATERIAL DILUTION / OFFERING`. | `test_wave3_pm_sizing_scorecard_directives_and_vetoes` |
| **INV-SC-2** | `upcoming_binary` or `30d IV >= 100%` caps directive at `<= HALF WEIGHT` even in clean `UPTREND`. | `test_wave3_pm_sizing_scorecard_directives_and_vetoes` |
| **INV-SC-3** | `cliff_breach` and `CRWV CDS >= 1000 bp` deduct points; `thin_tape` enters `execution_flags` & `Desk Alerts` at `0` pts. | `test_wave3_pm_sizing_scorecard_directives_and_vetoes` |
| **INV-SC-4** | `MECHANICAL FLUSH`, `pm_score <= -10`, `MAX DEFENSIVE`, `8-K Item 2.04`, material dilution, stale CSV, or `score <= -7` enforce `NO NEW ADDS / MACRO & EVENT VETO` (`cap_veto`); `RKT` refi freeze enforces `cap_half`. | `test_wave3_pm_sizing_scorecard_directives_and_vetoes`, `test_p0_p1_vetoes_caps_greeks_hysteresis_and_history_score`, `test_audit_fixes_8k_item_204_rkt_cap_half_and_credit_scope` |
| **INV-SC-5** | All-empty inputs set `data_unavailable=True` → `UNCLASSIFIED TREND` + `NO NEW ADDS / DATA UNAVAILABLE` (`INV-PM-2`); clean uptrend + constructive vol + `ASYMMETRIC LONG`/`SYSTEMATIC RE-RISKING` returns `FULL WEIGHT / CORE ADD (1.0x)`. | `test_wave3_pm_sizing_scorecard_directives_and_vetoes`, `test_p0_p1_vetoes_caps_greeks_hysteresis_and_history_score` |
| **INV-SC-6** | `VRP <= -5.0%` awards `+1` only when `iv30 < 85%` (or `None`) and `not iv_stale`. | `test_v4_scorecard_vol_guard_offtaker_cds_and_xbrl_runway`, `test_p0_p1_vetoes_caps_greeks_hysteresis_and_history_score` |
| **INV-SC-7** | `dc_offtaker` (`ORCL >= 250/400 bp`) deducts `-1/-2`; non-lagged XBRL `< 6Q` runway deducts `-2` + `cap_veto` (`fpi_annual_lag=True` suppressed); `OCF/NI < 60%` (`ni >= $10M`) and `|idio_z_1d| >= 2.2σ` emit info alerts. | `test_v4_scorecard_vol_guard_offtaker_cds_and_xbrl_runway`, `test_p0_p1_vetoes_caps_greeks_hysteresis_and_history_score` |
| **INV-SC-8** | Signal 5 adds 90d selling/buying, XBRL YoY dilution/inflection, and `1M/3M` revisions; Signal 6 decouples `thin_tape` (`0` pts); Signal 8 suppresses `-1` on `pm_score <= -8` when `s7_deducted > 0`; score clamps `[-12, +7]`. | `test_v42_xbrl_trajectories_revisions_own_valuation_90d_insider_and_dedup` |
