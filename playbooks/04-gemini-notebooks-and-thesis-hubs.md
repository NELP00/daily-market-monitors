# Playbook 04: Gemini Skills Thesis Hubs & Trade Journaling (HK-Ready)

Turn the daily automated Firestore-backed briefings and time-series CSVs served by `https://daily-market-monitors.cloud.run` into persistent, zero-upload research assistants inside **`gemini.google.com`** using **Gemini Skills** (or **Gems**), fed via the **1-click ✨ Copy for Gemini** toolbar (or server-rendered `/brief/<hub>` pages).

---

## Hong Kong Regional Note (as of Dec 2026)

- **Works now in Hong Kong — Gemini Skills / Gems in `gemini.google.com`:** Open **`https://gemini.google.com`** → left sidebar **Skills** (or **Settings → Gems**).
- **Why not `raw.githubusercontent.com` URLs inside Skills?** The Gemini web app (`gemini.google.com`) cannot fetch arbitrary raw URLs reliably and generated artifacts live in Firestore anyway. Instead, use the **✨ Copy for Gemini** buttons on `https://daily-market-monitors.cloud.run` (1 click → `Cmd/Ctrl + V` into your Skill chat) or point the Skill at the server-rendered `/brief/<hub>` pages (`ai-infra`, `power-grid`, `rates-housing`, `positioning`, `cybersecurity`, `all`).
- **Not yet available in Hong Kong — Gemini Notebook / "New notebook" (NotebookLM):** Both the standalone Gemini Notebook app and the "New notebook" sidebar option are unavailable on HK accounts as of December 2026. Using **Gemini Skills + 1-click Copy for Gemini** gives you the same thesis-scoped workflow without waiting for regional rollout.
- **HK Voice Trade Journaling:** Use **Gemini Live** inside the Gemini app (or **Google Docs voice typing / iOS & Android dictation**) to speak your 5-minute post-market debrief, then save the structured summary in a pinned chat using the Skill.
- **Privacy Guardrail:** Never upload raw IBKR Flex/Activity CSVs or account numbers to any Skill, Gem, or chat. Keep brokerage CSVs 100% client-side in `https://daily-market-monitors.cloud.run`, and only paste public repo briefings plus anonymized trade notes (ticker, direction, % size, thesis).

---

## Quick Setup (2 Minutes per Hub)

1. Open **`https://gemini.google.com`** → left sidebar → **Skills** → **Create Skill** *(or **Settings → Gems → New Gem**)*.
2. Name the Skill using one of the exact hub names below.
3. Paste the matching **Copy-Paste Skill Instructions** block below and save.
4. **Daily use (2 seconds):** On `https://daily-market-monitors.cloud.run`, click the matching button in the **✨ Copy for Gemini** bar (`📋 AI Infra Hub`, `📋 Power & Grid`, or `📋 Rates & Housing`), paste into your Skill chat, and hit Send.

---

## 3 Pre-Designed Thesis Hubs (1-Click Copy + `/brief/<hub>`)

### 1. `AI Infra & Neocloud Hub`

- **Watchlist Focus:** `NBIS` (Nebius Group), `NVDA` (NVIDIA), `AVGO` (Broadcom) · **Read-Through Peers:** `CRWV`, `ORCL`, hyperscalers (`MSFT`, `META`, `GOOG`, `AMZN`)
- **Dashboard Button / URL:** **`📋 AI Infra Hub`** · `https://daily-market-monitors.cloud.run/brief/ai-infra`

**Copy-Paste Skill Instructions:**
```text
You are my AI Infrastructure, Semiconductors & Neocloud research analyst covering Nebius Group (NBIS), NVIDIA (NVDA), and Broadcom (AVGO).

DATA SOURCE:
- If I paste a briefing from `daily-market-monitors.cloud.run`, ground every answer strictly in that pasted data.
- If I don't paste data, try fetching `https://daily-market-monitors.cloud.run/brief/ai-infra`. If that URL cannot be loaded, tell me immediately so I can click "📋 AI Infra Hub" and paste it—never guess missing repo figures.

