# FedWatch & US Rates Monitor (`v2`) — Architecture, Methodology & Provenance Spec

**Document Version:** `2.0`  
**Effective Date:** `2026-12-29`  
**Status:** Normative peer-review specification for [`scripts/monitors/monitor_fedwatch.py`](../../../scripts/monitors/monitor_fedwatch.py) and [`.github/workflows/fedwatch-daily-monitor.yml`](../../../.github/workflows/fedwatch-daily-monitor.yml)  
**Verified By:** [`tests/python/monitors/test_monitor_fedwatch.py`](../../../tests/python/monitors/test_monitor_fedwatch.py), [`tests/web/check_summary_contract.js`](../../../tests/web/check_summary_contract.js), [`scripts/ops/verify_gates.py`](../../../scripts/ops/verify_gates.py)  
**Consumer Contract:** [`web/server.js`](../../../web/server.js) (`extractSummaryMetrics`, `MACRO_MONITORS[].scheduleHkt = '06:25 HKT'`), [`monitor_ai_credit.py`](../../../scripts/monitors/monitor_ai_credit.py), [`monitor_positioning.py`](../../../scripts/monitors/monitor_positioning.py), [`monitor_cybersecurity.py`](../../../scripts/monitors/monitor_cybersecurity.py), [`monitor_stock.py`](../../../scripts/monitors/monitor_stock.py)

---

## 1. Single Purpose, Model Tiers & Validation Disclosure

`monitor_fedwatch.py` produces a daily US monetary-policy, Treasury nominal/real yield curve, repo plumbing, rates volatility (`MOVE`), and rates-transmission equity briefing at **`22:25 UTC` (`06:25 HKT`)**. It is an upstream CSV producer (`data/fedwatch-history.csv`) consumed by `ai-credit`, `positioning`, `cybersecurity`, and `stocks`.

| Tier | Definition | Examples in `monitor_fedwatch.py` |
| :--- | :--- | :--- |
| **Tier A — Direct Market / Official Data** | Exact quoted yields, fixings, and prediction-market binary probabilities | U.S. Treasury nominal & TIPS real constant-maturity yields (`2Y/5Y/10Y/30Y`), `2s10s = (10Y - 2Y) × 100 bp`, `BE_t = Nominal_t - Real_t`, NY Fed `EFFR` / `SOFR` / ON `RRP` (`$B`), Kalshi & Polymarket FOMC outcome probabilities and bid-ask spreads. |
| **Tier B — Literature / Street-Standard Approximations** | Standard fixed-income curve derivations | Forward `5Y5Y` breakeven inflation, cumulative bps priced to peak cut/hike meeting, `MOVE` 60D history summary (`core_analysis.move.summarize_move` via L1 `tauric_feeds.parse_tauric_move_bars`). |
| **Tier C — Discretionary PM Heuristics** | Desk-calibrated regime & curve-move cutoffs | `±4 bp` 2Y/10Y curve-move classification thresholds, `BE10Y >= 2.60%` / `fwd5y5y >= 2.65%` unanchoring gate, `10Y >= 5.00%` / `Real10Y >= 2.50%` shock gate, `±20 / -50 bp` hawkish/easing thresholds. |

> **Validation Status Disclosure:** Deterministically verified by 4 unit-test suites in [`tests/python/monitors/test_monitor_fedwatch.py`](../../../tests/python/monitors/test_monitor_fedwatch.py), live dry-runs, and cross-layer regex contract tests. No multi-year out-of-sample backtest of Tier C regime cutoffs has been performed.

---

## 2. Architecture & Data Flow

