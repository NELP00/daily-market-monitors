## AI Credit Stress Daily Monitor — 2026-12-30 06:49 HKT

> **Stress Regime: `ELEVATED`** — Credit spreads remain elevated vs. 2025 norms (ORCL 300–400 bp / CRWV 1,000–1,300 bp); watch for break < 300 / < 1,000 bp. **Idiosyncratic AI Premium:** `ORCL − Ford` **+183.6 bp** (vs. non-AI BBB-/BB+ 173.0 bp) · `CRWV − ORCL` **+798.8 bp** · `OBDC − ARCC` **+69.4 bp**.

### AI Credit Stress Scorecard & PM Desk Directive

> **Credit Scorecard: `-7` (`8/8` signals) · PM Directive: `DEFENSIVE / CUT LEVERAGED AI BETA`**
> **Transmission Stage:** `CONTAINED TO NEOCLOUD / SPV`
> **Hysteresis / Confirmation:** `INITIAL (no prior history)`

**Desk Alerts:**
- **AUDITED 12M DEBT WALL:** `CRWV` has $11.0B debt due in 12M vs $4.1B unrestricted cash (0.38x cov).
- **PRIVATE-CREDIT SPV STRESS:** `OWL`/`OBDC`/`BIZD` signaling tighter non-bank AI DC funding capacity.
- **CREDIT–EQUITY DIVERGENCE:** `CRWV` equity `+27.9%` 1M while 5Y HoldCo bond stays at **82.34**.
- **ALL-IN REFI SQUEEZE:** Elevated UST/real yields compounding AI credit spreads.
- **SEC DEBT/SUPPLY RADAR:** `CRWV` filed `424B2` (Structured / Debt Prospectus Takedown) on 2026-12-07.

| Signal Pillar | Score | Telemetry Read |
| :--- | ---: | :--- |
| 1. Core 5Y CDS Regime | `-1` | Structurally elevated (ORCL 356.6 bp / CRWV 1,155.4 bp) |
| 2. Hyperscaler IG Contagion | `+1` | Hyperscaler 5Y avg 55.5 bp (contained < 60 bp) |
| 3. Idiosyncratic AI Premium | `-1` | Wide idiosyncratic AI premium (ORCL−F +183.6 bp; ORCL−BBB +235.6 bp) |
| 4. Curve & Refi Wall | `-1` | CRWV 12M debt wall $11.0B vs cash $4.1B (0.38x XBRL coverage); cash curves sloped (ORCL 5s10s +45.8 bp) |
| 5. CDS–Bond Excess Basis | `-1` | Heavy synthetic hedging demand (CRWV basis +112.8 bp, ORCL +21.5 bp) |
| 6. SPV & Equity Divergence | `-2` | Private-credit SPV stress (OBDC 241bp, OBDC−ARCC +69bp, OWL 52W DD -41.0%); CRWV equity bounce (+27.9% 1M) vs distressed bond (82.34) |
| 7. Rates & GPU Collateral | `-1` | Real-rate squeeze (10Y 5.07% / Real 2.89%) |
| 8. SEC Debt & Supply Radar | `-1` | 2 active 30d distress/supply filing(s) (latest: CRWV 424B2 on 2026-12-07) |

**Tiered AI Datacenter & Power Transmission:**
| Credit Tier | Representative Names | Live Anchor | Status | Sizing Implication |
| :--- | :--- | :--- | :--- | :--- |
| **Tier 1 · Hyperscalers & Grid Equip** | `MSFT`, `GOOG`, `AMZN`, `META`, `GEV` | Hyp 5Y Avg **55.5 bp** · GEV **47.6 bp** | `CONTAINED` | Core funding intact (< 70 bp); maintain quality infra weights |
| **Tier 2 · AI Power IPPs & IG DC REITs** | `CEG`, `VST`, `TLN`, `EQIX`, `DLR` (`BE`/`EROC`) | Power IPP Avg 116 bp · DC REIT Avg 92 bp | `CONTAINED` | Upgrade watch if IPPs > 175 bp or DC REITs > 165 bp |
| **Tier 3 · Fallen-Angel, SPV & Neoclouds** | `ORCL`, `CRWV`, `OWL`/`OBDC` (`NBIS`) | ORCL 357 bp · CRWV 1155 bp · OBDC−ARCC +69 bp | `ELEVATED` | Cap levered adds until `CRWV` < 1,000 bp (px > 88) & `ORCL` < 300 bp |

### Core AI Credit Barometers (5-Year CDS)

