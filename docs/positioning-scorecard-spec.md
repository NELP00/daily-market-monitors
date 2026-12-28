# PM Positioning Scorecard Specification (`build_pm_positioning_scorecard`)

**Status:** Normative logic specification for [`build_pm_positioning_scorecard`](../scripts/monitor_positioning.py)  
**Verified By:** [`tests/test_monitor_positioning.py`](../tests/test_monitor_positioning.py)  
**Consumer Contract:** [`web/server.js`](../web/server.js) extracts `pmScore` via `/Scorecard\s+\*\*([+-]?\d+)\*\*/`.

---

## 1. Purpose & Non-Goals

`build_pm_positioning_scorecard(ctx)` converts 9 cross-asset positioning, volatility, flow, and macro-veto inputs into a deterministic **PM Book Directive** (Gross/Net sizing stance) so calm headline `VIX` cannot mask fragile internals (dispersion pinch, tail skew, CTA sell cliffs, or macro/credit stress).

**Non-goals:**
- It does **not** observe proprietary prime-brokerage Gross/Net leverage, single-name VIP crowding, or signed 0DTE dealer gamma (`GEX`). See `docs/positioning-data-audit-and-paid-roadmap.md` and the report's `Coverage Boundary`.
- It does **not** perform network I/O; it is a pure deterministic function of `ctx`.

---

## 2. Input Contract & Missing-Data Policy

Every numeric check **MUST** test `val is not None` explicitly. Never use Python truthiness (`val or 0`, `val or 50`) because:
- `0.0` is a valid extreme value (e.g., `es_cot_pct = 0.0` is the 0th 52-week percentile — maximum bearish washout).
- `None` represents a missing/degraded feed and **MUST NOT** silently satisfy a bullish threshold.

