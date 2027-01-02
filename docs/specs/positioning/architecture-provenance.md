# Positioning Monitor — Architecture, Schemas, Provenance & FMEA

**Normative for** `main`, `build_markdown`, `_render_pos_*`, `_build_positioning_history_row`, `update_history_csv`, `render_vix_term_svg`, `_build_positioning_feed_states`, `_classify_fetch_error`, `tauric_http_get` in [`monitor_positioning.py`](../../../scripts/monitors/monitor_positioning.py) and [`positioning/render.py`](../../../scripts/monitors/positioning/render.py). **Verified by:** [`test_monitor_positioning.py`](../../../tests/python/monitors/test_monitor_positioning.py), [`check_summary_contract.js`](../../../tests/web/check_summary_contract.js), [`verify_gates.py`](../../../scripts/ops/verify_gates.py).

## 1. Model Tiers & Validation Status

| Tier | Meaning | Examples |
| :--- | :--- | :--- |
| **A — Identities** | Exact math / exchange rules, no free parameters | Date-aligned vol ratios, RMS RV, `rem_16d_ss` roll-off, VIXpiration rule, CFTC net arithmetic, RP portfolio variance, OI-GEX formula |
| **B — Street conventions** | Standard proxies | 70/30 RV/VIX Vol-Control blend (150% cap), Parkinson `0.60·√252`, 4-horizon TSMOM, `50/35/15` equity weights, spot-vol beta `-1.5/-0.75`, EWMA λ = 0.94 |
| **C — PM heuristics** | Desk-calibrated guardrails (`PositioningThresholds`, 1Y replay) | Scorecard weights, `[-14, +11]` range and band cutoffs (`-10, -3, +2, +5`); COR1M pinch (pct-gated, fallback 14%/32%); `±1.5%` cliff window; `SKEW 150`; VVIX 85th pct / 125; real 10Y 2.50%; ORCL/CRWV/CCC `250/800/1000` bp; 14d COT / 7d cross-CSV TTLs |

> **Validation disclosure:** the monitor is deterministically verified by unit tests, regex contract tests and dual-mode (key set / unset) dry runs. **No multi-year out-of-sample backtest, Sharpe/drawdown attribution or ROC optimization of Tier C thresholds has been done.** Treat Tier C values as auditable guardrails, not fitted alphas. Forward-return calibration runs offline via [`eval_positioning_signals.py`](../../../scripts/ops/eval_positioning_signals.py).

### 1.1 Spec Pack

| Spec | Owns |
| :--- | :--- |
| this doc | Architecture, web contract, CSV schema, provenance, SVG, FMEA |
| [`vol-options.md`](./vol-options.md) | CBOE curve, live-VIX guard, VRP, dispersion, hedge selector, options flow, Phase 1 vol signals |
| [`vol-control.md`](./vol-control.md) | C2C RV, exact roll-off, Vol-Control flow, Risk-Parity |
| [`cta-shock.md`](./cta-shock.md) | CTA trend, cliffs, TSMOM, OHLCV fallback, shock matrix |
| [`regime.md`](./regime.md) | Headline regime & Desk Stance |
| [`scorecard.md`](./scorecard.md) | 9-signal scorecard, breaker, directives, pillars, healing checklist |
| [`market-internals.md`](./market-internals.md) | Rotational breadth, Kaufman ER, RSP/QQQ, factor containment |
| [`cot-calendar.md`](./cot-calendar.md) | COT, flow calendar, cross-CSV & Tauric macro inputs |
| [`data-audit-and-paid-roadmap.md`](./data-audit-and-paid-roadmap.md) | Source grades, coverage boundaries, paid roadmap |

## 2. Runtime

