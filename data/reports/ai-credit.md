## AI Credit Stress Daily Monitor — 2026-12-30 19:12 HKT

> **Stress Regime: `ELEVATED`** — Credit spreads remain elevated vs. 2025 norms (ORCL 300–400 bp / CRWV 1,000–1,300 bp); watch for break < 300 / < 1,000 bp. **Idiosyncratic AI Premium:** `ORCL − Ford` **+184.6 bp** (vs. non-AI BBB-/BB+ 172.9 bp) · `CRWV − ORCL` **+801.3 bp** · `OBDC − ARCC` **+69.4 bp**.

### AI Credit Stress Scorecard & PM Desk Directive

> **Credit Scorecard: `-7` (`8/8` signals) · PM Directive: `DEFENSIVE / CUT LEVERAGED AI BETA`**
> **Transmission Stage:** `CONTAINED TO NEOCLOUD / SPV`
> **Hysteresis / Confirmation:** `INITIAL (no prior history)`

**Desk Alerts:**
- **AUDITED 12M DEBT WALL:** `CRWV` has $11.0B debt due in 12M vs $4.1B unrestricted cash (0.38x cov).
- **PRIVATE-CREDIT SPV STRESS:** `OWL`/`OBDC`/`BIZD` signaling tighter non-bank AI DC funding capacity.
- **CREDIT–EQUITY DIVERGENCE:** `CRWV` equity `+18.4%` 1M while 5Y HoldCo bond stays at **82.34**.
- **ALL-IN REFI SQUEEZE:** Elevated UST/real yields compounding AI credit spreads.
- **SEC DEBT/SUPPLY RADAR:** `CRWV` filed `424B2` (Structured / Debt Prospectus Takedown) on 2026-12-07.

| Signal Pillar | Score | Telemetry Read |
| :--- | ---: | :--- |
| 1. Core 5Y CDS Regime | `-1` | Structurally elevated (ORCL 357.5 bp / CRWV 1,158.8 bp) |
| 2. Hyperscaler IG Contagion | `+1` | Hyperscaler 5Y avg 55.5 bp (contained < 60 bp) |
| 3. Idiosyncratic AI Premium | `-1` | Wide idiosyncratic AI premium (ORCL−F +184.6 bp; ORCL−BBB +236.5 bp) |
| 4. Curve & Refi Wall | `-1` | CRWV 12M debt wall $11.0B vs cash $4.1B (0.38x XBRL coverage); cash curves sloped (ORCL 5s10s +45.8 bp) |
| 5. CDS–Bond Excess Basis | `-1` | Heavy synthetic hedging demand (CRWV basis +116.7 bp, ORCL +23.0 bp) |
| 6. SPV & Equity Divergence | `-2` | Private-credit SPV stress (OBDC 241bp, OBDC−ARCC +69bp, OWL 52W DD -41.2%); CRWV equity bounce (+18.4% 1M) vs distressed bond (82.34) |
| 7. Rates & GPU Collateral | `-1` | Real-rate squeeze (10Y 5.07% / Real 2.89%) |
| 8. SEC Debt & Supply Radar | `-1` | 2 active 30d distress/supply filing(s) (latest: CRWV 424B2 on 2026-12-07) |

**Tiered AI Datacenter & Power Transmission:**
| Credit Tier | Representative Names | Live Anchor | Status | Sizing Implication |
| :--- | :--- | :--- | :--- | :--- |
| **Tier 1 · Hyperscalers & Grid Equip** | `MSFT`, `GOOG`, `AMZN`, `META`, `GEV` | Hyp 5Y Avg **55.5 bp** · GEV **47.6 bp** | `CONTAINED` | Core funding intact (< 70 bp); maintain quality infra weights |
| **Tier 2 · AI Power IPPs & IG DC REITs** | `CEG`, `VST`, `TLN`, `EQIX`, `DLR` (`BE`/`EROC`) | Power IPP Avg 116 bp · DC REIT Avg 92 bp | `CONTAINED` | Upgrade watch if IPPs > 175 bp or DC REITs > 165 bp |
| **Tier 3 · Fallen-Angel, SPV & Neoclouds** | `ORCL`, `CRWV`, `OWL`/`OBDC` (`NBIS`) | ORCL 358 bp · CRWV 1159 bp · OBDC−ARCC +69 bp | `ELEVATED` | Cap levered adds until `CRWV` < 1,000 bp (px > 88) & `ORCL` < 300 bp |

### Core AI Credit Barometers (5-Year CDS)

| Issuer | Latest 5Y CDS | 1D Change | 1W Change | 1M / 60D Pctl | Implied 5Y Default* | Latest Print & Liquidity |
| :--- | ---: | ---: | ---: | ---: | ---: | :--- |
| **Oracle (`ORCL`)** | **357.5 bp** | +0.9 bp | **+2.3 bp** | -3.4 bp (30%ile) [24d] | **25.8%** | 2026-12-29 · EOD Settle _(trades unrep.)_ |
| **CoreWeave (`CRWV`)** | **1,158.8 bp** | +3.4 bp | **+2.7 bp** | -169.6 bp (17%ile) [24d] | **61.9%** (20% rec: 51.5%; ~19.1 / 20%r ~21.1 pts upf) | 2026-12-29 · EOD Settle _(trades unrep.)_ |
| **Ford (`F` — Non-AI BBB-/BB+)** | **172.9 bp** | -0.1 bp | **-2.0 bp** | +1.9 bp (48%ile) [24d] | 13.4% | 2026-12-29 · EOD Settle _(trades unrep.)_ |

