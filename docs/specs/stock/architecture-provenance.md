# Stock Monitor (`v4.1`) — System Architecture, Schemas, Provenance & FMEA Spec

**Document Version:** `4.1`  
**Effective Date:** `2026-12-29`  
**Status:** Normative system-level specification for [`scripts/monitors/monitor_stock.py`](../../../scripts/monitors/monitor_stock.py) (`StockConfig`, `load_watchlist_entry`, `config_from_env`, `normalize_sec_cik`, `_compute_stock_analytics_bundle`, `_collect_stock_feeds`, `main`, `build_markdown`, `_render_stock_*`, `_classify_fetch_error`, `_parse_tauric_http_error`, `_build_stock_feed_states`, `tauric_http_get`, `update_stocks_history_csv`, `format_webhook_summary`, `send_webhook`) and [`.github/workflows/stocks-daily-monitor.yml`](../../../.github/workflows/stocks-daily-monitor.yml)  
**Verified By:** [`tests/python/monitors/test_monitor_stock_institutional.py`](../../../tests/python/monitors/test_monitor_stock_institutional.py), [`tests/web/check_summary_contract.js`](../../../tests/web/check_summary_contract.js), [`scripts/ops/verify_gates.py`](../../../scripts/ops/verify_gates.py)  
**Consumer Contract:** [`web/server.js`](../../../web/server.js) (`extractSummaryMetrics`, `stockMonitors[].scheduleHkt`) and [`web/app.js`](../../../web/app.js)

---

## 1. Single Purpose & Specification Pack Index

This spec governs **single-stock monitor system plumbing**: immutable runtime configuration (`StockConfig`) with production `data/watchlist.json` profile auto-loading (`load_watchlist_entry`), safe `SEC_CIK` handling, single-pass analytics orchestration (`_compute_stock_analytics_bundle`), the complete **18-feed** provenance & error-taxonomy state machine, idempotent daily history CSV persistence (**35 columns** in `data/stocks-history.csv`), same-day `/tmp` benchmark/fuel cache isolation, downstream `web/server.js` regex contracts, structured webhook delivery, workflow cron ordering, and Failure Mode & Effects Analysis (FMEA).

It is intentionally separate from all domain analytics specs:

