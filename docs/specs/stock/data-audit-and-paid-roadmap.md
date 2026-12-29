# Stock Monitor (`v4`) — Hedge Fund PM Data Audit & Paid Data ROI Roadmap

**Document Version:** `4.0`  
**Effective Date:** `2026-12-28`  
**Status:** Source-by-source institutional data audit of all 18 feeds, mode-/sector-aware free-vs-paid Coverage Boundary, and paid-data ROI roadmap for [`scripts/monitors/monitor_stock.py`](../../../scripts/monitors/monitor_stock.py) ([`.github/workflows/stocks-daily-monitor.yml`](../../../.github/workflows/stocks-daily-monitor.yml))  
**Companion System Spec:** [`docs/specs/stock/architecture-provenance.md`](./architecture-provenance.md) *(StockConfig + watchlist.json wiring, 35-column `stocks-history.csv`, 18-feed provenance table, 22:45 UTC / 06:45 HKT schedule & webhook contract)*  
**Verified By:** [`tests/python/monitors/test_monitor_stock_institutional.py`](../../../tests/python/monitors/test_monitor_stock_institutional.py) (`test_wave4_coverage_boundary_modes_and_sectors`, `test_v4_coverage_boundary_fpi_and_yahoo_ohlcv`)

---

## 1. Executive PM Verdict: Is the `v4` Stack Sufficient?

**Short answer:** **Yes (`~85–90%` with optional `TAURIC_API_KEY`; `~80–85%` in pure `$0` zero-key mode) for daily single-stock AI Datacenter & Power setup vetting, audited cash-quality/RPO diligence, factor-hedged sizing, event/dilution risk control, and macro/credit/fuel transmission; No (`~35–45%`) for intraday short-squeeze defense (`CTB`/borrow utilization), signed customer-origin options flow, or daily buy-side consensus revision trajectories.**

> **MRM / Peer-Review Scope Note:** Percentages below are qualitative buy-side desk coverage estimates against institutional prime-brokerage / terminal stacks (not empirical backtest hit rates). All free-vs-paid boundaries are mirrored dynamically in `build_coverage_boundary(...)` at the end of every generated briefing and enforced by [`scripts/ops/verify_gates.py`](../../../scripts/ops/verify_gates.py).

| Decision Type | Cadence | Free `$0` Mode (`v4`) | With `TAURIC_API_KEY` (`v4`) | PM Assessment |
| :--- | :--- | :---: | :---: | :--- |
| **Daily Position Sizing & Event/Macro/Credit Veto** | Daily (`06:45 HKT`) | **~84%** | **~90%** | 8-signal bounded PM Sizing Directive (`-12..+5`), `IV >= 85%` VRP chaos guard, hard caps on `MECHANICAL FLUSH` / `30d IV >= 100%` / binary earnings / material dilution, wired `dc_offtaker` (`ORCL 5Y CDS`) + `neocloud_crwv` (`CRWV 5Y CDS`) + `CCC OAS` + WoW macro deltas, and deterministic **Trade Expression** selector. |
| **Audited Cash Quality, Backlog & SEC Filings** | Daily / T+1 | **~88%** | **~88%** | Official `$0` **SEC EDGAR XBRL Company Facts** adds audited Cash, Debt, RPO Backlog (`$1.80B` `EROC`, `$21.33B` `NBIS`), Customer Prepayments, Lease Obligations, CapEx Intensity, and `OCF/NI` cash conversion (`BE` `52%` drag!), alongside Form 4 Up-C derivative holdings, `SCHEDULE_13D_X01`, and event-badged `8-K`/`6-K`/`10-Q`. |
| **Factor Risk, Hedge Ratio & Relative Value** | Daily to Weekly | **~85%** | **~88%** | Even in pure `$0` mode, Yahoo Chart v8 OHLCV delivers **260D close-to-close `21D RV`, exact DMAs, and trailing 60D OLS factor `β`, `R²`, idiosyncratic `z-score`, and pair-hedge ratios** (`SMH` `R²=72%` on `NBIS`; `GRID` `R²=76%` on `BE`, `62%` on `EROC`), plus strict `EV/Sales` vs. `P/S` separation, XBRL `EV/Ann.Sales` & Tauric `Fwd P/E` fallbacks, and Henry Hub NG / `UNG` power fuel economics. |
| **Vol Pricing, Skew & Options Microstructure** | Daily | **~75%** | **~85%** | Pure `$0` mode now gets true C2C `21D RV` + OptionCharts IV/OI; enabling `TAURIC_API_KEY` adds Call/Put OI Walls, Max Pain, **near-expiry `25Δ` Put–Call IV skew, unsigned `OI-GEX`, front/next IV term structure, ATM straddle move, and bid-ask liquidity spread veto** (plus live Tauric ATM IV fallback). |
| **Short-Squeeze Defense & Signed Dealer Flow** | Intraday / T+1 | **~35%** | **~45%** | Public exchange Short Interest still lags 10–14 days (`CTB` & borrow utilization invisible); OptionCharts & Tauric OI/Greeks remain unsigned (no customer buy-to-open vs. sell-to-open or true signed dealer GEX). |
| **Estimate Revision Velocity & Sector KPIs** | Weekly / Intra-Quarter | **~45%** | **~62%** | Tauric `/analyst` + `/calendar` adds target dispersion, Fwd/TTM EPS, and next-quarter EPS/rev bar; daily FactSet/Visible Alpha NTM revision velocity and private sector KPIs (MW utilization, utility interconnection queues, lock volumes) remain outside free feeds. |

