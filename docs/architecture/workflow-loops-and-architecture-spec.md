# Workflow Loops, Shared Architecture & Dependency Governance

Normative for the daily DAG, `scripts/common/` pipeline, and CI gates. Companion: [`clean-architecture-and-code-standards.md`](./clean-architecture-and-code-standards.md) (`L0–L3`, `ADR-03`, `INV-CA-1..10`). Entry points: [`daily-monitors-dag.yml`](../../.github/workflows/daily-monitors-dag.yml), [`ci.yml`](../../.github/workflows/ci.yml), [`.github/actions/`](../../.github/actions), [`scripts/ops/`](../../scripts/ops), [`scripts/common/`](../../scripts/common/__init__.py), [`pyproject.toml`](../../pyproject.toml), [`uv.lock`](../../uv.lock). Tests: [`test_common.py`](../../tests/python/test_common.py), [`test_verify_gates.py`](../../tests/python/test_verify_gates.py), [`test_sync_firestore.py`](../../tests/python/test_sync_firestore.py), [`test_layer0_parity.py`](../../tests/python/test_layer0_parity.py), [`check_summary_contract.js`](../../tests/web/check_summary_contract.js).

**Scope:** Governs three nested deterministic loops keeping scheduled monitors reliable, shared plumbing DRY/bounded, and dependencies locked without affecting zero-dep `web/` (Node 22) or stdlib-only [`verify_gates.py`](../../scripts/ops/verify_gates.py).

## 1. System Overview & Loop Topology

| Loop | Trigger | Context | Contract |
| :--- | :--- | :--- | :--- |
| **A — Daily DAG** | `22:20 UTC` (`06:20 HKT`) via [`daily-monitors-dag.yml`](../../.github/workflows/daily-monitors-dag.yml) or `workflow_dispatch` | `ubuntu-latest` (`uv sync --frozen --no-dev`) | Pull prior CSVs from Firestore, run 5 waves with 1 `gh issue list`, post short Issue comments, push CSVs/SVGs/reports (`if: always()`), fail on monitor error. |
| **B — Runtime Pipeline** | Per fetch/parse/render in Loop A or dry-runs | [`scripts/common/`](../../scripts/common/__init__.py), [`scripts/templates/`](../../scripts/templates) | Pooled `httpx` + `tenacity` retries, bounded `collect_feeds_parallel`, `401`/`403` short-circuit, streaming byte caps, Pydantic v2, BeautifulSoup4, Jinja2. |
| **C — CI Quality Gates** | Pre-push, PRs, `main` pushes (excl. `data/**`, `playbooks/**`, `docs/**`) | Local + [`ci.yml`](../../.github/workflows/ci.yml) (`uv sync --frozen`, stock `python3`, Node 22) | Lockfile parity, compile/lint/mypy/pytest, 10 stdlib-only gates, web summary & reconciliation checks. |

```mermaid
flowchart TB
    subgraph LoopA["Loop A — 5-Wave Daily DAG (22:20 UTC / 06:20 HKT)"]
        direction LR
        A1["Cron / Dispatch"] --> A2["setup-monitor-env\n(uv sync --frozen --no-dev)"]
        A2 --> A3["sync-monitor-firestore pull\n(prior CSVs)"]
        A3 --> A4["run_daily_dag.py\n(W1..W5)"]
        A4 --> A5["sync-monitor-firestore push\n(if: always())"]
        A5 --> A6["Fail if any\nmonitor errored"]
    end

    subgraph LoopB["Loop B — Runtime Pipeline (scripts/common/)"]
        direction LR
        B1["httpx.Client\n(pooled)"] --> B2{"tenacity Retry\n408/429/5xx/timeout?"}
        B2 -- "Yes (<=3 tries)" --> B1
        B2 -- "200 (<= max_bytes)" --> B3["bs4 + Pydantic v2"]
        B2 -- "4xx / Exhausted" --> B4["classify_fetch_error\nFeedState"]
        B3 --> B5["Jinja2 / CSV / SVG"]
        B4 --> B5
    end

    subgraph LoopC["Loop C — CI Quality Gates (ci.yml)"]
        direction LR
        C1["PR / Push"] --> C2["uv sync --frozen"]
        C2 --> C3["py_compile -> ruff\n-> mypy -> pytest"]
        C3 --> C4["verify_gates.py\n(10 stdlib gates)"]
        C4 --> C5["node --check + web tests"]
    end

    A4 -. invokes .-> LoopB
    LoopC -. governs .-> LoopA
```

## 2. Loop A — Daily Scheduled Monitor Execution Loop

### 2.1 Unified 5-Wave DAG (`20 22 * * *` / `06:20 HKT`)

**Single Source of Truth:** Executable wave order lives once in `DAG_WAVES` ([`run_daily_dag.py`](../../scripts/ops/run_daily_dag.py)) and is documented solely in this table (parity enforced by [`verify_gates.py`](../../scripts/ops/verify_gates.py) `architecture-and-docs`). One scheduled runner eliminates free-tier cron jitter, cuts setup from 6× to 1×, and shares one open-issues lookup; the 6 individual `*-daily-monitor.yml` files stay **`workflow_dispatch`-only** (preserving `web/server.js` dispatch).

