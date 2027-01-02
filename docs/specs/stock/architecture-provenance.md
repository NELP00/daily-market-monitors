# Stock Monitor — System Architecture, Schemas, Provenance & FMEA

Normative for [`monitor_stock.py`](../../../scripts/monitors/monitor_stock.py) (`StockConfig`, `load_watchlist_entry`, `config_from_env`, `normalize_sec_cik`, `_compute_stock_analytics_bundle`, `_collect_stock_feeds`, `main`, `build_markdown`, `update_stocks_history_csv`, `format_webhook_summary`, `send_webhook`), [`stock/{news,render,sec,tauric}.py`](../../../scripts/monitors/stock/__init__.py), and [`stocks-daily-monitor.yml`](../../../.github/workflows/stocks-daily-monitor.yml). Tests: [`test_monitor_stock_institutional.py`](../../../tests/python/monitors/test_monitor_stock_institutional.py), [`check_summary_contract.js`](../../../tests/web/check_summary_contract.js), [`verify_gates.py`](../../../scripts/ops/verify_gates.py). Consumers: [`web/server.js`](../../../web/server.js) (`extractSummaryMetrics`, `stockMonitors[].scheduleHkt`), [`web/app.js`](../../../web/app.js).

## 1. Scope, Pack Index & Model Tiers

Governs single-stock system plumbing: `StockConfig` + `watchlist.json` profile auto-loading, safe `SEC_CIK` handling, single-pass analytics orchestration, the 18-feed provenance state machine, 40-column `stocks-history.csv`, `/tmp` daily benchmark/fuel caching, `web/server.js` regexes, webhook summaries, daily DAG scheduling, and FMEA.

| Spec File | Scope | Primary Entry Points |
| :--- | :--- | :--- |
| **`architecture-provenance.md`** *(this doc)* | Plumbing, `StockConfig`, `SEC_CIK`, 18-feed provenance, 40-col CSV, web regexes, webhook, DAG & FMEA | `StockConfig`, `load_watchlist_entry`, `normalize_sec_cik`, `_compute_stock_analytics_bundle`, `build_markdown`, `update_stocks_history_csv`, `format_webhook_summary` |
| [`cross-monitor.md`](./cross-monitor.md) | Row-coherent `<= 7d` macro CSVs, WoW deltas, Henry Hub NG/`UNG`, `TICKER_PROFILES` (`NBIS`/`BE`/`EROC`/`RKT`/`NVDA`/`AVGO`) | `_load_csv_snapshot`, `resolve_ticker_profile`, `load_cross_monitor_context`, `fetch_natgas_fuel_context` |
| [`sec-filings.md`](./sec-filings.md) | SEC XML/iXBRL (`Form 4`/Up-C, `144`, `13D/13G`, `8-K` items & badges), XBRL entry, 14d/90d insider & dilution signals, MSPR guard | `parse_form4_xml`, `summarize_13g_xml`, `summarize_html_filing`, `extract_insider_signals`, `fetch_sec_filings*` |
| [`execution-vol-options.md`](./execution-vol-options.md) | C2C RV + gap share (`Tauric`/`YahooChart`), exact DMAs, 60D OLS beta/`R²`/pair hedge, earnings countdown + var-stripped move, options Greeks & Trade Expression | `compute_ohlcv_analytics`, `compute_factor_beta_alpha`, `compute_execution_metrics`, `resolve_earnings_event`, `parse_tauric_options_*`, `recommend_stock_trade_expression` |
| [`fundamentals-peers.md`](./fundamentals-peers.md) | Finviz snapshot, Up-C/financials guards, audited SEC XBRL cash quality/RPO/runway, strict `EV/Sales` vs `P/S`, batch peers, `1M/3M` revisions & 63D EPS/PE quadrant | `parse_finviz_quote_html`, `parse_sec_xbrl_fundamentals`, `compute_fundamental_health`, `fetch_finviz_batch_peers`, `compute_relative_value`, `reconcile_analyst_consensus` |
| [`news-catalyst.md`](./news-catalyst.md) | Finnhub + Google RSS (no Yahoo RSS), entity anti-collision, Jaccard `0.55` dedup, non-Latin suppression, mega-cap prioritization, sentiment & Tauric brief TTLs | `fetch_news`, `is_headline_relevant`, `normalize_headline_key`, `prioritize_catalyst_headlines`, `compute_headline_sentiment` |
| [`scorecard.md`](./scorecard.md) | Pure zero-I/O `Setup Trend`, bounded `PM Sizing Directive` (`-12..+7`), `Desk Alerts` & vetoes | `evaluate_stock_scorecard`, `synthesize_stock_scorecard` |
| [`data-audit-and-paid-roadmap.md`](./data-audit-and-paid-roadmap.md) | 18-feed audit, mode-/sector-aware Coverage Boundary (`ai_semis` incl.) & paid-data ROI roadmap | `build_coverage_boundary` |

