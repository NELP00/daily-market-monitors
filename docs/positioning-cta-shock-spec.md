# CTA Trend, Trigger-Cliff & 1-Week Shock Matrix Specification

**Status:** Normative logic specification for [`compute_cta_metrics`](../scripts/monitor_positioning.py), [`compute_weighted_cta_score`](../scripts/monitor_positioning.py), and [`compute_cta_shock_matrix`](../scripts/monitor_positioning.py)  
**Verified By:** [`tests/test_monitor_positioning.py`](../tests/test_monitor_positioning.py)  
**Consumer Contract:** [`web/server.js`](../web/server.js) extracts `ctaScore` via `/Composite Score\s+\*\*([+-]?\d+)\s*\/\s*100\*\*/`.

---

## 1. Single Purpose

This spec governs **systematic CTA equity trend scoring, directional DMA trigger-cliff detection, and 1-week equity shock simulation** across `SPY` (50%), `QQQ` (35%), and `IWM` (15%).

It is intentionally separate from:
- **Headline Regime Classification** (`docs/positioning-regime-spec.md`), which consumes `weighted_cta` and downside `has_trigger_cliff`.
- **PM Book Directive Scorecard** (`docs/positioning-scorecard-spec.md`), which consumes `weighted_cta`, `has_cliff`, and `-1.5%` `shock_down15_delta`.

---

## 2. Per-ETF CTA Metrics (`compute_cta_metrics(pos)`)

### 2.1 Implied DMA Trigger Levels

Given spot `Price` (`px > 0`) and Finviz percentage distance `SMAk` (`sma_k`, where `+2.46%` means spot is `2.46%` above the `k`-day moving average):

$$\text{dma}_k = \frac{\text{px}}{1 + \text{sma}_k / 100}$$

Valid iff `px is not None and px > 0 and sma_k is not None and (1 + sma_k / 100) > 0`; otherwise `None`.

### 2.2 Per-ETF CTA Trend Score (`cta_score_raw`, `cta_score`)

| Moving Average | Weight ($w_k$) | Saturated Signal $\text{sig}(\text{sma}_k)$ |
| :---: | :---: | :--- |
| `20D` (`SMA20`) | `25.0` | `max(-1.0, min(1.0, sma20 / 5.0))` |
| `50D` (`SMA50`) | `35.0` | `max(-1.0, min(1.0, sma50 / 5.0))` |
| `200D` (`SMA200`) | `40.0` | `max(-1.0, min(1.0, sma200 / 5.0))` |

- `cta_score_raw = (sum(sig_k * w_k) / sum(w_k)) * 100.0` over available non-`None` MAs (`0.0` if all three MAs are `None`).
- `cta_score = int(round(cta_score_raw))` (strictly in `[-100, +100]`).
- Downstream aggregators (`compute_weighted_cta_score` and `compute_cta_shock_matrix`) **MUST** use unrounded `cta_score_raw` before final integer rounding so `Flat (0.0%)` never suffers double-rounding `±1` drift.

### 2.3 Directional Trigger-Cliff Detection (Downside vs. Upside)

Proximity to 50D/200D moving averages is **directional** — an ETF already trading below its 200D is at a bullish *reclaim* level, **not** a bearish sell cliff:

- **Downside Sell Cliff (`sell_cliff_flags`, aliased as `cliff_flags`):**
  `sma_k is not None and 0.0 <= sma_k <= 1.5` for `k in (50, 200)`.
  Spot sits at or just above support (`0%` to `+1.5%`), creating asymmetric downside selling convexity on a routine pullback.
- **Upside Reclaim Cliff (`reclaim_cliff_flags`):**
  `sma_k is not None and -1.5 <= sma_k < 0.0` for `k in (50, 200)`.
  Spot sits just below resistance (`-1.5%` to `0%`), creating short-covering / re-entry convexity on a rally.
- Only `sell_cliff_flags` (`cliff_flags`) on `SPY` or `QQQ` may set `has_trigger_cliff = True` for `FRAGILE / TRIGGER CLIFF` and Scorecard Signal 5.

### 2.4 Parkinson Realized-Vol Proxy (`rv_1w_est`, `rv_1m_est`)

Finviz `Volatility` reports `"weekly_daily_range% monthly_daily_range%"`. Convert daily high-low range to annualized close-to-close volatility via the Parkinson approximation (`0.60 ≈ 1 / (2 * sqrt(ln 2))`):

$$\text{RV}_{\text{ann}} = \text{round}(\text{range\_pct} \times 0.60 \times \sqrt{252},\ 1)$$

