# Stock Monitor — Execution Triggers, Volatility, Factor Beta, Options Greeks & Trade Expression

Normative for OHLCV/beta/execution/earnings/expression helpers in [`monitor_stock.py`](../../../scripts/monitors/monitor_stock.py), options parsers in [`stock/tauric.py`](../../../scripts/monitors/stock/tauric.py), and Layer 0 [`valuation_earnings.py`](../../../scripts/common/core_analysis/valuation_earnings.py) / [`ohlcv.py`](../../../scripts/common/core_analysis/ohlcv.py). Tests: [`test_monitor_stock_institutional.py`](../../../tests/python/monitors/test_monitor_stock_institutional.py) (`test_wave2_execution_dma_ohlcv_earnings_and_options_guards`, `test_v4_factor_beta_yahoo_ohlcv_and_options_greeks`, `test_v4_trade_expression_selector`, `test_p0_p1_vetoes_caps_greeks_hysteresis_and_history_score`, `test_p2_pm_weight_guidance_and_banner`, `test_nvda_c3_dollar_volume_guard_on_thin_tape`, `test_tauric_options_expiry_totals_and_parallel_fanout`, `test_phase4_earnings_straddle_persistence_and_63d_quadrant`), [`test_core_analysis_valuation_earnings.py`](../../../tests/python/test_core_analysis_valuation_earnings.py).

## 1. Scope

Governs single-stock execution math, C2C realized vol, DMA triggers, 60D OLS factor beta/pair-hedge sizing, US-Eastern earnings countdown + variance-stripped earnings moves, options microstructure/Greeks, thin-tape liquidity guard, and deterministic `Trade Expression` selection.

## 2. Close-to-Close OHLCV Analytics (`compute_ohlcv_analytics`)

- **Source Hierarchy:** Primary = Tauric `/v1/securities/{sym}/history?interval=1d&limit=260` (`source="Tauric"`); `$0` fallback = Yahoo Chart v8 (`query1` → `query2` w/ `YAHOO_BROWSER_UA`, `source="YahooChart"`, split/div-adjusted via `adjclose / close`); final fallback = Finviz Parkinson RV.
- **Metrics (via Layer 0 `compute_ohlcv_core`):** Emits `close_series`, zero-mean annualized RMS RV $\text{RV}_N = \sqrt{\frac{252}{N}\sum (\ln(C_i/C_{i-1}))^2}\times 100$ (`5d`/`10d`/`21d`/`63d`), overnight gap share `gap_vol_ratio` ($\text{RV}_{\text{gap},21}/\text{RV}_{21}$, flags gap-dominated `>= 0.65`), exact `dma{20,50,200}`, `ATR(14)`, and `perf_{1w,1m,ytd}`.

## 3. DMA Triggers, Volatility, Liquidity & Factor Beta

### 3.1 Cross-Feed DMA Consistency (`compute_execution_metrics`)
Priority 1: exact `dma{20,50,200}` from `tauric_ohlcv` (Tauric or Yahoo Chart). Priority 2: back-solve `DMA = finviz_px / (1 + sma_pct / 100)` using `finviz_px` (preventing Finnhub/Finviz timestamp mismatch). All `dist_dma*_pct` measure against canonical `spot_px`.

### 3.2 Trigger-Cliffs & ATR Distance
- `±2.0%` around `50D`/`200D`: `0.0 <= dist <= 2.0` → `cliff_support`; `-2.0 <= dist < 0.0` → `cliff_breach`.
- `dist_dma50_atr = (spot_px - dma50) / atr_14` (`atr_14 > 0`).

### 3.3 Realized Vol, IV Fallback, VRP & `1σ` 1W Move
- **RV:** `tauric_ohlcv["rv_21d"]` (`C2C 21D`), fallback Finviz monthly range `× 0.60 × sqrt(252)` (`Parkinson est.`).
- **IV:** Fresh OptionCharts `iv_30d` (`opt_stale != "true"`), fallback Tauric `next_atm_iv_pct` / `front_atm_iv_pct` (`Tauric ATM`); `iv_stale = (iv_src == "OptionCharts (stale)")`.
- **VRP (`iv_30d - rv_1m`):** `<= -5.0` cheap; `>= +10.0` rich; else fairly priced.
- **`1σ` 1W Move:** `eff_vol = max(iv_30d, rv_1m)`; `wk_pct = eff_vol / sqrt(52)`, `wk_usd = spot_px * wk_pct / 100`, tagged `"RV"` or `"IV"` plus binary caveat if `upcoming_binary`.

