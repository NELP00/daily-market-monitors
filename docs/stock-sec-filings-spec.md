# Stock Monitor (`v3`) — SEC Filings Parsing, Insider Signals & Dilution Taxonomy Spec

**Document Version:** `3.0`  
**Effective Date:** `2026-12-28`  
**Status:** Normative logic specification for [`parse_form4_xml`](../scripts/monitor_stock.py), [`summarize_form4_xml`](../scripts/monitor_stock.py), [`summarize_13g_xml`](../scripts/monitor_stock.py), [`summarize_form144_xml`](../scripts/monitor_stock.py), [`summarize_html_filing`](../scripts/monitor_stock.py), [`extract_insider_signals`](../scripts/monitor_stock.py), [`fetch_sec_filings_finnhub`](../scripts/monitor_stock.py), [`fetch_sec_filings_edgar`](../scripts/monitor_stock.py), and insider MSPR hygiene in [`fetch_finnhub_sentiment`](../scripts/monitor_stock.py)  
**Verified By:** [`tests/test_monitor_stock_institutional.py`](../tests/test_monitor_stock_institutional.py) (`test_wave2_sec_form4_13d_ixbrl_dilution_and_mspr`)

---

## 1. Single Purpose

This spec governs **SEC filing ingestion, XML/iXBRL parsing, plain-English summarization, structured insider-selling and dilution signal extraction, and Finnhub insider MSPR staleness/distortion guards**.

It is intentionally separate from:
- **System provenance & `SEC_CIK` normalization** (`docs/stock-architecture-provenance-spec.md`).
- **PM sizing scorecard assembly** (`docs/stock-scorecard-spec.md`), which consumes the structured `extract_insider_signals(...)` output rather than grepping free-text descriptions.

---

## 2. Form 4 XML Parsing (`parse_form4_xml` & `summarize_form4_xml`)

### 2.1 Non-Derivative Post-Transaction Holdings Invariant (Fixes `holds 0 shares after` Bug)
In SEC Form 4 XML (`ownershipDocument`), `<nonDerivativeTable>` appears before `<derivativeTable>`.
- `post_common_shares` **MUST** be updated **exclusively** from `<nonDerivativeTransaction>` (and `<nonDerivativeHolding>` if no non-derivative transaction exists).
- `<derivativeTransaction>` and `<derivativeHolding>` `sharesOwnedFollowingTransaction` **MUST NEVER** overwrite `post_common_shares`. (Converting 100% of derivative RSUs/Class B units leaves `0` derivative units while the executive still holds hundreds of thousands of common shares.)

### 2.2 Mandatory Transaction Semantics
- **Rule 10b5-1 Plan Flag (`<aff10b5One>`):** Read `<aff10b5One>` (`"1"` / `"true"` → `is_10b5_1 = True`, annotated `[10b5-1]`; `"0"` / `"false"` → discretionary).
- **Acquired vs. Disposed Code (`<transactionAcquiredDisposedCode>`):** Capture `"A"` vs. `"D"` so open-market sales (`code == "S"`) and discretionary dispositions are never confused with option exercises (`M`), conversions (`C`), tax withholdings (`F`), or gifts (`G`).
- **Complete Transaction Code Table (`FORM4_TX_VERBS`):**
  - `P`: `bought` (open-market purchase)
  - `S`: `sold` (open-market sale)
  - `A`: `acquired/granted`
  - `D`: `disposed to issuer`
  - `F`: `withheld for tax`
  - `M`: `exercised`
  - `G`: `gifted`
  - `C`: `converted`
  - `J`: `other transfer (J)`
  - `K`: `equity swap (K)`
  - `W`: `by will/descent (W)`
  - `X`: `exercised ITM (X)`
  - `I`: `discretionary plan (I)`
  - `L`: `small acquisition (L)`
- **Structured Output (`parse_form4_xml`):** Returns `{owner, role, is_10b5_1, open_market_sale_shares, open_market_sale_usd, open_market_buy_shares, open_market_buy_usd, post_common_shares, tx_codes, summary}`.

---

## 3. Schedule 13D / 13G XML Parsing (`summarize_13g_xml`)

