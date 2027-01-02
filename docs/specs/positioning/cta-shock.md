# CTA Trend, Trigger-Cliff, TSMOM & 1W Shock Matrix Spec

**Normative for** `compute_cta_metrics`, `compute_weighted_cta_score`, `compute_ohlcv_analytics` (`tsmom_score`), `etf_pos_from_ohlcv`, `compute_cta_shock_matrix` in [`monitor_positioning.py`](../../../scripts/monitors/monitor_positioning.py). **Tests:** [`test_monitor_positioning.py`](../../../tests/python/monitors/test_monitor_positioning.py) (`test_cta_metrics_flip_triggers_and_cliff_detection`, `test_cta_shock_spec_directional_cliffs_zero_drift_and_monotonicity`, `test_v4_ohlcv_c2c_rolloff_trapped_shocks_and_risk_parity`, `test_v4_cta_major_break_non_masking_and_combined_vol_control_shock`). **Consumer:** [`web/server.js`](../../../web/server.js) `ctaScore` regex `/Composite Score\s+\*\*([+-]?\d+)\s*\/\s*100\*\*/`.

**Scope:** equity CTA trend (`SPY` 50% / `QQQ` 35% / `IWM` 15%), directional cliffs, OHLCV hydration, TSMOM, and the combined CTA + Vol-Control 1W shock matrix. Consumers: [`regime.md`](./regime.md) and [`scorecard.md`](./scorecard.md) Signal 5 (`weighted_cta`, cliff/breach flags, `-1.5%` `shock_down15_delta`).

## 1. Per-ETF Metrics (`compute_cta_metrics`)

- **Implied DMA level (Tier A):** `dma_k = px / (1 + sma_k/100)`; None unless `px > 0` and denominator `> 0`.
- **DMA trend score:** `sig_k = clip(sma_k / 5, -1, 1)`, weights `20D 25 / 50D 35 / 200D 40`; `cta_score_raw = Σ sig·w / Σ w × 100` (0 if no weights), `cta_score = round(raw)`. Aggregators use unrounded `cta_score_raw` (no double rounding on `Flat`).
- **Directional cliffs** (`k ∈ {50, 200}`, exposed for `SPY`/`QQQ` to Snapshot, Signal 5 and regime so a `+0.3% → -0.2%` cross never jumps non-monotonically):
  - Sell cliff `sell_cliff_flags` (`has_trigger_cliff`): `0.0 <= sma_k <= 1.5`.
  - Fresh breach / reclaim `reclaim_cliff_flags` (`has_fresh_breach`): `-1.5 <= sma_k < 0.0` (3–5d CTA execution / whipsaw zone).
- **Zero-key RV proxy:** Parkinson `RV = round(range_pct × 0.60 × √252, 1)` from Finviz `Volatility` strings.

## 2. TSMOM & OHLCV Hydration (`compute_ohlcv_analytics`, `etf_pos_from_ohlcv`)

- **TSMOM** (when `ref_vol = rv_63d or rv_21d > 0`): horizons `21/63/126/252D` weighted `15/25/30/30%`, renormalized over available lookbacks.

$$\text{sig}_k = \text{clip}\!\left(\tfrac{1}{2}\cdot\frac{\ln(C_t/C_{t-k})}{(\text{RV}_{\text{ref}}/100)\sqrt{k/252}},\,-1,\,1\right),\qquad \text{tsmom} = \text{round}\!\left(100\cdot\frac{\sum w_k\,\text{sig}_k}{\sum w_k}\right)$$

- **Finviz fallback:** if Finviz drops any `TAURIC_OHLCV_TICKERS` symbol (`SPY QQQ IWM TLT DBMF SMH MTUM RSP IGV`), `main()` builds a Finviz-compatible dict from 260D adjusted bars (needs `>= 2` positive closes): `Price`, `SMA20/50/200` (`px / mean(closes[-k:]) − 1`), `Perf Week` (`closes[-6]`), `Perf Month` (`closes[-22]`), `Perf YTD` (prior year-end close), `Rel Volume` (`vol / mean(prior 20)`), `Volatility` (5D & 21D mean `(H−L)/L`, format `"v1w% v1m%"`).

## 3. Composite Score (`compute_weighted_cta_score`)
Only `SPY/QQQ/IWM` at `0.50/0.35/0.15`, renormalized over available tickers; non-equity rows (`TLT`, `DBMF`, …) ignored; empty → `(0, 0)`.

## 4. 1W Shock Matrix (`compute_cta_shock_matrix`)

Scenarios: `+2.0% Rally`, `Flat (0.0%)`, `-1.5% Pullback`, `-3.0% Air-Pocket`, `-5.0% Tail Shock`. `sigma_mult = round(100·S / ((eff_rv_1m or vix)/√52), 2)` (hidden on Flat).

