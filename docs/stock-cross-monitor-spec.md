# Stock Monitor (`v3`) — Cross-Monitor Macro CSV Ingestion & Ticker-Profile Routing Spec

**Document Version:** `3.0`  
**Effective Date:** `2026-12-28`  
**Status:** Normative logic specification for [`_load_csv_snapshot`](../scripts/monitor_stock.py), [`resolve_ticker_profile`](../scripts/monitor_stock.py), [`load_cross_monitor_context`](../scripts/monitor_stock.py), and Section 1B macro read-across rendering in [`build_markdown`](../scripts/monitor_stock.py)  
**Verified By:** [`tests/test_monitor_stock_institutional.py`](../tests/test_monitor_stock_institutional.py) (`test_wave1_cross_monitor_row_coherence_staleness_and_v4_fields`)

---

## 1. Single Purpose

This spec governs **how `monitor_stock.py` reads upstream repo history CSVs (`gpu-rent-history.csv`, `ai-credit-history.csv`, `fedwatch-history.csv`, `positioning-history.csv`), enforces row coherence and freshness TTLs, and maps macro/sector backdrops to any watchlist ticker via config-driven profiles**.

It is intentionally separate from:
- **System provenance & `stocks-history.csv` persistence** (`docs/stock-architecture-provenance-spec.md`).
- **Pure PM scorecard & sizing synthesis** (`docs/stock-scorecard-spec.md`), which consumes the normalized, freshness-guarded `cross_context` dict emitted here.

---

## 2. Row-Coherent CSV Snapshot Contract (`_load_csv_snapshot`)

### 2.1 Why Cross-Row Column Stitching Is Forbidden
A naive "keep latest non-empty value per column across all rows" loader silently attaches an older row's value (e.g., `2026-12-23` `crwv_bond_5y_bp = 1065.1`) to the latest row's `date` (`2026-12-24`) when the latest row has blank holiday cells. This **MUST NOT** happen.

### 2.2 Strict Row-Coherent Resolution Rules
Given `csv_path`, `ref_date: dt.date`, and `max_age_days: int = 7`:
1. Filter rows to those with a valid ISO `date` (`YYYY-MM-DD`) and sort chronologically by `date`.
2. Select `latest_row = rows[-1]` and compute `row_age_days = (ref_date - latest_date).days`.
3. **File-Level Staleness Guard (`> max_age_days`):**
   - If `row_age_days > max_age_days` (strictly greater than `7` calendar days), return:
     ```python
     {"_meta": {"date": latest_date_str, "age_days": row_age_days, "stale": True, "col_dates": {}}}
     ```
   - All numeric/regime fields **MUST** be omitted from the returned dict so stale upstream CSVs can **never** fire live macro vetoes or render false current-day backdrops.
4. **Fresh Row (`row_age_days <= max_age_days`):**
   - Populate all non-empty fields from `latest_row` directly, recording `col_dates[col] = latest_date_str`.
   - **Explicit Secondary Fallback (`fallback_cols`):** Only for explicitly declared sparse columns (e.g., `crwv_bond_5y_bp`, `hyperscaler_bond_5y_bp` in `ai-credit-history.csv` which skip TRACE bond prints on US holidays), if blank on `latest_row`, scan backward through prior rows **within `max_age_days` of `ref_date`**:
     - Populate the column from the most recent non-empty row within TTL.
     - Record its **true** effective date in `_meta["col_dates"][col]` (e.g., `"2026-12-23"`).
     - When rendering any fallback column whose `col_date != latest_date_str`, `build_markdown` **MUST** annotate its true date inline (e.g., `5Y Bond G-Spread 1,065.1 bp [2026-12-23]`). Never stamp an older column with `latest_row["date"]`.
5. **Future-Dated Rows:** Rows dated `> ref_date + 1 day` are clamped to `age_days = 0` (handling UTC+8 HKT vs. US-Eastern date offsets gracefully without falsely rejecting same-morning writes).

