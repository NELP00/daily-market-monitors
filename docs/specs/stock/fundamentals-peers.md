# Stock Monitor (`v4`) — Fundamentals Hygiene, Audited XBRL, Batch Peer Comps & Consensus Spec

**Document Version:** `4.0`  
**Effective Date:** `2026-12-28`  
**Status:** Normative logic specification for [`parse_finviz_quote_html`](../../../scripts/monitors/monitor_stock.py), [`parse_sec_xbrl_fundamentals`](../../../scripts/monitors/monitor_stock.py), [`fetch_sec_xbrl_fundamentals`](../../../scripts/monitors/monitor_stock.py), [`compute_fundamental_health`](../../../scripts/monitors/monitor_stock.py), [`fetch_finviz_batch_peers`](../../../scripts/monitors/monitor_stock.py), [`fetch_peer_comps`](../../../scripts/monitors/monitor_stock.py), [`fetch_benchmark_etfs`](../../../scripts/monitors/monitor_stock.py), [`compute_relative_value`](../../../scripts/monitors/monitor_stock.py), and [`reconcile_analyst_consensus`](../../../scripts/monitors/monitor_stock.py)  
**Verified By:** [`tests/python/monitors/test_monitor_stock_institutional.py`](../../../tests/python/monitors/test_monitor_stock_institutional.py) (`test_wave3_fundamentals_upc_financials_batch_peers_and_consensus`, `test_v4_sec_xbrl_fundamentals_and_strict_peer_valuation`)

---

## 1. Single Purpose

This spec governs **single-stock fundamental normalization, `$0` audited SEC EDGAR XBRL financial-statement extraction, share-count & sector-specific balance-sheet guards, strict `EV/Sales` vs. `P/S` valuation hygiene, anti-429 Finviz batch peer & benchmark ETF ingestion, peer-median / index-alpha relative value decomposition, and cross-source analyst consensus reconciliation**.

It is intentionally separate from:
- **Execution triggers, volatility, factor beta & options flow** (`docs/specs/stock/execution-vol-options.md`).
- **PM sizing scorecard assembly** (`docs/specs/stock/scorecard.md`).

---

## 2. Robust Finviz Snapshot Parsing (`parse_finviz_quote_html`)

1. **Table Isolation:** Restrict extraction to `<table ... class="snapshot-table2"...></table>` when present (falling back to full HTML only for minimal test fixtures) so navigation/insider/news tables cannot collide with metric labels.
2. **Duplicate `"EPS next Y"` Disambiguation:** Finviz's snapshot table contains **two** cells labeled `"EPS next Y"`:
   - First occurrence (dollar estimate, e.g., `-2.50`, `5.37`) → `"EPS next Y"` (rendered with explicit `$` via `_fmt_signed_usd`).
   - Second occurrence (YoY growth `%`, e.g., `42.50%`) → `"EPS next Y %"`.
3. **52-Week High / Low Splitting:** Split Finviz compound strings (`"299.86 -68.26%"`, `"73.52 29.45%"`) into `(price, pct_str)` so Markdown renders cleanly and computes `range_52w_pos_pct = ((spot - low) / (high - low)) * 100`.

---

## 2.3 Audited `$0` SEC EDGAR XBRL Financial Engine (`parse_sec_xbrl_fundamentals` & `fetch_sec_xbrl_fundamentals`, `v4.0`)

Finviz balance-sheet & cash-flow ratios routinely omit RPO backlog, customer prepayments, lease obligations, CapEx intensity, and OCF-to-Net-Income cash conversion — and fail outright on newly public/Up-C issuers (`EROC`). `v4.0` ingests official `$0` SEC EDGAR XBRL Company Facts (`https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json`, `SEC_USER_AGENT` required).

