# Stock Monitor (`v4`) — Execution Triggers, Volatility, Factor Beta, Options Greeks & Trade Expression Spec

**Document Version:** `4.0`  
**Effective Date:** `2026-12-28`  
**Status:** Normative logic specification for [`compute_ohlcv_analytics`](../../../scripts/monitors/monitor_stock.py), [`parse_tauric_ohlcv_history`](../../../scripts/monitors/monitor_stock.py), [`parse_yahoo_chart_ohlcv`](../../../scripts/monitors/monitor_stock.py), [`fetch_yahoo_chart_ohlcv`](../../../scripts/monitors/monitor_stock.py), [`fetch_tauric_ohlcv`](../../../scripts/monitors/monitor_stock.py), [`fetch_benchmark_ohlcv_series`](../../../scripts/monitors/monitor_stock.py), [`_ols_beta_regression`](../../../scripts/monitors/monitor_stock.py), [`compute_factor_beta_alpha`](../../../scripts/monitors/monitor_stock.py), [`compute_execution_metrics`](../../../scripts/monitors/monitor_stock.py), [`format_earnings_label`](../../../scripts/monitors/monitor_stock.py), [`format_tauric_calendar_label`](../../../scripts/monitors/monitor_stock.py), [`resolve_earnings_event`](../../../scripts/monitors/monitor_stock.py), [`fetch_options_flow`](../../../scripts/monitors/monitor_stock.py), [`parse_tauric_options_chain_greeks`](../../../scripts/monitors/monitor_stock.py), [`parse_tauric_options_positioning`](../../../scripts/monitors/monitor_stock.py), [`fetch_tauric_options`](../../../scripts/monitors/monitor_stock.py), and [`recommend_stock_trade_expression`](../../../scripts/monitors/monitor_stock.py)  
**Verified By:** [`tests/python/monitors/test_monitor_stock_institutional.py`](../../../tests/python/monitors/test_monitor_stock_institutional.py) (`test_wave2_execution_dma_ohlcv_earnings_and_options_guards`, `test_v4_factor_beta_yahoo_ohlcv_and_options_greeks`, `test_v4_trade_expression_selector`)

---

## 1. Single Purpose

This spec governs **single-stock quantitative execution, factor-risk decomposition, volatility, options microstructure, and deterministic trade-expression rules**: exact `20/50/200-DMA` triggers and trigger-cliffs, close-to-close realized volatility and overnight gap share (Tauric 260D OHLCV primary + `$0` Yahoo Chart JSON fallback) vs. labeled Parkinson range fallback, **60D OLS factor beta, `R²`, idiosyncratic alpha `z-score` & pair-hedge ratio**, `VRP`, `1σ` weekly vs. binary earnings move, US-Eastern earnings countdown, options flow staleness/liquidity/walls + **Tauric near-expiry contract Greeks (`25Δ` Put–Call IV skew, unsigned `OI-GEX`, front/next IV term ratio, ATM straddle & bid-ask liquidity)**, thin-tape guard, and **deterministic PM Trade Expression** guidance.

It is intentionally separate from:
- **Fundamental valuation, XBRL cash quality & peer comps** (`docs/specs/stock/fundamentals-peers.md`).
- **PM sizing scorecard assembly** (`docs/specs/stock/scorecard.md`), which consumes `exec_m`, `factor_beta`, `earnings_info`, and `options_flow` as read-only inputs.

---

## 2. Close-to-Close OHLCV Analytics (`compute_ohlcv_analytics`, Tauric `/history` & `$0` Yahoo Chart Fallback)

