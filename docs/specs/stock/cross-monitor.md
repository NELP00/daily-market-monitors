# Stock Monitor — Cross-Monitor Macro CSV Ingestion, Power Fuel & Ticker-Profile Routing

Normative for `_load_csv_snapshot`, `load_watchlist_entry`, `resolve_ticker_profile`, `load_cross_monitor_context`, `fetch_natgas_fuel_context` in [`monitor_stock.py`](../../../scripts/monitors/monitor_stock.py) and `_render_stock_cross_monitor_section` in [`stock/render.py`](../../../scripts/monitors/stock/render.py). Tests: [`test_monitor_stock_institutional.py`](../../../tests/python/monitors/test_monitor_stock_institutional.py) (`test_wave1_cross_monitor_row_coherence_staleness_and_v4_fields`, `test_v4_cross_monitor_wow_deltas_and_energy_fuel`, `test_nvda_and_avgo_ai_semis_profiles_peers_boundary_and_credit`, `test_nvda_c4_c5_c6_inventory_ornn_credit_spread_and_smh_overlap`).

**Scope:** Row-coherent `<= 7d` ingestion of upstream macro CSVs (`gpu-rent`, `ai-credit`, `fedwatch`, `positioning`), WoW deltas (`4–14d` lookback), Henry Hub `NG` / `$0 UNG` power fuel inputs, and `TICKER_PROFILES` + `watchlist.json` routing.

## 1. Row-Coherent CSV Snapshot & WoW Deltas (`_load_csv_snapshot`)

Cross-row column stitching (attaching an older value to the latest date silently) is **forbidden**:
1. Sort valid ISO-dated rows chronologically; take `latest_row = rows[-1]` and `row_age_days = (ref_date - latest_date).days` (future rows `> ref_date + 1d` clamp to `0`).
2. **Staleness Guard (`> max_age_days`, default `7`):** Return `{"_meta": {"date": latest_date_str, "age_days": row_age_days, "stale": True, "col_dates": {}, "wow_deltas": {}}}` with **zero** numeric/regime fields (downstream scorecard fires fail-closed `cap_veto`).
3. **Fresh Row (`<= 7d`):** Populate non-empty fields from `latest_row` (`col_dates[col] = latest_date_str`). Declared `fallback_cols` (`crwv_bond_5y_bp`, `hyperscaler_bond_5y_bp`) scan backward within `<= 7d` and render inline `[YYYY-MM-DD]` whenever `col_date != latest_date_str`.
4. **WoW Deltas (`wow_deltas`):** For declared `wow_cols`, diff against the row closest to `7d` earlier inside `[4, 14]` calendar days:
   - `ai-credit-history.csv`: `crwv_5y_bp`, `orcl_5y_bp`, `crwv_bond_5y_bp` (bp WoW)
   - `fedwatch-history.csv`: `us10y`, `real_10y` (bp WoW)
   - `gpu-rent-history.csv`: `nebius_b300`, `settle_{b300,b200,h200}`, `ornn_{b300,h100}`, `otpi_{closed,open}`
   - `positioning-history.csv`: `vix`, `skew`

## 2. Upstream Column Mapping & Power Fuel Input

- **`positioning-history.csv`:** Maps 6 positioning regimes, `cta_score_effective` (prefers notional-weighted `cta_weighted_score`, legacy `cta_score` fallback), `pm_score` (`-14..+11`) / `pm_call`, `vix`, `skew`, `vix_ratio`, `move`, and `ccc_oas_bp` (also surfaced in AI Credit read-across with `[DISTRESSED]` `>= 1,100 bp`).
- **`fedwatch-history.csv`:** `us10y`, `real_10y`, `be_10y`, `regime` + WoW bp deltas.
- **`ai-credit-history.csv`:** `crwv_5y_bp`, `orcl_5y_bp`, `ford_5y_bp`, `stress_regime`, `transmission_stage`, `desk_directive` + sparse fallback (`<= 7d`) for `crwv_bond_5y_bp` / `hyperscaler_bond_5y_bp`. Renders `ORCL` tiers (`[ACUTE >=400 bp]` / `[ELEVATED 250–400 bp]`) for `dc_offtaker` (`BE`, `EROC`); for `ai_hyperscaler` (`NVDA`, `AVGO`), renders `CRWV 5Y CDS` as `_(info only)_` with zero single-name penalty/veto.
- **`gpu-rent-history.csv`:** `nebius_*`, `settle_*`, `coreweave_*`, `ornn_*` (`b300`/`b200`/`h200`/`h100`), `otpi_{closed,open}`. Renders `GPU Pricing Power` (`NBIS`) and `AI Compute Demand Pulse` (`BE`/`EROC`/`NVDA`/`AVGO`, preferring Ornn OCPI over Gloom); appends `B300/H100` generational multiple for `ai_semis`/`ai_neocloud` and `AI Inference Token Economics (Ornn OTPI)` (`Closed/Open` multiple) when both OTPI fields exist.
- **Power Fuel (`fetch_natgas_fuel_context`, `"energy"` link on `BE`, `EROC`):** With `TAURIC_API_KEY`, fetches `/v1/futures/NG/continuous/{quote,history?limit=25}` (cached/day in `/tmp`, **never read when `api_key == ""`**); always attaches `$0` Finviz `UNG` companion/fallback. Feedstock notes: `1M <= -8%` tailwind, `>= +12%` rising-cost watch.

