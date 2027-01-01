## AI Credit Stress Daily Monitor — 2027-01-01 17:41 HKT

> **Stress Regime: `ELEVATED (WIDENING)`** — Spreads remain elevated (ORCL 300–400 bp / CRWV 1,000–1,300 bp) and are actively widening WoW — caution on adding leveraged AI beta (`NBIS`, `BE`). **Idiosyncratic AI Premium:** `ORCL − Ford` **+191.4 bp** (vs. non-AI BBB-/BB+ 173.0 bp) · `CRWV − ORCL` **+788.9 bp** · `OBDC − ARCC` **+50.5 bp**.

### AI Credit Stress Scorecard & PM Desk Directive

> **Credit Scorecard: `-6` (`8/8` signals) · PM Directive: `DEFENSIVE / CUT LEVERAGED AI BETA`**
> **Transmission Stage:** `CONTAINED TO NEOCLOUD / SPV`
> **Hysteresis / Confirmation:** `CONFIRMED (3 sessions)`

**Desk Alerts:**
- **WIDENING AI CDS:** Spreads remain elevated and moving wider WoW.
- **AUDITED 12M DEBT WALL:** `CRWV` has $11.0B debt due in 12M vs $4.1B unrestricted cash (0.38x cov).
- **PRIVATE-CREDIT SPV STRESS:** `OWL`/`OBDC`/`BIZD` signaling tighter non-bank AI DC funding capacity.
- **ALL-IN REFI SQUEEZE:** Elevated UST/real yields compounding AI credit spreads.
- **SEC DEBT/SUPPLY RADAR:** `CRWV` filed `424B2` (Structured / Debt Prospectus Takedown) on 2026-12-07.

| Signal Pillar | Score | Telemetry Read |
| :--- | ---: | :--- |
| 1. Core 5Y CDS Regime | `-2` | Elevated & widening WoW (ORCL 364.4 bp / CRWV 1,153.3 bp) |
| 2. Hyperscaler IG Contagion | `+1` | Hyperscaler 5Y avg 57.9 bp (contained < 60 bp) |
| 3. Idiosyncratic AI Premium | `-1` | Wide idiosyncratic AI premium (ORCL−F +191.4 bp; ORCL−BBB +243.4 bp) |
| 4. Curve & Refi Wall | `-1` | CRWV 12M debt wall $11.0B vs cash $4.1B (0.38x XBRL coverage); cash curves sloped (ORCL 5s10s +40.0 bp) |
| 5. CDS–Bond Excess Basis | `+0` | Aligned CDS–bond basis (CRWV +82.0 bp, ORCL +24.3 bp) |
| 6. SPV & Equity Divergence | `-1` | Private-credit SPV stress (OBDC 224bp, OBDC−ARCC +50bp, OWL 52W DD -43.4%) |
| 7. Rates & GPU Collateral | `-1` | Real-rate squeeze (10Y 5.21% / Real 3.01%) |
| 8. SEC Debt & Supply Radar | `-1` | 2 active 30d distress/supply filing(s) (latest: CRWV 424B2 on 2026-12-07) |

**Tiered AI Datacenter & Power Transmission:**
| Credit Tier | Representative Names | Live Anchor | Status | Sizing Implication |
| :--- | :--- | :--- | :--- | :--- |
| **Tier 1 · Hyperscalers & Grid Equip** | `MSFT`, `GOOG`, `AMZN`, `META`, `GEV` | Hyp 5Y Avg **57.9 bp** · GEV **56.1 bp** | `CONTAINED` | Core funding intact (< 70 bp); maintain quality infra weights |
| **Tier 2 · AI Power IPPs & IG DC REITs** | `CEG`, `VST`, `TLN`, `EQIX`, `DLR` (`BE`/`EROC`) | Power IPP Avg 116 bp · DC REIT Avg 93 bp | `CONTAINED` | Upgrade watch if IPPs > 175 bp or DC REITs > 165 bp |
| **Tier 3 · Fallen-Angel, SPV & Neoclouds** | `ORCL`, `CRWV`, `OWL`/`OBDC` (`NBIS`) | ORCL 364 bp · CRWV 1153 bp · OBDC−ARCC +50 bp | `ELEVATED` | Cap levered adds until `CRWV` < 1,000 bp (px > 88) & `ORCL` < 300 bp |

### Core AI Credit Barometers (5-Year CDS)

| Issuer | Latest 5Y CDS | 1D Change | 1W Change | 1M / 60D Pctl | Implied 5Y Default* | Latest Print & Liquidity |
| :--- | ---: | ---: | ---: | ---: | ---: | :--- |
| **Oracle (`ORCL`)** | **364.4 bp** | -0.7 bp | **+7.9 bp** | +8.7 bp (44%ile) [26d] | **26.2%** | 2026-12-31 · EOD Settle _(trades unrep.)_ |
| **CoreWeave (`CRWV`)** | **1,153.3 bp** | -5.5 bp | **-1.1 bp** | -102.3 bp (0%ile) [25d] | **61.8%** (20% rec: 51.4%; ~18.9 / 20%r ~20.9 pts upf) | 2026-12-31 · EOD Settle _(trades unrep.)_ |
| **Ford (`F` — Non-AI BBB-/BB+)** | **173.0 bp** | -0.1 bp | **-0.8 bp** | +4.3 bp (50%ile) [26d] | 13.4% | 2026-12-31 · EOD Settle _(trades unrep.)_ |

