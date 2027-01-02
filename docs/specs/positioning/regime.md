# Positioning Regime Classification Spec

**Normative for** `classify_positioning_regime`, `compute_factor_stress`, `classify_term_structure` in [`monitor_positioning.py`](../../../scripts/monitors/monitor_positioning.py). **Tests:** [`test_monitor_positioning.py`](../../../tests/python/monitors/test_monitor_positioning.py) (`test_regime_classification_calendar_and_pm_scorecard`, `test_regime_spec_precedence_parity_and_missing_data`, `test_v4_scorecard_and_regime_audit_fixes`, `test_v2_regime_level_vs_flow_and_rerisking`). **Consumers:** [`web/server.js`](../../../web/server.js) regex `/\*\*Positioning Regime:\s*`([^`]+)`\*\*/`; [`web/app.js`](../../../web/app.js) maps labels to `pill-neg` / `pill-pos` / `pill-neu`.

**Scope:** the headline `Positioning Regime` label and dynamic `Desk Stance` banner only. Book sizing lives in [`scorecard.md`](./scorecard.md), hedge expression in [`vol-options.md`](./vol-options.md) §4, CTA inputs (`weighted_cta`, `has_trigger_cliff`, `has_fresh_breach`) in [`cta-shock.md`](./cta-shock.md).

## 1. Shared Inputs (parity with the scorecard)

| Helper | Rule |
| :--- | :--- |
| `classify_term_structure(vix_ratio)` | None → `Unavailable`; `>= 1.00` → `Backwardation (Stress)`; `>= 0.95` → `Flat / Watch`; else `Contango (Calm)` (matches Signal 1). |
| `compute_factor_stress(smh_sma200, mtum_sma200)` | `smh_sma200 <= -10` or `mtum_sma200 <= -5` (matches Signal 7). |
| CTA score | Callers **must** pass notional-weighted `weighted_cta` (50% SPY / 35% QQQ / 15% IWM), never `composite_cta`. |
| Effective ratio | `eff_vr = max(vix_ratio, vix_live_ratio)` over non-None values. Callers pass `vix_live`/`vix_live_ratio` only when `vix_live_is_newer` (see [`vol-options.md`](./vol-options.md) §2): live spikes escalate, live dips never relax EOD stress. |

**Missing data:** every threshold tests `is not None`; `None` never satisfies a trigger. `vol_ctrl_alloc` None blocks `CROWDED`; `es_pct` None (or COT stale `> 14d`) blocks `CROWDED` and `ASYMMETRIC LONG`; `cta_score` is `0` when equity CTA rows are unavailable.

## 2. Precedence (first match wins)

| # | Regime | Pill | Condition |
| :-: | :--- | :-: | :--- |
| 0 | `DATA UNAVAILABLE` | neu | `vix`, `vix_live`, `eff_vr`, `vol_ctrl_alloc`, `es_pct` all None, `cta_score == 0`, no boolean flags, no flow (fail-closed, `INV-PM-2`). |
| 1 | `MECHANICAL FLUSH` | neg | `eff_vr >= 1.00` · or `vix9d_ratio >= 1.08` and (`eff_vr >= 0.95` or `vix >= 20`) · or `vix >= 25` · or `vix_live >= 25` · or `tsmom_5d_chg <= -30` and `rv_5d > rv_21d` · or `vol_ctrl_flow == "FORCED SELLING"`. Requires active flow, never a static short CTA level. |
| 2 | `FRAGILE / TRIGGER CLIFF` | neg | (`cliff` or `fresh_breach`) and (`factor_stress` or `pinch` or `skew >= 150` or `vvix_elevated`) · or `factor_stress` and (`skew >= 150` or `pinch`) · or `pinch` and (`skew >= 150` or `vvix_elevated`). |
| 3 | `CROWDED / AIR-POCKET` | neg | `>= 3 of 4`: `vix <= 14.5`, `vol_ctrl_alloc >= 90`, `cta_score >= 50`, `es_pct >= 80`; and `eff_vr` None or `<= 0.92`. |
| 4 | `SYSTEMATIC RE-RISKING` | pos | `eff_vr <= 0.95` and ((`vol_ctrl_alloc <= 70` and `vol_ctrl_delta_21d >= 10` and (`cta_score <= 0` or `es_pct <= 35`)) or `flush_exhausted`: `prior_10d_max_vr >= 1.00` and `eff_vr < 0.98`). |
| 5 | `ASYMMETRIC LONG` | pos | `eff_vr <= 0.93`, `cta_score >= 10`, no `fresh_breach`, no `factor_stress`, no `pinch`, `es_pct <= 40` (non-None). |
| 6 | `STOCK-PICKER GRIND` | neu | Default. |

`vvix_elevated` = VVIX `>= 85th` 1Y pct (fallback `>= 110` when `< 120` obs). `pinch` = `analyze_dispersion_correlation(...)["pinch"]`. `SYSTEMATIC RE-RISKING` deliberately avoids veto-regex keywords (`MECHANICAL|FLUSH|DELEVER|…`).

### 2.1 Desk Stance for `FRAGILE / TRIGGER CLIFF`
Joins only drivers that evaluated `True`: cliff → `` `SPY`/`QQQ` sitting at 50D/200D CTA sell cliffs ``; breach → `` active `SPY`/`QQQ` fresh 50D/200D breach/whipsaw zone ``; factor → `` AI-beta/momentum (`SMH`/`MTUM`) factor drawdown ``; pinch → `` extreme `COR1M` dispersion pinch ``; skew → `` elevated tail skew (`SKEW` <val>) ``; VVIX → `` stressed vol-of-vol (`VVIX` <val>) ``. If the re-risking pipeline is also active, append a **Flow tailwind:** note.

## 3. Calibration (Tier C)
Cutoffs live in `PositioningThresholds`, calibrated on a 1Y CBOE/Tauric replay (270 CBOE / 197 aligned equity sessions).

## 4. Invariants

| ID | Invariant | Test |
| :--- | :--- | :--- |
| **INV-REG-1** | `vix_ratio >= 1.00`, `vix_live_ratio >= 1.00`, `vix_live >= 25`, active TSMOM plunge with expanding RV, or `FORCED SELLING` → `MECHANICAL FLUSH`. | `test_regime_spec_precedence_parity_and_missing_data`, `test_v2_regime_level_vs_flow_and_rerisking` |
| **INV-REG-2** | `FRAGILE / TRIGGER CLIFF` outranks `SYSTEMATIC RE-RISKING` and appends `Flow tailwind:` when both hold. | `test_v2_regime_level_vs_flow_and_rerisking` |
| **INV-REG-3** | 3 of 4 crowding gauges → `CROWDED / AIR-POCKET`; 2 of 4 → `STOCK-PICKER GRIND`. | `test_regime_spec_precedence_parity_and_missing_data` |
| **INV-REG-4** | `es_pct = 0.0` satisfies `ASYMMETRIC LONG` when other guards are clean. | `test_regime_spec_precedence_parity_and_missing_data` |
| **INV-REG-5** | Static short CTA in calm contango with a positive 21D Vol-Control pipeline → `SYSTEMATIC RE-RISKING`, never `MECHANICAL FLUSH`. | `test_v2_regime_level_vs_flow_and_rerisking` |
| **INV-REG-6** | `classify_positioning_regime(None, None, 0, None, None)` → `DATA UNAVAILABLE`; term-structure (`0.95/1.00`) and factor-stress (`-10/-5`) cutoffs match Signals 1 and 7. | `test_regime_spec_precedence_parity_and_missing_data` |