| Spec File | Single Purpose (Strict Boundary) | Primary Entry Points |
| :--- | :--- | :--- |
| **`docs/specs/stock/architecture-provenance.md`** *(this doc)* | Runtime architecture, `StockConfig` + `load_watchlist_entry`, `SEC_CIK` validation, single-pass analytics bundle, 18-feed provenance state machine, 35-col `stocks-history.csv` schema, web contract, webhook formatting, cron ordering & FMEA | `StockConfig`, `load_watchlist_entry`, `normalize_sec_cik`, `_compute_stock_analytics_bundle`, `_collect_stock_feeds`, `main`, `build_markdown`, `_render_stock_*`, `_build_stock_feed_states`, `update_stocks_history_csv`, `format_webhook_summary` |
| [`docs/specs/stock/cross-monitor.md`](./cross-monitor.md) | Row-coherent upstream macro CSV ingestion, `<= 7d` staleness TTLs, WoW deltas (`4–14d` lookback), v4 `positioning-history.csv` + `ccc_oas_bp` mapping, Henry Hub NG / `UNG` power fuel input, and config-driven ticker macro-profile routing | `_load_csv_snapshot`, `resolve_ticker_profile`, `load_cross_monitor_context`, `fetch_natgas_fuel_context` |
| [`docs/specs/stock/sec-filings.md`](./sec-filings.md) | SEC filing ingestion/pacing, XML/iXBRL parsing (`Form 4` with Up-C derivative holdings, `144`, `13D/13G`, `8-K`/`6-K`/`10-Q` with event badges), audited `$0` XBRL Company Facts parsing, tiered dilution taxonomy, distinct-insider selling extraction, and MSPR staleness/distortion guard | `fetch_sec_filings*`, `parse_form4_xml`, `summarize_form4_xml`, `summarize_13g_xml`, `summarize_html_filing`, `parse_sec_xbrl_fundamentals`, `fetch_sec_xbrl_fundamentals`, `extract_insider_signals`, `fetch_finnhub_sentiment` |
| [`docs/specs/stock/execution-vol-options.md`](./execution-vol-options.md) | Exact `20/50/200-DMA` triggers & cliffs, close-to-close RV + gap share (Tauric OHLCV + `$0` Yahoo Chart fallback), **60D OLS factor beta, `R²`, idiosyncratic alpha `z-score` & pair-hedge sizing**, `VRP`, `1σ` weekly vs. binary earnings move, US-Eastern earnings countdown, options flow/liquidity/walls + **Tauric near-expiry contract Greeks (`25Δ Skew`, unsigned `OI-GEX`, IV term structure, ATM straddle/spread)**, and deterministic **Trade Expression** selector | `us_market_date`, `compute_ohlcv_analytics`, `parse_yahoo_chart_ohlcv`, `fetch_yahoo_chart_ohlcv`, `_ols_beta_regression`, `compute_factor_beta_alpha`, `compute_execution_metrics`, `resolve_earnings_event`, `fetch_options_flow`, `parse_tauric_options_chain_greeks`, `parse_tauric_options_positioning`, `recommend_stock_trade_expression` |
| [`docs/specs/stock/fundamentals-peers.md`](./fundamentals-peers.md) | Robust Finviz snapshot parsing, Up-C/multi-class share-count consistency guard, sector-aware valuation rules, **audited `$0` SEC XBRL cash quality / RPO backlog / prepayments / CapEx intensity / runway**, strict `EV/Sales` vs. `P/S` peer-median separation, XBRL ann. EV/Sales & Tauric Fwd P/E fallbacks, anti-429 Finviz batch peer/benchmark comps, peer medians + excess alpha, and analyst consensus reconciliation | `parse_finviz_quote_html`, `parse_sec_xbrl_fundamentals`, `compute_fundamental_health`, `fetch_finviz_batch_peers`, `fetch_benchmark_etfs`, `compute_relative_value`, `reconcile_analyst_consensus` |
| [`docs/specs/stock/news-catalyst.md`](./news-catalyst.md) | Verified news ingestion (no blocked Yahoo RSS), entity disambiguation/anti-collision, AI Datacenter & Power catalyst rules, publisher-invariant & stop-word semantic Jaccard (`0.55`) deduplication, non-Latin reprint suppression, subject-vs-peer catalyst classification, calibrated headline sentiment, and Tauric qualitative brief staleness/rendering | `fetch_news`, `fetch_finnhub_news`, `parse_rss_items`, `normalize_headline_key`, `_token_jaccard`, `_has_non_latin_script`, `compute_headline_sentiment`, `parse_tauric_digest`, `parse_tauric_thesis`, `parse_tauric_research` |
| [`docs/specs/stock/scorecard.md`](./scorecard.md) | Pure zero-I/O synthesis of `Setup Trend`, bounded `PM Sizing Directive` (`-12..+5`), prioritized `Desk Alerts`, and worked live numerical trace | `evaluate_stock_scorecard`, `synthesize_stock_scorecard` |
| [`docs/specs/stock/data-audit-and-paid-roadmap.md`](./data-audit-and-paid-roadmap.md) | Source-by-source institutional audit of all 18 feeds, dynamic mode- & sector-aware `Coverage Boundary` builder (including Yahoo `$0` OHLCV, FPI `20-F` annual lag & AI thesis verification disclosures), and ranked paid-data ROI roadmap | `build_coverage_boundary` |

### 1.1 Model Classification & Validation Disclosure

