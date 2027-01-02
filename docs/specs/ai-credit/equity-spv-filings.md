# AI Credit Stress Monitor — Equity/Power/SPV Tape, SEC XBRL & Debt Filings, Tauric History & News Spec (`v4`)

> **Single Purpose:** Define the expanded 12-stock Finviz credit-equity, AI power & SPV tape (`high52w` calendar-invariant drawdown guard), audited SEC EDGAR XBRL balance-sheet & 12M maturity wall parser (`ORCL` / `CRWV`), T+0 SEC debt filings radar (`is_distress` vs. financing extensions), Tauric OAS daily observations history (`1W`/`1M` idiosyncratic attribution) + optional `MOVE`, and hardened credit news RSS in [`scripts/monitors/monitor_ai_credit.py`](../../../scripts/monitors/monitor_ai_credit.py).

## 1. Problem Statement
In `v3`:
1. `OWL` and `BIZD` stress triggers relied on calendar `YTD`, which resets to `0%` every January 1, and `EROC` (watchlist), `OBDC` (BDC), and AI Power IPPs (`CEG`, `VST`, `TLN`) were absent from the stock batch call.
2. Looking only at `CRWV 9.25% Jun '30` (~3.5Y bond) masked `CRWV`'s audited `$10.97B` 12-month debt principal maturity wall vs. `$4.12B` cash (`0.38x` cash coverage).
3. Tauric OAS lacked day-1 `1W`/`1M` history attribution and silently stamped holiday OAS values onto later trading dates.
4. Clickbait crypto headlines (`BeInCrypto`) passed the RSS noise filter and most headlines defaulted to generic `[CREDIT]`.

## 2. Normative Invariants

### `INV-AC-EQ-1` — Expanded 12-Stock Tape, Short-Squeeze Check & Calendar-Invariant `52W DD` Guard
- `_fetch_finviz_screener_perf` fetches `high52w` and `perf52w` alongside `perfYtd`, `sma200`, `shortInterestShare`, and `relativeVolume` for 12 stocks (`CRWV`, `ORCL`, `NBIS`, `BE`, `EROC`, `OWL`, `OBDC`, `EQIX`, `DLR`, `CEG`, `VST`, `TLN`) and 5 ETFs (`LQD`, `HYG`, `BKLN`, `BIZD`, `IGV`) in separate calls.
- `OWL` flags SPV stress when `perfYtd <= -20%` **OR `high52w <= -25%`**; `BIZD` and credit ETFs flag stress when `sma200 <= -3%` OR `perfYtd <= -10%` **OR `high52w <= -15%`** — immune to the Jan-1 YTD reset.
- Dynamic reads integrate live cash bond spreads for `OBDC` (`OBDC − ARCC`), `EQIX`, `DLR`, `CEG`, `VST`, and `TLN`.
- **Software → Private-Credit Spillover Watch (`evaluate_software_private_credit_spillover`, `0` scorecard points):** Tracks `IGV` 1M / 200-DMA drawdown alongside `BIZD`, `OWL`, `OBDC`, and `OBDC − ARCC` co-movement to separate equity-only software de-ratings (`SOFTWARE DRAWDOWN (CREDIT CONTAINED)`) from direct-lending contagion (`SOFTWARE → PRIVATE-CREDIT SPILLOVER`).

