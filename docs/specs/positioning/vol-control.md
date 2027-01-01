# Vol-Control Allocation, Exact 21D Roll-Off & Risk-Parity Specification

**Document Version:** `4.0`  
**Effective Date:** `2026-12-28`  
**Status:** Normative logic specification for [`compute_ohlcv_analytics`](../../../scripts/monitors/monitor_positioning.py), [`compute_risk_parity_metrics`](../../../scripts/monitors/monitor_positioning.py), [`compute_vol_control_allocation`](../../../scripts/monitors/monitor_positioning.py), [`compute_vol_control_details`](../../../scripts/monitors/monitor_positioning.py), and [`compute_vol_control_flow`](../../../scripts/monitors/monitor_positioning.py)  
**Verified By:** [`tests/python/monitors/test_monitor_positioning.py`](../../../tests/python/monitors/test_monitor_positioning.py) (`test_vol_control_flow_details_and_shock_matrix`, `test_vol_control_spec_variance_projection_fallbacks_and_monotonicity`, `test_v4_ohlcv_c2c_rolloff_trapped_shocks_and_risk_parity`)

---

## 1. Single Purpose

This spec governs **10%-target Volatility-Control fund exposure modeling, exact 21-trading-day close-to-close realized-vol roll-off calendars, and Risk-Parity stock-bond correlation stress**:
1. True close-to-close RMS realized volatility (`5D / 10D / 21D / 63D`) and overnight gap-vol share when optional Tauric 260D OHLCV bars (`price_basis: "split_dividend_adjusted"`) are available — eliminating Finviz Parkinson intraday-range understatement during gap-driven tapes — with seamless fallback to Finviz Parkinson RV when `TAURIC_API_KEY` is unset.
2. Exact remaining-16-day variance roll-off projection (`T+1..T+5`) and trapped shock-day countdown (`|r| >= 1.5%`) so Vol-Control flow never hallucinates premature mechanical buying when shock days sit later in the 21-day window.
3. Risk-Parity cross-asset stress via rolling `21D / 63D / 126D` `corr(SPY, TLT)`, inverse-vol portfolio volatility & implied leverage, and duration volatility (`MOVE` primary, free CBOE `VXTLT` fallback).

It is intentionally separate from:
- **PM Book Directive Scorecard** (`docs/specs/positioning/scorecard.md`), which consumes `vol_ctrl_flow` (Signal 6 & `forced_unwind` circuit breaker), `delta_5d_pp`, `vol_ctrl_alloc`, and `rp_stress` (Signal 9).
- **Headline Regime Classification** (`docs/specs/positioning/regime.md`), which consumes `vol_ctrl_alloc` (`CROWDED / AIR-POCKET`) and `vol_ctrl_flow` (`MECHANICAL FLUSH`).

---

## 2. Close-to-Close Realized Vol & Exact 21D Roll-Off (`compute_ohlcv_analytics`)

### 2.1 Bar Sanitization & Corporate-Action Contract
- Accepts chronological or unordered OHLCV bar dicts (`date`, positive `close`, optional `open`, `high`, `low`, `volume`).
- Sorts ascending by `date[:10]`, deduplicates by date (retaining first valid bar per date), and skips bars with missing/non-positive `close`. Returns `{}` if fewer than `2` valid bars remain.
- **Corporate-action basis:** Live-verified Tauric `/v1/securities/{symbol}/history?interval=1d&limit=260` returns `price_basis: "split_dividend_adjusted"` (`timezone: "America/New_York"`), ensuring log returns $r_t = \ln(C_t / C_{t-1})$ and overnight gaps $\ln(O_t / C_{t-1})$ are uncontaminated by splits and cash dividends. (See [`docs/specs/positioning/architecture-provenance.md`](./architecture-provenance.md) §8 FMEA.)

### 2.2 RMS Realized Vol, Gap Share & Exact Roll-Off Math (Tier A Identities)
Given chronological closes $C_t > 0$ and log returns $r_t = \ln(C_t / C_{t-1})$:
- **Annualized Zero-Mean RMS Realized Volatility** (standard Vol-Control / variance-swap convention, $N \in \{5, 10, 21, 63\}$, returning `None` if `len(log_rets) < N`):
  $$\text{RV}_N = \text{round}\!\left(\sqrt{\frac{252}{N}\sum_{i=t-N+1}^{t} r_i^2} \times 100,\ 2\right)$$
