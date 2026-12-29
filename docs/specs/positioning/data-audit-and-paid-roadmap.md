# Positioning Monitor (`v4`) — Hedge Fund PM Data Audit & Paid Data ROI Roadmap

**Document Version:** `4.0`  
**Effective Date:** `2026-12-28`  
**Status:** Source-by-source institutional data audit, free-vs-paid Coverage Boundary, and paid-data ROI roadmap for [`scripts/monitors/monitor_positioning.py`](../../../scripts/monitors/monitor_positioning.py) ([`.github/workflows/positioning-daily-monitor.yml`](../../../.github/workflows/positioning-daily-monitor.yml))  
**Companion System Spec:** [`docs/specs/positioning/architecture-provenance.md`](./architecture-provenance.md) *(architecture, 50-col CSV schema, 11-feed provenance state machine, FMEA, worked numerical trace, and validation disclosure)*

---

## 1. Executive PM Verdict: Is the `v4` Stack Sufficient?

**Short answer:** **Yes (`~85–90%` with optional `TAURIC_API_KEY`; `~80–85%` in pure `$0` zero-key mode) for daily / multi-week portfolio Gross & Net beta sizing and vol-surface hedge selection; No (`~35–45%`) for single-stock short-squeeze defense and signed intraday 0DTE dealer gamma execution.**

> **MRM / Peer-Review Scope Note:** Percentages below are qualitative buy-side desk coverage estimates against institutional prime-brokerage/QIS stacks (not empirical backtest hit rates). All free-vs-paid boundaries are mirrored verbatim in Section 7 (`COVERAGE_BOUNDARY`) of every generated report and enforced by `scripts/ops/verify_gates.py`.

| Decision Type | Cadence | Free `$0` Mode | With `TAURIC_API_KEY` | PM Assessment |
| :--- | :--- | :---: | :---: | :--- |
| **Portfolio Gross / Net Beta Sizing** | Daily (`06:35 HKT`) to Multi-Week | **~80–85%** | **~85–90%** | 6-point date-aligned CBOE vol curve (`VIX1D–1Y`), `COR1M–1Y`/`DSPX`/`VIXEQ` pinch, free `VXTLT` rates vol, exact 21D C2C Vol-Control roll-off calendar (`split_dividend_adjusted`), live-VIX staleness guard, Risk-Parity `SPY–TLT` corr, CTA cliffs + fresh breaches, and macro/credit vetoes catch virtually every major regime trap. |
| **Index Tail-Hedge Expression** | Multi-Day to Multi-Week | **~80%** | **~85%** | True C2C `VRP` (`VIX − 21D C2C RV`) + `SKEW` + `VVIX` + `COR1M` cleanly separates ATM/25Δ put spreads (rich `SKEW`) from `VIX` call spreads (depressed `VVIX`) vs. outright puts. |
| **Single-Stock Squeeze & Pod-Unwind Defense** *(`NBIS`, `BE`, `RKT`)* | T+1 / Intraday | **~35–40%** | **~40%** | Public exchange Short Interest is 10–18 days stale, and ETF proxies (`MTUM`, `SMH`, `SPHB−SPLV`) still observe *post-trade price consequences* rather than pre-unwind PB gross leverage. |
| **1–3 Day Index Execution & Signed 0DTE GEX** | Intraday / Daily | **~35%** | **~50%** | Tauric options breakdowns supply `SPY`/`QQQ` Call/Put OI Walls, Max Pain, 0DTE/nearest-expiry volume share, and an **unsigned OI-convention Gamma proxy**, but true signed dealer Gamma Flip strikes still require paid OPRA / CBOE Open-Close customer-origin feeds. |

---

## 2. Source-by-Source Audit of All Feeds in `monitor_positioning.py` (`v4`)