_*Implied 5Y default assumes 40% recovery (IG convention); `CRWV` HoldCo 144A notes sit structurally subordinated behind GPU-SPV project debt, so 20% recovery and an analytical ISDA `500 bp`-coupon upfront points approximation (live 5Y UST disc `4.89%`, showing 40%r / 20%r; not an executable dealer quote) are also shown. `1D`/`1W`/`1M` & `60D Pctl` are computed deterministically from daily CDS history (`[Nd]` shown when sample < 50 sessions). Liquidity tiers: `LIQUID` (`>=10` 5D trades), `THIN` (`1–9`), `ILLIQUID` (`0`); `Mark` flags `0` DTCC/SDR trades on the latest session._

### Cash Corporate Bond Spreads & Credit Curve (FINRA TRACE vs. U.S. Treasury)

| Issuer | Rating | ~5Y Benchmark | Price | YTM | 5Y G-Spread (3D Med) | 1W Chg | Excess Basis* | 10Y G-Spread | 5s10s Slope |
| :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **CoreWeave** (`CRWV`) | B1 / B | 9.75% Oct '31 (144A HoldCo Unsec) | 82.34 | 15.07% | **1,018.6 bp** (1,019) | -48.5 bp | +116.7 bp | — | — |
| **Oracle** (`ORCL`) | Baa2 / BBB- | 7.45% Nov '31 (Sr Unsec) | 97.63 | 7.66% | **277.7 bp** (311) ⚠️ | +3.0 bp | +23.0 bp | 356.9 bp | +45.8 bp |
| **Meta** (`META`) | Aa3 / AA- | 5.85% Nov '31 | 100.61 | 5.46% | **57.6 bp** (81) ⚠️ | +6.0 bp | +2.6 bp | 129.7 bp | +48.7 bp |
| **Amazon** (`AMZN`) | A1 / AA | 4.80% Jul '31 | 97.23 | 5.50% | **61.9 bp** (59) | +1.7 bp | -2.0 bp | 68.2 bp | +6.3 bp |
| **Alphabet** (`GOOG`) | Aa2 / AA+ | 4.875% Aug '31 | 97.90 | 5.37% | **48.8 bp** (48) | -0.4 bp | +9.8 bp | 77.9 bp | +29.2 bp |
| **Microsoft** (`MSFT`) | Aaa / AAA | 5.20% Nov '31 | 100.00 | 5.19% | **30.5 bp** (29) | -1.6 bp | -10.3 bp | 49.5 bp | +19.1 bp |
| **Hyperscaler Avg (4)** | Aa/AA | META/AMZN/GOOG/MSFT | — | 5.38% | **55.5 bp** | +1.4 bp | 0.0 bp (raw +23.5 bp) | 81.3 bp | +25.8 bp |

**Front-End Maturity Wall (`2Y–3.5Y`) & CoreWeave Convertible Check:**
| Instrument | Issue | Price | YTM | G-Spread | Curve / Distress Read |
| :--- | :--- | ---: | ---: | ---: | :--- |
| **`ORCL` Front-End** | 4.80% Aug '28 (~2Y) | **96.91** | 6.88% | **207.2 bp** | +103.9 bp to 5Y (Steep / No near-term wall) |
| **`CRWV` Front-End** | 9.25% Jun '30 (144A ~3.5Y) | **87.37** | 13.96% | **909.7 bp** | +108.9 bp to 5Y (Steep bond curve — **BUT $10.97B 12M debt wall vs $4.12B cash (XBRL)**) |
| **`CRWV` Convertible** | 1.75% Dec '31 Conv | **78.50** | 6.99% | Option-adj* | Busted / credit-sensitive convert (<85; -3.84 pts vs 9.75% straight; straight-bond floor ~54.8 (+23.7 pts eq-opt)) — embedded equity option distorts raw G-spread |

_TRACE EOD print: **2026-12-29** (UST curve: 2026-12-29). *Excess Basis = issuer `(5Y CDS − Winsorized 5Y G-Spread)` minus Hyperscaler Avg raw basis (+23.5 bp), stripping out the ~25–30 bp UST–SOFR swap-spread offset. CDS–bond alignment lag: `1d` (`<=2d` tolerance). Raw basis matched on `4/4` hyperscalers. `⚠️` flags single-day TRACE odd-lot spikes (`>20 bp` IG / `>75 bp` HY) across all tenors; `1W Chg`, `5s10s`, front-end slopes, Hyperscaler Avg, and regime checks use the Winsorized `(3D Med)` when flagged. `CRWV` 1.75% Conv raw G-spread is marked `Option-adj*` because low coupon + equity-call value are not comparable to straight HoldCo spreads. 10Y benchmarks: `ORCL` 8.00% Feb '37, `META` 6.55% Nov '36, `AMZN` 5.30% Jul '36, `GOOG` 5.45% Aug '36, `MSFT` 5.55% Nov '36._

### AI Power, Data-Center REIT & Private-Credit BDC Cash Spreads (FINRA TRACE)

