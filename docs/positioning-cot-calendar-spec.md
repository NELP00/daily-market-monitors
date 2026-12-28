# CFTC COT Caveats, Flow Calendar & Cross-CSV Staleness Specification

**Status:** Normative logic specification for [`parse_cftc_cot_rows`](../scripts/monitor_positioning.py), [`fetch_cftc_cot`](../scripts/monitor_positioning.py), [`is_quarterly_roll_date`](../scripts/monitor_positioning.py), [`us_market_date`](../scripts/monitor_positioning.py), [`compute_mechanical_calendar`](../scripts/monitor_positioning.py), and [`read_cross_monitor_context`](../scripts/monitor_positioning.py)  
**Verified By:** [`tests/test_monitor_positioning.py`](../tests/test_monitor_positioning.py)

---

## 1. Single Purpose

This spec governs **non-price structural positioning & calendar context**:
1. Pure parsing, 52-week normalization, and distortion-caveat tagging of CFTC Traders in Financial Futures (TFF) COT rows.
2. US-market-date evaluation of deterministic equity flow windows (OpEx/Quad Witching, Month/Quarter-End rebalance, buyback blackout, thin-liquidity tape).
3. Staleness-bounded ingestion of cross-monitor CSVs (`fedwatch-history.csv`, `ai-credit-history.csv`) so dead upstream workflows cannot silently poison Signal 9 macro/credit vetoes.

It is intentionally separate from:
- **PM Book Directive Scorecard** (`docs/positioning-scorecard-spec.md`), which consumes `es_cot_pct`, `rty_cot_pct`, `vix_cot_pct` (Signal 8), `jpy_lev_net` (context only), and `real_10y`/`orcl_cds`/`crwv_cds` (Signal 9).
- **Headline Regime Classification** (`docs/positioning-regime-spec.md`), which consumes `es_pct`.

---

## 2. CFTC TFF COT Parsing & Caveat Tagging (`parse_cftc_cot_rows`)

Network fetching (`fetch_cftc_cot`, `$limit=600` across 6 contracts in `COT_CONTRACTS`) delegates all computation to the pure function `parse_cftc_cot_rows(rows)`.

### 2.1 Sorting, Deduplication & Position Math

For each `(code, sym, label)` in `COT_CONTRACTS` (`ES`, `NQ`, `RTY`, `ZN`, `VIX`, `JPY`):
1. Filter rows matching `cftc_contract_market_code == code` with a valid `report_date_as_yyyy_mm_dd[:10]`.
2. Sort strictly **descending by ISO date** (never assume upstream API ordering) and deduplicate by date (keeping the first record per date).
3. Compute net contracts: `net = int(float(long or 0)) - int(float(short or 0))` for Leveraged Funds (`lev_net`), Asset Managers (`am_net`), and Dealers (`dealer_net`).
4. Compute changes:
   - `lev_wow = lev_net - prev_1w_lev_net` (`None` if `< 2` unique dates)
   - `lev_4w = lev_net - prev_4w_lev_net` (`None` if `< 5` unique dates)
5. Compute `lev_52w_pct` and `am_52w_pct` over `deduped[:52]` via `compute_percentile`.
6. Compute `lev_pct_oi = round((lev_net / oi) * 100.0, 1)` iff `oi > 0`, else `0.0`.

### 2.2 Distortion Caveat Rules

| Symbol | Exact Condition | Caveat Tag |
| :---: | :--- | :--- |
| `ZN` | `lev_net < 0` **AND** `am_net > 0` **AND** `abs(lev_pct_oi) >= 20.0` | `Basis trade (NOT directional)` |
| `ES` | `lev_net < 0` **AND** `am_net > 0` | `Index hedge/arb vs Asset Mgr long` |
| `VIX` | `lev_net < 0` **AND** `lev_52w_pct is not None and lev_52w_pct <= 20.0` | `Short-vol squeeze fuel if <=20th pct` *(else `Vol carry / tail hedge`)* |
| `JPY` | `lev_net < 0` **AND** `am_net < 0` | `Yen carry funding short` *(else `FX macro positioning`)* |
| `ES`, `NQ`, `RTY`, `ZN` | `is_quarterly_roll_date(report_date)` *(appended independently)* | `Roll-week WoW noise` |
| Any | No caveat triggered above | `Directional fast-money read` |

