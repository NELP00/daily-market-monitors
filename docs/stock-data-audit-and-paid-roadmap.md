# Stock Monitor (`v3`) — Hedge Fund PM Data Audit & Paid Data ROI Roadmap

**Document Version:** `3.0`  
**Effective Date:** `2026-12-28`  
**Status:** Source-by-source institutional data audit, mode-/sector-aware free-vs-paid Coverage Boundary, and paid-data ROI roadmap for [`scripts/monitor_stock.py`](../scripts/monitor_stock.py) ([`.github/workflows/stocks-daily-monitor.yml`](../.github/workflows/stocks-daily-monitor.yml))  
**Companion System Spec:** [`docs/stock-architecture-provenance-spec.md`](./stock-architecture-provenance-spec.md) *(StockConfig, 26-column `stocks-history.csv`, 15-feed provenance table, 22:45 UTC / 06:45 HKT schedule & webhook contract)*  
**Verified By:** [`tests/test_monitor_stock_institutional.py`](../tests/test_monitor_stock_institutional.py) (`test_wave4_coverage_boundary_modes_and_sectors`)

---

## 1. Executive PM Verdict: Is the `v3` Stack Sufficient?

**Short answer:** **Yes (`~80–85%` with optional `TAURIC_API_KEY`; `~72–78%` in pure `$0` zero-key mode) for daily single-stock setup vetting, event/dilution risk control, relative-value screening, and macro transmission; No (`~35–45%`) for intraday short-squeeze defense, signed customer-origin options flow, or daily consensus estimate revision tracking.**

> **MRM / Peer-Review Scope Note:** Percentages below are qualitative buy-side desk coverage estimates against institutional prime-brokerage / terminal stacks (not empirical backtest hit rates). All free-vs-paid boundaries are mirrored dynamically in `build_coverage_boundary(...)` at the end of every generated briefing and enforced by [`scripts/verify_gates.py`](../scripts/verify_gates.py).

| Decision Type | Cadence | Free `$0` Mode | With `TAURIC_API_KEY` | PM Assessment |
| :--- | :--- | :---: | :---: | :--- |
| **Daily Position Sizing & Event/Macro Veto** | Daily (`06:45 HKT`) | **~78%** | **~85%** | 8-signal bounded PM Sizing Directive (`-12..+5`), hard caps on `MECHANICAL FLUSH`, `30d IV >= 100%`, binary earnings (`0–14d`), and material dilution (`S-3`/`F-3`/`424B5` vs. routine `S-8`), plus fresh (`<=7d`) macro/credit CSV cross-links catch almost all high-impact risk traps. |
| **SEC Filings & Insider Signal Triage** | Daily / T+1 | **~85%** | **~85%** | Non-derivative-only Form 4 `post_common_shares`, `<aff10b5One>` scheduled-plan separation, `SCHEDULE_13D_X01` multi-schema XML, and iXBRL-cleaned `8-K` item decoding (`2.02`, `3.02`, `5.02`, `8.01`) reliably flag discretionary cluster selling and real capital raises. |
| **Relative Value & Alpha vs. Benchmarks** | Daily to Weekly | **~75%** | **~80%** | Anti-429 Finviz batch peers (`152` custom view) + strictly separated homogeneous ETF benchmarks (`QQQ`/`SMH`/`SPY`/`XLU`/`XLF`), Up-C/multi-class share-count guard, financials warehouse guard, and `stocks-history.csv` WoW target/SI deltas remove every silent v2 accounting bug. |
| **Vol Pricing, Triggers & Options Walls** | Daily | **~65%** | **~80%** | Pure `$0` mode uses Finviz Parkinson range RV (misses overnight gaps) and OptionCharts unsigned OI/IV; enabling `TAURIC_API_KEY` upgrades to true 260D `split_dividend_adjusted` close-to-close `21D RV` + overnight gap ratio, exact OHLCV `20/50/200-DMA`, and unsigned OI Call/Put Walls + Max Pain. |
| **Short-Squeeze Defense & Signed Dealer Flow** | Intraday / T+1 | **~35%** | **~45%** | Public exchange Short Interest lags 10–14 days (`CTB` & borrow utilization invisible); OptionCharts & Tauric options breakdowns remain unsigned (no customer buy-to-open vs. sell-to-open or true signed dealer GEX). |
| **Estimate Revision Velocity & Sector KPIs** | Weekly / Intra-Quarter | **~45%** | **~60%** | Tauric `/analyst` + `/calendar` adds target dispersion (`Med`/`Low–High`), Fwd/TTM EPS, and next-quarter EPS/rev bar; daily NTM revision trajectories, buy-side whispers, and private sector KPIs (MW utilization, mortgage lock volume) remain outside free feeds. |