| Wave | Monitor | Manual Workflow | Upstream CSV Inputs | Synced Artifacts |
| :---: | :--- | :--- | :--- | :--- |
| **W1** *(parallel)* | `gpu-rent` | [`gpu-rent-daily-monitor.yml`](../../.github/workflows/gpu-rent-daily-monitor.yml) | *(none)* | `gpu-rent-history.csv`, `gpu-market-index.csv`, `gpu-rent-trend.svg`, `gpu-rent-otpi-trend.svg`, `reports/gpu-rent.md` |
| **W1** *(parallel)* | `fedwatch` | [`fedwatch-daily-monitor.yml`](../../.github/workflows/fedwatch-daily-monitor.yml) | `ai-credit-history.csv` *(prior-day, ≤7d)* | `fedwatch-history.csv`, `fedwatch-trend.svg`, `reports/fedwatch.md` |
| **W2** | `ai-credit` | [`ai-credit-daily-monitor.yml`](../../.github/workflows/ai-credit-daily-monitor.yml) | `fedwatch-history.csv`, `gpu-rent-history.csv`, `gpu-market-index.csv` *(fallback)* | `ai-credit-history.csv`, `ai-credit-trend.svg`, `reports/ai-credit.md` |
| **W3** | `positioning` | [`positioning-daily-monitor.yml`](../../.github/workflows/positioning-daily-monitor.yml) | `fedwatch-history.csv`, `ai-credit-history.csv` | `positioning-history.csv`, `positioning-trend.svg`, `reports/positioning.md` |
| **W4** | `cybersecurity` | [`cybersecurity-daily-monitor.yml`](../../.github/workflows/cybersecurity-daily-monitor.yml) | `fedwatch-history.csv`, `positioning-history.csv` | `cybersecurity-{history,comps-history,ransomware-monthly}.csv`, `cybersecurity-trend.svg`, `reports/cybersecurity.md` |
| **W5** | `stocks` | [`stocks-daily-monitor.yml`](../../.github/workflows/stocks-daily-monitor.yml) | `gpu-rent-history.csv`, `gpu-market-index.csv`, `fedwatch-history.csv`, `ai-credit-history.csv`, `positioning-history.csv` | `stocks-history.csv`, `reports/<ticker>.md` |

### 2.2 Execution Stages

[`daily-monitors-dag.yml`](../../.github/workflows/daily-monitors-dag.yml) uses `concurrency: { group: daily-monitors-dag, cancel-in-progress: false }`, `timeout-minutes: 20` (manual workflows: per-workflow group, `10`/`15` min):

1. **Setup ([`setup-monitor-env`](../../.github/actions/setup-monitor-env/action.yml)):** `astral-sh/setup-uv@v5` (cached Python 3.12) + `uv sync --frozen --no-dev` (5 locked runtime deps only; fails on lockfile drift).
2. **Pull Prior CSVs ([`sync-monitor-firestore`](../../.github/actions/sync-monitor-firestore/action.yml), `pull`):** Stdlib-only [`sync_firestore.py`](../../scripts/ops/sync_firestore.py) fetches regex-validated `data/*.csv` from `GET /internal/sync/export` (bearer `MONITOR_INGEST_TOKEN`).
3. **Orchestrate Waves ([`run_daily_dag.py`](../../scripts/ops/run_daily_dag.py)):**
   - Loads open GitHub Issues once ([`github_issues.py`](../../scripts/ops/github_issues.py): `load_open_issues_map`, `GitHubIssueTracker`, `make_cached_issue_resolver`).
   - Executes W1 concurrently (`run_parallel`, `max_workers=2`) via polymorphic `MonitorStage` (`MacroMonitorStage`, `StocksWatchlistStage`), then W2–W5 serially.
   - Macro monitors run via `sys.executable`, write `data/reports/<id>.md` + `index.json` via [`publish_report.py`](../../scripts/ops/publish_report.py) (under `publish_lock`), append `$GITHUB_STEP_SUMMARY`, and post short dashboard-linked comments (`format_short_issue_comment`).
   - `stocks` delegates to [`run_stocks_watchlist.py`](../../scripts/ops/run_stocks_watchlist.py): validates `data/watchlist.json` (`WatchlistItem`), runs `monitor_stock.run_stock_monitor` **in-process** via lazy `importlib` behind `StockMonitorRunner` (reusing pooled `httpx.Client`), publishes in-process, and posts per-ticker short Issue comments.
   - Fault-isolated per monitor/ticker: failures emit `::error::`, downstream waves fall back to stale-guarded prior CSVs, and `main()` exits `1`.
   - Manual `*-daily-monitor.yml` runs reuse [`publish-monitor-issue`](../../.github/actions/publish-monitor-issue/action.yml) (`gh issue list --limit 100`, `jq --arg`, `sync_firestore.py short-comment`, `publish_report.py`).