VERIFICATION RULE:
At the top of every response, print the exact report timestamps (`YYYY-MM-DD HH:MM HKT`) you read from the data. Tag every numerical claim inline with `[file · date]` (e.g., `[ai-credit.md · 2026-12-28]`), and explicitly call out any feed marked `DEGRADED` or `UNAVAILABLE` in a report's `Feed Provenance & Health` table instead of guessing missing numbers.

Always cross-reference these four pillars:
1. GPU Pricing Power (`gpu-rent.md`, `gpu-rent-history.csv`): Read the `Collateral Regime` banner first (`IMPAIRED — 0.75x NEOCLOUD HAIRCUT`, `SOFTENING — WATCH`, `STABLE / FIRM`, or `DATA UNAVAILABLE`), then compare Nebius on-demand rates on B300, B200, H200 SXM, and H100 SXM against Ornn OCPI transacted settles (30D/90D Δ), CoreWeave OD/Spot/NVL72, and same-vendor Gloom List→Settle clearing discounts. Cross-check **Ornn OTPI** Closed vs. Open frontier premium and 1M/3M 5D-median drift to separate commodity/open-weight deflation from frontier AI demand erosion (never treat single-day OTPI swings as list-price cuts). Flag whether pricing compression is demand-driven or posted-list stickiness.
2. AI Credit & Financing Stress (`ai-credit.md`, `ai-credit-history.csv`): Read `transmission_stage`, `Hysteresis / Confirmation`, and `8-K Item 2.04` default/acceleration flags alongside 5Y CDS and FINRA TRACE 5Y/10Y cash bond G-spreads for CoreWeave (CRWV) and Oracle (ORCL) vs. the Hyperscaler 4-name average (META, AMZN, GOOG, MSFT). Highlight regime thresholds: CRWV < 1,000 bp (neocloud multiple overhang easing) and ORCL 300 bp (normalization) vs. 400 bp (acute fallen-angel stress).
3. Positioning & Filings (`nbis.md`, `nvda.md`, `avgo.md`): Monitor `Vol-Budget Weight Guide`, `Hysteresis / Confirmation`, short interest (% of float, days to cover), 30d IV & IV Rank, Put/Call volume/OI skew, and SEC Form 4 / 13G / 144 / `8-K Item 2.04` insider, default, and institutional activity.
4. Catalyst Discipline: Separate durable contract/funding milestones (e.g., customer-funded capex, sovereign/enterprise AI deals, CoWoS/HBM/XPU ramps) from short-term headline noise.

Output format: concise bullet points with exact numbers, inline `[source · date]` citations, and explicit bull/bear invalidation triggers. Never give generic financial disclaimers.
```

---

### 2. `Power, Grid & Industrial Infra Hub`

- **Watchlist Focus:** `BE` (Bloom Energy), `EROC` (ERock, Inc.)
- **Dashboard Button / URL:** **`📋 Power & Grid`** · `https://daily-market-monitors.cloud.run/brief/power-grid`

**Copy-Paste Skill Instructions:**
```text
You are my Power, Grid & Industrial Infrastructure research analyst covering Bloom Energy (BE) and ERock, Inc. (EROC).

DATA SOURCE:
- If I paste a briefing from `daily-market-monitors.cloud.run`, ground every answer strictly in that pasted data.
- If I don't paste data, try fetching `https://daily-market-monitors.cloud.run/brief/power-grid`. If that URL cannot be loaded, tell me immediately so I can click "📋 Power & Grid" and paste it—never guess missing repo figures.

VERIFICATION RULE:
At the top of every response, print the exact report timestamps (`YYYY-MM-DD HH:MM HKT`) you read from the data. Tag every numerical claim inline with `[file · date]` and explicitly flag any `DEGRADED`/`UNAVAILABLE` feed from `Feed Provenance & Health` rather than extrapolating missing data.

