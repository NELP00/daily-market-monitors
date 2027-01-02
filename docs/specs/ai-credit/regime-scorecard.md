# AI Credit Stress Monitor — Regime, Scorecard, Transmission Matrix & Web Contract

Normative for `classify_regime` and `evaluate_credit_scorecard` in [`monitor_ai_credit.py`](../../../scripts/monitors/monitor_ai_credit.py). Tests: [`test_monitor_ai_credit.py`](../../../tests/python/monitors/test_monitor_ai_credit.py) (`test_classify_regime_trend_and_contagion`, `test_wave3_regime_safety_scorecard_directives_and_web_contract`, `test_v4_tauric_oas_history_attribution_jan1_drawdown_gpu_fallback_and_scorecard`, `test_p0_p1_fail_closed_b300_lts_and_transmission_stage`, `test_p2_hysteresis_banner_and_fast_derisk`). Consumers: [`web/server.js`](../../../web/server.js), [`web/app.js`](../../../web/app.js), [`pm-decision-framework.md`](../pm-decision-framework.md).

## 1. Fail-Closed Regime Classification (`INV-AC-REGIME-1`)

- Both `orcl_bp is None` and `crwv_bp is None` (without acute cash-bond stress) → `DATA UNAVAILABLE` (never `NORMALIZING`).
- Either `orcl_bp is None` or `crwv_bp is None` (without acute stress) → `PARTIAL DATA / VERIFY CDS`.
- Uses Winsorized `orcl_5s10s`; conflicting `ELEVATED` 1W moves tie-break by normalized stress velocity (`orcl_1w / 10.0 + crwv_1w / 50.0 >= 0`).

## 2. Eight-Signal AI Credit Stress Scorecard (`INV-AC-SCORE-1`)

Pure, zero-I/O `evaluate_credit_scorecard(...)` clamps `score` to **`[-10, +5]`** (`max_signals = 8`):

| # | Pillar | Range | Rules |
| :-: | :--- | :-: | :--- |
| 1 | **Core 5Y CDS Regime** | `-3..+2` | `ORCL >= 400`, `CRWV >= 1300`, or `ACUTE STRESS`/`HYPERSCALER CONTAGION` → `-3`; `ELEVATED (WIDENING)` → `-2`; `ELEVATED` → `-1`; `ELEVATED (TIGHTENING)` / `PARTIAL DATA` → `0`; `NORMALIZING` → `+2`. |
| 2 | **Hyperscaler IG Contagion** | `-2..+1` | `>= 85 bp` → `-2`; `>= 70 bp` → `-1`; `< 60 bp` → `+1`; else `0`. |
| 3 | **Idiosyncratic AI Premium** | `-1..+1` | `ORCL − Ford >= 175` or fresh `ORCL − BBB >= 200` → `-1`; `ORCL − Ford <= 80` → `+1` (ignores stale Tauric OAS). |
| 4 | **Curve & 12M Refi Wall** | `-2..+1` | `inv_5s10s` or `inv_front` → `-2`; `crwv_12m_wall_squeeze` (`cash / debt_due_12m < 1.0x`) OR `crwv_conv_px < 65` → `-1`; steep curves without wall squeeze → `+1` (`65–85` low-coupon convert noted without false `-1`). |
| 5 | **CDS–Bond Excess Basis** | `-1..0` | `crwv_excess_basis >= 100` or `orcl_excess_basis >= 50` → `-1`; else `0`. |
| 6 | **SPV & Equity Divergence** | `-2..0` | SPV stress (`-1`) if `owl_ytd <= -20%`, `owl_dd_52w <= -25%`, `bizd_stressed` (200D/YTD/`52W DD <= -15%`), `obdc_5y_bp >= 210`, or `obdc_arcc_spread >= 50`; `CRWV` equity squeeze divergence (`-1`). |
| 7 | **Macro Rates & GPU Collateral** | `-2..+1` | Fresh `real_rate_squeeze` → `-1`; fresh `collateral_impairment` (`B300`/`B200`/`H100` drift `<= -8%` OR `List→Settle <= -30%`, checked even when `< 5d` settle drift exists) → `-1`; `+1` only when fresh, `has_drift=True`, no `soft_gpu_drift` (`<= -5%`), no `List→Settle` impairment, `us10y < 4.50%`, and `real_10y < 2.25%`. |
| 8 | **SEC Debt / Distress Radar** | `-1..0` | `-1` on `Item 2.04` default, `424B2`/`424B5` debt takedowns, or `ORCL` IG `Item 2.03`; `0` (`Runway/financing watch`) on non-default `CRWV` `Item 1.01`/`2.03` extensions (`None` if `ok_count == 0`). |

- **Canonical `PM Directives`:** `HOLD / VERIFY CREDIT FEEDS` (`DATA UNAVAILABLE`, `PARTIAL DATA / VERIFY CDS`, or `active < 2`); `DEFENSIVE / CUT LEVERAGED AI BETA` (`score <= -6` or `HYPERSCALER CONTAGION`/`ACUTE STRESS`); `CAUTIOUS / NO NEW NEOCLOUD ADDS` (`-5..-3`); `SELECTIVE / HEDGE SPV & DURATION` (`-2..0`); `CONSTRUCTIVE / QUALITY AI INFRA ONLY` (`+1..+2`); `RISK-ON / FUNDING NORMALIZING` (`>= +3`).
- **3-Tier `transmission_stage` (col 47 in `ai-credit-history.csv`):** `SYSTEMIC HYPERSCALER CONTAGION` (`regime == "HYPERSCALER CONTAGION"` or `hyp_5y_bp >= 85`) → `INFRASTRUCTURE CONTAGION WATCH` (`power_ipp_avg_bp >= 175` or `dc_reit_avg_bp >= 165`) → `CONTAINED TO NEOCLOUD / SPV` (default).
- **Asymmetric Hysteresis (`evaluate_hysteresis`):** Tracks `desk_directive` rank and `credit_stress_score` (`band_cut = {4: 3.0, 3: 1.0, 2: -2.0, 1: -5.0}`, `fast_derisk` on `ACUTE STRESS`/`HYPERSCALER CONTAGION`/`DATA UNAVAILABLE`/`PARTIAL DATA / VERIFY CDS` or `SYSTEMIC HYPERSCALER CONTAGION`), emitting `> **Hysteresis / Confirmation:**` below `> **Transmission Stage:**`.

## 3. Dashboard Summary Contract (`INV-AC-WEB-1`)

Preserve all 9 keys extracted by [`web/server.js`](../../../web/server.js) (`regime`, `orclCds`, `orclWow`, `crwvCds`, `crwvWow`, `creditScore`, `deskDirective`, `orclFordPrem`, `crwvBondPx`; exact regexes in [`cross-monitor.md`](./cross-monitor.md)).
