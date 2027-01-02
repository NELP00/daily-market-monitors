# Stock Monitor — SEC Filings Parsing, Audited XBRL, Insider Signals & Dilution Taxonomy

Normative for [`stock/sec.py`](../../../scripts/monitors/stock/sec.py) (`parse_form4_xml`, `summarize_form4_xml`, `summarize_13g_xml`, `summarize_form144_xml`, `summarize_html_filing`, `parse_sec_xbrl_fundamentals`, `fetch_sec_xbrl_fundamentals`, `fetch_sec_filings_finnhub`, `fetch_sec_filings_edgar`) and `extract_insider_signals` / `fetch_finnhub_sentiment` in [`monitor_stock.py`](../../../scripts/monitors/monitor_stock.py). Tests: [`test_monitor_stock_institutional.py`](../../../tests/python/monitors/test_monitor_stock_institutional.py) (`test_wave2_sec_form4_13d_ixbrl_dilution_and_mspr`, `test_v4_form4_upc_derivatives_and_html_badges`, `test_v4_sec_xbrl_fundamentals_and_strict_peer_valuation`, `test_v42_xbrl_trajectories_revisions_own_valuation_90d_insider_and_dedup`, `test_audit_fixes_8k_item_204_rkt_cap_half_and_credit_scope`, `test_nvda_c1_xbrl_debt_securities_current_and_8k_boilerplate`).

## 1. Scope

Governs SEC filing ingestion/pacing, XML/iXBRL parsing, `$0` SEC EDGAR XBRL entry, capital-structure/PPA event badges, structured 14d/90d insider & dilution extraction, and Finnhub MSPR hygiene. Separate from provenance (`architecture-provenance.md`), XBRL accounting details (`fundamentals-peers.md §2.3`), and scorecard weights (`scorecard.md`).

## 2. Form 4 XML Parsing (`parse_form4_xml` & `summarize_form4_xml`)

- **Non-Derivative Holdings Preservation (`INV-SEC-1`):** `post_common_shares` updates exclusively from `<nonDerivativeTable>` (`<nonDerivativeTransaction>`, fallback `<nonDerivativeHolding>`). `<derivativeTable>` `sharesOwnedFollowingTransaction` **MUST NEVER** overwrite `post_common_shares`.
- **Up-C / Derivative Preservation:** Track `post_derivative_shares` separately. Render `(holds {post_common:,} shares after)` when `post_common > 0`; when `post_common == 0` and `post_derivative > 0` (e.g., Up-C Class B/LLC units), render `(holds 0 Class A + {post_deriv:,} derivative/Up-C units after)`.
- **Transaction Semantics:** `<aff10b5One>` `"1"`/`"true"` → `is_10b5_1=True`, tag `[10b5-1]`; capture `<transactionAcquiredDisposedCode>` (`A`/`D`); decode full `FORM4_TX_VERBS` (`P`, `S`, `A`, `D`, `F`, `M`, `G`, `C`, `J` `other transfer (J)`, `K`, `W`, `X`, `I`, `L`). Returns `{owner, role, is_10b5_1, open_market_sale_shares/usd, open_market_buy_shares/usd, post_common_shares, post_derivative_shares, tx_codes, summary}`.

## 3. Schedule 13D / 13G XML Parsing (`summarize_13g_xml`)

Strip `xsl.../filename.xml` prefixes before download; extract holder, shares, `%` of class, and event date across legacy 13G and EDGAR `SCHEDULE_13D_X01` schemas; classify `13D`/`13D/A` → `active/control stake` and `13G`/`13G/A` → `passive stake`.

## 4. HTML / iXBRL Filing Summarization (`summarize_html_filing`)

1. Decode up to `250_000` bytes; strip `<script>`, `<style>`, `<ix:header>`, `<ix:hidden>`, `<ix:resources>`, and HTML comments; unescape entities.
2. Reject taxonomy/namespace URIs (`https?://`, `fasb.org`, `xbrl.sec.gov`, `iso4217:`, `us-gaap:`, `srt:`, `dei:`) and cover-page boilerplate (`Former name/address`, `PURSUANT TO`, `Securities registered pursuant to Section 12(b)`, `Class A common stock, par value`, `Indicate by check mark`, `principal executive offices`, `Large accelerated filer`, `emerging growth company`, `Title of each class`, `Trading symbol`, postal addresses); truncate at `180` chars on word boundaries without dangling clauses.
3. Prepend decoded `SEC_8K_ITEMS` (`2.02`, `2.04`, `1.01`, `3.02`, `5.02`, `1.05`, `8.01`, `9.01`, etc.).
4. Scan first `60_000` decoded chars for up to 2 `SEC_FILING_EVENT_BADGES`: `[CONVERTIBLE / DEBT]`, `[ATM / OFFERING]`, `[PPA / CONTRACT]`.

## 5. Scan Window, Insider Signals & Dilution Taxonomy (`extract_insider_signals`)

### 5.1 Scan & Pacing
Scan latest `60` filings to display `limit=5` + up to `material_extra=3` + up to `extra_form4=12` Form 4s across a **`90d`** window; pace consecutive `www.sec.gov` fetches by `>= 0.15s`.

