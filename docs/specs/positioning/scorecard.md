# PM Positioning Scorecard Spec (`build_pm_positioning_scorecard`)

**Normative for** `build_pm_positioning_scorecard` in [`monitor_positioning.py`](../../../scripts/monitors/monitor_positioning.py) and Layer 0 [`positioning_diagnostics.py`](../../../scripts/common/core_analysis/positioning_diagnostics.py). **Tests:** [`test_monitor_positioning.py`](../../../tests/python/monitors/test_monitor_positioning.py) (`test_regime_classification_calendar_and_pm_scorecard`, `test_pm_scorecard_spec_bounds_edge_cases_and_monotonicity`, `test_v4_scorecard_and_regime_audit_fixes`, `test_v2_percentile_cor1m_and_vol_cluster_cap`, `test_v2_regime_level_vs_flow_and_rerisking`). **Consumer:** [`web/server.js`](../../../web/server.js) `pmScore` regex `/Scorecard\s+\*\*([+-]?\d+)\*\*/`.

**Purpose:** a pure function of `ctx` (no I/O) that turns 9 vol, flow, positioning and macro signals into a **PM Book Directive**, so calm headline `VIX` cannot mask fragile internals. It cannot see prime-brokerage Gross/Net, single-name crowding or signed 0DTE GEX (see [`data-audit-and-paid-roadmap.md`](./data-audit-and-paid-roadmap.md)).

**Calibration:** all weights, thresholds and band cutoffs are **Tier C** PM guardrails (`PositioningThresholds`, 1Y CBOE/Tauric replay: 270 CBOE / 197 aligned equity sessions).

## 1. Input Rules

- Test every value with `is not None`; never use truthiness. `0.0` is valid (e.g. `es_cot_pct = 0.0` is a maximum washout) and `None` must never satisfy a bullish branch.
- `vr = effective_vix_ratio` if present, else `vix_ratio` (live-VIX guard per [`vol-options.md`](./vol-options.md) §2).
- Signals 4 and 7 prefer 5D-smoothed / 1M-confirmed inputs where listed.

## 2. Signals

Each signal is clamped to `[-2, +2]`. **Vol cluster:** Signals 1 + 3 + 6 are summed and clamped to `[-3, +3]` (`vol_cluster_adj`). **Total range: `SCORECARD_MIN_SCORE = -14` to `SCORECARD_MAX_SCORE = +11`.** Branches are evaluated top-down; first match wins unless noted.

