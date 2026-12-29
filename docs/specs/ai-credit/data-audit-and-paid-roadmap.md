# AI Credit Stress Monitor — Data Audit, Dynamic Coverage Boundary & Paid-Data Roadmap (`v4`)

> **Single Purpose:** Document the complete 12-feed data audit (`$0` public vs. optional `TAURIC_API_KEY`), define the mode-aware `build_coverage_boundary(...)` disclosure invariant in [`scripts/monitors/monitor_ai_credit.py`](../../../scripts/monitors/monitor_ai_credit.py), and provide a ranked buy-side ROI roadmap for institutional credit data upgrades.

## 1. Complete 12-Feed Provenance Audit (`v4`)

| # | Feed Key | Source | Cost / Auth | Cadence & Latency | Role in `v4` | Failure Mode & Guard |
| :-: | :--- | :--- | :--- | :--- | :--- | :--- |
| 1 | `gloom_cds` | Gloom Data public credit pages (7 core: `ORCL`, `CRWV`, `F`, `META`, `GOOG`, `AMZN`, `MSFT` + 3 extended: `SFTBY`, `NVDA`, `AVGO`) | `$0` public | Daily EOD (T+0/T+1) | 5Y CDS barometers, rolling `1D`/`1W`/`1M`/`60D Pctl [Nd]`, live-UST ISDA `500c` upfront (`40%r` / `20%r`) | Per-issuer fault isolation; `>5d` core staleness degradation & `[STALE Xd]` badges; fail-closed `DATA UNAVAILABLE`. |
| 2 | `finra_trace` | FINRA TRACE Public API (`corporateAndAgencySecurities` + `endOfDayPriceYield`) | `$0` public (XSRF cookie) | Daily EOD | Core `2Y`/`3.5Y`/`5Y`/`10Y` & `CRWV` Conv (straight-bond floor) + **8 ecosystem bonds** (`GEV`, `CEG`, `VST`, `TLN`, `EQIX`, `DLR`, `OBDC`, `ARCC`) | All-tenor Winsorization **before** `chg_1w`, matched-intersection `hyp_basis`, 7-session `⚠️` tape markers, `>5d` stale & `<1.5Y` roll guards. |
| 3 | `ust_curve` | U.S. Treasury Daily Par Yield Curve CSV (`home.treasury.gov`) | `$0` public | Daily EOD | Exact-maturity Treasury benchmark for G-spreads + live 5Y discount rate for CDS upfront points | `>5d` staleness degradation (`UST_STALE_MAX_AGE_DAYS`). |
| 4 | `finviz_proxies` | Finviz screener batch (`v=131`, `v=141`, `v=171`; stocks & ETFs separated) | `$0` public | Live / EOD | 12 stocks (`CRWV`, `ORCL`, `NBIS`, `BE`, `EROC`, `OWL`, `OBDC`, `EQIX`, `DLR`, `CEG`, `VST`, `TLN`) + 4 ETFs (`LQD`, `HYG`, `BKLN`, `BIZD`) | Short-squeeze check (`SI >= 15%`), calendar-invariant `high52w` + YTD + 200D guards. |
| 5 | `sec_edgar_debt` | SEC EDGAR Submissions JSON (`data.sec.gov`) | `$0` public (email `User-Agent`) | **T+0 intraday** | `8-K` (`1.01`/`2.03`/`2.04`/`3.02`) & `424B2`/`424B5`/`S-3` filings (`is_distress` separated from financing extensions) | Per-issuer fault isolation, `0.15s` pacing, `30d` window. |
| 6 | `sec_xbrl_fundamentals` | SEC EDGAR XBRL `companyfacts` (`ORCL` / `CRWV`) | `$0` public (email `User-Agent`) | Quarterly (`10-Q`/`10-K`) | Unrestricted/restricted cash, funded debt + leases, **12M debt maturity wall & cash coverage**, unrec. purchase oblig., RPO, annualized FCF, EBIT/EBITDA int. cov | Period-end anchoring prevents stale legacy tags; triggers `CRWV` 12M maturity-wall override. |
| 7 | `fedwatch_csv` | Local repo CSV `data/fedwatch-history.csv` (`06:25 HKT`) | `$0` local | Daily | All-in funding rate decomposition (`5Y`/`10Y` UST, `10Y` real yield, `1W` rate delta, `real_rate_squeeze`) | Row-coherent read + strict `<= 7d` TTL. |
| 8 | `gpu_rent_csv` | Local repo CSV `data/gpu-rent-history.csv` + `data/gpu-market-index.csv` fallback | `$0` local | Daily / Monthly idx | Neocloud GPU collateral health (`settle_*` drift or `gpu-market-index.csv` MoM fallback, `CRWV` premium) | `<= 7d` TTL; `has_drift=False` suppresses false-stable claims & Pillar 7 bonus. |
| 9 | `tauric_credit_oas` | Tauric `/v1/markets/credit/spreads` + `/v1/series/{slug}/observations?limit=35` | Optional (`TAURIC_API_KEY`) | Daily EOD | Broad US Corp OAS (`AAA`–`CCC`), day-1 `1W`/`1M` deltas, **1W Idio Δ** (`ORCL − BBB`, `CRWV − B`), date-exact CSV backfill | Graceful `not_configured`; `> 7d` staleness excludes OAS from scorecard. |
| 10 | `tauric_thesis_crwv` | Tauric `/v1/securities/CRWV/thesis` | Optional (`TAURIC_API_KEY`) | Periodic | Issuer narrative, financing risks, and catalysts for CoreWeave | Graceful degrade; `> 30d` staleness guard. |
| 11 | `tauric_thesis_orcl` | Tauric `/v1/securities/ORCL/thesis` | Optional (`TAURIC_API_KEY`) | Periodic | Issuer narrative, AI CapEx leverage risks, and catalysts for Oracle | Graceful degrade; `> 30d` staleness guard. |
| 12 | `news_rss` | Google News RSS (expanded AI infra/power/SPV/Stargate query) | `$0` public | Live (`<=30d` window, newest-first) | Catalyst-tagged credit headlines (`[RATING]`, `[SPV / PRIVATE CREDIT]`, `[CDS / SPREADS]`, `[ISSUANCE]`, `[REFI / COVENANT]`, `[COUNTERPARTY / RPO]`) | Hardened crypto/clickbait spam filter (`BeInCrypto`, etc.), Jaccard (`>= 0.75`) dedup, `<=30d` recency gate. |