---

## 3. Canonical v4 Upstream Column Mapping

### 3.1 `positioning-history.csv` (Synced with `positioning v4`)
| Logical Field | Primary Column | Legacy Fallback | Notes |
| :--- | :--- | :--- | :--- |
| `regime` | `regime` | — | Canonical 5-label positioning regime |
| `cta_score_effective` | `cta_weighted_score` | `cta_score` | **MUST** prefer notional-weighted `cta_weighted_score` (`50% SPY / 35% QQQ / 15% IWM`); fall back to equal-weighted `cta_score` only when `cta_weighted_score` is blank/missing. |
| `pm_score` | `pm_score` | — | `-17..+12` PM positioning scorecard integer |
| `pm_call` | `pm_call` | — | 5-band PM book directive |
| `vix`, `skew`, `vix_ratio` | `vix`, `skew`, `vix_ratio` | — | Settled CBOE volatility anchors |
| `move`, `ccc_oas_bp` | `move`, `ccc_oas_bp` | — | Optional Tauric rates-vol & HY tail-credit markers |

### 3.2 `fedwatch-history.csv`, `ai-credit-history.csv`, `gpu-rent-history.csv`
- `fedwatch-history.csv`: `us10y`, `real_10y`, `be_10y`, `regime` (no sparse column fallback needed).
- `ai-credit-history.csv`: `crwv_5y_bp`, `orcl_5y_bp`, `ford_5y_bp` (primary CDS); sparse fallback allowed within `<= 7d` for `crwv_bond_5y_bp` and `hyperscaler_bond_5y_bp` with explicit inline `[YYYY-MM-DD]` date attribution when `col_date != date`.
- `gpu-rent-history.csv`: `nebius_{b300,b200,h200,h100}`, `settle_{b300,b200,h200,h100}`, `coreweave_{b300,b200,h200,h100}` (no cross-row stitching across distinct GPU rows).

---

## 4. Config-Driven Ticker Macro-Profile Routing (`TICKER_PROFILES`)

Hardcoded `if tk == "RKT"` / `elif tk in ("NBIS", "BE", "EROC")` chains prevent newly added `watchlist.json` tickers from receiving appropriate benchmarks, valuation rules, or macro sensitivities.

### 4.1 Profile Schema (`resolve_ticker_profile(ticker, watchlist_entry=None)`)
Each ticker resolves to a structured profile dictionary (built-in `TICKER_PROFILES` overlaid by any optional fields in `data/watchlist.json` and falling back to `DEFAULT_TICKER_PROFILE` for unknown tickers):

| Field | Type | Default (`DEFAULT_TICKER_PROFILE`) | Built-In Profiles |
| :--- | :--- | :--- | :--- |
| `theme` | `str` | `"us_equity"` | `NBIS`: `"ai_neocloud"`, `BE`: `"ai_power_grid"`, `EROC`: `"ai_power_grid"`, `RKT`: `"mortgage_fintech"` |
| `sector_type` | `str` | `"general"` | `"financials"` for `RKT` (suppresses warehouse-distorted `EV - Mkt Cap` Net Debt & adds `P/B` emphasis); `"general"` for `NBIS`/`BE`/`EROC` |
| `macro_links` | `tuple[str, ...]` | `("fedwatch", "positioning")` | `NBIS`: `("gpu", "credit", "fedwatch", "positioning")`; `BE`/`EROC`: `("credit", "fedwatch", "positioning")`; `RKT`: `("fedwatch", "positioning")` |
| `rate_sensitivity` | `str` | `"real_10y"` | `RKT`: `"nominal_10y_mortgage"` (`10Y UST >= 4.75%` refi freeze); `NBIS`/`BE`/`EROC`/default: `"real_10y"` (`10Y Real >= 2.50%`) |
| `credit_exposure` | `str` | `"none"` | `NBIS`: `"neocloud_crwv"` (`CRWV 5Y CDS >= 1000 bp` overhang + `ORCL`); `BE`/`EROC`: `"dc_offtaker"` (`ORCL` + Hyperscalers) |
| `benchmarks` | `tuple[str, ...]` | `("SPY", "QQQ")` | `NBIS`: `("QQQ", "SMH")`; `BE`/`EROC`: `("SPY", "XLU")`; `RKT`: `("SPY", "XLF")` |