- **Price path:** when `ohlcv_map` has `>= 20` closes, a 5-step linear daily path is appended so 20/50/200-DMAs drift and `tsmom_weighted` / `tsmom_delta` recompute via `_compute_tsmom_at`; otherwise static DMA levels are used.
- **Flips:** 50D/200D `breaks` / `reclaims` for all three ETFs appear in `flips`; only `SPY`/`QQQ` flips are *major*.

**Implied flow** (first match):

| # | Condition | Label |
| :-: | :--- | :--- |
| 1 | `shock == 0` | `Minimal Marginal CTA Turnover (Hold)` |
| 2 | `w_delta <= -20`, or major 200D break & `w_delta <= -10`, or major 50D break & `w_delta <= -15` | `Broad CTA Selling / Cliff De-risking` |
| 3 | any other major 50D/200D break | `Moderate CTA Supply (50D/200D break)` |
| 4 | `w_delta >= 18`, or `>= 10` with a major reclaim | `CTA Buying / Short-Covering Acceleration` |
| 5 | `abs(w_delta) <= 4` | `Minimal Marginal CTA Turnover (Hold)` |
| 6 | `w_delta > 4` | `Modest CTA Re-Risking Bid` |
| 7 | otherwise | `Moderate CTA Supply` |

**Combined Vol-Control impact (`vc_delta_pp`)**, when a base allocation exists and `eff_rv_1m > 0` (prefers `spy_ohlcv.rv_21d`, then `spy_rv_1m`, then `rv_1m_est`):
- Flat: daily RMS `0.5%`, VIX unchanged. Shock `S`: daily RMS `max(0.5%, |S|/√5)`; `ΔVIX = −1.5·(100S)` down / `−0.75·(100S)` up, floored at 10.
- 21D RV via exact `rem_16d_ss` (else 16/21 variance blend); `vc_delta_pp = round(sim_alloc − base, 1)`; pure RV delta if VIX is None.
- A `+2%` rally implies higher daily RMS (0.89%/d) than Flat, so Flat can exceed Rally; downside scenarios are strictly non-increasing.

## 5. Calibration

| Parameter | Tier | Basis |
| :--- | :-: | :--- |
| DMA inversion, `rem_16d_ss` update | A | Algebraic identity |
| `50/35/15` equity weights | B | ES/NQ/RTY notional liquidity |
| TSMOM horizons, `±2σ` clip | B | Moskowitz–Ooi–Pedersen (2012) |
| Spot-vol beta `-1.5/-0.75`, VIX floor 10 | B | SPX–VIX leverage effect |
| DMA weights `25/35/40`, `±5%` clip, `1.5%` cliff, flow cutoffs | C | Desk heuristic |

## 6. Invariants

| ID | Invariant | Test |
| :--- | :--- | :--- |
| **INV-CTA-1** | `Flat (0.0%)`: `delta_score == 0`, `weighted_delta == 0`, flow `Minimal Marginal CTA Turnover (Hold)`. | `test_cta_shock_spec_directional_cliffs_zero_drift_and_monotonicity` |
| **INV-CTA-2** | A `SPY`/`QQQ` 50D/200D break on a down shock is never masked as Hold: it classifies `Broad CTA Selling / Cliff De-risking` when the `w_delta` gate is met, else `Moderate CTA Supply (50D/200D break)`. | `test_v4_cta_major_break_non_masking_and_combined_vol_control_shock` |
| **INV-CTA-3** | `+0.50%` sets only `sell_cliff_flags`; `-0.50%` sets only `reclaim_cliff_flags`. | `test_cta_shock_spec_directional_cliffs_zero_drift_and_monotonicity` |
| **INV-CTA-4** | `weighted_score` non-increasing across all 5 scenarios; `vc_delta_pp` non-increasing across `Flat → -5%`. | `test_cta_shock_spec_directional_cliffs_zero_drift_and_monotonicity`, `test_v4_cta_major_break_non_masking_and_combined_vol_control_shock` |
| **INV-CTA-5** | `tsmom_score ∈ [-100, 100]`; non-equity rows never change the equity composite. | `test_cta_shock_spec_directional_cliffs_zero_drift_and_monotonicity`, `test_v4_ohlcv_c2c_rolloff_trapped_shocks_and_risk_parity` |
| **INV-CTA-6** | `IWM` 50D/200D breaks/reclaims appear in `flips`. | `test_cta_shock_spec_directional_cliffs_zero_drift_and_monotonicity` |
| **INV-CTA-7** | `etf_pos_from_ohlcv` yields Finviz-compatible keys (`Price`, `SMA20`, `SMA50`, `Perf Week`, `Perf Month`, `Rel Volume`, `Volatility`). | `test_v4_ohlcv_c2c_rolloff_trapped_shocks_and_risk_parity` |