### 5.2 Structured Insider, Debt Default & Dilution Signals
- **14d Form 4/4A Cluster:** `cluster_discretionary = (len(discretionary_sellers) >= 2) or (len(sale_filings) >= 3 and len(discretionary_sellers) >= 1)`; `cluster_10b5_1_only = (len(sale_filings) >= 3 and len(discretionary_sellers) == 0)`.
- **90d Cumulative Horizon:** Tracks `sale_filings_90d`, `discretionary_sellers_90d`, `plan_10b5_1_sellers_90d`, `total_sale_{usd,shares}_90d`, `buy_insiders_90d`, `total_buy_{usd,shares}_90d`, `net_insider_usd_90d`, `sale_pct_of_float_90d`, and `max_seller_pct_sold_90d`. `sustained_discretionary_selling_90d = (len(discretionary_sellers_90d) >= 3) or (len(discretionary_sellers_90d) >= 2 and discretionary_sale_usd_90d >= 5_000_000) or (discretionary_sale_pct_of_float_90d >= 0.50)` (strictly excludes `10b5-1`). Rendered inline even if Finnhub MSPR is unavailable.
- **Debt Default (`30d`):** `debt_default_8k_30d = True` on `8-K`/`8-K/A` `Item 2.04` → hard `NO NEW ADDS` veto (`cap_veto`, `-3` pts).
- **Tiered Dilution (`30d`):** `material_dilution_forms` (`S-3`, `S-3ASR`, `F-3`, `F-3ASR`, `424B4`, `424B5`, `S-1`, `S-1/A`, `F-1`) → hard `NO NEW ADDS` veto (`cap_veto`, `-2` pts); `routine_equity_forms` (`S-8`) → informational (`0` pts).

## 6. Audited `$0` SEC EDGAR XBRL Company Facts (`parse_sec_xbrl_fundamentals`)

Fetches `https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json` (`SEC_USER_AGENT` required). Enforces same-period balance-sheet anchoring (`end == bs_end`), valid forms (`10-Q`/`10-K`/`20-F` + `/A`), YTD/FY flow ordering, never fabricating `FCF = OCF` when `capex is None`, and separate `fpi_annual_lag` (`age_days > 180`) vs. `is_fpi_20f` (`form.startswith("20-F")`). Full rules in [`fundamentals-peers.md` §2.3](./fundamentals-peers.md).

## 7. Finnhub Insider MSPR Staleness & Distortion Guard

Month-end age `> 60d` sets `insider["stale"] = True`, marks `finnhub_sentiment` `degraded`, and renders `_(stale >60d)_`. `abs(change) >= 1_000_000` appends `_(incl. gifts/exchanges/10b5-1)_`.

## 8. Invariants & Test Traceability (`test_monitor_stock_institutional.py`)

| ID | Invariant | Enforcing Test |
| :--- | :--- | :--- |
| **INV-SEC-1** | Non-derivative Form 4 `post_common_shares` is never overwritten by derivative `post=0`. | `test_wave2_sec_form4_13d_ixbrl_dilution_and_mspr` |
| **INV-SEC-2** | `<aff10b5One>1` tags `[10b5-1]` (`is_10b5_1=True`); code `J` renders `other transfer (J)`. | `test_wave2_sec_form4_13d_ixbrl_dilution_and_mspr` |
| **INV-SEC-3** | `SCHEDULE_13D_X01` extracts shares, `%`, and `active/control stake`. | `test_wave2_sec_form4_13d_ixbrl_dilution_and_mspr` |
| **INV-SEC-4** | Rejects `<ix:header>` URIs and cover-page boilerplate; decodes `8-K` items (incl. `Item 2.04`). | `test_wave2_sec_form4_13d_ixbrl_dilution_and_mspr`, `test_v4_form4_upc_derivatives_and_html_badges`, `test_nvda_c1_xbrl_debt_securities_current_and_8k_boilerplate`, `test_audit_fixes_8k_item_204_rkt_cap_half_and_credit_scope` |
| **INV-SEC-5** | `S-8` routes to `routine_equity_forms`; `424B5`/`F-3ASR` route to `material_dilution_forms` (`cap_veto`). | `test_wave2_sec_form4_13d_ixbrl_dilution_and_mspr`, `test_p0_p1_vetoes_caps_greeks_hysteresis_and_history_score` |
| **INV-SEC-6** | MSPR `> 60d` sets `stale=True` and renders `_(stale >60d)_`. | `test_wave2_sec_form4_13d_ixbrl_dilution_and_mspr` |
| **INV-SEC-7** | Up-C `post_common == 0` + `post_derivative > 0` renders `(holds 0 Class A + ... derivative/Up-C units after)`; event badges append cleanly. | `test_v4_form4_upc_derivatives_and_html_badges` |
| **INV-SEC-8** | 90d Form 4 computes `sale_pct_of_float_90d`, `max_seller_pct_sold_90d`, `sustained_discretionary_selling_90d` without altering 14d fields. | `test_v42_xbrl_trajectories_revisions_own_valuation_90d_insider_and_dedup` |
