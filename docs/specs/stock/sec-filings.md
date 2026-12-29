# Stock Monitor (`v4`) — SEC Filings Parsing, Audited XBRL, Insider Signals & Dilution Taxonomy Spec

**Document Version:** `4.0`  
**Effective Date:** `2026-12-28`  
**Status:** Normative logic specification for [`parse_form4_xml`](../../../scripts/monitors/monitor_stock.py), [`summarize_form4_xml`](../../../scripts/monitors/monitor_stock.py), [`summarize_13g_xml`](../../../scripts/monitors/monitor_stock.py), [`summarize_form144_xml`](../../../scripts/monitors/monitor_stock.py), [`summarize_html_filing`](../../../scripts/monitors/monitor_stock.py), [`parse_sec_xbrl_fundamentals`](../../../scripts/monitors/monitor_stock.py), [`fetch_sec_xbrl_fundamentals`](../../../scripts/monitors/monitor_stock.py), [`extract_insider_signals`](../../../scripts/monitors/monitor_stock.py), [`fetch_sec_filings_finnhub`](../../../scripts/monitors/monitor_stock.py), [`fetch_sec_filings_edgar`](../../../scripts/monitors/monitor_stock.py), and insider MSPR hygiene in [`fetch_finnhub_sentiment`](../../../scripts/monitors/monitor_stock.py)  
**Verified By:** [`tests/python/monitors/test_monitor_stock_institutional.py`](../../../tests/python/monitors/test_monitor_stock_institutional.py) (`test_wave2_sec_form4_13d_ixbrl_dilution_and_mspr`, `test_v4_form4_upc_derivatives_and_html_badges`, `test_v4_sec_xbrl_fundamentals_and_strict_peer_valuation`)

---

## 1. Single Purpose

This spec governs **SEC filing ingestion, XML/iXBRL parsing, `$0` audited SEC EDGAR XBRL Company Facts ingestion, plain-English summarization with capital-structure/PPA event badges, structured insider-selling and dilution signal extraction, and Finnhub insider MSPR staleness/distortion guards**.

It is intentionally separate from:
- **System provenance & `SEC_CIK` normalization** (`docs/specs/stock/architecture-provenance.md`).
- **PM sizing scorecard assembly** (`docs/specs/stock/scorecard.md`), which consumes the structured `extract_insider_signals(...)` and `sec_xbrl` outputs rather than grepping free-text descriptions.

---

## 2. Form 4 XML Parsing (`parse_form4_xml` & `summarize_form4_xml`)

### 2.1 Non-Derivative Post-Transaction Holdings & Up-C Derivative Annotation (`v4.0`)
In SEC Form 4 XML (`ownershipDocument`), `<nonDerivativeTable>` appears before `<derivativeTable>`.
- `post_common_shares` **MUST** be updated **exclusively** from `<nonDerivativeTransaction>` (and `<nonDerivativeHolding>` if no non-derivative transaction exists).
- `<derivativeTransaction>` and `<derivativeHolding>` `sharesOwnedFollowingTransaction` **MUST NEVER** overwrite `post_common_shares` (`INV-SEC-1`).
- **Up-C / Derivative Units Preservation (`v4.0`):** Track `post_derivative_shares` separately from `<derivativeTable>` (`<derivativeTransaction>` / `<derivativeHolding>`).
  - When `post_common_shares > 0`: render `(holds {post_common:,} shares after)` (unchanged).
  - When `post_common_shares == 0` **AND** `post_derivative_shares > 0` (common in Up-C structures like `EROC` where an executive converts and sells `100k` Class A shares while retaining `1.93M` Class B / LLC Up-C units): render **`(holds 0 Class A + {post_deriv:,} derivative/Up-C units after)`** instead of a misleading `(holds 0 shares after)`.

### 2.2 Mandatory Transaction Semantics
- **Rule 10b5-1 Plan Flag (`<aff10b5One>`):** `"1"` / `"true"` → `is_10b5_1 = True`, annotated `[10b5-1]`; `"0"` / `"false"` → discretionary.
- **Acquired vs. Disposed Code (`<transactionAcquiredDisposedCode>`):** Capture `"A"` vs. `"D"` so open-market sales (`S`) are never confused with exercises (`M`), conversions (`C`), tax withholdings (`F`), or gifts (`G`).
- **Complete Transaction Code Table (`FORM4_TX_VERBS`):** `P` (`bought`), `S` (`sold`), `A` (`acquired/granted`), `D` (`disposed to issuer`), `F` (`withheld for tax`), `M` (`exercised`), `G` (`gifted`), `C` (`converted`), `J` (`other transfer (J)`), `K` (`equity swap (K)`), `W` (`by will/descent (W)`), `X` (`exercised ITM (X)`), `I` (`discretionary plan (I)`), `L` (`small acquisition (L)`).
- **Structured Output (`parse_form4_xml`):** `{owner, role, is_10b5_1, open_market_sale_shares, open_market_sale_usd, open_market_buy_shares, open_market_buy_usd, post_common_shares, post_derivative_shares, tx_codes, summary}`.

