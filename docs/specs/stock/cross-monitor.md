# Stock Monitor (`v4`) — Cross-Monitor Macro CSV Ingestion, Power Fuel & Ticker-Profile Routing Spec

**Document Version:** `4.0`  
**Effective Date:** `2026-12-28`  
**Status:** Normative logic specification for [`_load_csv_snapshot`](../../../scripts/monitors/monitor_stock.py), [`load_watchlist_entry`](../../../scripts/monitors/monitor_stock.py), [`resolve_ticker_profile`](../../../scripts/monitors/monitor_stock.py), [`load_cross_monitor_context`](../../../scripts/monitors/monitor_stock.py), [`fetch_natgas_fuel_context`](../../../scripts/monitors/monitor_stock.py), and Section 1B macro read-across rendering in [`build_markdown`](../../../scripts/monitors/monitor_stock.py)  
**Verified By:** [`tests/python/monitors/test_monitor_stock_institutional.py`](../../../tests/python/monitors/test_monitor_stock_institutional.py) (`test_wave1_cross_monitor_row_coherence_staleness_and_v4_fields`, `test_v4_cross_monitor_wow_deltas_and_energy_fuel`)

---

## 1. Single Purpose

This spec governs **how `monitor_stock.py` reads upstream repo history CSVs (`gpu-rent-history.csv`, `ai-credit-history.csv`, `fedwatch-history.csv`, `positioning-history.csv`), computes row-coherent WoW macro deltas (`4–14d` lookback), enforces `<= 7d` freshness TTLs, fetches natural-gas power fuel economics (`Henry Hub NG` / `$0 UNG`), and maps macro/sector backdrops to any watchlist ticker via config-driven profiles auto-loaded from `data/watchlist.json`**.

It is intentionally separate from:
- **System provenance & `stocks-history.csv` persistence** (`docs/specs/stock/architecture-provenance.md`).
- **Pure PM scorecard & sizing synthesis** (`docs/specs/stock/scorecard.md`), which consumes the normalized, freshness-guarded `cross_context` dict emitted here.

---

## 2. Row-Coherent CSV Snapshot Contract & WoW Deltas (`_load_csv_snapshot`)

### 2.1 Why Cross-Row Column Stitching Is Forbidden
A naive "keep latest non-empty value per column across all rows" loader silently attaches an older row's value (e.g., `2026-12-23` `crwv_bond_5y_bp = 1065.1`) to the latest row's `date` (`2026-12-24`) when the latest row has blank holiday cells. This **MUST NOT** happen.

### 2.2 Strict Row-Coherent Resolution & WoW Lookback Rules
Given `csv_path`, `ref_date: dt.date`, `max_age_days: int = 7`, `fallback_cols`, and `wow_cols`:
1. Filter rows to those with a valid ISO `date` (`YYYY-MM-DD`) and sort chronologically by `date`.
2. Select `latest_row = rows[-1]` and compute `row_age_days = (ref_date - latest_date).days`.
3. **File-Level Staleness Guard (`> max_age_days`):**
   - If `row_age_days > max_age_days` (`> 7` calendar days), return:
     ```python
     {"_meta": {"date": latest_date_str, "age_days": row_age_days, "stale": True, "col_dates": {}, "wow_deltas": {}}}
     ```
   - All numeric/regime fields **MUST** be omitted so stale upstream CSVs can **never** fire live macro vetoes or render false current-day backdrops.
