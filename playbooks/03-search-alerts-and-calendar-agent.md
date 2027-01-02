# Playbook 03 — Intraday Search AI Mode Alerts, Native Markdown Review & Calendar Agent Sync

> **Live sources:** Active watchlist in [`data/watchlist.json`](../data/watchlist.json) and Firestore-backed daily reports served at `https://daily-market-monitors.cloud.run` *(inline price/spread baselines below are illustrative snapshots — always pull fresh numbers from the live dashboard before setting alerts)*.

---

## How This Playbook Fits the Daily Desk Schedule

GitHub Actions runs one unified 5-wave daily DAG at **06:20 HKT** (`22:20 UTC`; wave order & dependencies in [`workflow-loops-and-architecture-spec.md`](../docs/architecture/workflow-loops-and-architecture-spec.md) §2.1), syncing all macro monitors and active [`data/watchlist.json`](../data/watchlist.json) briefings to **Firestore** and `https://daily-market-monitors.cloud.run`:

| Lane | Live Dashboard Briefing | Gap Covered by This Playbook |
| :--- | :--- | :--- |
| **Stocks Watchlist** ([`data/watchlist.json`](../data/watchlist.json)) | `https://daily-market-monitors.cloud.run` (`<ticker>.md`) | **Section A:** Intraday Search AI Mode alerts between daily `06:20 HKT` DAG runs |
| **Cloud GPU Rental Pricing** | `gpu-rent.md` | **Section A:** Spot/OD repricing, Ornn OCPI/OTPI shifts & NVIDIA financing alerts |
| **FedWatch & US Rates** | `fedwatch.md` | **Section C:** 2027 FOMC & OPEX Calendar sync + `06:45 HKT` voice brief |
| **AI Credit Stress / Positioning / Cybersecurity** | `ai-credit.md`, `positioning.md`, `cybersecurity.md` | **Section B:** Native Markdown review, comments & diffs in Drive/Docs |

---

## Section A — Intraday Search AI Mode Watchlist Alerts (Tip #19)

Between the **06:20 HKT** daily DAG finish and the next morning's run—especially during **US pre-market (16:00–21:30 HKT)** and **US cash/after-hours (21:30–06:00 HKT)**—use **Google Search AI Mode** ongoing alerts to catch breaking SEC filings, credit regime breaks, and GPU price cuts before the next cycle.

### Quick Setup
1. Open **Google Search → AI Mode** on desktop or mobile.
2. Paste one prompt below per monitoring lane and enable **ongoing updates / follow-up alerts** (or pin the thread to re-run at US pre-market 20:30 HKT and US close 05:00 HKT).
3. Keep each alert tied to the latest quantitative thresholds on `https://daily-market-monitors.cloud.run` so you filter out recycled listicles.

### 1. `NBIS` — Nebius Group (CIK `0001513845`)
> **Illustrative baseline (`nbis.md`):** Last **$95.17** (-0.15%) · Short Interest **23.60%** (2.28 DTC) · 30d IV **85.1%** (IV Rank 14) · P/C OI **0.97** · Analyst Mean **$204.96** (21 Buy / 9 Hold / 0 Sell). Active catalysts: NVIDIA >9% stake, $778M Israel AI deal, customer-funded share of $42.5B buildout, 2027 pre-tax breakeven path, Jane Street 5.8% 13G (Dec 2).

```text
Monitor Nebius Group (NASDAQ: NBIS, CIK 0001513845) for breaking intraday catalysts between daily 06:20 HKT runs. Alert me immediately only on:
1. New SEC EDGAR filings (Form 6-K, 20-F, F-3/424B5 shelf or convertible offerings, Schedule 13D/13G institutional stakes, or Form 4/144 insider sales).
2. Material updates on NVIDIA's >9% stake, the $778M Israel AI deal, or customer prepayments / financing for the $42.5B data center buildout.
3. New hyperscaler/sovereign GPU capacity contracts, power/DC delivery delays, or analyst rating/target changes vs. the current $204.96 consensus.
Ignore generic retail commentary and recycled comparison articles. Return: timestamp (HKT), source URL, 2-bullet summary, and whether it is bullish, bearish, or dilution-related.
```