**Model Tiers (no multi-year out-of-sample backtest of Tier C cutoffs):**
- **Tier A (Exact Identities):** `EV/Sales` (never `P/S`), Up-C share-count consistency, same-period SEC XBRL identities (`Net Debt`, `FCF = OCF - |CapEx|`, `OCF/NI`, `CapEx/Rev`), C2C RMS RV, 60D OLS $\beta$/$R^2$/$\sigma_{\text{idio}}$, Finviz DMA inversion, Form 4 `<nonDerivativeTable>` holdings, US-Eastern dates, `(date, ticker)` CSV upsert key.
- **Tier B (Street-Standard):** Parkinson RV fallback (`0.60 * sqrt(252)`), `1σ` 1W move (`vol / sqrt(52)`), unsigned OI walls/Max Pain/`25Δ` skew/OI-GEX, `10Y + 1.75%–2.15%` 30Y mortgage band, OLS pair hedge (`R² >= 0.25`, capped `1.50×`), variance-stripped earnings straddle.
- **Tier C (Desk Heuristics):** Thin-tape (`Rel Vol < 0.65x` + `$250M/$1B` dollar-vol guard), `< 1,000` contracts / `>= 12%` ATM spread veto, `±2%` DMA cliffs, `SI >= 18%/30%`, `IV >= 100%` / `VRP < 85%` guard, `14d` binary earnings, `14d/90d` insider clusters, `< 6Q` runway, `|idio_z_1d| >= 2.2σ`, CDS tiers, TTLs (`7d` CSV / `60d` MSPR / `14d` digest / `30d` thesis / `180d` FPI), Jaccard `0.55`, scorecard weights.

## 2. Runtime Architecture & DAG Schedule

- **Runtime & Shared Layer:** Python 3.12 via locked `uv` 5-package allowlist (`httpx`, `tenacity`, `pydantic`, `beautifulsoup4`, `jinja2`). Delegates shared parsing/time/OHLCV/valuation/hysteresis/concurrency/CSV/RSS/provenance/Tauric/I/O to [`scripts/common/`](../../../scripts/common/__init__.py) and domain fetchers/renderers to [`scripts/monitors/stock/`](../../../scripts/monitors/stock/__init__.py) (`news.py`, `render.py`, `sec.py`, `tauric.py`). `_collect_stock_feeds` fans out independent feeds via `collect_feeds_parallel`.
- **Single-Pass Analytics (`_compute_stock_analytics_bundle`):** Computes `exec_m`, `earnings_info`, `insider_signals`, `fund_health`, `rel_val`, `consensus`, `scorecard`, `trade_expr`, and `sentiment_summary` once per run and injects `_analytics=bundle` into `build_markdown` and `build_stock_history_row` (backward-compatible when omitted).
- **Same-Day `/tmp` Cache (`/tmp/dmm_stock_cache_<YYYY-MM-DD>.json`):** Caches shared Finviz peer/ETF benchmarks (`SPY`, `SMH`, `GRID`, `XLF`) and Henry Hub `NG` futures per US-Eastern date across watchlist runs (`NBIS`, `EROC`, `BE`, `RKT`, `NVDA`, `AVGO`). Zero-key runs (`api_key == ""`) never read cached Tauric `NG` entries.
- **Schedule & Persistence:** Scheduled via [`daily-monitors-dag.yml`](../../../.github/workflows/daily-monitors-dag.yml) (see [`workflow-loops-and-architecture-spec.md`](../../architecture/workflow-loops-and-architecture-spec.md) §2.1 for wave order & cadence; mirrored by `web/server.js` `stockMonitors[].scheduleHkt`) via [`run_stocks_watchlist.py`](../../../scripts/ops/run_stocks_watchlist.py) (in-process `run_stock_monitor` reusing pooled `httpx.Client`). [`stocks-daily-monitor.yml`](../../../.github/workflows/stocks-daily-monitor.yml) is `workflow_dispatch`-only (`inputs.ticker`). Prior CSVs pull from and updated CSVs/reports push to **Firestore** via `sync-monitor-firestore` ([`sync_firestore.py`](../../../scripts/ops/sync_firestore.py)); nothing generated is committed to Git.
- **Zero-Key Degradation:** Optional keyed feeds (`FINNHUB_API_KEY`, `TAURIC_API_KEY`) skip network I/O and log `unavailable` (`not_configured`, `retryable=False`) when unset; OHLCV and factor benchmarks automatically fall back to `$0` Yahoo Chart JSON (`query1`/`query2` w/ browser UA).

