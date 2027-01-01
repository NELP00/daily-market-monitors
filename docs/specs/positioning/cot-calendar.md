# CFTC COT Caveats, Flow Calendar, Cross-CSV Staleness & Macro Credit Spec

**Document Version:** `4.0`  
**Effective Date:** `2026-12-28`  
**Status:** Normative logic specification for [`parse_cftc_cot_rows`](../../../scripts/monitors/monitor_positioning.py), [`fetch_cftc_cot`](../../../scripts/monitors/monitor_positioning.py), [`is_quarterly_roll_date`](../../../scripts/monitors/monitor_positioning.py), [`_vix_expiration`](../../../scripts/monitors/monitor_positioning.py), [`us_market_date`](../../../scripts/monitors/monitor_positioning.py), [`compute_mechanical_calendar`](../../../scripts/monitors/monitor_positioning.py), [`read_cross_monitor_context`](../../../scripts/monitors/monitor_positioning.py), [`parse_tauric_move_history`](../../../scripts/monitors/monitor_positioning.py), and [`parse_tauric_credit_spreads`](../../../scripts/monitors/monitor_positioning.py)  
**Verified By:** [`tests/python/monitors/test_monitor_positioning.py`](../../../tests/python/monitors/test_monitor_positioning.py) (`test_regime_classification_calendar_and_pm_scorecard`, `test_cot_calendar_and_cross_csv_staleness_spec`, `test_tauric_move_credit_vts_parsers_and_provenance`, `test_v4_tauric_options_walls_vixpiration_cot_staleness_and_provenance`)

---

## 1. Single Purpose

This spec governs **non-price structural positioning, deterministic flow calendars, and cross-asset macro/credit ingestion**:
1. Pure parsing, 52-week percentile & Z-score normalization, 4-week `% OI` flow velocity, `> 14d` staleness rejection, and distortion-caveat tagging of CFTC Traders in Financial Futures (TFF) COT rows.
2. US-Eastern-date evaluation of deterministic equity flow windows (`VIXpiration`, Monthly OpEx / Quad Witching, Month/Quarter-End rebalance, buyback blackout, thin-liquidity tape).
3. Staleness-bounded (`<= 7d`) ingestion and provenance reporting of local cross-monitor CSVs (`fedwatch-history.csv`, `ai-credit-history.csv`) plus optional Tauric `MOVE` & Corporate OAS rating-ladder parsers feeding Signal 9.

It is intentionally separate from:
- **PM Book Directive Scorecard** (`docs/specs/positioning/scorecard.md`), which consumes `es_cot_pct`, `rty_cot_pct`, `vix_cot_pct`, `jpy_cot_pct`, `cot_stale` (Signal 8), and `real_10y`/`orcl_cds`/`crwv_cds`/`move_spot`/`ccc_oas_bp` (Signal 9).
- **Headline Regime Classification** (`docs/specs/positioning/regime.md`), which consumes non-stale `es_pct`.

---

## 2. CFTC TFF COT Parsing, Z-Scores & Staleness (`parse_cftc_cot_rows`)

Network fetching (`fetch_cftc_cot`, Socrata endpoint `gpe5-46if.json`, `$limit=1000`, ordered `report_date_as_yyyy_mm_dd DESC`) delegates all computation to the pure function `parse_cftc_cot_rows(rows, *, ref_date=None, max_age_days=14)`.

### 2.1 Tracked Contract Universe (`COT_CONTRACTS`)

| CFTC Market Code | Symbol | Contract Name |
| :---: | :---: | :--- |
| `13874A` | `ES` | S&P 500 E-Mini |
| `209742` | `NQ` | Nasdaq-100 E-Mini |
| `239742` | `RTY` | Russell 2000 E-Mini |
| `043602` | `ZN` | 10Y US Treasury |
| `1170E1` | `VIX` | CBOE VIX Futures |
| `097741` | `JPY` | Japanese Yen (6J) |

### 2.2 Sorting, Deduplication, Position Math & Staleness (Tier A Identities + Tier C TTL)
For each `(code, sym, label)` in `COT_CONTRACTS`:
1. Filter rows matching `cftc_contract_market_code == code` with a non-empty `report_date_as_yyyy_mm_dd[:10]`.
2. Sort strictly **descending by ISO date** and deduplicate by date (retaining the first record per date).
3. Compute net contracts: `net = int(float(long or 0)) - int(float(short or 0))` for Leveraged Funds (`lev_net`), Asset Managers (`am_net`), and Dealers (`dealer_net`).
4. Compute changes & velocity:
   - `lev_wow = lev_net - prev_1w_lev_net` (`None` if `< 2` unique dates)
   - `lev_4w = lev_net - prev_4w_lev_net` (`None` if `< 5` unique dates)
   - `lev_4w_pct_oi = round((lev_4w / oi) * 100.0, 1)` iff `lev_4w is not None and oi > 0`, else `None`
