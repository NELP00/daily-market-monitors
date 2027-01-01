# CTA Trend, Trigger-Cliff, Multi-Speed TSMOM & Combined 1W Shock Matrix Spec

**Document Version:** `4.0`  
**Effective Date:** `2026-12-28`  
**Status:** Normative logic specification for [`compute_cta_metrics`](../../../scripts/monitors/monitor_positioning.py), [`compute_weighted_cta_score`](../../../scripts/monitors/monitor_positioning.py), [`compute_ohlcv_analytics`](../../../scripts/monitors/monitor_positioning.py) (`tsmom_score`), [`etf_pos_from_ohlcv`](../../../scripts/monitors/monitor_positioning.py), and [`compute_cta_shock_matrix`](../../../scripts/monitors/monitor_positioning.py)  
**Verified By:** [`tests/python/monitors/test_monitor_positioning.py`](../../../tests/python/monitors/test_monitor_positioning.py) (`test_cta_metrics_flip_triggers_and_cliff_detection`, `test_cta_shock_spec_directional_cliffs_zero_drift_and_monotonicity`, `test_v4_ohlcv_c2c_rolloff_trapped_shocks_and_risk_parity`, `test_v4_cta_major_break_non_masking_and_combined_vol_control_shock`)  
**Consumer Contract:** [`web/server.js`](../../../web/server.js) extracts `ctaScore` via `/Composite Score\s+\*\*([+-]?\d+)\s*\/\s*100\*\*/`.

---

## 1. Single Purpose

This spec governs **systematic CTA equity trend scoring, directional sell vs. fresh-breach reclaim cliff detection, Finviz-to-OHLCV resilient hydration, optional 4-horizon volatility-scaled TSMOM, and combined CTA + Vol-Control 1-week equity shock simulation** across `SPY` (`50%`), `QQQ` (`35%`), and `IWM` (`15%`).

It is intentionally separate from:
- **Headline Regime Classification** (`docs/specs/positioning/regime.md`), which consumes `weighted_cta`, `has_trigger_cliff`, and `has_fresh_breach`.
- **PM Book Directive Scorecard** (`docs/specs/positioning/scorecard.md`), which consumes `weighted_cta`, `has_cliff`, `has_fresh_breach`, and `-1.5%` `shock_down15_delta`.

---

## 2. Per-ETF CTA Metrics (`compute_cta_metrics(pos)`)

### 2.1 Implied DMA Trigger Levels (Tier A Identity)
Given spot `Price` (`px > 0`) and percentage distance `SMAk`:
$$\text{dma}_k = \frac{\text{px}}{1 + \text{sma}_k / 100}$$
Valid iff `px > 0` and `(1 + sma_k / 100) > 0`; otherwise `None`.

### 2.2 Per-ETF DMA CTA Trend Score (`cta_score_raw`, `cta_score`)

| Moving Average | Weight ($w_k$) | Saturated Signal $\text{sig}(\text{sma}_k)$ |
| :---: | :---: | :--- |
| `20D` (`SMA20`) | `25.0` | `max(-1.0, min(1.0, sma20 / 5.0))` |
| `50D` (`SMA50`) | `35.0` | `max(-1.0, min(1.0, sma50 / 5.0))` |
| `200D` (`SMA200`) | `40.0` | `max(-1.0, min(1.0, sma200 / 5.0))` |

- `cta_score_raw = (sum(sig_k * w_k) / sum(w_k)) * 100.0` (returns `0.0` if `weight_sum == 0`); `cta_score = int(round(cta_score_raw))` in `[-100, +100]`.
- Aggregators **MUST** consume unrounded `cta_score_raw` so `Flat (0.0%)` has zero double-rounding drift.