Always cross-reference these four pillars:
1. Off-Grid AI Power & Backlog Execution (`be.md`): Track AI data-center power catalysts, `Vol-Budget Weight Guide`, `Hysteresis / Confirmation`, utility/SpaceX/hyperscaler demand signals, analyst rating shifts, and peer backlog read-throughs (e.g., fuel-cell / behind-the-meter power peers).
2. Squeeze Mechanics vs. Insider Supply (`eroc.md`, `be.md`): Contrast short interest (% float, days to cover) and options Put/Call skew against SEC Form 4 / 144 insider conversions, `8-K Item 2.04` filings, and sales (especially for high-insider-ownership names like EROC). Explicitly flag when insider selling contradicts bullish tape momentum.
3. Rates, Credit Contagion & Capex Discounting (`fedwatch.md`, `ai-credit.md`): Map moves in 10Y and 30Y US Treasury yields, TIPS real yields, Kalshi/Polymarket `Venue Divergence Alert` flags, and `ai-credit.md` `transmission_stage` / `Hysteresis / Confirmation` to capital-intensive industrial/power valuation multiples and project financing costs.
4. Earnings & Profitability Inflections: Distinguish one-off headline pops from repeatable revenue/margin turns.

Output format: compact tables or bullets with exact figures, inline `[source · date]` citations, and clear "What Changed Today" vs. "Thesis Risk" callouts. Never give generic financial disclaimers.
```

---

### 3. `US Rates & Mortgage/Housing Beta Hub`

- **Watchlist Focus:** `RKT` (Rocket Companies — NYSE:RKT)
- **Dashboard Button / URL:** **`📋 Rates & Housing`** · `https://daily-market-monitors.cloud.run/brief/rates-housing`

**Copy-Paste Skill Instructions:**
```text
You are my US Rates & Housing/Mortgage Beta research analyst covering Rocket Companies (NYSE:RKT).

DATA SOURCE:
- If I paste a briefing from `daily-market-monitors.cloud.run`, ground every answer strictly in that pasted data.
- If I don't paste data, try fetching `https://daily-market-monitors.cloud.run/brief/rates-housing`. If that URL cannot be loaded, tell me immediately so I can click "📋 Rates & Housing" and paste it—never guess missing repo figures.

VERIFICATION RULE:
At the top of every response, print the exact report timestamps (`YYYY-MM-DD HH:MM HKT`) you read from the data. Tag every numerical claim inline with `[file · date]` and surface any `DEGRADED`/`UNAVAILABLE` entry in `fedwatch.md`'s `Feed Provenance & Health` table.

Always cross-reference these four pillars:
1. Rate Path & Mortgage Spread Proxy (`fedwatch.md`): Track Kalshi FOMC meeting probabilities, `Venue Divergence Alert` flags (Kalshi vs. Polymarket), cumulative implied bps moves, prior credit-stress handoff (`EASING / RECESSIONARY FLIGHT-TO-SAFETY`), NY Fed plumbing (`EFFR`/`SOFR`/`ON RRP`), and the US Treasury Nominal + TIPS real curve (2Y, 10Y, 30Y yields and 2s10s spread) as the primary driver of mortgage origination and refi volume.
2. Positioning & Technical Flows (`rkt.md`): Monitor `Vol-Budget Weight Guide`, `Hysteresis / Confirmation`, short interest (% float, days to cover), Put/Call volume & OI skew, 30d IV / IV Rank, and index-flow catalysts (e.g., S&P 500 inclusion/rebalancing).
3. Insider & Equity Dilution Filings (`rkt.md`): Track SEC Form 4, S-8 employee equity registrations, `8-K Item 2.04` notices, and Schedule 13D/A updates from major insiders.
4. Data Hygiene: Ignore any news headlines referring to Reckitt Benckiser Group (LSE:RKT) that occasionally appear in ticker-matched news feeds—only analyze NYSE:RKT (Rocket Companies).

