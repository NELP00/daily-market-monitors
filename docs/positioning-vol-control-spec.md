# Vol-Control Allocation, Breakeven & Marginal Flow Specification

**Status:** Normative logic specification for [`compute_vol_control_allocation`](../scripts/monitor_positioning.py), [`compute_vol_control_details`](../scripts/monitor_positioning.py), and [`compute_vol_control_flow`](../scripts/monitor_positioning.py)  
**Verified By:** [`tests/test_monitor_positioning.py`](../tests/test_monitor_positioning.py)

---

## 1. Single Purpose

This spec governs **10%-target Volatility-Control fund exposure modeling** — estimating current blended equity allocation, variance-weighted 5-session marginal allocation shift, daily SPY realized-vol breakeven move, and mechanical buying vs. forced selling flow direction.

It is intentionally separate from:
- **PM Book Directive Scorecard** (`docs/positioning-scorecard-spec.md`), which consumes `vol_ctrl_flow` (Signal 6 & `forced_unwind` circuit breaker) and `delta_5d_pp`.
- **Headline Regime Classification** (`docs/positioning-regime-spec.md`), which consumes `vol_ctrl_alloc` (`CROWDED / AIR-POCKET`) and `vol_ctrl_flow` (`MECHANICAL FLUSH`).

---

## 2. Blended Allocation (`compute_vol_control_allocation`)

Given `vix` (CBOE VIX close, annualized %), `rv_1m_est` (estimated 1-month SPY realized vol, annualized %), and `target_vol` (default `10.0%`):

- All checks **MUST** test `val is not None and val > 0` explicitly (never truthiness).
- If `target_vol <= 0`, return `None`.

| Available Inputs | Effective Vol (`eff_vol`) | `vol_source` |
| :--- | :--- | :--- |
| `rv_1m_est > 0` **AND** `vix > 0` | `0.70 * rv_1m_est + 0.30 * vix` | `"blended_rv_vix"` |
| `rv_1m_est > 0` only (`vix` missing/non-positive) | `rv_1m_est` | `"rv_only"` |
| `vix > 0` only (`rv_1m_est` missing/non-positive) | `vix` | `"vix_fallback"` |
| Neither positive | `None` | `"unavailable"` |

$$\text{alloc} = \text{round}\!\left(\min\!\left(150.0,\ \frac{\text{target\_vol}}{\text{eff\_vol}} \times 100.0\right),\ 1\right)$$

- Strictly bounded in `(0.0, 150.0]` when valid; `None` when unavailable.

---

## 3. Variance-Weighted 5-Day Projection & Breakeven (`compute_vol_control_details`)

### 3.1 Avoiding $1/\sigma$ Convexity Overstatement

Because target-vol allocation $\text{alloc}(\sigma) \propto 1/\sigma$ is convex, linearly interpolating between today's allocation and steady-state `rv_1w` allocation overstates 5-day mechanical buying during sharp vol compression.

Instead, when both `rv_1w > 0` and `rv_1m > 0`, project the **5-session-ahead 21-day realized volatility** in variance space (16 sessions retained at `rv_1m`, 5 new sessions realized at `rv_1w`):

$$\text{rv}_{1m,+5d} = \sqrt{\frac{16 \cdot \text{rv}_{1m}^2 + 5 \cdot \text{rv}_{1w}^2}{21}}$$

Then evaluate the allocation function at `rv_1m_5d`:
- `alloc_5d = compute_vol_control_allocation(vix, rv_1m_5d, target_vol=target_vol)`
- `delta_5d_pp = round(alloc_5d - blended, 1)` (respecting the `150.0%` leverage cap naturally)

### 3.2 Output Fields

| Key | Definition | Missing (`None`) Policy |
| :--- | :--- | :--- |
| `blended_alloc` | `compute_vol_control_allocation(vix, rv_1m, target_vol)` | `None` if both `vix` and `rv_1m` invalid |
| `fast_alloc` | `round(min(150.0, (target_vol / rv_1m) * 100.0), 1)` | `None` if `rv_1m` missing or `<= 0` |
| `projected_alloc` | Steady-state `compute_vol_control_allocation(vix, rv_1w, target_vol)` | `None` if `rv_1w` missing or `<= 0` |
| `alloc_5d` | Variance-weighted 5-session-ahead blended allocation | `None` if `rv_1w` or `rv_1m` invalid |
| `delta_5d_pp` | `round(alloc_5d - blended_alloc, 1)` | `None` if `alloc_5d` or `blended_alloc` is `None` |
| `breakeven_daily_pct` | `round(rv_1m / sqrt(252), 2)` — daily SPY close-to-close move above which 1M RV expands | `None` if `rv_1m` missing or `<= 0` |
| `vol_source` | `"blended_rv_vix"`, `"rv_only"`, `"vix_fallback"`, or `"unavailable"` | Always populated string for provenance |

---

## 4. Marginal Flow Classification (`compute_vol_control_flow`)

Strict top-to-bottom precedence:

| Priority | Exact Condition | Flow Label |
| :---: | :--- | :--- |
| **1** | `vix_ratio is not None and vix_ratio >= 1.00` | `FORCED SELLING` *(aligned with Scorecard `forced_unwind` and Regime `MECHANICAL FLUSH`)* |
| **2** | `rv_1w is not None and rv_1w > 0 and rv_1m is not None and rv_1m > 0` AND `rv_1w / rv_1m <= 0.85` | `MECHANICAL BUYING` |
| **3** | `rv_1w is not None and rv_1w > 0 and rv_1m is not None and rv_1m > 0` AND `rv_1w / rv_1m >= 1.15` | `FORCED SELLING` |
| **4** | Otherwise | `NEUTRAL` |

---

## 5. Mandatory Logic Audit Invariants (Enforced by Unit Tests)

1. **Cap & Non-Positive Guard:** Extremely low vol (`2.0%`) caps strictly at `150.0%`; `0.0`, negative vol, or `None` returns `None` (never `ZeroDivisionError`).
2. **Variance-Space Convexity Bound:** When `rv_1w < rv_1m` (vol compression, uncapped), variance-weighted `delta_5d_pp` is strictly positive and strictly smaller than naive linear allocation interpolation `(projected_alloc - blended_alloc) * (5 / 21)`.
3. **Explicit Fallback Provenance:** When `rv_1m` is `None` and `vix > 0`, `vol_source == "vix_fallback"`, `blended_alloc` uses `vix`, and `fast_alloc` / `delta_5d_pp` / `breakeven_daily_pct` are `None`.
4. **Backwardation Dominance:** `vix_ratio >= 1.00` forces `FORCED SELLING` even when `rv_1w / rv_1m <= 0.85`.
5. **Monotonicity:** Increasing `rv_1m` (holding `vix` fixed) never increases `blended_alloc`; increasing `rv_1w` (holding `rv_1m` and `vix` fixed) never increases `alloc_5d` or `delta_5d_pp`.
