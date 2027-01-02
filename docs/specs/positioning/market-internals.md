# Market Internals, Rotational Breadth & Kaufman Efficiency Spec

**Normative for** [`market_internals.py`](../../../scripts/common/core_analysis/market_internals.py) and its wiring in [`monitor_positioning.py`](../../../scripts/monitors/monitor_positioning.py) (`SECTOR_ETFS`, `INTERNALS_THEME_ETFS`, `fetch_finviz_etf_batch`, `TAURIC_OHLCV_TICKERS`). **Tests:** [`test_core_analysis_market_internals.py`](../../../tests/python/test_core_analysis_market_internals.py), [`test_monitor_positioning.py`](../../../tests/python/monitors/test_monitor_positioning.py) (`test_phase3_chunked_finviz_internals_breadth_kaufman_and_csv`).

**Question answered:** is a pullback *rotational* (hold/add leaders) or *systemic / flight-to-safety* (cut gross)?

**Guardrail:** all signals here score **0 scorecard points** until they pass a 60–90 session forward-return audit ([`eval_positioning_signals.py`](../../../scripts/ops/eval_positioning_signals.py)). Constructive Tier 4 banners (`rotational_resilience`, `tech_rotational_washout`) are suppressed whenever Tier 1 systemic stress is active.

## 1. Algorithms

### 1.1 Rotational Breadth (`compute_rotational_breadth`)
Replaces naive `>= 6/11` green-sector counts (which read defensive flight-to-safety as healthy rotation).

- **Partitions:** Cyclicals `XLK XLF XLI XLY XLB`; Defensives `XLU XLP XLV`; Other `XLE XLRE XLC` (structural `>50D`/`>200D` breadth and leaders/laggards only).
- **Down day** (`spy_chg_1d <= -0.25%`), first match:

| Label | Condition |
| :--- | :--- |
| `CORRELATED LIQUIDATION` | `rsp_spy_1d <= -0.25%` and `cyc_def_1d <= -0.50%` |
| `DEFENSIVE FLIGHT-TO-SAFETY` | `cyc_def_1d <= -0.75%` |
| `ROTATIONAL / NON-SYSTEMIC` | `rsp_spy_1d >= +0.25%` and (`cyc_def_1d` None or `>= -0.25%`) |
| `MIXED DOWN-DAY` | otherwise |

- **Other days**, first match: `SYSTEMIC WASH` (`<= 27.3% >50D` & `<= 36.4% >200D`) → `DEFENSIVE ROTATION` (`cyc_def_1m <= -2.5%`) → `NARROW / HOLLOW` (`< 45.5% >50D` & `>= 54.5% >200D`) → `BROAD CYCLICAL LEADERSHIP` (`>= 63.6% >50D` & `cyc_def_1m >= 0`) → `BALANCED`.

### 1.2 Kaufman Efficiency (`compute_kaufman_efficiency_and_calm`)
Bounded ER ranked against its own 1Y (`260D`) history:

$$\text{ER}_{21} = \frac{\left|\sum_{i=1}^{21} r_i\right|}{\sum_{i=1}^{21} |r_i|} \in [0,1]$$

`PINNED / LOW-EFFICIENCY CHOP` (`er_21d_pct_1y <= 15`; fallback `er_21d <= 0.15` if `< 20` windows) → `COILED CALM` (`days_since_1pct_drop >= 20` or `calm_streak_days >= 12`) → `CLEAN TREND` (pct `>= 80`; fallback `er_21d >= 0.55`) → `TWO-WAY / NORMAL`.

### 1.3 RSP/QQQ Rotation (`compute_relative_rotation`)
Date-aligned ratio: 14D Wilder RSI, 200-DMA distance, 5D/21D change, 1Y pct.
`TECH/AI ROTATIONAL WASHOUT` (`rsi_14 >= 70` or `ma200_dist_pct >= +7%`) · `NARROW MEGA-CAP CROWDING` (`rsi_14 <= 30` or `pct_1y <= 10`) · `BROADENING ACTIVE` (`rsi_14 >= 58` and `chg_21d_pct >= +2%`). Without Tauric OHLCV, degrades to Finviz `RSP − QQQ` 1W/1M spread.

### 1.4 Factor-Shock Containment (`compute_factor_shock_containment`)
`SMH` and `IGV` vs `SPY` over 5D/21D, plus 60D average `SPY` return on `factor <= -2.5%` sessions:
- `SYSTEMIC CONTAGION`: factor down (`5D <= -5%` or `21D <= -10%`) and `SPY` breaking (`5D <= -2.5%` or `21D <= -5%`).
- `CONTAINED FACTOR SHOCK`: factor down, `SPY` resilient (`5D >= -1.5%` and `21D >= -3%`).
- Else `PARTIAL SPILLOVER` / `ALIGNED / CALM`.

## 2. Data Sourcing
- **Finviz chunking:** `fetch_finviz_etf_batch(tickers, chunk_size=20)` splits 29 ETFs (5 CTA + 12 factor + 11 sectors + `IGV`) into `20 + 9` (4 requests, 0.45s pacing) to avoid silent 20-row pagination truncation.
- **Provenance:** `finviz_etfs` stays `17/17` (CTA + factor); the 12 internals ETFs report under `finviz_internals_etfs`.
- **Tauric OHLCV:** 9 tickers (adds `RSP`, `IGV`).

## 3. Invariants

| ID | Invariant | Test |
| :--- | :--- | :--- |
| **INV-MI-1** | Red `SPY` day with only Defensives green → `DEFENSIVE FLIGHT-TO-SAFETY`, never `ROTATIONAL / NON-SYSTEMIC`. | `test_core_analysis_market_internals.py` |
| **INV-MI-2** | `er_21d ∈ [0, 1]` even when net 21D return is exactly 0. | `test_core_analysis_market_internals.py` |
| **INV-MI-3** | `fetch_finviz_etf_batch` splits `> 20` tickers into `<= 20` views without dropping rows or `quote.ashx` fallback. | `test_monitor_positioning.py` |
| **INV-MI-4** | Constructive Tier 4 internals alerts are suppressed under Tier 1 systemic stress. | `test_monitor_positioning.py` |
| **INV-MI-5** | Zero-key mode (empty `tauric_ohlcv`) still renders 11-sector breadth, `RSP − QQQ` fallback and `IGV` context. | `test_monitor_positioning.py` |