---

## 2. Source-by-Source Audit of All 15 Feeds in `monitor_stock.py` (`v3`)

| # | Provenance Key & Source | Mode | Grade | Latency | What It Gives a PM | Where It Breaks / Failure Mode |
| :-: | :--- | :---: | :---: | :--- | :--- | :--- |
| **1** | `finnhub_quote` — Finnhub `/api/v1/quote` | Free Key | **A−** | Live / Session (`t` → US ET) | Authoritative spot price, intraday `%` / `$` change, and day high/low; drives subject-row parity across table & peers. | Requires `FINNHUB_API_KEY`; free tier 60 req/min rate limit (mitigated by single quote call + Finviz fallback). |
| **2** | `finviz_positioning` — Finviz `quote.ashx` (`snapshot-table2`) | `$0` Free | **B+** | Delayed / Session | Valuation (`Mkt Cap`, `EV`, `Sales`, `P/S`, `P/B`, `Fwd P/E`), margins, `Cash/sh`, `Shs Outstand`, `52W`, `SMA20/50/200`, `Short Float`, `Rel Vol`, `ATR`. | HTML DOM fragility (mitigated via `snapshot-table2` isolation); Finviz `Shs Outstand` can reflect Class A only on Up-C/multi-class issuers (mitigated by `>10%` guard); Parkinson RV misses overnight gaps. |
| **3** | `tauric_ohlcv` — Tauric `/v1/securities/{sym}/history?interval=1d&limit=260` | Optional Key | **A** | Settled EOD (`split_dividend_adjusted`) | True close-to-close `5D/21D/63D RV`, overnight gap-vol share, exact `20/50/200-DMA` triggers, and `ATR(14)` / `Rel Vol` backup. | Settled EOD close lags active intraday moves (live `spot_px` still anchors distances); requires `TAURIC_API_KEY`. |
| **4** | `optioncharts_flow` — OptionCharts `/options` & `/open-interest` | `$0` Free | **B** | EOD (0–1d; `>5d` flagged stale) | Daily options contract volume, Put/Call volume & OI ratios, total OI vs. 30d avg ratio, `30d IV`, and `IV Rank`. | **Unsigned flow**; thin names (`<1,000` contracts) distort P/C ratio (now flagged); `IV Rank 0` can reflect 52W reset (now caveated). |
| **5** | `tauric_options` — Tauric `/options/breakdown` (`total`, `by=expiry`, `by=strike`) | Optional Key | **B+** | EOD (0d lag) | Call OI Wall, Put OI Wall, nearest-expiry Max Pain, and nearest-expiry volume share `%`. | **Unsigned OI only**; thinly covered micro-caps may return HTTP 404 `not_published` (`retryable=False`). |
| **6** | `sec_filings` — Finnhub `/stock/filings` + SEC EDGAR `submissions/CIK*.json` | `$0` / Free Key | **A** | Real-Time / T+0 | Authoritative Form 4 XML (non-derivative `post_common_shares`, `<aff10b5One>`, code `J`), `13D`/`13G` (`SCHEDULE_13D_X01`), and iXBRL-cleaned `8-K`/`6-K`/`10-Q`/`S-3`/`424B5`. | SEC EDGAR enforces strict `User-Agent` & 10 req/s cap (mitigated via `0.15s` pacing + Finnhub primary); `cik_unconfigured` skips cleanly without fabricating `0000000000`. |
| **7** | `finnhub_sentiment` — Finnhub `/recommendation` & `/insider-sentiment` | Free Key | **B−** | Monthly (`>60d` MSPR flagged stale) | Fallback Buy/Hold/Sell counts when Tauric analyst is off, plus monthly aggregate MSPR. | MSPR bundles gifts, redemptions, and 10b5-1 sales with open-market trades (caveated for `>= 1M` shares; Form 4 XML is authoritative). |
| **8** | `peer_comps` — Finviz Batch Screener (`v=152` stocks; separate `v=141`/`171` ETFs) | `$0` Free | **B+** | Session | Single-call anti-429 stock peer valuation/perf/SI table, `Peer Median` row, multiple spreads, and excess alpha vs. profile ETFs (`QQQ`, `SMH`, `SPY`, `XLU`, `XLF`). | Mixing stocks and ETFs in one Finviz screener query drops ETFs (enforced strictly separate); falls back to legacy views / paced `quote.ashx` on layout shifts. |
| **9** | `cross_monitor_csvs` — Local `data/*-history.csv` (`gpu`, `credit`, `fedwatch`, `positioning`) | `$0` Free | **A−** | Daily (`06:20–06:40 HKT` before `06:45 HKT` stocks run) | Date-coherent macro/sector transmission (`CRWV`/`ORCL` CDS, `10Y UST` & TIPS real yields, v4 `cta_weighted_score`/`pm_score`/`MOVE`, GPU spot rates) with `<=7d` TTL. | Stale CSVs (`>7d`) are automatically excluded from active vetoes and flagged `DEGRADED`. |
| **10** | `tauric_analyst` — Tauric `/analyst` | Optional Key | **A−** | Live | Full Buy/Hold/Sell counts, Mean/Median/Low–High target dispersion, Fwd/TTM EPS; reconciled against Finviz `Target Price` (`>=15%` gap flagged). | Snapshot only — lacks daily sell-side revision velocity unless tracked over time in `stocks-history.csv`. |
| **11** | `tauric_calendar` — Tauric `/calendar` | Optional Key | **A−** | Live | Authoritative next earnings date, consensus EPS bar, and revenue bar feeding binary-event `0–14d` hard sizing cap. | Some foreign/micro-cap issuers omit revenue consensus or report unscheduled dates (falls back to Finviz `Earnings`). |
| **12** | `tauric_digest` — Tauric `/digest` | Optional Key | **B+** | Daily (`>14d` flagged stale) | Curated institutional headline, polarity-tagged event bullets, and key watch items; polarity summary surfaced in `Headline Sentiment`. | Coverage varies by market cap (`EROC` may return `not_published`, non-retryable). |
| **13** | `tauric_thesis` — Tauric `/thesis` | Optional Key | **B+** | Rolling (`>30d` flagged stale) | Structured live thesis narrative, key drivers, key risks, upcoming catalysts, and open diligence questions. | Qualitative synthesis — must be cross-checked against primary SEC filings and price action. |
| **14** | `tauric_research` — Tauric `/research` | Optional Key | **B+** | Rolling (`>30d` flagged stale) | High-level research stance badge (`BULLISH` / `NEUTRAL` / `BEARISH`) surfaced on dashboard stock overview cards. | Point-in-time stance metadata without full valuation model sensitivities. |
| **15** | `news_feed` — Finnhub `/company-news` + Google News RSS *(Yahoo RSS removed)* | `$0` / Free Key | **B** | Near Real-Time (`36h` window) | Entity-disambiguated news, publisher-suffix + Jaccard dedup, `[PEER READ-THROUGH]` separation, and calibrated bull/bear headline sentiment. | Free RSS feeds miss paywalled sell-side morning notes (Bloomberg/WSJ/FT) and intraday tape rumors. |