## 3. Immutable `StockConfig`, `watchlist.json` Wiring & `normalize_sec_cik`

- **`load_watchlist_entry(ticker)` / `config_from_env`:** Case-insensitively loads `data/watchlist.json` onto frozen `StockConfig.watchlist_entry` (supporting overrides for `theme`, `sector_type`, `macro_links`, `rate_sensitivity`, `credit_exposure`, `benchmarks`, `factor_benchmark`, `peers`, `companyName`, `cik`). `build_markdown` and fetchers accept explicit `config: StockConfig | None` (legacy module globals remain import-time defaults only so in-process multi-ticker runs never leak state).
- **`normalize_sec_cik(raw_cik)`:** Valid digits → 10-digit zero-padded string (`"1513845"` → `"0001513845"`); blank, `None`, `"0"`, `"0000000000"`, or non-numeric → `""` (never queries `CIK0000000000.json`, records `reason="cik_unconfigured"`, `retryable=False`, omits `(CIK ...)` from heading).

## 4. 18-Feed Provenance & Error Taxonomy

Emitted in canonical `FEED_PROVENANCE_ORDER` under `### Feed Provenance & Health` (omitting non-applicable theme-conditional feeds):

| # | Key | Mode | Key Provenance Notes |
| :-: | :--- | :---: | :--- |
| 1 | `finnhub_quote` | Key | `as_of` from Finnhub `t` Unix timestamp (US Eastern). |
| 2 | `finviz_positioning` | `$0` | Direct HTTP/parse error capture; 401/403 short-circuits batch fallbacks. |
| 3 | `tauric_ohlcv` | Key / `$0` | Tauric 260D OHLCV primary; `$0` Yahoo Chart fallback. |
| 4 | `factor_benchmarks` | Key / `$0` | `SPY` + primary theme ETF (`SMH`/`GRID`/`XLF`/`QQQ`), `/tmp`-cached/day. |
| 5 | `optioncharts_flow` | `$0` | `as_of` = `opt_date`; `degraded` if stale (`> 5d`) or `< 1,000` contracts. |
| 6 | `tauric_options` | Key | OI walls, Max Pain, `25Δ` skew, unsigned `OI-GEX`, IV term ratio, ATM spread. |
| 7 | `sec_xbrl` | `$0` | SEC `companyfacts/CIK*.json`; `degraded` when `fpi_annual_lag` (`age_days > 180`). |
| 8 | `sec_filings` | `$0` / Key | Records active source (`Finnhub` vs. `SEC EDGAR`), latest date, or `cik_unconfigured`. |
| 9 | `finnhub_sentiment` | Key | Analyst + insider MSPR; `degraded` when MSPR `> 60d` old. |
| 10 | `peer_comps` | `$0` | Finviz separate stock (`v=152`) & ETF (`v=141`/`171`) batches; loaded/expected counts. |
| 11 | `cross_monitor_csvs` | `$0` | Fresh vs. stale (`> 7d`) upstream CSVs; `degraded` in live & fallback `_build_stock_feed_states`. |
| 12 | `energy_fuel` | Key / `$0` | `"energy"` tickers (`BE`, `EROC`): Henry Hub `NG` futures + `$0` `UNG` proxy. |
| 13 | `tauric_analyst` | Key | Targets, ratings, trailing/forward EPS (feeds subject Fwd P/E fallback). |
| 14 | `tauric_calendar` | Key | Next earnings date + consensus EPS/revenue bar. |
| 15 | `tauric_digest` | Key | `degraded` if `digest_date > 14d`. |
| 16 | `tauric_thesis` | Key | `degraded` if `generated_at > 30d`. |
| 17 | `tauric_research` | Key | `degraded` if `prepared_for > 30d`. |
| 18 | `news_feed` | `$0` / Key | Distinguishes `0 matching headlines` (`degraded`, non-retryable) from upstream outages. |