- **Runtime:** Python 3.12 via locked [`uv`](../../../pyproject.toml) 5-package runtime allowlist (`httpx`, `tenacity`, `pydantic`, `beautifulsoup4`, `jinja2`). Uses `FedWatchConfig` / `config_from_env` and delegates shared parsing/time/analytics/CSV/SVG/Tauric/RSS/Finviz/I/O/provenance helpers to [`scripts/common/`](../../../scripts/common/__init__.py) (`parse_float`, `HKT`, `core_analysis.move.MoveRegime` / `classify_move_regime`, `tauric_feeds.parse_tauric_move_bars`, `fetch_tauric_move_series`, `collect_feeds_parallel`, `fetch_finviz_screener_views`, `rss.py`, `load_csv_by_date`, `write_csv_rows`, `render_svg_document`, `render_feed_provenance_markdown`, `emit_report_output`, `dispatch_webhook_safe`).
- **Modular Renderers:** `build_markdown()` packs `FedWatchReportContext` and delegates to `_render_executive_snapshot(ctx)`, `_render_fomc_section`, `_render_treasury_curve_section`, and `_render_transmission_and_news_sections`.
- **Schedule:** Daily Wave 1 in [`daily-monitors-dag.yml`](../../../.github/workflows/daily-monitors-dag.yml) (`20 22 * * *` / `22:20 UTC` / `06:20 HKT`); manual `workflow_dispatch` via [`fedwatch-daily-monitor.yml`](../../../.github/workflows/fedwatch-daily-monitor.yml); commits use `[skip ci]` and `.github/actions/commit-monitor-data`.

```mermaid
flowchart LR
    subgraph Sources["$0 Public Feeds + Optional Tauric"]
        KAL["Kalshi FOMC\n(kalshi_fomc)"]
        PMK["Polymarket FOMC\n(polymarket_fomc)"]
        UST["US Treasury Nominal\n& TIPS Real CSVs\n(treasury_curves)"]
        NYF["NY Fed EFFR / SOFR\n& ON RRP (nyfed_plumbing)"]
        MV["Tauric MOVE 60D\n(tauric_move, optional)"]
        FV["Finviz Rates Tape\n(finviz_tape)"]
        RSS["Fed News RSS\n(fed_news)"]
    end

    subgraph Core["monitor_fedwatch.py"]
        VEN["compare_venue_odds\n(Kalshi vs Polymarket)"]
        CRV["classify_curve_move &\nBreakeven / 5y5y Math"]
        REG["classify_rates_regime\n(6 Canonical Regimes)"]
        BLD["build_markdown\n(4 _render_* helpers)"]
    end

    subgraph Out["Published Artifacts"]
        MD["data/reports/fedwatch.md"]
        CSV["data/fedwatch-history.csv\n(17 cols)"]
        SVG["data/fedwatch-trend.svg\n(840x440 dual-panel)"]
    end

    KAL --> VEN
    PMK --> VEN
    UST --> CRV
    VEN --> REG
    CRV --> REG
    NYF --> BLD
    MV --> BLD
    FV --> BLD
    RSS --> BLD
    REG --> BLD
    BLD --> MD
    CRV --> CSV
    CRV --> SVG
```

---

## 3. Methodology: Curve Moves, Venue Divergence & 6 Rates Regimes

### 3.1 Curve Move Classification (`classify_curve_move`)
Inputs: `y2_chg_bp`, `y10_chg_bp`, `slope_chg = y10_chg_bp - y2_chg_bp`:
- If either change is `None` → `"Mixed / Flat"`.
- If `|y2_chg_bp| < 4.0` and `|y10_chg_bp| < 4.0` → `"Range-Bound"`.
- If both `>= +4.0 bp`: `slope_chg >= +4.0` → `"Bear Steepener (Term-Premium / Fiscal Selloff)"`; `slope_chg <= -4.0` → `"Bear Flattener (Hawkish Fed Pricing)"`; else `"Parallel Bear Selloff"`.
- If both `<= -4.0 bp`: `slope_chg >= +4.0` → `"Bull Steepener (Growth Scare / Cut Pricing)"`; `slope_chg <= -4.0` → `"Bull Flattener (Duration Rally)"`; else `"Parallel Bull Rally"`.
- Otherwise → `"Twist Steepener"` (`slope_chg > 0`) or `"Twist Flattener"`.

### 3.2 Rates Regime Precedence (`classify_rates_regime`)
Evaluated strictly top-to-bottom (first match wins):

