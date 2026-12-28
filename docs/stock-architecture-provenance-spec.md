# Stock Monitor (`v3`) — System Architecture, Schemas, Provenance & FMEA Spec

**Document Version:** `3.0`  
**Effective Date:** `2026-12-28`  
**Status:** Normative system-level specification for [`scripts/monitor_stock.py`](../scripts/monitor_stock.py) (`StockConfig`, `normalize_sec_cik`, `main`, `build_markdown`, `make_feed_state`, `_classify_fetch_error`, `_parse_tauric_http_error`, `_build_stock_feed_states`, `tauric_http_get`, `update_stocks_history_csv`, `format_webhook_summary`, `send_webhook`) and [`.github/workflows/stocks-daily-monitor.yml`](../.github/workflows/stocks-daily-monitor.yml)  
**Verified By:** [`tests/test_monitor_stock_institutional.py`](../tests/test_monitor_stock_institutional.py), [`tests/check_summary_contract.js`](../tests/check_summary_contract.js), [`scripts/verify_gates.py`](../scripts/verify_gates.py)  
**Consumer Contract:** [`web/server.js`](../web/server.js) (`extractSummaryMetrics`, `stockMonitors[].scheduleHkt`) and [`web/app.js`](../web/app.js)

---

## 1. Single Purpose & Specification Pack Index

This spec governs **single-stock monitor system plumbing**: immutable runtime configuration (`StockConfig`), safe `SEC_CIK` handling, the complete 15-feed provenance & error-taxonomy state machine, idempotent daily history CSV persistence (`data/stocks-history.csv`), downstream `web/server.js` regex contracts, structured webhook delivery, workflow cron ordering, and Failure Mode & Effects Analysis (FMEA).

It is intentionally separate from all domain analytics specs:

| Spec File | Single Purpose (Strict Boundary) | Primary Entry Points |
| :--- | :--- | :--- |
| **`stock-architecture-provenance-spec.md`** *(this doc)* | Runtime architecture, `StockConfig`, `SEC_CIK` validation, 15-feed provenance state machine, `stocks-history.csv` schema, web contract, webhook formatting, cron ordering & FMEA | `StockConfig`, `normalize_sec_cik`, `main`, `build_markdown`, `_build_stock_feed_states`, `update_stocks_history_csv`, `format_webhook_summary` |
| [`stock-cross-monitor-spec.md`](./stock-cross-monitor-spec.md) | Row-coherent upstream macro CSV ingestion, `<= 7d` staleness TTLs, v4 `positioning-history.csv` column mapping, and config-driven ticker macro-profile routing | `_load_csv_snapshot`, `resolve_ticker_profile`, `load_cross_monitor_context` |
| [`stock-sec-filings-spec.md`](./stock-sec-filings-spec.md) | SEC filing ingestion/pacing, XML/iXBRL parsing (`Form 4`, `144`, `13D/13G`, `8-K`/`6-K`/`10-Q`), tiered dilution taxonomy, distinct-insider selling extraction, and MSPR staleness/distortion guard | `fetch_sec_filings*`, `summarize_form4_xml`, `summarize_13g_xml`, `summarize_html_filing`, `extract_insider_signals`, `fetch_finnhub_sentiment` |
| [`stock-execution-vol-options-spec.md`](./stock-execution-vol-options-spec.md) | Exact `20/50/200-DMA` triggers & cliffs, close-to-close RV + gap share (optional Tauric OHLCV) vs. Parkinson fallback, `VRP`, `1σ` weekly vs. binary earnings move, US-Eastern earnings countdown, options flow/liquidity/walls, and thin-tape guard | `us_market_date`, `compute_ohlcv_analytics`, `compute_execution_metrics`, `format_earnings_label`, `format_tauric_calendar_label`, `fetch_options_flow`, `parse_tauric_options_positioning` |
| [`stock-fundamentals-peers-spec.md`](./stock-fundamentals-peers-spec.md) | Robust Finviz snapshot parsing, Up-C/multi-class share-count consistency guard, sector-aware valuation rules, anti-429 Finviz batch peer/benchmark comps, peer medians + excess alpha, and analyst consensus reconciliation | `fetch_finviz_positioning`, `fetch_finviz_batch_peers`, `compute_fundamental_health`, `compute_relative_value`, `reconcile_analyst_consensus` |
| [`stock-news-catalyst-spec.md`](./stock-news-catalyst-spec.md) | Verified news ingestion (no blocked Yahoo RSS), entity disambiguation/anti-collision, publisher-invariant deduplication, subject-vs-peer catalyst classification, calibrated headline sentiment, and Tauric qualitative brief staleness/rendering | `fetch_news`, `fetch_finnhub_news`, `parse_rss_items`, `compute_headline_sentiment`, `parse_tauric_digest`, `parse_tauric_thesis`, `parse_tauric_research` |
| [`stock-scorecard-spec.md`](./stock-scorecard-spec.md) | Pure zero-I/O synthesis of `Setup Trend`, bounded `PM Sizing Directive`, and prioritized `Desk Alerts` | `synthesize_stock_scorecard` |
| [`stock-data-audit-and-paid-roadmap.md`](./stock-data-audit-and-paid-roadmap.md) | Source-by-source institutional audit, dynamic mode- & sector-aware `Coverage Boundary` builder, and ranked paid-data ROI roadmap | `build_coverage_boundary` |