| Issuer | Latest 5Y CDS | 1D Change | 1W Change | 1M / 60D Pctl | Implied 5Y Default* | Latest Print & Liquidity |
| :--- | ---: | ---: | ---: | ---: | ---: | :--- |
| **Oracle (`ORCL`)** | **356.6 bp** | +0.1 bp | **+4.4 bp** | -10.0 bp (27%ile) [23d] | **25.7%** | 2026-12-28 · EOD Settle _(trades unrep.)_ |
| **CoreWeave (`CRWV`)** | **1,155.4 bp** | +1.0 bp | **-9.0 bp** | -278.0 bp (9%ile) [23d] | **61.8%** (20% rec: 51.4%; ~19.0 / 20%r ~21.0 pts upf) | 2026-12-28 · EOD Settle _(trades unrep.)_ |
| **Ford (`F` — Non-AI BBB-/BB+)** | **173.0 bp** | -0.8 bp | **-2.2 bp** | -1.1 bp (50%ile) [23d] | 13.4% | 2026-12-28 · EOD Settle _(trades unrep.)_ |

_*Implied 5Y default assumes 40% recovery (IG convention); `CRWV` HoldCo 144A notes sit structurally subordinated behind GPU-SPV project debt, so 20% recovery and an analytical ISDA `500 bp`-coupon upfront points approximation (live 5Y UST disc `4.89%`, showing 40%r / 20%r; not an executable dealer quote) are also shown. `1D`/`1W`/`1M` & `60D Pctl` are computed deterministically from daily CDS history (`[Nd]` shown when sample < 50 sessions). Liquidity tiers: `LIQUID` (`>=10` 5D trades), `THIN` (`1–9`), `ILLIQUID` (`0`); `Mark` flags `0` DTCC/SDR trades on the latest session._

### Cash Corporate Bond Spreads & Credit Curve (FINRA TRACE vs. U.S. Treasury)

| Issuer | Rating | ~5Y Benchmark | Price | YTM | 5Y G-Spread (3D Med) | 1W Chg | Excess Basis* | 10Y G-Spread | 5s10s Slope |
| :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **CoreWeave** (`CRWV`) | B1 / B | 9.75% Oct '31 (144A HoldCo Unsec) | 82.34 | 15.07% | **1,018.6 bp** (1,019) | -48.5 bp | +112.8 bp | — | — |
| **Oracle** (`ORCL`) | Baa2 / BBB- | 7.45% Nov '31 (Sr Unsec) | 97.63 | 7.66% | **277.7 bp** (311) ⚠️ | +3.0 bp | +21.5 bp | 356.9 bp | +45.8 bp |
| **Meta** (`META`) | Aa3 / AA- | 5.85% Nov '31 | 101.60 | 5.46% | **57.6 bp** (81) ⚠️ | +6.0 bp | +1.9 bp | 129.7 bp | +48.7 bp |
| **Amazon** (`AMZN`) | A1 / AA | 4.80% Jul '31 | 97.27 | 5.50% | **61.9 bp** (59) | +1.7 bp | -2.6 bp | 68.2 bp | +6.3 bp |
| **Alphabet** (`GOOG`) | Aa2 / AA+ | 4.875% Aug '31 | 97.98 | 5.37% | **48.8 bp** (48) | -0.4 bp | +11.7 bp | 77.9 bp | +29.2 bp |
| **Microsoft** (`MSFT`) | Aaa / AAA | 5.20% Nov '31 | 100.03 | 5.19% | **30.5 bp** (29) | -1.6 bp | -11.0 bp | 49.5 bp | +19.1 bp |
| **Hyperscaler Avg (4)** | Aa/AA | META/AMZN/GOOG/MSFT | — | 5.38% | **55.5 bp** | +1.4 bp | 0.0 bp (raw +24.0 bp) | 81.3 bp | +25.8 bp |

**Front-End Maturity Wall (`2Y–3.5Y`) & CoreWeave Convertible Check:**
| Instrument | Issue | Price | YTM | G-Spread | Curve / Distress Read |
| :--- | :--- | ---: | ---: | ---: | :--- |
| **`ORCL` Front-End** | 4.80% Aug '28 (~2Y) | **96.91** | 6.88% | **207.2 bp** | +103.9 bp to 5Y (Steep / No near-term wall) |
| **`CRWV` Front-End** | 9.25% Jun '30 (144A ~3.5Y) | **87.45** | 13.96% | **909.7 bp** | +108.9 bp to 5Y (Steep bond curve — **BUT $10.97B 12M debt wall vs $4.12B cash (XBRL)**) |
| **`CRWV` Convertible** | 1.75% Dec '31 Conv | **78.50** | 6.99% | Option-adj* | Busted / credit-sensitive convert (<85; -3.84 pts vs 9.75% straight; straight-bond floor ~54.8 (+23.7 pts eq-opt)) — embedded equity option distorts raw G-spread |