**Errors & Bounds:** `_classify_fetch_error` delegates to `classify_fetch_error(style="standard")` (`httpx` + `urllib`); `_parse_tauric_http_error` maps `{error: {code, retry}}` (`retry == "never"` → `retryable=False`); `tauric_http_get` enforces `TAURIC_MAX_BYTES = 1_500_000` via streaming `read_bounded`.

## 5. Daily Snapshot Persistence (`data/stocks-history.csv`, 40 Columns)

Append-only schema (`STOCK_HISTORY_COLUMNS`, 40 columns; synced to Firestore — not tracked in Git):

```text
date,ticker,price,change_pct,mkt_cap_bn,ev_bn,ev_sales,fwd_pe,pb,sales_qoq_pct,gross_margin_pct,short_float_pct,short_ratio,rel_vol,iv_30d_pct,iv_rank,rv_1m_pct,vrp_pct,pc_vol,pc_oi,target_mean,target_upside_pct,fwd_eps,setup_trend,sizing_directive,alert_count,beta_60d_spy,beta_60d_theme,r2_theme,idio_z_1d,skew_25d_pts,oi_gex_m,xbrl_cash_m,xbrl_rpo_m,xbrl_fcf_m,sizing_score,front_straddle_pct,front_dte,earnings_implied_pct,eps_pe_quadrant
```

- **Cols 27–40:** 60D OLS (`beta_60d_spy`, `beta_60d_theme`, `r2_theme`, `idio_z_1d`), options Greeks (`skew_25d_pts`, `oi_gex_m`), audited XBRL `$M` (`xbrl_cash_m`, `xbrl_rpo_m`, `xbrl_fcf_m`), `sizing_score`, and Phase 4 (`front_straddle_pct`, `front_dte`, `earnings_implied_pct`, `eps_pe_quadrant`).
- **Upsert & Lookbacks:** `update_stocks_history_csv` upserts idempotently by `(date, ticker)` (US-Eastern date, sorted, seamlessly upgrading 26/35/36-col rows). `load_prior_stock_snapshot` returns strictly prior `prev`, `recent_rows` (last 15), `wow`, `m1`, `m3`, and `history_stats` (incl. `valuation_rows` for 63D quadrant).

## 6. Web Summary Contract & Webhook Formatting

**`web/server.js` (`extractSummaryMetrics`, 9 regexes → 11 fields; CI requires `price` and `shortFloat`):**

```text
price, changePct   /\|\s*\*\*Last Price\*\*\s*\|\s*\*\*\$([\d.,]+)\*\*(?:\s*\(\*\*([+-]?[\d.]+%)\*\*)?/
shortFloat         /\|\s*\*\*Short Interest\*\*\s*\|\s*\*\*([\d.]+%)\*\*/
iv30d, ivRank      /30d IV\s+\*\*([\d.]+%)\*\*(?:\s*\(IV Rank\s+\*\*([\d.]+)\*\*\))?/
pcVol              /Put\/Call Vol\s+\*\*([\d.]+)\*\*/
sentiment          /\|\s*\*\*Headline Sentiment\*\*\s*\|\s*\*\*([^*]+)\*\*/
target             /Mean Target\s+\*\*\$([\d.,]+)\*\*/
setupTrend         /\*\*Setup Trend:\s*`([^`]+)`\*\*/
sizingDirective    /\*\*PM Sizing Directive:\s*`([^`]+)`\*\*/
tauricStance       /\*\*Tauric Research Stance:\*\*[^`]*`([^`]+)`/
```

**Webhook (`format_webhook_summary`, `max_chars=1900`):** Never slices mid-table; keeps header, `Setup Trend`, `PM Sizing Directive`, `Desk Alerts`, `Trade Expression`, `Vol-Budget Weight Guide`, key snapshot rows (`Last Price`, `Audited XBRL & Cash Quality`, `XBRL Multi-Q Trajectory`, `Execution & Risk Sizing`, `Earnings Calendar`, `Short Interest`, `Options OI & IV`, `Analyst Consensus`/`Target`), and top 3 SEC/catalyst bullets on line boundaries.

