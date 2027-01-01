## FedWatch & US Rates Daily Briefing — 2027-01-01 15:38 HKT

**Rates Regime: `REAL-RATE SHOCK (5%+ UST)`**
> **Desk Stance:** 10Y nominal >= 5.0% and/or 10Y real yield >= 2.50% creates acute discount-rate compression on long-duration AI (`NBIS`, `BE`) and freezes `RKT` mortgage refis; wait for real yields to roll over before pressing duration.
> **Venue Divergence Alert:** Kalshi vs. Polymarket diverge on Jun 2027 — verify against SOFR/OIS curve before sizing rate bets.

### Executive Rates & Liquidity Snapshot
| Pillar | Live Signal | Institutional Read |
| :--- | :--- | :--- |
| **Policy & Terminal Path** | EFFR **4.14%** (Target **4.00%–4.25%**) · Kalshi Peak **4.71%** (+57 bps by Jun 2027) | 2Y UST (4.98%) prices **+27 bps** vs. Kalshi peak (bond market more hawkish / term premium) |
| **10Y Decomposition** | Nominal **5.21%** = Real **3.01%** + BE **2.20%** · 5Y5Y Fwd **2.18%** | **Real-yield / term-premium driven** (inflation anchored) |
| **Curve Shape & Regime** | 2s10s **+23 bps** · 3M10Y **+75 bps** · 5s30s **+55 bps** | 1M: **Parallel Bear Selloff** (1W: Bear Steepener (Term-Premium / Fiscal Selloff)) |
| **NY Fed Funding Plumbing** | SOFR **4.20%** (+6 bps vs EFFR), p99 4.29% · ON RRP **$22.28B** | Mild quarter/year-end repo pressure · **RRP buffer drained (<$50B)** — issuance drains bank reserves directly |
| **Rates Volatility (`ICE BofA MOVE`)** | MOVE **88.64** (+1.8 1W, -5.7 1M, P19 60D) _(as of 2026-12-30)_ | Moderate rates volatility (`MOVE 85–100`) — manageable MBS spread backdrop |
| **Macro Event Odds (`Kalshi`)** | 2027 Recession **28.5%** · CPI YoY **3.27%** (Dec 2026) · NFP **+84k** (Dec 2026) · U-3 **3.99%** | Recession tail contained (`<35%`) · Sticky inflation (`P(>3%)=100%`) |