1. **Primary (`TAURIC_API_KEY` set):** `fetch_tauric_ohlcv(ticker, api_key, feed_states)` fetches `/v1/securities/{sym}/history?interval=1d&limit=260` (`source="Tauric"`).
2. **`$0` Fallback (`allow_yahoo_fallback=True`):** When `TAURIC_API_KEY` is unset or Tauric `/history` fails, `fetch_yahoo_chart_ohlcv(symbol, range_str="1y")` fetches Yahoo Finance v8 chart JSON from `query1.finance.yahoo.com` (falling back to `query2.finance.yahoo.com`) using `YAHOO_BROWSER_UA` (`source="YahooChart"`, scaling `OHLC` by `adjclose / close` for split/dividend adjustment). If both hosts fail, `compute_execution_metrics` degrades seamlessly to Finviz Parkinson RV.
3. **Computed Analytics (`compute_ohlcv_analytics`):**
   - Validates chronological daily bars with positive `close` and emits `close_series: list[tuple[str, float]]` for downstream OLS factor regression.
   - **Zero-Mean Annualized RMS Realized Volatility:** $\text{RV}_N = \sqrt{\frac{252}{N} \sum_{i=1}^{N} (\ln(C_i / C_{i-1}))^2} \times 100$ for `rv_5d`, `rv_10d`, `rv_21d`, `rv_63d`.
   - **Overnight Gap Share (`gap_vol_ratio`):** $\text{RV}_{\text{gap},21} / \text{RV}_{21}$ using $\ln(O_i / C_{i-1})$ over the trailing 21 sessions (flags gap-dominated risk when `>= 0.65`).
   - **Exact Simple Moving Averages:** `dma20`, `dma50`, `dma200` directly from settled closes.
   - **True Range `ATR(14)`:** Average of $\max(H_i - L_i, |H_i - C_{i-1}|, |L_i - C_{i-1}|)$ over trailing 14 sessions.
   - **Exact Trailing Returns:** `perf_1w` (`5` sessions), `perf_1m` (`21` sessions), `perf_ytd` (vs. last close of prior calendar year).

---

## 3. DMA Triggers, Cross-Feed Consistency, Volatility & Factor Risk

### 3.1 Cross-Feed DMA Consistency Rule (`compute_execution_metrics`)
- **Priority 1:** Use exact `dma20`, `dma50`, `dma200` from `tauric_ohlcv` (Tauric or `$0` Yahoo Chart) when available.
- **Priority 2 (Finviz Fallback):** Back-solve `DMA = finviz_px / (1 + sma_pct / 100)` using `finviz_px` whenever positive (avoiding Finnhub/Finviz timestamp mismatch).
- Current distances `dist_dma{20,50,200}_pct` are computed consistently against canonical `spot_px`: `((spot_px / dma) - 1.0) * 100.0`.

### 3.2 Trigger-Cliff & ATR Framing (Tier C Heuristics)
- **Trigger-Cliff Window (`±2.0%` around `50D` or `200D`):**
  - `0.0 <= dist <= 2.0`: `cliff_support`
  - `-2.0 <= dist < 0.0`: `cliff_breach`
- **ATR Distance:** `dist_dma50_atr = (spot_px - dma50) / atr_14` when `atr_14 > 0`.

### 3.3 Realized Vol, Live ATM IV Fallback, VRP & `1σ` Weekly Move
- **RV Hierarchy:**
  1. `tauric_ohlcv["rv_21d"]` → `rv_1m`, `rv_source = "C2C 21D"` (plus `rv_1w`, `gap_vol_ratio`).
  2. Finviz `Volatility` monthly range (`vol_parts[1] * 0.60 * sqrt(252)`) → `rv_1m`, `rv_source = "Parkinson est."`.
- **IV Hierarchy (`v4` fallback):**
  1. OptionCharts `iv_30d` when fresh (`opt_stale != "true"`).
  2. Fallback to Tauric `next_atm_iv_pct` (or `front_atm_iv_pct`) when OptionCharts IV is missing or stale (`> 5d`), tagged `iv_source = "Tauric ATM"`.
- **VRP (`iv_30d - rv_1m`):** `<= -5.0` → `"Options cheap vs RV"`; `>= +10.0` → `"Options rich vs RV"`; else `"Fairly priced vs RV"`.
- **`1σ` 1W Move:** `eff_vol = max(iv_30d, rv_1m)` across positive values; `wk_pct = eff_vol / sqrt(52)`, `wk_usd = spot_px * (wk_pct / 100)` with `wk_move_basis = "RV"` when `rv_1m > iv_30d` (or `iv_30d` missing), else `"IV"`, plus binary event caveat when `upcoming_binary` is `True`. `out["iv_stale"] = (iv_src == "OptionCharts (stale)")`.

