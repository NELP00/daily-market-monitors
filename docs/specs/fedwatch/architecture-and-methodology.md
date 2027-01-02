# FedWatch & US Rates Monitor — Architecture, Methodology & Provenance Spec

Normative for [`monitor_fedwatch.py`](../../../scripts/monitors/monitor_fedwatch.py) + [`fedwatch/{fomc,rates,render}.py`](../../../scripts/monitors/fedwatch/__init__.py). Tests: [`test_monitor_fedwatch.py`](../../../tests/python/monitors/test_monitor_fedwatch.py), [`check_summary_contract.js`](../../../tests/web/check_summary_contract.js), [`verify_gates.py`](../../../scripts/ops/verify_gates.py). Consumers: [`web/server.js`](../../../web/server.js) (`extractSummaryMetrics`), [`monitor_ai_credit.py`](../../../scripts/monitors/monitor_ai_credit.py), [`monitor_positioning.py`](../../../scripts/monitors/monitor_positioning.py), [`monitor_cybersecurity.py`](../../../scripts/monitors/monitor_cybersecurity.py), [`monitor_stock.py`](../../../scripts/monitors/monitor_stock.py).

**Scope:** Daily Fed path, Treasury nominal/real curve, repo plumbing, rates vol (`MOVE`) and rates-transmission tape → one rates regime + desk stance, plus `data/fedwatch-history.csv` for downstream waves.

## 1. Runtime & Data Flow

- **Schedule:** Scheduled via [`daily-monitors-dag.yml`](../../../.github/workflows/daily-monitors-dag.yml) / [`run_daily_dag.py`](../../../scripts/ops/run_daily_dag.py) (see [`workflow-loops-and-architecture-spec.md`](../../architecture/workflow-loops-and-architecture-spec.md) §2.1 for wave order & cadence). [`fedwatch-daily-monitor.yml`](../../../.github/workflows/fedwatch-daily-monitor.yml) is `workflow_dispatch`-only.
- **Persistence:** Prior CSV pulled from and pushed to Firestore (`sync-monitor-firestore`); the report is published via [`publish_report.py`](../../../scripts/ops/publish_report.py) to the rolling GitHub issue. Nothing generated is committed to Git.
- **Fetch:** 9 feeds run concurrently (`collect_feeds_parallel`, `max_workers=9`). `read_prior_credit_stress` runs before the fetch.
- **Render:** `build_markdown` → `render_fedwatch_markdown` → `_render_executive_snapshot`, `_render_fomc_section`, `_render_treasury_curve_section`, `_render_transmission_and_news_sections`, then the provenance and Coverage Boundary sections.

| Tier *(definitions: [`pm-decision-framework.md`](../pm-decision-framework.md) §1)* | Inputs |
| :--- | :--- |
| **Tier A** | UST nominal + TIPS real par yields (2Y/5Y/10Y/30Y); `2s10s` bp; `BE = nominal − real`; NY Fed EFFR/target/SOFR (5 sessions, p99)/ON RRP; FRED `IORB`, `NFCI`; Kalshi + Polymarket FOMC odds, spreads, volume |
| **Tier B** | `fwd5y5y = 2·BE10 − BE5`; `peak_cum_bps` = max-\|·\| running sum of Kalshi `expected_bps` (≤ 8 meetings); `implied_terminal = EFFR + peak/100`; Kalshi macro PAVA medians; `MOVE` regime (`core_analysis.move`) |
| **Tier C** | All regime, curve-move, plumbing and divergence cutoffs below (shared cross-monitor cutoffs in [`pm-decision-framework.md`](../pm-decision-framework.md) §1.1) |

## 2. Classifiers

### 2.1 Curve Move (`classify_curve_move`, 1W and 1M changes)

`slope = Δ10Y − Δ2Y` (bp). Evaluated in order:

| Condition | Label |
| :--- | :--- |
| Either Δ is `None` | `Mixed / Flat` |
| \|Δ2Y\| < 4 and \|Δ10Y\| < 4 | `Range-Bound` |
| Both ≥ +4 | slope ≥ +4 `Bear Steepener (Term-Premium / Fiscal Selloff)` · slope ≤ −4 `Bear Flattener (Hawkish Fed Pricing)` · else `Parallel Bear Selloff` |
| Both ≤ −4 | slope ≥ +4 `Bull Steepener (Growth Scare / Cut Pricing)` · slope ≤ −4 `Bull Flattener (Duration Rally)` · else `Parallel Bull Rally` |
| Otherwise | `Twist Steepener` (slope > 0) / `Twist Flattener` |

### 2.2 Rates Regime (`classify_rates_regime`, first match wins)

Seven regimes plus the fail-closed `DATA UNAVAILABLE`. Labels are consumed verbatim by [pm-decision-framework.md §3.2](../pm-decision-framework.md).