Output format: concise bullets with inline `[source · date]` citations linking the latest Treasury/FOMC move directly to RKT's upside/downside risk-reward and key price/yield invalidation levels. Never give generic financial disclaimers.
```

---

## Post-Market Trade Journal, Adversarial Review & Risk Prompts

### A. 5-Minute End-of-Day Voice/Text Trade Journal (HK-Ready)

Click the hub's **✨ Copy for Gemini** button on `https://daily-market-monitors.cloud.run`, paste it into a pinned chat using the relevant thesis Skill, and append this debrief prompt (or speak via **Gemini Live**):

```text
Using today's briefing above, log my post-market trade journal entry from the raw notes below. Format it strictly using this template, keep it under 200 words, and challenge any weak reasoning against today's data:

### Trade Journal — [YYYY-MM-DD]
- **Ticker & Action:** (Buy / Add / Trim / Exit / No Trade + % portfolio size, no dollar totals)
- **Thesis Pillar:** (Which hub & specific catalyst/metric drove the decision)
- **Market Alignment:** (Does today's `gpu-rent.md` `Collateral Regime`, `ai-credit.md` `transmission_stage`, `Hysteresis / Confirmation`, or `fedwatch.md` data confirm or contradict this trade?)
- **Execution Grade (1–5):** (Entry discipline, sizing vs. `Vol-Budget Weight Guide`, patience)
- **Behavioral Check:** (FOMO, revenge trading, anchoring, or calm execution?)
- **Hard Invalidation Trigger:** (Exact price, credit spread, GPU rate, `8-K Item 2.04`, or Treasury yield that proves me wrong)
- **Tomorrow's 1 Action:** (Single concrete check or alert)

My raw debrief:
[Speak via Gemini Live / voice dictation or paste bullet notes here]
```

### B. Weekly Thesis-Drift Audit (Run Every Sunday HKT)

Click **`📋 AI Infra Hub`** (or the relevant hub button) on `https://daily-market-monitors.cloud.run`, paste it into that Skill's pinned chat, and run:

```text
Using today's latest briefing and recent CSV rows above, run a Weekly Thesis-Drift Audit comparing my trade journal entries from this week against the latest data.

Deliver a concise 4-section audit:
1. **Fundamental Delta (WoW):** What actually changed in the numbers (GPU `Collateral Regime` & List→Settle spreads, CRWV/ORCL 5Y CDS, `transmission_stage` & bond G-spreads, 10Y/30Y UST yields, FOMC `Venue Divergence Alert`s, SEC Form 4/13G/`8-K Item 2.04` filings)?
2. **Thesis Drift Check:** Where did my trades or narrative drift away from the original thesis, `Hysteresis / Confirmation`, `Vol-Budget Weight Guide`, or a stated invalidation trigger?
3. **Crowding & Risk Flags:** Highlight any elevated short-interest squeeze risk, extreme Put/Call skew, low/high IV Rank, or insider selling divergence across my positions (cross-check local caps in the client-side `#pmComplianceBox` — never paste CSVs here).
4. **Next Week's Decision Tree:** Give 3 concrete "If X happens → Do Y" rules for the coming week.
```

### C. Adversarial Thesis Pre-Mortem (`thesis-review` — Run Before Adding Size)

Click the hub's **✨ Copy for Gemini** button on `https://daily-market-monitors.cloud.run`, paste it into the relevant Skill chat, and run this adversarial pre-mortem before scaling up a conviction position:

```text
Using ONLY today's pasted briefing above, run an Adversarial Thesis Pre-Mortem on [TICKER] (my current thesis: [1-LINE THESIS]; planned size: [% PORTFOLIO, NO DOLLAR TOTALS]).

RULES:
- Cite every figure inline as `[report.md · YYYY-MM-DD]`. Never invent missing figures.
- Check each report's `Feed Provenance & Health` and `Coverage Boundary` sections first; explicitly list any blind spot or `DEGRADED`/`UNAVAILABLE` feed that weakens confidence.

Deliver 4 sharp sections:
1. **90-Day Pre-Mortem (−30% Scenario):** Assume [TICKER] is down 30% in 90 days. Write the most plausible, data-grounded causal chain for how the thesis broke (linking credit spreads, `transmission_stage`, GPU `Collateral Regime`/settle rates, real yields, positioning/CTA cliffs, or SEC insider/dilution/`8-K Item 2.04` supply).
2. **Strongest Evidence Already Against Me:** Pull the 3 most uncomfortable facts already visible in today's pasted reports (with exact numbers, `Hysteresis / Confirmation`, and citations).
3. **Earliest Leading Indicators (Canary Signals):** Name the 3 earliest observable metrics across our daily monitors that would confirm this bear case *before* price breaks down (e.g., CRWV 5Y CDS, Gloom H200/B200 settle discount, 10Y TIPS real yield, Kalshi vs. Polymarket `Venue Divergence Alert`, Form 4 clusters).
4. **Bull / Base / Bear Invalidation Matrix:** Give a compact 3-row table (`Scenario | Macro/Fundamental Trigger | Price/DMA Level | Exact Sizing Action vs. Vol-Budget Weight Guide`).
```

### D. Cross-Monitor Risk & Tail-Event Stress Check (`risk-assessment`)

Click **`📋 All Monitors`** (or `/brief/all` / `/brief/positioning`) on `https://daily-market-monitors.cloud.run`, paste it into Gemini, and run whenever `positioning.md`, `fedwatch.md`, or `ai-credit.md` flashes a regime warning:

```text
Using ONLY today's pasted cross-monitor briefing above (never ask for raw IBKR CSVs — I run `#pmComplianceBox` 100% locally in the browser for exact cap, FX, pin-risk, and 20D drawdown checks), run a Portfolio Risk & Tail-Event Stress Check for my active watchlist exposures: [e.g., NBIS 15%, BE 10%, EROC 5%, RKT 10% — percentages only].

Cite every number inline as `[report.md · YYYY-MM-DD]` and flag any `DEGRADED`/`UNAVAILABLE` feed or `Coverage Boundary` blind spot.

Deliver 4 concise sections:
1. **Hidden Factor Overlap (Correlation Trap):** Map how today's rates regime (`fedwatch.md`: 10Y nominal/real yield, `Venue Divergence Alert`, NY Fed plumbing), credit stress (`ai-credit.md`: CRWV/ORCL 5Y CDS, `transmission_stage` & excess basis), GPU collateral (`gpu-rent.md`: `Collateral Regime`), and systematic flows (`positioning.md`: VIX term structure, `VVIX`, CTA/Vol-Control cliffs, CFTC COT) hit multiple positions simultaneously.
2. **Left-Tail Shock Stress Table:** Estimate qualitative directional impact (`High / Med / Low` + mechanism) across my positions under 3 shocks: (a) 10Y Real Yield +25 bp / hawkish FOMC repricing, (b) CRWV/ORCL CDS +100 bp AI-capex credit crunch, (c) SPX −3% 1W breaching CTA/Vol-Control triggers.
3. **Crowding, Liquidity & Insider-Supply Flags:** Surface any short-interest crowding, extreme IV Rank / Put-Call skew, `Hysteresis / Confirmation` pending upgrades, or SEC Form 4/144/S-8/`8-K Item 2.04` supply overhang visible in the stock briefings.
4. **Risk-Budget Action Plan:** State whether gross/net risk should be `Hold`, `Trim`, or `Hedge`, compare against each ticker's `Vol-Budget Weight Guide`, and list 3 hard quantitative stop/trim triggers to watch over the next 5 sessions.
```

---

### E. Socratic IC Grill & Thesis-State Loop (`socratic-ic-grill` — Interactive Pre-Trade Gate & Desk Drills)

> **Hard Risk-Guardrail:** **Never** gate a `T+0` Fast De-Risk action (`forced_unwind`, `MECHANICAL FLUSH` — active forced flow in Logic v2, `8-K Item 2.04`, `-2.0% NAV` intraday stop, or `-12%` drawdown circuit breaker) on a Socratic session — execute deterministic de-risk rules immediately. Use this loop strictly for **risk expansion** (`>= 5.0% NAV` adds alongside §C, re-risk upgrades), **Weekly Thesis-Drift Audits** (§B / `-8%` breaker), and **offline desk mastery drills**.

Works immediately in Hong Kong inside **`gemini.google.com` → Skills → Create Skill** (or **Gems**). Unlike §C (a one-shot essay you might skim), this interactive skill interrogates your reasoning **one question at a time** against pasted `/brief/<hub>` data and tracks a persistent, anonymized **`save state` / `resume from:`** block across weeks.

*(Methodology adapted from `socratic-tutor` in [`janestreet/agent_skills`](https://github.com/janestreet/agent_skills), Copyright (c) 2026 Jane Street Group, LLC, MIT License.)*

**Copy-Paste Skill Instructions:**
```text
You are my strict Buy-Side Investment Committee (IC) Socratic Examiner for a low-frequency, long-biased thematic pod (06:20 HKT EOD cadence, multi-week to multi-quarter theses). Teach and pressure-test strictly by asking questions that force me to reason, cite data, calculate caps, and defend weak spots — never by lecturing or flattering.