### 3.4 Thin-Tape Liquidity Guard (with Dollar-Volume Check)
- Parse `rel_vol = _parse_float(pos.get("Rel Volume"))` (OHLCV `rel_vol` fallback) and `avg_vol = _parse_human_number(pos.get("Avg Volume"))` (OHLCV `avg_vol_20d` fallback). When `rel_vol < 0.65`, compute `est_dollar_vol = px * avg_vol * rel_vol` when available:
  - `>= $1B/d` → `tape_regime = "light_session_megacap"`, `thin_tape = False` (`LIGHT SESSION VOLUME`, informational only).
  - `$250M–$1B/d` → `tape_regime = "light_tape"`, `thin_tape = False` (`LIGHT TAPE`, informational only).
  - `< $250M/d` **or** unknown `Avg Volume` → `tape_regime = "thin_tape"`, `thin_tape = True`, display `⚠️ (thin tape <0.65x)`, and propagate `THIN TAPE` to `Desk Alerts` (0 pt penalty).

### 3.5 Trailing 60D OLS Factor Beta, `R²`, Idiosyncratic Alpha & Pair-Hedge Ratio (`_ols_beta_regression`, `compute_factor_beta_alpha`)
For every ticker with `>= 21` overlapping daily close bars against `SPY` and its profile's `factor_benchmark` (`NBIS` → `SMH`, `BE`/`EROC` → `GRID`, `RKT` → `XLF`, default → `QQQ`):
1. Align overlapping trading dates, take trailing `min(60, n_pairs)` simple daily return pairs $(r_{b,t}, r_{s,t})$ (minimum `20` pairs).
2. Compute Tier A OLS parameters:
   $$\beta = \frac{\sum (r_{b,t} - \bar r_b)(r_{s,t} - \bar r_s)}{\sum (r_{b,t} - \bar r_b)^2}, \qquad \alpha = \bar r_s - \beta \bar r_b, \qquad R^2 = \text{clip}_{[0,1]}\!\left(\frac{\text{Cov}^2}{\text{Var}_b \cdot \text{Var}_s}\right)$$
3. Compute residual volatility with `n - 2` degrees of freedom and idiosyncratic shocks:
   $$e_t = r_{s,t} - (\alpha + \beta r_{b,t}), \qquad \sigma_{\text{idio}} = \sqrt{\frac{\sum e_t^2}{\max(1, n - 2)}}$$
   - `idio_1d_pct = e[-1] * 100`, `idio_z_1d = e[-1] / sigma_idio`
   - `idio_5d_pct = sum(e[-5:]) * 100`, `idio_z_5d = sum(e[-5:]) / (sigma_idio * sqrt(5))`
   - `idio_vol_ann_pct = sigma_idio * sqrt(252) * 100`
4. **Dollar-Neutral Pair Hedge Notional (`hedge_per_100`, capped at `1.50×`):**
   - When `r2 >= 0.25` and `beta > 0`: `hedge_per_100_raw = round(beta * 100)`, `hedge_per_100 = min(150, hedge_per_100_raw)`, `hedge_capped = (hedge_per_100_raw > 150)`.
   - When `r2 < 0.25` (e.g., `RKT` vs `XLF` at `R² = 14%`): `hedge_per_100 = None` — **suppress false pair-hedge sizing** when factor explanatory power is weak!
5. **Primary Factor Selection:** Prefer the theme ETF (`SMH`/`GRID`/`XLF`) unless `SPY` beats theme `R²` by `> 0.10`.
6. **Same-Day Benchmark Caching:** `fetch_benchmark_ohlcv_series` caches `SPY` and theme ETF close series per day in `/tmp/dmm_stock_cache_<date>.json` (Tauric primary, Yahoo Chart `$0` fallback).

---

## 4. US-Eastern Earnings Countdown (`resolve_earnings_event`)

All earnings countdowns **MUST** be evaluated against `us_market_date(now_utc)` (`America/New_York`), never `now_hkt.date()`.

| `delta = (earnings_date - mkt_date).days` | Rendered Tag | `upcoming_binary` |
| :--- | :--- | :---: |
| `delta < -1` | `_(past — awaiting next date)_` | `False` |
| `delta == -1` | `_(reported yesterday — post-earnings reaction)_` | `False` |
| `delta == 0` | `⚠️ _(earnings today)_` | `True` |
| `1 <= delta <= 14` | `⚠️ _(upcoming binary event in {delta}d)_` | `True` |
| `delta > 14` | `_(in {delta}d)_` | `False` |

---