| `ctx` Key | Type / Unit | Signal | Missing (`None`) Policy |
| :--- | :--- | :---: | :--- |
| `vix_ratio` | `float \| None` (`VIX / VIX3M`) | 1, Circuit Breaker | Signal 1 scores `0` (recorded in `missing_signals`); circuit breaker does not trip on `vix_ratio` |
| `vix9d_ratio` | `float \| None` (`VIX9D / VIX`) | 1 | Optional modifier; does not block `+2` if `vix_ratio <= 0.82` |
| `vix1d` | `float \| None` (index pts) | 1 (display) | Displayed as `—` |
| `cor1m` | `float \| None` (`%`) | 2 | If `None`, `+1` and `<=16%` branches skip; `corr_pinch` and `vxn_spread >= 6.0` still evaluate |
| `disp_spread` | `float \| None` (`DSPX − VIX`, pts) | 2 (display) | Displayed as `—` |
| `vxn_spread` | `float \| None` (`VXN − VIX`, pts) | 2 | Skips `>= 6.0` check if `None` |
| `corr_pinch` | `bool` | 2 | Defaults to `False` |
| `skew` | `float \| None` (CBOE SKEW) | 3 | Skips `>= 150` and `< 135` checks if `None` |
| `vvix` | `float \| None` (CBOE VVIX) | 3 | Skips `>= 110` check; if `None`, does not block `+1` when `skew < 135` |
| `equity_pc` | `float \| None` (CBOE Equity P/C) | 4 | Signal 4 scores `0` (recorded in `missing_signals`) |
| `equity_pc_5d` | `float \| None` | 4 (display) | Displayed as `—` |
| `spx_pc` | `float \| None` (CBOE SPX P/C) | 4 | Required (`is not None`) for `-1` froth branch |
| `vix_oi_cp` | `float \| None` (VIX Call/Put OI) | 4 (display) | Displayed as `—` |
| `weighted_cta` | `int \| float \| None` (`-100..+100`) | 5 | Signal 5 scores `0` if `None` (recorded in `missing_signals`) |
| `eq_cta` | `int \| float \| None` (`-100..+100`) | 5 (display) | Displayed as `—` |
| `shock_down15_delta` | `int \| float \| None` (`-1.5%` CTA Δ) | 5 | Required (`is not None`) for `-2` cliff-convexity branch |
| `has_cliff` | `bool` | 5 | Defaults to `False` |
| `vol_ctrl_flow` | `str \| None` (`MECHANICAL BUYING` / `NEUTRAL` / `FORCED SELLING`) | 6, Circuit Breaker | Signal 6 scores `0` if missing/neutral |
| `vol_ctrl_alloc` | `float \| None` (`%`) | 6 (display) | Displayed as `—` |
| `vol_ctrl_delta_5d` | `float \| None` (percentage pts) | 6 | Optional upgrade from `+1` to `+2` when `>= 4.0` |
| `vol_ctrl_be` | `float \| None` (`%/day`) | 6 (display) | Displayed as `—` |
| `smh_sma200` | `float \| None` (`%` vs 200D) | 7 | Required (`is not None`) for `+2` branch |
| `mtum_sma200` | `float \| None` (`%` vs 200D) | 7 | Required (`is not None`) for `+2` branch |
| `sphb_splv_1w` | `float \| None` (`%`) | 7 | Optional severity upgrade from `-1` to `-2` when `< -1.5` |
| `rsp_spy_1m` | `float \| None` (`%`) | 7 | Required (`is not None`) for `+2` branch (missing breadth **cannot** award `+2`) |
| `es_cot_pct` | `float \| None` (`0..100`) | 8 | Tested with `is not None`; `0.0` is valid (`<= 25.0` → `+1`) |
| `rty_cot_pct` | `float \| None` (`0..100`) | 8 | Tested with `is not None` |
| `vix_cot_pct` | `float \| None` (`0..100`) | 8 | Tested with `is not None` |
| `jpy_lev_net` | `int \| None` (contracts) | 8 (context only) | Displayed for carry-unwind awareness; **explicitly unscored** (`None` renders `—`) |
| `spy_rel_vol` | `float \| None` (`x` avg vol) | 9 | Soft `-1` cap only if macro & credit buckets are clean (`sc == 0`) |
| `real_10y` | `float \| None` (`%`) | 9 | Rates/bond-vol veto bucket (`>= 2.50`) |
| `move_spot` | `float \| None` (ICE BofA MOVE) | 9 | Optional Tauric rates/bond-vol veto bucket (`>= 105.0`) |
| `orcl_cds` | `float \| None` (bp) | 9 | Credit stress veto bucket (`>= 250.0`) |
| `crwv_cds` | `float \| None` (bp) | 9 | Credit stress veto bucket (`>= 800.0`) |
| `ccc_oas_bp` | `float \| None` (bp) | 9 | Optional Tauric credit stress veto bucket (`>= 1000.0`) |

---

## 3. Signal-by-Signal Truth Table & Achievable Bounds

Every signal is clamped to `[-2, +2]`, with the exact achievable bounds documented below.  
**Exact achievable total range: `min_score = -17` to `max_score = +12`** (sum of column mins and maxes; asymmetric by design because Signal 9 is veto-only and Signals 2, 3, 5, 8 are risk-asymmetric).

