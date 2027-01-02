# Market Internals, Rotational Breadth & Kaufman Efficiency Spec (`market_internals.py`)

**Document Version:** `1.0`  
**Effective Date:** `2027-01-02`  
**Status:** Normative logic specification for [`scripts/common/core_analysis/market_internals.py`](../../../scripts/common/core_analysis/market_internals.py) and its integration in [`scripts/monitors/monitor_positioning.py`](../../../scripts/monitors/monitor_positioning.py) (`SECTOR_ETFS`, `INTERNALS_THEME_ETFS`, chunked `fetch_finviz_etf_batch`, `TAURIC_OHLCV_TICKERS` `+RSP`/`+IGV`)  
**Verified By:** [`tests/python/test_core_analysis_market_internals.py`](../../../tests/python/test_core_analysis_market_internals.py) and [`tests/python/monitors/test_monitor_positioning.py`](../../../tests/python/monitors/test_monitor_positioning.py) (`test_phase3_chunked_finviz_internals_breadth_kaufman_and_csv`)

---

## 1. Purpose & Design Guardrails

Answers the primary PM drawdown question: **is this pullback rotational (hold/add quality leaders) or systemic/defensive flight-to-safety (cut gross)?**

All Phase 3 signals carry **0 direct scorecard points** until they clear a 60–90 session forward-return calibration audit via [`scripts/ops/eval_positioning_signals.py`](../../../scripts/ops/eval_positioning_signals.py). Any constructive Tier 4 internals banner (`rotational_resilience`, `tech_rotational_washout`) is automatically suppressed by the 4-tier banner precedence resolver whenever Tier 1 systemic stress is active.

---

## 2. Core Layer 0 Algorithms

### 2.1 Hardened Rotational Breadth (`compute_rotational_breadth`)
Rejects naive `>= 6/11` green-sector counts (which misclassify Utilities/Staples/Health Care flight-to-safety on red `SPY` days as healthy rotation):
- **Sector Partitions (`SECTOR_ETFS`):**
  - **Cyclicals (5):** `XLK`, `XLF`, `XLI`, `XLY`, `XLB`
  - **Defensives (3):** `XLU`, `XLP`, `XLV`
  - **Rate/Commodity/Comm (3):** `XLE`, `XLRE`, `XLC` (included in structural `>50D` / `>200D` breadth & leaders/laggards)
- **Down-Day Classification (`spy_chg_1d <= -0.25%`):**
  - `CORRELATED LIQUIDATION`: `rsp_spy_1d <= -0.25%` AND `cyc_def_1d <= -0.50%`
  - `DEFENSIVE FLIGHT-TO-SAFETY`: `cyc_def_1d <= -0.75%`
  - `ROTATIONAL / NON-SYSTEMIC`: `rsp_spy_1d >= +0.25%` AND (`cyc_def_1d is None` or `cyc_def_1d >= -0.25%`)
  - Otherwise `MIXED DOWN-DAY`
- **Non-Down-Day Classification:** `SYSTEMIC WASH` (`<= 27.3% > 50D` & `<= 36.4% > 200D`) > `DEFENSIVE ROTATION` (`cyc_def_1m <= -2.5%`) > `NARROW / HOLLOW` (`< 45.5% > 50D` & `>= 54.5% > 200D`) > `BROAD CYCLICAL LEADERSHIP` (`>= 63.6% > 50D` & `cyc_def_1m >= 0`) > `BALANCED`.

### 2.2 Bounded Kaufman Efficiency Ratio (`compute_kaufman_efficiency_and_calm`)
Replaces unstable `Σ|r| / |net|` chop ratios with bounded `[0.0, 1.0]` Kaufman Efficiency Ratio ranked against its own trailing 1Y rolling history (`260D` OHLCV):
$$\text{ER}_{21} = \frac{\left|\sum_{i=1}^{21} r_i\right|}{\sum_{i=1}^{21} |r_i|} \in [0.0,\ 1.0]$$
- `PINNED / LOW-EFFICIENCY CHOP`: `er_21d_pct_1y <= 15.0` (fallback `er_21d <= 0.15` when `< 20` rolling windows)
- `COILED CALM`: `days_since_1pct_drop >= 20` or `calm_streak_days >= 12`
- `CLEAN TREND`: `er_21d_pct_1y >= 80.0` (fallback `er_21d >= 0.55`)
- Otherwise `TWO-WAY / NORMAL`