4. **Push Artifacts & Fail Gate ([`sync-monitor-firestore`](../../.github/actions/sync-monitor-firestore/action.yml), `push`, `if: always()`):** Uploads CSVs, SVGs, reports, and merged `index.json` to `POST /internal/sync/ingest` (one request per artifact, `60s` timeout) before exiting `1` if `steps.dag.outcome == 'failure'`. Generated artifacts are excluded from Git (`.gitignore` tracks only `!data/watchlist.json` and `!playbooks/sheets-comps-template.csv`). Legacy [`commit-monitor-data`](../../.github/actions/commit-monitor-data/action.yml) (`[skip ci]` + 5× rebase/push retry, `3+6+9+12 = 30s`) remains supported by `verify_gates.py`.

### 2.3 Loop A Invariants

- **`INV-WF-1`** One daily cron (`22:00–22:45 UTC`) in `daily-monitors-dag.yml`, mirrored in `web/server.js` `scheduleHkt`; `*-daily-monitor.yml` have zero crons and expose `workflow_dispatch:`; dispatch inputs flow via `env:` (`INPUT_MONITOR`, `INPUT_TICKER`), never `${{ }}` in `run:`; `ai-credit` → next-day `fedwatch` feedback is capped at `max_age_days=7`.
- **`INV-WF-2`** No `pip install`; workflows run `uv sync --frozen --no-dev` and `uv run --no-sync python`.
- **`INV-WF-3`** Generated outputs sync to Firestore; `ci.yml` ignores `data/**`, `playbooks/**`, `docs/**` on `main` pushes; any legacy Git-commit workflow carries `[skip ci]`.
- **`INV-WF-4`** Workflows persist via `sync-monitor-firestore` (`if: always()`) or legacy `commit-monitor-data` / `for attempt in` rebase-retry with `git rebase --abort`.
- **`INV-WF-5`** Any `data/*.csv` staged by a Git-commit workflow has `!data/<name>.csv` in `.gitignore`.
- **`INV-WF-6`** Workflows list explicit `data/*-trend.svg` (and any Git-committed `data/*.csv`) paths in YAML for static gate inspection.

## 3. Loop B — Runtime Data Pipeline & HTTP Retry (`scripts/common/`)

### 3.1 Shared Module & Subpackage Inventory *(Single Source of Truth)*

Parity with `scripts/common/**/*.py` is enforced by [`verify_gates.py`](../../scripts/ops/verify_gates.py) (`architecture-and-docs`).

**Layer 0 (`scripts/common/core_analysis/` — pure, provider-neutral; stdlib only except `models.py`):**

| Module | Key Exports / Responsibility |
| :--- | :--- |
| [`models.py`](../../scripts/common/core_analysis/models.py) | `FeedState`, `WatchlistItem`, `ReportIndexEntry` *(dep: `pydantic`)* |
| [`thresholds.py`](../../scripts/common/core_analysis/thresholds.py) | Shared cross-monitor TTL (`CROSS_CONTEXT_MAX_AGE_DAYS`) & rates/credit stress cutoffs (`REAL_10Y`, `US10Y`, `ORCL`/`CRWV` CDS, `HYPERSCALER_BOND`, `CCC` OAS) |
| [`time_utils.py`](../../scripts/common/core_analysis/time_utils.py) | `HKT` (`UTC+8`), DST-aware `us_market_date` (`America/New_York`/`UTC-5`), `format_hkt_timestamp`, `iso_date_age_days` |
| [`parsing.py`](../../scripts/common/core_analysis/parsing.py) | `clean_text`, finite-guarded `parse_float`, `safe_median`, `fmt_num` |
| [`timeseries.py`](../../scripts/common/core_analysis/timeseries.py) | `compute_percentile`, `rms_annualized_vol`, `calendar_delta`, `history_has_recent_values` |
| [`move.py`](../../scripts/common/core_analysis/move.py) | `MOVE_SERIES_ID`, `MoveObservation`, `MoveRegime` (`85/100/120`), `classify_move_regime`, `MoveSummary`, `summarize_move` |
| [`credit_oas.py`](../../scripts/common/core_analysis/credit_oas.py) | `CREDIT_OAS_SERIES_PREFIX`, `CreditLadder`, `compute_ladder_spreads`, `CreditRegime`, `classify_credit_regime` |
| [`ohlcv.py`](../../scripts/common/core_analysis/ohlcv.py) | `OhlcvBar`, `compute_ohlcv_core(bars, *, rv_decimals=...)` |
| [`cds.py`](../../scripts/common/core_analysis/cds.py) | `CdsObservation` |
| [`event_odds.py`](../../scripts/common/core_analysis/event_odds.py) | `BinaryEventQuote`, `ThresholdQuote`, `SurvivalCurveSummary`, PAVA `enforce_monotone_survival`, `summarize_survival_curve`, `is_liquid_event_quote`, `format_book_liquidity_tag` |
| [`hysteresis.py`](../../scripts/common/core_analysis/hysteresis.py) | `HysteresisPolicy`, `evaluate_hysteresis`, `replay_hysteresis_note` |
| [`macro_plumbing.py`](../../scripts/common/core_analysis/macro_plumbing.py) | `is_calendar_turn_date`, `evaluate_repo_funding_stress`, `evaluate_long_end_and_fci_impulse`, `evaluate_software_private_credit_spillover` |
| [`market_internals.py`](../../scripts/common/core_analysis/market_internals.py) | `compute_relative_rotation`, `compute_rotational_breadth`, `compute_kaufman_efficiency_and_calm`, `compute_factor_shock_containment` |
| [`positioning_diagnostics.py`](../../scripts/common/core_analysis/positioning_diagnostics.py) | `decompose_scorecard_pillars`, `build_healing_checklist` |
| [`valuation_earnings.py`](../../scripts/common/core_analysis/valuation_earnings.py) | `strip_baseline_straddle_variance`, `compute_post_earnings_asymmetry`, `detect_fy_rollover_step`, `classify_eps_pe_quadrant` |
| [`vol_signals.py`](../../scripts/common/core_analysis/vol_signals.py) | `DeskAlert`, `detect_post_crush_vrp_healing`, `compute_spot_vol_euphoria`, `compute_vol_divergence_regime`, `resolve_desk_banner_precedence` |

