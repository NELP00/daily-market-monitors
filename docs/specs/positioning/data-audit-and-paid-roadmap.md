# Positioning Monitor — PM Data Audit & Paid Data Roadmap

**Scope:** source grades, free-vs-paid coverage limits, and paid-data ROI for [`monitor_positioning.py`](../../../scripts/monitors/monitor_positioning.py). System design, CSV schema and feed provenance: [`architecture-provenance.md`](./architecture-provenance.md).

## 1. Verdict

Coverage estimates below are qualitative desk judgments versus prime-brokerage/QIS stacks, not backtested hit rates.

| Decision | Cadence | Free | + `TAURIC_API_KEY` | Why |
| :--- | :--- | :-: | :-: | :--- |
| **Gross / Net beta sizing** | Daily (06:20 HKT) to multi-week | ~80–85% | ~85–90% | Date-aligned 6-point CBOE curve, COR1M/DSPX pinch, VXTLT, exact C2C Vol-Control roll-off, live-VIX guard, RP corr, CTA cliffs, macro/credit vetoes. |
| **Index tail-hedge expression** | Multi-day to multi-week | ~80% | ~85% | C2C VRP + SKEW + VVIX + COR1M choose spreads vs VIX calls vs outright puts. |
| **Single-stock squeeze / pod-unwind defense** | T+1 / intraday | ~35–40% | ~40% | Short interest is 10–18d stale; ETF proxies see post-trade price only. |
| **1–3 day execution & signed 0DTE GEX** | Intraday / daily | ~35% | ~50% | Tauric gives OI walls, max pain and an unsigned gamma proxy; signed flip strikes need paid OPRA data. |

## 2. Source Audit

| # | Source | Mode | Grade | Latency | Gives | Breaks |
| :-: | :--- | :-: | :-: | :--- | :--- | :--- |
| 1 | **CBOE index CSVs** (19 series: VIX1D–1Y, VVIX, SKEW, COR1M–1Y, DSPX, VIXEQ, VXN, RVX, VXTLT, GVZ, OVX) | Free | A | EOD, date-aligned | Vol curve, correlation term structure, constituent, duration and commodity vol | EOD only (mitigated by live-VIX guard) |
| 2 | **CBOE daily options stats** | Free | B+ | EOD, 5D | Equity vs SPX P/C, VIX OI | Unsigned volume |
| 3 | **Finviz ETF screener** (17 core + 12 internals ETFs, chunked; `quote.ashx` and Tauric fallbacks) | Free | B | Live / delayed | DMA triggers, cliffs, factor/sector tape | DOM-change risk; Parkinson RV misses gaps (understated Dec 2026 SPY 21D RV by 6.6 pts) |
| 4 | **CFTC TFF** (`gpe5-46if`, 6 contracts) | Free | C+ | 3–5 business days; `> 14d` excluded | Lev/AM/Dealer nets, 52W pct, Z, carry/short-vol squeezes | Lag; basis/arb contamination (ZN, ES) |
| 5 | **Cross-monitor CSVs** (`fedwatch`, `ai-credit`) | Free | A− | Daily; `> 7d` excluded | Real 10Y, ORCL/CRWV CDS for Signal 9 | Depends on upstream DAG waves |
| 6 | **Mechanical flow calendar** | Free | B+ | Deterministic | VIXpiration, OpEx, rebalance, buyback blackout, thin tape | Heuristic; no live 10b5-1 or MOC data |
| 7 | **Tauric OHLCV** (9 tickers, 260D adjusted) | Key | A | Settled EOD | C2C RV, gap share, exact roll-off, TSMOM, RP corr, Finviz backup | Lags intraday ticks |
| 8 | **Tauric SPY/QQQ options** | Key | B+ | EOD | Walls, max pain, near-expiry share, unsigned OI-GEX, 25Δ skew | Unsigned OI only |
| 9 | **Tauric MOVE, OAS ladder, live VIX** | Key | A | Daily / live | Bond vol, CCC−BB decompression, live-VIX guard | Degrades to VXTLT / VIX1Y without key |

## 3. Coverage Boundaries

The authoritative list is `COVERAGE_BOUNDARY` in [`monitor_positioning.py`](../../../scripts/monitors/monitor_positioning.py), rendered in every report's `Coverage Boundary` section. Current 8 items:

1. **Prime-brokerage Gross/Net & pod crowding** — invisible.
2. **Signed 0DTE/1DTE dealer gamma, 25Δ skew direction & constituent skew breadth** — unsigned proxies only.
3. **Multi-speed bank QIS CTA notional** — approximated by DMA + 4-horizon TSMOM.
4. **OTC dispersion, variance swaps & autocallable barriers** — listed-index proxies only.
5. **Constituent `-3σ` tail breadth & NYSE 80% down-volume sweeps** — sector/ETF-proxied.
6. **Buyback execution, dark-pool prints & MOC imbalances** — calendar-only.
7. **Real-time borrow utilization & CTB** — lagged.
8. **CFTC COT lag & basis contamination** — slow crowding anchor only.

## 4. Paid Roadmap (highest remaining ROI first)

1. **Daily stock-loan / borrow feed** — T+1 shares-on-loan, utilization and CTB for high-beta names (`NBIS`, `BE`, `EROC`, `RKT`, cyber). Start with the free IBKR SLB FTP / TWS data; then ORTEX (~\$80–150/mo); institutional: S3 Partners or Hazeltree (\$25k–60k+/yr).
2. **Signed customer-origin dealer gamma (GEX, vanna, charm)** — SpotGamma Alpha, MenthorQ or Tier1Alpha (~\$100–300/mo); raw build via CBOE Open-Close + OPRA/Hanweck (\$1.5k–5k+/mo).
3. **Prime-brokerage Gross/Net & VIP crowding** (AUM-gated) — earliest warning before `MTUM`/`SMH` break.

**Skip:** paid COT visualizers, VIX term-structure newsletters, standalone EOD OHLCV vendors (when Tauric is configured), retail fear/greed indices — all redundant with current primary feeds.