### Strict Accounting & Period-Coherence Rules (Tier A Identities)
1. **Valid Forms Only:** Accept only `10-Q`, `10-K`, `20-F`, `10-Q/A`, `10-K/A`, `20-F/A` USD facts (`us-gaap` primary, `ifrs-full` fallback).
2. **Same-Period Balance Sheet Anchor (Zero Zombie Tag Mixing):**
   - Establish `bs_end` from the latest instant fact of Cash (`CashAndCashEquivalentsAtCarryingValue`, etc.), falling back to `Assets` / `StockholdersEquity`.
   - **EVERY** other balance-sheet instant metric (`ShortTermInvestments`, `DebtSecuritiesCurrent`, `LongTermDebt*`, `ConvertibleDebt*`, `RevenueRemainingPerformanceObligation`, `ContractWithCustomerLiability*`, `OperatingLeaseLiability*`, `AccountsReceivableNetCurrent`, `InventoryNet`, `Inventory{RawMaterials,WorkInProcess,FinishedGoods}*`) **MUST** match `end == bs_end` strictly. Historical zombie tags from prior years (e.g., 2019 `ShortTermInvestments` or 2021 `ConvertibleDebtNoncurrent`) **MUST NEVER** be mixed into the current balance sheet.
3. **Flow Statement Ordering & Anti-Fabrication Rules:**
   - Flow facts require `60 <= (end - start).days <= 380`, preferring `(end_date, duration_days, filed_date, -tag_priority)` so full YTD/FY windows (`9M`/`FY`) take precedence over single-quarter windows and active tags (`ProfitLoss`) supersede retired tags (`NetIncomeLoss`).
   - **Never Fabricate `FCF = OCF`:** Compute `fcf = ocf - abs(capex)` **ONLY** when **both** `ocf` and a tagged `capex` fact exist. When `capex is None` (e.g., `EROC` 9M 2026 where CapEx is not separately tagged in `us-gaap`), leave `fcf = None` and extract `investing_cf` (`NetCashProvidedByUsedInInvestingActivities`) so the report transparently renders `Inv. CF -$30M` instead of fabricating `FCF = OCF`.
   - **Cash Runway (`cash_runway_q`):** When burn basis (`fcf` if present, else `ocf`) is `< 0` and `cash > 0`, compute `q_burn = abs(burn_basis) * (91.25 / eff_days)` and `cash_runway_q = cash / q_burn`.
   - **Cash Conversion & CapEx Intensity:** `cash_conversion_pct = (ocf / ni) * 100` (when `ni > 0`; rendered with `⚠️` when `< 60%` and `ni >= $10M`); `capex_intensity_pct = (capex / rev) * 100`; annualized revenue `revenue_ann = rev * (365 / eff_days)`.
4. **Foreign Private Issuer (`20-F`) Annual Lag Guard (`fpi_annual_lag`):**
   - If `age_days = (ref_date - bs_end).days > 180` OR `form.startswith("20-F")` (e.g., Dutch FPI `NBIS` filing annual `20-F` XBRL only): set `fpi_annual_lag = True`, mark `sec_xbrl` `DEGRADED`, display `_20-F FY YYYY-MM-DD_ ⚠️ _(FPI annual lag)_`, **suppress** `EV/Ann.Sales` override and `<6Q` runway scorecard penalties, and emit the FPI `20-F` Coverage Boundary bullet.
5. **Rendering (`Audited XBRL & Cash Quality` Row):** Displays period, Cash, Debt/Net Cash (or `Corp LT Debt` for `sector_type == "financials"`), `RPO Backlog`, `Cust. Prepay`, `Lease Oblig` (`>= $25M`), `Inventory` with `FG% · Raw+WIP%` & `Inv YoY/QoQ` (for `ai_semis`; `⚠️` only on finished-goods channel glut `inv_yoy > rev_yoy + 20` and `fg_pct >= 35%`), `OCF` (with `OCF/NI %`), `CapEx` (`% rev`), and `FCF` (with `% mgn` & `Runway`) or `Inv. CF` fallback.

---

## 3. Capital-Structure & Sector-Aware Balance-Sheet Guards (`compute_fundamental_health`)

### 3.1 Multi-Class / Up-C Share-Count Consistency Check (Tier A Accounting Identity)
For every ticker with positive `spot_px`, `Market Cap`, and `Shs Outstand`:
```text
implied_mkt_cap = spot_px * shs_out
share_ratio     = mkt_cap / implied_mkt_cap
multi_class_mismatch = abs(share_ratio - 1.0) > 0.10
```
- When `multi_class_mismatch == False`: compute `Est. Cash **~${cash_sh * shs_out}** (${cash_sh}/sh)`.
- When `multi_class_mismatch == True` (`EROC` Up-C, `RKT` Class D, `NBIS` Class A/B): **DO NOT** multiply `Cash/sh * Class_A_Shs_Out`; render the explicit multi-class/Up-C warning (audited total company cash is now directly visible in the adjacent `Audited XBRL & Cash Quality` row!).