| Issuer | Segment | Rating | Benchmark | Price | YTM | G-Spread (3D Med) | 1W Chg | Last Print |
| :--- | :--- | :--- | :--- | ---: | ---: | ---: | ---: | :--- |
| **GE Vernova** (`GEV`) | AI Power Equip | BBB | 4.25% Feb '31 | 95.94 | 5.35% | **47.6 bp** (48) | -0.9 bp | 2026-12-29 |
| **Constellation Energy** (`CEG`) | AI Nuclear IPP | Baa1 / BBB+ | 5.00% Feb '31 | 97.45 | 5.71% | **83.1 bp** (83) | +0.7 bp | 2026-12-29 |
| **Vistra** (`VST`) | AI Power IPP | Ba1 / BBB- | 5.00% Apr '31 | 96.37 | 5.96% | **108.1 bp** (104) | +5.8 bp | 2026-12-29 |
| **Talen Energy** (`TLN`) | AI Nuclear HY | B1 / B+ | 6.125% May '31 | 98.77 | 6.45% | **157.1 bp** (157) | -6.2 bp | 2026-12-29 |
| **Equinix** (`EQIX`) | IG DC REIT | Baa1 / BBB+ | 3.90% Apr '32 | 90.52 | 5.98% | **107.7 bp** (109) | -6.4 bp | 2026-12-29 |
| **Digital Realty** (`DLR`) | IG DC REIT | Baa1 / BBB+ | 3.60% Jul '29 | 95.34 | 5.62% | **76.7 bp** (77) | +0.7 bp | 2026-12-29 |
| **Blue Owl Cap Corp** (`OBDC`) | Private Credit BDC | Baa2 / BBB- | 6.30% Aug '31 | 96.11 | 7.30% | **241.5 bp** (239) | +2.3 bp | 2026-12-29 |
| **Ares Capital** (`ARCC`) | Private Credit BDC | Baa2 / BBB | 5.50% Sep '30 | 96.60 | 6.59% | **172.0 bp** (172) | +2.4 bp | 2026-12-29 |

- **AI Power IPP Avg (`CEG`/`VST`/`TLN`):** 116.1 bp · **IG DC REIT Avg (`EQIX`/`DLR`):** 92.2 bp · **`OBDC − ARCC` (Blue Owl vs. Ares BDC):** **+69.4 bp** (**private-credit AI SPV stress premium**)

### Broad Corporate OAS Ladder & AI Credit Premium (Tauric)

| Index | AAA | AA | A | BBB | BB | B | CCC | CCC − BB Decomp |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **US Corp OAS (`2026-12-28`)** | 46.0 bp | 68.0 bp (1W: 0.0 bp) | 79.0 bp | **121.0 bp** (1W: 0.0 bp) | 205.0 bp | **393.0 bp** (1W: -6.0 bp) | **1,339.0 bp** (1W: -3.0 bp) | **+1,134.0 bp** |

- **Oracle (`ORCL`) AI Credit Premium vs. Broad `BBB`:** 5Y CDS **357.5 bp** vs. broad `BBB` OAS **121.0 bp** (**+236.5 bp** — pure idiosyncratic AI CapEx / downgrade premium) · 5Y Cash Bond **311.1 bp** (**+190.1 bp** vs. `BBB`) · 1W Idio Δ: **+2.3 bp** (CDS +2.3 bp vs BBB 0.0 bp)
- **CoreWeave (`CRWV`) Rating-Equivalent Check vs. Broad `B` / `CCC`:** 5Y CDS **1,158.8 bp** (**+765.8 bp** vs. `B` (393.0 bp) / **-180.2 bp** vs. `CCC` (1,339.0 bp) — **deep sub-IG (between B & CCC)**) · 5Y HoldCo Bond **1,018.6 bp** (**+625.6 bp** vs. `B`) · 1W Idio Δ: **+8.7 bp** (CDS +2.7 bp vs B -6.0 bp)
- **Hyperscaler Cash Bond vs. Broad `AA`:** Hyperscaler 5Y Avg **55.5 bp** vs. `AA` OAS **68.0 bp** (**-12.5 bp**) — confirms whether Big Tech funding tracks broad AA corporate beta.

### Credit Spread Trends — 5Y CDS & 5Y Cash Bond G-Spreads

