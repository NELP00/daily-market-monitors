# CFTC COT, Flow Calendar, Cross-CSV Staleness & Macro Credit Spec

**Normative for** `parse_cftc_cot_rows`, `fetch_cftc_cot`, `is_quarterly_roll_date`, `_vix_expiration`, `us_market_date`, `compute_mechanical_calendar`, `read_cross_monitor_context`, `parse_tauric_move_history`, `parse_tauric_credit_spreads` in [`monitor_positioning.py`](../../../scripts/monitors/monitor_positioning.py). **Tests:** [`test_monitor_positioning.py`](../../../tests/python/monitors/test_monitor_positioning.py) (`test_regime_classification_calendar_and_pm_scorecard`, `test_cot_calendar_and_cross_csv_staleness_spec`, `test_tauric_move_credit_vts_parsers_and_provenance`, `test_v4_tauric_options_walls_vixpiration_cot_staleness_and_provenance`, `test_v2_calendar_holidays_blackout_and_qtd_rebalance`).

**Scope:** COT parsing/normalization, deterministic flow calendar, and staleness-bounded macro/credit inputs. Consumers: [`scorecard.md`](./scorecard.md) Signal 8 (`es/rty/vix/jpy_cot_pct`, `cot_stale`) and Signal 9 (`real_10y`, `orcl_cds`, `crwv_cds`, `move_spot`, `ccc_oas_bp`); [`regime.md`](./regime.md) (non-stale `es_pct`).

## 1. CFTC TFF COT (`parse_cftc_cot_rows`)

`fetch_cftc_cot` (Socrata `gpe5-46if.json`, `$limit=1000`, date DESC) delegates to pure `parse_cftc_cot_rows(rows, *, ref_date=None, max_age_days=14)`.

**Contracts:** `13874A` ES · `209742` NQ · `239742` RTY · `043602` ZN · `1170E1` VIX · `097741` JPY.

**Per contract:**
1. Filter by market code with non-empty date; sort date DESC; dedupe by date (keep first).
2. `net = int(float(long or 0)) - int(float(short or 0))` for Leveraged Funds, Asset Managers, Dealers.
3. `lev_wow` (needs 2 dates), `lev_4w` (needs 5), `lev_4w_pct_oi = round(lev_4w / oi × 100, 1)` if `oi > 0`.
4. Over last 52 rows: `lev_52w_pct`, `am_52w_pct` (`compute_percentile`); `lev_zscore` (sample stdev, needs `>= 4` rows and stdev > 0); `lev_pct_oi` (`0.0` if `oi == 0`).
5. **Staleness (`COT_MAX_AGE_DAYS = 14`):** normal lag is 3–10 days. Older rows get `stale = True`, a `STALE (<N>d old — omitted from scoring)` caveat, `cftc_cot` = `DEGRADED`, and are excluded from Signal 8 (`cot_stale=True`) and regime `es_pct` (None).

**Caveats** (multiple may apply):

| Symbol | Condition | Tag |
| :-: | :--- | :--- |
| `ZN` | `lev_net < 0`, `am_net > 0`, `abs(lev_pct_oi) >= 20` | `Basis trade (NOT directional)` |
| `ES` | `lev_net < 0`, `am_net > 0` | `Index hedge/arb vs Asset Mgr long` |
| `VIX` | `lev_net < 0`, `lev_52w_pct <= 20` | `Short-vol squeeze fuel if <=20th pct` (else `Vol carry / tail hedge`) |
| `JPY` | `lev_net < 0`, `am_net < 0` | `Yen carry funding short` (else `FX macro positioning`) |
| `ES NQ RTY ZN` | `is_quarterly_roll_date` (±7d of quarterly 3rd Friday, holiday-adjusted; bad date → `False`) | `Roll-week WoW noise` |
| Any | `stale` | `STALE (...)` |
| Any | none of the above | `Directional fast-money read` |

## 2. Flow Calendar

- **`us_market_date(now_utc)`:** naive = UTC; converts to `America/New_York` date (fallback fixed UTC-5), so the 22:20 UTC / 06:20 HKT run never shifts a day.
- **Holidays:** `_us_market_holidays` / `_prev_trading_day` move OpEx (e.g. Good Friday → Thursday), VIXpiration, quad-witch roll checks and month-end to the prior NYSE trading day.

`compute_mechanical_calendar(ref_date, spy_rel_vol=None, *, spy_qtd_pct=None, tlt_qtd_pct=None)` returns every active flag, else `Clean Flow Window`:

| Flag | Rule | Tier |
| :--- | :--- | :-: |
| `VIXpiration Window` | `_vix_expiration(y, m)` = next month's 3rd Friday − 30d; active `-1 <= days_to <= 3` | A |
| `Monthly OpEx` / `Quad Witching OpEx` | `-2 <= days_to_3rd_friday <= 5` (quad in Mar/Jun/Sep/Dec) | A |
| `Month-End` / `Quarter/Year-End Rebalance` | `0 <= days_to_month_end <= 5`; with QTD inputs, `SPY − TLT >= +2%` → equity selling / bond buying, `<= -2%` → equity buying / bond selling | C |
| Buyback blackout | `(1,5)–(2,10)`, `(3,25)–(4,30)`, `(6,25)–(7,31)`, `(9,25)–(10,31)` (December open ~92% per EventVestor) | C |
| `Thin Liquidity Tape` / `Holiday Week / Book-Depth Risk` | `spy_rel_vol < 0.65`; else `(12,22)–(1,3)` | C |

## 3. Cross-Monitor & Tauric Macro Inputs

- **`read_cross_monitor_context` (`CROSS_CONTEXT_MAX_AGE_DAYS = 7`):** last valid row of `fedwatch-history.csv` (`date`, `us10y`, `real_10y`, `regime`) and `ai-credit-history.csv` (`orcl_5y_bp`, `crwv_5y_bp`, `ford_5y_bp`). Rows `> 7d` old set `rates_stale`/`credit_stale`, **omit numeric fields** (dead jobs cannot fire Signal 9), and show `DEGRADED (stale Xd > 7d; omitted from Signal 9)`.
- **Snapshot veto banner** uses the Signal 9 credit/rates cutoffs: `real_10y >= 2.50`, `orcl_cds >= 250`, `crwv_cds >= 800`.
- **Tauric `MOVE`** (`us.volatility_index.move/history`, 60 bars): `chg_1w`, `chg_1m`, `pct_60d` (`>= 5` bars); read `>= 120` `ACUTE BOND-VOL STRESS`, `>= 100` `ELEVATED BOND VOL`, `>= 85` `Moderate`, else `Contained (< 85)`.
- **Tauric OAS ladder** (`/v1/markets/credit/spreads`): pp → bps; `ccc_bb_bp = CCC − BB`, `hy_ig_bp = BB − BBB`; `distress = ccc_bp >= 1000 or ccc_bb_bp >= 700`; read distress > `bb_bp >= 350` > orderly.

## 4. Invariants

| ID | Invariant | Test |
| :--- | :--- | :--- |
| **INV-CC-1** | COT parser dedupes, sorts DESC, handles `oi == 0`, and computes exact `lev_wow`, `lev_4w`, `lev_4w_pct_oi`, `lev_zscore` and caveats. | `test_cot_calendar_and_cross_csv_staleness_spec`, `test_v4_tauric_options_walls_vixpiration_cot_staleness_and_provenance` |
| **INV-CC-2** | COT rows `> 14d` are `stale`, caveated, degrade provenance, and are excluded from Signal 8 and regime `es_pct`. | `test_v4_tauric_options_walls_vixpiration_cot_staleness_and_provenance`, `test_v4_scorecard_and_regime_audit_fixes` |
| **INV-CC-3** | `us_market_date(2026-12-28 22:35 UTC) == 2026-12-28`; malformed roll dates → `False`. | `test_cot_calendar_and_cross_csv_staleness_spec` |
| **INV-CC-4** | `_vix_expiration(2026, 5) == 2026-05-20`, `(2026, 12) == 2026-12-16`; all calendar windows match exact (holiday-adjusted) boundaries. | `test_regime_classification_calendar_and_pm_scorecard`, `test_cot_calendar_and_cross_csv_staleness_spec`, `test_v4_tauric_options_walls_vixpiration_cot_staleness_and_provenance`, `test_v2_calendar_holidays_blackout_and_qtd_rebalance` |
| **INV-CC-5** | Cross-CSV rows `> 7d` omit numerics and show `DEGRADED`; `orcl_cds >= 250` fires the snapshot veto. | `test_cot_calendar_and_cross_csv_staleness_spec`, `test_v4_scorecard_and_regime_audit_fixes`, `test_v4_tauric_options_walls_vixpiration_cot_staleness_and_provenance` |
| **INV-CC-6** | Tauric `MOVE`/OAS/VTS payloads parse; unset `TAURIC_API_KEY` → `unavailable`, `retryable=False`. | `test_tauric_move_credit_vts_parsers_and_provenance`, `test_v4_tauric_options_walls_vixpiration_cot_staleness_and_provenance` |