| Tier | Definition | Examples in `monitor_stock.py` (`v4.1`) |
| :--- | :--- | :--- |
| **Tier A — Exchange / Accounting Identities** | Exact mathematical, XML/XBRL-schema, or accounting rules with zero free parameters | `EV / Sales` (strictly separated from `P/S`), `Cash/sh × Shares` vs. `Market Cap` share-count consistency check, same-period SEC EDGAR XBRL balance-sheet & cash-flow identities (`Net Debt = Total Debt - Cash`, `FCF = OCF - |CapEx|` strictly requiring tagged `CapEx`, `OCF/NI %`, `CapEx/Rev %`), close-to-close annualized RMS RV ($\sqrt{\frac{252}{N}\sum r_i^2}$), trailing 60D OLS $\beta$, $R^2$, and residual $\sigma_{\text{idio}}$ (`n - 2` dof), exact `DMA = Finviz_Price / (1 + SMA%/100)` inversion, Form 4 `<nonDerivativeTable>` post-transaction share count (with separate derivative/Up-C annotation when `post_common == 0`), US Eastern (`America/New_York`) calendar delta, `(date, ticker)` CSV upsert key. |
| **Tier B — Literature / Street-Standard Approximations** | Established institutional conventions with standard proxy assumptions | Parkinson range-to-RV fallback (`0.60 × sqrt(252)`), diffusive `1σ 1W` move (`vol / sqrt(52)`), unsigned OI-convention Call/Put walls, Max Pain, `25Δ` Put–Call IV skew, unsigned near-expiry OI-GEX ($\sum \Gamma \cdot \text{OI} \cdot M \cdot S^2 \cdot 0.01 / 10^6$), `10Y UST + 1.75%–2.15%` 30Y mortgage band, dollar-neutral pair hedge notional (`β × $100` when `R² >= 0.25`). |
| **Tier C — Discretionary PM Heuristics** | Desk-calibrated risk rules and thresholds (not fitted via ML/regression) | `Rel Vol < 0.65x` thin-tape guard, `< 1,000` illiquid-options floor & `>= 12%` ATM spread options veto, `±2.0%` DMA trigger-cliff window, `SI >= 18% / 30%`, `30d IV >= 100%` extreme-vol cap, `30d IV < 85%` VRP `+1` carry guard, `14d` binary earnings window, `>= 2` distinct discretionary insiders (or `>= 3` Form 4 sales with `>= 1` discretionary) cluster-selling threshold, `< 6Q` XBRL cash-runway `-1` alert, `< 60%` OCF/NI working-capital drag info note, `|idio_z_1d| >= 2.2σ` shock note, `ORCL 5Y CDS >= 250 / 400 bp` & `CRWV 5Y CDS >= 1,000 / 1,300 bp` credit tiers, `7d` cross-CSV / `60d` MSPR / `14d` digest / `180d` FPI XBRL staleness TTLs, semantic Jaccard `>= 0.55` news dedup, PM Sizing Directive point weights. |

> **Validation Status Disclosure:** `monitor_stock.py` (`v4.1`) is deterministically verified by unit tests, `scripts/ops/verify_gates.py`, `tests/web/check_summary_contract.js`, and live dual-mode (`TAURIC_API_KEY` set vs. unset `$0` pure free mode) dry-runs across `NBIS`, `BE`, `EROC`, and `RKT`. No multi-year historical out-of-sample backtest or statistical optimization of Tier C thresholds has been performed.

---

## 2. End-to-End Architecture & Runtime Invariants

- **Runtime:** Python 3.12 with locked [`uv`](../../../pyproject.toml) runtime allowlist (`httpx`, `tenacity`, `pydantic`, `beautifulsoup4`, `jinja2`; enforced by `scripts/ops/verify_gates.py`). Delegates shared helpers (`HKT`, `us_market_date`, `iso_date_age_days(..., clamp_non_negative=True)`, `parse_float`, `safe_median`, `ohlcv_adapters.coerce_ohlcv_bars`, `core_analysis.ohlcv.compute_ohlcv_core(rv_decimals=1)`, `HysteresisPolicy` / `replay_hysteresis_note`, `collect_feeds_parallel`, `load_latest_csv_snapshot`, `write_csv_rows`, `parse_rss_feed`, `render_feed_provenance_markdown`, `classify_fetch_error`, `parse_tauric_http_error`, `emit_report_output`, `dispatch_webhook_safe`) to [`scripts/common/`](../../../scripts/common/__init__.py). `run_stock_monitor()` isolates network fan-out in `_collect_stock_feeds(...)` via `collect_feeds_parallel`, and `build_markdown()` packs `StockSnapshotContext` across 5 snapshot row builders inside `_render_stock_snapshot_table`, splits `_render_stock_relval_and_macro` into `_render_stock_peer_table` and `_render_stock_cross_monitor_section`, and delegates the remaining sections to `_render_stock_tauric_section` and `_render_stock_filings_news_and_tail`.
- **Single-Pass Analytics Architecture (`_compute_stock_analytics_bundle`):**
  - `main()` computes the full analytics bundle (`exec_m`, `earnings_info`, `insider_signals`, `fund_health`, `rel_val`, `consensus`, `scorecard`, `trade_expr`, `sentiment_summary`) **once** via `_compute_stock_analytics_bundle(...)` and passes `_analytics=bundle` into `build_markdown(...)` as well as directly into `build_stock_history_row(...)`.
  - This eliminates double evaluation in production while keeping `build_markdown(...) -> str` 100% backward-compatible for callers and tests that omit `_analytics`.