- **Stack:** Python 3.12 with the locked `uv` allowlist ([`pyproject.toml`](../../../pyproject.toml); enforced by `verify_gates.py`). Shared Layer 0/1 helpers live in [`scripts/common/`](../../../scripts/common/__init__.py) (time/percentile, OHLCV core, hysteresis, MOVE/credit regimes, Tauric feeds, parallel collection, CSV upsert, SVG/provenance rendering, error classification, report output). `build_markdown()` builds `PositioningReportContext` and delegates to the `_render_pos_*` section renderers.
- **Schedule:** Scheduled via [`daily-monitors-dag.yml`](../../../.github/workflows/daily-monitors-dag.yml) after `fedwatch` and `ai-credit` so cross-monitor CSVs are fresh (see [`workflow-loops-and-architecture-spec.md`](../../architecture/workflow-loops-and-architecture-spec.md) §2.1 for wave order & cadence). History CSVs are pulled from and synced back to Firestore (`sync_firestore.py`); reports are published via `publish_report.py`, not committed to Git. [`positioning-daily-monitor.yml`](../../../.github/workflows/positioning-daily-monitor.yml) is `workflow_dispatch`-only.
- **Zero-key mode:** every Tauric call checks the key first and records `unavailable` / `not_configured (TAURIC_API_KEY unset)` / `retryable=False`. Free mode keeps all 19 CBOE series, CBOE options, 29 Finviz ETFs, 6 COT contracts and cross-monitor CSVs.

```mermaid
flowchart LR
    subgraph Free["Free feeds"]
        CBOE["19 CBOE index CSVs"]
        COPT["CBOE daily options"]
        FV["Finviz screener (17 core + 12 internals)"]
        COT["CFTC TFF"]
        CSV["fedwatch / ai-credit CSVs (<=7d)"]
    end
    subgraph Opt["Tauric (optional key, <=1.5MB/req)"]
        OHLCV["9-ticker 260D OHLCV"]
        TOPT["SPY/QQQ options"]
        TMAC["MOVE, OAS ladder, live VIX"]
    end
    subgraph Core["Pure analytics"]
        VTS["Vol term, dispersion, hedge"]
        VC["Vol-Control & Risk-Parity"]
        CTA["CTA, TSMOM, shock matrix"]
        MI["Market internals"]
        REG["Regime & scorecard"]
    end
    subgraph Out["Outputs"]
        MD["positioning report (Firestore)"]
        HCSV["positioning-history.csv (78 cols)"]
        SVG["positioning-trend.svg"]
        WEB["web/server.js -> web/app.js"]
    end
    CBOE --> VTS
    COPT --> VTS
    TOPT --> VTS
    TMAC --> VTS
    FV --> CTA
    FV --> MI
    OHLCV --> VC
    OHLCV --> CTA
    OHLCV --> MI
    CBOE --> VC
    TMAC --> VC
    VTS --> REG
    VC --> REG
    CTA --> REG
    COT --> REG
    CSV --> REG
    TMAC --> REG
    MI --> MD
    REG --> MD
    REG --> HCSV
    CBOE --> SVG
    MD --> WEB
```

## 3. Web Contract

### 3.1 `extractSummaryMetrics` ([`web/server.js`](../../../web/server.js))
Every report must match all 7 regexes (tested in Python and `check_summary_contract.js`):