---

## 3. Schedule 13D / 13G XML Parsing (`summarize_13g_xml`)

- **XSL Prefix Stripping:** Normalize `xsl.../filename.xml` to raw `filename.xml` before download.
- **Multi-Schema Tag Support:** Extract holder, shares, `%` of class, and event date across legacy Schedule 13G and EDGAR `SCHEDULE_13D_X01` schemas.
- **Stake Classification:** `13D` / `13D/A` → `active/control stake`; `13G` / `13G/A` → `passive stake`.

---

## 4. HTML / iXBRL Filing Summarization (`summarize_html_filing`, 8-K Items & Event Badges)

1. **Byte Window:** Decode up to `250_000` bytes.
2. **Pre-Strip Non-Content Blocks:** Remove `<script>`, `<style>`, `<ix:header>`, `<ix:hidden>`, `<ix:resources>`, and HTML comments before tag removal; unescape HTML entities via `html.unescape`.
3. **Hardened Cover-Page Boilerplate Rejection (`v4.0`):** Reject candidate lines matching:
   - Taxonomy/namespace URIs (`https?://`, `fasb\.org`, `xbrl\.sec\.gov`, `iso4217:`, `us-gaap:`, `srt:`, `dei:`).
   - Cover-page boilerplate including `(Former Name or Former Address...)`, `Former name, former address and former fiscal year...`, `QUARTERLY/ANNUAL/TRANSITION/CURRENT REPORT PURSUANT TO...`, `Securities registered pursuant to Section 12(b)...`, `Class A common stock, par value $0.01 per share`, `Indicate by check mark` (unanchored), `Address of principal executive offices`, `Large accelerated filer`, `If an emerging growth company` / `Emerging growth company`, `Title of each class`, `Trading symbol`, and postal addresses.
   - Word-boundary truncation at `180` chars with cleanup of dangling trailing clauses (`(the “`, `(`, trailing punctuation).
4. **SEC 8-K Item Code Decoding (`SEC_8K_ITEMS`):** Prepend decoded item labels (`2.02`, `1.01`, `3.02`, `5.02`, `1.05`, `8.01`, `9.01`, etc.).
5. **High-Signal Capital-Structure & AI DC Event Badges (`SEC_FILING_EVENT_BADGES`, `v4.0`):** Scan the first `60_000` decoded characters of the filing body and append up to 2 tags:
   - `[CONVERTIBLE / DEBT]`: convertible senior notes, capped call transactions, indenture, credit facility, term loan, senior secured notes, debt financing.
   - `[ATM / OFFERING]`: at-the-market offering, equity distribution agreement, underwriting agreement, prospectus supplement, public offering of shares.
   - `[PPA / CONTRACT]`: power purchase agreement, master services agreement, colocation agreement, megawatt (`MW`) / gigawatt (`GW`) capacity commitment, data center lease.

---

## 5. Form 4 Scan Window, SEC Pacing & Structured Signals (`extract_insider_signals`)

- Scan latest `60` filings (`v4.2`, expanded from `40`) to display `limit=5` + up to `material_extra=3` + up to `extra_form4=12` Form 4s across a **`90d`** window (`v4.2`, expanded from `14d` / `6`); pace consecutive `www.sec.gov` downloads by `>= 0.15s`.
- **Cluster Insider Selling (`14d` Form `4`/`4/A`):**
  - `cluster_discretionary = (len(discretionary_sellers) >= 2) or (len(sale_filings) >= 3 and len(discretionary_sellers) >= 1)`
  - `cluster_10b5_1_only = (len(sale_filings) >= 3 and len(discretionary_sellers) == 0)`
- **90-Day Cumulative Insider Horizon (`v4.2`, low-frequency pod):**
  - Tracks `sale_filings_90d`, `discretionary_sellers_90d`, `plan_10b5_1_sellers_90d`, `total_sale_usd_90d`, `total_sale_shares_90d`, `buy_insiders_90d`, `total_buy_usd_90d`, `total_buy_shares_90d`, `net_insider_usd_90d`, `sale_pct_of_float_90d` (when `shs_float > 0`), and `max_seller_pct_sold_90d` (`sold_sh / (sold_sh + min_post_total)` per seller).
  - `sustained_discretionary_selling_90d = (len(discretionary_sellers_90d) >= 3) or (len(discretionary_sellers_90d) >= 2 and discretionary_sale_usd_90d >= 5_000_000) or (discretionary_sale_pct_of_float_90d >= 0.50)` *(strictly excludes `10b5-1` plans)*.
  - Rendered inline in `Insider Sentiment` even when Finnhub MSPR is unavailable.