---

## 2. Source-by-Source Audit of All 18 Feeds in `monitor_stock.py` (`v4`)

| # | Provenance Key & Source | Mode | Grade | Latency | What It Gives a PM | Where It Breaks / Failure Mode |
| :-: | :--- | :---: | :---: | :--- | :--- | :--- |
| **1** | `finnhub_quote` — Finnhub `/api/v1/quote` | Free Key | **A−** | Live / Session (`t` → US ET) | Authoritative spot price, intraday `%` / `$` change, and day high/low. | Requires `FINNHUB_API_KEY`; falls back seamlessly to Finviz `Price`. |
| **2** | `finviz_positioning` — Finviz `quote.ashx` (`snapshot-table2`) | `$0` Free | **B+** | Delayed / Session | Valuation, margins, `Cash/sh`, `Shs Outstand`, `52W`, `SMA`, `Short Float`, `Rel Vol`, `ATR`. | Up-C/multi-class `Shs Outstand` guarded (`>10%` check); newly public tickers (`EROC`) may omit TTM Sales/Fwd P/E (now backfilled via XBRL + Tauric EPS). |
| **3** | `tauric_ohlcv` — Tauric `/history` primary + Yahoo Chart v8 (`$0`) fallback | Optional Key + `$0` | **A** | Settled EOD (`split_dividend_adjusted`) | True close-to-close `5D/21D/63D RV`, overnight gap-vol share, exact `20/50/200-DMA` triggers, and `close_series` for OLS regression. | Yahoo requires browser UA (`YAHOO_BROWSER_UA`) + `query1`/`query2` fallback; degrades cleanly to Finviz Parkinson RV if both Tauric and Yahoo fail. |
| **4** | `factor_benchmarks` — Tauric / Yahoo Chart (`SPY`, `SMH`, `GRID`, `XLF`, `QQQ`) | Optional Key + `$0` | **A** | Settled EOD (cached/day in `/tmp`) | Trailing 60D OLS `β`, `R²`, `1D/5D` idiosyncratic alpha `z-scores`, and dollar-neutral pair-hedge ratios (`R² >= 0.25`). | Requires `>= 21` overlapping daily bars; suppresses pair hedge automatically when `R² < 0.25`. |
| **5** | `optioncharts_flow` — OptionCharts `/options` & `/open-interest` | `$0` Free | **B** | EOD (0–1d; `>5d` flagged stale) | Daily contract volume, P/C volume & OI ratios, OI vs. 30d avg, `30d IV`, `IV Rank`. | **Unsigned flow**; `<1,000` contracts triggers illiquid options veto; missing/stale IV backfilled by Tauric ATM IV when available. |
| **6** | `tauric_options` — Tauric `/options/breakdown` + near-expiry `/options?expiry=` | Optional Key | **A−** | EOD (0d lag) | Call/Put OI Walls, Max Pain, `25Δ` Put–Call IV skew, **unsigned** near-expiry `OI-GEX` (`$M/1%`), front/next IV term ratio, ATM straddle move, and ATM bid-ask spread liquidity (`>=12%` veto). | **Unsigned OI only**; `/options?expiry=` gated on `/options/breakdown` success (0 wasted credits on unsupported names like `NBIS`/`EROC`). |
| **7** | `sec_xbrl` — SEC EDGAR `api/xbrl/companyfacts/CIK*.json` | `$0` Free | **A** | Official GAAP (`10-Q`/`10-K`/`20-F`) | Audited Cash, Debt, Net Cash/Debt (or `Corp LT Debt`), **RPO Backlog**, **Customer Prepayments**, Lease Obligations, OCF, `OCF/NI` Cash Conversion, CapEx Intensity, FCF, Investing CF fallback & Cash Runway. | Strict same-period BS coherence prevents zombie tag mixing; `capex is None` never fabricates `FCF = OCF`; Foreign Private Issuers (`20-F`, `>180d`) flagged `DEGRADED` (`fpi_annual_lag`) so stale FY numbers never fire false alerts. |
| **8** | `sec_filings` — Finnhub `/stock/filings` + SEC EDGAR `submissions/CIK*.json` | `$0` / Free Key | **A** | Real-Time / T+0 | Form 4 XML (non-derivative `post_common_shares` + Up-C derivative holdings annotation, `<aff10b5One>`, code `J`), `SCHEDULE_13D_X01`, iXBRL-cleaned `8-K`/`6-K`/`10-Q` with `[CONVERTIBLE / DEBT]`, `[ATM / OFFERING]`, `[PPA / CONTRACT]` event badges. | SEC `0.15s` request pacing; cover-page boilerplate filtered strictly. |
| **9** | `finnhub_sentiment` — Finnhub `/recommendation` & `/insider-sentiment` | Free Key | **B−** | Monthly (`>60d` MSPR flagged stale) | Fallback Buy/Hold/Sell counts + monthly MSPR. | MSPR bundles gifts/exchanges/10b5-1 (caveated `>=1M` shares; Form 4 XML authoritative). |
| **10** | `peer_comps` — Finviz Batch (`v=152` stocks; separate `v=141`/`171` ETFs) | `$0` Free | **B+** | Session | Anti-429 peers (honoring `watchlist.json` overrides + `GNRC` for `EROC`), strict `EV/Sales` vs. `P/S` separation, peer medians, and excess alpha vs. `SMH`/`GRID`/`QQQ`/`XLU`/`SPY`/`XLF`. | Stocks and ETFs kept strictly separate; falls back through legacy screener views to paced `quote.ashx`. |
| **11** | `cross_monitor_csvs` — Local `data/*-history.csv` (`gpu`, `credit`, `fedwatch`, `positioning`) | `$0` Free | **A** | Daily (`06:20–06:40 HKT`) | Row-coherent `<=7d` TTL macro transmission + **WoW momentum deltas (`4–14d`)**, `CRWV` & `ORCL` 5Y CDS tiers, `US HY CCC OAS`, `10Y UST` & TIPS real yields, v4 weighted CTA / `PM` score / `MOVE`, and GPU spot rent demand pulse. | Stale CSVs (`>7d`) suppressed from active vetoes and flagged `DEGRADED` across both live and fallback provenance paths. |
| **12** | `energy_fuel` — Tauric Continuous `NG` Futures + `$0` Finviz `UNG` Proxy | Optional Key + `$0` | **A−** | Live / Session (cached/day) | Henry Hub natural gas (`$/MMBtu`, 1D/1M `%`) + `UNG` ETF proxy for behind-the-meter fuel-cell & gas-turbine feedstock economics (`BE`, `EROC`). | Zero-key runs strictly skip cached Tauric `NG` and fall back cleanly to `$0` `UNG`. |
| **13** | `tauric_analyst` — Tauric `/analyst` | Optional Key | **A−** | Live | Buy/Hold/Sell counts, Mean/Median/Range target dispersion, Fwd/TTM EPS (also feeds subject `Fwd P/E` fallback). | Point-in-time snapshot; track WoW revision drift via `stocks-history.csv`. |
| **14** | `tauric_calendar` — Tauric `/calendar` | Optional Key | **A−** | Live | Authoritative next earnings date + consensus EPS/rev bar feeding binary-event `0–14d` hard sizing cap. | Falls back cleanly to Finviz `Earnings`. |
| **15** | `tauric_digest` — Tauric `/digest` | Optional Key | **B+** | Daily (`>14d` flagged stale) | Curated institutional headline, polarity-tagged event bullets, and key watch items. | Coverage varies by market cap (`EROC` returns `not_published`, non-retryable). |
| **16** | `tauric_thesis` — Tauric `/thesis` | Optional Key | **B** | Rolling (`>30d` flagged stale) | Structured live thesis narrative, drivers, risks, catalysts, open questions. | **Upstream AI narrative caveat:** third-party AI thesis synthesis can occasionally introduce entity conflations (e.g., Rocket Companies vs. Rakuten) — always cross-verify against primary SEC filings (disclosed explicitly in Coverage Boundary). |
| **17** | `tauric_research` — Tauric `/research` | Optional Key | **B+** | Rolling (`>30d` flagged stale) | Research stance badge (`BULLISH` / `NEUTRAL` / `BEARISH`) surfaced on dashboard cards. | Point-in-time stance metadata. |
| **18** | `news_feed` — Finnhub `/company-news` + Google News RSS *(Yahoo RSS removed)* | `$0` / Free Key | **B+** | Near Real-Time (`36h` window) | Entity-disambiguated news, AI DC/Power catalyst rules, stop-word Jaccard (`0.55`) semantic dedup, non-Latin reprint suppression, `[PEER READ-THROUGH]` separation, and calibrated sentiment. | Misses paywalled sell-side morning notes (Bloomberg/WSJ/FT) and intraday tape rumors. |

