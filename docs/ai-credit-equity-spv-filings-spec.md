# AI Credit Stress Monitor — Equity/SPV Tape, SEC Debt Filings, Tauric Staleness & News Spec (`v3`)

> **Single Purpose:** Define the enriched Finviz credit-equity & private-credit SPV tape (`Short Float`, `Rel Vol`, dual YTD+200D ETF guard, dynamic reads for `NBIS`/`BE`/`EQIX`/`DLR`), free T+0 SEC EDGAR debt/financing radar (`ORCL` / `CRWV`), Tauric OAS/thesis staleness & WoW delta guards, and deduplicated/catalyst-tagged credit news RSS in [`scripts/monitor_ai_credit.py`](../scripts/monitor_ai_credit.py).

## 1. Problem Statement
In `v2`, `monitor_ai_credit.py`:
1. Claimed a `"short squeeze"` on `CRWV` in `evaluate_credit_equity_divergence` without fetching Finviz `shortInterestShare` (`v=131`) or `relativeVolume` (`v=141`).
2. Checked only `sma200 <= -3.0%` on credit ETFs (`BIZD`, `LQD`, `HYG`, `BKLN`), causing `BIZD` at `-13.7% YTD` to be mislabeled `Stable` whenever its spot price hovered near its 200-DMA, and printed static role strings instead of dynamic funding reads for `NBIS`, `BE`, `EQIX`, and `DLR`.
3. Had no free T+0 SEC EDGAR filings radar for `ORCL` (`0001341439`) or `CRWV` (`0001769628`) — missing `8-K` Item `2.03` (new direct financial obligation), Item `2.04` (debt acceleration/default trigger), Item `1.01` (material credit agreement), Item `3.02` (unregistered equity/warrant dilution), and `424B2`/`424B5`/`S-3` shelf/bond takedowns.
4. Accepted Tauric OAS and thesis responses without staleness guards (`> 7d` OAS / `> 30d` thesis) or WoW OAS deltas from history, and pulled narrow Google News queries that admitted Forbes billionaire net-worth fluff without catalyst tags.

## 2. Normative Invariants

### `INV-AC-EQ-1` — Enriched Finviz Tape (`v=131`/`141`/`171`), Short-Squeeze Verification & Dual ETF Guard
- `_fetch_finviz_screener_perf(tickers, *, include_ownership=False)` parses `price`, `change`, `perf1w`, `perf4w`, `perfYtd`, `relativeVolume`, `sma200`, `sma50` (and `shortInterestShare`, `shortInterestRatio` on stocks via `v=131`, keeping stocks and ETFs in separate Finviz calls) and applies `html.unescape(...)` to cleaned cells.
- `evaluate_credit_equity_divergence(ticker, eq_1m, cds_bp, bond_px, cds_1w, *, short_float=None, rel_vol=None)`:
  - On `CRWV`: when `eq_1m >= 15.0` and `bond_px < 85.0`: if `short_float is not None and short_float >= 15.0`, explicitly verifies **`SHORT-SQUEEZE DIVERGENCE`** citing `SI {short_float:.1f}%`; otherwise labels **`DIVERGENCE`** (equity bounce unconfirmed by distressed HoldCo debt).
  - On `ORCL`: flags `FALLEN-ANGEL RISK` (`>= 400 bp`), `WATCH` (`eq_1m >= 8%` with `cds_bp >= 340 bp`), or aligned spread context.
- Credit market ETFs (`LQD`, `HYG`, `BKLN`, `BIZD`) use a **dual YTD + 200-DMA guard**:
  - Flag **Stress / Below Trend** when `sma200 <= -3.0%` OR `ytd <= -10.0%` (e.g., `BIZD -13.7% YTD` surfaces `SPV/Direct-Lending Stress` even if `sma200` is `-1.5%`).
- `NBIS`, `BE`, `EQIX`, `DLR`, and `OWL` receive live dynamic funding reads based on `perf4w`, `perfYtd`, `sma200`, and `shortInterestShare` rather than static descriptions.