_TRACE EOD print: **2026-12-29** (UST curve: 2026-12-29). *Excess Basis = issuer `(5Y CDS − Winsorized 5Y G-Spread)` minus Hyperscaler Avg raw basis (+24.0 bp), stripping out the ~25–30 bp UST–SOFR swap-spread offset. CDS–bond alignment lag: `1d` (`<=2d` tolerance). Raw basis matched on `4/4` hyperscalers. `⚠️` flags single-day TRACE odd-lot spikes (`>20 bp` IG / `>75 bp` HY) across all tenors; `1W Chg`, `5s10s`, front-end slopes, Hyperscaler Avg, and regime checks use the Winsorized `(3D Med)` when flagged. `CRWV` 1.75% Conv raw G-spread is marked `Option-adj*` because low coupon + equity-call value are not comparable to straight HoldCo spreads. 10Y benchmarks: `ORCL` 8.00% Feb '37, `META` 6.55% Nov '36, `AMZN` 5.30% Jul '36, `GOOG` 5.45% Aug '36, `MSFT` 5.55% Nov '36._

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
| **Ares Capital** (`ARCC`) | Private Credit BDC | Baa2 / BBB | 5.50% Sep '30 | 96.49 | 6.59% | **172.0 bp** (172) | +2.4 bp | 2026-12-29 |

- **AI Power IPP Avg (`CEG`/`VST`/`TLN`):** 116.1 bp · **IG DC REIT Avg (`EQIX`/`DLR`):** 92.2 bp · **`OBDC − ARCC` (Blue Owl vs. Ares BDC):** **+69.4 bp** (**private-credit AI SPV stress premium**)

### Broad Corporate OAS Ladder & AI Credit Premium (Tauric)

| Index | AAA | AA | A | BBB | BB | B | CCC | CCC − BB Decomp |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **US Corp OAS (`2026-12-28`)** | 46.0 bp | 68.0 bp (1W: 0.0 bp) | 79.0 bp | **121.0 bp** (1W: 0.0 bp) | 205.0 bp | **393.0 bp** (1W: -6.0 bp) | **1,339.0 bp** (1W: -3.0 bp) | **+1,134.0 bp** |

- **Oracle (`ORCL`) AI Credit Premium vs. Broad `BBB`:** 5Y CDS **356.6 bp** vs. broad `BBB` OAS **121.0 bp** (**+235.6 bp** — pure idiosyncratic AI CapEx / downgrade premium) · 5Y Cash Bond **311.1 bp** (**+190.1 bp** vs. `BBB`) · 1W Idio Δ: **+4.4 bp** (CDS +4.4 bp vs BBB 0.0 bp)
- **CoreWeave (`CRWV`) Rating-Equivalent Check vs. Broad `B` / `CCC`:** 5Y CDS **1,155.4 bp** (**+762.4 bp** vs. `B` (393.0 bp) / **-183.6 bp** vs. `CCC` (1,339.0 bp) — **deep sub-IG (between B & CCC)**) · 5Y HoldCo Bond **1,018.6 bp** (**+625.6 bp** vs. `B`) · 1W Idio Δ: **-3.0 bp** (CDS -9.0 bp vs B -6.0 bp)
- **Hyperscaler Cash Bond vs. Broad `AA`:** Hyperscaler 5Y Avg **55.5 bp** vs. `AA` OAS **68.0 bp** (**-12.5 bp**) — confirms whether Big Tech funding tracks broad AA corporate beta.

### Credit Spread Trends — 5Y CDS & 5Y Cash Bond G-Spreads