| # | Regime | Trigger |
| :-: | :--- | :--- |
| 0 | `DATA UNAVAILABLE` | `us10y, real10y, be10y, fwd5y5y, peak_cum_bps, y2_mom_bp` all `None` (`INV-PM-2`) |
| 1 | `INFLATION UNANCHORING` | `be10y ≥ 2.60` or `fwd5y5y ≥ 2.65` |
| 2 | `REAL-RATE SHOCK (5%+ UST)` | `us10y ≥ 5.00` or `real10y ≥ 2.50` |
| 3 | `HAWKISH REPRICING` | `peak_cum_bps ≥ +20` or `y2_mom_bp ≥ +25` |
| 4a | `EASING / RECESSIONARY FLIGHT-TO-SAFETY` | `peak_cum_bps ≤ −50` and any of: `credit_stress`, `MOVE ≥ 115`, liquid `recession_prob ≥ 45`, (`y2_mom_bp ≤ −40` and `be10y < 2.00`) |
| 4b | `EASING / CUT CYCLE` | `peak_cum_bps ≤ −50` (no recession trigger) |
| 5 | `GOLDILOCKS / CONSTRUCTIVE` | `us10y < 4.40`, `real10y < 2.00` (known), no `credit_stress`, `MOVE` unknown or `< 110`, `recession_prob` unknown or `< 35` |
| 6 | `RESTRICTIVE / HIGHER-FOR-LONGER` | Default |

**Regime modifiers**
- **`recession_prob`:** Kalshi `KXRECSSNBER`. It counts only when liquid (`OI ≥ 50,000` and spread ≤ 3¢, `event_odds.is_liquid_event_quote`). Thin books are shown but never gate a regime.
- **`credit_stress` (`read_prior_credit_stress`, `--ai-credit-csv`):** reads the latest `ai-credit-history.csv` row. The row must be ≤ 7d old vs `us_market_date`. It is true if any of these hold:
  - `stress_regime` ∈ {`ACUTE STRESS`, `HYPERSCALER CONTAGION`};
  - `transmission_stage = SYSTEMIC HYPERSCALER CONTAGION`;
  - a spread breach: ORCL ≥ 400, CRWV ≥ 1300, hyperscaler ≥ 85, CCC OAS ≥ 1000 bp.
- **`MOVE`:** optional Tauric series. Report bands are ≥ 120 acute, 100–120 elevated, 85–100 moderate, < 85 contained.

### 2.3 FOMC Venues & Kalshi Macro Odds

- **Kalshi FOMC (`KXFEDDECISION`):** primary source for meeting odds and the implied path.
- **Polymarket (`gamma-api`):** live-only cross-check. Malformed JSON and HTTP errors are isolated per venue.
- **`compare_venue_odds`:** a meeting is `divergent` if any of these hold:
  - the top outcome differs between venues;
  - |Δprob| ≥ 5 pp;
  - |Δexpected bps| ≥ 3.

  Any divergent meeting adds a `> **Venue Divergence Alert:**` banner under `> **Desk Stance:**`.
- **Kalshi macro (`fetch_kalshi_macro_odds` → [`adapters/kalshi.py`](../../../scripts/common/adapters/kalshi.py), [`event_odds.py`](../../../scripts/common/core_analysis/event_odds.py)):**
  - `KXRECSSNBER`: recession probability.
  - `KXCPIYOY`, `KXCPI`, `KXPAYROLLS`, `KXU3`: nearest-release PAVA survival curves, giving the implied median, IQR and tails.

### 2.4 Plumbing & Long End ([`macro_plumbing.py`](../../../scripts/common/core_analysis/macro_plumbing.py), report-only)

These do not override the regime.

**Repo stress (`evaluate_repo_funding_stress`).** The spread is `SOFR − IORB` (EFFR fallback) over 5 sessions. States:

| State | Condition |
| :--- | :--- |
| `REPO FUNDING TIGHTENING` | ≥ +10 bp for ≥ 3 consecutive sessions (even across turns); or non-turn ≥ +10 bp with ≥ 2 non-turn stressed days; or `p99 − anchor ≥ +20` |
| `MONTH/QUARTER-END TURN (FILTERED)` | ≥ +10 bp on a calendar turn |
| `WATCH — 1D ELEVATED` | Other non-turn ≥ +10 bp |
| `MILD RESERVE TIGHTNESS` / `MONTH/QUARTER-END TURN` | ≥ +4 bp |
| `ORDERLY` | Otherwise |

**Long end / FCI (`evaluate_long_end_and_fci_impulse`).**

| Measure | Rule |
| :--- | :--- |
| `EQUITY COMPETITION ACTIVE` | `30Y ≥ 5.00` or `30Y real ≥ 2.60` |
| `LONG-END WATCH` | Within 25 / 20 bp of those levels |
| `CONTAINED` | Otherwise |
| FCI impulse | `NFCI` 13W change ≤ −0.10 easing / ≥ +0.10 tightening; falls back to 63D 10Y-real change ±25 bp |

## 3. Outputs

**`data/fedwatch-history.csv`:** 25 columns, synced via **Firestore** (not tracked in Git). `update_history_csv` upserts by `date` and merges the 60D curve series with today's overlay.

```text
date,us2y,us5y,us10y,us30y,spread_2s10s_bp,real_5y,real_10y,real_30y,be_5y,be_10y,fwd_5y5y,effr,sofr,rrp_bn,implied_terminal,regime,recession_prob_pct,cpi_yoy_implied,nfp_implied_k,u3_implied,iorb,sofr_iorb_bp,nfci,nfci_13w_chg
```