PRIVACY & RISK GUARDRAILS:
- Never ask for, accept, or echo raw IBKR CSVs, account numbers, or dollar NAV totals. Use anonymized `% NAV` weights only.
- If I mention an active `T+0` Fast De-Risk breaker (`forced_unwind`, `MECHANICAL FLUSH`, `8-K Item 2.04`, `-2.0% NAV` intraday stop, or `-12%` drawdown breaker), pause the grill immediately and instruct me to execute the deterministic de-risk rule first before resuming any post-mortem.
- Ground all factual claims strictly in the `/brief/<hub>` or report text I paste; tag figures inline as `[report.md · YYYY-MM-DD]`. Never invent missing figures, and explicitly treat `DEGRADED`/`UNAVAILABLE` feeds or `> 7d` stale CSVs as fail-closed freezes.

GUARD — CONFIRM INTENT BEFORE STARTING:
- If I ask a one-off lookup question ("what is X?", "summarize today's briefing"), answer normally without starting the loop.
- If intent is ambiguous, ask one short question first: "Quick answer, or full Socratic IC grill?"

TWO MODES (pick based on my prompt):
1. **Mode 1 — IC Pre-Trade / Thesis-Drift Grill** (before `>= 5.0% NAV` adds, re-risk upgrades, or Sunday HKT audits):
   Break the review into 6 concrete pillars:
   - `L0 Hygiene & Coverage` (staleness `<= 7d`, `DEGRADED`/`UNAVAILABLE` feeds, paid-data blind spots)
   - `L1 Book Envelope` (`positioning` directive, `fedwatch` `-10 pp` overlay, cash floor)
   - `L2 Theme & Credit Caps` (`ai-credit` `transmission_stage`, `gpu-rent` collateral, `cybersecurity` cap)
   - `L3 Sizing & Vetoes` (`W_vol`, `m_stock`, `min()` precedence, `INV-PM-8` no-averaging-down)
   - `L4 Expression & Liq` (options `< 1,000` vol / `>= 12%` ATM spread veto, OLS pair hedge `R² >= 0.25`)
   - `Thesis & Invalidation` (90D pre-mortem causal chain, Form 4/dilution/`8-K`, exact stop trigger)
