# Stock Monitor — Fundamentals Hygiene, Audited XBRL, Batch Peer Comps & Consensus

Normative for `parse_finviz_quote_html`, `compute_fundamental_health`, `fetch_finviz_batch_peers`, `fetch_peer_comps`, `fetch_benchmark_etfs`, `compute_relative_value`, `compute_own_valuation_context`, `reconcile_analyst_consensus` in [`monitor_stock.py`](../../../scripts/monitors/monitor_stock.py), `parse_sec_xbrl_fundamentals`/`fetch_sec_xbrl_fundamentals` in [`stock/sec.py`](../../../scripts/monitors/stock/sec.py), and Layer 0 [`valuation_earnings.py`](../../../scripts/common/core_analysis/valuation_earnings.py). Tests: [`test_monitor_stock_institutional.py`](../../../tests/python/monitors/test_monitor_stock_institutional.py) (`test_wave3_fundamentals_upc_financials_batch_peers_and_consensus`, `test_v4_sec_xbrl_fundamentals_and_strict_peer_valuation`, `test_v42_xbrl_trajectories_revisions_own_valuation_90d_insider_and_dedup`, `test_nvda_and_avgo_ai_semis_profiles_peers_boundary_and_credit`, `test_nvda_c1_xbrl_debt_securities_current_and_8k_boilerplate`, `test_nvda_c4_c5_c6_inventory_ornn_credit_spread_and_smh_overlap`, `test_phase4_earnings_straddle_persistence_and_63d_quadrant`), [`test_core_analysis_valuation_earnings.py`](../../../tests/python/test_core_analysis_valuation_earnings.py).

## 1. Scope

Governs Finviz snapshot parsing, `$0` audited SEC EDGAR XBRL financials, Up-C/financials balance-sheet guards, strict `EV/Sales` vs. `P/S` peer valuation, anti-429 batch peers/benchmarks, analyst consensus + `1M/3M` revision drift, own-history valuation percentiles, and the 63D EPS/PE quadrant.

## 2. Finviz Snapshot Parsing & Audited SEC EDGAR XBRL

### 2.1 Finviz Snapshot Table & Duplicate `"EPS next Y"` (`parse_finviz_quote_html`)
- Restrict parsing to `<table class="snapshot-table2">` (full HTML fallback only for minimal test fixtures).
- Disambiguate duplicate `"EPS next Y"` cells: 1st = dollar estimate (`EPS next Y`, formatted via `_fmt_signed_usd`), 2nd = YoY `%` (`EPS next Y %`).

### 2.2 52-Week High / Low Splitting
- Split compound strings (`"299.86 -68.26%"`) into `(price, pct_str)` and compute `range_52w_pos_pct = ((spot - low) / (high - low)) * 100`.

### 2.3 Audited `$0` SEC EDGAR XBRL Financial Engine (`parse_sec_xbrl_fundamentals`)
Ingests `https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json` (`SEC_USER_AGENT` required):
1. **Valid Forms:** Only `10-Q`, `10-K`, `20-F` (+ `/A`) USD facts (`us-gaap` primary, `ifrs-full` fallback).
2. **Same-Period Balance Sheet Anchor:** Set `bs_end` from latest Cash instant fact (fallback `Assets`/`StockholdersEquity`). Every other instant metric (`ShortTermInvestments`, `DebtSecuritiesCurrent`, `LongTermDebt*`, `ConvertibleDebt*`, `RevenueRemainingPerformanceObligation`, `ContractWithCustomerLiability*`, `OperatingLeaseLiability*`, `AccountsReceivableNetCurrent`, `InventoryNet`, `Inventory{RawMaterials,WorkInProcess,FinishedGoods}*`) **MUST** match `end == bs_end` strictly (zero zombie tag mixing).
3. **Flows & Anti-Fabrication:** Require `60 <= (end - start).days <= 380`, ordered by `(end_date, duration_days, filed_date, -tag_priority)`. Compute `fcf = ocf - abs(capex)` **ONLY** when `capex` is explicitly tagged (otherwise `fcf = None`, surface `investing_cf` as `Inv. CF`). Cash runway `cash_runway_q = cash / (abs(burn_basis) * 91.25 / eff_days)` when burn `< 0` and `cash > 0`. `cash_conversion_pct = (ocf / ni) * 100` (`⚠️` if `< 60%` and `ni >= $10M`); `capex_intensity_pct = (capex / rev) * 100`; `revenue_ann = rev * 365 / eff_days`.
4. **FPI & Lag Guard:** `fpi_annual_lag = (age_days > 180)` (marks `sec_xbrl` `DEGRADED`, tags `⚠️ (FPI annual lag)`, suppresses stale `EV/Ann.Sales` override and XBRL scorecard penalties); `is_fpi_20f = form.startswith("20-F")` is tracked separately so fresh `20-F` filings still emit the FPI Coverage Boundary disclosure without suppressing XBRL signals.
5. **Rendering (`Audited XBRL & Cash Quality`):** Displays period, Cash, Debt/Net Cash (`Corp LT Debt` for `financials`), `RPO Backlog`, `Cust. Prepay`, `Lease Oblig` (`>= $25M`), `Inventory` (`FG% · Raw+WIP%` & YoY/QoQ for `ai_semis`; `⚠️` only on `inv_yoy > rev_yoy + 20` and `fg_pct >= 35%`), `OCF` (`OCF/NI %`), `CapEx` (`% rev`), and `FCF` / `Runway` (or `Inv. CF`). Also extracts multi-Q trajectories (`rev_yoy_pct`, `rpo_qoq_pct`, `rpo_yoy_pct`, `gm_pct`, `gm_yoy_bps`, `shares_diluted`, `shares_yoy_pct` w/ `dei` fallback, `cash_conversion_yoy_pp`, `capex_intensity_yoy_pp`; `⚠️` at `shares_yoy_pct >= 10%`).