5. Compute 52-week normalization over `deduped[:52]`:
   - `lev_52w_pct` and `am_52w_pct` via `compute_percentile`
   - `lev_zscore = round((lev_net - mean(hist_nets)) / stdev(hist_nets), 2)` using sample standard deviation (`statistics.stdev`) iff `len(hist_nets) >= 4` and `stdev > 0`, else `None`
   - `lev_pct_oi = round((lev_net / oi) * 100.0, 1)` iff `oi > 0`, else `0.0`
6. **Staleness Guard (`COT_MAX_AGE_DAYS = 14`):**
   - CFTC publishes Tuesday close on Friday afternoon (3–10 calendar days normal lag including US holiday weeks). Rows with `(ref_date - report_date).days > max_age_days` set `stale = True`, append `"STALE (<N>d old — omitted from scoring)"` to `caveat`, mark `cftc_cot` as `DEGRADED` in Section 6 `Feed Provenance & Health`, and are auto-excluded from Scorecard Signal 8 (`cot_stale=True`) and Regime `es_pct` (`es_pct=None`).

### 2.3 Distortion Caveat Rules

| Symbol | Exact Condition | Caveat Tag |
| :---: | :--- | :--- |
| `ZN` | `lev_net < 0` **AND** `am_net > 0` **AND** `abs(lev_pct_oi) >= 20.0` | `Basis trade (NOT directional)` |
| `ES` | `lev_net < 0` **AND** `am_net > 0` | `Index hedge/arb vs Asset Mgr long` |
| `VIX` | `lev_net < 0` **AND** `lev_52w_pct is not None and lev_52w_pct <= 20.0` | `Short-vol squeeze fuel if <=20th pct` *(else `Vol carry / tail hedge`)* |
| `JPY` | `lev_net < 0` **AND** `am_net < 0` | `Yen carry funding short` *(else `FX macro positioning`)* |
| `ES`, `NQ`, `RTY`, `ZN` | `is_quarterly_roll_date(report_date)` *(±7 calendar days of Mar/Jun/Sep/Dec 3rd Friday; invalid date string → `False`; appended independently)* | `Roll-week WoW noise` |
| Any | `stale == True` *(appended independently)* | `STALE (<N>d old — omitted from scoring)` |
| Any | No caveat triggered above | `Directional fast-money read` |

---

## 3. US-Market Date & Mechanical Flow Calendar

### 3.1 US-Market Reference Date (`us_market_date(now_utc)`)
Converts `now_utc` (treating naive datetimes as UTC) to `ZoneInfo("America/New_York").date()` (falling back to fixed `UTC-5` if `tzdata` is unavailable) so scheduled runs at `22:35 UTC` (`06:35 HKT` next day) never suffer an off-by-one US calendar shift.