**Layer 1 (`scripts/common/{transport,tauric,adapters,io}/` — Tauric limits/endpoints in [`tauric-api-usage-spec.md`](./tauric-api-usage-spec.md)):**

| Module | Key Exports / Responsibility | Dep(s) |
| :--- | :--- | :--- |
| [`transport/errors.py`](../../scripts/common/transport/errors.py) | `ErrorStyle`, `classify_fetch_error`, `is_http_auth_or_blocked` (`httpx` + `urllib`) | `httpx` |
| [`transport/http.py`](../../scripts/common/transport/http.py) | Pooled `httpx.Client`, `tenacity` retry, `read_bounded`, `http_request`, `http_get_bytes`/`text`, `send_webhook` | `httpx`, `tenacity` |
| [`transport/concurrency.py`](../../scripts/common/transport/concurrency.py) | `run_parallel`, `collect_feeds_parallel` (isolated per-worker `feed_states`) | *(stdlib)* |
| [`transport/feed_state.py`](../../scripts/common/transport/feed_state.py) | `make_feed_state`, `format_feed_status_badge`, `format_feed_provenance_rows`, `render_feed_provenance_markdown` | `pydantic`, `jinja2` |
| [`tauric/schemas.py`](../../scripts/common/tauric/schemas.py) | `TauricErrorDetail`, `TauricErrorEnvelope` | `pydantic` |
| [`tauric/ports.py`](../../scripts/common/tauric/ports.py) | `@runtime_checkable` `TauricRateLimiter`, `TauricResponseCache` | *(stdlib)* |
| [`tauric/rate_limit.py`](../../scripts/common/tauric/rate_limit.py) | Thread + `flock` limiter (`FileBackedTauricRateLimiter`) & run stats | *(stdlib)* |
| [`tauric/cache.py`](../../scripts/common/tauric/cache.py) | Canonical keys, `extract_tauric_error_envelope`, atomic `FileTauricCache` (positive + terminal-404) | `pydantic` |
| [`tauric/client.py`](../../scripts/common/tauric/client.py) | `TAURIC_MAX_BYTES`, `TauricRequestConfig`, `TauricClient`, `tauric_http_get`/`post`, `parse_tauric_http_error` | `httpx`, `pydantic` |
| [`tauric/feeds.py`](../../scripts/common/tauric/feeds.py) | `parse_tauric_move_bars`, `fetch_tauric_move_series`, `parse_tauric_credit_ladder`, `fetch_tauric_credit_ladder`, `fetch_tauric_ohlcv_{series,tape}`, `fetch_tauric_options_bundle`, `fetch_tauric_security_enrichment` | `httpx`, `pydantic` |
| [`adapters/gloom.py`](../../scripts/common/adapters/gloom.py) | `GloomCdsSnapshot` → `CdsObservation` | `pydantic` |
| [`adapters/kalshi.py`](../../scripts/common/adapters/kalshi.py) | `fetch_kalshi_open_markets`, `parse_recession_odds`, `parse_macro_distribution`, `fetch_kalshi_macro_expectations` (`KXRECSSNBER`, `KXCPIYOY`, `KXCPI`, `KXPAYROLLS`, `KXU3`) | *(stdlib)* |
| [`adapters/ohlcv.py`](../../scripts/common/adapters/ohlcv.py) | `coerce_ohlcv_bars(raw)` → sorted, deduped `list[OhlcvBar]` | *(stdlib)* |
| [`adapters/html_parsers.py`](../../scripts/common/adapters/html_parsers.py) | `extract_html_tables`, `extract_visible_text`, `parse_finviz_screener_html`, `extract_finviz_snapshot_cells`, `extract_jsonld_scripts` | `beautifulsoup4` |
| [`adapters/finviz.py`](../../scripts/common/adapters/finviz.py) | `build_finviz_screener_url`, `fetch_finviz_screener_views` (injectable seams, `401`/`403` short-circuit) | `beautifulsoup4`, `httpx` |
| [`adapters/rss.py`](../../scripts/common/adapters/rss.py) | `RssEntry`, `build_google_news_rss_url`, `parse_rss_feed` | *(stdlib)* |
| [`io/monitor_io.py`](../../scripts/common/io/monitor_io.py) | `emit_report_output`, `dispatch_webhook_safe` | `httpx` |
| [`io/templates.py`](../../scripts/common/io/templates.py) | Cached `jinja2.Environment` (`scripts/templates/`), `render_template` | `jinja2` |
| [`io/csv_history.py`](../../scripts/common/io/csv_history.py) | `write_csv_rows`, `upsert_csv_rows`, `load_csv_by_date`, `load_dated_csv_rows`, `find_prior_csv_value`, `load_latest_csv_snapshot` | *(stdlib)* |
| [`io/svg.py`](../../scripts/common/io/svg.py) | `svg_escape`, `render_svg_document` (`svg_document.svg.j2`) | `jinja2` |

