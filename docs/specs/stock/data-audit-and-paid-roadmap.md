# Stock Monitor — PM Data Audit, Coverage Boundary & Paid Data Roadmap

Normative for `build_coverage_boundary` in [`monitor_stock.py`](../../../scripts/monitors/monitor_stock.py) and source-by-source institutional data audit of all 18 feeds. Companion: [`architecture-provenance.md`](./architecture-provenance.md) (`StockConfig`, 40-col `stocks-history.csv`, 18-feed provenance, `06:20 HKT` DAG Wave 5). Tests: [`test_monitor_stock_institutional.py`](../../../tests/python/monitors/test_monitor_stock_institutional.py) (`test_wave4_coverage_boundary_modes_and_sectors`, `test_v4_coverage_boundary_fpi_and_yahoo_ohlcv`, `test_nvda_and_avgo_ai_semis_profiles_peers_boundary_and_credit`).

## 1. Executive PM Coverage Verdict

Qualitative desk coverage vs. institutional prime-brokerage/terminal stacks (not empirical backtest hit rates): **`~85–90%`** with optional `TAURIC_API_KEY` (`~80–85%` in `$0` mode) for daily setup vetting, audited XBRL cash-quality/RPO diligence, factor-hedged sizing, and macro/credit transmission; **`~35–45%`** for intraday short-squeeze defense (`CTB`/borrow utilization), signed customer-origin options flow, and daily consensus revision velocity.

| Decision Domain | Cadence | `$0` Mode | With Tauric | Summary |
| :--- | :--- | :-: | :-: | :--- |
| **Sizing, Event & Macro/Credit Vetoes** | Daily (`06:20 HKT`) | **~84%** | **~90%** | 8-signal `-12..+7` scorecard, fail-closed `cap_veto`/`DATA UNAVAILABLE`, `ORCL`/`CRWV`/`CCC` credit tiers, WoW deltas, and deterministic Trade Expression. |
| **Audited Cash Quality, Backlog & Filings** | Daily / T+1 | **~88%** | **~88%** | `$0` SEC EDGAR XBRL (Cash, Debt, RPO, Prepay, Leases, CapEx, `OCF/NI`, runway, multi-Q trajectories, `ai_semis` inventory) + Form 4 Up-C, `13D`, badged `8-K` (incl. `Item 2.04`). |
| **Factor Risk, Hedge Ratio & Rel-Val** | Daily / Weekly | **~85%** | **~88%** | `$0` Yahoo Chart 260D OHLCV gives C2C `21D RV`, exact DMAs, and 60D OLS `β`/`R²`/`1.50×`-capped pair hedge; strict `EV/Sales` vs `P/S`, XBRL/Tauric fallbacks, Henry Hub NG/`UNG`. |
| **Vol Pricing, Skew & Options Structure** | Daily | **~75%** | **~85%** | `$0` C2C RV + OptionCharts IV/OI; Tauric adds OI Walls, Max Pain, `25Δ` skew, unsigned `OI-GEX`, IV term ratio, ATM spread veto, and variance-stripped earnings straddles. |
| **Short-Squeeze Defense & Signed Flow** | Intraday / T+1 | **~35%** | **~45%** | Public SI lags 10–14d (`CTB`/utilization invisible); OptionCharts and Tauric OI/Greeks are unsigned. |
| **Revision Velocity & Sector KPIs** | Weekly / Intra-Q | **~45%** | **~62%** | Tauric `/analyst` + `/calendar` + 63D EPS/PE quadrant add context; daily Visible Alpha/FactSet NTM velocity and private sector KPIs remain invisible. |

## 2. 18-Feed Source Audit