---

## 3. US-Market Date & Mechanical Flow Calendar

### 3.1 US-Market Reference Date (`us_market_date(now_utc)`)

All US equity flow calendars (OpEx, Quarter-End pension rebalance, buyback blackout, holiday tape) **MUST** evaluate against the **US Eastern (`America/New_York`) date** rather than Hong Kong Time (`UTC+8`). At the daily `22:35 UTC` (`06:35 HKT` next day) cron run, `America/New_York` is `17:35 EST` / `18:35 EDT` on the just-completed US session — preventing a 1-day calendar shift.

### 3.2 Quarterly Roll & Flow Windows

- **`is_quarterly_roll_date(date_str)`:** `True` iff `month in (3, 6, 9, 12)` and `abs((d - third_friday(year, month)).days) <= 7`; invalid ISO strings return `False`.
- **`compute_mechanical_calendar(ref_date, spy_rel_vol=None)`** returns all active flags (or `[("Clean Flow Window", ...)]` if none fire):
  1. **OpEx / Quad Witching:** `-2 <= (third_friday - ref_date).days <= 5` (`Quad Witching OpEx` in Mar/Jun/Sep/Dec, else `Monthly OpEx`).
  2. **Month/Quarter-End Rebalance:** `0 <= (month_end - ref_date).days <= 5` (`Quarter/Year-End Rebalance` in Mar/Jun/Sep/Dec, else `Month-End Rebalance`).
  3. **Buyback Blackout Window:** `(3,15)..(4,22)`, `(6,15)..(7,22)`, `(9,15)..(10,22)`, `(12,15)..(12,31)`, or `(1,1)..(1,22)`.
  4. **Thin Liquidity Tape:** `(12,22)..(12,31)`, `(1,1)..(1,3)`, **OR** (`spy_rel_vol is not None and spy_rel_vol < 0.65`).

---

## 4. Cross-Monitor CSV Staleness Guard (`read_cross_monitor_context`)

`read_cross_monitor_context(fedwatch_csv, ai_credit_csv, *, ref_date=None, max_age_days=7)` reads the latest non-empty row from each sibling history CSV:

- Default `CROSS_CONTEXT_MAX_AGE_DAYS = 7` calendar days (tolerates 3–4 day US holiday weekends without false expiry while blocking week-old broken upstream monitors).
- When `ref_date` is provided and the CSV row's ISO `date` is older than `max_age_days` (`(ref_date - row_date).days > max_age_days`):
  - Retain `rates_date` / `rates_age_days` (or `credit_date` / `credit_age_days`) for diagnostics.
  - Set `rates_stale = True` (or `credit_stale = True`).
  - **Omit** stale numeric fields (`us10y`, `real_10y` or `orcl_cds`, `crwv_cds`, `ford_cds`) from the returned context so stale data **cannot trigger Signal 9 macro/credit vetoes**.
- When `ref_date` is `None` or row age `<= max_age_days`: set `*_stale = False` and return all parsed values.

---

## 5. Mandatory Logic Audit Invariants (Enforced by Unit Tests)

1. **Out-of-Order & Duplicate COT Safety:** `parse_cftc_cot_rows` deduplicates duplicate dates and sorts descending regardless of input order, computing exact `lev_wow`, `lev_4w`, and `lev_pct_oi`.
2. **All COT Caveat Rules Covered:** Unit tests verify `ZN` basis trade, `ES` hedge/arb, `VIX` short-vol squeeze (`<=20th`), `JPY` carry funding short, quarterly roll-week noise append, and `oi == 0` zero-division safety.
3. **US-Market vs. HKT Date Alignment:** `us_market_date(2026-12-28 22:35 UTC)` returns `2026-12-28` (EST), NOT `2026-12-29` (HKT).
4. **Calendar Boundary Coverage:** OpEx/Quad Witching, Month/Quarter-End, Buyback Blackout, Thin Liquidity (`spy_rel_vol < 0.65`), and `Clean Flow Window` (mid-May normal volume) all match exact windows.
5. **Cross-CSV Staleness Rejection:** Rows `<= 7` days old populate `real_10y`/`orcl_cds`/`crwv_cds` with `*_stale = False`; rows `> 7` days old set `*_stale = True` and omit numeric fields so Signal 9 cannot fire on stale data.