### 3.4 Thin-Tape Liquidity Guard (Dollar-Volume Aware)
When `rel_vol < 0.65` (Finviz `Rel Volume` / OHLCV fallback), compute `est_dollar_vol = px * avg_vol * rel_vol`:
- `>= $1B/d` → `light_session_megacap` (`thin_tape=False`, `LIGHT SESSION VOLUME` info).
- `$250M–$1B/d` → `light_tape` (`thin_tape=False`, `LIGHT TAPE` info).
- `< $250M/d` or unknown `Avg Volume` → `thin_tape` (`thin_tape=True`, `⚠️ (thin tape <0.65x)`, `0` pt penalty).

### 3.5 Trailing 60D OLS Factor Beta, `R²`, Idiosyncratic Alpha & Pair Hedge (`_ols_beta_regression`, `compute_factor_beta_alpha`)
Aligns `>= 21` overlapping closes (`min(60, n_pairs)` simple return pairs, min `20`) against `SPY` and `factor_benchmark` (`NBIS`/`NVDA`/`AVGO` → `SMH`, `BE`/`EROC` → `GRID`, `RKT` → `XLF`, default `QQQ`; `/tmp`-cached/day):
- Tier A OLS: $\beta = \frac{\text{Cov}(r_b, r_s)}{\text{Var}(r_b)}$, $\alpha = \bar r_s - \beta \bar r_b$, $R^2 = \text{clip}_{[0,1]}(\text{Cov}^2 / (\text{Var}_b \text{Var}_s))$, residual $\sigma_{\text{idio}} = \sqrt{\sum e_t^2 / \max(1, n-2)}$ (`idio_1d_pct`, `idio_z_1d`, `idio_5d_pct`, `idio_z_5d`, `idio_vol_ann_pct`).
- **Pair Hedge (`hedge_per_100`):** If `r2 >= 0.25` and `beta > 0`, `hedge_per_100_raw = round(beta * 100)`, `hedge_per_100 = min(150, hedge_per_100_raw)` (`1.50×` cap), `hedge_capped = (hedge_per_100_raw > 150)`; else `None` (suppresses weak-`R²` hedges).
- **Primary Factor:** Theme ETF unless `SPY` beats theme `R²` by `> 0.10`. `ETF_SELF_WEIGHT_NOTES` annotates `~20% self-weight` (`NVDA`/`SMH`) and `~10% self-weight` (`AVGO`/`SMH`).

## 4. US-Eastern Earnings Countdown (`resolve_earnings_event`)

### 4.1 Countdown Table
Evaluated strictly against `us_market_date(now_utc)` (`America/New_York`):

| `delta = (earnings_date - mkt_date).days` | Tag | `upcoming_binary` |
| :--- | :--- | :---: |
| `delta < -1` | `_(past — awaiting next date)_` | `False` |
| `delta == -1` | `_(reported yesterday — post-earnings reaction)_` | `False` |
| `delta == 0` | `⚠️ _(earnings today)_` | `True` |
| `1 <= delta <= 14` | `⚠️ _(upcoming binary event in {delta}d)_` | `True` |
| `delta > 14` | `_(in {delta}d)_` | `False` |

## 5. Options Flow Hygiene, OI Walls, Contract Greeks & Earnings Move

### 5.1 OptionCharts Hygiene (`fetch_options_flow`)
Date `> 5d` sets `opt_stale="true"` (`degraded`); `< 1,000` contracts sets `opt_illiquid="true"` (`degraded`, `⚠️ (thin options tape <1k)`); missing both OptionCharts `opt_volume` and Tauric spread/`total_vol >= 1000` sets `opt_unverified="true"`. Computes `oi_vs_30d_ratio = total_oi / avg_oi_30d` and flags `iv_rank == 0` when `iv_30d >= 35%`.