- **Tiered Dilution Taxonomy (`30d` window):**
  - `material_dilution_forms`: `S-3`, `S-3ASR`, `F-3`, `F-3ASR`, `424B4`, `424B5`, `S-1`, `S-1/A`, `F-1` → acute dilution alert & `HALF WEIGHT` cap.
  - `routine_equity_forms`: `S-8` → informational only (`0` pts).

---

## 6. Audited `$0` SEC EDGAR XBRL Company Facts (`parse_sec_xbrl_fundamentals`, `v4.0`)

- Fetches `https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json` using compliant `SEC_USER_AGENT` (zero API key required).
- Enforces strict same-period balance-sheet anchoring (`end == bs_end`), valid forms (`10-Q`/`10-K`/`20-F` + `/A`), flow-statement YTD/FY ordering, non-fabrication of `FCF` when `capex is None` (falling back to `investing_cf`), and `fpi_annual_lag` detection (`age_days > 180` or `20-F`). Full accounting equations and rendering rules are specified in `docs/specs/stock/fundamentals-peers.md §2.3`.

---

## 7. Finnhub Insider MSPR Staleness & Distortion Guard

- Month-end age `> 60d` sets `insider["stale"] = True`, marks `finnhub_sentiment` `degraded`, and annotates `_(stale >60d)_`.
- When `abs(change) >= 1_000_000`, annotates `_(incl. gifts/exchanges/10b5-1)_`.

---

## 8. Mandatory Logic Audit Invariants & Test Traceability

| ID | Invariant | Enforcing Unit Test (`tests/python/monitors/test_monitor_stock_institutional.py`) |
| :--- | :--- | :--- |
| **INV-SEC-1** | **Non-Derivative Holdings Preservation:** Form 4 XML with non-derivative `post=301736` followed by derivative `post=0` renders `holds 301,736 shares after`, **NEVER** `holds 0 shares after`. | `test_wave2_sec_form4_13d_ixbrl_dilution_and_mspr` |
| **INV-SEC-2** | **10b5-1 & Code `J` Fidelity:** `<aff10b5One>1</aff10b5One>` tags `[10b5-1]` and sets `is_10b5_1=True`; code `J` renders `other transfer (J)`. | `test_wave2_sec_form4_13d_ixbrl_dilution_and_mspr` |
| **INV-SEC-3** | **13D/A Multi-Schema Extraction:** `SCHEDULE_13D_X01` XML extracts shares, `%`, and `active/control stake`. | `test_wave2_sec_form4_13d_ixbrl_dilution_and_mspr` |
| **INV-SEC-4** | **iXBRL & Cover-Page Boilerplate Rejection + 8-K Items:** `<ix:header>` URIs, `Former name, former address`, `Securities registered pursuant to Section 12(b)`, and `Class A common stock, par value` are rejected; `8-K` items decode cleanly. | `test_wave2_sec_form4_13d_ixbrl_dilution_and_mspr`, `test_v4_form4_upc_derivatives_and_html_badges` |
| **INV-SEC-5** | **Tiered Dilution Separation:** `S-8` routes to `routine_equity_forms`; `424B5`/`F-3ASR` route to `material_dilution_forms`. | `test_wave2_sec_form4_13d_ixbrl_dilution_and_mspr` |
| **INV-SEC-6** | **MSPR `> 60d` Staleness Guard:** `2026-05` MSPR on `2026-12-28` sets `stale=True` and renders `_(stale >60d)_`. | `test_wave2_sec_form4_13d_ixbrl_dilution_and_mspr` |
| **INV-SEC-7** | **Up-C Form 4 Derivative Annotation & Event Badges (`v4`):** Form 4 XML with `post_common_shares == 0` and `post_derivative_shares == 1_925_460` renders `(holds 0 Class A + 1,925,460 derivative/Up-C units after)`; HTML filings containing convertible/capped-call or PPA terms append `[CONVERTIBLE / DEBT]` / `[PPA / CONTRACT]`. | `test_v4_form4_upc_derivatives_and_html_badges` |
| **INV-SEC-8** | **90-Day Cumulative Form 4 `% Float` & `% Stake` (`v4.2`):** Cumulative 90d Form 4 sales compute `sale_pct_of_float_90d`, `max_seller_pct_sold_90d`, and `sustained_discretionary_selling_90d` without altering 14d fields. | `test_v42_xbrl_trajectories_revisions_own_valuation_90d_insider_and_dedup` |