### 3.2 Deterministic Flow Windows (`compute_mechanical_calendar(ref_date, spy_rel_vol=None)`)
Returns all active flags in order (or `[("Clean Flow Window", ...)]` if none fire):
1. **`VIXpiration Window` (Tier A CBOE rule):** `_vix_expiration(year, month) = _third_friday(next_year, next_month) - timedelta(days=30)` (the Wednesday 30 calendar days prior to the *following* month's 3rd Friday). Active when `-1 <= (vixp - ref_date).days <= 3`.
2. **OpEx / Quad Witching (Tier A OCC rule):** `-2 <= (third_friday - ref_date).days <= 5` (`Quad Witching OpEx` in Mar/Jun/Sep/Dec, else `Monthly OpEx`).
3. **Month/Quarter-End Rebalance (Tier C window):** `0 <= (month_end - ref_date).days <= 5` (`Quarter/Year-End Rebalance` in Mar/Jun/Sep/Dec, else `Month-End Rebalance`).
4. **Buyback Blackout Window (Tier C EventVestor/10-Q/10-K heuristic):** `(1,5)..(2,10)` (audited Q4 10-K; December stays open ~92% per EventVestor), `(3,25)..(4,30)`, `(6,25)..(7,31)`, or `(9,25)..(10,31)`.
5. **Thin Liquidity / Holiday Book-Depth Risk (Tier C):** `spy_rel_vol < 0.65` emits `Thin Liquidity Tape`; else `(12,22)..(1,3)` emits `Holiday Week / Book-Depth Risk`.

---

## 4. Cross-Monitor CSV Staleness Guard & Optional Tauric Macro Parsers

### 4.1 Local Cross-Monitor CSVs (`read_cross_monitor_context`, `CROSS_CONTEXT_MAX_AGE_DAYS = 7`)
- **`fedwatch-history.csv`:** Reads last row having valid `us10y` or `real_10y`; extracts `date`, `us10y`, `real_10y`, `regime`.
- **`ai-credit-history.csv`:** Reads last row having valid `orcl_5y_bp` or `crwv_5y_bp`; extracts `date`, `orcl_5y_bp` (`orcl_cds`), `crwv_5y_bp` (`crwv_cds`), `ford_5y_bp` (`ford_cds`).
- When `ref_date` is provided and `(ref_date - row_date).days > max_age_days`: sets `rates_stale = True` / `credit_stale = True`, **omits** numeric fields so dead upstream jobs cannot fire Signal 9 vetoes, and surfaces `DEGRADED (stale Xd > 7d; omitted from Signal 9)` in Section 6 `Feed Provenance & Health`.
- Executive Snapshot Cross-Asset veto banner aligns 1:1 with Signal 9: `real_10y >= 2.50` **OR** `orcl_cds >= 250.0` **OR** `crwv_cds >= 800.0`.

### 4.2 Optional Tauric Macro/Credit Parsers (`parse_tauric_move_history`, `parse_tauric_credit_spreads`)
- **`MOVE` (`/v1/series/us.volatility_index.move/history?interval=1d&limit=60`):** Sorts ascending by date, computes `chg_1w` (`-6` or first bar), `chg_1m` (`-22` or first bar), `pct_60d` (`len >= 5`), and classifies read: `>= 120` (`ACUTE BOND-VOL STRESS`), `>= 100` (`ELEVATED BOND VOL`), `>= 85` (`Moderate`), else `Contained (< 85)`.
- **Corporate OAS Ladder (`/v1/markets/credit/spreads`):** Converts percentage-point spreads to integer bps (`round(val * 100.0, 0)`), computes `ccc_bb_bp = CCC - BB` and `hy_ig_bp = BB - BBB`, sets `distress = (ccc_bp >= 1000.0 or ccc_bb_bp >= 700.0)`, and classifies read (`distress` > `bb_bp >= 350.0` > orderly).

---

## 5. Mandatory Logic Audit Invariants & Test Traceability

| ID | Invariant | Enforcing Unit Test (`tests/python/monitors/test_monitor_positioning.py`) |
| :--- | :--- | :--- |
| **INV-CC-1** | **Out-of-Order, Duplicate & Z-Score COT Safety:** `parse_cftc_cot_rows` deduplicates dates, sorts descending, handles `oi == 0` (`lev_pct_oi == 0.0`), and computes exact `lev_wow`, `lev_4w`, `lev_4w_pct_oi`, `lev_zscore`, and distortion caveats. | `test_cot_calendar_and_cross_csv_staleness_spec`, `test_v4_tauric_options_walls_vixpiration_cot_staleness_and_provenance` |
| **INV-CC-2** | **COT Staleness Rejection (`> 14d`):** Rows older than 14 days set `stale = True`, append `STALE` caveat, degrade `cftc_cot` provenance, and are excluded from Scorecard Signal 8 and Regime `es_pct`. | `test_v4_tauric_options_walls_vixpiration_cot_staleness_and_provenance`, `test_v4_scorecard_and_regime_audit_fixes` |
| **INV-CC-3** | **US-Market vs. HKT Date Alignment:** `us_market_date(2026-12-28 22:35 UTC)` returns `2026-12-28` (EST), NOT `2026-12-29` (HKT); malformed dates in `is_quarterly_roll_date` return `False`. | `test_cot_calendar_and_cross_csv_staleness_spec` |
| **INV-CC-4** | **Exact `VIXpiration` & Flow Calendar Windows:** `_vix_expiration(2026, 5) == 2026-05-20`, `_vix_expiration(2026, 12) == 2026-12-16`; `VIXpiration Window`, OpEx/Quad Witching, Month/Quarter-End, Buyback Blackout, Thin Liquidity, and `Clean Flow Window` match exact boundaries. | `test_regime_classification_calendar_and_pm_scorecard`, `test_cot_calendar_and_cross_csv_staleness_spec`, `test_v4_tauric_options_walls_vixpiration_cot_staleness_and_provenance`, `test_v2_calendar_holidays_blackout_and_qtd_rebalance` |
| **INV-CC-5** | **Cross-CSV Staleness Rejection & Executive Snapshot Veto Parity:** Rows `> 7d` omit numeric fields and surface `DEGRADED`; `orcl_cds >= 250.0` triggers the Executive Snapshot veto banner. | `test_cot_calendar_and_cross_csv_staleness_spec`, `test_v4_scorecard_and_regime_audit_fixes`, `test_v4_tauric_options_walls_vixpiration_cot_staleness_and_provenance` |
| **INV-CC-6** | **Tauric `MOVE` / `OAS` / `VTS` Parsing & Zero-Key Degradation:** Valid payloads parse cleanly; unset `TAURIC_API_KEY` records `unavailable` with `retryable=False`. | `test_tauric_move_credit_vts_parsers_and_provenance`, `test_v4_tauric_options_walls_vixpiration_cot_staleness_and_provenance` |

---

## Logic v2 Amendment (2027-01)
- `_us_market_holidays` / `_prev_trading_day` adjust monthly OpEx (e.g., Good Friday -> Thursday), VIXpiration, Quad Witching roll checks, and month-end dates to the prior NYSE trading day.
- Buyback blackout windows cover `(1,5)–(2,10)` (Q4 10-K; December stays open ~92% per EventVestor), `(3,25)–(4,30)`, `(6,25)–(7,31)`, and `(9,25)–(10,31)`.
- `compute_mechanical_calendar` accepts optional `spy_qtd_pct` and `tlt_qtd_pct` to classify pension rebalance direction (`SPY − TLT >= +2%` → equity selling / bond buying; `<= -2%` → equity buying / bond selling).