### 3.2 Financials / Mortgage Warehouse Guard (`sector_type == "financials"`)
- For `sector_type == "financials"` (`RKT`): **NEVER** label `EV - Market Cap` as corporate `Implied Net Debt` (warehouse lines inflate EV mechanically); render `EV − Mkt Cap **~{gap}** _(financials/warehouse lines — evaluate via P/B & corporate debt)_` and show audited XBRL `Corp LT Debt`.

---

## 4. Anti-429 Finviz Batch Peers & AI Datacenter/Power Benchmarks

Per `free-market-data-sources`, stocks and ETFs **MUST** be fetched in strictly separate Finviz screener batch calls:
1. **Stock Peers Batch (`fetch_peer_comps` & `fetch_finviz_batch_peers`):**
   - `fetch_peer_comps(ticker, profile=profile)` honors `profile["peers"]` (from `data/watchlist.json` overrides) first, falling back to built-in `PEER_GROUPS`:
     - `NBIS`: `CRWV`, `IREN`, `APLD`
     - `BE`: `GEV`, `VST`, `CEG`, `VRT`
     - `EROC`: `BE`, `GNRC` *(Generac distributed/modular power comp)*, `GEV`, `VRT`, `PWR`
     - `RKT`: `UWMC`, `PFSI`, `Z`
   - Primary: single-call custom screener `screener.ashx?v=152&t=...&c=<FINVIZ_STOCK_PEER_COLUMNS>` → Fallback 1: legacy homogeneous views → Fallback 2: paced `quote.ashx`.
2. **Benchmark ETFs Batch (`fetch_benchmark_etfs`):**
   - Homogeneous ETF batch (`v=141` + `v=171`) for the ticker profile's `benchmarks`:
     - `NBIS`: `SMH`, `QQQ`, `GRID`, `SPY`
     - `BE`: `SMH`, `GRID`, `XLU`, `SPY`
     - `EROC`: `GRID`, `SMH`, `XLU`, `SPY`
     - `RKT`: `SPY`, `XLF`

---

## 5. Strict Relative-Value Decomposition (`compute_relative_value`)

1. **Subject Row Price Parity:** Subject row **MUST** display canonical `spot_px` (matching `Last Price`).
2. **Strict `EV/Sales` vs. `P/S` Non-Contamination (`v4.0`):**
   - `_peer_ev_sales_val(row, allow_ps_fallback=False)` **NEVER** silently substitutes `P/S` into the `EV/Sales` peer median! (On levered power/neocloud names, `EV/Sales` and `P/S` can diverge by `> 50%`.)
   - If a peer lacks `EV/Sales` and only reports `P/S`, the table displays `<val>x (P/S)` explicitly and **excludes** that peer from the `EV/Sales` peer median calculation.