---

## 3. Mode- & Sector-Aware Coverage Boundaries (`build_coverage_boundary`)

Every generated stock report ends with `### Coverage Boundary — What Free Public Data Cannot Observe`, rendered dynamically based on:
1. **Active Data Mode (`$0` Yahoo OHLCV / Parkinson fallback vs. `TAURIC_API_KEY` Active):**
   - **Realized Volatility, Factor Beta & Intraday Microstructure:** When 260D OHLCV is active (`Tauric` or `YahooChart` `$0`), accurately names the active OHLCV provider (`Tauric 260D split-adjusted OHLCV` vs. `Yahoo Chart ($0) 260D split-adjusted OHLCV`) and notes that intraday order-book depth, dark-pool blocks, and 15:50 ET MOC imbalances remain invisible; when neither OHLCV feed succeeds, explicitly warns that Finviz Parkinson range RV misses overnight gaps.
   - **Options Positioning:** Notes unsigned OI Walls, Max Pain, near-expiry unsigned `OI-GEX`, and `25Δ` skew when Tauric options are active vs. OptionCharts-only unsigned limits when inactive.
   - **Consensus & Third-Party AI Thesis Caveat:** When Tauric analyst/digest/thesis feeds are active, discloses that daily FactSet/Visible Alpha NTM revision trajectories remain invisible and **third-party AI thesis narratives should always be verified against primary SEC filings**.
   - **Foreign Private Issuer (`20-F`) XBRL Lag (`xbrl_fpi_lag=True`):** Explicitly adds a boundary bullet noting that FPIs (`NBIS`) file audited XBRL on annual Form `20-F` rather than quarterly `10-Q`, so intra-year cash burn/debt/backlog updates reside in Form `6-K` exhibits.