- **Overnight Gap-Vol Share (`gap_vol_ratio`):** When `>= 21` bars have positive `open` and `rv_21d > 0`, equals $\text{round}(\text{RV}_{21,\text{gap}} / \text{RV}_{21},\ 2)$ where overnight log returns are $\ln(O_t / C_{t-1})$. Values `>= 0.50` confirm overnight gaps dominate intraday ranges and Finviz Parkinson RV materially understates true realized vol.
- **Exact 21-Day Shock-Day Roll-Off (`len(log_rets) >= 21`):**
  Let $W_{21} = (r_{t-20}, \dots, r_t)$ be the active 21-session window:
  - `rolloff_5d`: the oldest 5 sessions $(r_{t-20}, \dots, r_{t-16})$ dropping out over `T+1..T+5`, with annualized RMS `rolloff_5d_rms`.
  - `rem_16d_ss` $= \sum_{k=t-15}^{t} r_k^2$ (exact variance locked inside the remaining 16 sessions).
  - Exact 5-session-ahead 21D RV across three forward daily-RMS path assumptions ($d \in \{\text{rv5\_daily},\ 0.005,\ 0.010\}$ where $\text{rv5\_daily} = \sqrt{\frac{1}{5}\sum_{i=t-4}^t r_i^2}$):
    $$\text{RV}_{21,+5d}(d) = \text{round}\!\left(\sqrt{\frac{\text{rem\_16d\_ss} + 5 d^2}{21}} \times \sqrt{252} \times 100,\ 2\right)$$
    stored as `proj_rv_21d_at_rv5`, `proj_rv_21d_at_50bp`, and `proj_rv_21d_at_100bp`.
  - `locked_shocks`: every session inside $W_{21}$ with $|(C_i / C_{i-1}) - 1| \ge 1.50\%$, tagged with exact drop-off countdown `t_plus` ($1..21$).

---

## 3. Blended Allocation (`compute_vol_control_allocation`)

Given `vix`, `rv_1m_est`, and `target_vol` (default `10.0%`):
- Explicit `val is not None and val > 0` checks everywhere; `target_vol <= 0` returns `None`.
- Effective volatility (Tier B institutional blend):
  - Both positive: `eff_vol = 0.70 * rv_1m_est + 0.30 * vix`
  - Only RV positive: `eff_vol = rv_1m_est`
  - Only VIX positive: `eff_vol = vix`
  - Neither positive: `None`

$$\text{alloc} = \text{round}\!\left(\min\!\left(150.0,\ \frac{\text{target\_vol}}{\text{eff\_vol}} \times 100.0\right),\ 1\right)$$

---

## 4. Exact Roll-Off vs. Smooth Fallback Projection (`compute_vol_control_details`)

- **Effective RV Selection:** When `ohlcv_rolloff` supplies positive `rv_21d` (`use_c2c=True`), `eff_rv_1m = ohlcv_rolloff["rv_21d"]` and `eff_rv_1w = ohlcv_rolloff["rv_5d"]` (if positive, else `rv_1w`); otherwise falls back to Finviz Parkinson `rv_1m` / `rv_1w`.
- **Derived Allocations:**
  - `blended_alloc = compute_vol_control_allocation(vix, eff_rv_1m, target_vol)`
  - `fast_alloc = round(min(150.0, (target_vol / eff_rv_1m) * 100.0), 1)` when `eff_rv_1m > 0` and `target_vol > 0`, else `None` *(pure 1M RV fund without VIX smoothing)*.
  - `projected_alloc = compute_vol_control_allocation(vix, eff_rv_1w, target_vol)` when `eff_rv_1w > 0`, else `None` *(steady-state allocation if current 1W RV persists for a full 21D window)*.
  - `breakeven_daily_pct = round(eff_rv_1m / sqrt(252), 2)` when `eff_rv_1m > 0`, else `None` *(daily SPY move above which 1M RV expands)*.
  - Exposes `rv_1w_used = eff_rv_1w` and `rv_1m_used = eff_rv_1m` (consumed downstream to compute `VRP = round(vix - rv_1m_used, 1)`).

| Mode | Trigger | `vol_source` | `alloc_5d` & Sensitivity Deltas (`delta_5d_pp = round(alloc_5d - blended_alloc, 1)`) |
| :--- | :--- | :--- | :--- |
| **Exact C2C Roll-Off** | `use_c2c=True` and `proj_rv_21d_at_rv5 is not None` | `"c2c_blended_rv_vix"` (if `vix > 0`) or `"c2c_rv_only"` | Uses `proj_rv_21d_at_rv5`, plus sensitivity paths `@ ±0.50%/d` (`alloc_5d_calm`, `delta_5d_calm_pp`) and `@ ±1.00%/d` (`alloc_5d_active`, `delta_5d_active_pp`). |
| **Smooth Variance Fallback** | No OHLCV bars (`ohlcv_rolloff=None`, zero-key mode) | `"blended_rv_vix"`, `"rv_only"`, `"vix_fallback"`, or `"unavailable"` | When both `eff_rv_1m > 0` and `eff_rv_1w > 0`: variance-weighted 5D blend $\sqrt{(16\cdot\text{rv}_{1m}^2 + 5\cdot\text{rv}_{1w}^2)/21}$ (avoids $1/\sigma$ linear convexity overstatement); else `alloc_5d = None`. |