- **XSL Prefix Stripping:** Before downloading XML from Finnhub or EDGAR URLs containing `xsl.../filename.xml` (e.g., `xslF345X05/form4.xml`, `xslSCHEDULE_13D_X01/primary_doc.xml`), normalize to the raw XML path (`filename.xml`) so XML parsing succeeds directly rather than downloading an XSL-rendered HTML wrapper.
- **Multi-Schema Tag Support:** Extract holder, share count, `%` of class, and event date across BOTH legacy Schedule 13G and EDGAR `SCHEDULE_13D_X01` XML schemas:
  - Holder: `reportingPersonName` → `filingPersonName` → `nameOfReportingPerson`
  - Shares: `reportingPersonBeneficiallyOwnedAggregateNumberOfShares` → `aggregateAmountOwned` → `amountBeneficiallyOwned` → `aggregateAmount`
  - Percent: `classPercent` → `percentOfClass` → `percentageOfClass` → `percentOfClassRepresented`
  - Date: `eventDateRequiresFilingThisStatement` → `dateOfEvent` → `eventDate`
- **Stake Classification (Blocking Gate 3 Rule):** `13D` / `13D/A` **MUST** always label `active/control stake`; `13G` / `13G/A` **MUST** label `passive stake`.

---

## 4. HTML / iXBRL Filing Summarization (`summarize_html_filing` & 8-K Items)

1. **Byte Window:** Decode up to `250_000` bytes (not `50_000`, which is routinely consumed entirely by `<ix:header>` in modern iXBRL `10-Q`/`10-K`/`8-K` filings).
2. **Pre-Strip Non-Content Blocks:** Remove `<script>...</script>`, `<style>...</style>`, `<ix:header>...</ix:header>`, `<ix:hidden>...</ix:hidden>`, and HTML comments (`<!--...-->`) before stripping tags; unescape HTML entities via `html.unescape`.
3. **URI & Boilerplate Rejection:** Reject any candidate line containing:
   - Taxonomy/namespace URIs (`https?://`, `fasb\.org`, `xbrl\.sec\.gov`, `http://xbrl`)
   - Cover-page boilerplate (`exact name of registrant`, `united states`, `securities and exchange commission`, `washington, d.c.`, `pursuant to section 13 or 15(d)`, `address of principal executive offices`, `indicate by check mark`, `commission file number`, `table of contents`, `check the appropriate box`, Dutch/US street postal addresses like `1076 ER Amsterdam`)
   - Pure numbers/punctuation or lines outside `[35, 300]` characters.
4. **SEC 8-K Item Code Decoding (`SEC_8K_ITEMS`):** When EDGAR submissions provide `recent["items"]` (or HTML matches `Item\s+(\d\.\d\d)`), prepend decoded item labels (e.g., `Item 2.02 Results of Operations`, `Item 1.01 Material Agreement`, `Item 5.02 Officer/Director Change`, `Item 1.05 Cybersecurity Incident`, `Item 3.02 Unregistered Equity Sales`).

---

## 5. Form 4 Scan Window, SEC Pacing & Structured Signals (`extract_insider_signals`)

### 5.1 Scan Window & Rate-Limit Pacing
- `fetch_sec_filings_finnhub` and `fetch_sec_filings_edgar` display the latest `limit=5` filings plus up to `material_extra=3` material corporate forms AND up to `extra_form4=6` additional Form 4 filings within the last `14` days (scanning the latest `40` filings), so Form 4 clusters are never hidden behind non-Form-4 filings.
- Pace consecutive `www.sec.gov` document downloads inside `summarize_sec_filing` by `>= 0.15s` to stay strictly under SEC EDGAR's `10 req/sec` fair-access ceiling.