## 7. Failure Modes & Mitigations (FMEA)

| Failure Mode | Detection | Fallback / Mitigation |
| :--- | :--- | :--- |
| Upstream macro CSV stale (`> 7d`) / missing | `cross_monitor_csvs` → `DEGRADED` | Fail-closed `NO NEW ADDS` veto (`cap_veto`); suppress stale numeric backdrops. |
| Finviz 401/403/429 or DOM change | `finviz_positioning`/`peer_comps` → `UNAVAILABLE` | 401/403 short-circuits loops; falls back to Finnhub, OHLCV, SEC XBRL & Tauric. |
| `TAURIC_API_KEY` unset or 404 `not_published` | `tauric_*` → `UNAVAILABLE` (`retryable=False`) | `$0` Yahoo Chart OHLCV (`query1`→`query2`), Parkinson RV fallback, `UNG`, SEC XBRL, OptionCharts, Finnhub/Finviz. |
| FPI `20-F` XBRL lag (`age_days > 180`) | `sec_xbrl` → `DEGRADED` (`fpi_annual_lag`) | Tag `⚠️ (FPI annual lag)`; suppress stale `EV/Ann.Sales` override and XBRL scorecard penalties. |
| Blank/invalid `SEC_CIK` | `normalize_sec_cik` → `""` | Zero SEC HTTP calls; log `cik_unconfigured`. |
| Both news feeds fail | `news_feed` → `UNAVAILABLE` (`retryable=True`) | Distinguished from `0 matching headlines` (`degraded`, non-retryable). |
| Firestore sync error | `sync_firestore.py` non-zero exit | `if: always()` push saves healthy tickers; job fails loudly on missing token or HTTP error. |

## 8. Invariants & Test Traceability (`test_monitor_stock_institutional.py`)

| ID | Invariant | Enforcing Test |
| :--- | :--- | :--- |
| **INV-ARCH-1** | `normalize_sec_cik` maps `""`/`"0"`/`"abc"` → `""`; SEC fetchers issue 0 calls and log `cik_unconfigured`. | `test_wave1_stock_config_cik_and_provenance` |
| **INV-ARCH-2** | `StockConfig` isolates per-ticker state regardless of module globals (`ms.TICKER`). | `test_wave1_stock_config_cik_and_provenance` |
| **INV-ARCH-3** | Upstream HTTP/timeout/stale-CSV errors record exact `status`, `reason`, `retryable` in `Feed Provenance & Health`. | `test_wave1_stock_config_cik_and_provenance`, `test_v4_watchlist_wiring_and_provenance_fixes`, `test_tauric_httpx_status_error_envelope_and_ohlcv_fallback_provenance` |
| **INV-ARCH-4** | Idempotent `(date, ticker)` 40-col CSV upsert upgrades legacy 26/35/36-col files cleanly. | `test_wave1_stocks_history_csv_upsert_and_prior_delta`, `test_v4_watchlist_wiring_and_provenance_fixes`, `test_phase4_earnings_straddle_persistence_and_63d_quadrant` |
| **INV-ARCH-5** | `format_webhook_summary` stays `<= 1900` chars on line boundaries preserving `Trade Expression`, `Vol-Budget Weight Guide` & `Audited XBRL`. | `test_wave1_webhook_summary_and_finnhub_quote_timestamp`, `test_p2_pm_weight_guidance_and_banner` |
| **INV-ARCH-6** | `daily-monitors-dag.yml` schedules `stocks` after upstream macro monitors ([`workflow-loops-and-architecture-spec.md`](../../architecture/workflow-loops-and-architecture-spec.md) §2.1); `stocks-daily-monitor.yml` is `workflow_dispatch`-only; `web/server.js` mirrors `scheduleHkt`. | `test_wave1_workflow_cron_and_gitignore_contract` + `verify_gates.py` |
| **INV-ARCH-7** | `config_from_env` auto-loads `data/watchlist.json` overrides; `_compute_stock_analytics_bundle` matches inline `build_markdown`. | `test_v4_watchlist_wiring_and_provenance_fixes`, `test_finviz_403_short_circuit_and_etf_cache` |