---

## 5. Marginal Flow Classification (`compute_vol_control_flow`)

Strict top-to-bottom precedence (in `build_markdown`, receives `eff_vix_ratio`, exact `delta_5d_pp` / `rolloff_5d_rms` when OHLCV roll-off is present, and `next_shock_t_plus = min(t_plus > 5)` from `locked_shocks`):

| Priority | Exact Condition | Flow Label |
| :---: | :--- | :--- |
| **1** | `vix_ratio is not None and vix_ratio >= 1.00` | `FORCED SELLING` *(aligned with Scorecard `forced_unwind` & Regime `MECHANICAL FLUSH`)* |
| **2a** | Exact roll-off mode (`delta_5d_pp is not None and rolloff_5d_rms is not None`): `delta_5d_pp >= 1.5` | `MECHANICAL BUYING` *(confirmed by actual rolling-off variance)* |
| **2b** | Exact roll-off mode: `delta_5d_pp <= -5.0` **AND** `high_vol_stress` (`rv_1w >= 16.0%` or `vix >= 18.0`) | `FORCED SELLING` *(trips `forced_unwind` circuit breaker)* |
| **2c** | Exact roll-off mode: `delta_5d_pp <= -1.5` *(mild or low-vol trim)* | `MILD TRIMMING` *(Scorecard Signal 6 `-1`, does **not** trip `forced_unwind`)* |
| **2d** | Exact roll-off mode: `-1.5 < delta_5d_pp < 1.5` | `NEUTRAL` *(prevents false buying when trapped shocks do not roll off until `T+6..T+21`; appends `unlocks at T+<n>` when `next_shock_t_plus` exists)* |
| **3a** | Smooth fallback (`rv_1w > 0 and rv_1m > 0`): `rv_1w / rv_1m <= 0.85` | `MECHANICAL BUYING` |
| **3b** | Smooth fallback: `rv_1w / rv_1m >= 1.15` **AND** `high_vol_stress` | `FORCED SELLING` |
| **3c** | Smooth fallback: `rv_1w / rv_1m >= 1.15` *(low-vol tape)* | `MILD TRIMMING` |
| **4** | Otherwise | `NEUTRAL` |

---

## 6. Risk-Parity Stock-Bond Correlation & Stress (`compute_risk_parity_metrics`)

- **Date-Aligned Rolling Pearson Correlation:** Inner-joins `spy_ohlcv["log_rets"]` and `tlt_ohlcv["log_rets"]` on ISO date; computes sample Pearson correlation rounded to `2` decimals (`None` if `< 5` pairs or zero variance) across trailing `21D` (`len >= 21`), `63D` (`len >= 63`), and `126D` (`len >= 126`) windows.
- **Inverse-Vol Equal-Risk Portfolio Vol & Implied Leverage:** When `spy_rv_21d > 0`, `tlt_rv_21d > 0`, and `corr_63d is not None`:
  - $w_e = \frac{1/\sigma_e}{1/\sigma_e + 1/\sigma_b}$, $w_b = 1 - w_e$, and **singularity-clamped correlation** $\rho_{\text{eff}} = \max(-0.99,\ \min(0.99,\ \rho_{63d}))$ (prevents $\sigma_{\text{RP}} = 0$ if a sample hits `-1.00`):
    $$\sigma_{\text{RP}} = \text{round}\!\left(\sqrt{(w_e \sigma_e)^2 + (w_b \sigma_b)^2 + 2 \rho_{\text{eff}} (w_e \sigma_e)(w_b \sigma_b)},\ 2\right)$$
    $$\text{rp\_implied\_lev} = \text{round}\!\left(\min\!\left(250.0,\ \frac{\text{target\_vol}}{\sigma_{\text{RP}}} \times 100.0\right),\ 1\right)$$
- **Boolean Flags & Exact `read` Precedence:**
  - `bond_vol_elevated` = `(move_spot >= 105.0)` **OR** `(move_spot is None and vxtlt >= 15.5)` **OR** `(tlt_rv_21d >= 15.0)`
  - `corr_hostile` = `corr_63d is not None and corr_63d >= 0.25`
  - `stress` = `corr_hostile` **AND** (`bond_vol_elevated` **OR** `move_spot >= 95.0` **OR** `vxtlt >= 14.0`) *(feeds Scorecard Signal 9)*
  - `read` precedence: `stress` > `corr_hostile` > `bond_vol_elevated` > `corr_63d is not None` (`Bonds hedging equities`) > `"Duration vol tracked via CBOE VXTLT / MOVE"`.

---

## 7. Parameter Calibration & Model-Tier Disclosure