4. **Fresh Row (`row_age_days <= max_age_days`):**
   - Populate all non-empty fields from `latest_row` directly, recording `col_dates[col] = latest_date_str`.
   - **Explicit Secondary Fallback (`fallback_cols`):** For explicitly declared sparse columns (e.g., `crwv_bond_5y_bp`, `hyperscaler_bond_5y_bp` in `ai-credit-history.csv`), scan backward within `max_age_days` of `ref_date`, record true `col_dates[col]`, and annotate `[YYYY-MM-DD]` inline when `col_date != latest_date_str`.
   - **WoW Macro Momentum Deltas (`wow_deltas`, `v4.0`):** For declared `wow_cols`, find the prior row closest to `7` calendar days earlier inside the `[4, 14]`-day lookback window (`4 <= (latest_date - prior_date).days <= 14`) and compute `latest_val - prior_val` (stored in `_meta["wow_deltas"][col]`):
     - `ai-credit-history.csv`: `crwv_5y_bp`, `orcl_5y_bp` (rendered inline as `(-20.8 bp WoW)`, `(+1.0 bp WoW)`).
     - `fedwatch-history.csv`: `us10y`, `real_10y` (rendered inline in bps as `(+6 bp WoW)`, `+3bp`).
     - `gpu-rent-history.csv`: `settle_b300`, `settle_b200`, `settle_h200`, `ornn_b300`, `ornn_h100`, `otpi_closed`, `otpi_open`.
     - `positioning-history.csv`: `vix`, `pm_score`.
5. **Future-Dated Rows:** Rows dated `> ref_date + 1 day` are clamped to `age_days = 0`.

---

## 3. Canonical v4 Upstream Column Mapping & Power Fuel Input

### 3.1 `positioning-history.csv` (Synced with `positioning v4`)
| Logical Field | Primary Column | Legacy Fallback | Notes |
| :--- | :--- | :--- | :--- |
| `regime` | `regime` | — | Canonical 5-label positioning regime |
| `cta_score_effective` | `cta_weighted_score` | `cta_score` | **MUST** prefer notional-weighted `cta_weighted_score` (`50% SPY / 35% QQQ / 15% IWM`); fall back to `cta_score` only when blank. |
| `pm_score` / `pm_call` | `pm_score`, `pm_call` | — | `-17..+12` PM positioning scorecard & 5-band directive |
| `vix`, `skew`, `vix_ratio` | `vix`, `skew`, `vix_ratio` | — | Settled CBOE volatility anchors |
| `move`, `ccc_oas_bp` | `move`, `ccc_oas_bp` | — | Rates-vol & US HY CCC distressed-credit tail marker (`ccc_oas_bp` is also surfaced inline in AI Credit read-across with `[DISTRESSED]` when `>= 1,000 bp` and `[STRESSED]` when `>= 850 bp`) |

### 3.2 `fedwatch-history.csv`, `ai-credit-history.csv`, `gpu-rent-history.csv`
- `fedwatch-history.csv`: `us10y`, `real_10y`, `be_10y`, `regime` + WoW bp deltas.
- `ai-credit-history.csv`: `crwv_5y_bp`, `orcl_5y_bp`, `ford_5y_bp` + WoW bp deltas; sparse fallback (`<= 7d`) for `crwv_bond_5y_bp` and `hyperscaler_bond_5y_bp` with inline `[YYYY-MM-DD]`. `ORCL 5Y CDS` tier labels (`[ACUTE >=400 bp]` / `[ELEVATED (250–400 bp)]`) render for `dc_offtaker` names (`BE`, `EROC`). For `ai_hyperscaler` names (`NVDA`, `AVGO`), `CRWV 5Y CDS` renders as `Neocloud Counterparty CRWV 5Y CDS ... _(info only)_` with zero single-name scorecard penalty/veto.
- `gpu-rent-history.csv`: `nebius_{b300,b200,h200,h100}`, `settle_{b300,b200,h200,h100}`, `coreweave_{b300,b200,h200,h100}`, `ornn_{b300,b200,h200,h100}`, `otpi_{closed,open}`. Rendered as `GPU Pricing Power` for `NBIS` and as **`AI Compute Demand Pulse (GPU Spot Rent)`** for `ai_power_grid` (`BE`, `EROC`) and `ai_semis` (`NVDA`, `AVGO`, preferring Ornn OCPI with Gloom fallback). For `ai_semis` and `ai_neocloud`, appends the `B300/H100` generational multiple (matched Ornn, fallback Gloom); when `otpi_closed` and `otpi_open` are both populated, emits **`AI Inference Token Economics (Ornn OTPI)`** showing the `Closed/Open` frontier moat multiple.