### 2. `BE` — Bloom Energy (CIK `0001664703`)
> **Current baseline (`be.md`):** Last **$212.42** (-2.34%) · Short Interest **8.57%** (1.50 DTC) · 30d IV **71.2%** (IV Rank 0) · P/C Vol **0.47** · Analyst Mean **$286.44** (26 Buy / 13 Hold / 1 Sell). Active catalysts: Off-grid AI data center fuel-cell demand, SpaceX power catalyst (Jefferies), Mizuho 2027 Top Long, Dec 17 Form 4 executive cluster sales (CCO, COO, CAO).

```text
Monitor Bloom Energy (NYSE: BE, CIK 0001664703) for breaking intraday catalysts. Alert me only on:
1. New behind-the-meter / off-grid AI data center fuel-cell orders, utility/hyperscaler/SpaceX power agreements, or backlog disclosures.
2. SEC Form 8-K, Form 4/144 insider selling clusters (following the Dec 17 executive sales), or debt/convertible refinancing news.
3. Major broker upgrades, downgrades, or price target revisions vs. the $286.44 consensus (especially Mizuho, Jefferies, or tier-1 energy/AI analysts).
4. Peer read-throughs from FuelCell Energy (FCEL) or grid-interconnection policy rulings affecting data center power timelines.
Summarize each alert in 3 bullets with exact MW/dollar figures and source links.
```

### 3. `EROC` — ERock, Inc. (CIK `0002110029`)
> **Current baseline (`eroc.md`):** Last **$8.77** (+6.69%) · Short Interest **56.02%** of float (16.12M shares, **5.02 DTC**) · Insider ownership **86.89%** · 30d IV **116.9%** (IV Rank 24) · P/C OI **0.23** · Analyst Mean **$17.67**. Active catalysts: Q3 $152.8M revenue & return to profit; heavy Dec 22 Form 4 conversions/sales by President, CFO, COO, and GC.

```text
Monitor ERock, Inc. (NYSE: EROC, CIK 0002110029) for high-impact intraday events—note the 56.02% short float and 5.02 days-to-cover squeeze profile. Alert me only on:
1. New SEC Form 4, Form 144, S-1/S-3 registration, or lockup-release filings (especially follow-on sales after the Dec 22 officer conversions/disposals).
2. Earnings release date confirmations, guidance updates following Q3's $152.8M revenue and return to profitability, or major customer/infrastructure contract wins.
3. Trading halts, abnormal volume spikes (>3x the 3.21M average), or short-squeeze / borrow-fee reports.
Keep alerts concise: filing/event type, share count or dollar impact, and source URL.
```

### 4. `RKT` — Rocket Companies (CIK `0001805284`)
> **Current baseline (`rkt.md`):** Last **$15.64** (+1.82%) · Short Interest **16.70%** (4.65 DTC) · 30d IV **41.8%** (IV Rank 0) · P/C Vol **0.23** / P/C OI **0.20** · Analyst Mean **$16.62**. Active catalysts: Upcoming S&P 500 inclusion flows, macro sensitivity to **10Y UST at 5.04%** and **30Y UST at 5.43%**, Dec 18 S-8 filing & Daniel Gilbert Dec 4 13D/A.

```text
Monitor Rocket Companies (NYSE: RKT, CIK 0001805284) ONLY—strictly exclude Reckitt Benckiser (LSE: RKT) news. Alert me on:
1. S&P 500 inclusion timeline updates, index rebalance effective dates, and estimated passive inflow figures.
2. SEC filings (Form 8-K, Form 4, Schedule 13D/A involving Daniel Gilbert, or equity/debt issuance).
3. US mortgage rate moves (30Y fixed MBA/Freddie Mac weekly prints), 10Y Treasury yield breaks above 5.15% or below 4.85% (current: 5.04%), and FOMC speaker remarks shifting Jan/Mar 2027 hike odds.
Output: event, rate/flow impact on NYSE: RKT, and link.
```

