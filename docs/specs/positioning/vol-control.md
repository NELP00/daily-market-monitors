# Vol-Control Allocation, Exact 21D Roll-Off & Risk-Parity Spec

**Normative for** `compute_ohlcv_analytics`, `compute_risk_parity_metrics`, `compute_vol_control_allocation`, `compute_vol_control_details`, `compute_vol_control_flow` in [`monitor_positioning.py`](../../../scripts/monitors/monitor_positioning.py) (EWMA helper in [`ohlcv.py`](../../../scripts/common/core_analysis/ohlcv.py)). **Tests:** [`test_monitor_positioning.py`](../../../tests/python/monitors/test_monitor_positioning.py) (`test_vol_control_flow_details_and_shock_matrix`, `test_vol_control_spec_variance_projection_fallbacks_and_monotonicity`, `test_v4_ohlcv_c2c_rolloff_trapped_shocks_and_risk_parity`).

**Scope:** 10%-target Vol-Control exposure, exact close-to-close (C2C) 21D roll-off, and `SPY/TLT` Risk-Parity stress. Uses Tauric 260D `split_dividend_adjusted` OHLCV when `TAURIC_API_KEY` is set (avoids Parkinson understatement on gap tapes), else Finviz Parkinson RV. Consumers: [`scorecard.md`](./scorecard.md) (`vol_ctrl_flow` → Signal 6 & `forced_unwind`; `delta_5d_pp`, `vol_ctrl_alloc`; `rp_stress` → Signal 9) and [`regime.md`](./regime.md) (`CROWDED`, `MECHANICAL FLUSH`, `SYSTEMATIC RE-RISKING`).

## 1. C2C Realized Vol & Roll-Off (`compute_ohlcv_analytics`)

- **Bars:** sort by `date[:10]`, dedupe (first valid), drop non-positive closes; `< 2` bars → `{}`. Adjusted prices keep `r_t = ln(C_t/C_{t-1})` and gaps `ln(O_t/C_{t-1})` free of split/dividend noise.
- **RMS RV** (zero-mean, `N ∈ {5, 10, 21, 63}`, None if too short): `RV_N = round(√(252/N · Σ r²) × 100, 2)`. Also `rv_ewma` (RiskMetrics λ = 0.94), `tsmom_5d_chg`, `qtd_ret_pct`.
- **Gap share:** `gap_vol_ratio = RV21_gap / RV21` (needs 21 bars with opens); `>= 0.50` means overnight gaps dominate.
- **Exact roll-off** (`>= 21` returns, window `W21 = r_{t-20..t}`):
  - `rolloff_5d` = oldest 5 returns (drop out `T+1..T+5`) and their RMS `rolloff_5d_rms`.
  - `rem_16d_ss = Σ r²` over the newest 16 returns; `rem_11d_ss` likewise over 11.
  - Forward paths at daily RMS `d ∈ {rv5_daily, 0.5%, 1.0%}` (`rv5_daily = √(mean of last 5 r²)`):

$$\text{RV}_{21,+5d}(d) = \sqrt{\frac{\text{rem\_16d\_ss} + 5d^2}{21}}\cdot\sqrt{252}\cdot 100$$

  → `proj_rv_21d_at_{rv5,50bp,100bp}`; 10-day analogue with `rem_11d_ss + 10d²` → `proj_rv_10d_at_*`; full-window steady state (`d` for all 21 days) → `proj_rv_full21_at_*`.
  - `locked_shocks`: sessions in `W21` with `|C_i/C_{i-1} − 1| >= 1.5%`, tagged with drop-off countdown `t_plus` (1..21).

## 2. Allocation (`compute_vol_control_allocation`)
`eff_vol = 0.70·RV + 0.30·VIX` if both positive, else whichever is positive, else None; `target_vol <= 0` → None.
`alloc = round(min(150, target_vol / eff_vol × 100), 1)`.

## 3. Details & Projections (`compute_vol_control_details`)

- **RV used:** C2C `rv_21d` / `rv_5d` when available (`use_c2c`), else Finviz `rv_1m` / `rv_1w`. Exposed as `rv_1m_used` / `rv_1w_used` (VRP input, see [`vol-options.md`](./vol-options.md)).
- `blended_alloc` (RV+VIX), `fast_alloc` (pure RV, cap 150), `projected_alloc` (current 1W RV persisting), `breakeven_daily_pct = rv_1m / √252`.
- **Horizons** (`delta_Xd_pp = alloc_Xd − blended_alloc`):

| Mode | `vol_source` | 5D | 10D | 21D |
| :--- | :--- | :--- | :--- | :--- |
| Exact C2C | `c2c_blended_rv_vix` / `c2c_rv_only` | `proj_rv_21d_at_rv5` (+ calm `0.5%` / active `1.0%` paths) | `proj_rv_10d_at_*` | `proj_rv_full21_at_*` |
| Smooth fallback | `blended_rv_vix` / `rv_only` / `vix_fallback` / `unavailable` | `√((16·rv1m² + 5·rv1w²)/21)` | `√((11·rv1m² + 10·rv1w²)/21)` | `projected_alloc` |

  Variance-space blends avoid the `1/σ` convexity overstatement; with RV missing, projections are None.