_*Implied 5Y default assumes 40% recovery (IG convention); `CRWV` HoldCo 144A notes sit structurally subordinated behind GPU-SPV project debt, so 20% recovery and an analytical ISDA `500 bp`-coupon upfront points approximation (live 5Y UST disc `5.04%`, showing 40%r / 20%r; not an executable dealer quote) are also shown. `1D`/`1W`/`1M` & `60D Pctl` are computed deterministically from daily CDS history (`[Nd]` shown when sample < 50 sessions). Liquidity tiers: `LIQUID` (`>=10` 5D trades), `THIN` (`1–9`), `ILLIQUID` (`0`); `Mark` flags `0` DTCC/SDR trades on the latest session._

### Cash Corporate Bond Spreads & Credit Curve (FINRA TRACE vs. U.S. Treasury)

| Issuer | Rating | ~5Y Benchmark | Price | YTM | 5Y G-Spread (3D Med) | 1W Chg | Excess Basis* | 10Y G-Spread | 5s10s Slope |
| :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **CoreWeave** (`CRWV`) | B1 / B | 9.75% Oct '31 (144A HoldCo Unsec) | 80.76 | 15.52% | **1,048.9 bp** (1,032) | +29.8 bp | +82.0 bp | — | — |
| **Oracle** (`ORCL`) | Baa2 / BBB- | 7.45% Nov '31 (Sr Unsec) | 96.98 | 8.21% | **317.8 bp** (318) | +6.7 bp | +24.3 bp | 357.8 bp | +40.0 bp |
| **Meta** (`META`) | Aa3 / AA- | 5.85% Nov '31 | 99.57 | 5.95% | **91.3 bp** (82) | +10.2 bp | -5.1 bp | 134.2 bp | +42.9 bp |
| **Amazon** (`AMZN`) | A1 / AA | 4.80% Jul '31 | 96.71 | 5.64% | **60.6 bp** (61) | +1.3 bp | +0.8 bp | 90.4 bp | +29.8 bp |
| **Alphabet** (`GOOG`) | Aa2 / AA+ | 4.875% Aug '31 | 97.31 | 5.54% | **51.0 bp** (49) | +3.8 bp | +11.7 bp | 80.6 bp | +29.7 bp |
| **Microsoft** (`MSFT`) | Aaa / AAA | 5.20% Nov '31 | 99.46 | 5.33% | **28.9 bp** (30) | -0.1 bp | -7.4 bp | 50.8 bp | +21.9 bp |
| **Hyperscaler Avg (4)** | Aa/AA | META/AMZN/GOOG/MSFT | — | 5.61% | **57.9 bp** | +3.8 bp | 0.0 bp (raw +22.3 bp) | 89.0 bp | +31.1 bp |

**Front-End Maturity Wall (`2Y–3.5Y`) & CoreWeave Convertible Check:**
| Instrument | Issue | Price | YTM | G-Spread | Curve / Distress Read |
| :--- | :--- | ---: | ---: | ---: | :--- |
| **`ORCL` Front-End** | 4.80% Aug '28 (~2Y) | **96.76** | 7.00% | **208.3 bp** | +109.4 bp to 5Y (Steep / No near-term wall) |
| **`CRWV` Front-End** | 9.25% Jun '30 (144A ~3.5Y) | **86.84** | 14.25% | **924.2 bp** | +124.7 bp to 5Y (Steep bond curve — **BUT $10.97B 12M debt wall vs $4.12B cash (XBRL)**) |
| **`CRWV` Convertible** | 1.75% Dec '31 Conv | **74.23** | 8.24% | Option-adj* | Busted / credit-sensitive convert (<85; -6.54 pts vs 9.75% straight; straight-bond floor ~53.8 (+20.4 pts eq-opt)) — embedded equity option distorts raw G-spread |

_TRACE EOD print: **2026-12-31** (UST curve: 2026-12-31). *Excess Basis = issuer `(5Y CDS − Winsorized 5Y G-Spread)` minus Hyperscaler Avg raw basis (+22.3 bp), stripping out the ~25–30 bp UST–SOFR swap-spread offset. Raw basis matched on `4/4` hyperscalers. `⚠️` flags single-day TRACE odd-lot spikes (`>20 bp` IG / `>75 bp` HY) across all tenors; `1W Chg`, `5s10s`, front-end slopes, Hyperscaler Avg, and regime checks use the Winsorized `(3D Med)` when flagged. `CRWV` 1.75% Conv raw G-spread is marked `Option-adj*` because low coupon + equity-call value are not comparable to straight HoldCo spreads. 10Y benchmarks: `ORCL` 8.00% Feb '37, `META` 6.55% Nov '36, `AMZN` 5.30% Jul '36, `GOOG` 5.45% Aug '36, `MSFT` 5.55% Nov '36._

### AI Power, Data-Center REIT & Private-Credit BDC Cash Spreads (FINRA TRACE)