- Token 0 (`> 0`) → `rv_1w_est`; Token 1 (`> 0`) → `rv_1m_est`.
- If a token is missing, non-numeric, or `<= 0`, return `None` (never fabricate `rv_1m_est` from `rv_1w_est`).

---

## 3. Composite Equity CTA Score (`compute_weighted_cta_score(cta_rows)`)

- Filter `cta_rows` to `ticker in ("SPY", "QQQ", "IWM")` (ignoring non-equity assets like `TLT`, `GLD`, `UUP`, `HYG`).
- Weights (`CTA_EQUITY_WEIGHTS`): `SPY = 0.50`, `QQQ = 0.35`, `IWM = 0.15` (renormalized over available equity tickers).
- Read unrounded `cta_score_raw` (falling back to `float(cta_score)` for synthetic fixtures):
  - `eq_avg = int(round(mean(raw_scores)))`
  - `w_avg = int(round(sum(raw_i * w_i) / sum(w_i)))`
- Empty equity set returns `(0, 0)`.

---

## 4. 1-Week Equity Shock Matrix (`compute_cta_shock_matrix(cta_rows)`)

Simulates 4 fixed spot shocks across `SPY`, `QQQ`, and `IWM`:

| Scenario Label | Spot Shock |
| :--- | :---: |
| `+2.0% Rally` | `+0.020` |
| `Flat (0.0%)` | `0.000` |
| `-1.5% Pullback` | `-0.015` |
| `-3.0% Air-Pocket` | `-0.030` |

For each ETF with valid `price > 0` and trigger `lvl > 0`:
1. `sim_px = price * (1.0 + shock)`
2. `dist_pct = ((sim_px / lvl) - 1.0) * 100.0`
3. Compute simulated unrounded score using the exact Section 2.2 formula, aggregate `comp` and `w_comp` via Section 3, and compute `delta_score = comp - base_eq`, `weighted_delta = w_comp - base_w`.
4. **DMA Flip Detection (50D & 200D, `shock != 0.0`):**
   - `cur_dist >= 0 and dist_pct < 0` → `"{ticker} breaks {dma_label}"`
   - `cur_dist < 0 and dist_pct >= 0` → `"{ticker} reclaims {dma_label}"`
   - Track **all** equity flips (`SPY`, `QQQ`, `IWM`) in `flips` for visibility; distinguish **major flips** (`SPY`, `QQQ`) for the severe flow override below.

### Implied Flow Classification (Strict Top-to-Bottom)

| Priority | Condition | Implied Flow Label |
| :---: | :--- | :--- |
| **1** | `shock == 0.0` **OR** `abs(w_delta) <= 4` | `Minimal Marginal CTA Turnover (Hold)` |
| **2** | `w_delta >= 18` **OR** (`w_delta >= 10` AND any `SPY`/`QQQ` `"reclaims"` flip) | `CTA Buying / Short-Covering Acceleration` |
| **3** | `w_delta > 4` | `Modest CTA Re-Risking Bid` |
| **4** | `w_delta <= -20` **OR** any `SPY`/`QQQ` `"breaks 50D"` / `"breaks 200D"` flip | `Broad CTA Selling / Cliff De-risking` |
| **5** | Otherwise | `Moderate CTA Supply` |

---

## 5. Mandatory Logic Audit Invariants (Enforced by Unit Tests)

1. **Zero-Drift Flat Invariant:** On `Flat (0.0%)`, `delta_score == 0`, `weighted_delta == 0`, and `flow == "Minimal Marginal CTA Turnover (Hold)"` for *any* valid combination of `SPY`/`QQQ`/`IWM` fractional DMA distances (no int-vs-float rounding drift).
2. **Directional Cliff Invariant:** `SMA50 = +0.50%` sets `sell_cliff_flags` (and `cliff_flags`) only; `SMA50 = -0.50%` sets `reclaim_cliff_flags` only and leaves `cliff_flags` empty.
3. **Score Saturation & Bounds:** Extreme `±50%` distances saturate cleanly at `+100` / `-100`; missing MAs never divide by zero.
4. **Shock Monotonicity:** Across `["+2.0% Rally", "Flat (0.0%)", "-1.5% Pullback", "-3.0% Air-Pocket"]`, `weighted_score` is monotonically non-increasing (`s(+2%) >= s(0%) >= s(-1.5%) >= s(-3%)`).
5. **`IWM` Flip Visibility:** An `IWM` 50D/200D break or reclaim appears in `flips` rather than being silently dropped.
6. **Non-Equity Exclusion:** Passing `TLT`/`GLD` rows alongside `SPY`/`QQQ`/`IWM` does not alter `compute_weighted_cta_score` or `compute_cta_shock_matrix`.