| Key | CI-required | Regex | Producer |
| :--- | :-: | :--- | :--- |
| `regime` | Yes | `/\*\*Positioning Regime:\s*`([^`]+)`\*\*/` | Header `**Positioning Regime: `<LABEL>`**` |
| `vix` | Yes | `/VIX\s+\*\*([\d.]+)\*\*/` | Snapshot `VIX **14.82**` |
| `vixRatio` | No | `/Ratio\s+\*\*([\d.]+)\*\*/` | Snapshot `Ratio **0.792**` |
| `skew` | Yes | `/SKEW\s+\*\*([\d.]+)\*\*/` | Snapshot `SKEW **152.4**` |
| `ctaScore` | No | `/Composite Score\s+\*\*([+-]?\d+)\s*\/\s*100\*\*/` | Snapshot `Composite Score **-17 / 100**` |
| `cor1m` | No | `/COR1M\s+\*\*([\d.]+%)\*\*/` | Snapshot `COR1M **9.7%**` |
| `pmScore` | No | `/Scorecard\s+\*\*([+-]?\d+)\*\*/` | Header `(Scorecard **+N**, range -14..+11)` |

> **Non-hijack rule:** `match` returns the first hit, so any banner above the Snapshot (e.g. `Live Vol Divergence Alert`) must backtick `VIX` or avoid the bare `VIX **<num>**` pattern; `summary.vix` must stay the settled CBOE EOD value.

### 3.2 Regime Pills ([`web/app.js`](../../../web/app.js))
Only these labels may be emitted: **`pill-neg`** `MECHANICAL FLUSH`, `CROWDED / AIR-POCKET`, `FRAGILE / TRIGGER CLIFF` · **`pill-pos`** `SYSTEMATIC RE-RISKING`, `ASYMMETRIC LONG` · **`pill-neu`** `STOCK-PICKER GRIND`, `DATA UNAVAILABLE`.

## 4. Feed Provenance

Each feed yields `{source, status ∈ ok|degraded|unavailable, as_of, reason, retryable, detail}`, rendered in `FEED_PROVENANCE_ORDER`:

| # | Feed | OK | Degraded | Unavailable |
| :-: | :--- | :--- | :--- | :--- |
| 1 | `cboe_indices` | 19/19 loaded, no `lagged_series` | partial load or lagged tenor | empty VIX (`empty_cboe_csv`) |
| 2 | `cboe_options` | `equity_pc` present | — | `no_options_stats` |
| 3 | `finviz_etfs` | 17/17 CTA + factor ETFs | 1–16 | 0 |
| 4 | `finviz_internals_etfs` | 12/12 (11 sectors + `IGV`) | 1–11 | 0 |
| 5 | `cftc_cot` | 6/6 fresh | missing contracts or any `stale` | empty (`empty_cot_response`) |
| 6 | `cross_rates_csv` | row `<= 7d` | `rates_stale` (omitted from Signal 9) | missing file / no numerics |
| 7 | `cross_credit_csv` | row `<= 7d` | `credit_stale` (omitted from Signal 9) | missing file / no numerics |
| 8 | `tauric_ohlcv` | 9/9 tickers | 1–8 | key unset or 0 |
| 9 | `tauric_options` | 2/2 chains | 1/2 | key unset or 0 |
| 10 | `tauric_move` | 60D history | — | key unset / error |
| 11 | `tauric_credit_oas` | `>= 1` tier | — | key unset / error |
| 12 | `tauric_vts` | `vix_live` or `vix_1y` | — | key unset / error |

CBOE, options, Finviz and COT failures are `retryable=True`; cross-CSV staleness and unset keys are `retryable=False`; Tauric partials inherit the last fetch error.

**Transport:** `tauric_http_get` streams with a 1.5 MB cap (`TAURIC_MAX_BYTES`; overflow → `malformed_payload`). `classify_fetch_error` ([`transport/errors.py`](../../../scripts/common/transport/errors.py)) maps `429` → `rate_limited` (retry), `>= 500` → `upstream_5xx` (retry), `401/403` → `auth_error`, other 4xx → `http_error`, timeouts → `timeout` (retry), request errors → `network_error` (retry), JSON/XML/`ValueError` → `malformed_payload` (retry).

## 5. History CSV (`HISTORY_COLUMNS`, 78 columns)

`update_history_csv` keys rows by `date` (`vix_date`, fallback HKT run date), keeps older rows across schema upgrades (new columns backfilled `""`), upserts idempotently, sorts ascending. Missing values serialize as `""` (never `None`/`NaN`); rows are point-in-time.

| Era | Columns | Format |
| :--- | :--- | :--- |
| v2 (1–19) | `date`, `vix`, `vix3m`, `vix_ratio`, `vix9d`, `vvix`, `skew`, `spy_price`, `qqq_price`, `cta_score`, `rv_1w`, `rv_1m`, `vol_ctrl_alloc_pct`, `vol_ctrl_flow`, `smh_sma200`, `mtum_sma200`, `es_lev_net`, `nq_lev_net`, `regime` | `.2f`; `vix_ratio` `.3f`; RV/alloc `.1f` (C2C if OHLCV, else Parkinson); ints for CTA/COT |
| v3 (20–38) | `vix1d`, `vix6m`, `cor1m`, `cor3m`, `dspx`, `disp_spread`, `vxn`, `rvx`, `pc_total`, `pc_equity`, `pc_spx`, `pc_vix`, `vix_cot_lev_net`, `jpy_cot_lev_net`, `sphb_splv_1w`, `iwf_iwd_1w`, `cta_weighted_score`, `pm_score`, `pm_call` | `.2f`; ints; canonical strings |
| v4 (39–50) | `vix1y`, `vxtlt`, `vixeq`, `gvz`, `ovx`, `move`, `ccc_oas_bp`, `rv_21d_c2c`, `vrp_c2c`, `spy_tlt_corr63`, `spy_call_wall`, `spy_put_wall` | `.2f`; `vrp_c2c` `.1f` (C2C only); bp/walls `.0f` |
| v5 (51–55) | `vol_ctrl_delta_21d_pp`, `rv_ewma`, `vrp_fwd`, `cta_tsmom_weighted`, `tsmom_5d_chg` | `.1f` / `.2f` / int |
| v6 (56–65) | `smh_price`, `vix_5d_chg`, `days_vix_backwardation`, `post_crush_vrp_healing`, `spot_up_vol_up_spy_pct`, `spot_up_vol_up_qqq_pct`, `vxn_spread_pct`, `vol_divergence_regime`, `spy_skew_25d`, `qqq_skew_25d` | `.2f`; int; `"1"/"0"`; `.1f`; string |
| v7 (66–70) | `pillar_vol_carry`, `pillar_dispersion_options`, `pillar_systematic_flows`, `pillar_factor_futures`, `pillar_macro_credit` | signed ints (`Σ + vol_cluster_adj == pm_score`) |
| v8 (71–78) | `rsp_qqq_rsi14`, `rsp_qqq_ma200_pct`, `rsp_spy_1d`, `cyc_def_1d`, `sector_above_50d_pct`, `breadth_state`, `spy_kaufman_er21`, `spy_er21_pct_1y` | `.1f` / `.2f`; ER `.3f`; string |

## 6. SVG (`render_vix_term_svg`)

- Inner-join VIX/VIX3M by date, last 60 sessions (no-op if `< 2`); optional VIX9D, COR1M, DSPX overlays.
- `820 × 460` with a dispersion panel (`>= 2` sessions with COR1M and DSPX), else `820 × 300`; background `#0f172a`.
- Panel 1: VIX `#38bdf8`, VIX3M dashed `#a78bfa`, VIX9D `#fbbf24`; red translucent ticks on backwardation sessions.
- Panel 2: y-axis always includes 14 so the dashed `COR1M 14% Pinch` line is visible.
- Header `DSPX−VIX` uses the latest aligned pair with DSPX present (never `0.0` or mismatched dates).

## 7. FMEA

| Failure | Impact if unmitigated | Mitigation / residual risk |
| :--- | :--- | :--- |
| Splits / ex-dividends in OHLCV | Fake RV spikes, fake locked shocks, broken TSMOM | Tauric returns `price_basis: "split_dividend_adjusted"`. *Residual:* not yet asserted in code. |
| Half-day / holiday volume | Thin-tape flags | Intentional; RelVol is an execution flag only (0 points). |
| Intraday vs EOD skew | Stale EOD contango scores +2 in a selloff | Asymmetric live-VIX guard; summary regexes keep EOD values. *Residual:* no live VIX in zero-key mode. |
| One CBOE CSV lags | Cross-date division, fake spreads | `_aligned_latest_pair`, `stale_mismatch`, `cboe_indices` degraded, SVG `last_valid_spread`. |
| Finviz DOM change / 429 | Lost CTA/factor rows | Chunked screener → `quote.ashx` → `etf_pos_from_ohlcv`; gaps shown in provenance. |
| Unsigned OI-GEX sign inversion | Misread dealer gamma | Display only, always labelled unsigned proxy, excluded from scoring. |
| CFTC shutdown / upstream job failure | Stale vetoes distort sizing | TTLs (`cot_stale`, `rates_stale`, `credit_stale`) exclude values and degrade provenance. |
| `corr_63d = -1.00` | Zero RP variance | `ρ` clamped to `[-0.99, 0.99]`; leverage capped at 250%. |

*The v4 worked numerical trace (2026-12-28 tape) was removed because it predates Logic v2 (it scored `SKEW` in Signal 3 and used the old `-17..+12` range); see git history (`e34f47d`). Per-spec invariant tables are the authoritative test traceability.*