- **Same-Day Shared Cache (`/tmp/dmm_stock_cache_<YYYY-MM-DD>.json`):**
  - Shared ETF benchmark OHLCV series (`SPY`, `SMH`, `GRID`, `XLF`) and Henry Hub `NG` continuous futures quotes are cached per US-Eastern market date inside `/tmp/` so multi-ticker workflow runs (`NBIS` → `BE` → `EROC` → `RKT`) fetch each shared symbol at most **once per day**, saving Tauric API credits and avoiding Yahoo Finance rate limits.
  - **Zero-Key Cache Isolation:** `fetch_natgas_fuel_context` only reads cached `natgas_ng` when `api_key` is non-empty, guaranteeing pure `$0` runs never inherit Tauric-authenticated futures data from an earlier run on the same host.
- **Schedule & Upstream Dependency Ordering:**
  - `.github/workflows/daily-monitors-dag.yml` **MUST** run at **`20 22 * * *` (`22:20 UTC` / `06:20 HKT`)** inside `verify_gates.py`'s `[22:00, 22:45]` UTC window, executing `stocks` in **Wave 5** strictly after upstream macro CSV producers (`gpu-rent` + `fedwatch` Wave 1 → `ai-credit` Wave 2 → `positioning` Wave 3 → `cybersecurity` Wave 4).
  - `.github/workflows/stocks-daily-monitor.yml` remains `workflow_dispatch`-only (zero duplicate cron) with `inputs.ticker` preserved for live dashboard dispatch.
  - `web/server.js` `stockMonitors[].scheduleHkt` **MUST** mirror `'06:20 HKT'`.
  - Automated commits **MUST** include `[skip ci]`, stage both `data/reports/` and `data/stocks-history.csv`, and use the 5-attempt `git pull --rebase --no-tags origin main && git push` retry loop.
- **Zero-Key Graceful Degradation:** Every optional keyed feed (`FINNHUB_API_KEY`, `TAURIC_API_KEY`) checks `if not api_key:` before issuing any keyed network call and records `status="unavailable"`, `reason="not_configured (<ENV_VAR> unset)"`, `retryable=False`. For daily OHLCV and factor benchmarks, zero-key mode automatically falls back to `$0` Yahoo Chart JSON (`query1`/`query2` with browser UA), preserving true close-to-close `21D RV`, exact DMAs, and 60D OLS factor beta even with zero API keys.

---

## 3. Immutable Runtime Configuration (`StockConfig`), `watchlist.json` Auto-Loading & Safe `SEC_CIK`

### 3.1 Zero Mutable Global Coupling & Production `watchlist.json` Wiring
- `load_watchlist_entry(ticker, repo_root=None)` looks up `ticker` (case-insensitive) in `data/watchlist.json` and returns its entry dictionary (supporting optional per-ticker overrides: `theme`, `sector_type`, `macro_links`, `rate_sensitivity`, `credit_exposure`, `benchmarks`, `factor_benchmark`, `peers`, plus fallback `company_name` and `sec_cik`).
- `config_from_env(...)` calls `load_watchlist_entry(tk)` automatically and binds `watchlist_entry` onto the frozen `StockConfig` dataclass. `StockConfig.resolved_profile()` passes `self.watchlist_entry` into `resolve_ticker_profile(self.ticker, self.watchlist_entry)`.
- `build_markdown(...)` and all fetchers **MUST** accept explicit configuration via `config: StockConfig | None = None` (or keyword overrides `ticker`, `company_name`, `sec_cik`, `lookback_hours`, `finnhub_api_key`, `tauric_api_key`).
- Legacy module globals (`TICKER`, `COMPANY_NAME`, `SEC_CIK`, `LOOKBACK_HOURS`, `FINNHUB_API_KEY`, `TAURIC_API_KEY`) remain populated from `os.getenv(...)` at import time solely as defaults when `config is None`, preserving 100% backward compatibility for existing callers and tests.
- Running `monitor_stock.py` for multiple tickers in-process **MUST NOT** leak one ticker's state into another.

### 3.2 `normalize_sec_cik(raw_cik)` Contract
| Input (`raw_cik`) | Output | Behavior |
| :--- | :--- | :--- |
| `"1513845"` or `"0001513845"` | `"0001513845"` | Valid 10-digit zero-padded CIK |
| `""`, `"   "`, `None` | `""` | Unconfigured — **NEVER** emit `"0000000000"` |
| `"0"`, `"0000000000"`, `"ABC123"` | `""` | Invalid/zero CIK — **NEVER** query `CIK0000000000.json` or raise `ValueError` on `int(cik)` |

- When `sec_cik == ""`:
  - `fetch_sec_filings_edgar` and `fetch_sec_xbrl_fundamentals` immediately return without network I/O and record `reason="cik_unconfigured"`, `retryable=False`.
  - `build_markdown` renders heading `### SEC EDGAR Filings` (omitting `(CIK ...)`).
  - When `sec_cik` is a valid 10-digit non-zero string, `build_markdown` renders `### SEC EDGAR Filings (CIK <10-digit>)`.