| Priority | Regime Label | Trigger Condition |
| :-: | :--- | :--- |
| 0 | `DATA UNAVAILABLE` | All 6 core inputs (`us10y`, `real10y`, `be10y`, `fwd5y5y`, `peak_cum_bps`, `y2_mom_bp`) are `None` *(fail-closed, `INV-PM-2`)* |
| 1 | `INFLATION UNANCHORING` | `be10y >= 2.60%` OR `fwd5y5y >= 2.65%` |
| 2 | `REAL-RATE SHOCK (5%+ UST)` | `us10y >= 5.00%` OR `real10y >= 2.50%` |
| 3 | `HAWKISH REPRICING` | `peak_cum_bps >= +20.0` OR `y2_mom_bp >= +25.0` |
| 4a | `EASING / RECESSIONARY FLIGHT-TO-SAFETY` | `peak_cum_bps <= -50.0` AND (`credit_stress` OR `move_spot >= 115.0` OR liquid `recession_prob >= 45.0%` OR (`y2_mom_bp <= -40.0` AND `be10y < 2.00%`)) |
| 4b | `EASING / CUT CYCLE` | `peak_cum_bps <= -50.0` *(disinflationary; without recessionary triggers)* |
| 5 | `GOLDILOCKS / CONSTRUCTIVE` | `us10y < 4.40%` AND `real10y is not None and real10y < 2.00%` AND `not credit_stress` AND (`move_spot is None or move_spot < 110.0`) AND (`recession_prob is None or recession_prob < 35.0%`) |
| 6 | `RESTRICTIVE / HIGHER-FOR-LONGER` | Default fallback |

### 3.3 Dual-Venue FOMC Reconciliation & Kalshi Macro Event Expectations
- Primary venue: Kalshi FOMC binary event contracts (`fetch_fomc_probabilities`).
- Macro event odds (`fetch_kalshi_macro_odds` via [`scripts/common/adapters/kalshi.py`](../../../scripts/common/adapters/kalshi.py) & [`scripts/common/core_analysis/event_odds.py`](../../../scripts/common/core_analysis/event_odds.py)): fetches 5 liquid public series (`KXRECSSNBER` active current/forward-year NBER recession probability; `KXCPIYOY`, `KXCPI`, `KXPAYROLLS`, and `KXU3` nearest-release PAVA survival curves for implied median, IQR, and key tails). `recession_prob` only activates regime gates when liquid (`OI >= 50,000` and `spread <= 3.0¢`).
- Cross-check venue: Polymarket FOMC markets (`parse_polymarket_fomc_payload`, `fetch_polymarket_fomc_odds`), including malformed JSON and HTTP-error provenance isolation.
- `compare_venue_odds` computes per-meeting probability divergence across venues; whenever any meeting is `divergent`, `_render_executive_snapshot` emits a `> **Venue Divergence Alert:**` banner directly below `> **Desk Stance:**`.
- **Cross-Monitor Credit-Stress Handoff (`read_prior_credit_stress`):** `--ai-credit-csv` (default `data/ai-credit-history.csv`) checks the latest fresh row (`<= 7d` vs `us_market_date(now_utc)`) for `ACUTE STRESS`/`HYPERSCALER CONTAGION`, `SYSTEMIC HYPERSCALER CONTAGION`, or spread breaches (`ORCL >= 400`, `CRWV >= 1300`, `hyperscaler >= 85`, `CCC >= 1000`) and passes `credit_stress` into `classify_rates_regime` (flipping `<= -50 bp` cuts to `EASING / RECESSIONARY FLIGHT-TO-SAFETY`).
- **US-Market-Date Fallback:** When `treasury` is unavailable, `overlay["date"]` falls back to `us_market_date(now_utc).isoformat()` (rather than HKT calendar date).

### 3.4 Calendar-Adjusted Funding Plumbing, Long-End Competition & FCI Impulse (`v2.2`, `0` Regime Override)
Implemented in Layer 0 [`scripts/common/core_analysis/macro_plumbing.py`](../../../scripts/common/core_analysis/macro_plumbing.py) (`evaluate_repo_funding_stress`, `evaluate_long_end_and_fci_impulse`):
- **Calendar-Filtered `SOFR − IORB` Repo Stress:** Uses all 5 sessions from already-fetched NY Fed `sofr/last/5.json` anchored against `$0` FRED `IORB` (`EFFR` fallback). Routine month-end/quarter-end turn spikes (`is_calendar_turn_date`, `< 3` sessions) classify as `MONTH/QUARTER-END TURN (FILTERED)` rather than false alarms. `REPO FUNDING TIGHTENING` fires on `>= 3` consecutive sessions `>= +10 bp` (even across calendar turns) OR non-turn `>= +10 bp` with `>= 2d` persistence or `p99 − anchor >= +20 bp`.
- **Long-End Equity Competition (`30Y >= 5.00%` / `30Y Real >= 2.60%`) & 63D/126D FCI Impulse:** Tracks 30Y nominal/real equity competition (`EQUITY COMPETITION ACTIVE` / `LONG-END WATCH` / `CONTAINED`) alongside weekly Chicago Fed `NFCI` (`13W`/`26W` change) and 63D/126D 10Y Real Yield change derived from the existing 2-year Treasury curve CSVs.