![AI Credit Stress CDS & Bond Spread Trend](https://raw.githubusercontent.com/NELP00/daily-market-monitors/main/data/ai-credit-trend.svg)

### Credit-vs-Equity Divergence & Private-Credit / DC-REIT / Power Funding Tape

| Ticker | Role / Funding Channel | Price | 1W Equity | 1M Equity | YTD / 52W DD | vs 200-DMA | Short / RV | Credit / Funding Read |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | :--- |
| **`CRWV`** | CoreWeave (Neocloud Issuer) | $56.81 | 8.69% | **18.45%** | -20.67% / -58.91% | -31.62% | 26.67% / 0.2x | **SHORT-SQUEEZE DIVERGENCE:** Equity `+18.4%` 1M (SI `26.7%`) while HoldCo bond stays distressed at **82.34** — fade until bond clears 88–90. |
| **`ORCL`** | Oracle (AI Cloud Issuer) | $115.81 | -1.91% | **4.86%** | -40.58% / -53.72% | -21.45% | 2.81% / 0.1x | Aligned with 5Y CDS (357.5 bp) |
| **`NBIS`** | Nebius (Watchlist Neocloud Read-Through) | $91.79 | -1.33% | **-3.71%** | 9.66% / -69.39% | -48.79% | 23.60% / 0.1x | **Funding multiple compression** (-48.8% vs 200D) |
| **`BE`** | Bloom Energy (Watchlist AI Power Offtaker) | $210.91 | 1.88% | **9.61%** | 142.73% / -39.96% | -8.04% | 8.57% / 0.1x | Tracking AI infra beta (SI 8.6%) |
| **`EROC`** | ERock, Inc. (Watchlist AI Power Offtaker) | $8.39 | 3.45% | **56.24%** | -58.26% / -59.47% | -23.94% | 56.69% / 0.0x | Equity outperforming (+56.2% 1M) despite wide neocloud CDS |
| **`OWL`** | Blue Owl Capital (Private Credit AI DC SPV Lender) | $9.50 | 0.00% | **-0.94%** | -36.41% / -41.21% | -2.76% | 13.99% / 0.0x | **Private-credit AI SPV stress** (52W DD `-41.2%`) |
| **`OBDC`** | Blue Owl Cap Corp (Private Credit BDC) | $10.72 | 2.39% | **-3.07%** | -13.53% / -16.29% | -1.93% | 2.81% / 0.0x | **BDC credit wide** (5Y 241 bp, +69 bp vs ARCC) |
| **`EQIX`** | Equinix (IG Data-Center REIT Funding) | $1069.40 | 1.42% | **8.76%** | 39.58% / -5.25% | 2.99% | 1.77% / 0.0x | IG DC-REIT cash bond tight (108 bp; vs 200D 2.99%) |
| **`DLR`** | Digital Realty (IG Data-Center REIT Funding) | $171.59 | -0.48% | **2.65%** | 10.91% / -17.56% | -6.39% | 2.01% / 0.0x | **IG DC-REIT rate/funding drag** (YTD 10.91%) |
| **`CEG`** | Constellation Energy (AI Nuclear IPP) | $278.11 | -0.61% | **16.02%** | -21.28% / -26.52% | 2.21% | 3.49% / 0.0x | Cash bond tight (83 bp vs 200D 2.21%) |
| **`VST`** | Vistra (AI Power IPP) | $146.85 | -0.92% | **15.75%** | -8.98% / -19.56% | -0.29% | 2.70% / 0.0x | Cash bond tight (108 bp vs 200D -0.29%) |
| **`TLN`** | Talen Energy (AI Nuclear DC PPA) | $445.00 | 5.58% | **19.50%** | 18.72% / -1.08% | 25.72% | 9.00% / 0.0x | Cash bond tight (157 bp vs 200D 25.72%) |
| **`LQD`** | US IG Corporate | $102.78 | -0.18% | -1.17% | -6.72% / -8.17% | -3.26% | — / 0.0x | Broad IG Credit Beta — **Below 200D (-3.3%)** |
| **`HYG`** | US High Yield | $76.28 | 0.16% | -0.43% | -5.40% / -6.11% | -3.08% | — / 0.0x | Broad HY Credit Beta — **Below 200D (-3.1%)** |
| **`BKLN`** | Senior Lev Loans | $20.46 | 0.05% | 0.15% | -2.57% / -2.90% | -0.14% | — / 0.0x | Floating-Rate Leveraged Loan Market — Stable |
| **`BIZD`** | Private Credit BDCs | $11.84 | -1.66% | -5.20% | -16.50% / -19.26% | -6.04% | — / 0.0x | Private Credit / Direct Lending Health — **Stress (52W DD -19.3% / -6.0% vs 200D)** |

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
| **CoreWeave** (`CRWV`) | Neocloud | **1,158.8 bp** | +2.7 bp | -169.6 bp | 61.9% |
| **SoftBank** (`SFTBY`) | Stargate / AI HoldCo | **506.0 bp** | -15.8 bp | — | 34.4% |
| **Oracle** (`ORCL`) | AI Cloud / DB | **357.5 bp** | +2.3 bp | -3.4 bp | 25.8% |
| **Ford (Non-AI BBB-/BB+)** (`F`) | Non-AI Benchmark | **172.9 bp** | -2.0 bp | +1.9 bp | 13.4% |
| **Broadcom** (`AVGO`) | AI Semis | **167.5 bp** | +1.0 bp | — | 13.0% |
| **NVIDIA** (`NVDA`) | AI Semis | **129.9 bp** | 0.0 bp | — | 10.3% |
| **Meta** (`META`) | Hyperscaler | **107.1 bp** | +2.0 bp | -8.0 bp | 8.5% |
| **Amazon** (`AMZN`) | Hyperscaler | **83.3 bp** | -0.1 bp | -9.0 bp | 6.7% |
| **Alphabet** (`GOOG`) | Hyperscaler | **82.0 bp** | -2.3 bp | -10.2 bp | 6.6% |
| **Microsoft** (`MSFT`) | Hyperscaler | **43.6 bp** | +0.3 bp | -4.2 bp | 3.6% |

### Recent 7-Session Cash Bond Spread Tape (5Y G-Spread, bp)

| Date | CRWV | ORCL | META | AMZN | GOOG | MSFT | Hyperscaler Avg |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2026-12-29 | 1,018.6 bp | 277.7 bp ⚠️ | 57.6 bp ⚠️ | 61.9 bp | 48.8 bp | 30.5 bp | 55.5 bp |
| 2026-12-28 | 1,031.2 bp | 313.1 bp | 81.1 bp | 59.5 bp | 48.4 bp | 27.2 bp | 54.0 bp |
| 2026-12-24 | 1,019.1 bp | 311.1 bp | 81.1 bp | 59.2 bp | 47.2 bp | 29.1 bp | 54.1 bp |
| 2026-12-23 | 1,065.1 bp | 314.1 bp | 80.1 bp | 59.2 bp | 47.2 bp | 31.1 bp | 54.4 bp |
| 2026-12-22 | 1,067.1 bp | 308.1 bp | 75.1 bp | 60.2 bp | 49.2 bp | 32.1 bp | 54.1 bp |
| 2026-12-21 | 1,056.0 bp | 294.0 bp | 61.0 bp | 63.0 bp | 52.0 bp | 32.0 bp | 52.0 bp |
| 2026-12-18 | 1,086.0 bp | 307.0 bp | 68.0 bp ⚠️ | 61.0 bp | 48.0 bp | 31.0 bp | 57.8 bp |
_`⚠️` marks raw prints flagged as odd-lot spikes; `Hyperscaler Avg` averages the Winsorized 3D-median values on those dates._

### Recent 7-Session 5Y CDS Tape (bp)

| Date | CRWV | ORCL | Ford (Non-AI) | META | GOOG | AMZN | MSFT |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2026-12-30 | — | — | — | — | 82.0 bp | — | — |
| 2026-12-29 | 1,158.8 bp | 357.5 bp | 172.9 bp | 107.1 bp | — | 83.3 bp | 43.6 bp |
| 2026-12-28 | 1,155.4 bp | 356.6 bp | 173.0 bp | 106.9 bp | 84.4 bp | 83.3 bp | 43.5 bp |
| 2026-12-24 | 1,154.4 bp | 356.5 bp | 173.8 bp | 106.1 bp | 83.9 bp | 83.1 bp | 43.3 bp |
| 2026-12-23 | 1,154.4 bp | 356.2 bp | 174.2 bp | 106.0 bp | 84.3 bp | 83.1 bp | 43.5 bp |
| 2026-12-22 | 1,156.1 bp | 355.2 bp | 174.9 bp | 105.1 bp | 84.9 bp | 83.4 bp | 43.3 bp |
| 2026-12-21 | 1,164.4 bp | 352.2 bp | 175.2 bp | 104.7 bp | 84.8 bp | 83.7 bp | 43.4 bp |

### Cross-Monitor Macro & Collateral Backdrop

- **All-In Funding Rate Decomposition (2026-12-29):** 5Y UST **4.89%** (+3.0 bp 1W) · 10Y UST **5.07%** (+5.0 bp 1W) · 10Y Real **2.89%** · MOVE **89.14** (+2.20 1W) · Regime `REAL-RATE SHOCK (5%+ UST)` · ⚠️ **REAL-RATE REFI SQUEEZE**
- **Neocloud GPU Collateral Coverage (2026-12-30):** Settle B200 **$6.53/hr** (+7.4% idx MoM) · Settle H100 **$3.21/hr** (+7.6% idx MoM) · CRWV H100 **$8.07** (+151% vs settle) · Market index trend constructive (settle history <5d; using `gpu-market-index.csv` fallback)

### Portfolio Read-Across (`NBIS`, `EROC`, `BE`)

- **Neocloud vs. Hyperscaler Spread (`NBIS`):** `CRWV` trades at **1,158.8 bp** in 5Y CDS and **1,018.6 bp** in 5Y HoldCo cash bonds vs. hyperscalers at **44–107 bp** CDS (**55.5 bp** 5Y / **81.3 bp** 10Y bond avg). Stress remains concentrated in leveraged neocloud/private-credit balance sheets rather than core hyperscaler demand. Tightening in `CRWV` below **1,000 bp** and bond price > **88–90** removes neocloud multiple overhang.
- **AI Data Center & Power Offtakers (`BE`, `EROC`):** `ORCL` trades at **357.5 bp** in 5Y CDS (and **+184.6 bp** wider than non-AI BBB-/BB+ benchmark `Ford`) and **311.1 bp** 5Y / **356.9 bp** 10Y in cash bonds (`5s10s` slope **+45.8 bp** — positively sloped, multi-year CapEx overhang rather than immediate refi crisis) · Power IPP Avg **116.1 bp** · DC REIT Avg **92.2 bp**. Watch **300 bp** (normalization) vs. **400 bp** (acute fallen-angel stress) and track `OWL`/`OBDC`/`BIZD` (`OBDC − ARCC` **+69.4 bp**) for private-credit SPV funding capacity.

### Tauric Credit & Financing Risk Radar (`CRWV` & `ORCL`)

**CoreWeave (`CRWV`) Live Thesis (2026-12-30):** CoreWeave is the largest of the AI 'neocloud' operators and its story remains a collision between contracted demand and a balance sheet: third-quarter revenue rose 168.2% to $3.661 billion against a $132.50 billion backlog and 1.7 GW of active capacity, yet the company lost $709 million, or $1.27 per share, as net interest expense of $846 million exceeded operating income of $207 million, with fourth-quarter interest guided to $1.05 billion to $1.15 billion and $10.97 billion of principal due in 2027 against $4.23 billion of cash and $66.22 billion of debt. Recent financings — a $3 billion Jane Street stock-and-warrant sale at $60 per share and a $4.3 billion investment-grade delayed-draw term loan at about a 7.4% implied yield — are described by the company as securing funding through 2027, while five-year credit default swaps were reported above 1,400 bps. A report that OpenAI is behind its own targets and burned $13.5 billion last quarter drove a 5.6% premarket drop on Dec. 28 that shares reversed to close up 1.3% at $57.79; the stock is down 19.3% in 2026 and 68.5% below its June 20, 2025 record close, and stood at $56.46 with a market value of about $31.8 billion as of Dec. 29, versus a reported Wall Street median 12-month target of $90.

**CRWV Key Credit & Execution Risks:**
- The cost of insuring AI-related debt has hit fresh highs in recent weeks: CoreWeave's five-year credit default swaps were reported above 1,400 bps at end-November, and Oracle's topped 420 bps in December for the first time; one report says both have since eased slightly from their peaks and that part of the demand is structural hedging driven by concentration and issuer-exposure limits rather than outright default bets, while a December 27 report put CoreWeave's CDS pricing at levels implying roughly a 60% chance of default within five years.
- SemiAnalysis said CoreWeave faces the heaviest debt load in the group, with about $11 billion due in 2027 and third-quarter net interest of $846 million exceeding operating income of $207 million — one report frames the quarter's interest as exceeding adjusted operating income of $379 million — while fourth-quarter interest is guided to $1.05 billion to $1.15 billion; CoreWeave holds $4.23 billion in cash against $66.22 billion of debt with trailing-year free cash flow of negative $20.42 billion, and does not expect adjusted profitability until 2028.
- Bernstein analysts estimated CoreWeave needs to raise $85 billion to fund its committed backlog, with $76 billion not covered by existing facilities, and Bloomberg Intelligence cut its 2027-2030 neocloud capital expenditure forecast by roughly 40% to $754.8 billion from $1.27 trillion, citing financing and permitting constraints.

**CRWV Upcoming Catalysts:**
- Fourth-quarter results, expected to be reported Thursday, March 4, 2027, including interest expense management expects for the quarter of $1.05 billion to $1.15 billion, against full-year 2026 revenue guidance of $13.0 billion to $13.3 billion.
- A broader chip export bill takes effect, giving the Commerce Department 60 days to issue licensing rules for cloud access to advanced chips.

**Oracle (`ORCL`) Live Thesis (2026-12-30):** Oracle enters the 2026-12-30 session after a quarter in which its AI build-out produced both of the sharpest growth figures and the sharpest balance-sheet strain in its recent history. Fiscal Q2 (ended Nov. 30) revenue rose 38% to $22.1 billion with Oracle Cloud Infrastructure revenue up 146% to $10 billion and $42 billion of new contracts signed, while capital spending of $30.8 billion drove free cash flow to negative $24.4 billion and total debt including leases to $187.9 billion. Credit markets have repriced that strain — five-year CDS spreads have reached record levels above 420 basis points and S&P rates the company one notch above speculative grade — and roughly half of the $638 billion remaining performance obligation is tied to OpenAI, whose own revenue and cash figures have driven recent moves. Shares closed at $117.71 on Dec. 28, down about 39% year to date, and at $115.26 with a market value of about $361.9 billion on Dec. 29. The thesis lays out both the growth/funding evidence and the credit, concentration, legal and regulatory evidence without resolving them.

**ORCL Key Credit & Execution Risks:**
- Five-year credit default swaps for Oracle have reached record highs above 420 basis points, up 162% over the past year to 373 basis points as of mid-December, and S&P rates the company BBB-, one notch above speculative grade, while Moody's has a negative outlook. (evidence published Dec. 17-28, 2026)
- Capital expenditures more than doubled year over year to $30.8 billion, producing negative free cash flow of $24.4 billion for the quarter and negative $29.8 billion across the first half of fiscal 2027, against a maintained fiscal 2027 capex plan of $90 billion to $95 billion. (evidence published Dec. 14-18, 2026)
- Total debt including leases has reached $187.9 billion with quarterly interest expense up 45% year over year to $1.53 billion, $9.9 billion of borrowings maturing within a year, and a mandatory $13.3 billion refund of customer prepayments under a new U.S. export rule. (evidence published Dec. 24-25, 2026)

**ORCL Upcoming Catalysts:**
- Oracle's fiscal third-quarter results, reported by management as the next quarterly update against guidance of 36%-40% revenue growth and roughly negative $5 billion of second-half free cash flow.
- Deadline for data centers to obtain U.S. authorization under new chip access rules, relevant to Oracle's remaining performance obligations and prepayment refunds.

### Recent AI Credit & Debt Headlines (<=30d)

- `Dec 30` `[CREDIT]` [CoreWeave (NASDAQ:CRWV) Takeover Talk Puts Microsoft, Private Equity and a Heavy Debt Load in Focus](https://news.google.com/rss/articles/CBMi6gFBVV95cUxQQ0txbG9sakMzajZjNTZ5XzlDTjhnQnNBdHhNVnUwVzNCbTZlMXNZMWZCa1R3ck5aU24zeHM1bEdqV2ZMa3dEVmhnUk96MUJlc1FmVWZmWmpjd3dfLVZOMTI3WDcwVkl0ZmM3ZEZMVTlMM2dIZUU2WDJWRVFLUTdxbHJTZE9OREdkYmkwT180WEh3OWxXZG1DTTNOWEZ5UkNYSFdYNFU3R2RjYVdjaXJVb3ZwYXNXLTJiemZpLW5mR2kyWlF4VVc5b04xRHB2SlFzb2Fzc3l6RTlZVHk4d3dmN1puWklMZmJRZHc?oc=5) — _Kalkine Media_
- `Dec 10` `[RATING]` [Oracle's AI spending spree has Wall Street pricing its debt like junk: Chart of the Day](https://news.google.com/rss/articles/CBMi2gFBVV95cUxQRzZ3dHkyQVhwalU0R1hpMnFsVDBuY3phU0x4N3F2SzRfX0RjUkdGczVPWi1KdGVER0x3bzNIZ1JmV2pFYks5RERIVWxFTEJCYXF2LXhRY3FXMWh3MmpqbThqNXNMY2JJRXhFSTI3WEpRZDl2WG85UmM5TjZkdy1zejFQMFljTmhfTlhsS3huTUlGSEx4Vm1wOW90YVgzZWw3NTVoWHEzeTRZRGlxeDBDSmpTRmI3QnJqb1Bzd2hqZnFKcWIxTEh0bGVDdU9EemtKTTRNd2ZkeWFUQQ?oc=5) — _Yahoo Finance_
- `Dec 10` `[SPV / PRIVATE CREDIT]` [Blackstone, Apollo and Blue Owl expand private credit financing for AI](https://news.google.com/rss/articles/CBMinAFBVV95cUxPYUxBYXh1bjdnd1ZMeERxNTRpM0Z5RFV4M21VYkNXamZZVGtOeHFNOGdXcXhMVHZSejVPd1hiYnMtMHZMUjJVMDdZUG5EV1lrTnRhb1c5SnNTRVJHcDhpd3pueDQyT0hyLVAtVlRNbGpJdUs3QVZjSE9ic3c3TXNUc2Nqb1pESWFVdndTVXBKUk92VHBkY2xLdzFMcko?oc=5) — _Beinsure_
- `Dec 07` `[COUNTERPARTY / RPO]` [SoftBank's Credit Risk Hits a 17-Year High. Is the OpenAI Bet Souring?](https://news.google.com/rss/articles/CBMimwFBVV95cUxOQWVaZDhxdkpVV0Q4eFQ0QVNhOG5CUXotQm83ejNadG9taWFJTjZlWElsREtDQzlyNmdvSm1hZWN0U2ZZaURQT2lrR3AwSzJ5QjRuQmxfTHFmMVNpQkZLOGMtMXRkM2hxODlLenVMRzNqQWRsSUlxZmRFZWotMXZpOFNaajRNNXBENGxxSGRLaFZJMFZSbHJpdzNnbw?oc=5) — _Yahoo Finance_
- `Dec 04` `[ISSUANCE]` [How the Biggest Financial Crisis Bond Villain Masterminded the AI Bubble](https://news.google.com/rss/articles/CBMingFBVV95cUxQaC1YdHE4UC02QWlvMUlXOGxzX0NuUG9EZF93UWFxYnlvWEJhWFBoUmJvSlFlT0ZYV1pBVjcyX3NVeE5vN2VvTWZ5NHVxeDh1VksyLWYzOWhGTkRTSEJ3T3RWWC1OWnRxR2t3RGg2ck5EMjE1Zk9zYVI5R0tHcTFxc0prLW1USU1ncVFHendMWUVHYnA0Yy1IRGd6dGFrUQ?oc=5) — _The American Prospect_
- `Dec 03` `[CDS / SPREADS]` [Oracle’s Credit Default Swap Spreads Hit Record Highs. What It Means for ORCL Stock.](https://news.google.com/rss/articles/CBMioAFBVV95cUxOMmh2Ul93Y3lpTG9UYUd6cUVwb3RISlRUZjVOMS1KU2ZTdHJyR2FmcWlZRmpPSHhPcGMwZ1h6dkZxcEhabVFUR1hSODJ5MW85cThDYWd4N2plSDMySE1MbE16N1ZXdWFXVERHMjZHMXpSeUlXOEVTNlhrbE1KUGZiT3ZRTmVtSTYxd2FOQ0RiZ1dlVnVkREJsRlhtdXNvWC0z?oc=5) — _Yahoo Finance_
- `Dec 01` `[CREDIT]` [Is Oracle (ORCL) Undervalued After Rising Debt And AI Spending Raise Credit Risk?](https://news.google.com/rss/articles/CBMiogFBVV95cUxNcHpQeUYwWmNzSWlfazEwcWUzT0tHMVVvZWVIa2RSRjNLMktfa2ltWlJJaFVvY0pwbzU5eHUxa0E5czkxSGtVNkZKR3FDTHozM2Z2bllHV05HZkp3YzFjZkEwMl92MlZIY1c0dGZqc05xcGJOVzhQMGV1VnhSRWF4LVFWeGNrWGhzanRxeURWakZMQ05UNVM1T0hxYkJ2YkpyT0E?oc=5) — _Yahoo Finance_
- `Nov 30` `[CREDIT]` [Oracle stock is crumbling as investors rush to insure against potential debt disaster](https://news.google.com/rss/articles/CBMi3gFBVV95cUxQd1lZazhOaGZUQm90bWdCMzZyRlVYZ1M1NVJrdERMcF85Z0JqSnQzeHpNY2huTFFfTWdtckIzeXg5OEJyeUgweTFPUkVGNVdFOUk1YXBXNHliZU0zV2g1bFE3MkQtbmdzNi1VRm5fWHJROUhDeUl0RkVQTFQwSFNJV1FHaGRKTTV5a1J5OHpmMDhwY3Q0TTdaVEJiZEkzNVBIX3NEcWxieTBadHQzSWhTaTg3Yk04Q3hWQXkyUWd3dDh2Y2lUakhzRkFyd3FRcEdsQmkyYzBlM0V0bmgtV3c?oc=5) — _Yahoo Finance_

### Feed Provenance & Health
| Feed | Status | As Of | Detail / Reason | Retryable |
| :--- | :--- | :--- | :--- | :--- |
| Gloom Data (`5Y CDS`) | `OK` | 2026-12-30 | 7/7 core, 10/10 total (EOD JSON-LD; trades unrep.) | — |
| FINRA TRACE (`Cash Bonds`) | `DEGRADED` | 2026-12-29 | 6/6 5Y benchmarks + 8/8 ecosystem · 2 odd-lot Winsorized | no |
| U.S. Treasury (`Par Curve`) | `OK` | 2026-12-29 | interpolated G-spreads | — |
| Finviz (`Credit-Equity Tape`) | `OK` | live | 16/16 tickers | — |
| SEC EDGAR (`ORCL / CRWV Debt`) | `OK` | 2026-12-15 | 7 debt/financing filings (30d) | — |
| SEC XBRL (`ORCL / CRWV Balance Sheet`) | `OK` | 2026-11-30 | CRWV $67B / ORCL $188B | — |
| Local CSV (`fedwatch-history.csv`) | `OK` | 2026-12-29 | 5Y 4.89% / 10Y 5.07% / Real 2.89% | — |
| Local CSV (`gpu-rent-history.csv`) | `OK` | 2026-12-30 | B200 $6.53 / H100 $3.21 / drift: idx fallback | — |
| Tauric (`Corporate OAS Ladder`) | `OK` | 2026-12-28 | BBB 121bp / B 393bp / CCC 1339bp / csv hist | — |
| Tauric (`CRWV Thesis`) | `OK` | 2026-12-30 | 6 risks / 4 catalysts | — |
| Tauric (`ORCL Thesis`) | `OK` | 2026-12-30 | 6 risks / 4 catalysts | — |
| Google News (`Credit RSS`) | `OK` | <=30d window | 8 headlines | — |

### Coverage Boundary — What Free Public Data Cannot Observe
- **Bilateral Private-Credit / GPU-Backed SPV Debt & Covenants (Invisible):** A large share of neocloud and AI data-center financing sits in private direct-lending facilities, GPU-collateralized SPVs, and lease guarantees whose pricing, LTV triggers, and covenant waivers never print on FINRA TRACE or public CDS tapes (public BDC bonds `OBDC`/`ARCC` only proxy balance-sheet sentiment, not SPV loan-level marks).
- **Single-Name CDS Dealer Depth, Executable Upfront Points & DTCC Net Notional (Proxied):** Gloom 5Y CDS marks are indicative composites and free JSON-LD pages omit trade counts / multi-day history; `CRWV` upfront points shown here are an analytical ISDA `500 bp`-coupon approximation rather than executable dealer quotes, and DTCC net notional positioning requires Markit/S&P Global or Bloomberg.
- **TRACE Trade Direction, Block-Size Caps & Odd-Lot Noise (Partial):** Public FINRA TRACE caps reported block size (`$5M+` IG / `$1M+` HY), omits dealer-vs-customer buy/sell direction, and omits intraday new-issue concessions (mitigated here via all-tenor 3D-median Winsorization, not eliminated).
- **Revolver Utilization, Off-Balance-Sheet Leases & Rating Triggers (Quarterly Lag; T+0 SEC + XBRL Active):** While T+0 SEC EDGAR `8-K` (Items `1.01`/`2.03`/`2.04`/`3.02`), `424B2`/`424B5` filings, and audited XBRL debt/leases/12M maturities are actively scanned in this run, intramonth revolver draws, private vendor-financing terms, and S&P/Moody's downgrade triggers still surface only in footnotes and private agency notes.
- **Active Optional Enrichment (`TAURIC_API_KEY`):** This run includes broad US Corporate OAS (`AAA`–`CCC`) & `CRWV`/`ORCL` issuer risk radars via Tauric API; private SPV pricing, executable CDS bid/ask, and uncapped institutional TRACE prints still require Markit/Bloomberg/PitchBook LCD.

---
_Generated at 2026-12-30 11:12 UTC · Sources: [Gloom Data](https://gloom.sh/credit/oracle-cds) (5Y CDS: ORCL, CRWV, F, META, GOOG, AMZN, MSFT, SFTBY, NVDA, AVGO), [FINRA TRACE](https://www.finra.org/finra-data/fixed-income/corp-and-agency) (2Y/3.5Y/5Y/10Y, Conv, Power IPP, DC REIT & BDC cash bonds), [U.S. Treasury](https://home.treasury.gov/resource-center/data-chart-center/interest-rates/TextView?type=daily_treasury_yield_curve) (par yield curve), Finviz (Credit-Equity & Short-Float/SPV/Power tape), [SEC EDGAR](https://www.sec.gov/edgar) (T+0 debt/shelf filings & audited XBRL balance sheets), Local FedWatch/GPU CSVs, Tauric API (optional corporate OAS ladder/history, MOVE & issuer theses), Google News RSS._