---

## 3. Mode- & Sector-Aware Coverage Boundaries (`build_coverage_boundary`)

Every generated stock report ends with `### Coverage Boundary — What Free Public Data Cannot Observe`, rendered dynamically based on:
1. **Active Data Mode (`$0` Pure Free vs. `TAURIC_API_KEY` Active):**
   - **Realized Volatility & Overnight Gaps:** When `tauric_ohlcv` is active, reports disclose that EOD close-to-close `21D RV` and overnight gap share are computed while intraday tick-level microstructure remains invisible; in `$0` mode, reports explicitly warn that Finviz Parkinson range RV misses overnight earnings/macro gaps.
   - **Options Positioning:** When `tauric_options` is active, reports note unsigned OI Call/Put Walls and Max Pain are surfaced while signed customer buy-to-open vs. sell-to-open flow and true dealer gamma-flip strikes still require OPRA / CBOE Open-Close.
   - **Consensus Bar:** Reflects whether Tauric target dispersion and next-quarter EPS/revenue estimates are loaded vs. snapshot-only Finviz/Finnhub targets.
2. **Sector Theme (`profile["theme"]`):**
   - **`ai_neocloud` (`NBIS`):** Private hyperscaler GPU cluster delivery schedules, committed MW utilization, and private neocloud ABS/debt warehouse covenants are unobservable between quarterly `6-K`/`10-Q` filings.
   - **`ai_power_grid` (`BE`, `EROC`):** Utility interconnection queue approvals, turbine/fuel-cell factory backlog conversion, and behind-the-meter hyperscaler PPA pricing remain private until disclosed.
   - **`mortgage_fintech` (`RKT`):** Daily mortgage lock-volume run-rates, gain-on-sale (`GOS`) margin bps, warehouse line utilization, and MSR fair-value marks are unobservable between quarterly filings.
   - **`general` (watchlist additions):** Channel checks, intra-quarter bookings/churn, and private supply-chain lead times remain invisible until quarterly filings.