### 5. `NVDA` & `AVGO` — AI Semiconductors (`data/watchlist.json`)
> **Active watchlist CIKs:** `NVDA` (`0001045810`), `AVGO` (`0001730168`) — pull live price, IV, OI walls, and XBRL inventory trajectory from `https://daily-market-monitors.cloud.run`.

```text
Monitor NVIDIA (NASDAQ: NVDA, CIK 0001045810) and Broadcom (NASDAQ: AVGO, CIK 0001730168) for breaking intraday catalysts between daily 06:20 HKT runs. Alert me only on:
1. SEC Form 8-K, 10-Q/10-K, or Form 4 filings affecting AI data-center revenue guidance, export controls/licensing, customer concentration, or balance-sheet/inventory build.
2. Hyperscaler CapEx revisions, CoWoS/HBM supply bottlenecks, Blackwell/Rubin rack ramp delays, or custom XPU/networking socket wins/losses.
3. Major broker upgrades/downgrades or sovereign/enterprise AI cluster announcements with concrete dollar or GW figures.
Ignore generic retail recap articles. Return: ticker, timestamp (HKT), source URL, and 2-bullet read-across.
```

### 6. AI Credit Stress — CoreWeave (`CRWV`) & Oracle (`ORCL`) 5Y CDS & Debt Issuance
> **Illustrative baseline (`ai-credit.md`):** Regime **`ELEVATED`** · `CRWV` 5Y CDS **1,154.4 bp** (61.8% implied 5Y default) / 5Y Cash Bond (`9.75% Oct '31 144A`, B1/B) **1,065.1 bp G-Spread** · `ORCL` 5Y CDS **356.5 bp** (25.7% implied default) / 5Y Cash Bond (`7.45% Nov '31`, Baa2/BBB-) **314.1 bp G-Spread** · Hyperscaler 4-name avg **79.2 bp CDS / 54.4 bp 5Y bond**.

```text
Monitor AI infrastructure credit markets for CoreWeave (CRWV), Oracle (ORCL), SoftBank (SFTBY), and major AI data center SPVs. Alert me immediately on:
1. CoreWeave 5Y CDS crossing below 1,000 bp (regime normalization—bullish NBIS multiple read-through) or above 1,300 bp (acute stress), or major price moves in the CRWV 9.75% Oct 2031 144A bond (current ~81.00 / 15.52% YTM).
2. Oracle 5Y CDS crossing below 300 bp (normalization) or above 400 bp (fallen-angel stress—read-through to BE and EROC), or Moody's/S&P/Fitch rating outlook changes on ORCL (currently Baa2/BBB-).
3. New high-yield bond offerings, GPU-backed debt facilities, covenant amendments, or distressed-debt headlines involving neoclouds or NVIDIA's $118B AI financing exposure.
Include exact spread/yield numbers, regime implication (NORMALIZING / ELEVATED / ACUTE STRESS), and read-across to NBIS, BE, and EROC.
```

### 7. Cloud GPU Spot & On-Demand Pricing (`H100` / `B200` / `B300` / `NVL72`)
> **Current baseline (`gpu-rent.md`):** **Ornn OCPI Settle** `B300` **$9.75** · `B200` **$7.73** · `H200` **$4.46** · `H100 SXM` **$2.62** · **Gloom List / Settle:** `B300` **$10.69 / $8.06**, `B200` **$8.42 / $6.54**, `H100 SXM` **$4.25 / $3.20** · **Nebius OD:** `B300` **$9.50**, `B200` **$8.50**, `H100 SXM` **$4.50** · **CoreWeave NVL72 Spot:** `GB200` **$5.85**, `GB300` **$7.69**.