### `INV-AC-XBRL-1` — Audited SEC EDGAR XBRL Balance Sheet & 12M Maturity Wall (`ORCL` / `CRWV`)
- `parse_sec_xbrl_fundamentals(ticker, issuer_name, cik, payload)` reads `facts.us-gaap` anchored on the latest `10-Q`/`10-K` `period_end` (preventing stale legacy tags such as `ORCL` 2022 `LongTermDebt`):
  - Unrestricted cash, restricted cash (preferring total tag to avoid double count), funded debt (prioritizing `LongTermNotesAndLoans + NotesPayableCurrent`, then `LongTermDebtNoncurrent + LongTermDebtCurrent`, before `DebtInstrumentCarryingAmount` so footnote-only disclosures like `ORCL`'s `$10B` do not mask `$134.85B` total funded debt, and finally `LongTermDebt`), operating + finance leases, off-balance-sheet unconditional purchase obligations, RPO backlog, and customer prepayments.
  - Audited 12M debt maturity wall (`LongTermDebtMaturitiesRepaymentsOfPrincipalInNextTwelveMonths` fallback `NotesPayableCurrent`/`LongTermDebtCurrent`/`DebtCurrent`), `cash_to_12m_wall`, and `near_term_wall_squeeze = (cash_to_12m_wall < 1.0)`.
  - YTD flow metrics (`OCF`, `CapEx`, `FCF`, annualized `fcf_ann_bn`), `EBIT`/`EBITDA`, interest expense, and interest coverage ratios.
- Renders `### Audited Balance-Sheet Leverage, Cash Burn & 12M Maturity Wall (SEC XBRL)` and overrides `"No near-term wall"` on `CRWV`'s front-end bond row whenever `near_term_wall_squeeze` is `True`.

### `INV-AC-SEC-1` — Free T+0 SEC EDGAR Debt Filings (`is_distress` Separation)
- `parse_sec_debt_filings` adds `is_distress = ("2.04" in matched)` alongside `is_supply_or_distress` (`2.04`, `2.03`, `424B2`, `424B5`) so liquidity-extending `CRWV` `8-K` Item `1.01`/`2.03` agreements can be differentiated from default acceleration and debt-supply overhangs.

### `INV-AC-TAURIC-1` — Tauric OAS History Attribution, Date-Exact CSV Stamping & Optional `MOVE`
- `parse_tauric_credit_spreads` captures `series_keys` (`series:*`); `fetch_tauric_credit_spreads(..., fetch_history=True)` fetches `/v1/series/{slug}/observations?limit=35` for `AA`/`BBB`/`BB`/`B`/`CCC` (fault-isolated per tier) to compute `chg_1w_bp` and `chg_1m_bp`.
- Renders **1W Idio Δ** (`ORCL CDS − Broad BBB` and `CRWV CDS − Broad B`) and persists OAS history **strictly onto exact matching dates** in `ai-credit-history.csv` (only falling back to `latest_row_d` if within `<= 4d` and no exact date matched).
- `fetch_tauric_move` optionally pulls `us.volatility_index.move` daily history into the Cross-Monitor Macro backdrop.

### `INV-AC-NEWS-1` — Hardened Spam Filter, Recency Gate (`<=30d`), Jaccard Deduplication & Catalyst Tags
- Rejects crypto/clickbait sources and patterns (`BeInCrypto`, `Coinpedia`, `CryptoRank`, `Benzinga`, `24/7 Wall St`, `just made a ... bet`, `here's why`, `what to know about`, Forbes wealth fluff).
- Expands Google News query to include `SoftBank`, `Stargate`, `Equinix`, and `Vistra`.
- Enforces `<=30d` recency filtering against `ref_date` (keeping undated fixtures in tests), sorts deduplicated candidates newest-first before slicing `[:limit]`, and labels section/provenance as `<=30d`.
- Adds `[COUNTERPARTY / RPO]` and broadens `[SPV / PRIVATE CREDIT]`, `[CDS / SPREADS]`, `[ISSUANCE]`, and `[REFI / COVENANT]` keyword matching.

## 3. Verification
- Unit tests `test_wave3_equity_spv_sec_debt_tauric_staleness_and_news`, `test_v4_sec_xbrl_fundamentals_and_maturity_wall_override`, `test_v4_tauric_oas_history_attribution_jan1_drawdown_gpu_fallback_and_scorecard`, and `test_phase5_igv_private_credit_spillover_watch` in [`tests/python/monitors/test_monitor_ai_credit.py`](../../../tests/python/monitors/test_monitor_ai_credit.py) plus [`tests/python/test_core_analysis_macro_plumbing.py`](../../../tests/python/test_core_analysis_macro_plumbing.py) verify all invariants.