### 3.3 Power Fuel Input Economics (`fetch_natgas_fuel_context`, `v4.0`)
Activated whenever `"energy"` is in `profile["macro_links"]` (`BE`, `EROC`):
- **Primary (`TAURIC_API_KEY` set):** Fetches `/v1/futures/NG/continuous/quote` and `/v1/futures/NG/continuous/history?limit=25` (cached once per day in `/tmp/dmm_stock_cache_<date>.json` — **never read when `api_key == ""`** to guarantee zero-key isolation) for Henry Hub natural gas price (`$/MMBtu`), 1D `%`, and 1M `%`.
- **`$0` Always-On Companion / Fallback:** Attaches Finviz `UNG` (`Price`, `1W`, `1M`, `YTD`) so pure `$0` zero-key runs still surface fuel-cost direction cleanly.
- **Feedstock Transmission Note:** When 1M change `<= -8%`, annotates `_lower feedstock cost tailwind for behind-the-meter fuel-cell & gas-turbine $/kWh_`; when `>= +12%`, annotates `_rising feedstock cost watch for onsite gas generation economics_`.

---

## 4. Config-Driven Ticker Macro-Profile Routing (`TICKER_PROFILES` & `watchlist.json` Wiring)

### 4.1 Production `watchlist.json` Auto-Loading (`load_watchlist_entry`)
In `v4.0`, `config_from_env()` automatically calls `load_watchlist_entry(ticker)` against `data/watchlist.json`, making per-ticker profile overrides (`theme`, `sector_type`, `macro_links`, `rate_sensitivity`, `credit_exposure`, `benchmarks`, `factor_benchmark`, `peers`) active in production without modifying Python code.

### 4.2 Profile Schema (`resolve_ticker_profile(ticker, watchlist_entry=None)`)
| Field | Default (`DEFAULT_TICKER_PROFILE`) | Built-In `v4.0` Profiles |
| :--- | :--- | :--- |
| `theme` | `"us_equity"` | `NBIS`: `"ai_neocloud"`, `BE`/`EROC`: `"ai_power_grid"`, `RKT`: `"mortgage_fintech"` |
| `sector_type` | `"general"` | `RKT`: `"financials"`; `NBIS`/`BE`/`EROC`: `"general"` |
| `macro_links` | `("fedwatch", "positioning")` | `NBIS`: `("gpu", "credit", "fedwatch", "positioning")`; `BE`/`EROC`: `("gpu", "credit", "fedwatch", "positioning", "energy")`; `RKT`: `("fedwatch", "positioning")` |
| `rate_sensitivity` | `"real_10y"` | `RKT`: `"nominal_10y_mortgage"` (`>= 4.75%`); `NBIS`/`BE`/`EROC`/default: `"real_10y"` (`>= 2.50%`) |
| `credit_exposure` | `"none"` | `NBIS`: `"neocloud_crwv"` (`CRWV >= 1,000/1,300 bp`); `BE`/`EROC`: `"dc_offtaker"` (`ORCL >= 250/400 bp`) |
| `benchmarks` | `("SPY", "QQQ")` | `NBIS`: `("SMH", "QQQ", "GRID", "SPY")`; `BE`: `("SMH", "GRID", "XLU", "SPY")`; `EROC`: `("GRID", "SMH", "XLU", "SPY")`; `RKT`: `("SPY", "XLF")` |
| `factor_benchmark` | `"QQQ"` *(fallback)* | `NBIS`: `"SMH"`; `BE`/`EROC`: `"GRID"`; `RKT`: `"XLF"` |
| `peers` *(optional override)* | `None` *(uses `PEER_GROUPS`)* | Optional list of peer tickers in `data/watchlist.json` |

