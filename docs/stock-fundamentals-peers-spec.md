# Stock Monitor (`v3`) — Fundamentals Hygiene, Batch Peer Comps & Consensus Spec

**Document Version:** `3.0`  
**Effective Date:** `2026-12-28`  
**Status:** Normative logic specification for [`parse_finviz_quote_html`](../scripts/monitor_stock.py), [`compute_fundamental_health`](../scripts/monitor_stock.py), [`fetch_finviz_batch_peers`](../scripts/monitor_stock.py), [`fetch_benchmark_etfs`](../scripts/monitor_stock.py), [`compute_relative_value`](../scripts/monitor_stock.py), and [`reconcile_analyst_consensus`](../scripts/monitor_stock.py)  
**Verified By:** [`tests/test_monitor_stock_institutional.py`](../tests/test_monitor_stock_institutional.py) (`test_wave3_fundamentals_upc_financials_batch_peers_and_consensus`)

---

## 1. Single Purpose

This spec governs **single-stock fundamental normalization, share-count & sector-specific balance-sheet guards, anti-429 Finviz batch peer & benchmark ETF ingestion, peer-median / index-alpha relative value decomposition, and cross-source analyst consensus reconciliation**.

It is intentionally separate from:
- **Execution triggers, volatility & options flow** (`docs/stock-execution-vol-options-spec.md`).
- **PM sizing scorecard assembly** (`docs/stock-scorecard-spec.md`).

---

## 2. Robust Finviz Snapshot Parsing (`parse_finviz_quote_html`)

1. **Table Isolation:** Restrict extraction to `<table ... class="snapshot-table2"...></table>` when present (falling back to full HTML only for minimal test fixtures) so navigation/insider/news tables cannot collide with metric labels.
2. **Duplicate `"EPS next Y"` Disambiguation:** Finviz's snapshot table contains **two** cells labeled `"EPS next Y"`:
   - First occurrence (dollar estimate, e.g., `-2.50`, `5.37`) → `"EPS next Y"` (rendered with explicit `$` via `_fmt_signed_usd`).
   - Second occurrence (YoY growth `%`, e.g., `42.50%`) → `"EPS next Y %"`.
3. **52-Week High / Low Splitting:** Split Finviz compound strings (`"299.86 -68.26%"`, `"73.52 29.45%"`) into `(price, pct_str)` so Markdown renders cleanly (`52W High **$299.86** (-68.26%) · 52W Low $73.52 (+29.45%)`) and computes `range_52w_pos_pct = ((spot - low) / (high - low)) * 100`.

---

## 3. Capital-Structure & Sector-Aware Balance-Sheet Guards (`compute_fundamental_health`)

### 3.1 Multi-Class / Up-C Share-Count Consistency Check (Tier A Accounting Identity)
For every ticker with positive `spot_px`, `Market Cap`, and `Shs Outstand`:
```text
implied_mkt_cap = spot_px * shs_out
share_ratio     = mkt_cap / implied_mkt_cap
multi_class_mismatch = abs(share_ratio - 1.0) > 0.10
```
- When `multi_class_mismatch == False` (`|share_ratio - 1.0| <= 0.10`): compute `Est. Cash **~${cash_sh * shs_out}** (${cash_sh}/sh)`.
- When `multi_class_mismatch == True` (e.g., `EROC` Up-C `4.54x`, `RKT` post-merger/Class D `1.49x`, `NBIS` Class A/B `1.13x`): **DO NOT** multiply `Cash/sh * Class_A_Shs_Out` as total company cash! Render `Cash/sh **${cash_sh}** _(multi-class/Up-C: Out {shs_out} implies {implied_mc} vs Mkt Cap {mkt_cap} — cash/sh not scaled)_`.

### 3.2 Financials / Mortgage Warehouse Guard (`sector_type == "financials"`)
- For `sector_type == "financials"` (e.g., `RKT` mortgage origination/servicing):
  - **MUST NOT** label `EV - Market Cap` as corporate `Implied Net Debt` (warehouse credit lines and loans held for sale inflate EV mechanically).
  - Instead render `EV − Mkt Cap **~{gap}** _(financials/warehouse lines — evaluate via P/B & corporate debt)_`.
  - Emphasize `P/B` and `Fwd P/E` in the relative-value peer table.

---

## 4. Anti-429 Finviz Batch Peers & Benchmark ETFs

Per `free-market-data-sources`, stocks and ETFs **MUST** be fetched in strictly separate Finviz screener batch calls (mixing them drops ETFs):
1. **Stock Peers Batch (`fetch_finviz_batch_peers`):**
   - Primary: Finviz custom screener `screener.ashx?v=152&t=P1,P2,...&c=<FINVIZ_STOCK_COLUMNS>` (single HTTP request for all peers!).
   - Fallback 1: Legacy homogeneous stock screener views (`121, 131, 141, 161, 171`, `0.4s` sleep).
   - Fallback 2: Per-ticker `quote.ashx` (`>= 0.55s` sleep) only if batch screener yields zero peers.