2. **Sector Theme (`profile["theme"]`):** Tailored sector bullets for `ai_neocloud` (`NBIS`), `ai_power_grid` (`BE`/`EROC`), `mortgage_fintech` (`RKT`), and `general`.

---

## 4. Ranked Paid Data Roadmap (Highest to Lowest Remaining PM ROI)

*(Delivered in `v3`–`v4` at zero additional vendor spend: 260D split-adjusted OHLCV C2C RV + overnight gap share + 60D OLS factor beta/idiosyncratic alpha even in `$0` mode via Yahoo Chart fallback, official `$0` SEC EDGAR XBRL RPO/Prepay/CapEx/Cash-Conversion/Runway, Tauric near-expiry `25Δ` skew + unsigned `OI-GEX` + IV term structure + ATM bid-ask spread, and Henry Hub NG / `UNG` power fuel inputs.)*

### Rank 1 (Highest Remaining ROI): Real-Time Stock-Loan / Short-Borrow Utilization & CTB
- **Problem solved:** Replaces 10–14d lagged exchange Short Interest on battleground names (`EROC` ~57% SI, `NBIS` ~24% SI, `RKT` ~17% SI) with **T+1 Shares-on-Loan, Utilization %, Cost-to-Borrow (`CTB`), and prime-broker recall alerts**.
- **Tiered options:** `$0` **IBKR SLB** shortable-shares/fee-rate FTP/TWS feed first → **ORTEX** (`~$80–$150/mo`) → **S3 Partners / Hazeltree** (`$25k–$60k+/yr`).