```text
Monitor cloud GPU rental pricing and neocloud compute supply across Ornn OCPI (transacted neocloud settles), Ornn OTPI (Closed vs. Open inference token pricing, 5D-median smoothed), Gloom GPU Index & Daily Settle, Nebius AI Cloud, and CoreWeave. Alert me on:
1. Official on-demand or spot rate changes for NVIDIA B300 (current Nebius $9.50, Ornn OCPI $9.75, Gloom index $10.69), B200 (Nebius $8.50, OCPI $7.73, index $8.42), H200 SXM (Nebius $5.40, OCPI $4.46), or H100 SXM (Nebius $4.50, OCPI $2.62, index $4.25).
2. Ornn OCPI 30D smoothed clearing drift crossing ≤ -8% (Collateral Regime IMPAIRED haircut), single-day drops >5%, or same-vendor Gloom list-to-settle discounts widening beyond -30% (currently -22.3% to -24.7%).
3. Ornn OTPI Closed Composite 1M (5D-median) drift dropping ≤ -15% alongside Blackwell OCPI weakness (distinguishes frontier AI demand erosion from benign open-weight deflation).
4. Strategic shifts in NVIDIA direct GPU rentals, GB200/GB300 NVL72 rack availability, or neocloud CapEx/financing pauses (e.g., SoftBank Ohio DC or hyperscaler cluster cancellations).
Format as a 1-line price delta plus a 2-sentence read-across for NBIS pricing power.
```

### Intraday Alert Triage Cheatsheet

| Signal | Trigger Threshold | Immediate Desk Action |
| :--- | :--- | :--- |
| **`CRWV` 5Y CDS** | `< 1,000 bp` or `> 1,300 bp` | Reassess `NBIS` valuation overhang / neocloud beta sizing |
| **`ORCL` 5Y CDS** | `< 300 bp` or `> 400 bp` | Check fallen-angel risk read-through to `BE` & `EROC` |
| **10Y UST Yield** | `< 4.85%` or `> 5.15%` (now `5.04%`) | Re-evaluate `RKT` mortgage beta & high-duration AI names |
| **Ornn OCPI / Settle** | `≤ -8%` 30D OCPI drift, `> ±5%` 1D move, or Nebius list change | Audit `NBIS` unit economics vs. Ornn OCPI & CoreWeave |
| **Ornn OTPI (5D Med)** | Closed 1M `≤ -15%` or Closed/Open moat compressing sharply | Separate frontier demand erosion from open-weight deflation |
| **SEC Form 4 / S-3 / F-3** | Any new shelf or officer cluster sale | Run `/dilution-check` (see `playbooks/02-chrome-skills-prompts.md`) |

---

## Section B — Native Markdown Review in Google Drive & Docs (Tip #5)

Because every daily monitor serves clean GitHub-Flavored Markdown on `https://daily-market-monitors.cloud.run` (synced via Firestore), you can copy or export briefings and archive them **natively in Google Drive and Google Docs without converting them to `.gdoc`**.

### Step-by-Step Review Workflow
1. **Sync or Drop Reports into Drive (Keep `.md` Extension)**
   - Create a Drive folder: `Daily Market Monitors/Daily Reports/`.
   - Copy or save daily Markdown snapshots from `https://daily-market-monitors.cloud.run` (macro reports plus active tickers from [`data/watchlist.json`](../data/watchlist.json)) into Drive.
   - **Do not** enable "Convert uploads to Google Docs editor format" in Drive Settings—keep them as native `.md` files so tables and headings stay clean.