### 2.3 Directional Trigger-Cliff & Active Fresh-Breach Detection
Proximity to `50D`/`200D` moving averages is **strictly directional**:
- **Downside Sell Cliff (`sell_cliff_flags`, aliased as `cliff_flags`):** `0.0 <= sma_k <= 1.5` for `k in (50, 200)` — spot sits just above support; a minor pullback triggers CTA selling.
- **Active Fresh Breach / Upside Reclaim Cliff (`reclaim_cliff_flags`):** `-1.5 <= sma_k < 0.0` for `k in (50, 200)` — spot has *just broken below* support and sits inside the institutional 3–5d CTA sell-execution / whipsaw reclaim zone.
- Both `sell_cliff_flags` (`has_trigger_cliff`) and `reclaim_cliff_flags` (`has_fresh_breach`) on `SPY`/`QQQ` **MUST** be surfaced in the Executive Snapshot and fed to Scorecard Signal 5 & Regime Priority 3 so crossing from `+0.3%` to `-0.2%` never causes a non-monotonic score jump.

### 2.4 Parkinson Proxy vs. Multi-Speed Vol-Scaled TSMOM (`tsmom_score`)
- **Zero-key fallback (`compute_cta_metrics`):** Parkinson daily high-low range approximation $\text{RV}_{\text{ann}} = \text{round}(\text{range\_pct} \times 0.60 \times \sqrt{252},\ 1)$ applied to Finviz weekly/monthly range strings (`Volatility`), requiring positive inputs.
- **Optional Tauric OHLCV upgrade (`compute_ohlcv_analytics`):** 4-horizon volatility-scaled institutional TSMOM score (`-100..+100`), computed when `ref_vol = rv_63d or rv_21d` is positive:
  - Horizons & weights: `21D (15%)`, `63D (25%)`, `126D (30%)`, `252D (30%)` (renormalized over available lookbacks where `len(closes) > lookback`).
  - Per-horizon signal (saturates at `±2σ` horizon volatility):
    $$\text{sig}_k = \text{clip}\!\left(\frac{\ln(C_t / C_{t-k})}{(\text{RV}_{\text{ref}}/100)\sqrt{k/252}} \cdot \frac{1}{2},\ -1,\ +1\right)$$
  - `tsmom_score = int(round((sum(sig_k * w_k) / sum(w_k)) * 100.0))`.

### 2.5 Resilient Finviz Fallback Hydration (`etf_pos_from_ohlcv`)
When Finviz HTML scraping fails or drops any ticker in `TAURIC_OHLCV_TICKERS` (`SPY`, `QQQ`, `IWM`, `TLT`, `DBMF`, `SMH`, `MTUM`), `main()` hydrates a Finviz-compatible dict from Tauric 260D `split_dividend_adjusted` bars:
- Requires `>= 2` valid positive-close bars sorted ascending by ISO date (else `{}`).
- `Price`: `f"{px:.2f}"`; `SMA20/50/200`: `(px / mean(closes[-k:]) - 1) * 100` when `len >= k`.
- `Perf Week`: `(px / closes[-6] - 1) * 100` (`len > 5`); `Perf Month`: `(px / closes[-22] - 1) * 100` (`len > 21`); `Perf YTD`: vs. last close of prior calendar year (`date[:4] < cur_yr`).
- `Rel Volume`: `vols[-1] / mean(vols[-21:-1])` (`len >= 21`, `avg20 > 0`).
- `Volatility`: 5D & 21D mean of daily `((H - L) / L) * 100` (`len >= 21`), matching Finviz format `"v1w% v1m%"`.

---

## 3. Composite Equity CTA Score (`compute_weighted_cta_score(cta_rows)`)

- Filter `cta_rows` strictly to `SPY` (`0.50`), `QQQ` (`0.35`), `IWM` (`0.15`), renormalized over available equity tickers (ignoring `TLT`, `DBMF`, `GLD`, etc.).
- Empty equity set returns `(0, 0)`.

---

## 4. Combined 1-Week Systematic Shock Matrix (`compute_cta_shock_matrix`)

Simulates **5 fixed 1-week equity spot shocks** across `SPY`, `QQQ`, and `IWM`:

