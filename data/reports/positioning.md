## Systematic Flows & Positioning Daily Briefing — 2027-01-01 06:50 HKT

**Positioning Regime: `MECHANICAL FLUSH`**
> **Desk Stance:** Forced CTA / Vol-Control de-leveraging active. Wait for VIX/VIX3M to peak and drop back < 0.98 before adding high-beta size (`NBIS`, `BE`, `EROC`); monetize/roll existing hedges rather than chasing peak vol.
>
> **PM Book Directive: `DEFENSIVE / HEDGED — TRIM HIGH-BETA GROSS, TIGHT NET, OWN CHEAP INDEX PUTS`** (Scorecard **-6**, range -17..+12)
> **Optimal Hedge Expression:** Negative VRP (-2.9 pts: VIX below realized vol) — index gamma is underpriced; use ATM/25Δ `SPX`/`QQQ` put spreads (sell rich OTM wing as `SKEW` >= 145) + `VIX` call spreads
> **Hysteresis / Confirmation:** `CONFIRMED (3 sessions)`

### Executive Positioning Snapshot
| Pillar | Live Signal | Institutional Read |
| :--- | :--- | :--- |
| **Vol Term Structure** | VIX **16.82** (-0.53 5D) · VIX3M **19.12** · Ratio **0.880** · VIX9D **15.28** (0.88x) · VIX1D **14.69** · VIX6M **21.38** (3M/6M 0.894) · VIX1Y **22.77** | **Contango (Calm)** (1Y VIX: 40th pct) · Live VIX **17.69** (+0.87 vs EOD) |
| **Dispersion & Correlation** | COR1M **10.2%** (45th 1Y) · COR3M **12.4%** · COR1Y **18.5%** (+8.3 1Y−1M) · DSPX **37.6** (DSPX−VIX **+20.8**) · VIXEQ **41.1** · VXN **23.1** (**+6.2** vs VIX) | **EXTREME CORRELATION PINCH (`COR1M` 10.2%)** — dispersion pods pinning index VIX artificially low while single-stock dispersion (`DSPX` 37.6) stays high; vulnerable to violent correlation snapback; 1Y−1M corr slope +8.3 pts signals sharp mean-reversion tension |
| **Dealer / Tail Stress** | VVIX **88.2** (20th 1Y) · SKEW **149.1** (72nd 1Y) | Normal vol-of-vol · Elevated tail-put demand (use put spreads) |
| **CBOE Options Put/Call** | Total **0.98** (5D 0.80) · Equity **0.63** (5D 0.56) · SPX **1.27** (OI P/C **1.34**) · VIX P/C **0.41** (Call/Put OI **2.56x**) | Balanced options put/call flow |
| **Options OI Walls & Pin (`SPY`/`QQQ`)** | `SPY` CW **$750** (+3.7%) / PW **$670** (-7.4%) · MaxPain **$734** · NearExp **41.7%** · OI-GEX -$761M/1% ; `QQQ` CW **$700** (+5.7%) / PW **$600** (-9.4%) · MaxPain **$670** · NearExp **31.0%** · OI-GEX -$227M/1% | Unsigned OI-convention walls & near-expiry concentration (Tauric; not signed customer flow) |
| **Vol-Control (10% Target)** | Alloc **53%** (Fast 1M: 51%) · Flow **`NEUTRAL`** (SPY 1W C2C RV **10.8%** vs 1M **19.8%** (Parkinson 12.4% understated gaps) · VRP **-2.9** · 5D Proj **+0.6pp** (BE ±1.24%/d)) | T+1..T+5 roll-offs (13.1% RMS) align with 1W C2C RV (10.8%) -> +0.6pp 5D shift; major shock roll-off unlocks at T+7. |
| **CTA Equity Trend** | Composite Score **-48 / 100** (Eq-Wt) · Notional-Wt **-38 / 100** (50% SPY / 35% QQQ / 15% IWM) · TSMOM SPY -6 / QQQ -10 | **Short / De-risking** · **FRESH BREACH / RECLAIM:** `QQQ` below 50D (-0.98%) |
| **Risk-Parity & Cross-Asset Vol** | SPY–TLT Corr 21D/63D **-0.47 / -0.28** · RP Implied Lev **125%** (PortVol 8.0%) · VXTLT **13.3** (69th 1Y) · GVZ **27.2** · OVX **44.9** | Bonds hedging equities (`63D corr -0.28`) — constructive for risk-parity carry |
| **Factor & AI-Beta Tape** | SMH **-18.7%** vs 200D · MTUM **-8.9%** vs 200D · SPHB−SPLV 1W **-2.33%** (1M +0.9%) · IWF−IWD 1W **-1.70%** | **AI / Momentum factor drawdown beneath index** |
| **CFTC COT (Lev Funds)** | ES Net **-435,924** (17th 52W) · NQ **-9,491** · VIX **-9,665** (85th) · JPY **-40,599** (64th) | As of `2026-12-28` (Index hedge/arb vs Asset Mgr long) |
| **Cross-Asset Macro & Credit** | 10Y Real **3.01%** (UST 5.21%) · 5Y CDS: `ORCL` **364.4 bp** · `CRWV` **1153.3 bp** (vs Ford 173.0 bp) | **Macro real-rate & AI-credit veto active — cap high-beta gross (`NBIS`/`BE`/`EROC`)** |
| **Rates Vol (`MOVE`) & Credit OAS** | MOVE **88.64** (+1.8 1W, -5.7 1M) · OAS: `BBB` **121 bp** · `BB` **209 bp** · `B` **397 bp** · `CCC` **1,344 bp** · (`CCC−BB` **+1,135 bp**) | Moderate rates volatility (`MOVE 85–100`) · **HY TAIL DECOMPRESSION (`CCC ≥ 1,000 bp`)** — distressed lower-tier credit diverging beneath calm equity vol |