| Parameter | Value | Tier | Rationale / Reference |
| :--- | :--- | :---: | :--- |
| Zero-mean RMS RV, exact `rem_16d_ss`, inverse-vol portfolio variance | Exact formulas | **Tier A** | Standard variance-swap & Vol-Control accounting identities. |
| `target_vol = 10%`, `150%` equity cap, `250%` RP cap, `0.70*RV + 0.30*VIX` | `10%`, `150%`, `250%`, `70/30` | **Tier B** | Street-standard S&P 500 10%-target Vol-Control (GS/Nomura/UBS QIS proxy blend) and unlevered-to-2.5x Risk-Parity leverage envelope. |
| Flow thresholds (`±1.5pp` exact; `0.85/1.15` smooth), `|r| >= 1.50%` locked shock | `±1.5pp`, `0.85/1.15`, `1.5%` | **Tier C** | Filters daily noise while isolating genuine multi-billion re-leveraging/de-leveraging weeks. |
| Risk-Parity stress (`corr_63d >= +0.25` + `MOVE >= 95` / `VXTLT >= 14.0` / `tlt_rv >= 15`) | `+0.25`, `95`, `14.0`, `15%` | **Tier C** | Captures inflation-shock regimes (2022–2023 style) where bonds lose equity-hedging utility; simplified 2-asset (`SPY/TLT`) proxy for 4-asset institutional RP (equities/rates/credit/commodities). |

---

## 8. Mandatory Logic Audit Invariants & Test Traceability

| ID | Invariant | Enforcing Unit Test (`tests/python/monitors/test_monitor_positioning.py`) |
| :--- | :--- | :--- |
| **INV-VC-1** | `2.0%` vol caps strictly at `150.0%`; `0.0`, negative vol, `target_vol <= 0`, or `None` returns `None`. | `test_vol_control_spec_variance_projection_fallbacks_and_monotonicity` |
| **INV-VC-2** | **Trapped-Shock Anti-Hallucination:** Even when `rv_5d / rv_21d << 0.85`, if `T+1..T+5` roll-offs are calm so exact `delta_5d_pp ≈ 0.0`, `compute_vol_control_flow` **MUST** return `NEUTRAL` citing `unlocks at T+<n>`; large `T+1..T+5` roll-offs trigger `MECHANICAL BUYING`. | `test_v4_ohlcv_c2c_rolloff_trapped_shocks_and_risk_parity` |
| **INV-VC-3** | **Variance-Space Convexity Bound (Fallback):** In smooth mode (`rv_1w < rv_1m`, uncapped), `0 < delta_5d_pp < (projected_alloc - blended_alloc) * (5/21)`. | `test_vol_control_spec_variance_projection_fallbacks_and_monotonicity` |
| **INV-VC-4** | **Backwardation Dominance:** `vix_ratio >= 1.00` forces `FORCED SELLING` regardless of RV split. | `test_vol_control_spec_variance_projection_fallbacks_and_monotonicity` |
| **INV-VC-5** | **Explicit `vol_source` Provenance:** Missing `rv_1m` reports `"vix_fallback"` (`alloc_5d = delta_5d_pp = breakeven = None`); C2C mode reports `"c2c_blended_rv_vix"`. | `test_vol_control_spec_variance_projection_fallbacks_and_monotonicity`, `test_v4_ohlcv_c2c_rolloff_trapped_shocks_and_risk_parity` |
| **INV-VC-6** | **Risk-Parity Correlation Physics & Singularity Safety:** Positive `corr_63d` raises `rp_port_vol`, cuts `rp_implied_lev`, and sets `stress=True` with elevated bond vol; `[-0.99, +0.99]` clamp prevents zero-variance division errors. | `test_v4_ohlcv_c2c_rolloff_trapped_shocks_and_risk_parity` |
| **INV-VC-7** | **Monotonicity:** Higher `rv_1m` never increases `blended_alloc`; higher `rv_1w` never increases `delta_5d_pp`. | `test_vol_control_spec_variance_projection_fallbacks_and_monotonicity` |

---

## Logic v2 Amendment (2027-01)
- `compute_ohlcv_analytics` now emits `rv_ewma` (RiskMetrics λ=0.94 from `scripts/common/core_analysis/ohlcv.py`), `rem_11d_ss`, 10D projections (`proj_rv_10d_at_*`), full-21D steady-state projections (`proj_rv_full21_at_*`), `tsmom_5d_chg`, and `qtd_ret_pct`.
- `compute_vol_control_details` now emits `alloc_10d`/`delta_10d_pp`, `alloc_21d`/`delta_21d_pp` (plus calm/active paths), illustrative `$B` flow ranges (`$300–$500B` AUM assumption via `VOL_CONTROL_AUM_LOW_B`/`HIGH_B`), and `pipeline_flow` (`RE-LEVERAGING PIPELINE` at `>= +10pp`, `DE-LEVERAGING PIPELINE` at `<= -10pp` under high vol).