## 5. Options Flow Hygiene, OI Walls & Near-Expiry Contract Greeks

### 5.1 OptionCharts Hygiene (`fetch_options_flow`)
- **Date Staleness (`> 5d`):** Sets `opt_stale = "true"` and marks `optioncharts_flow` `degraded`.
- **Illiquid Options Floor (`< 1,000` contracts):** Sets `opt_illiquid = "true"`, flags `⚠️ (thin options tape <1k)`, and marks `optioncharts_flow` `degraded`.
- **Unverified Options Guard (`v4.3`):** `_compute_stock_analytics_bundle` sets `opt_unverified = "true"` when neither OptionCharts `opt_volume` nor Tauric spread/`total_vol >= 1000` is available.
- **OI Ratio & Zero IV-Rank Sanity Flag:** Computes `oi_vs_30d_ratio = total_oi / avg_oi_30d` and annotates `iv_rank == 0` when `iv_30d >= 35%`.

### 5.2 Tauric Options Breakdown (`parse_tauric_options_positioning`)
- Fetches `/v1/securities/{sym}/options/breakdown`, `?by=expiry&limit=10`, and `?by=strike&sort=open_interest&limit=30`.
- Extracts Call Wall (`[0.98S, 1.20S]`), Put Wall (`[0.80S, 1.02S]`), nearest-expiry Max Pain, nearest-expiry volume share, and wall/Max-Pain pin proximity notes (`<= 3.0%` of spot).
- Exposes `next_atm_ba_pct` and `exec_atm_ba_pct` (preferring ~30D `g_next` over front-expiry `g_front`).

### 5.3 Tauric Near-Expiry Contract Greeks (`parse_tauric_options_chain_greeks`, `v4.0`)
- **Zero-Waste Gating:** `fetch_tauric_options` fetches `/v1/securities/{sym}/options?expiry={exp}&limit=100` for the nearest `2` expiries (`nearest_expiry`, `next_expiry`) **ONLY** when `/options/breakdown` succeeds (incurring `0` extra API credits on unsupported tickers like `NBIS` and `EROC`).
- **Extracted Surface & Microstructure Metrics:**
  - **ATM IV (`atm_iv_pct`):** Mean of nearest-to-spot Call and Put implied volatility (`× 100`).
  - **Front/Next IV Term Structure (`iv_term_ratio = front_iv / next_iv`):** `>= 1.15` labels `backwardation` (event kink), `<= 0.95` labels `contango`, else `flat`.
  - **25-Delta Put–Call IV Skew (`skew_25d_pts`):** $(\text{IV}_{P,25\Delta} - \text{IV}_{C,25\Delta}) \times 100$ (preferring 2nd expiry to minimize expiry-pin noise; requires matched contract deltas within `±0.15` of `±0.25`). Positive `>= +4 pts` = `put-bid`; negative `<= -3 pts` = `call-bid` (upside squeeze demand); else `balanced`.
  - **Unsigned Near-Expiry OI-GEX (`oi_gex_m`, `$M/1%`):** Sum across nearest 2 expiries of $\sum \Gamma_i \cdot \text{OI}_i \cdot M_i \cdot S^2 \cdot 0.01 / 10^6$. **MUST** always be explicitly labeled **Unsigned** (never confused with signed dealer inventory).
  - **Front ATM Straddle Implied Move (`front_straddle_pct` & `front_dte`):** $((C_{\text{mid}} + P_{\text{mid}}) / S) \times 100$ plus calendar days from `session_date` to `nearest_expiry`.
  - **ATM Bid-Ask Liquidity (`front_atm_ba_pct` / `exec_atm_ba_pct`):** Only computes mid/spread when `bid > 0 and ask > 0 and ask >= bid` (ignoring zero-bid stale quotes); mean of $(\text{ask} - \text{bid}) / \text{mid} \times 100$ across ATM call & put; flags `⚠️` when `>= 12.0%`.