---

## 4. Persistence & Chart Schemas

### 4.1 `data/fedwatch-history.csv` (25 Columns, Allowlisted via `!data/fedwatch-history.csv`)
```text
date,us2y,us5y,us10y,us30y,spread_2s10s_bp,real_5y,real_10y,real_30y,be_5y,be_10y,fwd_5y5y,effr,sofr,rrp_bn,implied_terminal,regime,recession_prob_pct,cpi_yoy_implied,nfp_implied_k,u3_implied,iorb,sofr_iorb_bp,nfci,nfci_13w_chg
```
Updated idempotently by `date` via `load_csv_by_date` / `write_csv_rows` (`scripts/common/io/csv_history.py`). Downstream waves (`monitor_ai_credit.py`, `monitor_positioning.py`) read `recession_prob_pct`, `cpi_yoy_implied`, and `nfp_implied_k` with zero extra API calls; columns `22–25` append `iorb`, `sofr_iorb_bp`, `nfci`, and `nfci_13w_chg`.

### 4.2 Dual-Panel SVG (`data/fedwatch-trend.svg`, `render_rates_svg`)
- Dimensions: `840 × 440 px`, dark-slate card rendered via `render_svg_document` ([`scripts/common/io/svg.py`](../../../scripts/common/io/svg.py)).
- Input window: last `60` sessions with non-null `us10y` (no-op if `< 2` points).
- Panels: Top = `2Y` vs `10Y` Nominal Treasury yields; Bottom = `10Y` Real vs `10Y` Breakeven inflation.

---

## 5. Feed Provenance & Error Handling

Ordered table emitted via `render_feed_provenance_markdown(..., preferred_order=FEED_PROVENANCE_ORDER)`:
1. `kalshi_fomc` — Kalshi FOMC meeting probabilities (`KXFEDDECISION`)
2. `kalshi_macro` — Kalshi macro event & recession expectations (`KXRECSSNBER`, `KXCPIYOY`, `KXCPI`, `KXPAYROLLS`, `KXU3`)
3. `polymarket_fomc` — Polymarket FOMC odds & volume cross-check
4. `treasury_curves` — U.S. Treasury nominal + TIPS real par curves
5. `nyfed_plumbing` — NY Fed `EFFR`, `SOFR` (5-session history), and ON `RRP`
6. `fred_plumbing_fci` — FRED `$0` `IORB` and weekly Chicago Fed `NFCI`
7. `tauric_move` — Optional Tauric `ICE BofA MOVE` 60D history (`fetch_tauric_move_series` w/ injectable `tauric_get=tauric_http_get`)
8. `finviz_tape` — Rates-transmission equity/ETF tape
9. `fed_news` — Fed / monetary-policy RSS headlines

All network failures are classified via `scripts.common.transport.errors.classify_fetch_error` (`style="standard"`). Missing `TAURIC_API_KEY` records `unavailable` with `retryable=False` without issuing an HTTP call.

---

## 6. Downstream Web Contract (`web/server.js`)