## 3. Capital-Structure & Sector Guards (`compute_fundamental_health`)

- **Multi-Class / Up-C Share-Count Check (Tier A):** `share_ratio = mkt_cap / (spot_px * shs_out)`; if `abs(share_ratio - 1.0) > 0.10`, set `multi_class_mismatch = True` and **suppress** `Cash/sh * shs_out` (prevents understated Up-C cash on `EROC`/`RKT`/`NBIS`; rely on audited XBRL Cash).
- **Financials / Warehouse Guard (`sector_type == "financials"`, `RKT`):** Never label `EV - Market Cap` as corporate `Implied Net Debt`; render `EV − Mkt Cap` with warehouse-line caveat and use audited XBRL `Corp LT Debt` + `P/B`.

## 4. Anti-429 Finviz Batch Peers & Benchmarks

Stocks and ETFs **MUST** run in separate Finviz batch requests:
- **Stock Peers (`fetch_peer_comps`, honors `watchlist.json` `peers` override first):** Custom screener `v=152` → legacy views → paced `quote.ashx`. Built-in `PEER_GROUPS`:
  - `NBIS`: `CRWV`, `IREN`, `APLD`
  - `BE`: `GEV`, `VST`, `CEG`, `VRT`
  - `EROC`: `BE`, `GNRC`, `GEV`, `VRT`, `PWR`
  - `RKT`: `UWMC`, `PFSI`, `Z`
  - `NVDA`: `AVGO`, `AMD`, `TSM`, `MRVL`
  - `AVGO`: `NVDA`, `MRVL`, `AMD`, `ANET`
- **Benchmark ETFs (`fetch_benchmark_etfs`, `v=141` + `v=171`):** `NBIS` (`SMH, QQQ, GRID, SPY`), `BE`/`EROC` (`SMH, GRID, XLU, SPY`), `NVDA`/`AVGO` (`SMH, QQQ, SPY`), `RKT` (`SPY, XLF`).

## 5. Relative-Value Decomposition (`compute_relative_value`)

- **Subject Price Parity:** Subject row uses canonical `spot_px`.
- **Strict `EV/Sales` vs. `P/S` Non-Contamination:** `_peer_ev_sales_val(..., allow_ps_fallback=False)` never mixes `P/S` into the `EV/Sales` peer median; P/S-only peers render `<val>x (P/S)` and are excluded from the `EV/Sales` median.
- **Subject Valuation Fallbacks:** When Finviz `Sales` is blank and non-lagged XBRL has `revenue_ann > 0`, compute `EV/Ann.Sales (XBRL)` (`ev / revenue_ann`); when Finviz `Forward P/E` is blank and Tauric `/analyst` has `forward_eps > 0`, compute `spot_px / forward_eps` labeled `_(Tauric EPS)_`.
- **Medians, Alpha & `NVDA`/`AVGO` Spread:** Exact peer medians (`1W`, `1M`, `YTD`, `EV/Sales`, `Fwd P/E`, `P/B`, `Sales Q/Q`, `GM`, `Debt/Eq`, `Short Flt`), signed excess returns vs. profile ETFs, and for `NVDA`/`AVGO` a `Merchant GPU vs. Custom ASIC` pairwise spread (`1W`/`1M`/`YTD`).

## 6. Analyst Consensus, Revisions, Own-History Valuation & 63D Quadrant (`reconcile_analyst_consensus`)

