# AI Credit Stress Monitor — Single-Name CDS Hygiene, Liquidity & Upfront Spec (`v3`)

> **Single Purpose:** Define deterministic single-name 5Y CDS return/percentile math, `0`-trade dealer-mark liquidity tiering, recovery-aware default probability (`40%` IG vs. `20%` subordinated HoldCo), ISDA `500 bp` HY upfront-points approximation, and idiosyncratic benchmark spread decomposition (`ORCL − Ford`, `CRWV − ORCL`) in [`scripts/monitor_ai_credit.py`](../scripts/monitor_ai_credit.py).

## 1. Problem Statement
In `v2`, `monitor_ai_credit.py` relied almost exclusively on Gloom's embedded peer-comparison widget for `1W` and `1M` CDS deltas (leaving issuers missing from the peer table—like `Ford`—with `—`), did not provide a rolling 60-session percentile rank to distinguish cycle highs from ordinary noise, quoted `CRWV` (`> 1,000 bp`) only as running spread without the ISDA `500 bp` HY upfront-points approximation desks actually trade, and only flagged `0`-trade prints cosmetically without an explicit liquidity tier.

## 2. Normative Invariants

### `INV-AC-CDS-1` — Deterministic Per-Issuer Series Math (`1D`, `1W`, `1M`, `60D Pctl`)
- Implement `compute_cds_series_metrics(ds, history_vals=None)` operating directly on each issuer's `daily` date-keyed CDS series (`spread_bp` + optional historical CSV spreads):
  - `chg_1d`: latest session minus immediately preceding session (falling back to Gloom's `change_bp` if `< 2` sessions).
  - `chg_1w`: latest session minus nearest prior trading session in `[5, 9]` calendar days (closest to 7d), or `dates[-6]` when strictly consecutive daily sessions exist.
  - `chg_1m`: latest session minus nearest prior trading session in `[25, 35]` calendar days (closest to 30d).
  - `pct_60d`: empirical percentile rank `0.0..100.0` of the latest spread across the last `<= 60` unique daily observations (merging historical CSV values when Gloom's page window is shorter), returned as `None` when fewer than `10` observations exist.
- Gloom's scraped `peers` table (`chg_1w`, `chg_1m`) is strictly a **fallback** when an issuer's daily series lacks the required lookback window.

### `INV-AC-CDS-2` — DTCC/SDR Liquidity Tiers & Dealer-Mark Gating
- Implement `cds_liquidity_profile(ds)` returning `(latest_trades, sum_5d_trades, tier, is_dealer_mark)`:
  - `is_dealer_mark = (latest_trades == 0)`
  - `tier`:
    - `"LIQUID"` when `latest_trades >= 1` and `sum_5d_trades >= 10`
    - `"THIN"` when `sum_5d_trades >= 1` (including `latest_trades == 0` with recent 5D activity, or active low-volume `1–9` prints)
    - `"ILLIQUID"` when `sum_5d_trades == 0`
- Every core barometer row surfaces both the trade count and liquidity badge (`LIQUID`, `THIN`, or `Mark / ILLIQUID`) so holiday/dealer-mark sessions are visibly separated from traded clears.

### `INV-AC-CDS-3` — Dual Recovery PD & ISDA `500 bp` HY Upfront Approximation
- Retain `implied_5y_default_prob(spread_bp, recovery=0.40, years=5.0)` for `40%` standard IG recovery and `20%` structural HoldCo subordination (`CRWV`).
- Add `implied_hy_upfront_points(spread_bp, running_cpn_bp=500.0, recovery=0.40, years=5.0, disc_rate=0.045) -> Optional[float]`:
  - Returns `None` if `spread_bp is None` or `spread_bp <= running_cpn_bp`.
  - Computes flat hazard rate `lam = (spread_bp / 10000.0) / (1.0 - recovery)`, risky PV01 `rpv01 = (1.0 - exp(-(disc_rate + lam) * years)) / (disc_rate + lam)`, and approximate upfront points of par `((spread_bp - running_cpn_bp) / 10000.0) * rpv01 * 100.0`, bounded within `[0.0, (1.0 - recovery) * 100.0]`.
  - Displayed inline for `CRWV` (and any core barometer `> 500 bp`) as e.g. `~21.3 pts upf (500c)` with a clear footnote noting it is an analytical ISDA `500 bp`-coupon approximation rather than a live dealer executable quote.

### `INV-AC-CDS-4` — Idiosyncratic Benchmark Spread Decomposition & Web-Contract Stability
- Compute and expose:
  - `orcl_ford_prem_bp = orcl_5y_bp - ford_5y_bp` (idiosyncratic AI CapEx premium above non-AI BBB-/BB+ industrial credit).
  - `crwv_orcl_spread_bp = crwv_5y_bp - orcl_5y_bp` (neocloud HoldCo subordination premium over AI cloud IG).
- **Dashboard Regex Contract Invariant:** The first 4 data columns of `### Core AI Credit Barometers (5-Year CDS)` MUST remain:
  `| Issuer | Latest 5Y CDS | 1D Change | 1W Change | ...`
  with bold `**X.X bp**` in column 2 and bold `**±X.X bp**` (or `**—**`) in column 4 so [`web/server.js`](../web/server.js) `extractSummaryMetrics` (`orclCds`, `orclWow`, `crwvCds`, `crwvWow`) remains 100% backward-compatible.

## 3. Verification
- Unit test `test_wave2_cds_series_math_upfront_and_liquidity_gating` in [`tests/test_monitor_ai_credit.py`](../tests/test_monitor_ai_credit.py) asserts:
  1. Deterministic `1D`, `1W`, `1M`, and `60D` percentile rank from synthetic daily + history series (including `Ford` with no peer-table row).
  2. Liquidity tiering (`LIQUID`, `THIN`, `ILLIQUID`) and `is_dealer_mark` gating on `0`-trade prints.
  3. Monotonic, bounded ISDA `500 bp` upfront-points approximation (`CRWV` at `1,154 bp` produces sensible ~19–25 pts upfront; `<= 500 bp` returns `None`).
  4. `build_markdown` preserves `web/server.js` core barometer column order while rendering `60D Pctl`, upfront points, and `ORCL − Ford` premium.