![VIX Term Structure & Dispersion Pinch Trend](https://raw.githubusercontent.com/NELP00/daily-market-monitors/main/data/positioning-trend.svg)

### PM Gross / Net Exposure Scorecard & Book Transmission
| Signal | Live Read | Score | Why It Matters for Sizing |
| :--- | :--- | :---: | :--- |
| **Vol Term Structure** | VIX/VIX3M 0.880 · VIX9D/VIX 0.88x · VIX1D 14.69 · Live VIX 17.69 -> est 0.925 | ⚪ **+0** | Steep contango funds carry; >1.0 or live VIX spike overrides stale EOD contango |
| **Dispersion / Correlation Pinch** | COR1M 10.2% · DSPX−VIX +20.8 pts · VXN−VIX +6.2 pts | 🔴 **-2** | U-shaped risk: <14% COR1M = dispersion pinch snapback; >=32% = macro correlation crisis |
| **Dealer Vol-of-Vol & Tail Skew** | VVIX 88.2 · SKEW 149.1 | ⚪ **+0** | High SKEW + low VIX = rich crash tails (use put spreads); VVIX >=125 = acute vol-of-vol stress |
| **Options Sentiment Split** | Equity P/C 0.63 (5D 0.56) vs SPX P/C 1.27 (5D 0.98) · VIX Call/Put OI 2.56x | 🟢 **+1** | 5D smoothed: Eq P/C <0.48 = call froth; SPX P/C >=1.10 = inst hedging; Eq >=0.80 = capitulation |
| **CTA Trend vs. Cliff Convexity** | Notional-Wt CTA -38 (Eq-Wt -48) · -1.5% tape Δ -26 · Fresh 50D/200D breach | 🔴 **-2** | Negative convexity at <1.5% sell cliffs or active 50D/200D breaches |
| **Vol-Control Marginal Flow** | `NEUTRAL` · Alloc 53% (5D proj +0.6pp · BE ±1.24%/d) | ⚪ **+0** | Exact 21D shock roll-offs (or 1W<<1M RV) govern true 5-day mechanical re-leveraging |
| **Factor, Breadth & Pod Tape** | SMH -18.7% 200D · MTUM -8.9% 200D · SPHB−SPLV 1W -2.33% / 1M +0.89% | 🔴 **-2** | Pod-shop momentum/AI unwind or 1M-confirmed high-beta liquidation beneath headline index |
| **CFTC Fast-Money & Carry COT** | ES 17th · RTY 73th · VIX 85th · JPY Net -40,599 _(ctx)_ | 🟢 **+1** | Crowded short VIX (≤20th), unhedged RTY (≥85th w/ IWM<200D or ≥90th), or JPY carry squeeze; washed-out ES ≤25th +1 |
| **Liquidity, Real-Rate & Credit Veto** | SPY RelVol 1.28x · 10Y Real 3.01% · ORCL/CRWV CDS 364/1153 bp · MOVE 88.6 · CCC OAS 1,344 bp | 🔴 **-2** | 2.5%+ real rates / MOVE >=105 (or VXTLT >=15.5 / RP stress) + wide AI CDS / CCC OAS cap gross; RelVol = execution timing |
| **Net Book Call** | **`DEFENSIVE / HEDGED — TRIM HIGH-BETA GROSS, TIGHT NET, OWN CHEAP INDEX PUTS`** | **-6** | ≥+5 press beta · +2..+4 add on dips · −2..+1 cap gross/own hedges · −9..−3 defensive/hedged · ≤−10 or forced unwind = max defensive/de-gross |

### 1. CTA Trend Signals, Flip Triggers & 1-Week Systematic Shock Matrix
| Ticker | Asset | Price (1W / 1M / YTD) | vs 20 / 50 / 200-DMA | Flip Triggers (20D / 50D / 200D) | 5D / 21D C2C RV (Gap%) | DMA / TSMOM Score |
| :--- | :--- | :--- | :--- | :--- | ---: | ---: |
| **`SPY`** | S&P 500 | **$723.41** (-1.50% / -2.12% / 6.08%) | 0.21% / -1.68% / -2.02% | $721.89 / $735.77 / $738.32 | 10.8% / 19.8% (40%) | **-27** / -6 |
| **`QQQ`** | Nasdaq-100 | **$662.52** (-2.18% / -1.12% / 7.85%) | 0.53% / -0.98% / -3.98% | $659.03 / $669.08 / $689.98 | 11.1% / 26.3% (51%) | **-36** / -10 |
| **`IWM`** | Russell 2000 | **$259.94** (-2.56% / -5.65% / 5.60%) | -2.39% / -4.30% / -7.39% | $266.30 / $271.62 / $280.68 | 13.8% / 18.1% (36%) | **-82** / -22 |
| **`TLT`** | 20Y Treasury | **$77.79** (-2.63% / -2.62% / -10.75%) | -3.28% / -3.72% / -6.30% | $80.43 / $80.80 / $83.02 | 13.0% / 10.1% (75%) | **-82** / -26 |
| **`DBMF`** | Managed Futures (CTA ETF) | **$30.73** (-1.77% / -2.26% / 12.02%) | -1.05% / -1.56% / 0.25% | $31.06 / $31.22 / $30.65 | 38.1% / 19.9% (95%) | **-14** / -6 |

**1-Week Combined Equity Systematic Flow Scenarios (`SPY` 50% / `QQQ` 35% / `IWM` 15% CTA + 10%-Target Vol-Control):**
| 1W Index Shock (σ) | Bullish Triggers | Eq-Wt (Δ) | Notional-Wt (Δ) | Vol-Ctrl 1W Δ | Implied Marginal Flow | Key 50D & 200D Flips |
| :--- | ---: | ---: | ---: | ---: | :--- | :--- |
| **+2.0% Rally** (+0.73σ) | 4 / 9 | **-14** (+34) | **-1** (+37) | **+0.9pp** | CTA Buying / Short-Covering Acceleration | SPY reclaims 50D, QQQ reclaims 50D |
| **Flat (0.0%)** | 2 / 9 | **-48** (+0) | **-38** (+0) | **+1.3pp** | Minimal Marginal CTA Turnover (Hold) | No major 50D/200D flips |
| **-1.5% Pullback** (-0.55σ) | 0 / 9 | **-71** (-23) | **-64** (-26) | **-1.2pp** | Broad CTA Selling / Cliff De-risking | No major 50D/200D flips |
| **-3.0% Air-Pocket** (-1.09σ) | 0 / 9 | **-89** (-41) | **-86** (-48) | **-6.2pp** | Broad CTA Selling / Cliff De-risking | No major 50D/200D flips |
| **-5.0% Tail Shock** (-1.82σ) | 0 / 9 | **-99** (-51) | **-99** (-61) | **-13.2pp** | Broad CTA Selling / Cliff De-risking | No major 50D/200D flips |

> **SPY 21D Vol-Control Shock-Day Roll-Off Calendar (As of `2026-12-31`, C2C RV 5D/10D/21D/63D = `10.8% / 20.1% / 19.8% / 22.1%`):**
> - **Dropping out T+1..T+5 (RMS `13.1%`):** `T+1` 2026-12-02 (-0.03%), `T+2` 2026-12-03 (+0.04%), `T+3` 2026-12-04 (-1.50%), `T+4` 2026-12-07 (-0.95%), `T+5` 2026-12-08 (+0.45%)
> - **5D Allocation Path Sensitivity:** @ current 5D RV (`+0.6pp`) · @ calm ±0.5%/d (`+1.3pp`) · @ active ±1.0%/d (`-0.9pp`)
> - **Trapped Shocks Still Inside 21D Window (`|r| >= 1.5%`, unlocking later):** `T+7` 2026-12-10 (-2.93%), `T+12` 2026-12-17 (+3.30%)

### 2. Volatility Microstructure, Dispersion Pinch, Options Walls & Cross-Asset Vol
| Metric / Ratio | Spot | 5D Avg / Benchmark | 1Y Pct / OI Skew | Institutional Microstructure Read |
| :--- | ---: | ---: | ---: | :--- |
| **CBOE Vol Curve (`1D / 9D / 30D / 3M / 6M / 1Y`)** | 14.69 / 15.28 / **16.82** / 19.12 / 21.38 / 22.77 | VIX/3M **0.880** | 40th pct | Contango (Calm); front carry moderate |
| **Implied Correlation & Dispersion (`COR1M` / `DSPX`)** | **10.2%** / **37.6** | 3M 12.4% / 6M 14.8% / 1Y 18.5% · DSPX−VIX **+20.8** · VIXEQ 41.1 | COR1M 45th pct | **EXTREME CORRELATION PINCH (`COR1M` 10.2%)** — dispersion pods pinning index VIX artificially low while single-stock dispersion (`DSPX` 37.6) stays high; vulnerable to violent correlation snapback; 1Y−1M corr slope +8.3 pts signals sharp mean-reversion tension |
| **Cross-Index Equity Vol (`VXN` Nasdaq / `RVX` Russell)** | **23.05** / **19.24** | vs VIX: **+6.23** / **+2.42** | — | Tech/AI vol premium elevated over S&P |
| **Cross-Asset Implied Vol (`VXTLT` / `GVZ` / `OVX`)** | **13.29** / **27.18** / **44.85** | Bond / Gold / Oil Vol | VXTLT 69th · GVZ 58th · OVX 21st | Cross-asset bond/gold/oil implied vol contained |
| **Single-Stock Equity Options Put/Call** | **0.63** | 5D Avg **0.56** | Eq OI P/C 0.62 | Neutral single-stock flow |
| **Index (`SPX`) vs. Equity Put/Call Divergence** | **1.27** (Gap **+0.64**) | 5D Avg **0.98** (Gap +0.42) | SPX OI P/C **1.34** (23.0M OI) | Balanced options put/call flow |
| **VIX Options Put/Call & Upside Tail OI** | **0.41** | 5D Avg **0.49** | Call/Put OI **2.56x** (10.0M OI) | Heavy institutional VIX call inventory (>2.0x Call/Put OI) |
| **`SPY` Options OI Walls & Pin (Tauric)** | CW **$750** / PW **$670** | MaxPain **$734** (+1.5%) · Exp `2027-01-04` | NearExp **41.7%** vol · OI-GEX **-$761M/1%** | Unsigned OI-convention walls (CW +3.7% / PW -7.4%); not signed OPRA flow |
| **`QQQ` Options OI Walls & Pin (Tauric)** | CW **$700** / PW **$600** | MaxPain **$670** (+1.1%) · Exp `2027-01-04` | NearExp **31.0%** vol · OI-GEX **-$227M/1%** | Unsigned OI-convention walls (CW +5.7% / PW -9.4%); not signed OPRA flow |
| **Rates Volatility (`ICE BofA MOVE`)** | **88.64** | 1W +1.75 · 1M -5.73 | P19 (60D) | Moderate rates volatility (`MOVE 85–100`) |
| **Long-Dated Vol & Live Check (`VIX1Y`)** | **22.77** | vs VIX: **+5.95** pts | Live VIX **17.69** (2026-12-31) | Structure: `contango` (slope +2.11) |

### 3. Factor Crowding, Style Rotation, Market Breadth & Macro Liquidity Tape
| Ticker | Factor / Proxy | Price (1W / 1M / YTD) | vs 50 / 200-DMA | 1W / 1M RV | Desk Signal |
| :--- | :--- | :--- | :--- | ---: | :--- |
| **`RSP`** | Equal-Weight S&P | **$213.32** (-1.27% / -2.41% / 11.36%) | -1.50% / 1.01% | 7.0% / 11.0% | Breadth vs SPY 1M: **-0.29%** (Narrow mega-cap) |
| **`MTUM`** | Momentum Factor | **$66.59** (-0.95% / 0.44% / 6.41%) | -0.73% / -8.88% | 7.7% / 25.3% *(C2C)* | HF / Pod Crowding — **Below 200D (-8.9%): factor unwind active** |
| **`SMH`** | Semiconductors | **$431.04** (-4.53% / -7.69% / 19.74%) | -7.95% / -18.69% | 21.8% / 56.9% *(C2C)* | AI / Neocloud Beta (NBIS/BE) — **Below 200D (-18.7%): factor unwind active** |
| **`SPHB`** | S&P High Beta | **$131.74** (-3.34% / -2.52% / 12.63%) | -0.45% / -5.60% | 14.8% / 22.7% | High-Beta vs Low-Vol: 1W **-2.33%** · 1M **+0.89%** (Beta rolling over 1W) |
| **`SPLV`** | S&P Low Volatility | **$74.78** (-1.01% / -3.41% / 4.70%) | -2.23% / 0.12% | 6.6% / 9.7% | Defensive Low-Vol Benchmark |
| **`IWF`** | Russell 1000 Growth | **$110.72** (-2.42% / -2.29% / -6.43%) | -1.79% / -6.85% | 12.0% / 17.0% | Growth vs Value: 1W **-1.70%** · 1M **-0.32%** (Duration headwind vs Value) |
| **`IWD`** | Russell 1000 Value | **$252.09** (-0.72% / -1.97% / 19.85%) | -1.46% / 2.72% | 5.7% / 10.1% | Short-Duration Value |
| **`HYG`** | High-Yield Credit | **$75.58** (-0.81% / -0.87% / -6.26%) | -1.37% / -3.92% | 1.9% / 2.4% | HYG-IEF 1M: **+0.12%** (Risk-on credit) |
| **`IEF`** | 7-10Y Treasury | **$89.62** (-1.25% / -0.99% / -6.80%) | -1.61% / -3.37% | 1.8% / 3.0% | Credit Benchmark |
| **`UUP`** | US Dollar Index | **$30.12** (1.24% / 3.11% / 14.10%) | 3.76% / 8.23% | 2.5% / 2.9% | USD strong (+8.2% vs 200D) — tighter global liquidity |
| **`FXY`** | Japanese Yen | **$56.21** (-0.67% / -1.35% / -4.19%) | -1.90% / -2.32% | 1.4% / 2.1% | Yen weak (-2.3% vs 200D, RSI 32) — carry trade extended |
| **`GLD`** | Gold Trust | **$326.88** (-1.34% / -1.13% / -17.52%) | -5.87% / -15.72% | 10.3% / 13.2% | Hard-Asset / De-Dollarization |
> **Corporate Credit OAS Ladder (2026-12-30, Tauric):** `AAA` **46 bp** · `AA` **68 bp** · `A` **79 bp** · `BBB` **121 bp** · `BB` **209 bp** · `B` **397 bp** · `CCC` **1,344 bp** · `CCC−BB` **+1,135 bp** — **HY TAIL DECOMPRESSION (`CCC ≥ 1,000 bp`)** — distressed lower-tier credit diverging beneath calm equity vol

### 4. CFTC Commitment of Traders (TFF — Leveraged Funds, Asset Managers & Dealers)
| Contract | Market | Date | Lev Funds Net | 1W Chg | 4W Chg (% OI) | % OI | Lev 52W Pct (Z) | Asset Mgrs Net (52W) | Dealer Net | Context / Caveat |
| :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- |
| **`ES`** | S&P 500 E-Mini | 2026-12-28 | **-435,924** | -59,741 | -207,046 (-11.0%) | -23.3% | **17%** (-0.9σ) | +939,191 (58%) | -624,134 | Index hedge/arb vs Asset Mgr long |
| **`NQ`** | Nasdaq-100 E-Mini | 2026-12-28 | **-9,491** | +466 | -8,661 (-3.3%) | -3.6% | **79%** (+0.8σ) | +73,766 (52%) | -64,580 | Directional fast-money read |
| **`RTY`** | Russell 2000 E-Mini | 2026-12-28 | **-36,821** | -10,592 | -6,792 (-1.8%) | -9.6% | **73%** (+0.7σ) | +23,100 (62%) | +19,441 | Directional fast-money read |
| **`ZN`** | 10Y US Treasury | 2026-12-28 | **-2,696,935** | -89,703 | -79,550 (-1.3%) | -42.9% | **2%** (-2.6σ) | +3,256,758 (96%) | -567,559 | Basis trade (NOT directional) |
| **`VIX`** | CBOE VIX Futures | 2026-12-28 | **-9,665** | +5,575 | +13,824 (+4.5%) | -3.2% | **85%** (+0.9σ) | -2,748 (67%) | +13,443 | Vol carry / tail hedge |
| **`JPY`** | Japanese Yen (6J) | 2026-12-28 | **-40,599** | -22,379 | -39,955 (-10.7%) | -10.9% | **64%** (+0.4σ) | -29,329 (29%) | +31,437 | Yen carry funding short |

_Note: CFTC COT is published Fridays for Tuesday close (3–5d lag; rows >14d old are auto-excluded from Scorecard Signal 8). Short `ZN`/`ES` Lev Funds offsetting Asset Mgr longs reflect cash-futures basis/hedge books rather than pure directional bearishness; `VIX` (`1170E1`) tracks short-vol squeeze risk and `JPY` (`097741`) tracks carry-funding vulnerability._

### 5. Mechanical Flow Calendar & Active Watchlist Transmission (`NBIS`, `BE`, `EROC`, `RKT`)
- **Quarter/Year-End Rebalance:** 0d to `2026-12-31` — pension/target-date equity-vs-bond rebalance flows.
- **Buyback Blackout Window:** Discretionary corporate buyback bid reduced ahead of quarterly earnings (10b5-1 plans only).
- **Thin Liquidity Tape:** SPY RelVol **1.28x** avg — compressed headline VIX can mask sharp air-pocket gap risk.
- **Active Book Read-Across:** High-beta AI/power names (`NBIS`, `BE`) carry ~1.8–2.5x sensitivity to `SMH` (-18.7% vs 200D) and `ORCL`/`CRWV` 5Y CDS (364/1153 bp); rate-sensitive housing (`RKT`) is governed by 10Y Real Yield (3.01%) and duration vol (`MOVE` 88.6 / `VXTLT` 13.3); high-beta AI power/grid equipment (`BE`, `EROC`) carries elevated `GRID`/`SMH` beta and drawdown sensitivity when momentum pods unwind.

### 6. Feed Provenance & Health
| Feed | Status | As Of | Detail / Reason | Retryable |
| :--- | :--- | :--- | :--- | :--- |
| CBOE (`VIX1D–1Y / VVIX / SKEW / COR / DSPX / VXTLT`) | `DEGRADED` | 2026-12-30 | 19/19 series · 260d VIX · date lag: VIX9D:2026-12-31, VIX1Y:2026-12-31 | yes |
| CBOE (`Daily Options Put/Call & OI`) | `OK` | 2026-12-30 | Equity/SPX/VIX P/C & OI | — |
| Finviz (`CTA & Factor ETF Batch`) | `OK` | live | 17/17 ETFs | — |
| CFTC (`TFF Financial Futures COT`) | `OK` | 2026-12-28 | 6/6 contracts | — |
| Local CSV (`fedwatch-history.csv`) | `OK` | 2026-12-31 | 10Y Real 3.01% · UST 5.21% | — |
| Local CSV (`ai-credit-history.csv`) | `OK` | 2026-12-31 | ORCL 364 / CRWV 1153 bp | — |
| Tauric (`Core ETF OHLCV / C2C RV`) | `OK` | 2026-12-31 | 7/7 ETFs (260d C2C RV + 21D roll-off + TSMOM) | — |
| Tauric (`SPY/QQQ Options Walls & OI-GEX`) | `OK` | 2026-12-31 | 2/2 chains (SPY CW $750 / PW $670) | — |
| Tauric (`ICE BofA MOVE`) | `OK` | 2026-12-30 | MOVE 88.64 (58d bars) | — |
| Tauric (`Corporate OAS Ladder`) | `OK` | 2026-12-30 | 7 tiers (BBB 121 / CCC 1344 bp) | — |
| Tauric (`VIX1Y & Live VIX`) | `OK` | 2026-12-31 | Live VIX 17.69 · VIX1Y 22.77 | — |

### 7. Coverage Boundary — What Free Public Data Cannot Observe
- **Prime-Brokerage HF Gross/Net Leverage & Pod Crowding (Invisible):** Goldman Sachs PB, Morgan Stanley PB, and JPM Prime daily L/S Gross & Net leverage percentiles, single-name VIP crowding scores, and multi-manager factor de-grossing flows are strictly proprietary client data. `MTUM`, `SMH`, and `SPHB - SPLV` only observe *price consequences* after pods trade, not pre-unwind gross leverage.
- **Signed Strike-Level Intraday 0DTE / 1DTE Dealer Gamma (GEX), Vanna & Charm (Unsigned Proxy Only):** Free CBOE feeds give EOD `VIX1D`, `VIX9D`, `VVIX`, and aggregate Put/Call volume & OI, and optional Tauric options chains add Call/Put OI walls, Max Pain, and an **unsigned OI-convention near-expiry Gamma proxy** (assuming dealers are long calls / short puts), but **neither source contains signed customer trade direction** (buy-to-open vs. sell-to-open). True dealer gamma-flip strikes require paid OPRA / CBOE Open-Close customer-origin feeds (e.g., SpotGamma, Tier1Alpha, MenthorQ).
- **Multi-Speed Institutional CTA Dollar-Notional Models (Approximated):** Our `20/50/200-DMA` cliff model plus optional 4-horizon vol-scaled `TSMOM` captures core US equity/bond inflection zones on `SPY`/`QQQ`/`IWM`/`TLT`, whereas bank QIS desks (Nomura, GS, DB, UBS) model 10+ lookback speeds, cross-asset risk budgets, and exact `$B` dollar notional across 60+ global futures markets.
- **OTC Dispersion, Variance Swaps & Autocallable Structured-Note Barriers (Partially Proxied):** `COR1M`–`COR1Y`, `DSPX`, and `VIXEQ` expose the *listed* S&P 500 dispersion pinch and correlation term slope, but bespoke OTC single-stock/basket dispersion books, bank QIS variance-swap Vega supply, and Korean/retail autocallable knock-in barriers do not report to any public tape.
- **Corporate Buyback Execution, Dark-Pool Prints & MOC Imbalances (Calendar-Only):** Public feeds only allow deterministic blackout, OpEx, and `VIXpiration` calendar estimation rather than live VWAP 10b5-1 corporate desk execution, FINRA off-exchange dark-pool institutional block direction, or NYSE/Nasdaq 15:50 ET MOC imbalance feeds.
- **Real-Time Short Borrow Utilization, Cost-to-Borrow (CTB) & Squeeze Recall Risk (Lagged):** Finviz/exchange Short Interest updates bi-monthly with a ~10-day settlement lag; intraday stock-loan utilization spikes, fee surges, and prime-broker recall notices require IBKR SLB FTP, ORTEX, S3 Partners, or Hazeltree.
- **CFTC COT Structural Lag & Basis Contamination (3–5d Lag):** CFTC TFF reports Friday afternoon for **Tuesday's close** and mixes directional macro bets with cash-futures basis (`ZN`), equity index swap/ETF arbitrage (`ES`), and quarterly roll noise. Treat COT as a slow crowding anchor, never a next-day timing trigger.

---
_Automated daily monitor via GitHub Actions (`scripts/monitors/monitor_positioning.py`). Sources: CBOE Official Index CSVs (`VIX1D`/`VIX9D`/`VIX`/`VIX3M`/`VIX6M`/`VIX1Y`/`VVIX`/`SKEW`/`COR1M`/`COR3M`/`COR6M`/`COR1Y`/`DSPX`/`VIXEQ`/`VXN`/`RVX`/`VXTLT`/`GVZ`/`OVX`), CBOE Daily Options Market Statistics, Finviz ETF Screener, CFTC TFF (`gpe5-46if`), optional Tauric API (`OHLCV`/`Options Walls`/`MOVE`/`OAS`/`Live VIX`), and local FedWatch / AI-Credit CSV cross-links. Not investment advice._
