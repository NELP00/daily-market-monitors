# AI Credit Stress Monitor — Single-Name CDS Hygiene, Liquidity & Upfront Spec (`v4`)

> **Single Purpose:** Define deterministic single-name 5Y CDS return/percentile math, sample-size disclosure, direct extended-issuer JSON-LD ingestion (`SFTBY`, `NVDA`, `AVGO`), per-issuer `> 5d` staleness gating, `0`-trade dealer-mark liquidity tiering, recovery-aware default probability + live-rate ISDA `500 bp` upfront points (`40%r` / `20%r`), and idiosyncratic benchmark spread decomposition (`ORCL − Ford`, `CRWV − ORCL`, `OBDC − ARCC`) in [`scripts/monitors/monitor_ai_credit.py`](../../../scripts/monitors/monitor_ai_credit.py).

## 1. Problem Statement
In `v2`/`v3`:
- Gloom Data removed its embedded peer comparison table under Gloom Pro, leaving `SFTBY`, `NVDA`, and `AVGO` blank in `data/ai-credit-history.csv` even though their standalone JSON-LD pages remained live.
- No per-issuer `> 5d` CDS staleness guard existed (allowing a 6-day-old `SFTBY` print to look live).
- `60D Pctl` did not display its sample size when fewer than `50` sessions existed (e.g., `[23d]`), obscuring short-window bias.
- `implied_hy_upfront_points` hardcoded `disc_rate=0.045` instead of using the live 5Y UST yield and omitted 20%-recovery upfront sensitivity for structurally subordinated HoldCo paper.

## 2. Normative Invariants

### `INV-AC-CDS-1` — Deterministic Per-Issuer Series Math (`1D`, `1W`, `1M`, `60D Pctl [Nd]`)
- `compute_cds_series_metrics(ds, history_series=None, peer_fallback=None, ref_date=None, disc_rate=None)` operates directly on each issuer's `daily` date-keyed CDS series merged with `ai-credit-history.csv`:
  - `chg_1d`: latest session minus immediately preceding session (falling back to Gloom's `change_bp` if `< 2` sessions).
  - `chg_1w`: latest session minus nearest prior trading session in `[5, 9]` calendar days (closest to 7d), or `dates[-6]` if `<= 11` calendar days old.
  - `chg_1m`: latest session minus nearest prior trading session in `[25, 35]` calendar days (closest to 30d).
  - `pct_60d`: empirical percentile rank `0.0..100.0` across the last `<= 60` unique daily observations (`None` when `< 10` observations); Markdown renders `[{obs_60d}d]` whenever `obs_60d < 50`.
- When live `spread_bp` is `None`, refuses to emit stale CSV deltas.

### `INV-AC-CDS-2` — DTCC/SDR Liquidity Tiers, Dealer-Mark Gating & `> 5d` Staleness Guard
- `cds_liquidity_profile(ds)` returns `(latest_trades, sum_5d_trades, tier, is_dealer_mark)`:
  - Distinguishes `0`-trade dealer marks (`LIQUID`/`THIN`/`ILLIQUID`) from public JSON-LD snapshots omitting trade counts (`UNREPORTED`).
- Compute `cds_age_days = (ref_date - latest_date).days` and `stale_cds = (cds_age_days > CDS_STALE_MAX_AGE_DAYS)` (`5` calendar days).
  - Surface `` `[STALE Xd]` `` in both the Core Barometers table and the Peer Comparison table.
  - Degrade `feed_states["gloom_cds"]` if any core issuer (`ORCL`, `CRWV`, `F`) is stale `> 5d`.

### `INV-AC-CDS-3` — Dual Recovery PD & Live-Rate ISDA `500 bp` HY Upfront Approximation
- Retain `implied_5y_default_prob(spread_bp, recovery=0.40)` for `40%` IG convention and `20%` structural HoldCo subordination (`CRWV`).
- `implied_hy_upfront_points(spread_bp, running_cpn_bp=500.0, recovery=0.40, years=5.0, disc_rate=eff_disc)` uses the live 5Y UST yield (`ust_latest_5y_pct` or fresh `fedwatch.us5y`, falling back to `0.045`).
- Computes and renders both `upfront_500c_pts` (40% recovery) and `upfront_500c_20r_pts` (20% recovery) inline for `CRWV` as `~X.X / 20%r ~Y.Y pts upf`.

### `INV-AC-CDS-4` — Extended Direct JSON-LD Issuers (`SFTBY`, `NVDA`, `AVGO`) & Web-Contract Stability
- `ALL_CDS_ISSUERS = CDS_ISSUERS + ("SFTBY", "NVDA", "AVGO")` fetches all 10 Gloom pages directly and persists each onto its exact print date in `ai-credit-history.csv`.
- **Dashboard Regex Contract Invariant:** The first 4 data columns of `### Core AI Credit Barometers (5-Year CDS)` MUST remain:
  `| Issuer | Latest 5Y CDS | 1D Change | 1W Change | ...`
  with bold `**X.X bp**` in column 2 and bold `**±X.X bp**` (or `**—**`) in column 4 so [`web/server.js`](../../../web/server.js) `extractSummaryMetrics` remains 100% backward-compatible.

## 3. Verification
- Unit tests `test_wave2_cds_series_math_upfront_and_liquidity_gating` and `test_v4_cds_staleness_extended_issuers_and_sample_size_badge` in [`tests/python/monitors/test_monitor_ai_credit.py`](../../../tests/python/monitors/test_monitor_ai_credit.py) assert:
  1. Deterministic `1D`, `1W`, `1M`, and `60D` percentile rank + `[Nd]` sample-size badge when `obs_60d < 50`.
  2. Extended issuer map (`SFTBY`, `NVDA`, `AVGO`) and `[STALE Xd]` flagging + core staleness degradation (`> 5d`).
  3. Live 5Y UST discount rate & 20%-recovery upfront sensitivity (`upfront_500c_20r_pts`).
  4. `web/server.js` barometer column regex compatibility.