---

## 5. Provenance & Rendering Rules

- `load_cross_monitor_context` populates `feed_states["cross_monitor_csvs"]` (`ok` when all CSVs in `macro_links` exist and are fresh `<= 7d`; `degraded` if any is missing or stale). Non-CSV link `"energy"` is handled separately by `fetch_natgas_fuel_context` → `feed_states["energy_fuel"]`.
- `_build_stock_feed_states` fallback path ALSO inspects `_meta["stale"]` across loaded CSV entries so direct `build_markdown` callers without pre-populated `feed_states` still report `DEGRADED` on stale macro CSVs.

---

## 6. Parameter Calibration & Model-Tier Disclosure

- **Tier A:** Row-date coherence, `col_date` attribution, `wow_deltas` (`4–14d` lookback), and `cta_weighted_score` selection.
- **Tier B:** `10Y UST + 1.75%–2.15%` 30Y mortgage spread approximation for `mortgage_fintech`.
- **Tier C:** `CROSS_CONTEXT_MAX_AGE_DAYS = 7` staleness TTL; `10Y UST >= 4.75%` (`RKT`) and `10Y Real >= 2.50%` (`real_10y`); `CRWV 5Y CDS >= 1,000 / 1,300 bp`; `ORCL 5Y CDS >= 250 / 400 bp`; `US HY CCC OAS >= 850 / 1,000 bp`; NG/UNG 1M `<= -8%` / `>= +12%` feedstock tags.

---

## 7. Mandatory Logic Audit Invariants & Test Traceability

| ID | Invariant | Enforcing Unit Test (`tests/python/monitors/test_monitor_stock_institutional.py`) |
| :--- | :--- | :--- |
| **INV-XM-1** | **Zero Cross-Row Date Falsification:** Sparse fallback columns (`crwv_bond_5y_bp`) record their true `col_date` and annotate `[YYYY-MM-DD]` inline when `col_date != latest_date`. | `test_wave1_cross_monitor_row_coherence_staleness_and_v4_fields` |
| **INV-XM-2** | **Hard `> 7d` Staleness Suppression:** A CSV older than `7d` sets `stale=True`, emits zero numeric fields, marks `cross_monitor_csvs` `degraded` (including in `_build_stock_feed_states` fallback), and cannot fire macro vetoes. | `test_wave1_cross_monitor_row_coherence_staleness_and_v4_fields`, `test_v4_watchlist_wiring_and_provenance_fixes` |
| **INV-XM-3** | **v4 Positioning Column Parity & CCC OAS:** `cta_weighted_score` supersedes `cta_score`; `pm_score`, `pm_call`, `move`, and `ccc_oas_bp` propagate cleanly into macro & AI credit read-across. | `test_wave1_cross_monitor_row_coherence_staleness_and_v4_fields`, `test_v4_cross_monitor_wow_deltas_and_energy_fuel` |
| **INV-XM-4** | **Ticker-Agnostic Profile & `watchlist.json` Override Routing:** Unknown ticker `"NVDA"` resolves cleanly to `DEFAULT_TICKER_PROFILE`; `watchlist_entry` overrides (`peers`, `factor_benchmark`, `benchmarks`, `macro_links`) apply automatically via `load_watchlist_entry`. | `test_wave1_cross_monitor_row_coherence_staleness_and_v4_fields`, `test_v4_watchlist_wiring_and_provenance_fixes` |
| **INV-XM-5** | **WoW Macro Momentum Deltas & Zero-Key Fuel Isolation (`v4`):** `_load_csv_snapshot` computes exact `wow_deltas` from the `[4, 14]`-day prior row; `fetch_natgas_fuel_context` isolates zero-key runs from cached Tauric NG quotes and falls back cleanly to `$0` `UNG`. | `test_v4_cross_monitor_wow_deltas_and_energy_fuel` |