- **`$B` flow (`_vol_ctrl_dollar_range`):** `delta_pp / 100 ×` AUM `VOL_CONTROL_AUM_LOW_B`–`HIGH_B` ($300–500B), illustrative only.
- **`pipeline_flow`** (21D): `RE-LEVERAGING PIPELINE` if `delta_21d_pp >= +10`; `DE-LEVERAGING PIPELINE` if `<= -10` and `high_vol_stress`; else `NEUTRAL`.

## 4. Marginal Flow (`compute_vol_control_flow`)

`high_vol_stress = rv_1w >= 16 or vix >= 18`. Callers pass `eff_vix_ratio`, exact `delta_5d_pp` / `rolloff_5d_rms` (when C2C) and `next_shock_t_plus = min(t_plus > 5)`.

| # | Condition | Flow |
| :-: | :--- | :--- |
| 1 | `vix_ratio >= 1.00` | `FORCED SELLING` |
| 2 | **Exact mode:** `delta_5d_pp >= 1.5` → `MECHANICAL BUYING`; `<= -5.0` & `high_vol_stress` → `FORCED SELLING`; `<= -1.5` → `MILD TRIMMING`; else `NEUTRAL` (+ `unlocks at T+<n>`) | as listed |
| 3 | **Smooth mode:** `rv_1w/rv_1m <= 0.85` → `MECHANICAL BUYING`; `>= 1.15` & `high_vol_stress` → `FORCED SELLING`; `>= 1.15` → `MILD TRIMMING` | as listed |
| 4 | otherwise | `NEUTRAL` |

`FORCED SELLING` trips the scorecard `forced_unwind` breaker; `MILD TRIMMING` scores Signal 6 `-1` only.

## 5. Risk-Parity (`compute_risk_parity_metrics`)

- Date-aligned `corr(SPY, TLT)` over 21/63/126D (sample Pearson, 2 dp; None if `< 5` pairs or zero variance).
- With `spy_rv_21d`, `tlt_rv_21d > 0` and `corr_63d`: inverse-vol weights, `ρ` clamped to `[-0.99, 0.99]`:

$$\sigma_{RP} = \sqrt{(w_e\sigma_e)^2 + (w_b\sigma_b)^2 + 2\rho\,w_e\sigma_e\,w_b\sigma_b},\qquad \text{rp\_implied\_lev} = \min(250,\ \text{target}/\sigma_{RP}\times 100)$$

- `bond_vol_elevated = MOVE >= 105 or (MOVE None and VXTLT >= 15.5) or tlt_rv_21d >= 15`; `corr_hostile = corr_63d >= 0.25`; `stress = corr_hostile and (bond_vol_elevated or MOVE >= 95 or VXTLT >= 14)`.
- `read`: stress > hostile > bond vol > `Bonds hedging equities` > `Duration vol tracked via CBOE VXTLT / MOVE`.

## 6. Calibration

| Parameter | Tier | Basis |
| :--- | :-: | :--- |
| RMS RV, `rem_*_ss` roll-off, RP variance | A | Variance-swap identities |
| 10% target, 150% cap, 250% RP cap, 70/30 RV/VIX, λ = 0.94 | B | Street QIS Vol-Control proxies; RiskMetrics |
| `±1.5pp` / `-5pp` / `±10pp`, `0.85/1.15`, 1.5% shock, `16%`/`18` stress, $300–500B AUM | C | Desk heuristic |
| RP stress (`ρ >= 0.25`, MOVE 95/105, VXTLT 14/15.5, TLT RV 15) | C | 2022–23 inflation-shock analogue; 2-asset proxy |

## 7. Invariants

| ID | Invariant | Test |
| :--- | :--- | :--- |
| **INV-VC-1** | 2% vol caps at 150%; zero/negative/None vol or `target_vol <= 0` → None. | `test_vol_control_spec_variance_projection_fallbacks_and_monotonicity` |
| **INV-VC-2** | Calm `T+1..T+5` roll-offs (`delta_5d_pp ≈ 0`) → `NEUTRAL` with `unlocks at T+<n>` even if `rv_5d/rv_21d << 0.85`; large roll-offs → `MECHANICAL BUYING`. | `test_v4_ohlcv_c2c_rolloff_trapped_shocks_and_risk_parity` |
| **INV-VC-3** | Smooth mode (`rv_1w < rv_1m`, uncapped): `0 < delta_5d_pp < (projected − blended) × 5/21`. | `test_vol_control_spec_variance_projection_fallbacks_and_monotonicity` |
| **INV-VC-4** | `vix_ratio >= 1.00` → `FORCED SELLING` regardless of RV. | `test_vol_control_spec_variance_projection_fallbacks_and_monotonicity` |
| **INV-VC-5** | Missing `rv_1m` → `vix_fallback` with `alloc_5d`, `delta_5d_pp`, breakeven None; C2C → `c2c_blended_rv_vix`. | `test_vol_control_spec_variance_projection_fallbacks_and_monotonicity`, `test_v4_ohlcv_c2c_rolloff_trapped_shocks_and_risk_parity` |
| **INV-VC-6** | Positive `corr_63d` raises `rp_port_vol`, cuts leverage, sets `stress` with elevated bond vol; clamp prevents zero variance. | `test_v4_ohlcv_c2c_rolloff_trapped_shocks_and_risk_parity` |
| **INV-VC-7** | Higher `rv_1m` never raises `blended_alloc`; higher `rv_1w` never raises `delta_5d_pp`. | `test_vol_control_spec_variance_projection_fallbacks_and_monotonicity` |