Verbatim regexes executed by `extractSummaryMetrics` in [`web/server.js`](../../../web/server.js#L312-L328):

| Summary Field | Exact Regex in `web/server.js` | Producer Output |
| :--- | :--- | :--- |
| `regime` | `/\*\*Rates Regime:\s*`([^`]+)`\*\*/` | `**Rates Regime: \`<LABEL>\`**` |
| `nextMeeting`, `baseCase` | `/\|\s*\*\*([A-Z][a-z]{2}\s+\d{4})\*\*\s*\|[^|]+\|[^|]+\|[^|]+\|[^|]+\|[^|]+\|\s*\*\*([^*]+)\*\*/` | First FOMC meeting row (Month YYYY + bold outcome in col 7) |
| `us10y`, `us10yWow` | `/\|\s*\*\*10 Yr\*\*\s*\|\s*\*\*([\d.]+%)\*\*\s*\|\s*([^|]+)\|/` | Treasury curve `10 Yr` row (yield % + WoW cell) |
| `real10y` | `/Real\s+\*\*([\d.]+%)\*\*/` | Real `10Y` yield callout |

---

## 7. Failure Mode & Effects Analysis (FMEA)

| Failure Mode | Mitigation / Fallback Behavior |
| :--- | :--- |
| Polymarket returns HTTP error or malformed JSON | Caught per venue; Kalshi remains active, `polymarket_fomc` logs exact error + `retryable` flag in provenance table. |
| Kalshi macro series partially fails or goes thin | Per-series fault isolation logs `[warn]` and marks `kalshi_macro` `degraded`; thin recession books (`<50k OI` or `>3¢` spread) stay informational only and never trigger regime gates. |
| FRED `IORB`/`NFCI` rate-limited or offline | Non-fatal: `evaluate_repo_funding_stress` falls back transparently to `EFFR` anchor and `evaluate_long_end_and_fci_impulse` falls back to 63D 10Y Real Yield impulse. |
| `TAURIC_API_KEY` unset or Tauric rate-limited | Skips or degrades `tauric_move` gracefully without affecting rates regime or CSV persistence. |
| Treasury CSV missing recent print / weekend | Retains last valid trading date, marks freshness in report, prevents `None` crash in `classify_curve_move`. |
| Cron delay causes concurrent `git push` | Handled by `.github/actions/commit-monitor-data` 5-attempt rebase/push loop with `[skip ci]`. |

---

## 8. Coverage Boundary & Traceability Matrix

### Coverage Boundary
Free public data cannot observe live CME FedWatch SOFR futures order-book depth, OTC CPI fixing swaps / Bloomberg economist consensus, dealer Treasury auction positioning / swap spreads, or FOMC participant private inter-meeting guidance (emitted under the literal `### Coverage Boundary` heading in `monitor_fedwatch.py`).

### Invariant → Test Traceability

| Invariant | Verification |
| :--- | :--- |
| Curve-move & 6-regime precedence accuracy | `test_curve_move_and_rates_regime_classification` in [`test_monitor_fedwatch.py`](../../../tests/python/monitors/test_monitor_fedwatch.py) |
| Polymarket parsing & Kalshi divergence | `test_parse_polymarket_fomc_payload_and_divergence` in [`test_monitor_fedwatch.py`](../../../tests/python/monitors/test_monitor_fedwatch.py) |
| Polymarket malformed/HTTP error provenance | `test_polymarket_malformed_and_http_error_provenance` in [`test_monitor_fedwatch.py`](../../../tests/python/monitors/test_monitor_fedwatch.py) |
| Markdown v2 structure, provenance, SVG & Coverage Boundary | `test_build_markdown_v2_polymarket_provenance_and_svg` in [`test_monitor_fedwatch.py`](../../../tests/python/monitors/test_monitor_fedwatch.py) |
| Prior AI credit stress handoff, Venue Divergence Alert & US market date fallback | `test_p2_credit_stress_venue_alert_and_market_date` in [`test_monitor_fedwatch.py`](../../../tests/python/monitors/test_monitor_fedwatch.py) |
| Kalshi macro odds, recession liquidity gate, 25-col CSV & downstream read-across | `test_kalshi_macro_odds_regime_gate_markdown_and_csv` + [`test_core_analysis_event_odds.py`](../../../tests/python/test_core_analysis_event_odds.py) + [`test_kalshi_adapter.py`](../../../tests/python/test_kalshi_adapter.py) |
| Calendar-filtered `SOFR − IORB` (`>=3d`), `30Y >= 5%` competition & `NFCI` / 63D real impulse | [`test_core_analysis_macro_plumbing.py`](../../../tests/python/test_core_analysis_macro_plumbing.py) + `test_phase5_sofr_iorb_calendar_filter_30y_and_fci` in [`test_monitor_fedwatch.py`](../../../tests/python/monitors/test_monitor_fedwatch.py) |
| `web/server.js` summary regexes (6 fields) | `node tests/web/check_summary_contract.js` |