### 1.1 Model Classification & Validation Disclosure

| Tier | Definition | Examples in `monitor_stock.py` |
| :--- | :--- | :--- |
| **Tier A — Exchange / Accounting Identities** | Exact mathematical, XML-schema, or accounting rules with zero free parameters | `EV / Sales`, `Cash/sh × Shares` vs. `Market Cap` share-count consistency check, close-to-close annualized RMS RV ($\sqrt{\frac{252}{N}\sum r_i^2}$), exact `DMA = Finviz_Price / (1 + SMA%/100)` inversion, Form 4 `<nonDerivativeTable>` post-transaction share count, US Eastern (`America/New_York`) calendar delta, `(date, ticker)` CSV upsert key. |
| **Tier B — Literature / Street-Standard Approximations** | Established institutional conventions with standard proxy assumptions | Parkinson range-to-RV fallback (`0.60 × sqrt(252)`), diffusive `1σ 1W` move (`vol / sqrt(52)`), unsigned OI-convention Call/Put walls & Max Pain, `10Y UST + 1.75%–2.15%` 30Y mortgage band. |
| **Tier C — Discretionary PM Heuristics** | Desk-calibrated risk rules and thresholds (not fitted via ML/regression) | `Rel Vol < 0.65x` thin-tape guard, `< 1,000` illiquid-options floor, `±2.0%` DMA trigger-cliff window, `SI >= 18% / 30%`, `30d IV >= 100%`, `14d` binary earnings window, `>= 2` distinct discretionary insiders or `>= $500k` cluster-selling threshold, `7d` cross-CSV / `60d` MSPR / `14d` digest staleness TTLs, PM Sizing Directive point weights. |

> **Validation Status Disclosure:** `monitor_stock.py` (`v3.0`) is deterministically verified by unit tests, `scripts/verify_gates.py`, `tests/check_summary_contract.js`, and live dual-mode (`TAURIC_API_KEY` set vs. unset) dry-runs. No multi-year historical out-of-sample backtest or statistical optimization of Tier C thresholds has been performed.

---

## 2. End-to-End Architecture & Runtime Invariants