2. **Benchmark ETFs Batch (`fetch_benchmark_etfs`):**
   - Homogeneous ETF batch via `screener.ashx?v=141&t=B1,B2,...` (`0.45s` sleep) + `v=171` for the ticker profile's `benchmarks` (e.g., `NBIS` → `QQQ`/`SMH`; `BE`/`EROC` → `SPY`/`XLU`; `RKT` → `SPY`/`XLF`; default → `SPY`/`QQQ`).

---

## 5. Relative-Value Decomposition (`compute_relative_value`)

1. **Subject Row Price Parity:** Subject stock row in the Peer Comps table **MUST** display the same canonical `spot_px` shown in `Last Price` (never a stale Finviz `Price` when Finnhub quote is active).
2. **Peer Table Columns:** Include `P/B` alongside `EV/Sales`, `Fwd P/E`, `Sales Q/Q`, `GM`, `Debt/Eq`, `Short Flt` so financials (`RKT`) and high-growth tech (`NBIS`) are both cleanly comparable.
3. **Peer Median Row & Spreads:** Compute exact median across peer rows for `1W`, `1M`, `YTD`, `EV/Sales`, `Fwd P/E`, `P/B`, `Sales Q/Q`, `GM`, and `Short Flt`, emitting a `Peer Median` summary row when `>= 2` peers exist plus subject-vs-median multiple premium/discount.
4. **Benchmark Excess Return (Alpha vs. Beta):** For each loaded benchmark ETF (`QQQ`, `SMH`, `SPY`, `XLU`, `XLF`), compute `excess_1w = stock_1w - etf_1w`, `excess_1m = stock_1m - etf_1m`, `excess_ytd = stock_ytd - etf_ytd` and render a dedicated `Relative Alpha vs Benchmarks` bullet.

---

## 6. Analyst Consensus Reconciliation & Historical Drift (`reconcile_analyst_consensus`)

1. **Hierarchy:** Primary = Tauric `/analyst`; fallback = Finnhub `/stock/recommendation` + Finviz `Target Price`; final fallback = Finviz `Target Price`.
2. **Cross-Source Divergence Guard:** When both Tauric `target_mean` and Finviz `Target Price` are positive and `abs(tauric - finviz) / finviz >= 0.15`, annotate `_(Finviz tgt $X.XX, Δ±Y%)_`.
3. **Historical Revision Delta (`prior_snapshot`):** When `stocks-history.csv` supplies a prior (`wow` or `prev`) `target_mean` or `short_float_pct`, annotate the signed delta inline (`Target WoW +$5.00`, `SI WoW +1.2 pts`).

---

## 7. Mandatory Logic Audit Invariants & Test Traceability

| ID | Invariant | Enforcing Unit Test (`tests/test_monitor_stock_institutional.py`) |
| :--- | :--- | :--- |
| **INV-FUND-1** | **Up-C / Multi-Class Cash Guard:** `Price=$8.77`, `Out=48.17M`, `Mkt Cap=$1.92B`, `Cash/sh=$2.50` triggers `multi_class_mismatch=True` and suppresses `Est. Cash ~$120M` in rendered Markdown. | `test_wave3_fundamentals_upc_financials_batch_peers_and_consensus` |
| **INV-FUND-2** | **Financials Net-Debt Guard:** `sector_type="financials"` (`RKT`) never labels `EV - Mkt Cap` as `Implied Net Debt`. | `test_wave3_fundamentals_upc_financials_batch_peers_and_consensus` |
| **INV-FUND-3** | **Finviz Snapshot Table Disambiguation:** Duplicate `"EPS next Y"` cells parse into `$` (`EPS next Y`) and `%` (`EPS next Y %`); `52W High`/`Low` parse cleanly into price + `%` + range position. | `test_wave3_fundamentals_upc_financials_batch_peers_and_consensus` |
| **INV-FUND-4** | **Peer Median & Benchmark Alpha:** `compute_relative_value` produces exact peer medians (`EV/Sales`, `1M`, `Short Flt`) and signed excess alpha vs. `QQQ`/`SMH` benchmarks. | `test_wave3_fundamentals_upc_financials_batch_peers_and_consensus` |
| **INV-FUND-5** | **Analyst Target Divergence & WoW Drift:** `>= 15%` Tauric vs. Finviz target gap flags divergence; `prior_snapshot` computes signed WoW target & SI deltas. | `test_wave3_fundamentals_upc_financials_batch_peers_and_consensus` |