*(Optional enrichment: Tauric `/v1/series/us.volatility_index.move/history` appends live `MOVE` Treasury volatility into the Macro backdrop when `TAURIC_API_KEY` is configured.)*

## 2. Normative Invariant — Dynamic Mode-Aware Coverage Boundary (`INV-AC-AUDIT-1`)
- `build_coverage_boundary(*, tauric_oas_active, tauric_thesis_active, sec_debt_active, xbrl_active=False, ecosystem_bonds_active=False)` ALWAYS emits `### Coverage Boundary — What Free Public Data Cannot Observe` and dynamically reflects active `SEC XBRL`, `ecosystem_bonds` (`OBDC`/`ARCC` only proxy BDC sentiment, not SPV loan-level marks), and optional `TAURIC_API_KEY` feeds while stating true structural blind spots (bilateral private GPU-SPV covenants, free JSON-LD omitting CDS trade counts/history, executable CDS upfront quotes, DTCC net notional, uncapped TRACE block direction, intraday new-issue concessions).

## 3. Ranked Buy-Side Paid-Data ROI Roadmap (If Upgrading Beyond `$0` + Tauric)

| Priority | Institutional Feed | Primary Blind Spot Closed | Estimated Cost Tier | Buy-Side Decision Edge |
| :-: | :--- | :--- | :--- | :--- |
| **1 (Highest ROI)** | **S&P Global / IHS Markit CDS + DTCC Trade Information Warehouse** | Executable single-name CDS bid/ask, true ISDA `500c` upfront points (`CRWV`), full term structure (`1Y`/`3Y`/`5Y`/`10Y`), and weekly DTCC net notional | Institutional (`$$$`) | Replaces indicative JSON-LD marks & analytical upfront approximations; detects front-end CDS inversions and real hedging surges. |
| **2** | **Bloomberg Terminal / BVAL + Enhanced TRACE / CreditSights** | Uncapped institutional block-size TRACE prints, dealer buy/sell axes, intraday new-issue concessions, and Moody's/S&P rating-trigger headroom | Institutional (`$$$`) | Eliminates odd-lot noise completely and monitors exact `ORCL` fallen-angel downgrade triggers ahead of primary supply. |
| **3** | **PitchBook LCD / Private-Credit SPV & Leveraged Loan Telemetry** | Secondary quotes for private/syndicated term loans, GPU-SPV warehouse pricing, and BDC fair-value loan schedules (`OBDC`/`ARCC`/`BXSL`) | Institutional (`$$`) | Exposes GPU-SPV covenant/collateral stress weeks before public HoldCo bonds or BDC equities reprice. |

## 4. Verification
- Unit test `test_wave4_coverage_boundary_modes` in [`tests/python/monitors/test_monitor_ai_credit.py`](../../../tests/python/monitors/test_monitor_ai_credit.py) asserts heading presence and dynamic Free vs. Active mode disclosures.