| Scenario Label | Spot Shock ($S$) | Weekly $\sigma$ Calibration (`sigma_mult`) |
| :--- | :---: | :--- |
| `+2.0% Rally` | `+0.020` | `round((S * 100) / ((eff_rv_1m or vix) / sqrt(52)), 2)` |
| `Flat (0.0%)` | `0.000` | `0.0` (suppressed in Markdown display) |
| `-1.5% Pullback` | `-0.015` | `round((S * 100) / ((eff_rv_1m or vix) / sqrt(52)), 2)` |
| `-3.0% Air-Pocket` | `-0.030` | `round((S * 100) / ((eff_rv_1m or vix) / sqrt(52)), 2)` |
| `-5.0% Tail Shock` | `-0.050` | `round((S * 100) / ((eff_rv_1m or vix) / sqrt(52)), 2)` |

### 4.1 Implied Marginal CTA Flow Classification (Strict Top-to-Bottom)

| Priority | Condition | Implied Flow Label |
| :---: | :--- | :--- |
| **1** | `shock == 0.0` | `Minimal Marginal CTA Turnover (Hold)` |
| **2** | `w_delta <= -20` **OR** any `SPY`/`QQQ` `"breaks 50D"` / `"breaks 200D"` flip | `Broad CTA Selling / Cliff De-risking` *(never masked by `abs(w_delta) <= 4`)* |
| **3** | `w_delta >= 18` **OR** (`w_delta >= 10` AND any `SPY`/`QQQ` `"reclaims"` flip) | `CTA Buying / Short-Covering Acceleration` |
| **4** | `abs(w_delta) <= 4` | `Minimal Marginal CTA Turnover (Hold)` |
| **5** | `w_delta > 4` | `Modest CTA Re-Risking Bid` |
| **6** | Otherwise | `Moderate CTA Supply` |

### 4.2 Combined 1-Week Vol-Control Allocation Impact (`vc_delta_pp`)
Computed when `base_vc_alloc is not None` and `eff_rv_1m > 0` (preferring `spy_ohlcv["rv_21d"]`, else `spy_rv_1m`, else `spy_row["metrics"]["rv_1m_est"]`):
- **Flat (`0.0%`):** calm daily moves `sim_daily_rms = 0.005` (`±0.50%/d`); `sim_vix = vix`.
- **Non-zero shock $S$:** clustered 5-session daily RMS `max(0.005, abs(S) / sqrt(5))` plus empirical SPX spot-vol beta:
  $$\Delta\text{VIX} = \begin{cases} -1.5 \cdot (100 S) & S < 0 \\ -0.75 \cdot (100 S) & S > 0 \end{cases}, \qquad \text{sim\_vix} = \max(10.0,\ \text{vix} + \Delta\text{VIX})\ \text{if vix is not None else None}$$
- Updates 21D RV via exact `rem_16d_ss` (when OHLCV present) or smooth 16/21 variance blend, then `vc_delta_pp = round(sim_alloc - base_vc_alloc, 1)`. When `vix is None`, `compute_vol_control_allocation` automatically computes the pure RV-only delta.
- **Note on Rally-Vol Physics:** A sharp `+2.0%` week implies higher daily RMS (`0.89%/d`) than a sleepy `Flat (0.0%)` tape (`0.50%/d`), so `vc_delta_pp` on `Flat` can legitimately exceed `+2.0% Rally`, while downside shocks (`Flat → -1.5% → -3.0% → -5.0%`) are strictly monotonically non-increasing as rising RV and VIX reinforce each other.

---

## 5. Parameter Calibration & Model-Tier Disclosure