- **Runtime:** Python 3.12 **standard library only** (`sys.stdlib_module_names`, enforced by `scripts/verify_gates.py`). Zero external `pip` dependencies.
- **Schedule & Upstream Dependency Ordering:**
  - `.github/workflows/stocks-daily-monitor.yml` **MUST** run at **`45 22 * * *` (`22:45 UTC` / `06:45 HKT`)**, strictly **after** all upstream macro CSV producers (`gpu-rent` `22:20`, `fedwatch` `22:25`, `ai-credit` `22:30`, `positioning` `22:35`, `cybersecurity` `22:40`) while remaining inside `verify_gates.py`'s `[22:00, 22:45]` UTC window.
  - `web/server.js` `stockMonitors[].scheduleHkt` **MUST** mirror `'06:45 HKT'`.
  - Automated commits **MUST** include `[skip ci]`, stage both `data/reports/` and `data/stocks-history.csv`, and use the 5-attempt `git pull --rebase origin main && git push` retry loop.
- **Zero-Key Graceful Degradation:** Every optional keyed feed (`FINNHUB_API_KEY`, `TAURIC_API_KEY`) checks `if not api_key:` before issuing any network call and records `status="unavailable"`, `reason="not_configured (<ENV_VAR> unset)"`, `retryable=False`.

---

## 3. Immutable Runtime Configuration (`StockConfig`) & Safe `SEC_CIK`

### 3.1 Zero Mutable Global Coupling
- `build_markdown(...)` and all fetchers **MUST** accept explicit configuration via `config: StockConfig | None = None` (or keyword overrides `ticker`, `company_name`, `sec_cik`, `lookback_hours`, `finnhub_api_key`, `tauric_api_key`).
- Legacy module globals (`TICKER`, `COMPANY_NAME`, `SEC_CIK`, `LOOKBACK_HOURS`, `FINNHUB_API_KEY`, `TAURIC_API_KEY`) remain populated from `os.getenv(...)` at import time solely as defaults when `config is None`, preserving 100% backward compatibility for existing callers and tests.
- Running `monitor_stock.py` for multiple tickers in-process (or running unit tests under any `MONITOR_TICKER` env var) **MUST NOT** leak one ticker's state into another.

### 3.2 `normalize_sec_cik(raw_cik)` Contract
| Input (`raw_cik`) | Output | Behavior |
| :--- | :--- | :--- |
| `"1513845"` or `"0001513845"` | `"0001513845"` | Valid 10-digit zero-padded CIK |
| `""`, `"   "`, `None` | `""` | Unconfigured — **NEVER** emit `"0000000000"` |
| `"0"`, `"0000000000"`, `"ABC123"` | `""` | Invalid/zero CIK — **NEVER** query `CIK0000000000.json` or raise `ValueError` on `int(cik)` |

- When `sec_cik == ""`:
  - `fetch_sec_filings_edgar` immediately returns `[]` without network I/O and records `reason="cik_unconfigured"`, `retryable=False` (unless Finnhub filings already succeeded).
  - `build_markdown` renders heading `### SEC EDGAR Filings` (omitting `(CIK ...)`).
  - When `sec_cik` is a valid 10-digit non-zero string, `build_markdown` renders `### SEC EDGAR Filings (CIK <10-digit>)`.

---

## 4. 15-Feed Provenance & Error Taxonomy State Machine

### 4.1 Canonical `FEED_PROVENANCE_ORDER`
Every run **MUST** emit a `### Feed Provenance & Health` table containing deterministic rows in this exact order:

| # | Feed Key | Display Label | Mode | Notes |
| :-: | :--- | :--- | :---: | :--- |
| 1 | `finnhub_quote` | `Finnhub (Quote)` | Optional Key | `as_of` derived from Finnhub `t` Unix timestamp in US Eastern (`YYYY-MM-DD`); never hardcoded `"live"` when `t` is available. |
| 2 | `finviz_positioning` | `Finviz (Valuation & Positioning)` | `$0` Free | Captures HTTP/parse errors directly via `feed_states`. |
| 3 | `tauric_ohlcv` | `Tauric (Daily OHLCV 260D)` | Optional Key | Split/dividend-adjusted daily bars for true C2C RV, overnight gap share, exact DMAs & alpha. |
| 4 | `optioncharts_flow` | `OptionCharts (IV & OI Flow)` | `$0` Free | `as_of` = parsed `opt_date` (`YYYY-MM-DD`); marks `degraded` if stale (`> 5` calendar days) or illiquid (`< 1,000` contracts). |
| 5 | `tauric_options` | `Tauric (Options Breakdown & Walls)` | Optional Key | Call/Put OI walls, Max Pain, nearest-expiry share & IV cross-check. |
| 6 | `sec_filings` | `SEC EDGAR / Finnhub (Filings)` | `$0` / Key | Records which source succeeded (`Finnhub` vs. `SEC EDGAR`), latest filing date, or actual error/CIK state. |
| 7 | `finnhub_sentiment` | `Finnhub (Analyst & Insider MSPR)` | Optional Key | Records analyst & insider status; marks `degraded` when MSPR is stale (`> 60d`). |
| 8 | `peer_comps` | `Finviz Batch (Peers & Benchmarks)` | `$0` Free | Reports loaded/expected peer & ETF benchmark counts (`e.g. 3/3 peers · 2/2 benchmarks`). |
| 9 | `cross_monitor_csvs` | `Local Repo CSVs (Macro Read-Across)` | `$0` Free | Reports fresh vs. stale (`> 7d`) upstream CSVs; marks `degraded` if any configured upstream CSV is missing or stale. |
| 10 | `tauric_analyst` | `Tauric (Analyst Consensus)` | Optional Key | Target dispersion, ratings split, trailing/forward EPS. |
| 11 | `tauric_calendar` | `Tauric (Earnings Calendar)` | Optional Key | Next earnings date + consensus EPS/revenue bar. |
| 12 | `tauric_digest` | `Tauric (Security Digest)` | Optional Key | Marks `degraded` if `digest_date` is `> 14d` old. |
| 13 | `tauric_thesis` | `Tauric (Live Thesis)` | Optional Key | Marks `degraded` if `generated_at` is `> 30d` old. |
| 14 | `tauric_research` | `Tauric (Research Stance)` | Optional Key | Marks `degraded` if `prepared_for` is `> 30d` old. |
| 15 | `news_feed` | `News (Finnhub / Google RSS)` | `$0` / Key | Distinguishes `0 matching headlines` (`degraded`, `retryable=False`) from upstream HTTP/network errors (`unavailable`, `retryable=True`). |

### 4.2 Error Taxonomy & Byte Bounds
- `_classify_fetch_error(exc)` maps: HTTP `429` → `("rate_limited (HTTP 429)", True)`; HTTP `>= 500` → `("upstream_5xx (HTTP <code>)", True)`; HTTP `401/403` → `("auth_error (HTTP <code>)", False)`; other HTTP `4xx` → `("http_error (HTTP <code>)", False)`; `TimeoutError`/`socket.timeout` → `("timeout", True)`; `URLError` → `("network_error (...)", True)`; `JSONDecodeError`/`ET.ParseError`/`ValueError` → `("malformed_payload (...)", True)`.
- `_parse_tauric_http_error(exc)` parses Tauric's `{error: {code, retry}}` JSON envelope; `retry == "never"` (e.g., HTTP 404 `not_published`) **MUST** return `retryable=False`.
- `tauric_http_get` enforces a strict `TAURIC_MAX_BYTES = 1_500_000` byte cap (reading `TAURIC_MAX_BYTES + 1` bytes and raising `ValueError` on overflow).
- All non-Tauric fetchers **MUST** populate `feed_states` directly on exceptions so `_build_stock_feed_states` merges real upstream failures rather than guessing generic strings.

---

## 5. Daily Snapshot Persistence (`data/stocks-history.csv`)

### 5.1 Schema (`STOCK_HISTORY_COLUMNS`, 26 Columns)
`data/stocks-history.csv` (allowlisted via `!data/stocks-history.csv` in `.gitignore`) stores one row per `(date, ticker)` where `date` is the US-Eastern market date (`YYYY-MM-DD`):