---

## 4. 18-Feed Provenance & Error Taxonomy State Machine

### 4.1 Canonical `FEED_PROVENANCE_ORDER`
Every run **MUST** emit a `### Feed Provenance & Health` table containing deterministic rows in this exact order (omitting theme-conditional feeds like `energy_fuel` and `factor_benchmarks` only when not applicable/not invoked):

| # | Feed Key | Display Label | Mode | Notes |
| :-: | :--- | :--- | :---: | :--- |
| 1 | `finnhub_quote` | `Finnhub (Quote)` | Optional Key | `as_of` derived from Finnhub `t` Unix timestamp in US Eastern (`YYYY-MM-DD`). |
| 2 | `finviz_positioning` | `Finviz (Valuation & Positioning)` | `$0` Free | Captures HTTP/parse errors directly via `feed_states`. |
| 3 | `tauric_ohlcv` | `Tauric (Daily OHLCV 260D)` / `Daily OHLCV (Yahoo Chart $0)` | Optional Key + `$0` Fallback | Split/dividend-adjusted daily bars for true C2C RV, overnight gap share, exact DMAs & factor alpha. |
| 4 | `factor_benchmarks` | `Factor Benchmarks (OLS Beta/R²)` | Optional Key + `$0` Fallback | Daily close series for `SPY` + primary theme ETF (`SMH`, `GRID`, `XLF`, `QQQ`), cached/day in `/tmp`. |
| 5 | `optioncharts_flow` | `OptionCharts (IV & OI Flow)` | `$0` Free | `as_of` = parsed `opt_date` (`YYYY-MM-DD`); marks `degraded` if stale (`> 5d`) or illiquid (`< 1,000` contracts). |
| 6 | `tauric_options` | `Tauric (Options Breakdown & Walls)` | Optional Key | Call/Put OI walls, Max Pain, plus near-expiry `25Δ Skew`, unsigned `OI-GEX`, IV term ratio & ATM spread. |
| 7 | `sec_xbrl` | `SEC EDGAR (XBRL Financials)` | `$0` Free | Official `data.sec.gov/api/xbrl/companyfacts/CIK*.json` Cash, Debt, RPO, Prepay, OCF, CapEx, FCF; marks `degraded` on FPI `20-F` annual lag (`>180d`). |
| 8 | `sec_filings` | `SEC EDGAR / Finnhub (Filings)` | `$0` / Key | Records which source succeeded (`Finnhub` vs. `SEC EDGAR`), latest filing date, or actual error/CIK state. |
| 9 | `finnhub_sentiment` | `Finnhub (Analyst & Insider MSPR)` | Optional Key | Records analyst & insider status; marks `degraded` when MSPR is stale (`> 60d`). |
| 10 | `peer_comps` | `Finviz Batch (Peers & Benchmarks)` | `$0` Free | Reports loaded/expected peer & ETF benchmark counts (honoring `profile["peers"]` & `profile["benchmarks"]`). |
| 11 | `cross_monitor_csvs` | `Local Repo CSVs (Macro Read-Across)` | `$0` Free | Reports fresh vs. stale (`> 7d`) upstream CSVs; marks `degraded` when any configured CSV is missing/stale (both live and fallback `_build_stock_feed_states` paths). |
| 12 | `energy_fuel` | `Fuel Input (Henry Hub NG / UNG)` / `Fuel Input (UNG $0 Proxy)` | Optional Key + `$0` Fallback | Loaded for `"energy"`-linked tickers (`BE`, `EROC`); continuous Henry Hub `NG` futures + `$0` `UNG` proxy. |
| 13 | `tauric_analyst` | `Tauric (Analyst Consensus)` | Optional Key | Target dispersion, ratings split, trailing/forward EPS (also feeds subject Fwd P/E fallback when Finviz is blank). |
| 14 | `tauric_calendar` | `Tauric (Earnings Calendar)` | Optional Key | Next earnings date + consensus EPS/revenue bar. |
| 15 | `tauric_digest` | `Tauric (Security Digest)` | Optional Key | Marks `degraded` if `digest_date` is `> 14d` old. |
| 16 | `tauric_thesis` | `Tauric (Live Thesis)` | Optional Key | Marks `degraded` if `generated_at` is `> 30d` old. |
| 17 | `tauric_research` | `Tauric (Research Stance)` | Optional Key | Marks `degraded` if `prepared_for` is `> 30d` old. |
| 18 | `news_feed` | `News (Finnhub / Google RSS)` | `$0` / Key | Distinguishes `0 matching headlines` (`degraded`, `retryable=False`) from upstream HTTP/network errors (`unavailable`, `retryable=True`). |