### 5.2 Tauric Options Breakdown (`parse_tauric_options_positioning`)
Fetches `/options/breakdown`, `?by=expiry&limit=10`, `?by=strike&sort=open_interest&limit=30`. Extracts Call Wall (`[0.98S, 1.20S]`), Put Wall (`[0.80S, 1.02S]`), nearest-expiry Max Pain, pin proximity (`<= 3.0%`), and `exec_atm_ba_pct` (preferring ~30D `g_next` over `g_front`).

### 5.3 Tauric Near-Expiry Contract Greeks (`parse_tauric_options_chain_greeks`)
Fetches `/options?expiry={exp}&limit=100` for nearest 2 expiries **only** when `/options/breakdown` succeeds (zero wasted credits on unsupported names):
- **ATM IV** (nearest call/put mean `× 100`) and **IV Term Ratio (`front / next`):** `>= 1.15` `backwardation`, `<= 0.95` `contango`, else `flat`.
- **`25Δ` Skew (`skew_25d_pts`):** $(\text{IV}_{P,25\Delta} - \text{IV}_{C,25\Delta})\times 100$ (prefers 2nd expiry, `|Δ - (±0.25)| <= 0.15`): `>= +4` `put-bid`, `<= -3` `call-bid`, else `balanced`.
- **Unsigned `OI-GEX` (`$M/1%`):** $\sum \Gamma_i \cdot \text{OI}_i \cdot M_i \cdot S^2 \cdot 0.01 / 10^6$ across nearest 2 expiries — **MUST** always be labeled **Unsigned**.
- **Front Straddle & ATM Bid-Ask:** `front_straddle_pct = ((C_mid + P_mid) / S) * 100` + `front_dte`; ATM spread ignores zero-bid quotes (`bid > 0 and ask >= bid`) and flags `⚠️` at `>= 12.0%`.

### 5.4 Variance-Stripped Earnings Move & Post-Earnings Asymmetry (`0` Scorecard Points)
Layer 0 [`valuation_earnings.py`](../../../scripts/common/core_analysis/valuation_earnings.py) (`strip_baseline_straddle_variance`, `compute_post_earnings_asymmetry`):
- Strips `N_non_earn` diffusive days (`td_total = max(1, dte)` if `dte <= 2` else `max(1, dte * 252 / 365)`):
  $$\text{earnings\_implied\_pct} = \sqrt{\max\!\left(0,\; \text{front\_straddle\_pct}^2 - N_{\text{non-earn}} \cdot \frac{2}{\pi} \cdot \frac{\text{RV}_{1\text{M}}^2}{252}\right)}$$
  Sets `baseline_dominates=True` when diffusive variance exceeds total straddle variance.
- Pre-earnings (`0 <= delta <= 14`, `front_dte >= delta`): annotates inline in `Options OI & IV`. Post-earnings (`-3..0d` or `"reported yesterday"`): compares `|realized_1d_pct| / effective_implied_pct` against prior `1..5d` `stocks-history.csv` row into `UPSIDE BREAKOUT (>1.5x implied)`, `DOWNSIDE GAP SHOCK (>1.5x implied)`, `CONTAINED / VOL CRUSH (<0.65x implied)`, or `IN-LINE WITH PRICING`.

## 6. Deterministic Trade Expression Selector (`recommend_stock_trade_expression`)

Evaluated top-down (appending `Pair hedge: ~$X <ETF> per $100 ...` + `ETF_SELF_WEIGHT_NOTES` whenever `hedge_per_100` is non-null):

| # | Condition | Expression |
| :-: | :--- | :--- |
| **1** | `opt_illiquid` (`< 1,000` vol) **OR** `exec_atm_ba_pct >= 12.0%` **OR** (`(opt_unverified or iv_stale)` and `ba_pct is None`) | `Cash delta only (<reason> — avoid multi-leg options slippage)` |
| **2** | `"NO NEW ADDS"` in `sizing_directive` | Cheap VRP (`<= -5%`, `IVR <= 30`, `iv30 < 100%`) → protective puts/put spreads; rich VRP (`>= +10%`) → collar/OTM overwrite; else hold reduced/hedged |
| **3** | `is_defensive` (`QUARTER WEIGHT` / `DOWNTREND` / `COUNTER-TREND`) | Defensive hold/trim or protective puts/collars — prohibits speculative long calls |
| **4** | `earnings_inside_window` (`0–14d`) | `Binary earnings (<14d) — defined-risk vertical spreads only; avoid naked short vol or oversized cash delta` |
| **5** | `SI >= 25%` AND `skew_25d_pts <= -3.0` | `Upside call-skew bid + SI — avoid naked short calls; use defined-risk call spreads` |
| **6** | `VRP <= -5%`, `IVR <= 30`, `iv30 < 100%` | `Options cheap vs RV — favor defined-risk call spreads / stock-replacement calls over cash sizing` |
| **7** | `VRP >= +10%` | `Vol rich vs RV — finance longs via call spreads or covered-call overwrites` |
| **8** | `iv30 >= 100%` | `Extreme vol — vol-budget half-weight cash or capped vertical spreads; no unhedged leverage` |
| **9** | Default | `Balanced vol — execute scaled cash delta against DMA triggers` |