```text
date,ticker,price,change_pct,mkt_cap_bn,ev_bn,ev_sales,fwd_pe,pb,sales_qoq_pct,gross_margin_pct,short_float_pct,short_ratio,rel_vol,iv_30d_pct,iv_rank,rv_1m_pct,vrp_pct,pc_vol,pc_oi,target_mean,target_upside_pct,fwd_eps,setup_trend,sizing_directive,alert_count
```

### 5.2 Upsert & Revision-Delta Rules
- `update_stocks_history_csv(csv_path, row)` **MUST** be idempotent by `(date, ticker)`: re-running on the same US market date replaces the existing `(date, ticker)` row in place; rows are written sorted by `(date, ticker)`.
- Schema evolution: if an existing CSV has fewer columns, missing columns default to `""` while preserving all historical rows.
- `load_prior_stock_snapshot(csv_path, ticker, current_date)` loads the latest row for `ticker` strictly before `current_date` (and the closest row `>= 5` days prior for WoW revision tracking) so `build_markdown` can surface Target Price, Forward EPS, IV, and Short Interest changes over time.

---

## 6. Downstream Consumer Contract (`web/server.js`, `web/app.js` & Webhook)

### 6.1 `extractSummaryMetrics` Regex Contract ([`web/server.js`](../web/server.js))
Every stock report emitted by `build_markdown` **MUST** match these regular expressions verbatim (verified by `tests/check_summary_contract.js` and `tests/test_monitor_stock_institutional.py`):