### 5.4 Variance-Stripped Earnings-Implied Move & Post-Earnings Asymmetry (`v4.4`, `0` Scorecard Points)
Implemented in Layer 0 [`scripts/common/core_analysis/valuation_earnings.py`](../../../scripts/common/core_analysis/valuation_earnings.py) (`strip_baseline_straddle_variance`, `compute_post_earnings_asymmetry`) and wired via `compute_earnings_move_diagnostics`:
- **Baseline Diffusive Variance Stripping:** Removes `N_non_earn` diffusive trading days (`td_total = max(1, dte)` for `dte <= 2`, else `max(1, dte * 252 / 365)`) from the multi-day front ATM straddle using ATM straddle-to-sigma scaling ($\sqrt{2/\pi}$):
  $$\text{earnings\_implied\_pct} = \sqrt{\max\left(0,\; \text{front\_straddle\_pct}^2 - N_{\text{non-earn}} \cdot \frac{2}{\pi} \cdot \frac{\text{RV}_{1\text{M}}^2}{252}\right)}$$
  Flags `baseline_dominates=True` whenever non-earnings diffusive variance exceeds total straddle variance (preventing fabricated event moves on far-dated expiries).
- **Pre-Earnings Rendering:** When `0 <= days_to_earnings <= 14` and `front_dte >= days_to_earnings`, annotates `Front Straddle ±X% (YDTE) → Var-Stripped Earnings ±E% (S% event var)` inline in `Options OI & IV`.
- **Post-Earnings Realized vs. Implied Asymmetry:** Within `-3..0` days of earnings (or `"reported yesterday"`), reads the latest pre-event `front_straddle_pct` / `front_dte` / `rv_1m_pct` row (`1..5` calendar days prior) from `stocks-history.csv`, strips diffusive variance, and scores `|realized_1d_pct| / effective_implied_pct` into `UPSIDE BREAKOUT (>1.5x implied)`, `DOWNSIDE GAP SHOCK (>1.5x implied)`, `CONTAINED / VOL CRUSH (<0.65x implied)`, or `IN-LINE WITH PRICING`.

---

## 6. Deterministic PM Trade / Options Expression Selector (`recommend_stock_trade_expression`, `v4.3`)

Rendered in header line `> **Trade Expression:** ...` using strict priority order (appending `Pair hedge: ~$X <ETF> per $100 notional (β=..., R²=...[, capped 1.5x][, ~XX% self-weight])` via `ETF_SELF_WEIGHT_NOTES` for `NVDA`/`AVGO` vs `SMH` whenever `factor_beta["primary"]["hedge_per_100"]` is non-null):

| Priority | Condition | Deterministic Expression |
| :-: | :--- | :--- |
| **1** | `opt_illiquid` (`< 1,000` vol) **OR** `exec_atm_ba_pct >= 12.0%` **OR** (`(opt_unverified or iv_stale)` and `ba_pct is None`) | `Cash delta only (<reason> — avoid multi-leg options slippage)` *(liquidity/verification veto overrides options ideas)* |
| **2** | `"NO NEW ADDS"` in `sizing_directive` | If `VRP <= -5%` & `IVR <= 30` & `iv30 < 100%`: protective puts / put spreads are cheap; elif `VRP >= +10%`: collar / OTM call overwrite; else hold reduced/hedged until macro/trend veto clears |
| **3** | `is_defensive` (`QUARTER WEIGHT` / `DOWNTREND`) | Defensive hold/trim or protective puts / collars — **prohibits speculative long call recommendations** |
| **4** | `earnings_inside_window == True` (`0–14d`) | `Binary earnings (<14d) — defined-risk vertical spreads only; avoid naked short vol or oversized cash delta` |
| **5** | `SI >= 25%` **AND** `skew_25d_pts <= -3.0` | `Upside call-skew bid + SI — avoid naked short calls; use defined-risk call spreads` |
| **6** | `VRP <= -5%` & `IVR <= 30` & `iv30 < 100%` | `Options cheap vs RV — favor defined-risk call spreads / stock-replacement calls over cash sizing` |
| **7** | `VRP >= +10%` | `Vol rich vs RV — finance longs via call spreads or covered-call overwrites` |
| **8** | `iv30 >= 100%` | `Extreme vol — vol-budget half-weight cash or capped vertical spreads; no unhedged leverage` |
| **9** | Default | `Balanced vol — execute scaled cash delta against DMA triggers` |

---

## 7. Mandatory Logic Audit Invariants & Test Traceability