| # | Data Source & Endpoint | Mode | Grade | Latency | What It Gives a PM | Where It Breaks / Failure Mode |
| :-: | :--- | :---: | :---: | :--- | :--- | :--- |
| **1** | **CBOE Official Index CSVs (19 series):** `VIX1D/9D/30D/3M/6M/1Y`, `VVIX`, `SKEW`, `COR1M/3M/6M/1Y`, `DSPX`, `VIXEQ`, `VXN`, `RVX`, `VXTLT`, `GVZ`, `OVX` | `$0` Free | **A** | EOD (0d lag; strictly date-aligned) | Direct exchange truth: 6-point vol curve, full correlation term structure (`COR1Y − COR1M`), constituent vol (`VIXEQ`), free 20Y Treasury duration vol (`VXTLT`), and commodity vol (`GVZ`/`OVX`). | EOD snapshots only — can lag intraday vol spikes (mitigated by Tauric live-VIX asymmetric guard). |
| **2** | **CBOE Daily Options Market Stats JSON** (`cdn.cboe.com/data/us/options/market_statistics/daily/{YYYY-MM-DD}_daily_options`) | `$0` Free | **B+** | EOD (5D window) | Official volume & OI Put/Call split separating retail single-stock call froth (`Equity P/C < 0.48`) from institutional hedging (`SPX P/C >= 1.10`, `VIX` Call/Put OI). | **Unsigned volume** — cannot distinguish customer buy-to-open from institutional overwriting. |
| **3** | **Finviz ETF Batch Screener** (`screener.ashx?v=171` & `v=141`, 17 ETFs; auto-fallback to `quote.ashx` & Tauric OHLCV) | `$0` Free | **B** | Live / Delayed | Live `20/50/200-DMA` CTA triggers, directional sell & fresh-breach reclaim cliffs, and 12-ETF factor/style/carry tape. | HTML-scraped DOM-change risk; Parkinson high-low range RV misses overnight gaps (understated Dec 2026 SPY 21D RV by 6.6 vol pts — solved when Tauric OHLCV is active). |
| **4** | **CFTC TFF Financial Futures API** (`publicreporting.cftc.gov/resource/gpe5-46if.json`, `$limit=1000`, 6 contracts) | `$0` Free | **C+** | **3–5 business days** (`>14d` auto-excluded) | Official regulator split of Leveraged Funds, Asset Managers, and Dealers with 52W percentiles, Z-scores, 4W `% OI` velocity, `VIX` short-vol squeeze, and `JPY` carry-squeeze alerts. | Structural lag; `ZN`/`ES` shorts reflect cash-futures basis/arb rather than directional bearishness. |
| **5** | **Local Cross-Monitor CSVs** (`fedwatch-history.csv`, `ai-credit-history.csv`) | `$0` Free | **A−** | Daily (`>7d` auto-excluded + provenance logged) | Transmits 10Y TIPS real-rate shocks (`>= 2.50%`) and AI credit stress (`ORCL >= 250 bp`, `CRWV >= 800 bp`) into Signal 9 vetoes. | Depends on upstream `fedwatch` and `ai-credit` workflows running first. |
| **6** | **Deterministic Mechanical Flow Calendar** (`compute_mechanical_calendar`) | `$0` Free | **B+** | Real-time deterministic | Flags `VIXpiration`, Monthly OpEx / Quad Witching, Month/Quarter-End rebalance, buyback blackout, and thin-volume air-pocket risk (`SPY RelVol < 0.65x`). | Calendar heuristic, not live corporate 10b5-1 VWAP prints or 15:50 ET MOC auction imbalances. |
| **7** | **Tauric Daily OHLCV Bars** (`/v1/securities/{SPY,QQQ,IWM,TLT,DBMF,SMH,MTUM}/history?interval=1d&limit=260`) | Optional Key | **A** | Settled EOD (260d bars; verified `price_basis: "split_dividend_adjusted"`) | **Solves former Rank 3 gap:** True close-to-close `5D/10D/21D/63D` RV, overnight gap share, **exact 21D Vol-Control shock-day roll-off calendar** (eliminating false mechanical buying), 4-horizon vol-scaled `TSMOM`, Risk-Parity `SPY–TLT` corr, and Finviz backup. | Settled EOD bars lag intraday Finviz ticks during active US sessions. |
| **8** | **Tauric `SPY`/`QQQ` Options Breakdown & Near-Expiry Chain** (`/options/breakdown`, `/options?expiry=nearest`) | Optional Key | **B+** | EOD (0d lag) | Tactical Call Wall, Put Wall, nearest-expiry Max Pain, `0DTE`/`1DTE` volume share `%`, and unsigned OI-convention near-expiry Gamma proxy. | **Unsigned OI only** (assumes dealers long calls / short puts); cannot replace signed OPRA customer-origin GEX. |
| **9** | **Tauric `MOVE`, Corporate OAS Ladder & Live `VIX`** | Optional Key | **A** | Daily / Live | ICE BofA `MOVE` 60D history, full `AAA–CCC` OAS ladder (`CCC − BB` tail decompression), and **asymmetric live-VIX session-divergence guard**. | Requires `TAURIC_API_KEY`; degrades cleanly to free `VXTLT` and `VIX1Y` when unset. |

---