### `INV-AC-SEC-1` — Free T+0 SEC EDGAR Debt & Financing Radar (`ORCL` & `CRWV`)
- Define `SEC_DEBT_ISSUERS = (("ORCL", "Oracle", "0001341439"), ("CRWV", "CoreWeave", "0001769628"))` and use an SEC-compliant contact `User-Agent` (`IbkrPortfolioAnalyzer contact@ibkr-analyzer.local` by default, overridable via `SEC_USER_AGENT`).
- `fetch_sec_debt_filings(ref_date, *, user_agent=..., window_days=30, pace_sec=0.15, feed_states=None) -> List[Dict[str, Any]]`:
  - Fetches `https://data.sec.gov/submissions/CIK{cik}.json` per issuer with per-issuer fault isolation (`try/except`) and `>= 0.15s` pacing.
  - Filters filings within `<= window_days` matching debt/financing forms:
    - `8-K` / `8-K/A` containing Item `1.01`, `1.02`, `2.03`, `2.04`, `3.02`, or `8.01` (with severity `HIGH` for `2.04`/`2.03`/`1.01`/`3.02`, `MEDIUM` for `1.02`/`8.01`).
    - `424B2`, `424B5`, `424B3`, `FWP`, `S-3`, `S-3ASR` (prospectus/shelf/bond issuance takedowns, severity `HIGH` for `424B2`/`424B5`/`S-3ASR`).
    - `10-Q`, `10-K` (quarterly/annual debt footnote updates, severity `INFO`).
  - Builds clickable EDGAR index URLs (`https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc_nodash}/{acc}-index.htm`), flags `has_distress_or_issuance_filing` (`2.04`, `2.03`, `424B2`, `424B5`), and renders `### Recent SEC Debt & Financing Filings (ORCL / CRWV — 30d)`.
  - Populates `feed_states["sec_edgar_debt"]` cleanly (`ok` even when 0 filings matched in 30d if both issuers fetched cleanly, `degraded` if 1 issuer failed, `unavailable` if both failed).

### `INV-AC-TAURIC-1` — Tauric OAS & Thesis Staleness Guards + WoW OAS Delta
- `fetch_tauric_credit_spreads(..., ref_date=None)` annotates `age_days` and `stale = (age_days > 7)`; when stale, marks `feed_states["tauric_credit_oas"]` as `degraded` (`stale >7d`) and badges the OAS table heading/row.
- `fetch_tauric_credit_thesis(..., ref_date=None)` annotates `age_days` and `stale = (age_days > 30)`; when stale, marks `feed_states["tauric_thesis_*"]` as `degraded` (`stale >30d`) and surfaces an explicit age badge.
- When `ai-credit-history.csv` contains prior `tauric_bbb_oas_bp` / `tauric_b_oas_bp` / `tauric_ccc_oas_bp` observations (`5–10d` prior), `build_markdown` appends WoW OAS deltas (`1W: ±X bp`) so desk analysts can see whether `ORCL`/`CRWV` spread widening is macro beta or idiosyncratic.

### `INV-AC-NEWS-1` — Deduplicated, Noise-Filtered, Catalyst-Tagged Credit RSS
- Expand Google News credit RSS query to cover `Oracle`, `CoreWeave`, `Blue Owl`, `hyperscaler` debt/bond issuance, `Moody`, `S&P`, `Fitch`, `private credit`, `SPV`, and `CDS`.
- Reject non-credit noise headlines (e.g., billionaire net-worth rankings, stock-quote aggregator snippets, generic earnings calendar stubs) via `is_credit_news_noise(title, source)`.
- Deduplicate near-identical syndicated titles using token Jaccard similarity (`>= 0.75`) in addition to prefix normalization.
- Prefix each surviving headline with a deterministic desk catalyst tag (`[RATING]`, `[ISSUANCE]`, `[SPV / PRIVATE CREDIT]`, `[CDS / SPREADS]`, `[REFI / COVENANT]`, or `[CREDIT]`).

## 3. Verification
- Unit test `test_wave3_equity_spv_sec_debt_tauric_staleness_and_news` in [`tests/test_monitor_ai_credit.py`](../tests/test_monitor_ai_credit.py) verifies:
  1. `CRWV` short-squeeze verification when `short_float >= 15%` vs. plain divergence, plus `BIZD -13.7% YTD` dual-guard stress detection even when `sma200 > -3%`, and dynamic reads for `NBIS`/`BE`/`EQIX`/`DLR`.
  2. `parse_sec_debt_filings` extracts `8-K` Items `2.03`/`2.04`/`1.01` and `424B5` takedowns within 30d while excluding older/irrelevant filings, and renders the SEC Debt table.
  3. Tauric OAS (`> 7d`) & thesis (`> 30d`) staleness flags mark provenance `degraded`, and WoW OAS delta renders when history exists.
  4. News hygiene filters Forbes net-worth fluff, deduplicates syndicated Jaccard twins, and applies `[RATING]` / `[ISSUANCE]` / `[SPV / PRIVATE CREDIT]` tags.