| # | Feed Key | Mode | Grade | Latency | PM Signal | Main Limitation / Fallback |
| :-: | :--- | :-: | :-: | :--- | :--- | :--- |
| 1 | `finnhub_quote` | Key | **A−** | Live (`t` → US ET) | Spot price, intraday `%`/`$`, day H/L | Falls back to Finviz `Price`. |
| 2 | `finviz_positioning` | `$0` | **B+** | Session | Valuation, margins, `Cash/sh`, `52W`, `SMA`, `SI`, `Rel Vol`, `ATR` | Up-C `Shs Out` guarded (`>10%`); missing Sales/Fwd P/E backfilled via XBRL + Tauric. |
| 3 | `tauric_ohlcv` | Key/`$0` | **A** | Settled EOD | 260D C2C `5/21/63D RV`, gap share, exact DMAs, OLS series | Yahoo Chart `$0` fallback (`query1`→`query2`); degrades to Finviz Parkinson RV. |
| 4 | `factor_benchmarks` | Key/`$0` | **A** | Settled EOD (`/tmp`) | 60D OLS `β`, `R²`, `1D/5D` `idio_z`, pair hedge (`R² >= 0.25`) | Needs `>= 21` bars; `None` hedge below `R² 0.25`; `SMH` self-weight noted for `NVDA`/`AVGO`. |
| 5 | `optioncharts_flow` | `$0` | **B** | EOD (`>5d` stale) | Contract vol, P/C vol/OI, OI vs 30d, `30d IV`, `IV Rank` | Unsigned; `<1,000` vol veto; stale/missing IV backfilled by Tauric ATM IV. |
| 6 | `tauric_options` | Key | **A−** | EOD (0d) | OI Walls, Max Pain, `25Δ` skew, unsigned `OI-GEX`, term ratio, ATM straddle/spread | Unsigned OI only; chain fetch gated on `/breakdown` success (0 waste on unsupported tickers). |
| 7 | `sec_xbrl` | `$0` | **A** | GAAP (`10-Q/K/20-F`) | Audited Cash, Debt, RPO, Prepay, Leases, Inventory, OCF, CapEx, FCF, runway, trajectories | Same-period `end == bs_end`; no `FCF = OCF` fabrication; `fpi_annual_lag` (`>180d`) degraded. |
| 8 | `sec_filings` | `$0`/Key | **A** | T+0 | Form 4 (Up-C, `10b5-1`, code `J`), `13D_X01`, badged `8-K`/`6-K`/`10-Q` (`Item 2.04`) | `0.15s` SEC pacing; cover-page boilerplate filtered. |
| 9 | `finnhub_sentiment` | Key | **B−** | Monthly (`>60d` stale) | Fallback ratings + monthly MSPR | MSPR bundles gifts/10b5-1 (`>=1M` caveated); Form 4 XML authoritative. |
| 10 | `peer_comps` | `$0` | **B+** | Session | Anti-429 peers (`v=152`) & ETFs (`v=141/171`), strict `EV/Sales`, medians, alpha, `NVDA`/`AVGO` spread | Stocks/ETFs kept separate; 401/403 short-circuit. |
| 11 | `cross_monitor_csvs` | `$0` | **A** | Daily (`06:20 HKT` Firestore) | Row-coherent `<=7d` macro + WoW deltas (`gpu`, `credit`, `fedwatch`, `positioning`, Ornn OCPI/OTPI) | Stale (`>7d`) triggers fail-closed `cap_veto` & `DEGRADED`. |
| 12 | `energy_fuel` | Key/`$0` | **A−** | Live/Session (`/tmp`) | Henry Hub `NG` futures + `$0 UNG` proxy (`BE`, `EROC`) | Zero-key runs never read cached Tauric `NG`. |
| 13 | `tauric_analyst` | Key | **A−** | Live | Ratings, mean/median/range targets, Fwd/TTM EPS (`Fwd P/E` fallback) | Point-in-time; multi-horizon drift tracked via `stocks-history.csv`. |
| 14 | `tauric_calendar` | Key | **A−** | Live | Next earnings date + consensus EPS/rev bar (`0–14d` binary cap) | Falls back to Finviz `Earnings`. |
| 15 | `tauric_digest` | Key | **B+** | Daily (`>14d` stale) | Polarity-tagged event bullets & watch items | Small-cap coverage varies (`404 not_published`). |
| 16 | `tauric_thesis` | Key | **B** | Rolling (`>30d` stale) | Structured drivers, risks, catalysts, open questions | Third-party AI text can conflate entities — cross-check vs. SEC filings. |
| 17 | `tauric_research` | Key | **B** | Rolling (`>30d` stale) | Stance badge (`BULLISH`/`NEUTRAL`/`BEARISH`) | Point-in-time metadata. |
| 18 | `news_feed` | `$0`/Key | **B+** | Near real-time (`36h`) | Disambiguated news, Jaccard `0.55` dedup, non-Latin suppression, mega-cap prioritization, 7 catalyst buckets | Misses paywalled morning notes and intraday tape rumors. |

