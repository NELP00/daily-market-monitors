# Positioning Monitor (`v3`) — Hedge Fund PM Data Audit & Paid Data ROI Roadmap

Reference review of the free public data sources powering [`scripts/monitor_positioning.py`](../scripts/monitor_positioning.py) ([`.github/workflows/positioning-daily-monitor.yml`](../.github/workflows/positioning-daily-monitor.yml)), assessing where `$0` public telemetry is sufficient for institutional portfolio sizing, where structural blind spots remain, and which paid feeds deliver the highest Sharpe / drawdown-avoidance per dollar.

---

## 1. Executive PM Verdict: Are Free Public Data Enough?

**Short answer:** **Yes (`~80–85%` sufficient) for daily / multi-week portfolio Gross & Net beta sizing; No (`~35–40%` sufficient) for single-stock short-squeeze defense and 1–3 day index gamma execution.**

| Decision Type | Cadence | Free `v3` Sufficiency | PM Assessment |
| :--- | :--- | :---: | :--- |
| **Portfolio Gross / Net Beta Sizing** *(e.g. 120% gross / +50% net vs. 75% gross / +10% net)* | Daily (`06:35 HKT`) to Multi-Week | **~80–85% (Sufficient)** | Combining the 5-point CBOE vol curve, `COR1M`/`DSPX` dispersion pinch, `SKEW`/`VVIX`, `1W vs. 1M RV` Vol-Control flow, `50D/200D` CTA cliffs, factor rotation, and real-rate / AI-CDS vetoes catches almost every major regime trap. |
| **Index Tail-Hedge Timing** *(when to fund `SPX`/`QQQ` put spreads vs. monetize)* | Multi-Day to Multi-Week | **~75–80% (Sufficient)** | `VIX/VIX3M` contango + single-digit `COR1M` + `SKEW > 150` reliably flags cheap index convexity before correlation snapbacks. |
| **Single-Stock Squeeze & Pod-Unwind Defense** *(`NBIS`, `BE`, `RKT`, high-SI names)* | T+1 / Intraday | **~35–40% (Insufficient)** | Public exchange Short Interest is 10–18 days stale, and ETF proxies (`MTUM`, `SMH`, `SPHB−SPLV`) only show *post-trade price damage* after pods have already started de-grossing. |
| **1–3 Day Index Execution & 0DTE Pin Trading** *(`SPX`/`QQQ` strike selection)* | Intraday / Daily | **~35% (Insufficient)** | >50% of `SPX` volume is 0DTE/1DTE. Unsigned EOD CBOE Put/Call ratios cannot locate exact dealer **Gamma Flip (`GEX`)** strikes because customer buy-to-open vs. sell-to-open direction is missing. |

---

## 2. Source-by-Source Audit of the 6 Free Feeds in `monitor_positioning.py`