**Monitor seams & L2/L3 layout:** Each `monitor_*.py` keeps `_REPO_ROOT` `sys.path` bootstrap. Five monitors (`ai_credit`, `cybersecurity`, `fedwatch`, `positioning`, `stock`) expose module-level `http_get` + `tauric_http_get` for hermetic `mock.patch` tests; `gpu_rent` defines neither (uses `transport.http.http_request` / `gpu_rent.ornn`).
- **L2 (`scripts/monitors/`):** `ai_credit/render`, `cybersecurity/{render,threats}`, `fedwatch/{fomc,rates,render}`, `gpu_rent/{charts,ornn,report_context}`, `positioning/render`, `stock/{news,render,sec,tauric}`.
- **L3 (`scripts/ops/`, 8 modules):** [`protocols.py`](../../scripts/ops/protocols.py), [`run_daily_dag.py`](../../scripts/ops/run_daily_dag.py), [`run_stocks_watchlist.py`](../../scripts/ops/run_stocks_watchlist.py), [`github_issues.py`](../../scripts/ops/github_issues.py), [`publish_report.py`](../../scripts/ops/publish_report.py), stdlib-only [`sync_firestore.py`](../../scripts/ops/sync_firestore.py), [`verify_gates.py`](../../scripts/ops/verify_gates.py), [`eval_positioning_signals.py`](../../scripts/ops/eval_positioning_signals.py).

### 3.2 HTTP, Retry, Concurrency & Caching

- **Client:** Lazy singleton `httpx.Client(follow_redirects=True, http2=False, limits=httpx.Limits(max_connections=24, max_keepalive_connections=12))` behind `_CLIENT_LOCK`, closed on `atexit`, overridable via `client=`.
- **Concurrency:** Independent hosts run via `collect_feeds_parallel` / `run_parallel` (deterministic key order; isolated per-worker `feed_states`). Rate-sensitive hosts stay serial (`Finviz`, `SEC EDGAR` 10 req/s, `Gloom Data` `pace_sec=0.25`).
- **Short-circuit & cache:** `is_http_auth_or_blocked` stops Finviz loops on `401`/`403`. `monitor_stock.py` caches peer/ETF snapshots atomically in `/tmp/dmm_stock_cache_<date>.json` (`_DAILY_CACHE_LOCK` + `os.replace`).
- **Retry:** `_is_retryable_httpx_exc` retries `TimeoutException`, `TransportError`, and HTTP `{408, 429, 500, 502, 503, 504}` up to **3 attempts** with `wait_exponential_jitter(initial=0.5, max=4.0)` (`wait_none()` if `wait_max <= 0`). `400`/`401`/`403`/`404`, other 4xx, `max_bytes` `ValueError`, and parse errors fail on attempt 1.
- **Byte caps:** `read_bounded` streams `iter_bytes()`, raising `ValueError` once `total > max_bytes` (`TAURIC_MAX_BYTES` per [`tauric-api-usage-spec.md`](./tauric-api-usage-spec.md) §1; SEC EDGAR debt JSON `4_000_000`).
- **FINRA TRACE:** `fetch_finra_bond_spreads` scopes a `with httpx.Client(..., timeout=30.0)` so the seed `GET` captures `XSRF-TOKEN` despite HTTP `400`, then sends `trace_post` calls with `X-XSRF-TOKEN` + `raise_for_status()`.

### 3.3 Error Classification & Provenance

`classify_fetch_error` and `parse_tauric_http_error` handle both `httpx.*` and legacy `urllib.error.*` mocks:

| Exception | `style="standard"` (`stock`, `fedwatch`, `positioning`, `gpu-rent`) | `style="compact"` (`ai-credit`) | `retryable` |
| :--- | :--- | :--- | :---: |
| HTTP `429` / `5xx` | `rate_limited (HTTP 429)` / `upstream_5xx (HTTP <code>)` | `http_<code>` | `True` |
| HTTP `401`/`403` | `auth_error (HTTP <code>)` | `http_<code>` | `False` |
| HTTP `408` / other `4xx` | `http_error (HTTP <code>)` | `http_<code>` | `408`: `False` (std) / `True` (cmp); other `False` |
| Timeout / Transport | `timeout` / `network_error (<detail>)` | `timeout` / `network_error` | `True` |
| JSON / `ValueError` | `malformed_payload (<Type>)` | `parse_error (<Type>)` | `True` (std) / `False` (cmp) |
| `ET.ParseError` | `malformed_payload (ParseError)` | `error (ParseError)` | `True` |
| `KeyError` | `fetch_error (KeyError)` | `parse_error (KeyError)` | `True` (std) / `False` (cmp) |
| Tauric `{error:{code,retry}}` | `never` → `(code, False)`; else `(f"{code} (HTTP {status})", True)` | `http_<code> (<err_code>)` | Per hint |