| Issuer | Segment | Rating | Benchmark | Price | YTM | G-Spread (3D Med) | 1W Chg | Last Print |
| :--- | :--- | :--- | :--- | ---: | ---: | ---: | ---: | :--- |
| **GE Vernova** (`GEV`) | AI Power Equip | BBB | 4.25% Feb '31 | 95.19 | 5.58% | **56.1 bp** (49) | +9.6 bp | 2026-12-31 |
| **Constellation Energy** (`CEG`) | AI Nuclear IPP | Baa1 / BBB+ | 5.00% Feb '31 | 97.12 | 5.84% | **81.9 bp** (82) | -1.5 bp | 2026-12-31 |
| **Vistra** (`VST`) | AI Power IPP | Ba1 / BBB- | 5.00% Apr '31 | 96.52 | 5.92% | **106.0 bp** (106) | +1.7 bp | 2026-12-30 |
| **Talen Energy** (`TLN`) | AI Nuclear HY | B1 / B+ | 6.125% May '31 | 98.09 | 6.64% | **161.0 bp** (161) | -2.3 bp | 2026-12-31 |
| **Equinix** (`EQIX`) | IG DC REIT | Baa1 / BBB+ | 3.90% Apr '32 | 89.99 | 6.14% | **109.3 bp** (109) | +0.4 bp | 2026-12-31 |
| **Digital Realty** (`DLR`) | IG DC REIT | Baa1 / BBB+ | 3.60% Jul '29 | 95.03 | 5.77% | **77.7 bp** (76) | +1.7 bp | 2026-12-31 |
| **Blue Owl Cap Corp** (`OBDC`) | Private Credit BDC | Baa2 / BBB- | 6.30% Aug '31 | 96.24 | 7.27% | **223.6 bp** (232) | -15.5 bp | 2026-12-31 |
| **Ares Capital** (`ARCC`) | Private Credit BDC | Baa2 / BBB | 5.50% Sep '30 | 96.01 | 6.74% | **173.2 bp** (172) | +3.5 bp | 2026-12-31 |

- **AI Power IPP Avg (`CEG`/`VST`/`TLN`):** 116.3 bp · **IG DC REIT Avg (`EQIX`/`DLR`):** 93.5 bp · **`OBDC − ARCC` (Blue Owl vs. Ares BDC):** **+50.5 bp** (**private-credit AI SPV stress premium**)

### Broad Corporate OAS Ladder & AI Credit Premium (Tauric)

| Index | AAA | AA | A | BBB | BB | B | CCC | CCC − BB Decomp |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **US Corp OAS (`2026-12-30`)** | 46.0 bp | 68.0 bp (1W: 0.0 bp) | 79.0 bp | **121.0 bp** (1W: 0.0 bp) | 209.0 bp | **397.0 bp** (1W: +1.0 bp) | **1,344.0 bp** (1W: +12.0 bp) | **+1,135.0 bp** |

- **Oracle (`ORCL`) AI Credit Premium vs. Broad `BBB`:** 5Y CDS **364.4 bp** vs. broad `BBB` OAS **121.0 bp** (**+243.4 bp** — pure idiosyncratic AI CapEx / downgrade premium) · 5Y Cash Bond **317.8 bp** (**+196.8 bp** vs. `BBB`) · 1W Idio Δ: **+7.9 bp** (CDS +7.9 bp vs BBB 0.0 bp)
- **CoreWeave (`CRWV`) Rating-Equivalent Check vs. Broad `B` / `CCC`:** 5Y CDS **1,153.3 bp** (**+756.3 bp** vs. `B` (397.0 bp) / **-190.7 bp** vs. `CCC` (1,344.0 bp) — **deep sub-IG (between B & CCC)**) · 5Y HoldCo Bond **1,048.9 bp** (**+651.9 bp** vs. `B`) · 1W Idio Δ: **-2.1 bp** (CDS -1.1 bp vs B +1.0 bp)
- **Hyperscaler Cash Bond vs. Broad `AA`:** Hyperscaler 5Y Avg **57.9 bp** vs. `AA` OAS **68.0 bp** (**-10.1 bp**) — confirms whether Big Tech funding tracks broad AA corporate beta.

### Credit Spread Trends — 5Y CDS & 5Y Cash Bond G-Spreads