### 5.2 Structured Insider & Tiered Dilution Extraction (`extract_insider_signals(filings, ref_date)`)
- **Insider Selling (`14d` window, Form `4` / `4/A`):**
  - Inspect structured `meta` (when parsed from XML) with clean fallback to description fields for fixture-based tests.
  - Count **distinct insiders** with open-market sales (`code == "S"` or `"sold "` in description; optional `"disposed "` only when no XML meta is present and not a gift/tax withholding/conversion).
  - Track `discretionary_sellers` (`not is_10b5_1`) vs. `plan_10b5_1_sellers` (`is_10b5_1`) and aggregate `total_sale_usd`.
  - **Cluster Insider Selling Trigger:**
    - `cluster_discretionary = (len(discretionary_sellers) >= 2) or (len(sale_filings) >= 3 and len(discretionary_sellers) >= 1)`
    - `cluster_10b5_1_only = (len(sale_filings) >= 3 and len(discretionary_sellers) == 0)` (reported as informational `[10b5-1 scheduled]` rather than discretionary panic).
- **Tiered Dilution Taxonomy (`30d` window):**
  - `material_dilution_forms`: `S-3`, `S-3ASR`, `F-3`, `F-3ASR`, `424B4`, `424B5`, `S-1`, `S-1/A`, `F-1` → **acute dilution / capital-raise alert**.
  - `routine_equity_forms`: `S-8` → **routine employee equity plan** (informational only; **MUST NOT** trigger the acute dilution alert!).

---

## 6. Finnhub Insider MSPR Staleness & Distortion Guard

- Given `insider["period"]` (`YYYY-MM`) and `ref_date`:
  - Compute month-end approximate age: `age_days = (ref_date - period_month_end).days`.
  - If `age_days > 60`: set `insider["stale"] = True` and mark `finnhub_sentiment` `status="degraded"` with reason `"mspr_stale (>60d)"`. Rendered Markdown **MUST** tag `_(stale >60d)_`.
  - Because Finnhub MSPR aggregates non-open-market gifts (`G`), LLC unit exchanges (`J`/`C`), and 10b5-1 sales, rendered MSPR **MUST** include a concise caveat `_(incl. gifts/exchanges/10b5-1)_` whenever `abs(change) >= 1_000_000`.

---

## 7. Mandatory Logic Audit Invariants & Test Traceability

| ID | Invariant | Enforcing Unit Test (`tests/test_monitor_stock_institutional.py`) |
| :--- | :--- | :--- |
| **INV-SEC-1** | **Non-Derivative Holdings Preservation:** Form 4 XML with non-derivative `post=301736` followed by derivative `post=0` renders `holds 301,736 shares after`, **NEVER** `holds 0 shares after`. | `test_wave2_sec_form4_13d_ixbrl_dilution_and_mspr` |
| **INV-SEC-2** | **10b5-1 & Code `J` Fidelity:** `<aff10b5One>1</aff10b5One>` tags `[10b5-1]` and sets `is_10b5_1=True`; code `J` renders `other transfer (J)`. | `test_wave2_sec_form4_13d_ixbrl_dilution_and_mspr` |
| **INV-SEC-3** | **13D/A Multi-Schema Extraction:** `SCHEDULE_13D_X01` XML using `aggregateAmountOwned` + `percentOfClass` extracts shares and `%` alongside `active/control stake`. | `test_wave2_sec_form4_13d_ixbrl_dilution_and_mspr` |
| **INV-SEC-4** | **iXBRL & Boilerplate Rejection + 8-K Items:** `<ix:header>` URIs (`http://fasb.org/...`), `1076 ER Amsterdam`, and `(Address of Principal Executive Offices)` are stripped; `8-K` `items=["2.02"]` labels `Item 2.02 Results of Operations`. | `test_wave2_sec_form4_13d_ixbrl_dilution_and_mspr` |
| **INV-SEC-5** | **Tiered Dilution Separation:** `S-8` goes to `routine_equity_forms` and does **NOT** trigger `material_dilution_forms`; `424B5`/`F-3ASR` trigger `material_dilution_forms`. | `test_wave2_sec_form4_13d_ixbrl_dilution_and_mspr` |
| **INV-SEC-6** | **MSPR `> 60d` Staleness Guard:** `2026-05` MSPR evaluated on `2026-12-28` sets `stale=True` and renders `_(stale >60d)_`. | `test_wave2_sec_form4_13d_ixbrl_dilution_and_mspr` |