- **Known mismatches (documented):** (1) `_classify_standard` marks `408` `retryable=False` though `http.py` retries `408`; (2) `read_bounded` `ValueError` maps to `malformed_payload (ValueError)`, `retryable=True` in standard mode; (3) `_classify_compact` omits `ET.ParseError` (`error (ParseError)`, `retryable=True`).
- **Provenance:** `format_feed_provenance_rows` normalizes badges to `` `OK` `` / `` `DEGRADED` `` / `` `UNAVAILABLE` `` (`retryable="—"` when `ok`), rendered via [`feed_provenance.md.j2`](../../scripts/templates/feed_provenance.md.j2) on all monitors except Cybersecurity.

### 3.4 Boundary Validation, HTML Parsing & Templates

- **Pydantic v2:** `FeedState` (`extra="ignore"`), `TauricErrorEnvelope`/`TauricErrorDetail`, `WatchlistItem` (strips/uppercases non-blank `ticker`, `extra="allow"`), `ReportIndexEntry` (`extra="forbid"`, `issueNumber >= 0`), `GloomCdsSnapshot` (`extra="forbid"`).
- **BeautifulSoup4 (`html_parsers.py`):** Built-in `"html.parser"`; `" ".join(el.get_text().split())` preserves inline sibling spacing (`$4.50 & up`); `extract_visible_text` strips `<script>`/`<style>`/`<svg>` and inserts `\n` after block tags (`p`, `div`, `li`, `tr`, `h1`–`h4`).
- **Jinja2 (`scripts/templates/`):** `autoescape=False` (SVG escapes via `svg_escape`), `trim_blocks=True`, `lstrip_blocks=True`, `keep_trailing_newline=True`. Files: [`svg_document.svg.j2`](../../scripts/templates/svg_document.svg.j2), [`feed_provenance.md.j2`](../../scripts/templates/feed_provenance.md.j2), [`gpu_rent_report.md.j2`](../../scripts/templates/gpu_rent_report.md.j2).

### 3.5 Loop B Invariants

- **`INV-RT-1`** Transient `{408, 429, 5xx}`/transport faults retry ≤ 3 attempts with jitter; `400`/`401`/`403`/`404` fail on attempt 1.
- **`INV-RT-2`** Bounded endpoints stream `iter_bytes()` and raise `ValueError` past `max_bytes`.
- **`INV-RT-3`** Classifiers match across `httpx.*` and legacy `urllib.error.*` mocks.
- **`INV-RT-4`** `watchlist.json`, `index.json`, `FeedState`, `TauricErrorEnvelope`, and Gloom CDS pass Pydantic v2 validation.
- **`INV-RT-5`** `html_parsers.py` collapses whitespace without dropping spaces around inline tags/entities.
- **`INV-RT-6`** FedWatch, GPU Rent, Positioning, AI Credit, and Stock emit provenance via `render_feed_provenance_markdown` + `feed_provenance.md.j2`.

## 4. Loop C — Developer & CI Quality-Gate Loop

### 4.1 CI Pipeline ([`ci.yml`](../../.github/workflows/ci.yml))

Runs on every `pull_request` and `main` push (ignoring `data/**`, `playbooks/**`, `docs/**`; note direct docs-only pushes skip CI while PRs remain covered). Concurrency: `ci-${{ github.ref }}`, `cancel-in-progress: true`. Job `python-and-web` (Python 3.12 + Node 22):

1. `uv sync --frozen`
2. `uv run python -m py_compile scripts/monitors/*.py scripts/monitors/*/*.py scripts/common/*.py scripts/common/*/*.py scripts/ops/*.py`
3. `uv run ruff check scripts tests` (`select = ["E4", "E7", "E9", "F", "I", "B"]`, `line-length = 120`, `E402` allowed on `sys.path`-guarded entrypoints)
4. `uv run mypy scripts/common scripts/ops` *(shared/ops modules; `check_untyped_defs = true`, `warn_unused_ignores = true`; `scripts/monitors/` deferred)*
5. `uv run pytest -v`
6. `python3 scripts/ops/verify_gates.py` *(stock `python3`)*
7. `node --check web/server.js && node --check web/app.js && node tests/web/check_summary_contract.js && node tests/web/test_portfolio_reconciliation.js`

### 4.2 Ten Cross-Layer Gates ([`verify_gates.py`](../../scripts/ops/verify_gates.py))

Uniform `GateSpec(name, check)` entries over `GateContext(root, strict_reports)`. Any `FAIL` exits `1`; `WARN` passes.