![AI Credit Stress CDS & Bond Spread Trend](https://raw.githubusercontent.com/NELP00/daily-market-monitors/main/data/ai-credit-trend.svg)

### Credit-vs-Equity Divergence & Private-Credit / DC-REIT / Power Funding Tape

| Ticker | Role / Funding Channel | Price | 1W Equity | 1M Equity | YTD / 52W DD | vs 200-DMA | Short / RV | Credit / Funding Read |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | :--- |
| **`CRWV`** | CoreWeave (Neocloud Issuer) | $51.57 | -7.48% | **1.06%** | -27.98% / -62.70% | -37.80% | 26.67% / 0.4x | Aligned with 5Y CDS (1153.3 bp) |
| **`ORCL`** | Oracle (AI Cloud Issuer) | $111.04 | -5.75% | **1.66%** | -43.03% / -55.63% | -24.56% | 2.81% / 0.6x | Aligned with 5Y CDS (364.4 bp) |
| **`NBIS`** | Nebius (Watchlist Neocloud Read-Through) | $85.94 | -9.83% | **-17.08%** | 2.67% / -71.34% | -52.01% | 23.60% / 0.5x | **Funding multiple compression** (-52.0% vs 200D) |
| **`BE`** | Bloom Energy (Watchlist AI Power Offtaker) | $205.54 | -5.50% | **-9.54%** | 136.55% / -41.49% | -10.47% | 8.57% / 0.4x | **Funding multiple compression** (-10.5% vs 200D) |
| **`EROC`** | ERock, Inc. (Watchlist AI Power Offtaker) | $8.18 | -0.49% | **23.75%** | -59.30% / -60.48% | -25.57% | 56.69% / 0.5x | Equity outperforming (+23.8% 1M) despite wide neocloud CDS |
| **`OWL`** | Blue Owl Capital (Private Credit AI DC SPV Lender) | $9.14 | -3.59% | **-4.89%** | -38.82% / -43.44% | -6.43% | 13.99% / 0.5x | **Private-credit AI SPV stress** (52W DD `-43.4%`) |
| **`OBDC`** | Blue Owl Cap Corp (Private Credit BDC) | $10.28 | -2.19% | **-6.12%** | -17.08% / -19.41% | -5.88% | 2.81% / 1.7x | **BDC credit wide** (5Y 224 bp, +50 bp vs ARCC) |
| **`EQIX`** | Equinix (IG Data-Center REIT Funding) | $1049.22 | -1.20% | **3.89%** | 36.95% / -7.04% | 1.02% | 1.77% / 0.7x | IG DC-REIT cash bond tight (109 bp; vs 200D 1.02%) |
| **`DLR`** | Digital Realty (IG Data-Center REIT Funding) | $167.53 | -3.59% | **-1.41%** | 8.29% / -19.51% | -8.54% | 2.01% / 0.6x | **IG DC-REIT rate/funding drag** (YTD 8.29%) |
| **`CEG`** | Constellation Energy (AI Nuclear IPP) | $267.20 | -5.13% | **5.43%** | -24.36% / -29.41% | -1.71% | 3.49% / 0.4x | Cash bond tight (82 bp vs 200D -1.71%) |
| **`VST`** | Vistra (AI Power IPP) | $138.68 | -6.25% | **5.85%** | -14.04% / -24.04% | -5.74% | 2.70% / 0.5x | Cash bond tight (106 bp vs 200D -5.74%) |
| **`TLN`** | Talen Energy (AI Nuclear DC PPA) | $432.75 | -1.09% | **13.48%** | 15.45% / -3.83% | 22.09% | 9.00% / 0.7x | Cash bond tight (161 bp vs 200D 22.09%) |
| **`LQD`** | US IG Corporate | $101.57 | -1.42% | -1.24% | -7.82% / -9.26% | -4.34% | — / 0.8x | Broad IG Credit Beta — **Below 200D (-4.3%)** |
| **`HYG`** | US High Yield | $75.58 | -0.81% | -0.87% | -6.26% / -6.97% | -3.92% | — / 0.9x | Broad HY Credit Beta — **Below 200D (-3.9%)** |
| **`BKLN`** | Senior Lev Loans | $20.42 | -0.24% | -0.29% | -2.76% / -3.08% | -0.33% | — / 0.8x | Floating-Rate Leveraged Loan Market — Stable |
| **`BIZD`** | Private Credit BDCs | $11.71 | -3.14% | -4.56% | -17.42% / -20.15% | -6.99% | — / 1.5x | Private Credit / Direct Lending Health — **Stress (52W DD -20.1% / -7.0% vs 200D)** |

### Audited Balance-Sheet Leverage, Cash Burn & 12M Maturity Wall (SEC XBRL)

| Issuer (Filing) | Cash (Restr.) | Debt + Leases | 12M Debt Wall (Cash Cov) | Unrec. Purch. / RPO | YTD OCF / CapEx / Ann. FCF | EBIT / EBITDA Int. Cov |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| **CoreWeave** (`CRWV` 10-Q 2026-09-30) | $4.12B ($2.28B) | $66.85B (47.5D+19.4L) | $10.97B (**0.38x** ⚠️) | — / $132.30B | 9M $5.64B / $23.56B / **-23.89B** | 0.01x / 2.53x |
| **Oracle** (`ORCL` 10-Q 2026-11-30) | $33.88B ($2.60B) | $187.85B (134.8D+53.0L) | $9.92B (**3.41x**) | $62.20B / $638.00B | 6M $29.51B / $59.32B / **-59.63B** | 4.78x / 7.26x |

### Recent SEC Debt & Financing Filings (ORCL / CRWV — 30d)

| Date | Issuer | Form | Severity | Filing / Debt Signal |
| :--- | :--- | :--- | :--- | :--- |
| 2026-12-15 | **Oracle** (`ORCL`) | [10-Q](https://www.sec.gov/Archives/edgar/data/1341439/000119312526497485/0001193125-26-497485-index.htm) | `INFO` | Quarterly Report (Debt & Lease Footnotes) |
| 2026-12-14 | **CoreWeave** (`CRWV`) | [8-K](https://www.sec.gov/Archives/edgar/data/1769628/000176962826000496/0001769628-26-000496-index.htm) | **`HIGH`** | Item 1.01 (Material Credit / Financing Agreement); Item 2.03 (Direct Financial Obligation / Debt) |
| 2026-12-14 | **Oracle** (`ORCL`) | [8-K](https://www.sec.gov/Archives/edgar/data/1341439/000119312526495937/0001193125-26-495937-index.htm) | `MEDIUM` | Item 8.01 (Other Material Event) |
| 2026-12-09 | **CoreWeave** (`CRWV`) | [8-K](https://www.sec.gov/Archives/edgar/data/1769628/000176962826000490/0001769628-26-000490-index.htm) | `MEDIUM` | Item 8.01 (Other Material Event) |
| 2026-12-07 | **CoreWeave** (`CRWV`) | [424B2](https://www.sec.gov/Archives/edgar/data/1769628/000162828026077548/0001628280-26-077548-index.htm) | **`HIGH`** | Structured / Debt Prospectus Takedown |
| 2026-12-07 | **CoreWeave** (`CRWV`) | [424B2](https://www.sec.gov/Archives/edgar/data/1769628/000162828026077540/0001628280-26-077540-index.htm) | **`HIGH`** | Structured / Debt Prospectus Takedown |
| 2026-12-07 | **CoreWeave** (`CRWV`) | [S-3ASR](https://www.sec.gov/Archives/edgar/data/1769628/000162828026077535/0001628280-26-077535-index.htm) | **`HIGH`** | Automatic Shelf Registration (WKSI) |

### AI & Tech Credit Peer Comparison (5Y CDS)

| Issuer | Sector | 5Y CDS | 1W Change | 1M Change | Implied 5Y Default |
| :--- | :--- | ---: | ---: | ---: | ---: |
| **CoreWeave** (`CRWV`) | Neocloud | **1,153.3 bp** | -1.1 bp | -102.3 bp | 61.8% |
| **SoftBank** (`SFTBY`) | Stargate / AI HoldCo | **506.0 bp** | -15.8 bp | — | 34.4% |
| **Oracle** (`ORCL`) | AI Cloud / DB | **364.4 bp** | +7.9 bp | +8.7 bp | 26.2% |
| **Ford (Non-AI BBB-/BB+)** (`F`) | Non-AI Benchmark | **173.0 bp** | -0.8 bp | +4.3 bp | 13.4% |
| **Broadcom** (`AVGO`) | AI Semis | **171.5 bp** | +5.0 bp | — | 13.3% |
| **NVIDIA** (`NVDA`) | AI Semis | **131.1 bp** | +1.2 bp | — | 10.3% |
| **Meta** (`META`) | Hyperscaler | **108.5 bp** | +2.4 bp | -4.2 bp | 8.6% |
| **Alphabet** (`GOOG`) | Hyperscaler | **85.0 bp** | +1.1 bp | -6.3 bp | 6.8% |
| **Amazon** (`AMZN`) | Hyperscaler | **83.7 bp** | +0.6 bp | -7.7 bp | 6.7% |
| **Microsoft** (`MSFT`) | Hyperscaler | **43.9 bp** | +0.6 bp | -2.8 bp | 3.6% |

### Recent 7-Session Cash Bond Spread Tape (5Y G-Spread, bp)

| Date | CRWV | ORCL | META | AMZN | GOOG | MSFT | Hyperscaler Avg |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2026-12-31 | 1,048.9 bp | 317.8 bp | 91.3 bp | 60.6 bp | 51.0 bp | 28.9 bp | 57.9 bp |
| 2026-12-30 | 1,032.4 bp | 318.2 bp ⚠️ | 82.2 bp ⚠️ | 60.7 bp | 47.6 bp | 31.2 bp | 55.2 bp |
| 2026-12-29 | 1,018.4 bp | 277.2 bp ⚠️ | 57.2 bp ⚠️ | 61.7 bp | 48.6 bp | 30.2 bp | 55.4 bp |
| 2026-12-28 | 1,031.2 bp | 313.1 bp | 81.1 bp | 59.5 bp | 48.4 bp | 27.2 bp | 54.0 bp |
| 2026-12-24 | 1,019.1 bp | 311.1 bp | 81.1 bp | 59.2 bp | 47.2 bp | 29.1 bp | 54.1 bp |
| 2026-12-23 | 1,065.1 bp | 314.1 bp | 80.1 bp | 59.2 bp | 47.2 bp | 31.1 bp | 54.4 bp |
| 2026-12-22 | 1,067.1 bp | 308.1 bp | 75.1 bp | 60.2 bp | 49.2 bp | 32.1 bp | 54.1 bp |
_`⚠️` marks raw prints flagged as odd-lot spikes; `Hyperscaler Avg` averages the Winsorized 3D-median values on those dates._

### Recent 7-Session 5Y CDS Tape (bp)

| Date | CRWV | ORCL | Ford (Non-AI) | META | GOOG | AMZN | MSFT |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2026-12-31 | 1,153.3 bp | 364.4 bp | 173.0 bp | 108.5 bp | 85.0 bp | 83.7 bp | 43.9 bp |
| 2026-12-30 | — | 365.1 bp | 173.1 bp | 108.0 bp | 82.0 bp | 85.0 bp | — |
| 2026-12-29 | 1,158.8 bp | 357.5 bp | 172.9 bp | 107.1 bp | — | 83.3 bp | 43.6 bp |
| 2026-12-28 | 1,155.4 bp | 356.6 bp | 173.0 bp | 106.9 bp | 84.4 bp | 83.3 bp | 43.5 bp |
| 2026-12-24 | 1,154.4 bp | 356.5 bp | 173.8 bp | 106.1 bp | 83.9 bp | 83.1 bp | 43.3 bp |
| 2026-12-23 | 1,154.4 bp | 356.2 bp | 174.2 bp | 106.0 bp | 84.3 bp | 83.1 bp | 43.5 bp |
| 2026-12-22 | 1,156.1 bp | 355.2 bp | 174.9 bp | 105.1 bp | 84.9 bp | 83.4 bp | 43.3 bp |

### Cross-Monitor Macro & Collateral Backdrop

- **All-In Funding Rate Decomposition (2026-12-31):** 5Y UST **5.04%** (+18.0 bp 1W) · 10Y UST **5.21%** (+17.0 bp 1W) · 10Y Real **3.01%** · MOVE **88.64** (+3.60 1W) · Regime `REAL-RATE SHOCK (5%+ UST)` · Recession Odds **26.5%** · NFP **+84k** · ⚠️ **REAL-RATE REFI SQUEEZE**
- **Neocloud GPU Collateral Coverage (2027-01-01):** Settle B200 **$6.36/hr** (-3.3% settle) · Settle H100 **$3.21/hr** (+0.3% settle) · CRWV H100 **$8.07** (+151% vs settle) · Unit economics stable — spread moves reflect balance-sheet/hedging rather than GPU-rate collapse

### Portfolio Read-Across (`NBIS`, `EROC`, `BE`)

- **Neocloud vs. Hyperscaler Spread (`NBIS`):** `CRWV` trades at **1,153.3 bp** in 5Y CDS and **1,048.9 bp** in 5Y HoldCo cash bonds vs. hyperscalers at **44–108 bp** CDS (**57.9 bp** 5Y / **89.0 bp** 10Y bond avg). Stress remains concentrated in leveraged neocloud/private-credit balance sheets rather than core hyperscaler demand. Tightening in `CRWV` below **1,000 bp** and bond price > **88–90** removes neocloud multiple overhang.
- **AI Data Center & Power Offtakers (`BE`, `EROC`):** `ORCL` trades at **364.4 bp** in 5Y CDS (and **+191.4 bp** wider than non-AI BBB-/BB+ benchmark `Ford`) and **317.8 bp** 5Y / **357.8 bp** 10Y in cash bonds (`5s10s` slope **+40.0 bp** — positively sloped, multi-year CapEx overhang rather than immediate refi crisis) · Power IPP Avg **116.3 bp** · DC REIT Avg **93.5 bp**. Watch **300 bp** (normalization) vs. **400 bp** (acute fallen-angel stress) and track `OWL`/`OBDC`/`BIZD` (`OBDC − ARCC` **+50.5 bp**) for private-credit SPV funding capacity.

### Tauric Credit & Financing Risk Radar (`CRWV` & `ORCL`)

**CoreWeave (`CRWV`) Live Thesis (2026-12-31):** CoreWeave is the largest of the AI 'neocloud' operators and its story remains a collision between contracted demand and a balance sheet: third-quarter revenue rose 168.2% to $3.661 billion against a $132.50 billion backlog and 1.7 GW of active capacity, yet the company lost $709 million, or $1.27 per share, as net interest expense of $846 million exceeded operating income of $207 million, with fourth-quarter interest guided to $1.05 billion to $1.15 billion and $10.97 billion of principal due in 2027 against $4.23 billion of cash and $66.22 billion of debt. Recent financings — a $3 billion Jane Street stock-and-warrant sale at $60 per share and a $4.3 billion investment-grade delayed-draw term loan at about a 7.4% implied yield — are described by the company as securing funding through 2027, though a Dec. 30 report cites Bloomberg analyst estimates of about $46 billion of 2027 spending and more than $27 billion of cash burn, while five-year credit default swaps stood at nearly 1,300 basis points as of Dec. 16 versus near 380 basis points at Oracle. The same report questions Nvidia's backing of neoclouds, noting Nvidia has said it will rent chips directly to customers, which could turn it into a competitor. Shares closed at $53.82 with a market value of about $30.3 billion as of Dec. 30, versus a reported Wall Street median 12-month target of $90.

**CRWV Key Credit & Execution Risks:**
- The cost of insuring AI-related debt remains extreme: CoreWeave's five-year credit default swaps were reported above 1,400 bps at end-November and stood at nearly 1,300 basis points as of Dec. 16 versus near 380 basis points at Oracle, a comparison cited in InvestorPlace's Dec. 30 peak-signal checklist, which lists 10 of its 13 AI-bubble warning signals as lit, up from seven in its last published update, with its AI credit spreads widen signal triggered; one report says both spreads have since eased slightly from their peaks and that part of the demand is structural hedging driven by concentration and issuer-exposure limits rather than outright default bets, while a December 27 report put CoreWeave's CDS pricing at levels implying roughly a 60% chance of default within five years.
- SemiAnalysis said CoreWeave faces the heaviest debt load in the group, with about $11 billion due in 2027 and third-quarter net interest of $846 million exceeding operating income of $207 million — one report frames the quarter's interest as exceeding adjusted operating income of $379 million — while fourth-quarter interest is guided to $1.05 billion to $1.15 billion; CoreWeave holds $4.23 billion in cash against $66.22 billion of debt with trailing-year free cash flow of negative $20.42 billion, and does not expect adjusted profitability until 2028.
- Bernstein analysts estimated CoreWeave needs to raise $85 billion to fund its committed backlog, with $76 billion not covered by existing facilities, and Bloomberg Intelligence cut its 2027-2030 neocloud capital expenditure forecast by roughly 40% to $754.8 billion from $1.27 trillion, citing financing and permitting constraints; a Dec. 30 report notes CoreWeave's debt has more than tripled over the last year and, citing Bloomberg analyst estimates, expects it to spend about $46 billion and burn more than $27 billion in cash in 2027 alone.

**CRWV Upcoming Catalysts:**
- Fourth-quarter results, expected to be reported Thursday, March 4, 2027, including interest expense management expects for the quarter of $1.05 billion to $1.15 billion, against full-year 2026 revenue guidance of $13.0 billion to $13.3 billion.
- A broader chip export bill takes effect, giving the Commerce Department 60 days to issue licensing rules for cloud access to advanced chips.

**Oracle (`ORCL`) Live Thesis (2026-12-31):** Oracle enters the 2026-12-31 session after a quarter in which its AI build-out produced both of the sharpest growth figures and the sharpest balance-sheet strain in its recent history. Fiscal Q2 (ended Nov. 30) revenue rose 38% to $22.1 billion with Oracle Cloud Infrastructure revenue up 146% to $10 billion and $42 billion of new contracts signed, while capital spending of $30.8 billion drove free cash flow to negative $24.4 billion, total debt including leases to $187.9 billion and disclosed additional lease obligations to $263 billion. Credit markets have repriced that strain — five-year CDS spreads at record levels above 420 basis points, S&P one notch above speculative grade, and David Rosenberg calling Oracle the AI credit chain's most identifiable break risk. Shares closed at $113.42 on Dec. 30 for a market value of about $356.1 billion, down nearly 41% year-to-date, after The Information reported a $15.7 billion Broadcom financing facility for OpenAI's Jalapeño chips at a fixed 5.5%. The thesis lays out both the growth/funding evidence and the credit, concentration, legal and regulatory evidence without resolving them.

**ORCL Key Credit & Execution Risks:**
- Five-year credit default swaps for Oracle have reached record highs above 420 basis points, up 162% over the past year to 373 basis points as of mid-December, and S&P rates the company BBB-, one notch above speculative grade, while Moody's has a negative outlook; David Rosenberg, in a year-ahead outlook, identified Oracle as the single most identifiable risk in the AI credit chain — the weakest balance sheet in a tightly linked chain and the point most likely to break first — saying a downgrade to junk would be the largest index event in corporate-bond history, with Oracle at about 8.5% of the high-yield index and about $125 billion of its bonds potentially qualifying. (evidence published Dec. 17-30, 2026)
- Capital expenditures more than doubled year over year to $30.8 billion, producing negative free cash flow of $24.4 billion for the quarter and negative $29.8 billion across the first half of fiscal 2027, against a maintained fiscal 2027 capex plan of $90 billion to $95 billion; in the six months ended Nov. 30 Oracle spent $59.3 billion on capital expenditures, about twice the $29.5 billion it generated in cash from operations. (evidence published Dec. 14-31, 2026)
- Total debt including leases has reached $187.9 billion with quarterly interest expense up 45% year over year to $1.53 billion, $9.9 billion of borrowings maturing within a year, and a mandatory $13.3 billion refund of customer prepayments under a new U.S. export rule; Oracle also disclosed $263 billion in additional lease obligations as of Nov. 30, almost all associated with data centres. (evidence published Dec. 24-31, 2026)

**ORCL Upcoming Catalysts:**
- Oracle's fiscal third-quarter results, reported by management as the next quarterly update against guidance of 36%-40% revenue growth and roughly negative $5 billion of second-half free cash flow.
- Deadline for data centers to obtain U.S. authorization under new chip access rules, relevant to Oracle's remaining performance obligations and prepayment refunds.

### Recent AI Credit & Debt Headlines (<=30d)

- `Dec 10` `[RATING]` [Oracle's AI spending spree has Wall Street pricing its debt like junk: Chart of the Day](https://news.google.com/rss/articles/CBMi2gFBVV95cUxQRzZ3dHkyQVhwalU0R1hpMnFsVDBuY3phU0x4N3F2SzRfX0RjUkdGczVPWi1KdGVER0x3bzNIZ1JmV2pFYks5RERIVWxFTEJCYXF2LXhRY3FXMWh3MmpqbThqNXNMY2JJRXhFSTI3WEpRZDl2WG85UmM5TjZkdy1zejFQMFljTmhfTlhsS3huTUlGSEx4Vm1wOW90YVgzZWw3NTVoWHEzeTRZRGlxeDBDSmpTRmI3QnJqb1Bzd2hqZnFKcWIxTEh0bGVDdU9EemtKTTRNd2ZkeWFUQQ?oc=5) — _Yahoo Finance_
- `Dec 10` `[SPV / PRIVATE CREDIT]` [Blackstone, Apollo and Blue Owl expand private credit financing for AI](https://news.google.com/rss/articles/CBMinAFBVV95cUxPYUxBYXh1bjdnd1ZMeERxNTRpM0Z5RFV4M21VYkNXamZZVGtOeHFNOGdXcXhMVHZSejVPd1hiYnMtMHZMUjJVMDdZUG5EV1lrTnRhb1c5SnNTRVJHcDhpd3pueDQyT0hyLVAtVlRNbGpJdUs3QVZjSE9ic3c3TXNUc2Nqb1pESWFVdndTVXBKUk92VHBkY2xLdzFMcko?oc=5) — _Beinsure_
- `Dec 08` `[COUNTERPARTY / RPO]` [SoftBank’s Credit Risk Hits a 17-Year High as OpenAI Revenue Stalls](https://news.google.com/rss/articles/CBMimAFBVV95cUxPMDhLQ1A4RV9Ja0N1eVFpUFhRU3MwUkEycGxPNU53azVKdG9DUExyUC1oZGtHdHJqNHptYTNQZjJmMkdFX0FMdjhwdk5CcWlUT05uaFM5bVhsWFdhRWVRTzVHUHY2YnZqVkVSNlU5bDVnLUI4X05ublFLTDBkeURrRFliM0RsUEtSUEFpR0o2MmhQQ0E5SHpvSA?oc=5) — _Yahoo Finance_
- `Dec 07` `[COUNTERPARTY / RPO]` [SoftBank's Credit Risk Hits a 17-Year High. Is the OpenAI Bet Souring?](https://news.google.com/rss/articles/CBMimwFBVV95cUxOQWVaZDhxdkpVV0Q4eFQ0QVNhOG5CUXotQm83ejNadG9taWFJTjZlWElsREtDQzlyNmdvSm1hZWN0U2ZZaURQT2lrR3AwSzJ5QjRuQmxfTHFmMVNpQkZLOGMtMXRkM2hxODlLenVMRzNqQWRsSUlxZmRFZWotMXZpOFNaajRNNXBENGxxSGRLaFZJMFZSbHJpdzNnbw?oc=5) — _Yahoo Finance_
- `Dec 04` `[ISSUANCE]` [How the Biggest Financial Crisis Bond Villain Masterminded the AI Bubble](https://news.google.com/rss/articles/CBMingFBVV95cUxQaC1YdHE4UC02QWlvMUlXOGxzX0NuUG9EZF93UWFxYnlvWEJhWFBoUmJvSlFlT0ZYV1pBVjcyX3NVeE5vN2VvTWZ5NHVxeDh1VksyLWYzOWhGTkRTSEJ3T3RWWC1OWnRxR2t3RGg2ck5EMjE1Zk9zYVI5R0tHcTFxc0prLW1USU1ncVFHendMWUVHYnA0Yy1IRGd6dGFrUQ?oc=5) — _The American Prospect_
- `Dec 03` `[CDS / SPREADS]` [Oracle’s Credit Default Swap Spreads Hit Record Highs. What It Means for ORCL Stock.](https://news.google.com/rss/articles/CBMioAFBVV95cUxOMmh2Ul93Y3lpTG9UYUd6cUVwb3RISlRUZjVOMS1KU2ZTdHJyR2FmcWlZRmpPSHhPcGMwZ1h6dkZxcEhabVFUR1hSODJ5MW85cThDYWd4N2plSDMySE1MbE16N1ZXdWFXVERHMjZHMXpSeUlXOEVTNlhrbE1KUGZiT3ZRTmVtSTYxd2FOQ0RiZ1dlVnVkREJsRlhtdXNvWC0z?oc=5) — _Yahoo Finance_

### Feed Provenance & Health
| Feed | Status | As Of | Detail / Reason | Retryable |
| :--- | :--- | :--- | :--- | :--- |
| Gloom Data (`5Y CDS`) | `OK` | 2026-12-31 | 7/7 core, 10/10 total (EOD JSON-LD; trades unrep.) | — |
| FINRA TRACE (`Cash Bonds`) | `DEGRADED` | 2026-12-31 | 6/6 5Y benchmarks + 8/8 ecosystem · 1 odd-lot Winsorized | no |
| U.S. Treasury (`Par Curve`) | `OK` | 2026-12-31 | interpolated G-spreads | — |
| Finviz (`Credit-Equity Tape`) | `OK` | live | 16/16 tickers | — |
| SEC EDGAR (`ORCL / CRWV Debt`) | `OK` | 2026-12-15 | 7 debt/financing filings (30d) | — |
| SEC XBRL (`ORCL / CRWV Balance Sheet`) | `OK` | 2026-11-30 | CRWV $67B / ORCL $188B | — |
| Local CSV (`fedwatch-history.csv`) | `OK` | 2026-12-31 | 5Y 5.04% / 10Y 5.21% / Real 3.01% | — |
| Local CSV (`gpu-rent-history.csv`) | `OK` | 2027-01-01 | B200 $6.36 / H100 $3.21 | — |
| Tauric (`Corporate OAS Ladder`) | `OK` | 2026-12-30 | BBB 121bp / B 397bp / CCC 1344bp / csv hist | — |
| Tauric (`CRWV Thesis`) | `OK` | 2026-12-31 | 6 risks / 4 catalysts | — |
| Tauric (`ORCL Thesis`) | `OK` | 2026-12-31 | 6 risks / 4 catalysts | — |
| Google News (`Credit RSS`) | `OK` | <=30d window | 6 headlines | — |

### Coverage Boundary — What Free Public Data Cannot Observe
- **Bilateral Private-Credit / GPU-Backed SPV Debt & Covenants (Invisible):** A large share of neocloud and AI data-center financing sits in private direct-lending facilities, GPU-collateralized SPVs, and lease guarantees whose pricing, LTV triggers, and covenant waivers never print on FINRA TRACE or public CDS tapes (public BDC bonds `OBDC`/`ARCC` only proxy balance-sheet sentiment, not SPV loan-level marks).
- **Single-Name CDS Dealer Depth, Executable Upfront Points & DTCC Net Notional (Proxied):** Gloom 5Y CDS marks are indicative composites and free JSON-LD pages omit trade counts / multi-day history; `CRWV` upfront points shown here are an analytical ISDA `500 bp`-coupon approximation rather than executable dealer quotes, and DTCC net notional positioning requires Markit/S&P Global or Bloomberg.
- **TRACE Trade Direction, Block-Size Caps & Odd-Lot Noise (Partial):** Public FINRA TRACE caps reported block size (`$5M+` IG / `$1M+` HY), omits dealer-vs-customer buy/sell direction, and omits intraday new-issue concessions (mitigated here via all-tenor 3D-median Winsorization, not eliminated).
- **Revolver Utilization, Off-Balance-Sheet Leases & Rating Triggers (Quarterly Lag; T+0 SEC + XBRL Active):** While T+0 SEC EDGAR `8-K` (Items `1.01`/`2.03`/`2.04`/`3.02`), `424B2`/`424B5` filings, and audited XBRL debt/leases/12M maturities are actively scanned in this run, intramonth revolver draws, private vendor-financing terms, and S&P/Moody's downgrade triggers still surface only in footnotes and private agency notes.
- **Active Optional Enrichment (`TAURIC_API_KEY`):** This run includes broad US Corporate OAS (`AAA`–`CCC`) & `CRWV`/`ORCL` issuer risk radars via Tauric API; private SPV pricing, executable CDS bid/ask, and uncapped institutional TRACE prints still require Markit/Bloomberg/PitchBook LCD.

---
_Generated at 2027-01-01 09:41 UTC · Sources: [Gloom Data](https://gloom.sh/credit/oracle-cds) (5Y CDS: ORCL, CRWV, F, META, GOOG, AMZN, MSFT, SFTBY, NVDA, AVGO), [FINRA TRACE](https://www.finra.org/finra-data/fixed-income/corp-and-agency) (2Y/3.5Y/5Y/10Y, Conv, Power IPP, DC REIT & BDC cash bonds), [U.S. Treasury](https://home.treasury.gov/resource-center/data-chart-center/interest-rates/TextView?type=daily_treasury_yield_curve) (par yield curve), Finviz (Credit-Equity & Short-Float/SPV/Power tape), [SEC EDGAR](https://www.sec.gov/edgar) (T+0 debt/shelf filings & audited XBRL balance sheets), Local FedWatch/GPU CSVs, Tauric API (optional corporate OAS ladder/history, MOVE & issuer theses), Google News RSS._