## 3. Mode- & Sector-Aware Coverage Boundary (`build_coverage_boundary`)

Emitted as `### Coverage Boundary — What Free Public Data Cannot Observe` (enforced by [`verify_gates.py`](../../../scripts/ops/verify_gates.py)):
1. **Always:** Lagged Short Interest (`10–14d` settlement lag; live `CTB`/utilization invisible).
2. **Mode-aware:** Distinguishes Tauric unsigned OI/GEX/skew vs. OptionCharts-only; Tauric OHLCV vs. `$0` Yahoo Chart OHLCV vs. Parkinson range fallback; Tauric analyst + AI thesis verification caveat vs. Finviz/Finnhub snapshot-only; and `xbrl_fpi_lag` (`fpi_annual_lag or is_fpi_20f`) Form `20-F` annual XBRL lag (`6-K` intra-year updates).
3. **Sector-aware (`profile["theme"]`):** Tailored bullets for `ai_neocloud` (cluster MW/ABS covenants), `ai_power_grid` (interconnection queues/private PPAs), `ai_semis` (TSMC CoWoS allocation, custom XPU ramps, NVLink attach, export licensing), `mortgage_fintech` (daily lock volumes/GOS/MSR marks), and `general`.

## 4. Ranked Paid Data Roadmap (Remaining ROI)

1. **Real-Time Stock-Loan / `CTB` & Utilization:** `$0` IBKR SLB feed → ORTEX (`~$80–$150/mo`) → S3 Partners / Hazeltree (`$25k–$60k+/yr`).
2. **Signed Customer Options Flow & Signed `GEX`:** Unusual Whales / MenthorQ / SpotGamma (`~$100–$300/mo`) → CBOE Open-Close + OPRA/LiveVol (`$1.5k–$5k+/mo`).
3. **Daily Estimate Revision Velocity & Segment KPIs:** Visible Alpha / FactSet / Bloomberg (`$12k–$30k+/yr`).
- **Skip List (zero incremental ROI):** Paid Form 4/13D/XBRL feeds, Finviz Elite scraping, generic AI news aggregators.

## 5. Invariants & Test Traceability (`test_monitor_stock_institutional.py`)

| ID | Invariant | Enforcing Test |
| :--- | :--- | :--- |
| **INV-AUD-1** | Differentiates Tauric vs. `$0` Yahoo Chart OHLCV vs. Parkinson, Tauric vs. OptionCharts-only, and AI thesis caveat while preserving literal `### Coverage Boundary — What Free Public Data Cannot Observe`. | `test_wave4_coverage_boundary_modes_and_sectors`, `test_v4_coverage_boundary_fpi_and_yahoo_ohlcv` |
| **INV-AUD-2** | Emits tailored sector bullets (`ai_neocloud`, `ai_power_grid`, `ai_semis`, `mortgage_fintech`) and FPI `20-F` disclosure when `xbrl_fpi_lag=True`. | `test_wave4_coverage_boundary_modes_and_sectors`, `test_v4_coverage_boundary_fpi_and_yahoo_ohlcv`, `test_nvda_and_avgo_ai_semis_profiles_peers_boundary_and_credit` |