---

## 4. Ranked Paid Data Roadmap (Highest to Lowest Remaining PM ROI)

*(Former single-stock gap — clean split-adjusted 260D OHLCV bars for true C2C RV/overnight gap share/exact DMAs, unsigned OI Walls/Max Pain, and structured target dispersion/earnings bars — is now **delivered in `v3`** via optional `TAURIC_API_KEY`.)*

### Rank 1 (Highest Remaining ROI): Real-Time Stock-Loan / Short-Borrow Utilization & CTB
- **Problem solved:** Replaces 10–14d lagged exchange Short Interest on battleground names (`EROC` ~56% SI, `NBIS` ~24% SI, `RKT` ~17% SI) with **T+1 Shares-on-Loan, Utilization %, Cost-to-Borrow (`CTB`) fee rates, and recall/squeeze alerts**.
- **Tiered options:**
  - **`$0` IBKR Shortcut (Do This First):** Pull **IBKR SLB shortable-shares & indicative fee-rate files** via IBKR FTP / TWS API at zero incremental subscription cost.
  - **Best Small-Fund Tier (`~$80–$150/mo`):** **ORTEX** (daily T+1 borrow utilization, CTB, days-to-cover, squeeze alerts).
  - **Institutional Seat (`$25k–$60k+/yr`):** **S3 Partners** or **Hazeltree**.

### Rank 2: Signed Customer-Origin Options Flow & Strike-Level Dealer Gamma (`GEX`)
- **Problem solved:** Upgrades unsigned OptionCharts + Tauric OI Walls to **signed customer buy-to-open vs. sell-to-open sweeps, skew term structure, and exact dealer gamma-flip strikes** around binary earnings and OpEx.
- **Tiered options:**
  - **Best Small-Fund Tier (`~$100–$300/mo`):** **Unusual Whales / MenthorQ / SpotGamma** single-stock flow & dealer positioning feeds.
  - **Raw Institutional Build (`$1,500–$5,000+/mo`):** **CBOE Open-Close Volume Summary** + **OPRA / LiveVol** intraday Greeks.

### Rank 3: Daily Consensus Estimate Revision Velocity & Segment KPIs
- **Problem solved:** Replaces point-in-time consensus snapshots with **daily NTM EPS/EBITDA revision trajectories, high-low estimate momentum, and segment-level KPI consensus** (e.g., Nebius ARR / MW ramp, Bloom MW deliveries, Rocket GOS bps & lock volume).
- **Tiered options:**
  - **Institutional Standard (`$12k–$30k+/yr`):** **Visible Alpha** (segment KPI consensus) or **FactSet / Bloomberg** (daily estimate revision curves).

### Skip List (Zero Incremental ROI Over `v3`)
- **Paid SEC Form 4 / 13D/13G alert services, retail Finviz Elite scraping bundles, or generic AI news-summary newsletters:** Redundant — `v3` already parses raw SEC Form 4 XML (with 10b5-1 & non-derivative post-share checks), `SCHEDULE_13D_X01`, iXBRL `8-K`s, Finviz batch peers/benchmarks, cross-monitor macro/credit CSVs, and optional Tauric AI briefs directly.

---

## 5. Mandatory Audit Invariants & Test Traceability

| ID | Invariant | Enforcing Unit Test (`tests/test_monitor_stock_institutional.py`) |
| :--- | :--- | :--- |
| **INV-AUD-1** | **Mode-Aware Coverage Boundary:** `build_coverage_boundary` explicitly reflects active `TAURIC_API_KEY` feeds (`C2C 21D RV` & unsigned `Tauric OI Walls`) when enabled vs. Parkinson gap-blindness & OptionCharts-only limits in `$0` mode, while always retaining the mandatory `### Coverage Boundary — What Free Public Data Cannot Observe` heading. | `test_wave4_coverage_boundary_modes_and_sectors` |
| **INV-AUD-2** | **Sector-Specific Blind-Spot Disclosure:** `ai_neocloud` (`NBIS`), `ai_power_grid` (`BE`/`EROC`), and `mortgage_fintech` (`RKT`) emit tailored sector-specific blind-spot bullets (MW/covenants, interconnection/PPAs, lock-volume/GOS/MSR) rather than generic boilerplate. | `test_wave4_coverage_boundary_modes_and_sectors` |