2. **Fast Morning Scan via Drive Preview**
   - Double-click any `.md` file in Google Drive to open the **rendered Markdown preview**—all pipe tables (e.g., the 8-meeting Kalshi FOMC probability grid in `fedwatch.md`, the TRACE/CDS tapes in `ai-credit.md`, and the Ornn/Gloom/neocloud GPU pricing matrix in `gpu-rent.md`) and clickable SEC EDGAR / news links render cleanly.
3. **Deep Review & Inline Comments in Google Docs**
   - Click **Open with → Google Docs** to edit or review the `.md` file directly in Docs while preserving its Markdown structure.
   - Highlight specific rows to drop timestamped **Comments (`Ctrl+Alt+M` / `Cmd+Option+M`)** for trade-plan accountability, for example:
     - On `ai-credit.md`: *"CRWV 5Y CDS tightened -178.0 bp 1M to 1,154.4 bp; watch 1,000 bp break for NBIS add."*
     - On `eroc.md`: *"Four officers filed Form 4 conversions/sales on Dec 22 with 56.02% short float—size conservatively into Q4 print."*
     - On `rkt.md`: *"Ignore LSE:RKT Reckitt RSS headlines; focus on S&P 500 inclusion date & 10Y UST 5.04%."*
4. **Track Regime Shifts with Version History**
   - When you upload a newer day's `ai-credit.md` or `gpu-rent.md` with the same filename in Drive, Drive automatically stores it as a new version (right-click → **File information → Manage versions** or **File → Version history** inside Docs).
   - Compare weekly snapshots side-by-side to audit how `ORCL` 5Y CDS, `B300` settle rates, or `NBIS` short interest drifted over time—without manually building a changelog.
5. **Chart Visibility Note**
   - Trend SVGs are served live via `https://daily-market-monitors.cloud.run/api/*.svg` (Firestore-backed). Keep the hosted dashboard open in an adjacent tab while annotating Markdown snapshots in Docs.

---

## Section C — Gemini Agent & Gemini Live Calendar Sync (Tips #16 & #13)