### 4.2 Error Taxonomy & Byte Bounds
- `_classify_fetch_error(exc)` delegates to `scripts.common.transport.errors.classify_fetch_error(exc, style="standard")`, handling both live `httpx.*` and legacy `urllib.error.*` exceptions: HTTP `429` → `("rate_limited (HTTP 429)", True)`; HTTP `>= 500` → `("upstream_5xx (HTTP <code>)", True)`; HTTP `401/403` → `("auth_error (HTTP <code>)", False)`; other HTTP `4xx` → `("http_error (HTTP <code>)", False)`; `httpx.TimeoutException`/`TimeoutError`/`socket.timeout` → `("timeout", True)`; `httpx.RequestError`/`URLError` → `("network_error (...)", True)`; `JSONDecodeError`/`ET.ParseError`/`ValueError` → `("malformed_payload (...)", True)`.
- `_parse_tauric_http_error(exc)` delegates to `scripts.common.tauric.parse_tauric_http_error`, parsing Tauric's `{error: {code, retry}}` JSON envelope; `retry == "never"` (e.g., HTTP 404 `not_published` or `not_supported`) **MUST** return `retryable=False`.
- `tauric_http_get` enforces a strict `TAURIC_MAX_BYTES = 1_500_000` byte cap via streaming `httpx` (`scripts/common/transport/http.py:read_bounded`), raising `ValueError` on overflow without buffering the remaining payload.
- All fetchers **MUST** populate `feed_states` directly on exceptions; `_build_stock_feed_states` also respects `_meta["stale"]` when synthesizing fallback state for `cross_monitor_csvs`.

---

## 5. Daily Snapshot Persistence (`data/stocks-history.csv`)

### 5.1 Schema (`STOCK_HISTORY_COLUMNS`, 40 Columns)
`data/stocks-history.csv` (allowlisted via `!data/stocks-history.csv` in `.gitignore`) stores one row per `(date, ticker)` where `date` is the US-Eastern market date (`YYYY-MM-DD`). Append-only schema evolution adds `v4.0` (`27–35`), `sizing_score` (`36`), and Phase 4 (`37–40`) columns with 100% backward compatibility:

```text
date,ticker,price,change_pct,mkt_cap_bn,ev_bn,ev_sales,fwd_pe,pb,sales_qoq_pct,gross_margin_pct,short_float_pct,short_ratio,rel_vol,iv_30d_pct,iv_rank,rv_1m_pct,vrp_pct,pc_vol,pc_oi,target_mean,target_upside_pct,fwd_eps,setup_trend,sizing_directive,alert_count,beta_60d_spy,beta_60d_theme,r2_theme,idio_z_1d,skew_25d_pts,oi_gex_m,xbrl_cash_m,xbrl_rpo_m,xbrl_fcf_m,sizing_score,front_straddle_pct,front_dte,earnings_implied_pct,eps_pe_quadrant
```

- Columns 27–40:
  - `beta_60d_spy`, `beta_60d_theme`, `r2_theme`, `idio_z_1d`: trailing 60D OLS factor decomposition.
  - `skew_25d_pts`, `oi_gex_m`: Tauric near-expiry 25Δ Put–Call IV skew (vol pts) and unsigned OI-GEX (`$M/1%`).
  - `xbrl_cash_m`, `xbrl_rpo_m`, `xbrl_fcf_m`: audited SEC EDGAR XBRL Cash, RPO Backlog, and FCF in `$M` (`""` when untagged).
  - `sizing_score`: signed integer PM sizing score (`v4.3`).
  - `front_straddle_pct`, `front_dte`, `earnings_implied_pct`, `eps_pe_quadrant`: Phase 4 (`v4.4`) front ATM straddle %, calendar DTE, variance-stripped 1-day earnings-implied move %, and 63D FY-rollover-guarded EPS/PE quadrant label (`0` scorecard points).