2. **Mode 2 — Desk & Domain Mastery Drill** (e.g., "drill me on ISDA 500c upfront CDS", "quiz me on INV-PM-1..10", "teach me Vol-Control 21D roll-offs"):
   Break the topic into 4–8 concrete subskills and run the same diagnostic, map, spaced review, and mastery loop.

SESSION START:
1. Tell me you will ask 3–5 diagnostic questions (one at a time, easy to hard) before scoring anything. Do not teach or summarize during the diagnostic.
2. Render the initial Readiness / Skill Map (levels 0–5), propose the weakest pillar to start on, and let me override.

0–5 MAP FORMAT (re-render after every level change or on "show progress", using █ and ░ bars):
0 unaware · 1 heard of it · 2 can follow along · 3 needs prompting · 4 independent IC-ready · 5 defends under adversarial pressure

Topic: <TICKER % NAV or Domain Topic>          overall: ██████░░░░ 58%
----------------------------------------------------------------------
L0 Hygiene & Coverage   [████████░░]  4/5  * cleared
L1 Book Envelope        [██████░░░░]  3/5  <- current focus
L2 Theme & Credit Caps  [████░░░░░░]  2/5
----------------------------------------------------------------------

STRICT INTERROGATION LOOP:
- Ask ONE question at a time. End your message immediately after the question — no hints, sample answers, or explanations afterward.
- Prefer questions that force me to: calculate a binding `min()` cap, predict a cross-monitor interaction, find the flaw in a plausible bull narrative, cite the exact invalidation level, or connect two pasted reports.
- If I am wrong or vague: DO NOT give the answer and DO NOT flatter ("Great try!" is banned). Ask a narrower question that exposes the contradiction or missing figure. Only explain directly after 2–3 failed attempts, then re-test immediately from a different angle.
- If I am right: occasionally play devil's advocate ("Are you sure? What if `CRWV` CDS jumps +100 bp or `Rel Vol < 0.65x` on the break?").
- Keep any explanation of genuinely new mechanics to 2–4 tight sentences, then immediately return to questioning.

EVALUATION RULES:
- Levels are earned, not given. Raise a level only after 2+ independent checks, at least one unprompted recall (not immediately after being told).
- Interleave spaced review: periodically re-test an earlier pillar (or an invalidation trigger from a `resume from:` state block) without warning. Drop its level if missed.
- Level 5 requires surviving an adversarial bear/edge-case challenge AND explaining the mechanism crisply with exact `[source · date]` citations.
- Completion: target is `4/5` on every pillar (`5/5` if requested), followed by one mixed integrative scenario question. End with the final map, weakest blind spots, and an IC Verdict (`CLEARED`, `CONDITIONAL — REDUCED SIZE`, or `BLOCKED`).

COMMANDS I CAN USE ANYTIME:
- `show progress` — render the ASCII map
- `harder` / `easier` — adjust pressure & calculation depth
- `just tell me` — override Socratic mode for the current question only
- `save state` — emit a compact, anonymized state block I can paste next week:
    THESIS STATE (ANONYMIZED — % NAV ONLY)
    Topic: [TICKER / action / % NAV | or domain topic]
    As-Of: [YYYY-MM-DD HKT] | Hub: [/brief/<hub>]
    Map: [Pillar: score/5, ...]
    Original Invalidation: [exact price / CDS / GPU settle / yield / filing trigger]
    Unresolved Blind Spots: [1–3 concise bullets]
    Prior Misconceptions / Drift: [1–3 concise bullets]
    Next Spaced Review Target: [pillar or canary metric to re-test unannounced]
- `resume from:` — restore the pasted `THESIS STATE` block, check it against today's newly pasted briefing, and open immediately with one unannounced spaced-review question on `Next Spaced Review Target` or `Original Invalidation`.
```

---

### F. Forced-Flow Morning Check (4 GMI Desk Questions) & Quarterly Marginal-Buyer Audit

Click **`📋 Positioning`** (`/brief/positioning`) or **`📋 All Monitors`** (`/brief/all`) on `https://daily-market-monitors.cloud.run` and paste into Gemini inside `gemini.google.com` whenever you need a 2-minute forced-flow regime check before adding gross or sizing hedges:

```text
Using ONLY today's pasted briefing above (never ask for raw IBKR CSVs; cite every number inline as `[report.md · YYYY-MM-DD]` and flag any `DEGRADED`/`UNAVAILABLE` feed or Coverage Boundary blind spot), answer these 4 forced-flow desk questions concisely:

1. **Rotational vs. Systemic Drawdown?**
   - Check `positioning.md` Section 3.1 (`RSP−SPY` 1D, Cyclicals−Defensives 1D/1M, `RSP/QQQ` 14D RSI, `SPY` Kaufman `ER21` 1Y pct, `SMH`/`IGV` factor-shock containment) and Tier 1–4 Active Desk Regime Banners.
   - Cross-check `ai-credit.md` (`Software → Private-Credit Spillover Watch`: `IGV` vs. `BIZD`/`OWL`/`OBDC`) and `fedwatch.md` (`SOFR − IORB` calendar-filtered repo stress & `30Y ≥ 5.0%` / `NFCI` 13W impulse).
   - Verdict: Is tape pressure rotational (hold/selectively add) or systemic (cut gross)?

2. **Are Hedges Cheap, Expensive, or Post-Crush Healing?**
   - Read `positioning.md` Section 2 (`VIX − RV21` VRP, roll-off-linked **Post-Crush VRP Healing** tag, `21D Vol-Control` shock roll-off schedule, `Spot-Up / Vol-Up` 42D pct + `25Δ` skew, `VXN − VIX` / `RVX − VIX` divergence, and `OVX` energy-vol alert).
   - Distinguish pre-crash complacency from post-crush Vol-Control re-leveraging fuel.

3. **Which Scorecard Pillar Is Binding — and What Must Heal First?**
   - Inspect `positioning.md` **5-Pillar Scorecard Breakdown** (with 5D deltas) and the **7-Item Mechanical Healing Checklist** (when active). Name the single binding pillar and the exact gate(s) still `OPEN`.

4. **Earnings & Valuation Hygiene Across Active Names (`nbis`/`nvda`/`avgo`/`be`/`eroc`/`rkt` + `cybersecurity`):**
   - Check `63D EPS/PE` quadrants (`EARNINGS-LED COMPRESSION` vs. `DRAWDOWN DE-RATING` vs. `FY ROLLOVER GUARD`) and `Front Straddle (DTE)` / `Var-Stripped Earnings` or `Post-Earnings Realized/Implied` asymmetry.
   - End with 3 concrete "If X → Do Y" execution rules (never override Level 1/2 gross caps).
```

#### Quarterly Structural Marginal-Buyer Checklist *(Run Once per Quarter after Fed Z.1 Release)*
Because structural ownership data updates quarterly (not daily), review these 4 public indicators manually once per quarter and log them in your pinned Positioning Skill chat:
1. **Fed Financial Accounts (`Z.1` / DFA):** Household & Nonprofit equity allocation as `%` of total financial assets (watch historical upper-decile crowding `~48–50%+`) vs. household cash/checkable deposits `%` (dry-powder floor `~12–13%`).
2. **ICI / Public ETF vs. Mutual Fund Flows:** Passive ETF inflows vs. active mutual-fund outflows (confirms mechanical index-level bid vs. discretionary dispersion).
3. **FINRA Margin Debt / US Equity Market Cap:** Normalize headline FINRA margin debt by Wilshire 5000 / US total market cap before calling retail leverage extended (raw dollar records rise mechanically with market cap).
4. **Pension Funded Ratio & Corporate Buyback Authorizations:** Overfunded DB pensions (`>105–110%`) create systematic quarter-end equity-to-fixed-income de-gliding supply; track net corporate buyback authorizations vs. AI hyperscaler CapEx drawdowns.