| # | Data Source & Endpoint | Grade | Latency | What It Gives a PM | Where It Breaks / Failure Mode |
| :-: | :--- | :---: | :--- | :--- | :--- |
| **1** | **CBOE Official Index CSVs** (`cdn.cboe.com/.../{VIX1D,VIX9D,VIX,VIX3M,VIX6M,VVIX,SKEW,COR1M,COR3M,DSPX,VXN,RVX}_History.csv`) | **A** | EOD (0d lag) | Direct exchange truth. Exposes vol carry, tail-put pricing (`SKEW`), tech vol premium (`VXN − VIX`), and **dispersion-pod correlation pinches** (`COR1M < 14%` while `DSPX − VIX > +15`). | Index-level EOD snapshots only — does not expose strike-by-strike dealer gamma walls or intraday 0DTE flow. |
| **2** | **CBOE Daily Options Market Stats JSON** (`cdn.cboe.com/data/us/options/market_statistics/daily/{YYYY-MM-DD}_daily_options`) | **B+** | EOD (0d lag, 5D window) | Official volume & Open-Interest Put/Call split separating retail single-stock call froth (`Equity P/C < 0.48`) from institutional index hedging (`SPX` OI P/C & `VIX` Call/Put OI). | **Unsigned volume** — cannot distinguish a customer buying calls to open (dealers short gamma) from an institution overwriting calls (dealers long gamma). |
| **3** | **Finviz ETF Batch Screener** (`screener.ashx?v=171` & `v=141` across 5 CTA + 12 factor/style/carry ETFs) | **B** | EOD / Delayed | Fast `20/50/200-DMA` CTA dollar triggers, `1W vs. 1M` realized-vol flow direction, and factor/carry tape (`RSP`, `MTUM`, `SMH`, `SPHB/SPLV`, `IWF/IWD`, `HYG/IEF`, `UUP`, `FXY`, `GLD`). | HTML-scraped (DOM-change risk); Parkinson high-low range RV approximates true close-to-close RV and hides exact shock-day roll-off dates; observes *price consequences* after pod unwinds. |
| **4** | **CFTC TFF Financial Futures API** (`publicreporting.cftc.gov/resource/gpe5-46if.json` — `ES`, `NQ`, `RTY`, `ZN`, `VIX`, `JPY`) | **C+** | **3–5 business days** (Tue close → Fri PM) | Official regulator split of Leveraged Funds, Asset Managers, and Dealers. Catches 52W extremes in `VIX` futures (`1170E1` short-vol squeeze fuel) and `JPY` (`097741` carry funding). | Too lagged for short-term timing; `ZN` and `ES` Leveraged-Fund shorts heavily reflect Treasury cash-futures basis and equity swap/ETF arb rather than directional bearishness. |
| **5** | **Local Cross-Monitor CSVs** ([`data/fedwatch-history.csv`](../data/fedwatch-history.csv), [`data/ai-credit-history.csv`](../data/ai-credit-history.csv)) | **A−** | Daily (`06:25–06:30 HKT`) | Transmits 10Y TIPS real-rate shocks (`>2.50%`) and AI credit stress (`ORCL`/`CRWV` vs. `Ford` 5Y CDS) straight into equity Gross/Net vetoes. | Daily snapshot; depends on upstream `fedwatch` and `ai-credit` workflows running first (staggered 5–10 min earlier). |
| **6** | **Deterministic Mechanical Flow Calendar** (`compute_mechanical_calendar`) | **B** | Real-time deterministic | Flags Monthly OpEx, Quad Witching, Month/Quarter-End pension rebalance windows, corporate buyback blackouts, and thin-volume air-pocket risk (`SPY RelVol < 0.65x`). | Buyback blackout is a calendar heuristic (~2W pre-quarter-end to ~3W post), not actual corporate 10b5-1 VWAP desk execution or 15:50 ET MOC imbalance size. |

---

## 3. Seven Hard Free-vs-Paid Coverage Boundaries

1. **Prime-Brokerage HF Gross/Net Leverage & Pod Crowding (Invisible):** GS Prime, MS PB, and JPM Prime daily L/S Gross & Net leverage percentiles, single-name VIP crowding scores, and multi-manager factor de-grossing alerts are strictly private client feeds.
2. **Signed Strike-Level 0DTE/1DTE Dealer Gamma (`GEX`), Vanna & Charm (Invisible):** Requires paid OPRA / CBOE Open-Close signed customer-origin trade data to separate customer buy-to-open from sell-to-open across strikes and expiries.
3. **Multi-Speed Bank QIS CTA Dollar-Notional Models (Approximated):** `20/50/200-DMA` captures core US cliffs, whereas bank QIS desks (GS, Nomura, DB, UBS) model 10+ lookback speeds and vol-targeted caps across 60+ global futures in `$B` notional.
4. **OTC Dispersion, Variance Swaps & Autocallable Knock-In Barriers (Partially Proxied):** `COR1M` + `DSPX` capture listed S&P dispersion crowding, not bespoke OTC dispersion books or structured-note knock-in Vega barriers.
5. **Corporate Buyback Desk Prints, Dark-Pool Blocks & MOC Imbalances (Calendar-Only):** No live visibility into 10b5-1 execution volume, institutional dark-pool block direction, or NYSE/Nasdaq closing auction imbalances.
6. **Real-Time Short Borrow Utilization & Cost-to-Borrow (`CTB`) (Lagged):** Public Short Interest updates twice a month with a ~10–14d settlement lag — blind to intraday borrow-fee spikes and prime-broker recall squeezes.
7. **CFTC COT Lag & Basis Contamination (3–5d Lag):** Useful only as a slow 52W crowding anchor, never a next-day trade trigger.

---

## 4. Ranked Paid Data Roadmap (Highest to Lowest PM ROI)

Ranked strictly by **incremental Sharpe and drawdown avoidance per dollar** for a concentrated thematic book (`NBIS`, `BE`, `EROC`, `RKT`, Cyber) paired with index hedges:

### Rank 1 (Highest ROI): Daily Stock-Loan / Short-Borrow & Utilization Feed
- **Problem solved:** Replaces 2-week-stale exchange Short Interest with **T+1 Shares-on-Loan, Utilization %, and Cost-to-Borrow (`CTB`)** on high-beta watchlist and short candidates. Surging `CTB` + `>85%` utilization warns of an imminent recall squeeze *days before* price gaps; falling shares-on-loan confirms a cover rally is exhausted.
- **Tiered options:**
  - **`$0` IBKR Shortcut (Do This First):** Interactive Brokers account holders have access to IBKR's **SLB (Stock Loan Borrow) fee-rate & shortable-shares feed** via IBKR FTP / TWS API at zero incremental subscription cost.
  - **Best Prosumer / Small-Fund Tier (`~$80–$150/mo`):** **ORTEX** (daily T+1 global stock-loan estimates & utilization).
  - **Institutional Seat (`$25k–$60k+/yr`):** **S3 Partners** or **Hazeltree**.

### Rank 2: Signed Customer-Origin Options Positioning / Dealer Gamma (`GEX`, Vanna & Charm)
- **Problem solved:** Uses signed OPRA / CBOE Open-Close customer-origin data to pinpoint the exact **`SPX` / `QQQ` Gamma Flip (Volatility Trigger) strike**, Put Wall, Call Wall, and OpEx vanna/charm flows. Above the Gamma Flip, dealer hedging dampens realized vol (buy dips); below it, dealer hedging *accelerates* air-pockets (sell into drops).
- **Tiered options:**
  - **Best Prosumer / Small-Fund Tier (`~$100–$300/mo`):** **SpotGamma Alpha**, **MenthorQ**, or **Tier1Alpha** (delivers ~90% of the actionable daily strike map).
  - **Raw Institutional Build (`$1,500–$5,000+/mo`):** **CBOE Open-Close Volume Summary** + **OPRA / Hanweck** greeks.

### Rank 3: Clean Historical Multi-Asset OHLCV Bars (Upgrade Internal CTA & Vol-Control Math)
- **Problem solved:** Eliminates Finviz HTML scraping fragility and upgrades [`monitor_positioning.py`](../scripts/monitor_positioning.py) from 3 moving averages + Parkinson range vol to:
  1. **True close-to-close `5D / 10D / 21D / 63D` realized volatility** with an **exact shock-day roll-off calendar** (knowing the exact date a `2.5%` move drops out of the 21-day Vol-Control lookback window).
  2. **Multi-speed QIS-style CTA signals** (10D–252D EWMA crossovers + volatility-scaled notional caps across equities, rates, FX, and commodities).
- **Best Tier (`~$30–$100/mo`):** **Polygon.io**, **Tiingo**, or **Databento**.

### Rank 4 (AUM-Gated, Not Credit-Card Purchasable): Prime-Brokerage Gross/Net Leverage & VIP Crowding
- **Problem solved:** GS Prime Services / MS PB / JPM Prime daily L/S Gross & Net leverage percentiles and multi-manager pod de-grossing alerts — the single earliest warning of a factor unwind before `MTUM` and `SMH` break.
- **Access reality:** Bundled with institutional prime-brokerage financing/commissions rather than sold standalone. Until AUM justifies a PB seat, `COR1M`/`DSPX` + `MTUM`/`SMH` + `SPHB−SPLV` in `v3` is the strongest public proxy.

### Skip List (Zero Incremental ROI Over Your Free `v3` Stack)
- **Paid COT visualizers, VIX term-structure newsletters, or retail Fear-and-Greed subscriptions:** Redundant — your zero-cost pipeline already ingests the primary official CBOE, U.S. Treasury, NY Fed, Kalshi, FINRA TRACE, and CFTC feeds directly.

---

## 5. Practical Action Plan

1. **Keep the `$0` `v3` Positioning Monitor** as the daily `06:35 HKT` Gross/Net regime and tail-hedge backbone (`/brief/positioning` on **[daily-market-monitors.cloud.run](https://daily-market-monitors.cloud.run)**).
2. **Tap IBKR's `$0` SLB borrow/shortable feed** for `NBIS`, `BE`, `EROC`, `RKT`, and high-SI cyber names before paying any external vendor.
3. **First `$150–$300/mo` of paid budget:** Put toward **signed dealer gamma (`GEX`)** if you actively time `SPY`/`QQQ` option hedges, or **ORTEX T+1 stock-loan + clean EOD bars (Polygon/Tiingo/Databento)** if single-stock sizing and exact Vol-Control roll-off dates drive most of your P&L.