| # | Signal | Range | Rules |
| :-: | :--- | :-: | :--- |
| 1 | **Vol Term Structure** *(cluster)* | `[-2, +2]` | `vr` None → 0 (missing) · `>= 1.02` → -2 · `>= 0.95`, or `vix9d_ratio >= 1.12` & `vr >= 0.90` → -1 · `<= 0.82` & (`vix9d_ratio` None or `<= 0.88`) → +2 · `<= 0.90` → +1 · else 0. |
| 2 | **Dispersion / Correlation Pinch** | `[-2, +1]` | `corr_pinch` or `COR1M >= 45` → -2 · `corr_spike`, or (fallback mode & `COR1M <= 16` or `>= 32`), or `vxn_spread >= 6` → -1 · `cor1m_pct` 20–80 (pct mode, `>= 120` obs) or `COR1M` 18–28% (fallback) → +1 · else 0 (missing if `COR1M` and `vxn_spread` both None). Pinch/spike flags per [`vol-options.md`](./vol-options.md) §4. |
| 3 | **Dealer Vol-of-Vol (SKEW = Cost)** *(cluster)* | `[-2, +1]` | `VVIX` and `SKEW` both None → 0 (missing) · `VVIX >= 125` → -2 · `>= 85th` 1Y pct (fallback `>= 110` if `< 120` obs) → -1 · `<= 40th` pct (fallback `< 92`) → +1. `SKEW` is **not scored**; it only guides hedge wings. |
| 4 | **Options Sentiment Split** | `[-1, +2]` | Uses `equity_pc_5d` / `spx_pc_5d` when present. `eq` None → 0 (missing) · `eq <= 0.48` & `spx >= 0.90` → -1 · `eq >= 0.80` → +2 · `spx >= 1.35` → 0 (hedged book, not panic) · `0.55 <= eq <= 0.72` → +1 · else 0. |
| 5 | **CTA Trend & Convexity** | `[-2, +2]` | `primary` = weighted TSMOM, else DMA `weighted_cta`; `upside_asym = shock_up20_delta >= abs(shock_down15_delta) + 10`; `brk = has_cliff or has_fresh_breach`. `primary` None → 0 (missing) · `primary <= -40`, or `brk` & `shock_down15_delta <= -20` & not `upside_asym` → -2 · `brk` & `upside_asym` → -1 if `primary < -20` else 0 · `primary < 0` & `upside_asym` → +1 · `brk` or `primary <= -15` → -1 · `15 <= primary <= 65` → +2 if `upside_asym` else +1 · else 0. |
| 6 | **Vol-Control Marginal Flow** *(cluster)* | `[-2, +2]` | No flow → 0 (missing) · `FORCED SELLING` → -2 · `MECHANICAL BUYING` → +2 if (`delta_5d >= 4` or `delta_21d >= 20`) & (`alloc` None or `< 125%`), else +1 · `delta_21d >= 10` & flow ≠ `MILD TRIMMING` → +1 (unconfirmed pipeline cap) · `MILD TRIMMING` → -1 · else 0. |
| 7 | **Factor, Breadth & Pod Tape** | `[-2, +2]` | `SMH <= -10%` or `MTUM <= -5%` vs 200D → -2 if `sphb_splv_1w < -1.5` else -1 · `sphb_splv_1m <= -5`, or `1w <= -4.5` & (`1m` None or `< 0`) → -1 · `SMH > 0` & `MTUM > 0` & `rsp_spy_1m >= -0.5` (all non-None) → +2 · else 0 (missing if `SMH` and `MTUM` both None). |
| 8 | **CFTC Fast-Money & Carry COT** | `[-2, +1]` | `cot_stale` or `ES`, `RTY`, `VIX` pcts all None → 0 (missing). Else additive: `vix_cot_pct <= 20` → -1; `rty_trap` (`rty >= 90`, or `>= 85` & `iwm_sma200` None or `< 0`) or `jpy_squeeze` (`jpy_cot_pct <= 15` & `fxy_1w >= 1.5`) → -1, **elif** `es_cot_pct <= 25` → +1. |
| 9 | **Liquidity, Real-Rate & Credit Veto** | `[-2, 0]` | Additive. **Rates** -1: `real_10y >= 2.50`, or `MOVE` elevated (with `move_pct_60d`: pct `>= 85` & `MOVE >= 95`; else `MOVE >= 105`), or (`MOVE` None & `VXTLT` elevated: pct `>= 85` if `>= 120` obs, else `>= 15.5`), or `rp_stress`. **Credit** -1: `ORCL >= 250`, `CRWV >= 800`, or `CCC OAS >= 1000` bp. |

**Execution flags** (timing notes, 0 points): `vix9d_ratio >= 1.08` (event-vol kink); `sphb_splv_1w <= -3.5` when Signal 7 `>= 0`; `spy_rel_vol < 0.65` (thin tape, limit orders only).

## 3. Circuit Breaker & Directive

- **`forced_unwind`** = `vr >= 1.0` or `vol_ctrl_flow == "FORCED SELLING"`. `forced_unwind_reasons` tags `Live VIX/VIX3M` when a newer live spike drove `vr` above EOD, else `VIX/VIX3M`.
- **`data_unavailable`** = not `forced_unwind` and (`active_signals < 4` or Signals 1, 5 and 6 all missing).

| Order | Condition | PM Book Directive (`call`) |
| :-: | :--- | :--- |
| 1 | `forced_unwind` or `total <= -10` | `MAX DEFENSIVE / DE-GROSS — FORCED LIQUIDATION GUARD` |
| 2 | `data_unavailable` | `HOLD / VERIFY POSITIONING FEEDS` (fail-closed, `INV-PM-2`) |
| 3 | `total >= +5` | `EXPAND GROSS & NET (+15-25% BETA) — PRESS BREAKOUTS` |
| 4 | `+2..+4` | `CONSTRUCTIVE — HOLD CORE GROSS, ADD ON 20D PULLBACKS` |
| 5 | `-2..+1` | `NEUTRAL / SELECTIVE — CAP GROSS, TIGHT NET, OWN INDEX HEDGES` |
| 6 | `-9..-3` | `DEFENSIVE / HEDGED — TRIM HIGH-BETA GROSS, TIGHT NET, OWN CHEAP INDEX PUTS` |

**Hysteresis:** reports add `> **Hysteresis / Confirmation:** …` via `hysteresis.evaluate_hysteresis` (band cutoffs `5 / 2 / -2 / -9`, 2-session confirmation, 1-pt deadband) over prior `positioning-history.csv` rows dated before `session_date` (max of `vix_date`, newer `vix_live_date`, `spy_ohlcv["as_of"]`, capped at `us_market_date(now_utc)`).