| # | Signal Name | Bounds | Evaluation Order & Exact Conditions |
| :---: | :--- | :---: | :--- |
| **1** | **Vol Term Structure** | `[-2, +2]` | 1. `vix_ratio is None` → `0` (missing)<br>2. `vix_ratio >= 1.02` OR (`vix9d_ratio is not None and vix9d_ratio >= 1.08`) → `-2`<br>3. `vix_ratio >= 0.95` → `-1`<br>4. `vix_ratio <= 0.82` AND (`vix9d_ratio is None or vix9d_ratio <= 0.88`) → `+2`<br>5. `vix_ratio <= 0.90` → `+1`<br>6. Otherwise → `0` |
| **2** | **Dispersion / Correlation Pinch** | `[-2, +1]` | 1. `bool(corr_pinch)` → `-2`<br>2. (`cor1m is not None and cor1m <= 16.0`) OR (`vxn_spread is not None and vxn_spread >= 6.0`) → `-1`<br>3. `cor1m is not None and 18.0 <= cor1m <= 28.0` → `+1`<br>4. Otherwise → `0` *(if `cor1m is None and vxn_spread is None and not corr_pinch`, marked missing)* |
| **3** | **Dealer Vol-of-Vol & Tail Skew** | `[-2, +1]` | If `skew is None and vvix is None` → `0` (missing). Otherwise start `sc = 0`:<br>• `skew is not None and skew >= 150.0` → `sc -= 1`<br>• `vvix is not None and vvix >= 110.0` → `sc -= 1`<br>• If `sc == 0` AND `skew is not None and skew < 135.0` AND (`vvix is None or vvix < 92.0`) → `sc = +1` |
| **4** | **Options Sentiment Split** | `[-1, +2]` | 1. `equity_pc is None` → `0` (missing)<br>2. `equity_pc <= 0.48` AND `spx_pc is not None and spx_pc >= 0.78` → `-1`<br>3. `equity_pc >= 0.80` → `+2` *(contrarian capitulation)*<br>4. `0.55 <= equity_pc <= 0.72` → `+1`<br>5. Otherwise → `0` |
| **5** | **CTA Trend vs. Cliff Convexity** | `[-2, +1]` | 1. `weighted_cta is None` → `0` (missing)<br>2. `has_cliff` AND `shock_down15_delta is not None and shock_down15_delta <= -20` → `-2`<br>3. `has_cliff` OR `weighted_cta <= -30` → `-1`<br>4. `15 <= weighted_cta <= 65` AND `not has_cliff` → `+1`<br>5. Otherwise → `0` |
| **6** | **Vol-Control Marginal Flow** | `[-2, +2]` | 1. `vol_ctrl_flow == "FORCED SELLING"` → `-2`<br>2. `vol_ctrl_flow == "MECHANICAL BUYING"` → `+2` if (`vol_ctrl_delta_5d is not None and vol_ctrl_delta_5d >= 4.0`) else `+1`<br>3. Otherwise → `0` *(if `not vol_ctrl_flow`, marked missing)* |
| **7** | **Factor, Breadth & Pod Tape** | `[-2, +2]` | 1. (`smh_sma200 is not None and smh_sma200 <= -10.0`) OR (`mtum_sma200 is not None and mtum_sma200 <= -5.0`) → `-2` if (`sphb_splv_1w is not None and sphb_splv_1w < -1.5`) else `-1`<br>2. `smh_sma200 is not None and smh_sma200 > 0` AND `mtum_sma200 is not None and mtum_sma200 > 0` AND `rsp_spy_1m is not None and rsp_spy_1m >= -0.5` → `+2`<br>3. Otherwise → `0` *(if `smh_sma200 is None and mtum_sma200 is None`, marked missing)* |
| **8** | **CFTC Fast-Money & Carry COT** | `[-2, +1]` | If `es_cot_pct is None and rty_cot_pct is None and vix_cot_pct is None` → `0` (missing). Otherwise start `sc = 0`:<br>• `vix_cot_pct is not None and vix_cot_pct <= 20.0` → `sc -= 1` *(crowded short VIX)*<br>• `rty_cot_pct is not None and rty_cot_pct >= 85.0` → `sc -= 1` *(unhedged RTY)*<br>• `elif es_cot_pct is not None and es_cot_pct <= 25.0` → `sc += 1` *(washed-out ES)*<br>*(Note: `jpy_lev_net` is displayed for carry-unwind context only and is not scored.)* |
| **9** | **Liquidity, Real-Rate & Credit Veto** | `[-2, 0]` | Start `sc = 0`:<br>• **Rates / Bond-Vol Veto (`-1`):** (`real_10y is not None and real_10y >= 2.50`) OR (`move_spot is not None and move_spot >= 105.0`)<br>• **Credit Stress Veto (`-1`):** (`orcl_cds is not None and orcl_cds >= 250.0`) OR (`crwv_cds is not None and crwv_cds >= 800.0`) OR (`ccc_oas_bp is not None and ccc_oas_bp >= 1000.0`)<br>• **Thin-Tape Soft Veto (`-1` fallback):** if `sc == 0` AND `spy_rel_vol is not None and spy_rel_vol < 0.50` → `sc = -1` |

