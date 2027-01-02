# AI Credit Stress Monitor — 12-Feed Data Audit, Coverage Boundary & Paid Roadmap

Normative for `build_coverage_boundary` in [`monitor_ai_credit.py`](../../../scripts/monitors/monitor_ai_credit.py) (`INV-AC-AUDIT-1`). Tests: [`test_monitor_ai_credit.py`](../../../tests/python/monitors/test_monitor_ai_credit.py) (`test_wave4_coverage_boundary_modes`).

## 1. 12-Feed Provenance & Quality Audit

| # | Feed Key | Source & Mode | Cadence | Primary Signal | Failure Guard |
| :-: | :--- | :--- | :--- | :--- | :--- |
| 1 | `gloom_cds` | Gloom public pages: 7 core (`ORCL`, `CRWV`, `F`, `META`, `GOOG`, `AMZN`, `MSFT`) + 3 ext (`SFTBY`, `NVDA`, `AVGO`) (`$0`) | Daily EOD | 5Y CDS, `1D/1W/1M/60D Pctl [Nd]`, live-UST ISDA `500c` upfront (`40%r`/`20%r`) | Per-issuer isolation; `> 5d` core staleness; fail-closed `DATA UNAVAILABLE`. |
| 2 | `finra_trace` | FINRA TRACE Public API (`$0`, XSRF cookie) | Daily EOD | Core `2Y/3.5Y/5Y/10Y`, `CRWV` Conv floor, 8 ecosystem bonds (`GEV`, `CEG`, `VST`, `TLN`, `EQIX`, `DLR`, `OBDC`, `ARCC`) | All-tenor Winsorization before `1W`, matched-intersection `hyp_basis`, `> 5d` / `< 1.5Y` guards. |
| 3 | `ust_curve` | U.S. Treasury Par Curve CSV (`$0`) | Daily EOD | Exact-maturity G-spread benchmark + live 5Y discount rate | `> 5d` staleness degradation. |
| 4 | `finviz_proxies` | Finviz separate batches: 12 stocks + 5 ETFs (`LQD`, `HYG`, `BKLN`, `BIZD`, `IGV`) (`$0`) | Live / EOD | Equity/SPV tape, `SI >= 15%`, `high52w` Jan-1-safe guards, `IGV`→BDC spillover | 401/403 short-circuit; partial-group degradation. |
| 5 | `sec_edgar_debt` | SEC EDGAR Submissions (`$0`, email UA) | T+0 | `8-K` (`1.01/2.03/2.04/3.02`) & `424B2`/`424B5`/`S-3` (`is_distress` separated) | Per-issuer isolation, `0.15s` pacing, `30d` window. |
| 6 | `sec_xbrl_fundamentals` | SEC EDGAR XBRL `companyfacts` (`ORCL`/`CRWV`, `$0`) | Quarterly | Cash, funded debt + leases, **12M maturity wall**, RPO, FCF, interest cov | `period_end` anchor prevents zombie tags; triggers `CRWV` wall override. |
| 7 | `fedwatch_csv` | Firestore-synced `fedwatch-history.csv` (`06:20 HKT` W1) | Daily | All-in funding decomposition, `real_rate_squeeze`, Kalshi macro context | Row-coherent + `<= 7d` TTL. |
| 8 | `gpu_rent_csv` | Firestore-synced `gpu-rent-history.csv` + `gpu-market-index.csv` | Daily / Monthly | Neocloud GPU collateral drift (`-8%` / `-30%` List→Settle) | `<= 7d` TTL; `has_drift=False` blocks Pillar 7 `+1`. |
| 9 | `tauric_credit_oas` | Tauric `/v1/markets/credit/spreads` + backfill-only `/observations` (`AA`/`BBB`/`B`/`CCC`; optional key) | Daily EOD | Broad `AAA–CCC` OAS, **1W Idio Δ** (`ORCL − BBB`, `CRWV − B`), date-exact backfill | Graceful `not_configured`; skips `/observations` when CSV fresh; `> 7d` excluded. |
| 10 | `tauric_thesis_crwv` | Tauric `/v1/securities/CRWV/thesis` (optional key) | Periodic | CoreWeave financing risks & catalysts | `> 30d` stale guard. |
| 11 | `tauric_thesis_orcl` | Tauric `/v1/securities/ORCL/thesis` (optional key) | Periodic | Oracle AI CapEx leverage risks & catalysts | `> 30d` stale guard. |
| 12 | `news_rss` | Google News RSS (`$0`, `<= 30d`) | Live | Catalyst-tagged credit headlines (`6` buckets) | Spam filter, Jaccard `>= 0.75` dedup, newest-first. |

*(Optional enrichment: Tauric `us.volatility_index.move` daily history appends `MOVE` to Macro context when keyed.)*

## 2. Dynamic Coverage Boundary (`INV-AC-AUDIT-1`)

`build_coverage_boundary(*, tauric_oas_active, tauric_thesis_active, sec_debt_active, xbrl_active=False, ecosystem_bonds_active=False)` always emits `### Coverage Boundary — What Free Public Data Cannot Observe`, dynamically reflecting active `SEC XBRL`, `ecosystem_bonds` (`OBDC`/`ARCC` only proxy BDC sentiment, not SPV loan marks), and Tauric feeds while disclosing structural blind spots (private GPU-SPV covenants, JSON-LD omitting trade counts/history, executable CDS upfront quotes, DTCC net notional, uncapped TRACE block direction, intraday new-issue concessions).

## 3. Ranked Paid-Data ROI Roadmap

1. **S&P Global / IHS Markit CDS + DTCC TIW (`$$$`):** Executable CDS bid/ask, true ISDA `500c` upfront, full `1Y–10Y` term structure, weekly DTCC net notional.
2. **Bloomberg BVAL + Enhanced TRACE / CreditSights (`$$$`):** Uncapped block TRACE prints, dealer axes, intraday NICs, rating-trigger headroom (`ORCL` fallen-angel risk).
3. **PitchBook LCD / Private-Credit SPV Telemetry (`$$`):** Secondary syndicated/GPU-SPV loan quotes and BDC fair-value loan schedules (`OBDC`/`ARCC`/`BXSL`).