### 5.2 Upsert & Revision-Delta Rules
- `update_stocks_history_csv(csv_path, row)` **MUST** be idempotent by `(date, ticker)`: re-running on the same US market date replaces the existing `(date, ticker)` row in place; rows are written sorted by `(date, ticker)`.
- Schema evolution: existing 26/35/36-column rows upgrade seamlessly to 40 columns with `""` defaults while preserving all historical rows.
- `load_prior_stock_snapshot(csv_path, ticker, current_date)` loads prior rows for `ticker` strictly before `current_date` (`prev`, `recent_rows` last 15 sessions, `wow`, `m1`, `m3`, and `history_stats` including `valuation_rows` for 63D EPS/PE quadrant analysis) so `build_markdown` can surface multi-horizon revisions, post-earnings asymmetry, and own-history valuation context.

---

## 6. Downstream Consumer Contract (`web/server.js`, `web/app.js` & Webhook)

### 6.1 `extractSummaryMetrics` Regex Contract ([`web/server.js`](../../../web/server.js))
Every stock report emitted by `build_markdown` **MUST** match these regular expressions verbatim (verified by `tests/web/check_summary_contract.js` and `tests/python/monitors/test_monitor_stock_institutional.py`):

| Summary Key | CI Gate Required? | Exact Regex in `web/server.js` | Canonical Producer Line in `build_markdown` |
| :--- | :---: | :--- | :--- |
| `price` | **Yes** | `/\|\s*\*\*Last Price\*\*\s*\|\s*\*\*\$([\d.,]+)\*\*(?:\s*\(\*\*([+-]?[\d.]+%)\*\*)?/` | `\| **Last Price** \| **$91.24** (**-4.13%**) \|` |
| `changePct` | No (pill) | Same capture group 2 above | `**-4.13%**` |
| `shortFloat` | **Yes** | `/\|\s*\*\*Short Interest\*\*\s*\|\s*\*\*([\d.]+%)\*\*/` | `\| **Short Interest** \| **23.60%** of float ... \|` |
| `iv30d` / `ivRank` | No | `/30d IV\s+\*\*([\d.]+%)\*\*(?:\s*\(IV Rank\s+\*\*([\d.]+)\*\*\))?/` | `30d IV **86.4%** (IV Rank **15**)` |
| `pcVol` | No | `/Put\/Call Vol\s+\*\*([\d.]+)\*\*/` | `Put/Call Vol **0.74**` |
| `sentiment` | No | `/\|\s*\*\*Headline Sentiment\*\*\s*\|\s*\*\*([^*]+)\*\*/` | `\| **Headline Sentiment** \| **Slightly Bearish** (...) \|` |
| `target` | No | `/Mean Target\s+\*\*\$([\d.,]+)\*\*/` | `Mean Target **$218.27** (**+139.2%**)` |
| `setupTrend` | No (`v3+`) | `/\*\*Setup Trend:\s*`([^`]+)`\*\*/` | `**Setup Trend: \`DOWNTREND (<50D & <200D)\`**` |
| `sizingDirective` | No (`v3+`) | `/\*\*PM Sizing Directive:\s*`([^`]+)`\*\*/` | `**PM Sizing Directive: \`NO NEW ADDS / MACRO & EVENT VETO\`**` |
| `tauricStance` | No (`v3+`) | `/\*\*Tauric Research Stance:\*\*[^`]*`([^`]+)`/` | `> **Tauric Research Stance:** ⚪ \`NEUTRAL\` ...` |

### 6.2 Structured Webhook Delivery (`format_webhook_summary`)
- `send_webhook` **MUST NOT** blindly slice `markdown[:1900]` mid-table.
- `format_webhook_summary(markdown, max_chars=1900)` extracts the header, `Setup Trend`, `PM Sizing Directive`, `Desk Alerts`, `Trade Expression`, `Audited XBRL & Cash Quality`, key price/vol/SI/earnings/target lines, and top 3 SEC/catalyst bullets, trimming cleanly on line boundaries so Discord/Slack never receive broken Markdown tables.

---

## 7. Failure Mode & Effects Analysis (FMEA)

| Failure Mode | Detection Signal | Mitigation / Graceful Fallback |
| :--- | :--- | :--- |
| Upstream macro CSV stale (`> 7d`) or missing | `cross_monitor_csvs` → `DEGRADED` (both live & fallback provenance paths) | Suppress stale macro vetoes; display stale warning rather than silently trading on old data. |
| Finviz HTTP 429 or DOM change | `finviz_positioning` / `peer_comps` → `UNAVAILABLE` (`retryable=True`) | Fall back to Finnhub quote + OHLCV DMAs/RV + SEC XBRL fundamentals + Tauric analyst/calendar; emit partial report cleanly. |
| `TAURIC_API_KEY` unset or ticker `not_published`/`not_supported` (404) | `tauric_*` → `UNAVAILABLE` (`retryable=False`) | Seamless `$0` fallback: Yahoo Chart OHLCV (`query1`/`query2` w/ browser UA) for C2C RV & 60D OLS beta, Finviz Parkinson RV if Yahoo 429s, Finviz `UNG` fuel proxy, SEC EDGAR XBRL financials, OptionCharts IV/OI, Finnhub/Finviz analyst & earnings. |
| Yahoo Chart HTTP 429 on default bot UA | `fetch_yahoo_chart_ohlcv` retries `query1` → `query2` with `YAHOO_BROWSER_UA` | If both hosts fail in zero-key mode, falls back cleanly to Finviz Parkinson RV and marks `tauric_ohlcv` `unavailable` (`retryable=True`). |
| Foreign Private Issuer `20-F` XBRL annual lag (`>180d`) | `sec_xbrl` → `DEGRADED` (`fpi_20f_annual_lag`) | Display audited FY XBRL with `⚠️ (FPI annual lag)` tag; suppress stale `EV/Ann.Sales` override and stale `<6Q` cash-runway alerts. |
| Empty or invalid `SEC_CIK` in `watchlist.json` | `normalize_sec_cik` → `""` | Skip `CIK0000000000.json` on both filings and XBRL; mark `cik_unconfigured`. |
| Both Finnhub news and Google News RSS fail | `news_feed` → `UNAVAILABLE` (`retryable=True`) | Distinguish upstream outage from genuine `0 matching headlines`. |
| Cron race on `git push` | Non-zero push exit | 5-attempt `git pull --rebase origin main && git push` loop in workflow. |

---

## 8. Mandatory Logic Audit Invariants & Test Traceability

| ID | Invariant | Enforcing Unit Test (`tests/python/monitors/test_monitor_stock_institutional.py`) |
| :--- | :--- | :--- |
| **INV-ARCH-1** | **Safe `SEC_CIK` Normalization:** `normalize_sec_cik("")`, `normalize_sec_cik("0")`, and `normalize_sec_cik("abc")` all return `""`; `fetch_sec_filings_edgar("")` and `fetch_sec_xbrl_fundamentals("")` perform zero HTTP calls and set `cik_unconfigured`. | `test_wave1_stock_config_cik_and_provenance` |
| **INV-ARCH-2** | **No Mutable Global Leakage:** Calling `build_markdown(..., config=StockConfig(ticker="RKT", ...))` renders `RKT` headers/filings/alerts identically regardless of `ms.TICKER`. | `test_wave1_stock_config_cik_and_provenance` |
| **INV-ARCH-3** | **Full Upstream Error Provenance:** HTTP 429 on Finviz, timeout on OptionCharts, upstream failure on News, and stale fallback `cross_monitor_csvs` all record exact `status`, `reason`, and `retryable` in `Feed Provenance & Health`. | `test_wave1_stock_config_cik_and_provenance`, `test_v4_watchlist_wiring_and_provenance_fixes` |
| **INV-ARCH-4** | **Idempotent `(date, ticker)` 35-Col CSV Upsert & Schema Evolution:** Re-running `update_stocks_history_csv` replaces same-day rows without duplication and upgrades legacy 26-column CSVs seamlessly to 35 columns. | `test_wave1_stocks_history_csv_upsert_and_prior_delta`, `test_v4_watchlist_wiring_and_provenance_fixes` |
| **INV-ARCH-5** | **Clean Webhook Summary:** `format_webhook_summary` stays `<= 1900` chars without splitting Markdown tables or mid-line tokens, preserving `Trade Expression` & `Audited XBRL` lines. | `test_wave1_webhook_summary_and_finnhub_quote_timestamp` |
| **INV-ARCH-6** | **DAG Ordering Gate:** `daily-monitors-dag.yml` runs at `22:20 UTC` (`06:20 HKT`) and executes `stocks` in Wave 5 strictly after all upstream macro monitors (Waves 1–4); `stocks-daily-monitor.yml` stays `workflow_dispatch`-only and `web/server.js` mirrors `scheduleHkt: '06:20 HKT'`. | `test_wave1_workflow_cron_and_gitignore_contract` + `scripts/ops/verify_gates.py` |
| **INV-ARCH-7** | **Production `watchlist.json` Profile Wiring & Single-Pass Bundle:** `config_from_env` auto-loads `data/watchlist.json` entries (honoring `peers`, `factor_benchmark`, `macro_links`, `benchmarks` overrides), and `_compute_stock_analytics_bundle` produces identical output whether passed via `_analytics` or computed inline. | `test_v4_watchlist_wiring_and_provenance_fixes` |