![AI Credit Stress CDS & Bond Spread Trend](https://raw.githubusercontent.com/NELP00/daily-market-monitors/main/data/ai-credit-trend.svg)

### Credit-vs-Equity Divergence & Private-Credit / DC-REIT / Power Funding Tape

| Ticker | Role / Funding Channel | Price | 1W Equity | 1M Equity | YTD / 52W DD | vs 200-DMA | Short / RV | Credit / Funding Read |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | :--- |
| **`CRWV`** | CoreWeave (Neocloud Issuer) | $56.46 | 2.92% | **27.88%** | -21.16% / -59.16% | -32.16% | 26.67% / 0.6x | **SHORT-SQUEEZE DIVERGENCE:** Equity `+27.9%` 1M (SI `26.7%`) while HoldCo bond stays distressed at **82.34** — fade until bond clears 88–90. |
| **`ORCL`** | Oracle (AI Cloud Issuer) | $115.26 | -4.73% | **7.59%** | -40.87% / -53.94% | -21.93% | 2.81% / 0.6x | Aligned with 5Y CDS (356.6 bp) |
| **`NBIS`** | Nebius (Watchlist Neocloud Read-Through) | $91.11 | -8.31% | **1.84%** | 8.85% / -69.62% | -49.22% | 23.60% / 0.4x | **Funding multiple compression** (-49.2% vs 200D) |
| **`BE`** | Bloom Energy (Watchlist AI Power Offtaker) | $208.51 | -1.05% | **27.90%** | 139.97% / -40.64% | -8.97% | 8.57% / 0.5x | Equity outperforming (+27.9% 1M) despite wide neocloud CDS |
| **`EROC`** | ERock, Inc. (Watchlist AI Power Offtaker) | $8.39 | 3.45% | **56.24%** | -58.26% / -59.47% | -23.94% | 56.69% / 0.6x | Equity outperforming (+56.2% 1M) despite wide neocloud CDS |
| **`OWL`** | Blue Owl Capital (Private Credit AI DC SPV Lender) | $9.54 | 1.27% | **1.81%** | -36.14% / -40.97% | -2.31% | 13.99% / 0.5x | **Private-credit AI SPV stress** (52W DD `-41.0%`) |
| **`OBDC`** | Blue Owl Cap Corp (Private Credit BDC) | $10.72 | 2.39% | **-3.07%** | -13.53% / -16.29% | -1.93% | 2.81% / 1.0x | **BDC credit wide** (5Y 241 bp, +69 bp vs ARCC) |
| **`EQIX`** | Equinix (IG Data-Center REIT Funding) | $1072.01 | 1.61% | **8.85%** | 39.92% / -5.02% | 3.29% | 1.77% / 0.4x | IG DC-REIT cash bond tight (108 bp; vs 200D 3.29%) |
| **`DLR`** | Digital Realty (IG Data-Center REIT Funding) | $171.59 | -0.48% | **2.65%** | 10.91% / -17.56% | -6.39% | 2.01% / 0.5x | **IG DC-REIT rate/funding drag** (YTD 10.91%) |
| **`CEG`** | Constellation Energy (AI Nuclear IPP) | $278.82 | -0.68% | **17.10%** | -21.07% / -26.34% | 2.42% | 3.49% / 0.7x | Cash bond tight (83 bp vs 200D 2.42%) |
| **`VST`** | Vistra (AI Power IPP) | $146.81 | -1.40% | **19.70%** | -9.00% / -19.58% | -0.37% | 2.70% / 0.4x | Cash bond tight (108 bp vs 200D -0.37%) |
| **`TLN`** | Talen Energy (AI Nuclear DC PPA) | $445.02 | 5.43% | **23.74%** | 18.72% / -1.07% | 25.95% | 9.00% / 0.7x | Cash bond tight (157 bp vs 200D 25.95%) |
| **`LQD`** | US IG Corporate | $102.78 | -0.18% | -1.17% | -6.72% / -8.17% | -3.26% | — / 0.5x | Broad IG Credit Beta — **Below 200D (-3.3%)** |
| **`HYG`** | US High Yield | $76.28 | 0.16% | -0.43% | -5.40% / -6.11% | -3.08% | — / 0.3x | Broad HY Credit Beta — **Below 200D (-3.1%)** |
| **`BKLN`** | Senior Lev Loans | $20.46 | 0.05% | 0.15% | -2.57% / -2.90% | -0.14% | — / 0.5x | Floating-Rate Leveraged Loan Market — Stable |
| **`BIZD`** | Private Credit BDCs | $11.84 | -1.66% | -5.20% | -16.50% / -19.26% | -6.04% | — / 1.9x | Private Credit / Direct Lending Health — **Stress (52W DD -19.3% / -6.0% vs 200D)** |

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
| **CoreWeave** (`CRWV`) | Neocloud | **1,155.4 bp** | -9.0 bp | -278.0 bp | 61.8% |
| **SoftBank** (`SFTBY`) `[STALE 7d]` | Stargate / AI HoldCo | **521.8 bp** | — | — | 35.3% |
| **Oracle** (`ORCL`) | AI Cloud / DB | **356.6 bp** | +4.4 bp | -10.0 bp | 25.7% |
| **Ford (Non-AI BBB-/BB+)** (`F`) | Non-AI Benchmark | **173.0 bp** | -2.2 bp | -1.1 bp | 13.4% |
| **Broadcom** (`AVGO`) | AI Semis | **167.2 bp** | — | — | 13.0% |
| **NVIDIA** (`NVDA`) | AI Semis | **129.0 bp** | -0.9 bp | — | 10.2% |
| **Meta** (`META`) | Hyperscaler | **106.9 bp** | +2.2 bp | -11.1 bp | 8.5% |
| **Alphabet** (`GOOG`) | Hyperscaler | **84.4 bp** | -0.4 bp | -10.3 bp | 6.8% |
| **Amazon** (`AMZN`) | Hyperscaler | **83.3 bp** | -0.4 bp | -11.6 bp | 6.7% |
| **Microsoft** (`MSFT`) | Hyperscaler | **43.5 bp** | +0.1 bp | -6.1 bp | 3.6% |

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
| 2026-12-29 | — | — | — | — | — | — | — |
| 2026-12-28 | 1,155.4 bp | 356.6 bp | 173.0 bp | 106.9 bp | 84.4 bp | 83.3 bp | 43.5 bp |
| 2026-12-24 | 1,154.4 bp | 356.5 bp | 173.8 bp | 106.1 bp | 83.9 bp | 83.1 bp | 43.3 bp |
| 2026-12-23 | 1,154.4 bp | 356.2 bp | 174.2 bp | 106.0 bp | 84.3 bp | 83.1 bp | 43.5 bp |
| 2026-12-22 | 1,156.1 bp | 355.2 bp | 174.9 bp | 105.1 bp | 84.9 bp | 83.4 bp | 43.3 bp |
| 2026-12-21 | 1,164.4 bp | 352.2 bp | 175.2 bp | 104.7 bp | 84.8 bp | 83.7 bp | 43.4 bp |
| 2026-12-18 | 1,175.2 bp | 355.5 bp | 177.1 bp | 106.9 bp | 85.9 bp | 85.3 bp | 43.9 bp |

### Cross-Monitor Macro & Collateral Backdrop

- **All-In Funding Rate Decomposition (2026-12-29):** 5Y UST **4.89%** (+3.0 bp 1W) · 10Y UST **5.07%** (+5.0 bp 1W) · 10Y Real **2.89%** · MOVE **88.69** (+1.80 1W) · Regime `REAL-RATE SHOCK (5%+ UST)` · ⚠️ **REAL-RATE REFI SQUEEZE**
- **Neocloud GPU Collateral Coverage (2026-12-30):** Settle B200 **$6.53/hr** (+7.4% idx MoM) · Settle H100 **$3.21/hr** (+7.6% idx MoM) · CRWV H100 **$8.07** (+151% vs settle) · Market index trend constructive (settle history <5d; using `gpu-market-index.csv` fallback)

### Portfolio Read-Across (`NBIS`, `EROC`, `BE`)

- **Neocloud vs. Hyperscaler Spread (`NBIS`):** `CRWV` trades at **1,155.4 bp** in 5Y CDS and **1,018.6 bp** in 5Y HoldCo cash bonds vs. hyperscalers at **44–107 bp** CDS (**55.5 bp** 5Y / **81.3 bp** 10Y bond avg). Stress remains concentrated in leveraged neocloud/private-credit balance sheets rather than core hyperscaler demand. Tightening in `CRWV` below **1,000 bp** and bond price > **88–90** removes neocloud multiple overhang.
- **AI Data Center & Power Offtakers (`BE`, `EROC`):** `ORCL` trades at **356.6 bp** in 5Y CDS (and **+183.6 bp** wider than non-AI BBB-/BB+ benchmark `Ford`) and **311.1 bp** 5Y / **356.9 bp** 10Y in cash bonds (`5s10s` slope **+45.8 bp** — positively sloped, multi-year CapEx overhang rather than immediate refi crisis) · Power IPP Avg **116.1 bp** · DC REIT Avg **92.2 bp**. Watch **300 bp** (normalization) vs. **400 bp** (acute fallen-angel stress) and track `OWL`/`OBDC`/`BIZD` (`OBDC − ARCC` **+69.4 bp**) for private-credit SPV funding capacity.

### Tauric Credit & Financing Risk Radar (`CRWV` & `ORCL`)

**CoreWeave (`CRWV`) Live Thesis (2026-12-29):** CoreWeave is the largest of the AI 'neocloud' operators and its story is a collision between contracted demand and a balance sheet. Third-quarter revenue rose 168.2% to $3.661 billion against a contracted backlog of $132.50 billion and active capacity of 1.7 GW, yet the company reported a $709 million net loss because interest expense of $846 million exceeded operating income of $207 million, on $47.5 billion of principal outstanding at Sept. 30 and negative trailing free cash flow of $20.42 billion. Recent financing — a $3.0 billion stock-and-warrant sale and a $4.3 billion investment-grade delayed-draw term loan priced at a 7.4% implied yield — is described by the company as securing funding through 2027, while five-year credit default swaps were reported above 1,400 bps. Sentiment turned negative on Dec. 28 as President Trump allowed the Export Controls Modernization Act to become law without his signature, set to take effect Jan. 2, and a Financial Times report said OpenAI missed its internal fourth-quarter 2026 targets and burned $13.5 billion in cash; shares closed at $57.05 on Dec. 24 and stood at $57.79 with a market value of about $32.5 billion as of Dec. 28, versus a reported Wall Street median 12-month target of $90 with 37 of 53 covering analysts at buy.

**CRWV Key Credit & Execution Risks:**
- The cost of insuring AI-related debt has hit fresh highs in recent weeks: CoreWeave's five-year credit default swaps were reported above 1,400 bps at end-November, and Oracle's topped 420 bps in December for the first time; one report says both have since eased slightly from their peaks and that part of the demand is structural hedging driven by concentration and issuer-exposure limits rather than outright default bets, while a December 27 report put CoreWeave's CDS pricing at levels implying roughly a 60% chance of default within five years.
- SemiAnalysis said CoreWeave faces the heaviest debt load in the group, with about $11 billion due in 2027 and third-quarter net interest of $846 million dwarfing its $207 million of operating income, while fourth-quarter interest is guided to $1.05 billion to $1.15 billion; the company owed $47.5 billion in principal on Sept. 30 against $4.12 billion of cash and $9.84 billion of total liquidity, had $66.22 billion of total debt with trailing-year free cash flow of negative $20.42 billion, and does not expect adjusted profitability until 2028.
- Bernstein analysts estimated CoreWeave needs to raise $85 billion to fund its committed backlog, with $76 billion not covered by existing facilities, and Bloomberg Intelligence cut its 2027-2030 neocloud capital expenditure forecast by roughly 40% to $754.8 billion from $1.27 trillion, citing financing and permitting constraints.

**CRWV Upcoming Catalysts:**
- The Export Controls Modernization Act, which curbs China's access to AI chips, becomes law after President Trump allowed it to pass without his signature.
- Fourth-quarter results, including interest expense guided to $1.05 billion to $1.15 billion, against full-year revenue guidance of $13.0 billion to $13.3 billion.

**Oracle (`ORCL`) Live Thesis (2026-12-29):** Oracle is mid-way through a debt-financed AI capacity build-out: cloud infrastructure revenue rose 146% to $10 billion in fiscal Q2 2027, remaining performance obligations stand at $638 billion with roughly half tied to OpenAI, and management plans to lift data centre capacity from around 3 gigawatts to 10 gigawatts by the end of fiscal 2028. That spending has driven negative free cash flow, $187.9 billion of debt including leases, an S&P rating of BBB- one notch above speculative grade, and — per an FT report — five-year credit default swaps at fresh highs above 420 basis points amid rising AI-related credit costs. The company has since conducted two rounds of layoffs in 2026, which research firm Digitain says cut 21,000 roles globally, adding a cost-control dimension to the build-out, while a force majeure notice on Project Jupiter preserves contractual protections if the New Mexico campus misses its planned 2028 opening. Per the evidence, the shares slid 1.9% on Monday and were reported down 39% year to date, with the stock at $117.71 on December 28.

**ORCL Key Credit & Execution Risks:**
- The cost of insuring Oracle's debt has reached fresh highs in recent weeks, with five-year credit default swaps above 420 basis points per an FT report — after the spread earlier touched a record 384.87 basis points, implying a cumulative five-year default probability of almost 26%; total debt including leases has reached $187.9 billion with quarterly interest expense up 45% year-over-year to $1.53 billion, and the stock trades at 13 times forward earnings against a five-year average multiple of 21 times.
- Oracle reported negative free cash flow of $24.4 billion in fiscal Q2 2027, as capital expenditures of $30.8 billion far exceeded operating cash flow, with the company maintaining its fiscal 2027 spending plan at $90 billion to $95 billion; free cash flow fell from $11.8 billion in fiscal 2024 to negative $23.7 billion in fiscal 2026.
- Roughly half of Oracle's $638 billion of remaining performance obligations as of November 30 is tied to OpenAI, per an S&P estimate from July that S&P Global identifies as a key credit risk; one analysis says Oracle carries the most exposure of any stock to OpenAI's computing bill, estimated at at least $90 billion in 2027 and $120 billion to $160 billion in 2028, or about 86% of the $105 billion in revenue OpenAI has projected for investors.

**ORCL Upcoming Catalysts:**
- Oracle's fiscal third-quarter earnings report is scheduled for March 11.
- The deadline for data centers to obtain U.S. authorization under new chip access rules.

### Recent AI Credit & Debt Headlines (<=30d)

- `Dec 10` `[RATING]` [Oracle's AI spending spree has Wall Street pricing its debt like junk: Chart of the Day](https://news.google.com/rss/articles/CBMi2gFBVV95cUxQRzZ3dHkyQVhwalU0R1hpMnFsVDBuY3phU0x4N3F2SzRfX0RjUkdGczVPWi1KdGVER0x3bzNIZ1JmV2pFYks5RERIVWxFTEJCYXF2LXhRY3FXMWh3MmpqbThqNXNMY2JJRXhFSTI3WEpRZDl2WG85UmM5TjZkdy1zejFQMFljTmhfTlhsS3huTUlGSEx4Vm1wOW90YVgzZWw3NTVoWHEzeTRZRGlxeDBDSmpTRmI3QnJqb1Bzd2hqZnFKcWIxTEh0bGVDdU9EemtKTTRNd2ZkeWFUQQ?oc=5) — _Yahoo Finance_
- `Dec 10` `[SPV / PRIVATE CREDIT]` [Blackstone, Apollo and Blue Owl expand private credit financing for AI](https://news.google.com/rss/articles/CBMinAFBVV95cUxPYUxBYXh1bjdnd1ZMeERxNTRpM0Z5RFV4M21VYkNXamZZVGtOeHFNOGdXcXhMVHZSejVPd1hiYnMtMHZMUjJVMDdZUG5EV1lrTnRhb1c5SnNTRVJHcDhpd3pueDQyT0hyLVAtVlRNbGpJdUs3QVZjSE9ic3c3TXNUc2Nqb1pESWFVdndTVXBKUk92VHBkY2xLdzFMcko?oc=5) — _Beinsure_
- `Dec 06` `[COUNTERPARTY / RPO]` [SoftBank's Credit Risk Hits a 17-Year High. Is the OpenAI Bet Souring?](https://news.google.com/rss/articles/CBMimwFBVV95cUxOQWVaZDhxdkpVV0Q4eFQ0QVNhOG5CUXotQm83ejNadG9taWFJTjZlWElsREtDQzlyNmdvSm1hZWN0U2ZZaURQT2lrR3AwSzJ5QjRuQmxfTHFmMVNpQkZLOGMtMXRkM2hxODlLenVMRzNqQWRsSUlxZmRFZWotMXZpOFNaajRNNXBENGxxSGRLaFZJMFZSbHJpdzNnbw?oc=5) — _Yahoo Finance_
- `Dec 04` `[ISSUANCE]` [How the Biggest Financial Crisis Bond Villain Masterminded the AI Bubble](https://news.google.com/rss/articles/CBMingFBVV95cUxQaC1YdHE4UC02QWlvMUlXOGxzX0NuUG9EZF93UWFxYnlvWEJhWFBoUmJvSlFlT0ZYV1pBVjcyX3NVeE5vN2VvTWZ5NHVxeDh1VksyLWYzOWhGTkRTSEJ3T3RWWC1OWnRxR2t3RGg2ck5EMjE1Zk9zYVI5R0tHcTFxc0prLW1USU1ncVFHendMWUVHYnA0Yy1IRGd6dGFrUQ?oc=5) — _The American Prospect_
- `Dec 03` `[CDS / SPREADS]` [Oracle’s Credit Default Swap Spreads Hit Record Highs. What It Means for ORCL Stock.](https://news.google.com/rss/articles/CBMioAFBVV95cUxOMmh2Ul93Y3lpTG9UYUd6cUVwb3RISlRUZjVOMS1KU2ZTdHJyR2FmcWlZRmpPSHhPcGMwZ1h6dkZxcEhabVFUR1hSODJ5MW85cThDYWd4N2plSDMySE1MbE16N1ZXdWFXVERHMjZHMXpSeUlXOEVTNlhrbE1KUGZiT3ZRTmVtSTYxd2FOQ0RiZ1dlVnVkREJsRlhtdXNvWC0z?oc=5) — _Yahoo Finance_
- `Dec 01` `[CREDIT]` [Is Oracle (ORCL) Undervalued After Rising Debt And AI Spending Raise Credit Risk?](https://news.google.com/rss/articles/CBMiogFBVV95cUxNcHpQeUYwWmNzSWlfazEwcWUzT0tHMVVvZWVIa2RSRjNLMktfa2ltWlJJaFVvY0pwbzU5eHUxa0E5czkxSGtVNkZKR3FDTHozM2Z2bllHV05HZkp3YzFjZkEwMl92MlZIY1c0dGZqc05xcGJOVzhQMGV1VnhSRWF4LVFWeGNrWGhzanRxeURWakZMQ05UNVM1T0hxYkJ2YkpyT0E?oc=5) — _Yahoo Finance_
- `Nov 30` `[CREDIT]` [Oracle stock is crumbling as investors rush to insure against potential debt disaster](https://news.google.com/rss/articles/CBMi3gFBVV95cUxQd1lZazhOaGZUQm90bWdCMzZyRlVYZ1M1NVJrdERMcF85Z0JqSnQzeHpNY2huTFFfTWdtckIzeXg5OEJyeUgweTFPUkVGNVdFOUk1YXBXNHliZU0zV2g1bFE3MkQtbmdzNi1VRm5fWHJROUhDeUl0RkVQTFQwSFNJV1FHaGRKTTV5a1J5OHpmMDhwY3Q0TTdaVEJiZEkzNVBIX3NEcWxieTBadHQzSWhTaTg3Yk04Q3hWQXkyUWd3dDh2Y2lUakhzRkFyd3FRcEdsQmkyYzBlM0V0bmgtV3c?oc=5) — _Yahoo Finance_

### Feed Provenance & Health
| Feed | Status | As Of | Detail / Reason | Retryable |
| :--- | :--- | :--- | :--- | :--- |
| Gloom Data (`5Y CDS`) | `OK` | 2026-12-29 | 7/7 core, 10/10 total (EOD JSON-LD; trades unrep.) [ext stale: SFTBY:7d] | — |
| FINRA TRACE (`Cash Bonds`) | `DEGRADED` | 2026-12-29 | 6/6 5Y benchmarks + 8/8 ecosystem · 2 odd-lot Winsorized | no |
| U.S. Treasury (`Par Curve`) | `OK` | 2026-12-29 | interpolated G-spreads | — |
| Finviz (`Credit-Equity Tape`) | `OK` | live | 16/16 tickers | — |
| SEC EDGAR (`ORCL / CRWV Debt`) | `OK` | 2026-12-15 | 7 debt/financing filings (30d) | — |
| SEC XBRL (`ORCL / CRWV Balance Sheet`) | `OK` | 2026-11-30 | CRWV $67B / ORCL $188B | — |
| Local CSV (`fedwatch-history.csv`) | `OK` | 2026-12-29 | 5Y 4.89% / 10Y 5.07% / Real 2.89% | — |
| Local CSV (`gpu-rent-history.csv`) | `OK` | 2026-12-30 | B200 $6.53 / H100 $3.21 / drift: idx fallback | — |
| Tauric (`Corporate OAS Ladder`) | `OK` | 2026-12-28 | BBB 121bp / B 393bp / CCC 1339bp / 5 hist | — |
| Tauric (`CRWV Thesis`) | `OK` | 2026-12-29 | 6 risks / 4 catalysts | — |
| Tauric (`ORCL Thesis`) | `OK` | 2026-12-29 | 6 risks / 4 catalysts | — |
| Google News (`Credit RSS`) | `OK` | <=30d window | 7 headlines | — |

### Coverage Boundary — What Free Public Data Cannot Observe
- **Bilateral Private-Credit / GPU-Backed SPV Debt & Covenants (Invisible):** A large share of neocloud and AI data-center financing sits in private direct-lending facilities, GPU-collateralized SPVs, and lease guarantees whose pricing, LTV triggers, and covenant waivers never print on FINRA TRACE or public CDS tapes (public BDC bonds `OBDC`/`ARCC` only proxy balance-sheet sentiment, not SPV loan-level marks).
- **Single-Name CDS Dealer Depth, Executable Upfront Points & DTCC Net Notional (Proxied):** Gloom 5Y CDS marks are indicative composites and free JSON-LD pages omit trade counts / multi-day history; `CRWV` upfront points shown here are an analytical ISDA `500 bp`-coupon approximation rather than executable dealer quotes, and DTCC net notional positioning requires Markit/S&P Global or Bloomberg.
- **TRACE Trade Direction, Block-Size Caps & Odd-Lot Noise (Partial):** Public FINRA TRACE caps reported block size (`$5M+` IG / `$1M+` HY), omits dealer-vs-customer buy/sell direction, and omits intraday new-issue concessions (mitigated here via all-tenor 3D-median Winsorization, not eliminated).
- **Revolver Utilization, Off-Balance-Sheet Leases & Rating Triggers (Quarterly Lag; T+0 SEC + XBRL Active):** While T+0 SEC EDGAR `8-K` (Items `1.01`/`2.03`/`2.04`/`3.02`), `424B2`/`424B5` filings, and audited XBRL debt/leases/12M maturities are actively scanned in this run, intramonth revolver draws, private vendor-financing terms, and S&P/Moody's downgrade triggers still surface only in footnotes and private agency notes.
- **Active Optional Enrichment (`TAURIC_API_KEY`):** This run includes broad US Corporate OAS (`AAA`–`CCC`) & `CRWV`/`ORCL` issuer risk radars via Tauric API; private SPV pricing, executable CDS bid/ask, and uncapped institutional TRACE prints still require Markit/Bloomberg/PitchBook LCD.

---
_Generated at 2026-12-29 22:49 UTC · Sources: [Gloom Data](https://gloom.sh/credit/oracle-cds) (5Y CDS: ORCL, CRWV, F, META, GOOG, AMZN, MSFT, SFTBY, NVDA, AVGO), [FINRA TRACE](https://www.finra.org/finra-data/fixed-income/corp-and-agency) (2Y/3.5Y/5Y/10Y, Conv, Power IPP, DC REIT & BDC cash bonds), [U.S. Treasury](https://home.treasury.gov/resource-center/data-chart-center/interest-rates/TextView?type=daily_treasury_yield_curve) (par yield curve), Finviz (Credit-Equity & Short-Float/SPV/Power tape), [SEC EDGAR](https://www.sec.gov/edgar) (T+0 debt/shelf filings & audited XBRL balance sheets), Local FedWatch/GPU CSVs, Tauric API (optional corporate OAS ladder/history, MOVE & issuer theses), Google News RSS._