| Summary Key | CI Gate Required? | Exact Regex in `web/server.js` | Canonical Producer Line in `build_markdown` |
| :--- | :---: | :--- | :--- |
| `price` | **Yes** | `/\|\s*\*\*Last Price\*\*\s*\|\s*\*\*\$([\d.,]+)\*\*(?:\s*\(\*\*([+-]?[\d.]+%)\*\*)?/` | `\| **Last Price** \| **$95.17** (**-0.15%** / -$0.14) ... \|` |
| `changePct` | No (pill) | Same capture group 2 above | `**-0.15%**` |
| `shortFloat` | **Yes** | `/\|\s*\*\*Short Interest\*\*\s*\|\s*\*\*([\d.]+%)\*\*/` | `\| **Short Interest** \| **23.60%** of float ... \|` |
| `iv30d` / `ivRank` | No | `/30d IV\s+\*\*([\d.]+%)\*\*(?:\s*\(IV Rank\s+\*\*([\d.]+)\*\*\))?/` | `30d IV **85.1%** (IV Rank **14**)` |
| `pcVol` | No | `/Put\/Call Vol\s+\*\*([\d.]+)\*\*/` | `Put/Call Vol **0.71**` |
| `sentiment` | No | `/\|\s*\*\*Headline Sentiment\*\*\s*\|\s*\*\*([^*]+)\*\*/` | `\| **Headline Sentiment** \| **Bearish** (...) \|` |
| `target` | No | `/Mean Target\s+\*\*\$([\d.,]+)\*\*/` | `Mean Target **$204.96** (**+115.4%**)` |
| `setupTrend` | No (`v3`) | `/\*\*Setup Trend:\s*`([^`]+)`\*\*/` | `**Setup Trend: \`DOWNTREND (<50D & <200D)\`**` |
| `sizingDirective` | No (`v3`) | `/\*\*PM Sizing Directive:\s*`([^`]+)`\*\*/` | `**PM Sizing Directive: \`HALF WEIGHT / TACTICAL ONLY\`**` |
| `tauricStance` | No (`v3`) | `/\*\*Tauric Research Stance:\*\*[^`]*`([^`]+)`/` | `> **Tauric Research Stance:** ⚪ \`NEUTRAL\` ...` |

### 6.2 Structured Webhook Delivery (`format_webhook_summary`)
- `send_webhook` **MUST NOT** blindly slice `markdown[:1900]` mid-table.
- `format_webhook_summary(markdown, max_chars=1900)` extracts the header, `Setup Trend`, `PM Sizing Directive`, `Desk Alerts`, key price/vol/SI/earnings/target lines, and top 3 SEC/catalyst bullets, trimming cleanly on line boundaries so Discord/Slack never receive broken Markdown tables.

---

## 7. Failure Mode & Effects Analysis (FMEA)

| Failure Mode | Detection Signal | Mitigation / Graceful Fallback |
| :--- | :--- | :--- |
| Upstream macro CSV stale (`> 7d`) or missing | `cross_monitor_csvs` → `DEGRADED` | Suppress stale macro vetoes; display stale warning rather than silently trading on old data. |
| Finviz HTTP 429 or DOM change | `finviz_positioning` / `peer_comps` → `UNAVAILABLE` (`retryable=True`) | Fall back to Finnhub quote + Tauric OHLCV DMAs/RV + Tauric analyst/calendar; emit partial report cleanly. |
| `TAURIC_API_KEY` unset or ticker `not_published` (404) | `tauric_*` → `UNAVAILABLE` (`retryable=False`) | Seamless `$0` fallback to Finviz Parkinson RV, OptionCharts IV/OI, Finnhub/Finviz analyst & earnings. |
| Empty or invalid `SEC_CIK` in `watchlist.json` | `normalize_sec_cik` → `""` | Skip `data.sec.gov/submissions/CIK0000000000.json`; use Finnhub filings if available or mark `cik_unconfigured`. |
| Both Finnhub news and Google News RSS fail | `news_feed` → `UNAVAILABLE` (`retryable=True`) | Distinguish upstream outage from genuine `0 matching headlines`. |
| Cron race on `git push` | Non-zero push exit | 5-attempt `git pull --rebase origin main && git push` loop in workflow. |

---

## 8. Mandatory Logic Audit Invariants & Test Traceability

| ID | Invariant | Enforcing Unit Test (`tests/test_monitor_stock_institutional.py`) |
| :--- | :--- | :--- |
| **INV-ARCH-1** | **Safe `SEC_CIK` Normalization:** `normalize_sec_cik("")`, `normalize_sec_cik("0")`, and `normalize_sec_cik("abc")` all return `""`; `fetch_sec_filings_edgar("")` performs zero HTTP calls and sets `cik_unconfigured`. | `test_wave1_stock_config_cik_and_provenance` |
| **INV-ARCH-2** | **No Mutable Global Leakage:** Calling `build_markdown(..., config=StockConfig(ticker="RKT", ...))` renders `RKT` headers/filings/alerts identically regardless of `ms.TICKER`. | `test_wave1_stock_config_cik_and_provenance` |
| **INV-ARCH-3** | **Full Upstream Error Provenance:** HTTP 429 on Finviz, timeout on OptionCharts, and upstream failure on News all record exact `reason` and `retryable=True` in `Feed Provenance & Health`. | `test_wave1_stock_config_cik_and_provenance` |
| **INV-ARCH-4** | **Idempotent `(date, ticker)` CSV Upsert:** Re-running `update_stocks_history_csv` for the same `(date, ticker)` replaces the row without duplicating it and preserves other tickers/dates sorted chronologically. | `test_wave1_stocks_history_csv_upsert_and_prior_delta` |
| **INV-ARCH-5** | **Clean Webhook Summary:** `format_webhook_summary` stays `<= 1900` chars without splitting Markdown tables or mid-line tokens. | `test_wave1_webhook_summary_and_finnhub_quote_timestamp` |
| **INV-ARCH-6** | **Cron Ordering Gate:** `stocks-daily-monitor.yml` runs at `22:45 UTC`, strictly after all upstream macro monitors (`22:20`–`22:35 UTC`), and mirrors `web/server.js` `scheduleHkt: '06:45 HKT'`. | `test_wave1_workflow_cron_and_gitignore_contract` + `scripts/verify_gates.py` |