**Returns:** `{rows, total, vol_cluster_raw, vol_cluster_capped, vol_cluster_adj, min_score, max_score, max (alias), forced_unwind, forced_unwind_reasons, active_signals, data_unavailable, missing_signals, execution_flags, call}`.

## 4. Pillars & Healing Checklist ([`positioning_diagnostics.py`](../../../scripts/common/core_analysis/positioning_diagnostics.py))

- **`decompose_scorecard_pillars`** partitions the 9 rows (no competing index): Vol & Carry `#1+#3` `[-4, +3]`; Dispersion & Options `#2+#4` `[-3, +3]`; Systematic Flows `#5+#6` `[-4, +4]`; Factor & Futures `#7+#8` `[-4, +3]`; Macro & Credit Veto `#9` `[-2, 0]`. Identity: `Σ pillars + vol_cluster_adj == total`. Persisted as `pillar_*` CSV columns; 5D deltas use the row 5–10 calendar days back (closest to 7d).
- **`build_healing_checklist`** (shown under `MECHANICAL FLUSH`, `FRAGILE / TRIGGER CLIFF`, `CROWDED / AIR-POCKET`, `SYSTEMATIC RE-RISKING`, `total < 2` or `forced_unwind`): `PASS` / `WARN` / `FAIL` / `UNAVAIL` for (1) vol term structure, (2) vol-of-vol, (3) Vol-Control roll-off / post-crush healing, (4) CTA trend & cliffs, (5) factor & pod tape, (6) buyback window (from `compute_mechanical_calendar`), (7) macro & credit veto (Signal 9 + `OVX`).

## 5. Invariants

| ID | Invariant | Test |
| :--- | :--- | :--- |
| **INV-SC-1** | Extreme fixtures hit `+11` / `-14`; boundary totals `+5, +4, +2, +1, -2, -3, -9, -10` map to the expected bands. | `test_pm_scorecard_spec_bounds_edge_cases_and_monotonicity`, `test_v2_percentile_cor1m_and_vol_cluster_cap` |
| **INV-SC-2** | `{}` does not raise: `total == 0`, `data_unavailable == True`, directive `HOLD / VERIFY POSITIONING FEEDS`; `es_cot_pct = 0.0` awards +1; missing `rsp_spy_1m` blocks Signal 7 +2. | `test_pm_scorecard_spec_bounds_edge_cases_and_monotonicity` |
| **INV-SC-3** | Stale EOD `vix_ratio 0.792` with newer `effective_vix_ratio 0.916` cuts Signal 1 from +2 to 0; `1.03` trips `forced_unwind` citing `Live VIX/VIX3M`. | `test_v4_scorecard_and_regime_audit_fixes` |
| **INV-SC-4** | Moving from `has_cliff` (`+0.36%`) to `has_fresh_breach` (`-0.25%`) never improves Signal 5. | `test_v4_scorecard_and_regime_audit_fixes` |
| **INV-SC-5** | `spx_pc >= 1.35` with `equity_pc 0.60` → 0; COR1M pct gating at `>= 120` obs (fallback `14/32`); `VVIX 130` → -2; `SKEW 155` alone → no deduction; `alloc >= 125%` caps Signal 6 at +1; `NEUTRAL` 5D flow caps the 21D pipeline at +1. | `test_v4_scorecard_and_regime_audit_fixes`, `test_v2_regime_level_vs_flow_and_rerisking`, `test_v2_percentile_cor1m_and_vol_cluster_cap` |
| **INV-SC-6** | `cot_stale` → 0 and missing; `jpy_cot_pct 10` + `fxy_1w +2.0` → -1; `rty_cot_pct 87` with `iwm_sma200 +3` → no penalty, with `-2` or `rty 91` → penalty. | `test_v4_scorecard_and_regime_audit_fixes` |
| **INV-SC-7** | `MOVE` None & `VXTLT 16.0` → Signal 9 -1; `MOVE 80` overrides `VXTLT 16.5`; `rp_stress` → -1. | `test_v4_scorecard_and_regime_audit_fixes` |
| **INV-SC-8** | Worsening `vix_ratio`, `skew`, `vvix`, `smh_sma200`, `real_10y`, `move_spot`, `orcl_cds`, `crwv_cds` or `ccc_oas_bp` never raises `total`. | `test_pm_scorecard_spec_bounds_edge_cases_and_monotonicity` |