3. **Subject Valuation Fallbacks (Closing `EROC`'s `— / —` Blind Spot, `v4.0`):**
   - **Subject `EV/Ann.Sales (XBRL)`:** When Finviz `Sales` is missing for the subject (`EROC`) AND non-lagged SEC XBRL provides `revenue_ann > 0` with `EV > 0`, compute `subj_evs = ev / revenue_ann` (`5.1x*`, clearly labeled `EV/Ann.Sales (XBRL)` in Valuation & Relative Valuation vs Peers).
   - **Subject `Fwd P/E (Tauric EPS)`:** When Finviz `Forward P/E` is missing for the subject AND Tauric `/analyst` provides `forward_eps > 0` with `spot_px > 0`, compute `subj_fpe = spot_px / forward_eps` (`7.89x`, clearly labeled `_(Tauric EPS)_`).
4. **Peer Median Row & Benchmark Excess Alpha:** Exact medians across peers for `1W`, `1M`, `YTD`, `EV/Sales`, `Fwd P/E`, `P/B`, `Sales Q/Q`, `GM`, `Debt/Eq`, and `Short Flt`, plus signed excess return vs. every loaded profile benchmark ETF (`GRID`, `SMH`, `QQQ`, `XLU`, `SPY`, `XLF`).
5. **Pairwise `NVDA` vs. `AVGO` Spread:** When the subject is `NVDA` or `AVGO` and its counterpart is present in `peer_comps`, append `Merchant GPU vs. Custom ASIC` (or `Custom ASIC vs. Merchant GPU`) showing `1W`, `1M`, and `YTD` subject-minus-counterpart return spreads.

---

## 6. Analyst Consensus Reconciliation & Historical Drift (`reconcile_analyst_consensus`)

1. **Hierarchy:** Primary = Tauric `/analyst`; fallback = Finnhub `/stock/recommendation` + Finviz `Target Price`; final fallback = Finviz `Target Price`.
2. **Cross-Source Divergence Guard:** When both Tauric `target_mean` and Finviz `Target Price` are positive and `abs(tauric - finviz) / finviz >= 0.15`, annotate `_(Finviz tgt $X.XX, Δ±Y%)_`.
3. **Historical Revision Delta (`prior_snapshot`):** Annotate signed WoW Target Price and Short Interest deltas inline from `stocks-history.csv`.
4. **Multi-Horizon Revisions & Own-History Valuation (`v4.2`):**
   - `load_prior_stock_snapshot` additionally returns `m1` (`20–45d` / fallback `<=60d`), `m3` (`65–120d` / fallback `<=150d`), and `history_stats` (`<=365d` positive series for `ev_sales`, `fwd_pe`, `pb`, plus `valuation_rows` for 63D quadrant analysis).
   - `reconcile_analyst_consensus` computes `revisions["1w"|"1m"|"3m"]` (`tgt_pct`, `eps_delta_usd`, `fwd_eps_pct` gated on `prev_eps > 0.10`, `eps_turnaround`, `si_pts`) and renders `1M`/`3M` snippets inline.
   - `compute_own_valuation_context(..., min_obs=15)` computes empirical percentiles and min/max ranges against each stock's own trailing-365d history, annotated inline in `Valuation & EV`.
   - `parse_sec_xbrl_fundamentals` (`v4.2`) extracts multi-quarter trajectories from the same `$0` EDGAR `companyfacts` JSON (`rev_yoy_pct`, `rpo_qoq_pct`, `rpo_yoy_pct`, `gm_pct`, `gm_yoy_bps`, `shares_diluted`, `shares_yoy_pct` with `dei` fallback, `cash_conversion_yoy_pp`, `capex_intensity_yoy_pp`), rendered in `XBRL Multi-Q Trajectory` (flags `shares_yoy_pct >= 10.0%` with `⚠️`; tags `20-F` annual).
5. **63D Valuation-vs-Revision Quadrant (`classify_eps_pe_quadrant`, `v4.4`, `0` scorecard points):**
   - Pure Layer 0 classifier in [`scripts/common/core_analysis/valuation_earnings.py`](../../../scripts/common/core_analysis/valuation_earnings.py) shared by `monitor_stock.py` and `monitor_cybersecurity.py`.
   - **Minimum History Gate:** Requires `>= 63` valid positive `(price, fwd_eps > 0.10, fwd_pe)` sessions (`BUILDING HISTORY` below 63 sessions).
   - **Fiscal-Year Roll-Over Jump Guard (`detect_fy_rollover_step`):** Scans consecutive sessions in the 63-session window; a single-session `|ΔFwd EPS| >= 18%` step on a quiet price session (`|ΔPrice| < 5%`) suppresses classification as `FY ROLLOVER GUARD` so mechanical FY1→FY2 roll-overs never spoof earnings-led compression.
   - **Price-Trend & Positive-Revision Filter:** `EARNINGS-LED COMPRESSION` requires `ΔFwd EPS >= +3.0%`, `ΔFwd P/E <= +2.0%`, **and** `ΔPrice >= -2.0%`. A falling stock with flat/modest EPS (`ΔP/E <= -3.0%`, `ΔPrice < -2.0%`, `ΔEPS > -3.0%`) classifies explicitly as `DRAWDOWN DE-RATING`. Additional regimes: `EARNINGS-LED EXPANSION`, `MULTIPLE-ONLY EXPANSION`, `FUNDAMENTAL DETERIORATION`, and `MIXED / FLAT`.

---

## 7. Mandatory Logic Audit Invariants & Test Traceability

| ID | Invariant | Enforcing Unit Test (`tests/python/monitors/test_monitor_stock_institutional.py`) |
| :--- | :--- | :--- |
| **INV-FUND-1** | **Up-C / Multi-Class Cash Guard:** `Price=$8.77`, `Out=48.17M`, `Mkt Cap=$1.92B`, `Cash/sh=$2.50` triggers `multi_class_mismatch=True` and suppresses `Est. Cash ~$120M` in rendered Markdown. | `test_wave3_fundamentals_upc_financials_batch_peers_and_consensus` |
| **INV-FUND-2** | **Financials Net-Debt Guard:** `sector_type="financials"` (`RKT`) never labels `EV - Mkt Cap` as `Implied Net Debt` and renders XBRL `Corp LT Debt`. | `test_wave3_fundamentals_upc_financials_batch_peers_and_consensus`, `test_v4_sec_xbrl_fundamentals_and_strict_peer_valuation` |
| **INV-FUND-3** | **Finviz Snapshot Table Disambiguation:** Duplicate `"EPS next Y"` cells parse into `$` (`EPS next Y`) and `%` (`EPS next Y %`); `52W High`/`Low` parse cleanly into price + `%` + range position. | `test_wave3_fundamentals_upc_financials_batch_peers_and_consensus` |
| **INV-FUND-4** | **Peer Median & Benchmark Alpha:** `compute_relative_value` produces exact peer medians (`EV/Sales`, `1M`, `Short Flt`) and signed excess alpha vs. profile benchmarks. | `test_wave3_fundamentals_upc_financials_batch_peers_and_consensus` |
| **INV-FUND-5** | **Analyst Target Divergence & WoW Drift:** `>= 15%` Tauric vs. Finviz target gap flags divergence; `prior_snapshot` computes signed WoW target & SI deltas. | `test_wave3_fundamentals_upc_financials_batch_peers_and_consensus` |
| **INV-FUND-6** | **Audited SEC XBRL Same-Period Coherence & Anti-Fabrication (`v4`):** Historical zombie balance-sheet tags from prior periods are rejected (`end != bs_end`); `fcf` is `None` when `capex` is untagged (never fabricated as `ocf`); `20-F` / `>180d` filings set `fpi_annual_lag=True`. | `test_v4_sec_xbrl_fundamentals_and_strict_peer_valuation` |
| **INV-FUND-7** | **Strict `EV/Sales` vs. `P/S` Separation & Subject Fallbacks (`v4`):** A peer reporting only `P/S` is excluded from `EV/Sales` peer median; subject `EV/Ann.Sales (XBRL)` (when non-lagged) and `Fwd P/E (Tauric EPS)` populate cleanly when Finviz is blank. | `test_v4_sec_xbrl_fundamentals_and_strict_peer_valuation` |
| **INV-FUND-8** | **Multi-Q XBRL, `1M/3M` Revisions & Own-History Valuation (`v4.2`):** Prior-year/prior-quarter XBRL trajectories compute cleanly without contaminating missing periods; `fwd_eps_pct` gates on `prev_eps > 0.10` (`eps_turnaround` on loss→profit); `compute_own_valuation_context` returns `{}` below `min_obs=15`. | `test_v42_xbrl_trajectories_revisions_own_valuation_90d_insider_and_dedup` |
| **INV-FUND-9** | **63D FY-Rollover-Safe EPS/PE Quadrant (`v4.4`):** Requires `>= 63` sessions (`BUILDING HISTORY` below 63); suppresses single-day `|ΔEPS| >= 18%` on `|ΔPrice| < 5%` as `FY ROLLOVER GUARD`; classifies falling price + flat EPS as `DRAWDOWN DE-RATING` (never `EARNINGS-LED COMPRESSION`). | `tests/python/test_core_analysis_valuation_earnings.py`, `test_phase4_earnings_straddle_persistence_and_63d_quadrant` |