| Gate | Enforces | Mechanism |
| :--- | :--- | :--- |
| `coverage-boundary` | Every `monitor_*.py` (or `.j2`) emits `### Coverage Boundary` + unit test asserts it; local `data/reports/*.md` carry it (`WARN`, or `FAIL` with `--strict-reports`). | `BOUNDARY_SRC_RE`, `TEMPLATE_REF_RE`, `BOUNDARY_HEADING_RE` |
| `gitignore-csv` | Every `data/*.csv` in workflows using `commit-monitor-data` survives `.gitignore`. | `git check-ignore -q` |
| `svg-chain` | Workflow `data/*-trend.svg` → `web/server.js` loader → `web/app.js` `formatInline` allowlist → `/api/*.svg` route. | Cross-file regex trace |
| `workflows` | Single `22:00–22:45 UTC` cron in `daily-monitors-dag.yml`, HKT mirror in `web/server.js`, zero duplicate crons + `workflow_dispatch:` on `*-daily-monitor.yml`, no `pip install`, valid `sync-monitor-firestore` (or legacy `[skip ci]` + `for attempt in`). | YAML scan + action check |
| `dependency-policy` | `scripts/**/*.py` imports ∈ stdlib ∪ `scripts` ∪ `pyproject.toml` deps (with `uv.lock`); stdlib-only `verify_gates.py`; zero npm deps in `web/package.json`; no `Dockerfile*`. | `tomllib`, `DIST_TO_IMPORT`, `IMPORT_RE` |
| `secrets` | No hardcoded GitHub PAT, Google API key, Slack/Discord webhook in tracked files. | `SECRET_PATTERNS` on `git ls-files` |
| `skills-catalog` | Valid `.agents/skills/*/SKILL.md` frontmatter, listed in `AGENTS.md` + `README.md`, no dangling skill refs. | `parse_frontmatter` |
| `brief-hubs` | Every `web/server.js` `hubDefs` ID ∈ `data/reports/*.md` ∪ `MACRO_MONITORS[].id` ∪ `data/watchlist.json`. | Regex + JSON check |
| `agents-md` | Backtick repo paths in `AGENTS.md` exist; every Section 4 command runs in `ci.yml`. | Path + substring check |
| `architecture-and-docs` | L0 purity & provider-neutrality (`INV-CA-9`), L1 inward-only (`INV-CA-1`), exhaustive `scripts/common/` layout (`INV-CA-10`), `docs/**/*.md` relative links (excl. fenced code) + no `#L...` line anchors, monitor → `docs/specs/<slug>/`, `docs/README.md` indexing, `DAG_WAVES` ↔ §2.1 parity, `scripts/common/` ↔ §3.1 parity, CSV schema & `csv_map` parity, `web/app.js` ↔ Python label parity, no stale stdlib-only claims in `docs/specs/`. | `ast.parse`/`literal_eval` + regexes |

### 4.3 Dependency Governance & Loop C Invariants

**Adding/removing Python deps:** prefer `[dependency-groups].dev` unless monitors import it → pin bounded version in `pyproject.toml` (map dist ≠ import in `DIST_TO_IMPORT` in `verify_gates.py`) → run `uv lock && uv sync` and commit both files → confirm `[PASS] dependency-policy` and update `AGENTS.md`/`README.md` if runtime deps changed.

- **`INV-CI-1`** `uv sync --frozen` (`--no-dev` in crons) fails immediately on lockfile drift.
- **`INV-CI-2`** `verify_gates.py` uses Python 3.12 stdlib only (`argparse`, `ast`, `collections.abc`, `dataclasses`, `json`, `pathlib`, `re`, `subprocess`, `sys`, `tomllib`) under stock `python3`.
- **`INV-CI-3`** Imports in `scripts/**/*.py` outside stdlib / `scripts` / `[project].dependencies` fail `dependency-policy`.
- **`INV-CI-4`** `web/package.json` has zero `dependencies`/`devDependencies`; no tracked `Dockerfile*`.
- **`INV-CI-5`** Every `AGENTS.md` §4 command runs in `ci.yml` (`gate_agents_md`).

## 5. Failure Modes & Mitigations (FMEA)