---

## 4. Circuit Breaker & 5-Band Directive Mapping

### Hard Circuit Breaker (`forced_unwind`)
```text
forced_unwind = (vix_ratio is not None and vix_ratio >= 1.0)
             OR (vol_ctrl_flow == "FORCED SELLING")
```
When `forced_unwind` is `True`, the directive **MUST** immediately override any score (even `+10`) to `MAX DEFENSIVE / DE-GROSS — FORCED LIQUIDATION GUARD`, and `forced_unwind_reasons` lists the exact tripped trigger(s).

### Directive Bands (Synced 1:1 with Markdown Legend)

| Condition | PM Book Directive (`call`) |
| :--- | :--- |
| `forced_unwind` **OR** `total <= -10` | `MAX DEFENSIVE / DE-GROSS — FORCED LIQUIDATION GUARD` |
| `-9 <= total <= -3` (and not `forced_unwind`) | `DEFENSIVE / HEDGED — TRIM HIGH-BETA GROSS, TIGHT NET, OWN CHEAP INDEX PUTS` |
| `-2 <= total <= +1` (and not `forced_unwind`) | `NEUTRAL / SELECTIVE — CAP GROSS, TIGHT NET, OWN INDEX HEDGES` |
| `+2 <= total <= +4` (and not `forced_unwind`) | `CONSTRUCTIVE — HOLD CORE GROSS, ADD ON 20D PULLBACKS` |
| `total >= +5` (and not `forced_unwind`) | `EXPAND GROSS & NET (+15-25% BETA) — PRESS BREAKOUTS` |

---

## 5. Return Schema & Audit Invariants

`build_pm_positioning_scorecard(ctx)` returns:
```python
{
    "rows": list[tuple[str, str, int, str]],  # 9 rows: (name, live_read, score, why)
    "total": int,                             # sum of row scores, strictly in [-17, +12]
    "min_score": -17,
    "max_score": 12,
    "max": 12,                                # backward-compatible alias for max_score
    "forced_unwind": bool,
    "forced_unwind_reasons": list[str],
    "missing_signals": list[str],             # names of signals with missing primary input
    "call": str,                              # exact directive string from Section 4
}
```

### Mandatory Logic Audit Invariants (Enforced by Unit Tests)
1. **Exact Bounds:** Extreme bullish fixture hits `total == +12 == max_score`; extreme bearish fixture hits `total == -17 == min_score`.
2. **All-`None` Safety:** `build_pm_positioning_scorecard({})` never raises, scores `0`, returns `NEUTRAL / SELECTIVE`, and reports missing primary signals.
3. **Zero-Value Fidelity:** `es_cot_pct = 0.0` scores `+1` (not coerced to `50`); `rsp_spy_1m = None` cannot earn Signal 7 `+2`.
4. **Circuit-Breaker Dominance:** Either `vix_ratio = 1.00` or `vol_ctrl_flow = "FORCED SELLING"` overrides a maximum bullish context to `MAX DEFENSIVE / DE-GROSS`.
5. **Monotonicity:** Worsening any bearish risk factor (higher `vix_ratio`, higher `skew`/`vvix`, lower `smh_sma200`, higher `real_10y`/`move_spot`/`orcl_cds`/`crwv_cds`/`ccc_oas_bp`) never increases `total`.
6. **Legend Parity:** The rendered Markdown scorecard table legend matches all 5 exact thresholds (`≥+5`, `+2..+4`, `−2..+1`, `−9..−3`, `≤−10 or forced unwind`).