## 3. Seven Hard Free-vs-Paid Coverage Boundaries

1. **Prime-Brokerage HF Gross/Net Leverage & Pod Crowding (Invisible):** GS Prime, MS PB, and JPM Prime daily L/S Gross & Net leverage percentiles, single-name VIP crowding scores, and multi-manager factor de-grossing alerts remain strictly private client feeds.
2. **Signed Strike-Level 0DTE/1DTE Dealer Gamma (`GEX`), Vanna & Charm (Unsigned Proxy Only):** Even with Tauric OI walls and unsigned OI-GEX, true dealer gamma-flip strikes require paid OPRA / CBOE Open-Close signed customer-origin trade direction.
3. **Multi-Speed Bank QIS CTA Dollar-Notional Models (Approximated):** `20/50/200-DMA` + 4-horizon vol-scaled `TSMOM` captures core US inflection levels, whereas bank QIS desks model 10+ speeds and cross-asset risk budgets across 60+ global futures in `$B` notional.
4. **OTC Dispersion, Variance Swaps & Autocallable Knock-In Barriers (Partially Proxied):** `COR1M`–`COR1Y` + `DSPX` + `VIXEQ` expose listed S&P dispersion tension, not OTC basket dispersion books or structured-note knock-in Vega barriers.
5. **Corporate Buyback Desk Prints, Dark-Pool Blocks & MOC Imbalances (Calendar-Only):** No live visibility into 10b5-1 VWAP execution, dark-pool block direction, or NYSE/Nasdaq 15:50 ET MOC imbalances.
6. **Real-Time Short Borrow Utilization & Cost-to-Borrow (`CTB`) (Lagged):** Public Short Interest updates bi-monthly with ~10–14d lag — blind to intraday borrow-fee surges and recall squeezes.
7. **CFTC COT Lag & Basis Contamination (3–5d Lag):** Slow 52W crowding anchor only; auto-excluded if `> 14d` stale.

---

## 4. Ranked Paid Data Roadmap (Highest to Lowest Remaining PM ROI)

*(Former Rank 3 — clean multi-asset OHLCV bars for true C2C RV, exact 21D shock-day roll-off calendars, multi-speed TSMOM, and Risk-Parity `SPY–TLT` correlation — is now **delivered in `v4`** via optional `TAURIC_API_KEY`!)*

### Rank 1 (Highest Remaining ROI): Daily Stock-Loan / Short-Borrow & Utilization Feed
- **Problem solved:** Replaces 2-week-stale exchange Short Interest with **T+1 Shares-on-Loan, Utilization %, and Cost-to-Borrow (`CTB`)** on high-beta watchlist and short candidates (`NBIS`, `BE`, `EROC`, `RKT`, Cyber).
- **Tiered options:**
  - **`$0` IBKR Shortcut (Do This First):** IBKR account holders can pull **SLB fee-rate & shortable-shares** via IBKR FTP / TWS API at zero incremental cost.
  - **Best Small-Fund Tier (`~$80–$150/mo`):** **ORTEX**.
  - **Institutional Seat (`$25k–$60k+/yr`):** **S3 Partners** or **Hazeltree**.

### Rank 2: Signed Customer-Origin Dealer Gamma (`GEX`, Vanna & Charm)
- **Problem solved:** Upgrades `v4`'s unsigned OI walls & OI-GEX proxy to **true signed customer-origin Gamma Flip strikes** and intraday 0DTE dealer flow.
- **Tiered options:**
  - **Best Small-Fund Tier (`~$100–$300/mo`):** **SpotGamma Alpha**, **MenthorQ**, or **Tier1Alpha**.
  - **Raw Institutional Build (`$1,500–$5,000+/mo`):** **CBOE Open-Close Volume Summary** + **OPRA / Hanweck** Greeks.

### Rank 3 (AUM-Gated): Prime-Brokerage Gross/Net Leverage & VIP Crowding
- **Problem solved:** GS Prime / MS PB / JPM Prime daily L/S Gross & Net leverage percentiles and multi-manager de-grossing alerts — earliest warning before `MTUM` / `SMH` break.

### Skip List (Zero Incremental ROI Over `v4`)
- **Paid COT visualizers, VIX term-structure newsletters, standalone EOD OHLCV vendors (when `TAURIC_API_KEY` is configured), or retail Fear-and-Greed subscriptions:** Redundant — `v4` already ingests primary CBOE (19 series + options stats), CFTC TFF, local Treasury/CDS cross-links, and Tauric OHLCV/Options/MOVE/OAS directly.