### 2.3 Equal-Weight vs. Tech Rotation (`compute_relative_rotation`)
Date-aligned `RSP / QQQ` ratio with 14-day Wilder RSI (`_wilder_rsi`), 200-DMA distance, 5D/21D ratio changes, and 1Y empirical percentile:
- `TECH/AI ROTATIONAL WASHOUT`: `rsi_14 >= 70.0` or `ma200_dist_pct >= +7.0%`
- `NARROW MEGA-CAP CROWDING`: `rsi_14 <= 30.0` or `pct_1y <= 10.0`
- `BROADENING ACTIVE`: `rsi_14 >= 58.0` and `chg_21d_pct >= +2.0%`
- In `$0` zero-key mode (no Tauric OHLCV), degrades cleanly to Finviz `RSP − QQQ` 1W/1M spread display.

### 2.4 Factor-Shock Containment (`compute_factor_shock_containment`)
Evaluates `SMH` and `IGV` vs. `SPY` over trailing 5D/21D windows plus 60D average `SPY` return on `factor <= -2.5%` shock sessions:
- `SYSTEMIC CONTAGION`: factor down (`5D <= -5%` or `21D <= -10%`) AND `SPY` breaking (`5D <= -2.5%` or `21D <= -5.0%`)
- `CONTAINED FACTOR SHOCK`: factor down while `SPY` stays resilient (`5D >= -1.5%` and `21D >= -3.0%`)
- `PARTIAL SPILLOVER` / `ALIGNED / CALM`

---

## 3. Data Sourcing, Finviz 20-Row Pagination Guard & Degradation

- **Finviz Chunking:** `fetch_finviz_etf_batch(tickers, chunk_size=20)` splits the 29 homogeneous ETFs (`5` CTA + `12` Factor + `11` SPDR Sectors + `IGV`) into 2 screener batches (`20 + 9` → `4` paced HTTP requests at `0.45s`), preventing silent 20-row Finviz pagination truncation.
- **Provenance Isolation:** Core `finviz_etfs` remains `17/17` (`CTA_BENCHMARKS` + `FACTOR_BENCHMARKS`); the 12 new internals ETFs report separately under `finviz_internals_etfs`.
- **Tauric OHLCV (`+2` req/day):** `TAURIC_OHLCV_TICKERS` expands from 7 → 9 (`+ "RSP", "IGV"`).

---

## 4. Mandatory Audit Invariants

| ID | Invariant | Enforcing Test |
| :--- | :--- | :--- |
| **INV-MI-1** | Red `SPY` day where only Defensives (`XLU`/`XLP`/`XLV`) are green classifies as `DEFENSIVE FLIGHT-TO-SAFETY`, never `ROTATIONAL / NON-SYSTEMIC`. | `test_core_analysis_market_internals.py` |
| **INV-MI-2** | `er_21d` stays strictly in `[0.0, 1.0]` even when net 21D return is exactly `0.0` (no division-by-zero or infinity). | `test_core_analysis_market_internals.py` |
| **INV-MI-3** | `fetch_finviz_etf_batch` splits `> 20` tickers into `<= 20`-ticker screener views without dropping rows or triggering `quote.ashx` fallback. | `test_monitor_positioning.py` |
| **INV-MI-4** | Constructive Tier 4 internals alerts (`rotational_resilience`, `tech_rotational_washout`) are suppressed whenever Tier 1 systemic stress is active. | `test_monitor_positioning.py` |
| **INV-MI-5** | Zero-key `$0` mode (empty `tauric_ohlcv`) still renders Finviz 11-sector breadth, `RSP − QQQ` 1W/1M fallback, and `IGV` context cleanly. | `test_monitor_positioning.py` |
