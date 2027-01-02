# AI Credit Stress Monitor — Single-Name CDS Hygiene, Liquidity & Upfront

Normative for `compute_cds_series_metrics`, `cds_liquidity_profile`, `implied_5y_default_prob`, `implied_hy_upfront_points`, and `fetch_all_gloom_cds` in [`monitor_ai_credit.py`](../../../scripts/monitors/monitor_ai_credit.py). Tests: [`test_monitor_ai_credit.py`](../../../tests/python/monitors/test_monitor_ai_credit.py) (`test_wave2_cds_series_math_upfront_and_liquidity_gating`, `test_v4_cds_staleness_extended_issuers_and_sample_size_badge`).

**Scope:** Deterministic 5Y CDS delta/percentile math, sample-size disclosure, direct extended-issuer JSON-LD ingestion (`SFTBY`, `NVDA`, `AVGO`), per-issuer `> 5d` staleness gating, DTCC/SDR liquidity tiering, live-rate ISDA `500 bp` upfront points (`40%r`/`20%r`), and benchmark spreads (`ORCL − Ford`, `CRWV − ORCL`, `OBDC − ARCC`).

## Normative Invariants

- **`INV-AC-CDS-1` — Deterministic Series Math (`compute_cds_series_metrics`):** Operates on each issuer's date-keyed `daily` series merged with `ai-credit-history.csv` (refuses stale CSV deltas when live `spread_bp is None`):
  - `chg_1d`: latest minus immediately prior session (Gloom `change_bp` fallback if `< 2` sessions).
  - `chg_1w`: latest minus nearest prior session in `[5, 9]` calendar days (closest to 7d), or `dates[-6]` if `<= 11d` old.
  - `chg_1m`: latest minus nearest prior session in `[25, 35]` calendar days (closest to 30d).
  - `pct_60d`: empirical percentile rank `0..100` over last `<= 60` unique sessions (`None` if `< 10` obs); renders `[{obs_60d}d]` whenever `obs_60d < 50`.
- **`INV-AC-CDS-2` — Liquidity Tiers & `> 5d` Staleness Guard (`cds_liquidity_profile`):** Returns `(latest_trades, sum_5d_trades, tier, is_dealer_mark)`, distinguishing `0`-trade dealer marks (`LIQUID`/`THIN`/`ILLIQUID`) from public JSON-LD snapshots omitting trade counts (`UNREPORTED`). `stale_cds = ((ref_date - latest_date).days > 5)` (`CDS_STALE_MAX_AGE_DAYS`): renders `` `[STALE Xd]` `` in Core Barometers & Peer tables and degrades `gloom_cds` if any core issuer (`ORCL`, `CRWV`, `F`) is `> 5d` stale.
- **`INV-AC-CDS-3` — Dual-Recovery PD & Live-Rate ISDA `500c` Upfront:** `implied_5y_default_prob` supports `40%` IG and `20%` HoldCo recovery (`CRWV`). `implied_hy_upfront_points(spread_bp, running_cpn_bp=500.0, recovery=..., years=5.0, disc_rate=eff_disc)` uses live 5Y UST (`ust_latest_5y_pct` or fresh `fedwatch.us5y`, fallback `0.045`) and renders `CRWV` as `~X.X / 20%r ~Y.Y pts upf`.
- **`INV-AC-CDS-4` — Extended Direct JSON-LD Issuers & Web-Contract Column Lock:** `ALL_CDS_ISSUERS = CDS_ISSUERS + ("SFTBY", "NVDA", "AVGO")` fetches all 10 Gloom pages directly and stamps exact print dates into `ai-credit-history.csv`. First 4 columns of `### Core AI Credit Barometers (5-Year CDS)` MUST stay `| Issuer | Latest 5Y CDS | 1D Change | 1W Change |` with bold `**X.X bp**` in col 2 and bold `**±X.X bp**` (or `**—**`) in col 4 for `web/server.js`.