1. **Hierarchy & Divergence:** Tauric `/analyst` → Finnhub `/stock/recommendation` + Finviz target → Finviz target. Annotates `_(Finviz tgt $X, Δ±Y%)_` when Tauric vs. Finviz targets diverge `>= 15%`.
2. **Multi-Horizon Revisions & Own-History Percentiles:** `load_prior_stock_snapshot` supplies `wow`, `m1` (`20–45d`, fallback `<= 60d`), `m3` (`65–120d`, fallback `<= 150d`), and `history_stats` (`<= 365d`). `revisions["1w"|"1m"|"3m"]` computes `tgt_pct`, `eps_delta_usd`, `fwd_eps_pct` (gated on `prev_eps > 0.10`), `eps_turnaround`, and `si_pts`. `compute_own_valuation_context(..., min_obs=15)` computes trailing-365d percentiles and min/max ranges for `ev_sales`, `fwd_pe`, `pb`.
3. **63D Valuation-vs-Revision Quadrant (`classify_eps_pe_quadrant`, `0` scorecard points):** Layer 0 [`valuation_earnings.py`](../../../scripts/common/core_analysis/valuation_earnings.py) (shared with `cybersecurity`). Requires `>= 63` valid `(price, fwd_eps > 0.10, fwd_pe)` sessions (`BUILDING HISTORY` below 63). `detect_fy_rollover_step` suppresses mechanical FY1→FY2 roll-overs (`|ΔFwd EPS| >= 18%` on `|ΔPrice| < 5%`) as `FY ROLLOVER GUARD`. `EARNINGS-LED COMPRESSION` requires `ΔEPS >= +3%`, `ΔP/E <= +2%`, and `ΔPrice >= -2%`; falling price (`ΔPrice < -2%`, `ΔP/E <= -3%`, `ΔEPS > -3%`) classifies as `DRAWDOWN DE-RATING`. Other states: `EARNINGS-LED EXPANSION`, `MULTIPLE-ONLY EXPANSION`, `FUNDAMENTAL DETERIORATION`, `MIXED / FLAT`.

## 7. Invariants & Test Traceability (`test_monitor_stock_institutional.py`)

| ID | Invariant | Enforcing Test |
| :--- | :--- | :--- |
| **INV-FUND-1** | `abs(mkt_cap / (spot * shs_out) - 1) > 0.10` sets `multi_class_mismatch=True` and suppresses `Est. Cash`. | `test_wave3_fundamentals_upc_financials_batch_peers_and_consensus` |
| **INV-FUND-2** | `sector_type="financials"` (`RKT`) never labels `EV - Mkt Cap` as `Implied Net Debt` and renders XBRL `Corp LT Debt`. | `test_wave3_fundamentals_upc_financials_batch_peers_and_consensus`, `test_v4_sec_xbrl_fundamentals_and_strict_peer_valuation` |
| **INV-FUND-3** | Duplicate Finviz `"EPS next Y"` cells split into `$` and `%`; `52W High/Low` compute range position. | `test_wave3_fundamentals_upc_financials_batch_peers_and_consensus` |
| **INV-FUND-4** | Exact peer medians, benchmark alpha, and `NVDA`/`AVGO` `ai_semis` peers + pairwise spread. | `test_wave3_fundamentals_upc_financials_batch_peers_and_consensus`, `test_nvda_and_avgo_ai_semis_profiles_peers_boundary_and_credit`, `test_nvda_c4_c5_c6_inventory_ornn_credit_spread_and_smh_overlap` |
| **INV-FUND-5** | `>= 15%` Tauric vs. Finviz target divergence flags inline; `prior_snapshot` computes signed WoW target & SI deltas. | `test_wave3_fundamentals_upc_financials_batch_peers_and_consensus` |
| **INV-FUND-6** | Same-period XBRL coherence (`end == bs_end`, incl. `DebtSecuritiesCurrent`), no `FCF = OCF` fabrication when `capex is None`, `fpi_annual_lag` (`> 180d`) separate from `is_fpi_20f`. | `test_v4_sec_xbrl_fundamentals_and_strict_peer_valuation`, `test_nvda_c1_xbrl_debt_securities_current_and_8k_boilerplate`, `test_nvda_c4_c5_c6_inventory_ornn_credit_spread_and_smh_overlap` |
| **INV-FUND-7** | P/S-only peers excluded from `EV/Sales` median; subject `EV/Ann.Sales (XBRL)` and `Fwd P/E (Tauric EPS)` fallbacks populate when Finviz is blank. | `test_v4_sec_xbrl_fundamentals_and_strict_peer_valuation` |
| **INV-FUND-8** | Multi-Q XBRL trajectories, `1M/3M` revisions (`prev_eps > 0.10`), and own-history valuation (`min_obs=15`). | `test_v42_xbrl_trajectories_revisions_own_valuation_90d_insider_and_dedup` |
| **INV-FUND-9** | 63D EPS/PE quadrant (`BUILDING HISTORY < 63`, `FY ROLLOVER GUARD`, `DRAWDOWN DE-RATING` vs. `EARNINGS-LED COMPRESSION`). | [`test_core_analysis_valuation_earnings.py`](../../../tests/python/test_core_analysis_valuation_earnings.py), `test_phase4_earnings_straddle_persistence_and_63d_quadrant` |