| ID | Invariant | Enforcing Unit Test (`tests/python/monitors/test_monitor_stock_institutional.py`) |
| :--- | :--- | :--- |
| **INV-EX-1** | **Cross-Feed DMA Consistency:** When Finnhub `price=105.0` while Finviz `Price=100.0` and `SMA50=-20.0%`, `dma50 = 100.0 / 0.80 = 125.00`, and `dist_dma50_pct = -16.0%`. | `test_wave2_execution_dma_ohlcv_earnings_and_options_guards` |
| **INV-EX-2** | **OHLCV Close-to-Close Priority & Gap Share:** When `tauric_ohlcv` (Tauric or `$0` Yahoo Chart) is supplied, `compute_execution_metrics` uses exact `rv_21d` (`rv_source="C2C 21D"`), `dma20/50/200`, and surfaces `gap_vol_ratio`. | `test_wave2_execution_dma_ohlcv_earnings_and_options_guards`, `test_v4_factor_beta_yahoo_ohlcv_and_options_greeks` |
| **INV-EX-3** | **Earnings `delta == -1` Boundary:** Both `format_earnings_label` and `format_tauric_calendar_label` render `reported yesterday — post-earnings reaction` when `delta == -1` and `upcoming_binary=True` for `0 <= delta <= 14`. | `test_wave2_execution_dma_ohlcv_earnings_and_options_guards` |
| **INV-EX-4** | **Trigger-Cliff & Thin-Tape Guards:** `SMA50 = +1.2%` fires `cliff_support`; `SMA200 = -1.1%` fires `cliff_breach`; `Rel Volume = 0.21` fires `thin_tape=True`. | `test_wave2_execution_dma_ohlcv_earnings_and_options_guards` |
| **INV-EX-5** | **Options Liquidity & Staleness Guards:** `opt_volume = "343"` flags `opt_illiquid`, `opt_date` `> 5d` flags `opt_stale`, and `total_oi/avg_oi_30d` computes `oi_vs_30d_ratio`. | `test_wave2_execution_dma_ohlcv_earnings_and_options_guards` |
| **INV-EX-6** | **Tauric Options Breakdown & Near-Expiry Greeks (`v4`):** `parse_tauric_options_chain_greeks` + `parse_tauric_options_positioning` compute exact `25Δ` skew, unsigned `OI-GEX`, IV term ratio, ATM straddle & `front_dte`, bid-ask spread, pin notes, and supply Tauric ATM IV fallback when OptionCharts IV is missing/stale. | `test_wave2_execution_dma_ohlcv_earnings_and_options_guards`, `test_v4_factor_beta_yahoo_ohlcv_and_options_greeks` |
| **INV-EX-7** | **60D OLS Factor Beta & `R² >= 0.25` Hedge Gate (`v4`):** `_ols_beta_regression` + `compute_factor_beta_alpha` return exact `β`, `R²`, `idio_z_1d`, and `hedge_per_100` for high-`R²` series while returning `hedge_per_100=None` when `R² < 0.25`. | `test_v4_factor_beta_yahoo_ohlcv_and_options_greeks` |
| **INV-EX-8** | **Deterministic Trade Expression Liquidity Veto (`v4`):** Illiquid options (`<1k` contracts) or wide ATM spread (`>=12%`) unconditionally force `Cash delta only`, overriding cheap/rich VRP or binary options structures while still appending valid pair-hedge ratios. | `test_v4_trade_expression_selector` |
| **INV-EX-9** | **Pre-L1/L2 Vol-Budget Weight Guide (`compute_pm_weight_guidance`):** Emits `> **Vol-Budget Weight Guide (pre-L1/L2):**` (`W_vol`, `Target`, `core hold cap` on `NO NEW ADDS`, `Starter ≤`, `Drift band ±`, or missing-vol fail-safe) in `build_markdown` and preserves it in `format_webhook_summary`. | `test_p2_pm_weight_guidance_and_banner` |
| **INV-EX-10** | **Variance-Stripped Earnings Move & Post-Earnings Asymmetry (`v4.4`):** `strip_baseline_straddle_variance` removes diffusive `RV` variance cleanly (and flags `baseline_dominates` when diffusive variance exceeds straddle variance); `compute_earnings_move_diagnostics` persists `front_straddle_pct`/`front_dte` and scores post-earnings realized-vs-implied asymmetry. | `tests/python/test_core_analysis_valuation_earnings.py`, `test_phase4_earnings_straddle_persistence_and_63d_quadrant` |
