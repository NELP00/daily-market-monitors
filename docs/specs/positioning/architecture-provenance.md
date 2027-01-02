# Positioning Monitor (`v4.1`) — System Architecture, Schemas, Provenance, FMEA & Worked Trace

**Document Version:** `4.1`  
**Effective Date:** `2026-12-29`  
**Status:** Normative system-level specification for [`scripts/monitors/monitor_positioning.py`](../../../scripts/monitors/monitor_positioning.py) (`main`, `build_markdown`, `_render_pos_*`, `_build_positioning_history_row`, `update_history_csv`, `render_vix_term_svg`, `_build_positioning_feed_states`, `_classify_fetch_error`, `tauric_http_get`)  
**Verified By:** [`tests/python/monitors/test_monitor_positioning.py`](../../../tests/python/monitors/test_monitor_positioning.py), [`tests/web/check_summary_contract.js`](../../../tests/web/check_summary_contract.js), [`scripts/ops/verify_gates.py`](../../../scripts/ops/verify_gates.py)

---

## 1. Model Classification, Scope & Validation Disclosure

For independent quantitative & Model Risk Management (MRM) peer review, every calculation in the positioning stack falls into one of three explicit epistemological tiers:

| Tier | Description | Examples in `monitor_positioning.py` |
| :--- | :--- | :--- |
| **Tier A — Exchange / Accounting Identities** | Exact mathematical or exchange-rule definitions with zero free parameters | Date-aligned vol ratios (`VIX/VIX3M`), zero-mean annualized RMS realized vol ($\sqrt{\frac{252}{N}\sum r_i^2}$), exact remaining-16-day variance roll-off (`rem_16d_ss`), CBOE `VIXpiration` date rule (30 calendar days before next month's 3rd Friday), CFTC TFF net contract arithmetic, inverse-vol equal-risk portfolio variance, unsigned OI-GEX identity. |
| **Tier B — Literature / Street-Standard Approximations** | Established institutional conventions with standard proxy assumptions | 10%-target Vol-Control blend (`0.70 * RV_1M + 0.30 * VIX`, 150% cap), Parkinson range-to-RV factor (`0.60 * sqrt(252)`), 4-horizon vol-scaled TSMOM (`21/63/126/252D`, Moskowitz–Ooi–Pedersen style), SPX futures liquidity weights (`50% SPY / 35% QQQ / 15% IWM`), empirical SPX spot-vol beta (`-1.5` downside / `-0.75` upside). |
| **Tier C — Discretionary PM Heuristics** | Desk-calibrated risk rules & sizing thresholds (not fitted via ML/regression) | 9-signal Scorecard point weights & `[-17, +12]` band cutoffs (`-10, -3, +2, +5`), `COR1M <= 14%` pinch / `>= 32%` stress bands, `±1.5%` DMA cliff window, `SKEW >= 145/150`, `VVIX >= 110/125`, `10Y Real >= 2.50%`, `ORCL/CRWV/CCC` credit vetoes (`250 / 800 / 1000 bp`), `14d` COT / `7d` cross-CSV staleness TTLs. |

> **Validation Status Disclosure (Mandatory for Peer Review):**  
> As of `v4.1`, the monitor is **deterministically verified** by positioning unit tests, repo-wide Python/shared-layer tests (`uv run pytest -v`), cross-layer regex contract tests, and live dual-mode (`TAURIC_API_KEY` set vs. unset) dry-runs. **No multi-year historical out-of-sample backtest, Sharpe/drawdown attribution, or ROC/false-positive optimization of Tier C thresholds has been performed.** Reviewers should treat Tier C thresholds as transparent, auditable PM risk guardrails rather than statistically optimized alphas.

### 1.1 Complete Positioning Specification Pack Index

| Spec File | Normative Ownership | Primary Code Entry Points |
| :--- | :--- | :--- |
| **`docs/specs/positioning/architecture-provenance.md`** *(this doc)* | End-to-end architecture, web regex contract, 50-col CSV schema, 11-feed provenance state machine, SVG rules, FMEA, golden worked trace | `main`, `build_markdown`, `_render_pos_*`, `_build_positioning_history_row`, `update_history_csv`, `render_vix_term_svg`, `_build_positioning_feed_states`, `_classify_fetch_error` |
| [`docs/specs/positioning/vol-options.md`](./vol-options.md) | 19-series CBOE vol curve, strict date alignment, asymmetric live-VIX guard, `VRP`, dispersion pinch, 6-tier hedge selector, CBOE options P/C, Tauric OI walls & unsigned OI-GEX | `compute_percentile`, `_fmt_pct_rank`, `analyze_vol_term_structure`, `analyze_dispersion_correlation`, `recommend_hedge_structure`, `parse_cboe_daily_options_payload`, `summarize_cboe_options`, `parse_tauric_options_positioning` |
| [`docs/specs/positioning/vol-control.md`](./vol-control.md) | Close-to-close RMS RV, overnight gap share, exact 21D roll-off & trapped-shock gate, smooth fallback, Risk-Parity `SPY–TLT` corr & stress | `compute_ohlcv_analytics`, `compute_vol_control_allocation`, `compute_vol_control_details`, `compute_vol_control_flow`, `compute_risk_parity_metrics` |
| [`docs/specs/positioning/cta-shock.md`](./cta-shock.md) | `20/50/200-DMA` CTA trend, directional sell & fresh-breach cliffs, 4-horizon TSMOM, `etf_pos_from_ohlcv` fallback, 5-scenario combined CTA + Vol-Control shock matrix | `compute_cta_metrics`, `compute_weighted_cta_score`, `compute_cta_shock_matrix`, `etf_pos_from_ohlcv` |
| [`docs/specs/positioning/regime.md`](./regime.md) | 5 canonical headline regimes, dynamic active-driver Desk Stance, term-structure & factor-stress parity | `classify_positioning_regime`, `classify_term_structure`, `compute_factor_stress` |
| [`docs/specs/positioning/scorecard.md`](./scorecard.md) | 9-signal `[-17, +12]` PM Gross/Net sizing scorecard, `forced_unwind` circuit breaker, 5 directive bands | `build_pm_positioning_scorecard` |
| [`docs/specs/positioning/cot-calendar.md`](./cot-calendar.md) | CFTC TFF parsing/Z-scores/caveats/`>14d` staleness, US-Eastern flow calendar (`VIXpiration`, OpEx, Blackout), cross-CSV `>7d` staleness guard | `parse_cftc_cot_rows`, `fetch_cftc_cot`, `us_market_date`, `_vix_expiration`, `is_quarterly_roll_date`, `compute_mechanical_calendar`, `read_cross_monitor_context` |
| [`docs/specs/positioning/data-audit-and-paid-roadmap.md`](./data-audit-and-paid-roadmap.md) | Feed-by-feed grading, 7 free-vs-paid Coverage Boundaries, ranked paid-data ROI roadmap | `COVERAGE_BOUNDARY` |

---

## 2. End-to-End Architecture & Runtime Constraints

- **Runtime:** Python 3.12 with locked [`uv`](../../../pyproject.toml) runtime allowlist (`httpx`, `tenacity`, `pydantic`, `beautifulsoup4`, `jinja2`; enforced by `scripts/ops/verify_gates.py`). Uses `PositioningConfig` / `config_from_env` and delegates Layer 0/1 helpers (`HKT`, `us_market_date`, `iso_date_age_days(..., clamp_non_negative=False)`, `compute_percentile`, `ohlcv_adapters.coerce_ohlcv_bars`, `core_analysis.ohlcv.compute_ohlcv_core(rv_decimals=2)`, `HysteresisPolicy` / `replay_hysteresis_note`, `core_analysis.move.MoveRegime` / `classify_move_regime`, `core_analysis.credit_oas.CreditRegime` / `classify_credit_regime` / `compute_ladder_spreads`, `tauric_feeds.tauric_credit_ladder`, `tauric_feeds.parse_tauric_move_bars`, `fetch_tauric_move_series`, `collect_feeds_parallel`, `upsert_csv_rows`, `render_svg_document`, `render_feed_provenance_markdown`, `classify_fetch_error`, `emit_report_output`) to [`scripts/common/`](../../../scripts/common/__init__.py). `build_markdown()` packs `PositioningReportContext` and delegates formatting to `_render_pos_exec_and_scorecard`, `_render_pos_cta_and_shock`, `_render_pos_vol_and_options`, `_render_pos_factors_and_cot`, `_render_pos_calendar_and_tail`, and `_build_positioning_history_row`.
- **Schedule:** GitHub Actions (`.github/workflows/positioning-daily-monitor.yml`) runs Mon–Fri at `22:35 UTC` (`06:35 HKT` next calendar day), staggered after `fedwatch` (`22:25 UTC`) and `ai-credit` (`22:30 UTC`) so cross-monitor CSVs are fresh. Automated commits carry `[skip ci]` with a `git pull --rebase` push-retry loop via `.github/actions/commit-monitor-data`.
- **Zero-Key Graceful Degradation:** Every optional Tauric feed checks `if not api_key:` before issuing any network request, recording `status="unavailable"`, `reason="not_configured (TAURIC_API_KEY unset)"`, `retryable=False`. Pure `$0` mode retains all 19 CBOE series (including free `VIX1Y`, `VXTLT`, `COR6M`, `COR1Y`, `VIXEQ`, `GVZ`, `OVX`), CBOE Daily Options, 17 Finviz ETFs, 6 CFTC COT contracts, and local cross-monitor CSVs.

```mermaid
flowchart LR
    subgraph Free["$0 Public Feeds (Always Active)"]
        CBOE["19 CBOE Index CSVs\n(tail=260)"]
        COPT["CBOE Daily Options JSON\n(last 5 VIX dates)"]
        FV["Finviz Batch Screener\n(v=171 & v=141, 17 ETFs\n+ quote.ashx fallback)"]
        COT["CFTC TFF API\n(gpe5-46if, $limit=1000)"]
        CSV["Local Cross-Monitor CSVs\n(fedwatch & ai-credit, <=7d)"]
    end

    subgraph Opt["Optional Tauric API (TAURIC_API_KEY, <=1.5MB/req)"]
        OHLCV["7 Core ETFs 260D OHLCV\n(split_dividend_adjusted)"]
        TOPT["SPY/QQQ Options Breakdown\n& Near-Expiry Greeks"]
        TMAC["MOVE 60D · Credit OAS Ladder\n· Live VIX / VIX1Y"]
    end

    subgraph Core["Pure Analytical Core (Zero Network I/O)"]
        VTS["Vol Term + Live-VIX Guard\n& Dispersion / Hedge Selector"]
        VC["Exact 21D C2C Roll-Off\nVol-Control & Risk-Parity"]
        CTA["CTA Cliffs + TSMOM\n& 5-Scenario Shock Matrix"]
        REG["Headline Regime &\n9-Signal PM Scorecard"]
    end

    subgraph Out["Static Outputs & Consumers"]
        MD["data/reports/positioning.md"]
        HCSV["data/positioning-history.csv\n(50 cols, idempotent upsert)"]
        SVG["data/positioning-trend.svg\n(2-panel 60D chart)"]
        WEB["web/server.js -> web/app.js\n(7 regexes + 5 pill states)"]
    end

    CBOE --> VTS
    COPT --> VTS
    TMAC --> VTS
    TOPT --> VTS
    FV --> CTA
    OHLCV -. "Finviz fallback\n(etf_pos_from_ohlcv)" .-> CTA
    OHLCV --> VC
    OHLCV --> CTA
    CBOE --> VC
    TMAC --> VC
    VTS --> REG
    VC --> REG
    CTA --> REG
    COT --> REG
    CSV --> REG
    TMAC --> REG
    REG --> MD
    REG --> HCSV
    CBOE --> SVG
    MD --> WEB
```

---

## 3. Downstream Consumer Contract (`web/server.js` & `web/app.js`)

### 3.1 `extractSummaryMetrics` Regex Contract ([`web/server.js`](../../../web/server.js))

Every report written by `build_markdown` **MUST** match all 7 regular expressions verbatim (verified by `tests/python/monitors/test_monitor_positioning.py` and `tests/web/check_summary_contract.js`):

| Summary Key | Required by CI Gate? | Exact Regex in `web/server.js` | Canonical Producer Line in `build_markdown` |
| :--- | :---: | :--- | :--- |
| `regime` | **Yes** | `/\*\*Positioning Regime:\s*`([^`]+)`\*\*/` | Line 3: `**Positioning Regime: \`<LABEL>\`**` |
| `vix` | **Yes** | `/VIX\s+\*\*([\d.]+)\*\*/` | Executive Snapshot `Vol Term Structure` row: `VIX **14.82**` |
| `vixRatio` | No (overview foot) | `/Ratio\s+\*\*([\d.]+)\*\*/` | Executive Snapshot `Vol Term Structure` row: `Ratio **0.792**` |
| `skew` | **Yes** | `/SKEW\s+\*\*([\d.]+)\*\*/` | Executive Snapshot `Dealer / Tail Stress` row: `SKEW **152.4**` |
| `ctaScore` | No (overview foot) | `/Composite Score\s+\*\*([+-]?\d+)\s*\/\s*100\*\*/` | Executive Snapshot `CTA Equity Trend` row: `Composite Score **-17 / 100**` |
| `cor1m` | No (overview foot) | `/COR1M\s+\*\*([\d.]+%)\*\*/` | Executive Snapshot `Dispersion & Correlation` row: `COR1M **9.7%**` |
| `pmScore` | No (overview foot) | `/Scorecard\s+\*\*([+-]?\d+)\*\*/` | Header block: `(Scorecard **-11**, range -17..+12)` |

> **Regex Ordering / Non-Hijack Invariant:** Because `String.prototype.match` returns the **first** match in the document, any callout banner printed *above* the Executive Snapshot table (such as `> **Live Vol Divergence Alert:** Intraday \`VIX\` **17.10**...`) **MUST** wrap `VIX` in backticks or avoid the bare pattern `VIX **<num>**` so `summary.vix` strictly extracts the settled CBOE EOD `VIX` paired with `summary.vixRatio` and `positioning-history.csv`.

### 3.2 Canonical Regime Pill Mapping ([`web/app.js`](../../../web/app.js))

Only these exact 5 strings may be emitted as `Positioning Regime`:
- **Red (`pill-neg`):** `MECHANICAL FLUSH`, `CROWDED / AIR-POCKET`, `FRAGILE / TRIGGER CLIFF`
- **Green (`pill-pos`):** `ASYMMETRIC LONG`
- **Neutral (`pill-neu`):** `STOCK-PICKER GRIND`

---

## 4. Feed Provenance & Error Taxonomy State Machine

### 4.1 Record Schema (`make_feed_state`) & Ordered Table (`FEED_PROVENANCE_ORDER`)

Every feed produces `{source, status, as_of, reason, retryable, detail}` where `status ∈ {"ok", "degraded", "unavailable"}`. Section 6 renders the 11 canonical feeds in fixed order (`FEED_PROVENANCE_ORDER`):

| # | Feed Key | `OK` Condition | `DEGRADED` Condition | `UNAVAILABLE` Condition |
| :-: | :--- | :--- | :--- | :--- |
| 1 | `cboe_indices` | `vix_series` non-empty, `cboe_loaded == cboe_expected` (`19/19`), and `lagged_series == []` | `vix_series` non-empty AND (`cboe_loaded < cboe_expected` OR `lagged_series` non-empty); `retryable=True` | `vix_series` empty (`empty_cboe_csv`, `retryable=True`) |
| 2 | `cboe_options` | `options_stats.get("equity_pc") is not None` | *(N/A)* | `equity_pc is None` (`no_options_stats`, `retryable=True`) |
| 3 | `finviz_etfs` | `len(cta_rows) + len(factor_rows) == 17` | `0 < count < 17` (`retryable=True`) | `count == 0` (`retryable=True`) |
| 4 | `cftc_cot` | `len(cot_rows) == 6` AND no row has `stale=True` | `0 < len(cot_rows) < 6` OR any row has `stale=True` (`retryable=True`) | `cot_rows` empty (`empty_cot_response`, `retryable=True`) |
| 5 | `cross_rates_csv` | Fresh (`<= 7d`) row with `real_10y` or `us10y` | `rates_stale == True` (`> 7d`, omitted from Signal 9; `retryable=False`) | File missing or no valid numeric rows (`retryable=False`) |
| 6 | `cross_credit_csv` | Fresh (`<= 7d`) row with `orcl_cds` or `crwv_cds` | `credit_stale == True` (`> 7d`, omitted from Signal 9; `retryable=False`) | File missing or no valid numeric rows (`retryable=False`) |
| 7 | `tauric_ohlcv` | `7/7` ETFs parsed (`SPY, QQQ, IWM, TLT, DBMF, SMH, MTUM`) | `1..6` ETFs parsed (`retryable` from last fetch error) | Key unset (`retryable=False`) or `0/7` ETFs parsed |
| 8 | `tauric_options` | `2/2` chains parsed (`SPY, QQQ`) | `1/2` chains parsed (`retryable` from last fetch error) | Key unset (`retryable=False`) or `0/2` chains parsed |
| 9 | `tauric_move` | `MOVE` 60D history parsed | *(N/A)* | Key unset (`retryable=False`) or fetch/parse error |
| 10 | `tauric_credit_oas` | `>= 1` rating OAS tier parsed | *(N/A)* | Key unset (`retryable=False`) or fetch/parse error |
| 11 | `tauric_vts` | `vix_live` or `vix_1y` parsed | *(N/A)* | Key unset (`retryable=False`) or fetch/parse error |

### 4.2 HTTP / Network Error Classification (`_classify_fetch_error` → `scripts/common/transport/errors.py`) & Payload Guard

- `tauric_http_get` delegates to `scripts.common.tauric.tauric_http_get` with streaming `httpx` byte-bound enforcement (`TAURIC_MAX_BYTES = 1_500_000`, 1.5 MB via `read_bounded`) — exceeding raises `ValueError` (`malformed_payload`, `retryable=True`).
- `classify_fetch_error(exc, style="standard")` classifies both live `httpx.*` and legacy `urllib.error.*` exceptions:
  - `HTTPStatusError` / `HTTPError`: `429` → `rate_limited`, `retryable=True`; `>= 500` → `upstream_5xx`, `retryable=True`; `401/403` → `auth_error`, `retryable=False`; other `4xx` → `http_error`, `retryable=False`.
  - `httpx.TimeoutException` / `TimeoutError` / `socket.timeout` → `timeout`, `retryable=True`.
  - `httpx.RequestError` / `URLError` → `network_error`, `retryable=True`.
  - `json.JSONDecodeError` / `ET.ParseError` / `ValueError` → `malformed_payload`, `retryable=True`.

---

## 5. History CSV Persistence Schema (`HISTORY_COLUMNS`, 78 Columns)

`update_history_csv(history_path, row)` reads existing rows keyed by `date` (`YYYY-MM-DD`, anchored to `vix_date`, fallback HKT run date), preserves all older rows across schema upgrades (backfilling newly added columns with `""`), upserts today's row idempotently, and writes sorted ascending by `date`. Missing numerics serialize as `""` (never `"None"` or `"NaN"`). All rows stay strictly point-in-time; offline forward-return calibration (`T+5` / `T+21` on `SPY`/`QQQ`/`SMH`) runs via the read-only CLI [`scripts/ops/eval_positioning_signals.py`](../../../scripts/ops/eval_positioning_signals.py).

| Schema Era | Columns (Exact Order) | Format / Units |
| :--- | :--- | :--- |
| **v2 Core (1–19)** | `date`, `vix`, `vix3m`, `vix_ratio`, `vix9d`, `vvix`, `skew`, `spy_price`, `qqq_price`, `cta_score`, `rv_1w`, `rv_1m`, `vol_ctrl_alloc_pct`, `vol_ctrl_flow`, `smh_sma200`, `mtum_sma200`, `es_lev_net`, `nq_lev_net`, `regime` | `date`: `YYYY-MM-DD`; vols/prices/SMAs: `.2f`; `vix_ratio`: `.3f`; `rv_1w`/`rv_1m`/`alloc`: `.1f` (`%`; C2C when OHLCV present, else Parkinson); `cta_score`: int (Eq-Wt); COT nets: int contracts; `vol_ctrl_flow`/`regime`: canonical strings |
| **v3 Institutional (20–38)** | `vix1d`, `vix6m`, `cor1m`, `cor3m`, `dspx`, `disp_spread`, `vxn`, `rvx`, `pc_total`, `pc_equity`, `pc_spx`, `pc_vix`, `vix_cot_lev_net`, `jpy_cot_lev_net`, `sphb_splv_1w`, `iwf_iwd_1w`, `cta_weighted_score`, `pm_score`, `pm_call` | Vols/corrs/spreads/P/C/style spreads: `.2f`; `cta_weighted_score`/`pm_score`: int; `pm_call`: canonical directive string |
| **v4 Institutional (39–50)** | `vix1y`, `vxtlt`, `vixeq`, `gvz`, `ovx`, `move`, `ccc_oas_bp`, `rv_21d_c2c`, `vrp_c2c`, `spy_tlt_corr63`, `spy_call_wall`, `spy_put_wall` | `vix1y`..`move`, `rv_21d_c2c`, `spy_tlt_corr63`: `.2f`; `vrp_c2c`: `.1f` (vol pts, strictly `vix - rv_21d_c2c`, blank when Tauric OHLCV absent); `ccc_oas_bp`, `spy_call_wall`, `spy_put_wall`: `.0f` |
| **v5 Logic v2 (51–55)** | `vol_ctrl_delta_21d_pp`, `rv_ewma`, `vrp_fwd`, `cta_tsmom_weighted`, `tsmom_5d_chg` | `vol_ctrl_delta_21d_pp`/`vrp_fwd`: `.1f`; `rv_ewma`: `.2f`; `cta_tsmom_weighted`/`tsmom_5d_chg`: int |
| **v6 Phase 1 Diagnostics (56–65)** | `smh_price`, `vix_5d_chg`, `days_vix_backwardation`, `post_crush_vrp_healing`, `spot_up_vol_up_spy_pct`, `spot_up_vol_up_qqq_pct`, `vxn_spread_pct`, `vol_divergence_regime`, `spy_skew_25d`, `qqq_skew_25d` | `smh_price`/`vix_5d_chg`: `.2f`; `days_vix_backwardation`: int; `post_crush_vrp_healing`: `"1"`/`"0"`; pcts/skews: `.1f`; `vol_divergence_regime`: canonical string |
| **v7 Phase 2 Pillars (66–70)** | `pillar_vol_carry`, `pillar_dispersion_options`, `pillar_systematic_flows`, `pillar_factor_futures`, `pillar_macro_credit` | Signed integer MECE scorecard subtotals (`sum(pillars) + vol_cluster_adj == pm_score`) |
| **v8 Phase 3 Internals (71–78)** | `rsp_qqq_rsi14`, `rsp_qqq_ma200_pct`, `rsp_spy_1d`, `cyc_def_1d`, `sector_above_50d_pct`, `breadth_state`, `spy_kaufman_er21`, `spy_er21_pct_1y` | `rsp_qqq_rsi14`/`sector_above_50d_pct`/`spy_er21_pct_1y`: `.1f`; spreads/ma200: `.2f`; `spy_kaufman_er21`: `.3f` (`[0, 1]`); `breadth_state`: canonical string |

---

## 6. Two-Panel SVG Chart Specification (`render_vix_term_svg`)

- **Date Pairing:** Inner-joins `vix_series` and `vix3m_series` on ISO date, keeping the last `60` paired sessions (`paired = ...[-60:]`); no-op if `< 2` paired sessions. Optionally overlays `vix9d_series`, `cor1m_series`, and `dspx_series` on matching dates.
- **Geometry:** `820 × 460 px` when `>= 2` paired sessions contain both `COR1M` and `DSPX` (`has_disp_panel=True`); otherwise `820 × 300 px`. Dark slate background (`#0f172a`).
- **Panel 1 (Vol Term Structure):** Plots `VIX` (solid `#38bdf8`), `VIX3M` (dashed `#a78bfa`), and optional `VIX9D` (`#fbbf24`). Draws vertical translucent stress ticks (`stroke="#f43f5e" stroke-opacity="0.18"`) on every session where `v3 > 0 and v >= v3` (backwardation).
- **Panel 2 (Dispersion vs. Implied Correlation):** Y-axis always includes `14.0` so the dashed horizontal `COR1M 14% Pinch` threshold line (`#f43f5e`, `stroke-dasharray="4,4"`) is always visible.
- **Lagged-Series Spread Protection:** Header `DSPX−VIX` spread uses the **latest date-aligned pair where `ds is not None`** (`last_valid_spread`), never substituting `0.0` or subtracting mismatched dates when `DSPX` lags `VIX` by 1 session.

---

## 7. Golden End-to-End Worked Numerical Trace (`2026-12-24 / 2026-12-28` Live Tape)

An independent reviewer can reproduce every output of the live `2026-12-28 21:26 HKT` dry-run by hand from these exact inputs:

### 7.1 Raw Market Inputs
- **CBOE EOD (`2026-12-24`, 19/19 series):** `VIX=14.82`, `VIX3M=18.71`, `VIX9D=11.71`, `VIX1D=11.19`, `VIX6M=21.14`, `VIX1Y=22.61`, `VVIX=79.12` (`0.4%` 1Y pct → `<1st`), `SKEW=152.37` (`86th`), `COR1M=9.70%`, `COR3M=11.51%`, `COR1Y=18.20%`, `DSPX=33.99`, `VIXEQ=37.08`, `VXN=20.14`, `VXTLT=11.53`.
- **CBOE Options (`2026-12-24`):** `Equity P/C=0.44` (`5D=0.53`), `SPX P/C=0.82` (`OI P/C=1.37`), `VIX Call/Put OI=2.46x`.
- **Finviz Live ETFs (`2026-12-28`):** `SPY` (`$735.87`, `SMA20 +1.80%`, `SMA50 -0.27%`, `SMA200 -0.21%`, `RelVol 0.34x`, Parkinson RV `9.3% / 13.8%`), `QQQ` (`$674.78`, `+2.52% / +0.45% / -2.06%`), `IWM` (`$266.83`, `-0.49% / -1.97% / -4.87%`), `SMH` (`SMA200 -16.88%`), `MTUM` (`SMA200 -8.07%`), `SPHB−SPLV 1W = -5.72%`, `RSP−SPY 1M = -2.04%`.
- **CFTC COT (`2026-12-21`, 7d old `<= 14d`):** `ES 44th`, `RTY 88th`, `VIX 77th`, `JPY 85th` (`-18,220`).
- **Local Cross-CSVs (`2026-12-24`, 4d old `<= 7d`):** `10Y Real = 2.87%`, `ORCL 5Y CDS = 356.5 bp`, `CRWV 5Y CDS = 1,154.4 bp`.
- **Optional Tauric (`TAURIC_API_KEY` active):** Live `VIX = 17.10` (`2026-12-28`), `MOVE = 82.73`, `CCC OAS = 1,332 bp`, `SPY` 260D OHLCV (`rv_5d=13.9%`, `rv_21d=20.4%`, `gap_vol_ratio=0.58`, `rolloff_5d_rms=13.8%`, trapped shocks `T+7 -1.50%`, `T+11 -2.93%`, `T+16 +3.30%`), `SPY–TLT 63D corr = -0.31`, `SPY` Call/Put Walls `\$750 / \$700` (`OI-GEX +\$1,194M/1%`).

### 7.2 Step-by-Step Verification (Full Mode vs. Zero-Key Mode)

| Stage | Calculation | Full Mode (`TAURIC_API_KEY`) | Zero-Key Mode (`$0`) |
| :--- | :--- | :--- | :--- |
| **Vol Term + Live Guard** | EOD `14.82 / 18.71 = 0.792`; live spike `17.10 - 14.82 = +2.28 >= 1.5` → `17.10 / 18.71 = 0.914` | `eff_vix_ratio = 0.914` → **Signal 1 = `0`** | `eff_vix_ratio = 0.792` → **Signal 1 = `+2`** |
| **Dispersion Pinch** | `COR1M 9.7% <= 14%` AND `DSPX−VIX = 33.99 − 14.82 = +19.2 >= 15.0` → `pinch=True` | **Signal 2 = `-2`** | **Signal 2 = `-2`** |
| **Skew & VVIX** | `SKEW 152.4 >= 150` (`-1`), `VVIX 79.1 < 110` (`0`) | **Signal 3 = `-1`** | **Signal 3 = `-1`** |
| **Options P/C** | `eq_pc 0.44 <= 0.48` AND `spx_pc 0.82 >= 0.78` | **Signal 4 = `-1`** | **Signal 4 = `-1`** |
| **CTA & Cliffs** | `SPY` (`+5`, fresh breach 50D/200D), `QQQ` (`-1`, sell cliff 50D `+0.45%`), `IWM` (`-55`) → `w_cta = -6`, `-1.5%` shock `w_delta = -28 <= -20` | **Signal 5 = `-2`** | **Signal 5 = `-2`** |
| **Vol-Control & `VRP`** | Full: `eff_vol = 0.70*20.4 + 0.30*14.82 = 18.73%` → `Alloc = 53.5%` (`54%`), `VRP = 14.82 - 20.4 = -5.6`, `T+1..T+5` RMS `13.8%` vs `13.9%` → `delta_5d = -0.1pp` → `NEUTRAL`. Zero-key: Parkinson `13.8%` → `Alloc = 71%`, `VRP = +1.0`, `9.3/13.8 = 0.67 <= 0.85` → `MECHANICAL BUYING` (`+3.4pp < 4.0`). | **Signal 6 = `0`** | **Signal 6 = `+1`** |
| **Factor Tape** | `SMH -16.9% <= -10%` AND `SPHB−SPLV 1W -5.72% < -1.5%` | **Signal 7 = `-2`** | **Signal 7 = `-2`** |
| **CFTC COT** | Fresh (`7d <= 14d`); `RTY 88th >= 85` AND `IWM -4.87% < 0` → `rty_trap=True` | **Signal 8 = `-1`** | **Signal 8 = `-1`** |
| **Macro & Credit Veto** | Rates bucket (`10Y Real 2.87% >= 2.50` → `-1`) + Credit bucket (`ORCL 356.5 >= 250`, `CRWV 1154.4 >= 800`, `CCC 1332 >= 1000` → `-1`) | **Signal 9 = `-2`** | **Signal 9 = `-2`** |
| **Total & Call** | Sum of Signals 1–9 (`forced_unwind=False` since `eff_vr < 1.00` & `flow != FORCED SELLING`) | **`-11` → `MAX DEFENSIVE / DE-GROSS`** (`<= -10`) | **`-8` → `DEFENSIVE / HEDGED`** (`-9..-3`) |
| **Regime & Hedge** | Priority 3 (`has_trigger_cliff` & `has_fresh_breach` & `factor_stress` & `pinch` & `skew>=145`) | `FRAGILE / TRIGGER CLIFF` · Priority 2 Negative `VRP (-5.6)` + `SKEW>=145` → ATM/25Δ put spreads + VIX call spreads | `FRAGILE / TRIGGER CLIFF` · Priority 3 Steep `SKEW (152.4)` + `VVIX<90` → 25Δ/10Δ put spreads + VIX call spreads |

---

## 8. Failure Mode & Effects Analysis (FMEA)

| Failure Mode | Trigger / Root Cause | Impact If Unmitigated | Built-In Mitigation & Residual Risk |
| :--- | :--- | :--- | :--- |
| **Corporate Actions / Splits / Ex-Dividends in OHLCV** | Unadjusted ETF close series drops `-50%` on a 2:1 split or `-0.4%` on ex-div | Fabricates massive `rv_21d` spike, traps fake `locked_shocks`, breaks `tsmom_score` | Live-verified Tauric `/history` contract returns **`price_basis: "split_dividend_adjusted"`** (`timezone: "America/New_York"`). **Residual risk:** If an upstream vendor ever changed `price_basis` silently, returns would distort; future hardening should assert `price_basis == "split_dividend_adjusted"`. |
| **Half-Day / Holiday Session Volume** | Early close (e.g., Dec 24 / day after Thanksgiving) produces `SPY RelVol ~ 0.30x` | Trips `Thin Liquidity Tape` calendar flag and Signal 9 soft veto (if macro/credit clean) | Intentional conservative bias (thin holiday books genuinely carry gap risk); capped so Signal 9 only penalizes `-1` when `sc == 0`. |
| **Intraday vs. EOD Timestamp Skew** | Finviz ETFs & Tauric live VIX reflect session `T` while CBOE CSVs still reflect `T-1` | Stale EOD `VIX/VIX3M` awards `+2` during a morning selloff | Asymmetric Live-VIX Guard (`effective_vix_ratio`) downgrades Signal 1, Regime, and `forced_unwind` on live spikes while preserving aligned EOD `vix`/`vixRatio` in summary regexes. **Residual risk:** Zero-key mode lacks live intraday VIX. |
| **Single Delayed CBOE CSV** | One CSV (e.g., `DSPX` or `VIX9D`) lags `VIX` by 1+ days | Cross-date division creates fake backwardation or `+0.0` SVG spread | `_aligned_latest_pair` pairs strictly on latest common date, flags `stale_mismatch=True`, degrades `cboe_indices`, and SVG uses `last_valid_spread`. |
| **Finviz HTML DOM Change / HTTP 429** | Finviz changes `data-column-id` attributes or rate-limits screener batch | Missing ETF rows drop CTA/factor coverage | 3-tier resilience: (1) 2-request batch (`v=171`, `v=141`), (2) per-ticker `quote.ashx` fallback, (3) `etf_pos_from_ohlcv` hydration for the 7 core Tauric ETFs; missing count surfaced in `finviz_etfs` provenance (`DEGRADED`). |
| **Unsigned OI-GEX Sign Inversion** | Customers are net *buyers* of calls / *sellers* of puts (opposite of textbook dealer convention) | Unsigned OI-GEX shows positive pinning gamma when dealers are actually short gamma | Explicitly isolated from Scorecard & Regime logic (display/context only) and mandatorily labeled *"Unsigned OI-convention proxy; not signed OPRA flow"* in Executive Snapshot, Section 2, and Section 7 Coverage Boundary. |
| **CFTC Government Shutdown / Upstream Workflow Failure** | CFTC stops publishing (`> 14d`) or `fedwatch`/`ai-credit` cron fails (`> 7d`) | Stale COT or stale CDS/real-rate vetoes permanently distort sizing | Hard TTL gates auto-exclude stale values (`cot_stale=True`, `rates_stale=True`, `credit_stale=True`) and flag `DEGRADED` in Section 6 `Feed Provenance & Health`. |
| **Perfect `-1.00` Stock-Bond Correlation Singularity** | Synthetic or degenerate short window hits `corr_63d = -1.00` under equal-risk weights | Zero portfolio variance ($\sigma_{\text{RP}} = 0$) causes division-by-zero / `None` leverage | Correlation clamped strictly to `[-0.99, +0.99]` inside variance math; leverage capped at `250.0%`. |

---

## 9. Master Verification & Spec-to-Test Traceability Matrix

| Verification Layer | Command / Test Method | Covered Specifications & Invariants |
| :--- | :--- | :--- |
| **Vol Curve, Live Guard, Dispersion, Hedge Selector, Options** | `test_dispersion_correlation_and_cboe_options_parsing`, `test_vol_options_spec_date_alignment_pinch_and_cboe_reads`, `test_v4_vol_term_structure_alignment_live_guard_and_hedge_recommender`, `test_v4_tauric_options_walls_vixpiration_cot_staleness_and_provenance` | `docs/specs/positioning/vol-options.md` (INV-VO-1..7) |
| **OHLCV C2C RV, Exact 21D Roll-Off, Trapped-Shock Gate, Risk-Parity** | `test_vol_control_flow_details_and_shock_matrix`, `test_vol_control_spec_variance_projection_fallbacks_and_monotonicity`, `test_v4_ohlcv_c2c_rolloff_trapped_shocks_and_risk_parity` | `docs/specs/positioning/vol-control.md` (INV-VC-1..7) |
| **CTA Metrics, Directional Cliffs, TSMOM, Non-Masking, 5-Scenario Matrix** | `test_cta_metrics_flip_triggers_and_cliff_detection`, `test_cta_shock_spec_directional_cliffs_zero_drift_and_monotonicity`, `test_v4_cta_major_break_non_masking_and_combined_vol_control_shock` | `docs/specs/positioning/cta-shock.md` (INV-CTA-1..7) |
| **Headline Regime & Dynamic Desk Stance** | `test_regime_classification_calendar_and_pm_scorecard`, `test_regime_spec_precedence_parity_and_missing_data`, `test_v4_scorecard_and_regime_audit_fixes` | `docs/specs/positioning/regime.md` (INV-REG-1..6) |
| **9-Signal PM Scorecard & Circuit Breaker** | `test_pm_scorecard_spec_bounds_edge_cases_and_monotonicity`, `test_v4_scorecard_and_regime_audit_fixes` | `docs/specs/positioning/scorecard.md` (INV-SC-1..8) |
| **CFTC COT, VIXpiration, US-Market Calendar, Cross-CSV TTL** | `test_cot_calendar_and_cross_csv_staleness_spec`, `test_v4_tauric_options_walls_vixpiration_cot_staleness_and_provenance` | `docs/specs/positioning/cot-calendar.md` (INV-CC-1..6) |
| **Provenance, SVG, Tauric Parsers & Regex Contract** | `test_build_markdown_v3_dashboard_contract_and_svg`, `test_tauric_move_credit_vts_parsers_and_provenance`, `test_v4_scorecard_and_regime_audit_fixes` (VIX non-hijack), `node tests/web/check_summary_contract.js`, `python3 scripts/ops/verify_gates.py` | `docs/specs/positioning/architecture-provenance.md` (Sections 3–6) |