| Parameter | Value | Tier | Rationale / Reference |
| :--- | :--- | :---: | :--- |
| DMA trigger inversion, exact `rem_16d_ss` update | Exact formulas | **Tier A** | Accounting/algebraic identities. |
| Equity CTA weights `50/35/15` (`SPY/QQQ/IWM`) | `0.50 / 0.35 / 0.15` | **Tier B** | Approximate CME E-Mini (`ES/NQ/RTY`) institutional futures notional liquidity split. |
| 4-horizon vol-scaled TSMOM (`21/63/126/252D`, `±2σ` clip) | `15/25/30/30%` | **Tier B** | Moskowitz–Ooi–Pedersen (2012) time-series momentum volatility scaling. |
| Empirical SPX spot-vol beta (`-1.5` down / `-0.75` up, VIX floor `10`) | `-1.5 / -0.75 / 10` | **Tier B** | Empirical SPX-VIX asymmetric leverage effect (stronger vol expansion on selloffs than compression on rallies). |
| DMA weights `25/35/40`, `±5%` clip, `±1.5%` cliff window, flow cutoffs | `25/35/40`, `5%`, `1.5%` | **Tier C** | Desk-calibrated trend-trigger heuristics emphasizing medium/long-term CTA inflection levels. |

---

## 6. Mandatory Logic Audit Invariants & Test Traceability

| ID | Invariant | Enforcing Unit Test (`tests/python/monitors/test_monitor_positioning.py`) |
| :--- | :--- | :--- |
| **INV-CTA-1** | **Zero-Drift Flat Invariant:** On `Flat (0.0%)`, `delta_score == 0`, `weighted_delta == 0`, and `flow == "Minimal Marginal CTA Turnover (Hold)"`. | `test_cta_shock_spec_directional_cliffs_zero_drift_and_monotonicity` |
| **INV-CTA-2** | **Major-Break Non-Masking Invariant:** A `SPY` or `QQQ` `50D`/`200D` break on a downward shock **MUST** classify as `Broad CTA Selling / Cliff De-risking` even when `abs(w_delta) <= 4`. | `test_v4_cta_major_break_non_masking_and_combined_vol_control_shock` |
| **INV-CTA-3** | **Directional Cliff Invariant:** `+0.50%` sets `sell_cliff_flags` only; `-0.50%` sets `reclaim_cliff_flags` only. | `test_cta_shock_spec_directional_cliffs_zero_drift_and_monotonicity` |
| **INV-CTA-4** | **5-Scenario Shock Monotonicity:** Across `[+2.0%, Flat, -1.5%, -3.0%, -5.0%]`, `weighted_score` is monotonically non-increasing; across `[Flat, -1.5%, -3.0%, -5.0%]`, `vc_delta_pp` is monotonically non-increasing. | `test_cta_shock_spec_directional_cliffs_zero_drift_and_monotonicity`, `test_v4_cta_major_break_non_masking_and_combined_vol_control_shock` |
| **INV-CTA-5** | **TSMOM Bounds & Non-Equity Exclusion:** `tsmom_score ∈ [-100, +100]`; non-equity rows (`TLT`, `DBMF`) never alter equity composite CTA scores. | `test_cta_shock_spec_directional_cliffs_zero_drift_and_monotonicity`, `test_v4_ohlcv_c2c_rolloff_trapped_shocks_and_risk_parity` |
| **INV-CTA-6** | **`IWM` Flip Visibility:** `IWM` 50D/200D breaks/reclaims appear in `flips`. | `test_cta_shock_spec_directional_cliffs_zero_drift_and_monotonicity` |
| **INV-CTA-7** | **OHLCV Fallback Hydration:** `etf_pos_from_ohlcv` produces Finviz-compatible keys (`Price`, `SMA20`, `SMA50`, `Perf Week`, `Perf Month`, `Rel Volume`, `Volatility`). | `test_v4_ohlcv_c2c_rolloff_trapped_shocks_and_risk_parity` |

---

## Logic v2 Amendment (2027-01)
- `compute_cta_shock_matrix` accepts `ohlcv_map` and simulates a 5-step linear daily price path so 20/50/200-DMAs drift and `tsmom_weighted`/`tsmom_delta` recompute via shared `_compute_tsmom_at`.
- "Broad CTA Selling / Cliff De-risking" requires `w_delta <= -20`, a major 200D break with `w_delta <= -10`, or a major 50D break with `w_delta <= -15`. Isolated 50D/200D breaks classify as `Moderate CTA Supply (50D/200D break)`.