### Rank 2: Signed Customer-Origin Options Flow & Signed Dealer Gamma (`GEX`)
- **Problem solved:** Upgrades unsigned OI Walls / unsigned OI-GEX to **signed customer buy-to-open vs. sell-to-open sweeps and true signed dealer gamma-flip strikes**.
- **Tiered options:** **Unusual Whales / MenthorQ / SpotGamma** (`~$100–$300/mo`) → **CBOE Open-Close Volume Summary + OPRA / LiveVol** (`$1,500–$5,000+/mo`).

### Rank 3: Daily Consensus Estimate Revision Velocity & Segment KPIs
- **Problem solved:** Replaces point-in-time consensus snapshots with **daily NTM EPS/EBITDA revision velocity and segment-level KPI consensus** (Nebius ARR/MW ramp, Bloom MW factory utilization & backlog conversion, Rocket GOS bps & lock volumes).
- **Tiered options:** **Visible Alpha / FactSet / Bloomberg** (`$12k–$30k+/yr`).

### Skip List (Zero Incremental ROI Over `v4`)
- **Paid SEC Form 4 / 13D/13G / XBRL financial-statement feeds, Finviz Elite scraping tiers, or generic AI stock-news aggregators:** Fully superseded by `v4`'s direct SEC EDGAR XBRL + Form 4/13D/iXBRL parsers, anti-429 Finviz batch engine, `$0` Yahoo OHLCV + 60D OLS factor regression, and cross-monitor macro/credit/fuel stack.

---

## 5. Mandatory Audit Invariants & Test Traceability

| ID | Invariant | Enforcing Unit Test (`tests/python/monitors/test_monitor_stock_institutional.py`) |
| :--- | :--- | :--- |
| **INV-AUD-1** | **Mode-Aware Coverage Boundary:** `build_coverage_boundary` differentiates Tauric OHLCV vs. `$0` Yahoo Chart OHLCV (`ohlcv_source="YahooChart"`) vs. Parkinson fallback, Tauric unsigned OI/GEX/skew vs. OptionCharts-only, and Tauric AI thesis verification caveat while always preserving `### Coverage Boundary — What Free Public Data Cannot Observe`. | `test_wave4_coverage_boundary_modes_and_sectors`, `test_v4_coverage_boundary_fpi_and_yahoo_ohlcv` |
| **INV-AUD-2** | **Sector-Specific & FPI (`20-F`) Blind-Spot Disclosure:** `ai_neocloud`, `ai_power_grid`, and `mortgage_fintech` emit tailored sector blind-spot bullets, and `xbrl_fpi_lag=True` emits the Foreign Private Issuer `20-F` annual XBRL lag disclosure. | `test_wave4_coverage_boundary_modes_and_sectors`, `test_v4_coverage_boundary_fpi_and_yahoo_ohlcv` |