Use **Gemini Agent (Tip #16)** with Google Calendar connected to keep every macro rate decision, earnings release, and monthly OPEX on your HKT calendar—then run **Gemini Live (Tip #13)** at **06:45 HKT** right after the **06:20 HKT** daily DAG finishes.

### 1. Sync 2027 FOMC Meetings from `fedwatch.md` (Gemini Agent — Tip #16)

Illustrative Kalshi base cases from `fedwatch.md` on `https://daily-market-monitors.cloud.run` (refresh from today's live report before syncing):

| Meeting | Kalshi Base Case | Cum. Implied Move | Announcement Time (HKT) |
| :--- | :--- | ---: | :--- |
| **Jan 2027** | **Hike 25bp (86.3%)** · Hold 11.2% | +22 bps | **03:00 HKT** (+1d, EST) |
| **Mar 2027** | **Hike 25bp (60.9%)** · Hold 34.2% | +36 bps | **02:00 HKT** (+1d, EDT) |
| **Apr 2027** | **Hold (64.8%)** · Hike 25bp 24.4% | +40 bps | **02:00 HKT** (+1d, EDT) |
| **Jun 2027** | **Hold (61.9%)** · Hike 25bp 31.2% | +46 bps | **02:00 HKT** (+1d, EDT) |
| **Jul 2027** | **Hold (81.9%)** · Cut 25bp 11.6% | +45 bps | **02:00 HKT** (+1d, EDT) |
| **Sep 2027** | **Hold (80.5%)** · Cut 25bp 13.2% | +42 bps | **02:00 HKT** (+1d, EDT) |
| **Oct 2027** | **Hold (87.9%)** · Cut 25bp 9.2% | +40 bps | **02:00 HKT** (+1d, EDT) |
| **Dec 2027** | **Hold (90.5%)** · Cut 25bp 6.5% | +39 bps | **03:00 HKT** (+1d, EST) |

**Copy-paste prompt for Gemini Agent:**
```text
Look up the official Federal Reserve 2027 FOMC meeting schedule for all 8 meetings (Jan, Mar, Apr, Jun, Jul, Sep, Oct, Dec 2027) and create Google Calendar events on my calendar in Hong Kong Time (Asia/Hong_Kong, UTC+8):
- Event title format: "FOMC Rate Decision — [Month 2027]"
- Event time: 2:00 PM ET statement converted to HKT (03:00–04:00 HKT the next morning during US Standard Time for Jan & Dec 2027; 02:00–03:00 HKT the next morning during US Daylight Saving Time for Mar–Oct 2027).
- Add a 24-hour reminder ("Check FedWatch on daily-market-monitors.cloud.run, 10Y UST, and RKT positioning").
- In each event description, include the current Kalshi baseline from my latest FedWatch report (example: Jan 2027 Hike 25bp / Mar 2027 Hike 25bp / Apr–Dec 2027 Hold; tag Mar/Jun/Sep/Dec as SEP / Dot Plot).
Confirm the exact dates and HKT times before creating any duplicate events.
```

### 2. Sync Watchlist Earnings & Monthly OPEX (Gemini Agent — Tip #16)

**Copy-paste prompt for Gemini Agent:**
```text
Create Google Calendar events in Hong Kong Time (Asia/Hong_Kong) for upcoming trading catalysts across my active watchlist (data/watchlist.json) and macro bellwethers:
1. Next confirmed or estimated earnings release dates for:
   - Watchlist: NBIS (Nebius Group — neocloud), BE (Bloom Energy — off-grid AI power), EROC (ERock, Inc. — high short-float power/infra), RKT (Rocket Companies — mortgage/rates beta), NVDA (NVIDIA — AI semis/Blackwell ramp), AVGO (Broadcom — custom AI XPUs/networking).
   - Credit bellwethers: ORCL (Oracle 5Y CDS), CRWV (CoreWeave 5Y CDS).
   Mark unconfirmed dates as "[Est.]" and set a 48-hour reminder to review SEC EDGAR filings and options IV Rank.
2. Monthly US Equity Options Expiration (OPEX) for Jan–Jun 2027 (3rd Friday of each month, set at 21:30 HKT US open, tagging Mar & Jun as "Quad Witching"). In the description note: "Check high-OI watchlist tickers and VIXpiration/OPEX pin risk on daily-market-monitors.cloud.run."
```

### 3. Morning 06:45 HKT Voice Rundown (Gemini Live — Tip #13)

Run this in **Gemini Live** (mobile or desktop voice mode) at **06:45 HKT** right after the **06:20 HKT** daily DAG finishes, while commuting or prepping for the day:

```text
Good morning—give me a crisp 90-second HK morning market desk briefing in plain spoken English. Check my Google Calendar for any FOMC, earnings, or OPEX events in the next 72 hours, then walk me through overnight developments across my desk pillars:
1. Active watchlist movers & filings: NBIS, BE, EROC, NYSE: RKT (skip Reckitt Benckiser), NVDA, and AVGO.
2. US Rates & FedWatch: Any shift in 10Y nominal/real Treasury yields or FOMC hike/cut odds.
3. AI Credit Stress: Whether CoreWeave 5Y CDS (1,000/1,300 bp bands) or Oracle 5Y CDS (300/400 bp bands) moved toward regime thresholds.
4. GPU Compute Pricing & Positioning: Any overnight Ornn OCPI/OTPI or neocloud pricing headlines and major VIX/SPX positioning shifts.
End with my top 2 action items before US pre-market opens at 16:00 HKT. Ask me if I want to drill into any single ticker.
```

---

*Related playbooks: [`01-google-sheets-ai-comps.md`](./01-google-sheets-ai-comps.md) · [`02-chrome-skills-prompts.md`](./02-chrome-skills-prompts.md) · [`04-gemini-notebooks-and-thesis-hubs.md`](./04-gemini-notebooks-and-thesis-hubs.md)*