| Failure Mode | Guard | Recovery / Behavior |
| :--- | :--- | :--- |
| Transient `429`/`5xx`/timeout | `http.py` + `tenacity` | ≤ 3 attempts (`0.5–4.0s` jitter); exhausted feed marks `retryable=True`, partial report still publishes. |
| Permanent `400`/`401`/`403`/`404` | `_is_retryable_httpx_exc`, `parse_tauric_http_error` | Fails on attempt 1 (`retryable=False`); Finviz `401`/`403` short-circuits remaining loops. |
| Oversized response | `read_bounded` | Aborts stream at `total > max_bytes` (`ValueError`). |
| Upstream DAG monitor error | `run_daily_dag.py` + `sync-monitor-firestore` | Downstream waves use stale-guarded prior CSVs; `if: always()` push saves healthy artifacts before exiting `1`. |
| Firestore sync HTTP/auth error | `sync_firestore.py` | Raises `RuntimeError` with HTTP code + 240-char snippet; one-artifact-per-request push avoids batch limits; filename regexes reject invalid paths. |
| Dispatch input injection | `daily-monitors-dag.yml` | `INPUT_MONITOR`/`INPUT_TICKER` passed via `env:` and double-quoted args, never `${{ }}` in `run:`. |
| Lockfile drift / unapproved import | `uv sync --frozen`, `dependency-policy`, stock `python3` | Blocks CI/crons before executing monitors or tests. |
| Malformed `data/watchlist.json` | `run_stocks_watchlist.py` + `WatchlistItem` | Raises `ValidationError` before running `monitor_stock` or Issue comments. |
| Missing FINRA `XSRF-TOKEN` | `monitor_ai_credit.py` | Raises `RuntimeError`; bond section degrades gracefully. |
| Broken dashboard summary regex | [`check_summary_contract.js`](../../tests/web/check_summary_contract.js) | Runs live `extractSummaryMetrics` from `web/server.js` against `data/reports/*.md` (or `tests/web/fixtures/*.md`) and fails CI. |

## 6. Invariant → Verification Traceability

| Invariant(s) | Automated Verification |
| :--- | :--- |
| `INV-WF-1..4` | `gate_workflows`, `gate_architecture_and_docs` + `test_workflow_gate_dag_mode_accepts_good_and_flags_duplicate_cron_or_drift`, `test_workflow_gate_flags_missing_dag_slot_retry_and_skipci`, `test_workflow_gate_validates_composite_action`, `test_dag_waves_doc_parity_gate`, `test_repo_workflows_pass_against_real_tree` ([`test_verify_gates.py`](../../tests/python/test_verify_gates.py)) + `test_run_daily_dag_orchestrator` ([`test_common.py`](../../tests/python/test_common.py)) + [`test_sync_firestore.py`](../../tests/python/test_sync_firestore.py) |
| `INV-WF-5`, `INV-WF-6` | `gate_gitignore_csv`, `gate_svg_chain` ([`verify_gates.py`](../../scripts/ops/verify_gates.py)) + `test_wave1_workflow_cron_and_gitignore_contract` ([`test_monitor_stock_institutional.py`](../../tests/python/monitors/test_monitor_stock_institutional.py)) |
| `INV-RT-1`, `INV-RT-2` | `test_httpx_retry_and_max_bytes_and_webhook_with_respx`, `test_is_http_auth_or_blocked_and_run_parallel` ([`test_common.py`](../../tests/python/test_common.py)) + `test_finviz_403_short_circuit_and_etf_cache` ([`test_monitor_stock_institutional.py`](../../tests/python/monitors/test_monitor_stock_institutional.py)) |
| `INV-RT-3` | `test_classify_fetch_error_urllib_and_httpx`, `test_parse_tauric_http_error_styles` ([`test_common.py`](../../tests/python/test_common.py)) |
| `INV-RT-4` | `test_clean_text_and_make_feed_state`, `test_pydantic_models` ([`test_common.py`](../../tests/python/test_common.py)) |
| `INV-RT-5` | `test_html_parsers_beautifulsoup` ([`test_common.py`](../../tests/python/test_common.py)) |
| `INV-RT-6` | `test_format_and_render_feed_provenance_markdown`, `test_svg_and_gpu_rent_jinja2_templates` ([`test_common.py`](../../tests/python/test_common.py)) |
| `INV-CI-1..4` | `uv sync --frozen` ([`ci.yml`](../../.github/workflows/ci.yml)), `gate_dependency_policy` + `test_dependency_policy_gate` ([`test_verify_gates.py`](../../tests/python/test_verify_gates.py)) |
| `INV-CI-5` | `gate_agents_md` + `test_agents_md_gate_flags_missing_path_and_command_not_in_ci` ([`test_verify_gates.py`](../../tests/python/test_verify_gates.py)) |
| `INV-CA-1..10` | `gate_architecture_and_docs` + `test_architecture_and_docs_gate`, `test_line_anchor_and_common_inventory_parity_gate`, `test_csv_schema_and_web_label_parity_gate`, `test_layer0_provider_tokens_extra_imports_and_unclassified_module`, `test_gates_uniform_spec_and_run_clean` ([`test_verify_gates.py`](../../tests/python/test_verify_gates.py)) + [`test_layer0_parity.py`](../../tests/python/test_layer0_parity.py) + `tests/python/test_core_analysis_*.py` + [`test_kalshi_adapter.py`](../../tests/python/test_kalshi_adapter.py) + `test_common.py` (`test_time_utils_dst_and_age`, `test_parsing_helpers`, `test_analytics_helpers`, `test_publish_report_fresh_update_and_corrupt_recovery`, `test_run_stocks_watchlist_helpers`, `test_protocols_and_hysteresis_replay`, `test_concurrency_collect_feeds_parallel`, `test_tauric_client_dip_injection`, `test_rss_finviz_csv_snapshot_and_monitor_io`, `test_dag_custom_stage_ocp_and_github_issue_tracker`) |