![US Treasury Nominal, Real Yield & Breakeven Trend](https://raw.githubusercontent.com/NELP00/daily-market-monitors/main/data/fedwatch-trend.svg)

### 1. FOMC Meeting Rate Probabilities _(Kalshi CFTC-Regulated Exchange + Polymarket Cross-Check)_
| Meeting | Cut >25bp | Cut 25bp | Hold | Hike 25bp | Hike >25bp | Base Case | Cum. Move (Implied) | Book Liquidity | Polymarket Cross-Check |
| :--- | ---: | ---: | ---: | ---: | ---: | :--- | ---: | :--- | :--- |
| **Jan 2027** | 0.5% | 0.5% | 8.5% | 89.1% | 1.5% | **Hike 25bp (89%)** | +23 bps (4.37%) | Liquid (5315k OI) | Hike 25bp (91%) · $33.9M vol (+1.8pp) |
| **Mar 2027** | 0.5% | 2.4% | 24.0% | 71.6% | 1.4% | **Hike 25bp (72%)** | +40 bps (4.54%) | Liquid (279k OI) | Hike 25bp (72%) · $1.9M vol (+0.4pp) |
| **Apr 2027** | 3.0% | 7.5% | 48.3% | 39.8% | 1.5% | **Hold (48%)** | +48 bps (4.62%) | Liquid (292k OI) | Hold (47%) · $542k vol (-1.5pp) |
| **Jun 2027** | 2.0% | 6.5% | 46.2% | 44.7% | 0.5% | **Hold (46%)** | +57 bps (4.71%) | Mod (41k OI) | ⚠️ Hike 25bp (46%) · $289k vol (-1.0pp) |
| **Jul 2027** | 2.9% | 13.5% | 78.7% | 4.3% | 0.5% | **Hold (79%)** | +53 bps (4.67%) | Mod (176k OI) | — |
| **Sep 2027** | 1.0% | 15.4% | 77.9% | 5.3% | 0.5% | **Hold (78%)** | +50 bps (4.64%) | Mod (49k OI) | — |
| **Oct 2027** | 1.0% | 4.5% | 92.4% | 1.5% | 0.5% | **Hold (92%)** | +49 bps (4.63%) | Liquid (189k OI) | — |
| **Dec 2027** | 1.0% | 6.3% | 90.2% | 2.0% | 0.5% | **Hold (90%)** | +48 bps (4.62%) | Liquid (124k OI) | — |
> ⚠️ **Cross-Venue Divergence (Kalshi vs. Polymarket):** **Jun 2027**: Kalshi Hold (46%) vs. Polymarket Hike 25bp (46%) (-1.0pp, +1.1 bps exp, $289k vol)

#### Macro Event & Recession Expectations _(Kalshi CFTC-Regulated Exchange)_
| Indicator | Horizon / Release | Implied Signal | IQR / Key Tail | Book Liquidity |
| :--- | :--- | :--- | :--- | :--- |
| **2027 US Recession (NBER)** | KXRECSSNBER-27 _(exp 2028-01-31)_ | **28.5%** | Liquid — active in rates regime (`>=45%` recessionary cuts, `>=35%` blocks Goldilocks) | Liquid (544k OI) |
| **CPI YoY (`KXCPIYOY`)** | Dec 2026 _(2027-01-13)_ | **3.27%** median | IQR 3.21% to 3.34% · P(>3.0%): **99.5%** | Liquid (696k OI) |
| **CPI MoM (`KXCPI`)** | Dec 2026 _(2027-01-13)_ | **-0.10%** median | IQR -0.17% to -0.04% · P(>0.3%): **0.5%** | Liquid (407k OI) |
| **Nonfarm Payrolls (`KXPAYROLLS`)** | Dec 2026 _(2027-01-08)_ | **+84k** median | IQR +24k to +131k · P(<=0): **14.5%** | Mod (30k OI) |
| **Unemployment U-3 (`KXU3`)** | Dec 2026 _(2027-01-08)_ | **3.99%** median | IQR 3.92% to 4.05% · P(>4.5%): **2.6%** | Mod (27k OI) · 4¢ spd |

### 2. US Treasury Nominal, Real (TIPS) & Breakeven Curve _(as of 12/31/2026)_
| Tenor | Yield | 1-Week Change | 1-Month Change | Real Yield (TIPS) | Breakeven Inflation |
| :--- | ---: | ---: | ---: | ---: | ---: |
| **1 Mo** | **4.37%** | +2 bps | +7 bps | — | — |
| **3 Mo** | **4.46%** | +0 bps | +14 bps | — | — |
| **1 Yr** | **4.82%** | +7 bps | +13 bps | — | — |
| **2 Yr** | **4.98%** | +12 bps | +14 bps | — | — |
| **5 Yr** | **5.04%** | +17 bps | +15 bps | **2.82%** (+13 bp 1M) | **2.22%** (+2 bp 1M) |
| **10 Yr** | **5.21%** | +18 bps | +15 bps | **3.01%** (+13 bp 1M) | **2.20%** (+2 bp 1M) |
| **30 Yr** | **5.59%** | +17 bps | +18 bps | **3.40%** (+15 bp 1M) | **2.19%** (+3 bp 1M) |
| **2s10s / 3M10Y / 5s30s** | **+23 bps** | 3M10Y: +75 bps | 5s30s: +55 bps | 5Y5Y Fwd BE: **2.18%** | Parallel Bear Selloff |

### 3. Portfolio Rates-Transmission Tape (`RKT`, Mortgage Spreads, Bond Vol & AI Duration)
| Ticker | Instrument | Price | 1W | 1M | YTD | vs 200-DMA | Est. 1M RV | Desk Signal |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | :--- |
| **`MBB`** | Agency MBS ETF | $89.61 | -1.34% | **-1.08%** | -5.89% | -3.44% | 2.9% | Est. 30Y Mortgage ~**6.96%–7.36%** — **refi freeze zone** (`10Y > 4.75%`) |
| **`TLT`** | 20Y+ Treasury ETF | $77.79 | -2.63% | **-2.62%** | -10.75% | -6.30% | 5.4% | Bond vol contained (5.4% RV) · duration trend -6.30% vs 200D |
| **`TIP`** | TIPS Bond ETF | $103.46 | -0.75% | **-0.82%** | -5.87% | -3.85% | 2.3% | Real-Yield / Inflation Demand |
| **`ITB`** | US Homebuilders | $80.91 | -3.91% | **-14.65%** | -15.47% | -12.87% | 19.9% | Housing under rate pressure (<200D) |
| **`UUP`** | US Dollar Index | $30.12 | 1.24% | **3.11%** | 14.10% | 8.23% | 3.0% | FX / Global Financial Conditions |
| **`RKT`** | Rocket Companies | $14.38 | -6.38% | **-4.58%** | -25.72% | 3.33% | 35.1% | Refi engine gated while 10Y = 5.21% (needs 10Y < 4.25% for refi surge) |
| **`NBIS`** | Nebius Group | $85.94 | -9.83% | **-17.08%** | 2.67% | -52.01% | 71.2% | High-duration multiple headwind (`10Y Real 3.01%`) |
| **`BE`** | Bloom Energy | $205.54 | -5.50% | **-9.54%** | 136.55% | -10.47% | 55.9% | High-duration multiple headwind (`10Y Real 3.01%`) |

### 4. Top Fed & Rates Headlines (Last 7 Days)
- [Long-Term Treasury Yields Spike, 20-Year Treasury Yield to 5.62%, 10-Year to 5.21%. Makes for a Peculiar Setup for 2027 - Wolf Street](https://news.google.com/rss/articles/CBMi1AFBVV95cUxOeDktUTBqbnpXZDdaekQ5cHBhanVUUmtoOFdlTERHelhzaTBvS3J6Q0hydWl3ckZhQWpGbEdTc3loZ3ZNS1prVndEUWhXLTJSSXFXcnVDdDhKb1NfS3JBOVpwWHJwb3kwTmRqLVNPSUhGTmRhbkJLMEw5Uk1xREVLZW5WR1FHZUcwV2d1cGRzajdtVG1Hek9Cc2ZQRGJHMmMzSnpoNk5oVk1kMVN5MXhmQVZZSUdxd3hicXFoenNIQzd2U09TY0ZJdDFNMTEyMXRuX3N6NQ?oc=5) — _Wolf Street_ (Jan 01 09:40 HKT)
- [Wall St Week Ahead Jobs data could provide early 2027 jolt for US stocks - Reuters](https://news.google.com/rss/articles/CBMiswFBVV95cUxPMmpyeWYySHl6UF9hNk5WZ2NZRktPLUtuQTZ0R0wycmxMSFY1c25KNmctUkFwMnE3eFBVd1pLQ1czZURyaDFsQWNWendEY19ndHRGVmh0THBSaDBYMmhQTjEzalVRaDZCUUI3YU8xcmZ0QVV3dkdWQ2V1RUZiNEZ3RFhBZ05ZejJrTVY4U3VDMmpaT1Jnd0dWNnNGX3lMdGFneWZmdUdpcVRLSkdrMndXeGJkTQ?oc=5) — _Reuters_ (Jan 01 05:55 HKT)
- [Fed injects $20.5 billion in repo facility ahead of year-end - Reuters](https://news.google.com/rss/articles/CBMiowFBVV95cUxPVjBjLVhrX25acHhxdU0wRlNNNzIzNXh0elhtemFzZjVLQUIwaUw2NDVBZGo2YmVpQ1NINW13OWE0SnVfc1BKNzJWUWJkSmlSc1o2cnc2UVp5bk82Yk1nOTlMRlNIY3R3Y1NMNG1MQ0QyT01lN2RVTnNCZEFMYlVFdGpzVXAya1BFbWdtTTI4dTY5REVRRExJcnRQTWR2WnpZYTRN?oc=5) — _Reuters_ (Jan 01 04:06 HKT)
- [Mortgage Rates May Rise as 10-Year Treasury Yield Rises to 5.15% | Today, December 31, 2026 - The Mortgage Reports](https://news.google.com/rss/articles/CBMikAFBVV95cUxObDBVaFlleDhfOHlBaXU0SDRZUUl6YkdNU3pEUWhHbnlJdGxnYlJ4S1pFM2gyWlFvYjFMQ1ozcVVqbzVvRkRjSTlYZnZrLTdQT2o2WHpkM1NxVTdYaGg1Znc2R3AzMGNkVERDLVROaWk4dXpBbGxoVjJ1UHgxWm9UOEduU2lFOUt2bzEzSjFlQjE?oc=5) — _The Mortgage Reports_ (Jan 01 03:08 HKT)
- [Why More Fed Rate Hikes Don't Derail My Bullish 2027 Outlook (SP500) - Seeking Alpha](https://news.google.com/rss/articles/CBMiogFBVV95cUxNcDhYT29fWUdIMWRLYVBPMEpOMDBDZ2pPSG1sS2hINU96MWZhbGx1Slk5UXlVeHZpb1EtOXllSlpNa3M1UG5xaU1iMUZGVzcwOUVxaUZzYzZfQWtGQW9PWDFRWkRWOFZrQlowU19nS3BfMWJPSnZyWHVRbDY2dmJIZEZ0WkZBSnZuS0VpUUxPWTMyTkdCV0oxejQ1XzRqaU5WU2c?oc=5) — _Seeking Alpha_ (Jan 01 02:40 HKT)
- [US Dollar Climbs As Traders Expect A Fed Rate Hike - Finimize](https://news.google.com/rss/articles/CBMihgFBVV95cUxQYkVkT1p0bDREbEtHb2k5ZTczTkNlSDRRRTBMN2tNMDBfQ2JRanRqSkRmazMtMWEzVHNmSXNOV1lHS3RSdFl4M1l0MXl2Zl9TaGxRMHpfNWxyTW5HNUZKX24xWjdEMHI4UDA4ZVlzU2lxRlNtVXkxNXp2cThRclhqMks5Y093UQ?oc=5) — _Finimize_ (Jan 01 02:29 HKT)

### 5. Feed Provenance & Health
| Feed | Status | As Of | Detail / Reason | Retryable |
| :--- | :--- | :--- | :--- | :--- |
| Kalshi (`KXFEDDECISION`) | `OK` | live | 8 open meetings | — |
| Kalshi Macro (`RECSS/CPI/NFP/U3`) | `OK` | live | 5/5 macro series | — |
| Polymarket (`gamma-api`) | `OK` | live | 4 open meetings (live-only) | — |
| U.S. Treasury (`Nominal + TIPS`) | `OK` | 2026-12-31 | nominal + TIPS (60d series) | — |
| NY Fed (`EFFR/SOFR/RRP`) | `OK` | 2026-12-30 | 3/3 sub-feeds ok | — |
| Tauric (`ICE BofA MOVE`) | `OK` | 2026-12-30 | MOVE 88.64 (58d bars) | — |
| Finviz (`Rates ETF + Stock Batch`) | `OK` | live | 8/8 tickers | — |
| Google News RSS (`Fed/FOMC`) | `OK` | 7d rolling | 6 filtered headlines | — |

### 6. Coverage Boundary — What Free Public Data Cannot Observe
- **Institutional SOFR Futures / OIS Curve & Macro Swaps (Proxied):** Kalshi (`KXFEDDECISION`, `KXRECSSNBER`, `KXCPIYOY`, `KXCPI`, `KXPAYROLLS`, `KXU3`) and Polymarket (`gamma-api`, live snapshot only with no historical odds archive) are retail/event-contract venues whose far-dated or thin-strike books can exhibit wide spreads or venue basis; institutional desks price exact cuts/hikes and inflation fixings via CME Fed Funds / SOFR futures (`ZQ`, `SR3`), OIS swaps, OTC CPI fixing swaps, and Bloomberg economist consensus surveys.
- **Live MBS Primary-Secondary Spread & Mortgage Lock Volume (Invisible):** `MBB`/`RKT` market proxies do not show live UMBS 30Y current-coupon OAS, dealer MSR convexity hedging flows, or weekly MBA refi-application/lock volumes on release.
- **Intraday Treasury Auction Tails, Dealer Inventory & Repo Fails (Invisible):** EOD U.S. Treasury par yields and NY Fed `EFFR`/`SOFR`/`ON RRP` miss intraday 2Y/10Y/30Y auction tails, primary-dealer net Treasury inventory (FR 2004), and specials repo / settlement-fail stress.
- **OTC Swaption Skew & Rates Vol Surface (Partially Proxied):** Optional Tauric API provides daily ICE BofA `MOVE` index history when `TAURIC_API_KEY` is configured (falling back to `TLT` RV when unset), but OTC 1m10y/3m10y swaption implied vol and payer/receiver skew remain invisible in public feeds.

---
_Automated daily monitor via GitHub Actions (`scripts/monitors/monitor_fedwatch.py`). Sources: Kalshi (`KXFEDDECISION`, `KXRECSSNBER`, `KXCPIYOY`, `KXCPI`, `KXPAYROLLS`, `KXU3`), Polymarket (`gamma-api`), U.S. Treasury Nominal & Real (TIPS) curves, NY Fed Markets API (EFFR/SOFR/ON RRP), optional Tauric API (`MOVE`), Finviz, Google News RSS._