- New columns are append-only.
- The overlay `date` is the Treasury date, or `us_market_date(now_utc)` when Treasury data is missing. The CSV is written only when Treasury data is present.
- Downstream monitors read `us10y`, `real_10y`, `regime`, `recession_prob_pct`, `cpi_yoy_implied` and `nfp_implied_k` without extra API calls.

**SVG (`render_rates_svg` → `data/fedwatch-trend.svg`):**
- 840×440 px, covering the last 60 sessions with `us10y` (no-op if fewer than 2).
- Top panel: 2Y vs 10Y nominal. Bottom panel: 10Y real vs 10Y breakeven.

**Web summary (`extractSummaryMetrics` in [`web/server.js`](../../../web/server.js), regex SSoT; enforced by [`check_summary_contract.js`](../../../tests/web/check_summary_contract.js)):** Extracts 6 fields (`regime`, `nextMeeting`, `baseCase`, `us10y`, `us10yWow`, `real10y`; CI requires `regime`, `us10y`, `real10y`). Required producer lines:
- ``**Rates Regime: `<LABEL>`**``
- First FOMC table row (`| **Mmm YYYY** | ... | **<Base Case>** |` in column 7).
- Curve-table `| **10 Yr** | **x.xx%** | <1W Δ> |` row.
- `Real **x.xx%**` callout.

## 4. Feed Provenance & Failure Handling

Rendered in `FEED_PROVENANCE_ORDER` under `### 5. Feed Provenance & Health`. Errors are classified by `classify_fetch_error(style="standard")`. Every feed is non-fatal.

| Feed | Source | Degradation |
| :--- | :--- | :--- |
| `kalshi_fomc` | `KXFEDDECISION` | Empty → `peak_cum_bps`/`implied_terminal` `None` |
| `kalshi_macro` | 5 macro series | Per-series isolation → `degraded`; illiquid recession is informational only |
| `polymarket_fomc` | Gamma API | Error/malformed → `unavailable` + `retryable`; Kalshi unaffected |
| `treasury_curves` | UST nominal + TIPS CSVs | TIPS missing → `degraded`; missing entirely → no CSV/SVG, overlay uses US market date |
| `nyfed_plumbing` | EFFR/target/SOFR/ON RRP | Empty → plumbing rows blank |
| `fred_plumbing_fci` | FRED `IORB`, `NFCI` | Repo anchor → EFFR; FCI → 63D real-yield impulse |
| `tauric_move` | Tauric `MOVE` 60D (optional) | No `TAURIC_API_KEY` → `unavailable`, no HTTP call; `TLT` RV proxy |
| `finviz_tape` | Finviz ETFs (MBB/TLT/TIP/ITB/UUP) + stocks (RKT/NBIS/BE) | Missing ETFs filled from Tauric OHLCV when keyed; partial → `degraded` |
| `fed_news` | Google News RSS (7d, noise-filtered) | 0 headlines → `degraded`, not retryable |

## 5. Coverage Boundary

Emitted as `### 6. Coverage Boundary — What Free Public Data Cannot Observe`. It covers four gaps:
- CME `ZQ`/`SR3` futures, OIS, CPI fixing swaps and economist consensus, all proxied by Kalshi/Polymarket.
- Live UMBS OAS, MSR hedging and MBA lock volumes.
- Intraday auction tails, FR 2004 dealer inventory and repo specials/fails.
- OTC swaption vol and skew (`MOVE` is only a partial proxy).

## 6. Invariants → Tests

| Invariant | Test |
| :--- | :--- |
| Curve-move labels & regime precedence | `test_curve_move_and_rates_regime_classification` |
| Polymarket parsing & venue divergence | `test_parse_polymarket_fomc_payload_and_divergence` |
| Polymarket malformed/HTTP provenance isolation | `test_polymarket_malformed_and_http_error_provenance` |
| Markdown structure, provenance, SVG, Coverage Boundary | `test_build_markdown_v2_polymarket_provenance_and_svg` |
| Credit-stress handoff, Venue Divergence Alert, US-market-date fallback | `test_p2_credit_stress_venue_alert_and_market_date` |
| Kalshi macro odds, recession liquidity gate, 25-col CSV | `test_kalshi_macro_odds_regime_gate_markdown_and_csv`, [`test_core_analysis_event_odds.py`](../../../tests/python/test_core_analysis_event_odds.py), [`test_kalshi_adapter.py`](../../../tests/python/test_kalshi_adapter.py) |
| SOFR−IORB calendar filter, 30Y competition, NFCI/real impulse | `test_phase5_sofr_iorb_calendar_filter_30y_and_fci`, [`test_core_analysis_macro_plumbing.py`](../../../tests/python/test_core_analysis_macro_plumbing.py) |
| `MOVE` L0 parity | `test_fedwatch_move_exact_parity` ([`test_layer0_parity.py`](../../../tests/python/test_layer0_parity.py)) |
| Web summary regexes | `node tests/web/check_summary_contract.js` |