## 3. Config-Driven Ticker Profiles (`TICKER_PROFILES` & `watchlist.json`)

`config_from_env` auto-loads `data/watchlist.json` overrides via `load_watchlist_entry`; `resolve_ticker_profile(ticker, watchlist_entry)` merges over built-in profiles:

| Ticker | `theme` | `sector_type` | `macro_links` | `rate_sensitivity` | `credit_exposure` | `benchmarks` | `factor_benchmark` |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **`NBIS`** | `ai_neocloud` | `general` | `gpu, credit, fedwatch, positioning` | `real_10y` | `neocloud_crwv` | `SMH, QQQ, GRID, SPY` | `SMH` |
| **`BE`** | `ai_power_grid` | `general` | `gpu, credit, fedwatch, positioning, energy` | `real_10y` | `dc_offtaker` | `SMH, GRID, XLU, SPY` | `GRID` |
| **`EROC`** | `ai_power_grid` | `general` | `gpu, credit, fedwatch, positioning, energy` | `real_10y` | `dc_offtaker` | `GRID, SMH, XLU, SPY` | `GRID` |
| **`RKT`** | `mortgage_fintech` | `financials` | `fedwatch, positioning` | `nominal_10y_mortgage` | `none` | `SPY, XLF` | `XLF` |
| **`NVDA` / `AVGO`** | `ai_semis` | `general` | `gpu, credit, fedwatch, positioning` | `real_10y` | `ai_hyperscaler` | `SMH, QQQ, SPY` | `SMH` |
| **Default** | `us_equity` | `general` | `fedwatch, positioning` | `real_10y` | `none` | `SPY, QQQ` | `QQQ` |

Optional `peers` override in `watchlist.json` supersedes `PEER_GROUPS`.

**Provenance & Calibration:** `cross_monitor_csvs` is `ok` iff all CSV links in `macro_links` exist and are `<= 7d` (enforced in both live loader and `_build_stock_feed_states` fallback); `"energy"` maps to `energy_fuel`. Tier A: row coherence, `col_date`, `wow_deltas`, `cta_weighted_score`. Tier B: `10Y + 1.75%–2.15%` 30Y mortgage band. Tier C: shared cross-monitor TTL & rates/credit cutoffs ([`pm-decision-framework.md`](../pm-decision-framework.md) §1.1), `CCC >= 1,100 bp` display tag, fuel `<= -8%` / `>= +12%`.

## 4. Invariants & Test Traceability (`test_monitor_stock_institutional.py`)

| ID | Invariant | Enforcing Test |
| :--- | :--- | :--- |
| **INV-XM-1** | Sparse fallback columns (`crwv_bond_5y_bp`) record true `col_date` and annotate `[YYYY-MM-DD]` when `col_date != latest_date`. | `test_wave1_cross_monitor_row_coherence_staleness_and_v4_fields` |
| **INV-XM-2** | CSV `> 7d` sets `stale=True`, emits zero numeric fields, marks `cross_monitor_csvs` `degraded` (live + fallback), and suppresses stale numeric backdrops. | `test_wave1_cross_monitor_row_coherence_staleness_and_v4_fields`, `test_v4_watchlist_wiring_and_provenance_fixes` |
| **INV-XM-3** | `cta_weighted_score` supersedes `cta_score`; `pm_score`, `pm_call`, `move`, and `ccc_oas_bp` propagate cleanly. | `test_wave1_cross_monitor_row_coherence_staleness_and_v4_fields`, `test_v4_cross_monitor_wow_deltas_and_energy_fuel` |
| **INV-XM-4** | Unknown ticker (`"ACME"`) resolves to `DEFAULT_TICKER_PROFILE`; `NVDA`/`AVGO` resolve to `ai_semis`; `watchlist.json` overrides apply automatically. | `test_wave1_cross_monitor_row_coherence_staleness_and_v4_fields`, `test_v4_watchlist_wiring_and_provenance_fixes`, `test_nvda_and_avgo_ai_semis_profiles_peers_boundary_and_credit` |
| **INV-XM-5** | Exact `[4, 14]`-day `wow_deltas`; zero-key fuel isolation from cached Tauric `NG` with `$0 UNG` fallback; Ornn OCPI/OTPI rendering. | `test_v4_cross_monitor_wow_deltas_and_energy_fuel`, `test_nvda_c4_c5_c6_inventory_ornn_credit_spread_and_smh_overlap` |