## 7. Invariants & Test Traceability (`test_monitor_stock_institutional.py`)

| ID | Invariant | Enforcing Test |
| :--- | :--- | :--- |
| **INV-EX-1** | Cross-feed DMA inversion uses `finviz_px` (`100 / 0.80 = 125.00`) and measures `dist_dma*_pct` against `spot_px`. | `test_wave2_execution_dma_ohlcv_earnings_and_options_guards` |
| **INV-EX-2** | `tauric_ohlcv` (Tauric or `$0` Yahoo Chart) takes priority for `rv_21d` (`C2C 21D`), exact DMAs, and `gap_vol_ratio`. | `test_wave2_execution_dma_ohlcv_earnings_and_options_guards`, `test_v4_factor_beta_yahoo_ohlcv_and_options_greeks` |
| **INV-EX-3** | Earnings `delta == -1` renders `reported yesterday`; `0 <= delta <= 14` sets `upcoming_binary=True`. | `test_wave2_execution_dma_ohlcv_earnings_and_options_guards` |
| **INV-EX-4** | `±2%` DMA trigger-cliffs and dollar-volume-aware thin-tape guard (`< $250M` vs `$250M–$1B` vs `>= $1B/d`). | `test_wave2_execution_dma_ohlcv_earnings_and_options_guards`, `test_nvda_c3_dollar_volume_guard_on_thin_tape` |
| **INV-EX-5** | `< 1,000` vol flags `opt_illiquid`, `> 5d` flags `opt_stale`, `oi_vs_30d_ratio` computed cleanly. | `test_wave2_execution_dma_ohlcv_earnings_and_options_guards` |
| **INV-EX-6** | Tauric options breakdown + parallel near-expiry Greeks (`25Δ` skew, unsigned `OI-GEX`, IV term ratio, ATM spread, Tauric ATM IV fallback). | `test_wave2_execution_dma_ohlcv_earnings_and_options_guards`, `test_v4_factor_beta_yahoo_ohlcv_and_options_greeks`, `test_tauric_options_expiry_totals_and_parallel_fanout` |
| **INV-EX-7** | 60D OLS `β`, `R²`, `idio_z_1d`, `1.50×`-capped `hedge_per_100` (`None` when `R² < 0.25`), and `SMH` self-weight note. | `test_v4_factor_beta_yahoo_ohlcv_and_options_greeks`, `test_p0_p1_vetoes_caps_greeks_hysteresis_and_history_score`, `test_nvda_c4_c5_c6_inventory_ornn_credit_spread_and_smh_overlap` |
| **INV-EX-8** | Priority 1 liquidity/verification veto forces `Cash delta only` while still appending valid pair-hedge ratios. | `test_v4_trade_expression_selector`, `test_p0_p1_vetoes_caps_greeks_hysteresis_and_history_score` |
| **INV-EX-9** | `compute_pm_weight_guidance` emits `> **Vol-Budget Weight Guide (pre-L1/L2):**` and preserves it in webhooks. | `test_p2_pm_weight_guidance_and_banner` |
| **INV-EX-10** | Variance-stripped earnings move (`baseline_dominates` guard), straddle persistence, and post-earnings asymmetry scoring. | [`test_core_analysis_valuation_earnings.py`](../../../tests/python/test_core_analysis_valuation_earnings.py), `test_phase4_earnings_straddle_persistence_and_63d_quadrant` |