---

## 5. Provenance & Rendering Rules

- `load_cross_monitor_context` populates `feed_states["cross_monitor_csvs"]`:
  - `status="ok"` when all configured `macro_links` CSVs exist and are fresh (`<= 7d`).
  - `status="degraded"` when any configured CSV is missing or `stale=True` (`> 7d`), listing stale/missing file ages explicitly in `detail`/`reason`.
- Section 1B (`### Institutional Relative Value & Macro Read-Across`) renders:
  - Fresh macro bullets with each file's true row `date` (and inline `[YYYY-MM-DD]` tag on any sparse fallback column from an earlier date within TTL).
  - For `positioning`, displays canonical weighted CTA score (`CTA -7/100`), `PM -11` (`pm_score`), and `pm_call` directive alongside `regime`, `VIX`, and `SKEW`.
  - If a configured CSV is stale (`> 7d`), renders an explicit stale notice (`_Stale (>7d, last YYYY-MM-DD) — excluded from active vetoes_`) rather than silently omitting it or firing stale alerts.

---

## 6. Parameter Calibration & Model-Tier Disclosure

- **Tier A:** Row-date coherence, `col_date` attribution, and `cta_weighted_score` selection.
- **Tier B:** `10Y UST + 1.75%–2.15%` 30Y mortgage spread approximation for `mortgage_fintech`.
- **Tier C:** `CROSS_CONTEXT_MAX_AGE_DAYS = 7` staleness TTL; `10Y UST >= 4.75%` (`RKT`) and `10Y Real >= 2.50%` (`real_10y`) sensitivity cutoffs; `CRWV 5Y CDS >= 1,000 / 1,300 bp` overhang tiers.

---

## 7. Mandatory Logic Audit Invariants & Test Traceability

| ID | Invariant | Enforcing Unit Test (`tests/test_monitor_stock_institutional.py`) |
| :--- | :--- | :--- |
| **INV-XM-1** | **Zero Cross-Row Date Falsification:** When `ai-credit-history.csv` has blank `crwv_bond_5y_bp` on `2026-12-24` and `1065.1` on `2026-12-23`, `_load_csv_snapshot` records `date="2026-12-24"` and `col_dates["crwv_bond_5y_bp"]="2026-12-23"`, and rendered Markdown annotates `[2026-12-23]` inline. | `test_wave1_cross_monitor_row_coherence_staleness_and_v4_fields` |
| **INV-XM-2** | **Hard `> 7d` Staleness Suppression:** A CSV whose latest row is `> 7d` older than `ref_date` sets `stale=True`, emits zero numeric macro fields, marks `cross_monitor_csvs` `degraded`, and cannot trigger macro vetoes. | `test_wave1_cross_monitor_row_coherence_staleness_and_v4_fields` |
| **INV-XM-3** | **v4 Positioning Column Parity:** When `positioning-history.csv` has both `cta_score=-17` and `cta_weighted_score=-7` plus `pm_score=-11`, `load_cross_monitor_context` selects `-7` and exposes `pm_score`/`pm_call`. | `test_wave1_cross_monitor_row_coherence_staleness_and_v4_fields` |
| **INV-XM-4** | **Ticker-Agnostic Profile Fallback:** Unknown ticker `"NVDA"` resolves cleanly to `DEFAULT_TICKER_PROFILE` (`fedwatch`, `positioning`, `real_10y`, `SPY`/`QQQ`) and respects optional `watchlist_entry` overrides. | `test_wave1_cross_monitor_row_coherence_staleness_and_v4_fields` |
