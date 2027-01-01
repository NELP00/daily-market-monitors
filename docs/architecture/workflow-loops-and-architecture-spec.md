# Workflow Loops, Shared Architecture & Dependency Governance Specification

**Document Version:** `1.6`  
**Effective Date:** `2026-12-30`  
**Status:** Normative operational and architectural specification for the automated daily monitor loop, runtime HTTP/retry/provenance pipeline, and developer/CI quality-gate loop  
**Companion Architecture Spec:** [`clean-architecture-and-code-standards.md`](./clean-architecture-and-code-standards.md) *(concise 4-layer architecture, provider-neutral `core_analysis/`, core design rules, AST Layer 0+1 purity, and `INV-CA-1..10`)*  
**Primary Entry Points:**
- Composite Actions: [`.github/actions/setup-monitor-env/action.yml`](../../.github/actions/setup-monitor-env/action.yml), [`.github/actions/publish-monitor-issue/action.yml`](../../.github/actions/publish-monitor-issue/action.yml), [`.github/actions/commit-monitor-data/action.yml`](../../.github/actions/commit-monitor-data/action.yml)
- Workflows: [`.github/workflows/daily-monitors-dag.yml`](../../.github/workflows/daily-monitors-dag.yml) *(unified scheduled 5-wave DAG)*; manual `workflow_dispatch`-only: [`.github/workflows/gpu-rent-daily-monitor.yml`](../../.github/workflows/gpu-rent-daily-monitor.yml), [`.github/workflows/fedwatch-daily-monitor.yml`](../../.github/workflows/fedwatch-daily-monitor.yml), [`.github/workflows/ai-credit-daily-monitor.yml`](../../.github/workflows/ai-credit-daily-monitor.yml), [`.github/workflows/positioning-daily-monitor.yml`](../../.github/workflows/positioning-daily-monitor.yml), [`.github/workflows/cybersecurity-daily-monitor.yml`](../../.github/workflows/cybersecurity-daily-monitor.yml), [`.github/workflows/stocks-daily-monitor.yml`](../../.github/workflows/stocks-daily-monitor.yml); CI: [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml)
- Shared Runtime Layer: [`scripts/common/`](../../scripts/common/__init__.py), [`scripts/templates/`](../../scripts/templates)
- Orchestrators & Gates: [`scripts/ops/run_daily_dag.py`](../../scripts/ops/run_daily_dag.py), [`scripts/ops/run_stocks_watchlist.py`](../../scripts/ops/run_stocks_watchlist.py), [`scripts/ops/github_issues.py`](../../scripts/ops/github_issues.py), [`scripts/ops/publish_report.py`](../../scripts/ops/publish_report.py), [`scripts/ops/verify_gates.py`](../../scripts/ops/verify_gates.py)
- Dependency & Tooling Manifest: [`pyproject.toml`](../../pyproject.toml), [`uv.lock`](../../uv.lock)

**Verified By:** [`tests/python/test_common.py`](../../tests/python/test_common.py), [`tests/python/test_verify_gates.py`](../../tests/python/test_verify_gates.py), [`tests/python/monitors/`](../../tests/python/monitors), [`tests/web/check_summary_contract.js`](../../tests/web/check_summary_contract.js), [`scripts/ops/verify_gates.py`](../../scripts/ops/verify_gates.py)

---

## 1. System Overview & Loop Topology

The repository operates three nested, deterministic loops designed to keep scheduled daily market briefings reliable, shared runtime plumbing free of duplication, and third-party dependencies tightly governed without affecting the zero-dependency Node.js 22 web dashboard (`web/`) or the stdlib-only gate runner (`scripts/ops/verify_gates.py`).

| Loop | Cadence / Trigger | Execution Context | Primary Contract |
| :--- | :--- | :--- | :--- |
| **Loop A — Daily Scheduled Monitor Execution Loop** | Daily `22:20 UTC` (`06:20 HKT`) via unified 5-wave DAG (`daily-monitors-dag.yml`) or manual `workflow_dispatch` | Single GitHub Actions runner (`ubuntu-latest`) with locked runtime deps (`uv sync --frozen --no-dev`) | Run Wave 1 (`gpu-rent` + `fedwatch`) → W2 (`ai-credit`) → W3 (`positioning`) → W4 (`cybersecurity`) → W5 (`stocks`) in order (or a single slice via manual `--only` / `--ticker` inputs) with 1 shared `gh issue list`, fault-isolated commit-before-fail (`[skip ci]` + push-retry loop). |
| **Loop B — Runtime Data-Pipeline & HTTP Retry Sub-Loop** | Per outbound request / parse / render inside Loop A or local dry-runs | [`scripts/common/`](../../scripts/common/__init__.py) + [`scripts/templates/`](../../scripts/templates) | Thread-safe pooled `httpx` + `tenacity` retries, bounded cross-host `run_parallel`, HTTP 401/403 fail-fast short-circuit, streaming byte caps, Pydantic v2 validation, BeautifulSoup4 parsing, Jinja2 rendering. |
| **Loop C — Developer & CI Quality-Gate Loop** | Local pre-push, PRs, and pushes to `main` (ignoring `data/**`, `playbooks/**`, `docs/**`) | Local dev + [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml) (`uv sync --frozen` + stock `python3` + Node 22) | Enforce lockfile integrity, lint, shared-layer types, tests, cross-layer contracts, dependency allowlist, and doc/CI parity. |

```mermaid
flowchart TB
    subgraph LoopA["Loop A — Unified 5-Wave Daily DAG (22:20 UTC / 06:20 HKT)"]
        direction LR
        A1["Cron / Dispatch"] --> A2["setup-monitor-env\n(uv sync --frozen --no-dev)"]
        A2 --> A3["run_daily_dag.py\n(W1: gpu+fed -> W2: credit -> W3: pos -> W4: cyber -> W5: stocks)"]
        A3 --> A4["commit-monitor-data\n(if: always(), [skip ci] + 5x rebase/push)"]
        A4 --> A5["Fail step if any\nmonitor errored"]
    end

    subgraph LoopB["Loop B — Runtime Data Pipeline (scripts/common/)"]
        direction LR
        B1["httpx.Client\n(pooled)"] --> B2{"tenacity Retry\n408/429/5xx/timeout?"}
        B2 -- "Yes (<=2 retries / 3 attempts w/ jitter)" --> B1
        B2 -- "200 OK (stream <= max_bytes)" --> B3["bs4 DOM Parsing\n& Pydantic v2 Validation"]
        B2 -- "4xx / Exhausted" --> B4["classify_fetch_error\nFeedState (retryable flag)"]
        B3 --> B5["Jinja2 Templates\n& CSV/SVG Output"]
        B4 --> B5
    end

    subgraph LoopC["Loop C — Developer & CI Quality-Gate Loop (ci.yml)"]
        direction LR
        C1["PR / Push\n(non-data paths)"] --> C2["uv sync --frozen"]
        C2 --> C3["py_compile -> ruff\n-> mypy -> pytest"]
        C3 --> C4["python3 scripts/ops/verify_gates.py\n(stdlib-only, 10 gates)"]
        C4 --> C5["node --check +\ncheck_summary_contract.js"]
    end

    A3 -. invokes .-> LoopB
    A4 -. "data/ commit carries [skip ci]" .-> C1
    LoopC -. "governs code & workflows" .-> LoopA
```

---

## 2. Loop A — Daily Scheduled Monitor Execution Loop

### 2.1 Unified 5-Wave DAG Topology & Cross-Monitor CSV Dependency Order

All scheduled runs execute inside a single workflow, [`.github/workflows/daily-monitors-dag.yml`](../../.github/workflows/daily-monitors-dag.yml), triggered at **`20 22 * * *` (`22:20 UTC` / `06:20 HKT`)**. Consolidating into one runner eliminates free-tier cron jitter (previously allowing `positioning` to start before `ai-credit`), cuts runner boot + `uv sync` overhead from 6× to 1×, fetches open GitHub Issues **once** for all macro + stock monitors, and eliminates inter-monitor `git push` races. All 6 individual `*-daily-monitor.yml` files remain as **`workflow_dispatch`-only** manual triggers (preserving `web/server.js` `stocks-daily-monitor.yml` dispatch).

| DAG Wave | Monitor ID | Scheduled Trigger (UTC / HKT) | Manual Dispatch Workflow | Upstream Local CSV Inputs | Staged Output Artifacts (`files`) |
| :---: | :--- | :--- | :--- | :--- | :--- |
| **W1** *(parallel)* | `gpu-rent` | `20 22 * * *` (`06:20 HKT`) | [`gpu-rent-daily-monitor.yml`](../../.github/workflows/gpu-rent-daily-monitor.yml) | *(none)* | `data/gpu-rent-history.csv`, `data/gpu-market-index.csv`, `data/gpu-rent-trend.svg`, `data/gpu-rent-otpi-trend.svg`, `data/reports/` |
| **W1** *(parallel)* | `fedwatch` | `20 22 * * *` (`06:20 HKT`) | [`fedwatch-daily-monitor.yml`](../../.github/workflows/fedwatch-daily-monitor.yml) | `ai-credit-history.csv` *(optional prior-day; ≤7d stale guard, cross-day feedback loop)* | `data/fedwatch-history.csv`, `data/fedwatch-trend.svg`, `data/reports/` |
| **W2** | `ai-credit` | `20 22 * * *` (`06:20 HKT`) | [`ai-credit-daily-monitor.yml`](../../.github/workflows/ai-credit-daily-monitor.yml) | `fedwatch-history.csv`, `gpu-rent-history.csv`, `gpu-market-index.csv` *(fallback)* | `data/ai-credit-history.csv`, `data/ai-credit-trend.svg`, `data/reports/` |
| **W3** | `positioning` | `20 22 * * *` (`06:20 HKT`) | [`positioning-daily-monitor.yml`](../../.github/workflows/positioning-daily-monitor.yml) | `fedwatch-history.csv`, `ai-credit-history.csv` | `data/positioning-history.csv`, `data/positioning-trend.svg`, `data/reports/` |
| **W4** | `cybersecurity` | `20 22 * * *` (`06:20 HKT`) | [`cybersecurity-daily-monitor.yml`](../../.github/workflows/cybersecurity-daily-monitor.yml) | `fedwatch-history.csv`, `positioning-history.csv` | `data/cybersecurity-history.csv`, `data/cybersecurity-comps-history.csv`, `data/cybersecurity-ransomware-monthly.csv`, `data/cybersecurity-trend.svg`, `data/reports/` |
| **W5** | `stocks` | `20 22 * * *` (`06:20 HKT`) | [`stocks-daily-monitor.yml`](../../.github/workflows/stocks-daily-monitor.yml) | `gpu-rent-history.csv`, `gpu-market-index.csv`, `ai-credit-history.csv`, `fedwatch-history.csv`, `positioning-history.csv` | `data/reports/`, `data/stocks-history.csv` |

### 2.2 Stage-by-Stage Specification

[`daily-monitors-dag.yml`](../../.github/workflows/daily-monitors-dag.yml) sets `concurrency: { group: daily-monitors-dag, cancel-in-progress: false }` and `timeout-minutes: 20` (individual manual workflows keep `concurrency: { group: ${{ github.workflow }}, cancel-in-progress: false }` and `timeout-minutes: 10` / `15`), then executes:

1. **Stage 1 — Environment Setup ([`.github/actions/setup-monitor-env/action.yml`](../../.github/actions/setup-monitor-env/action.yml))**
   - Installs `uv` and Python `3.12` via `astral-sh/setup-uv@v5` with `enable-cache: true`.
   - Executes `uv sync --frozen --no-dev`, installing only the 5 runtime dependencies locked in [`uv.lock`](../../uv.lock) (`httpx`, `tenacity`, `pydantic`, `beautifulsoup4`, `jinja2` and their transitive dependencies) and excluding dev tools (`ruff`, `pytest`, `mypy`, `respx`).
   - Fails immediately if `pyproject.toml` and `uv.lock` are out of sync.

2. **Stage 2 — Ordered Wave Orchestration ([`scripts/ops/run_daily_dag.py`](../../scripts/ops/run_daily_dag.py))**
   - Fetches open GitHub Issues **once** via [`scripts/ops/github_issues.py`](../../scripts/ops/github_issues.py) (`load_open_issues_map`, thread-safe `GitHubIssueTracker`, `make_cached_issue_resolver`, `append_step_summary`).
   - Builds a `DagExecutionContext` and executes Wave 1 (`gpu-rent`, `fedwatch`) concurrently via `run_parallel(..., max_workers=2)` over a polymorphic `MonitorStage` registry (`MacroMonitorStage`, `StocksWatchlistStage`), then sequentially executes `ai-credit` (W2), `positioning` (W3), `cybersecurity` (W4), and `stocks` (W5).
   - Macro monitors run via `sys.executable`, post to their rolling GitHub Issue via `GitHubIssueTracker`, append to `$GITHUB_STEP_SUMMARY`, and call `publish_report(...)` in-process (serialized by `publish_lock`).
   - The `stocks` stage delegates to [`scripts/ops/run_stocks_watchlist.py`](../../scripts/ops/run_stocks_watchlist.py), which validates `data/watchlist.json` with `WatchlistItem`, runs `monitor_stock.run_stock_monitor` **in-process** behind the injectable `StockMonitorRunner` seam (via lazy `importlib.import_module`, reusing the pooled `httpx.Client` across all watchlist tickers), invokes `publish_report(...)` **in-process**, appends to `$GITHUB_STEP_SUMMARY`, and posts the per-ticker rolling Issue comment.
   - Each monitor and watchlist ticker is fault-isolated: an upstream failure logs `::error::` and lets downstream waves continue with prior-day stale-guarded CSVs; `main()` exits `1` if any monitor failed.
   - Manual `workflow_dispatch` on individual `*-daily-monitor.yml` files continues to reuse [`.github/actions/publish-monitor-issue/action.yml`](../../.github/actions/publish-monitor-issue/action.yml) (standard Issues API `--limit 100` + quote-safe `jq --arg`).

3. **Stage 3 — Commit-Before-Fail Artifact Persistence ([`.github/actions/commit-monitor-data/action.yml`](../../.github/actions/commit-monitor-data/action.yml))**
   - Runs with `if: always()` in `daily-monitors-dag.yml` so healthy monitor outputs commit cleanly even when another monitor failed; a subsequent step exits `1` if `steps.dag.outcome == 'failure'`.
   - Configures git identity as `github-actions[bot]`, stages explicit `files` entries that exist, no-ops if `git diff --cached --quiet` returns 0, enforces `[skip ci]`, and runs the bounded 5-attempt rebase-and-push retry loop:
     ```bash
     for attempt in 1 2 3 4 5; do
       if git pull --rebase --no-tags origin main && git push; then exit 0; fi
       git rebase --abort 2>/dev/null || true
       if [ "$attempt" -lt 5 ]; then
         sleep $((attempt * 3))
       fi
     done
     echo "::error::git push failed after 5 attempts"
     exit 1
     ```
   - Cumulative wait budget before failing: `3 + 6 + 9 + 12 = 30 seconds` (with `--no-tags` on pull and zero trailing sleep after attempt 5). On failure after attempt 5, the job fails loudly with an Actions error annotation so lost data commits surface immediately.

### 2.3 Loop A Normative Invariants

- **`INV-WF-1` (Unified Windowed DAG Cron, Zero Duplicates & HKT Mirror):** `.github/workflows/daily-monitors-dag.yml` defines exactly one daily cron in `22:00`–`22:45 UTC`, mirrored by every `MACRO_MONITORS[].scheduleHkt` and `stockMonitors[].scheduleHkt` in `web/server.js`. All `*-daily-monitor.yml` files must have zero `cron:` triggers and must expose `workflow_dispatch:`. Scheduled runs execute all 5 waves in order; manual `workflow_dispatch` on `daily-monitors-dag.yml` accepts optional `monitor` (`--only`) and `ticker` (`--ticker`) inputs passed through `env:` (`INPUT_MONITOR`, `INPUT_TICKER`) rather than interpolated inline into `run:`. Cross-day feedback (`ai-credit` W2 → next-day `fedwatch` W1 `read_prior_credit_stress`) is explicitly bounded by `max_age_days=7`.
- **`INV-WF-2` (Locked No-Dev Runtime Sync):** Scheduled runs never execute `pip install`; they install strictly via `uv sync --frozen --no-dev` and run Python via `uv run --no-sync python`.
- **`INV-WF-3` (CI-Loop Prevention):** Every automated data commit carries `[skip ci]`, and `ci.yml` ignores `data/**`, `playbooks/**`, and `docs/**` on push to `main`.
- **`INV-WF-4` (Push Contention Resilience):** Every automated commit step delegates to `commit-monitor-data` (or carries an inline `for attempt in` loop) with `git rebase --abort` cleanup between attempts.
- **`INV-WF-5` (CSV Allowlisting):** Every `data/*.csv` referenced by a workflow survives root `.gitignore`'s `*.csv` rule via an explicit `!data/<name>.csv` negation.
- **`INV-WF-6` (Explicit Artifact Visibility):** Workflows keep explicit `data/*.csv` and `data/*-trend.svg` paths in their YAML so static gates (`gitignore-csv`, `svg-chain`) inspect them without executing workflow shell scripts.

---

## 3. Loop B — Runtime Data-Pipeline & HTTP Retry Sub-Loop (`scripts/common/`)

### 3.1 Shared Module Ownership & Backward-Compatible Seam

| Module | Layer | Normative Responsibility | External Runtime Dep(s) |
| :--- | :-: | :--- | :--- |
| [`scripts/common/core_analysis/models.py`](../../scripts/common/core_analysis/models.py) | L0 | Provider-neutral Pydantic v2 schemas: `FeedState`, `WatchlistItem`, `ReportIndexEntry` | `pydantic` |
| [`scripts/common/core_analysis/time_utils.py`](../../scripts/common/core_analysis/time_utils.py) | L0 | `HKT` (`UTC+8`), DST-aware `us_market_date` (`America/New_York` w/ `UTC-5` fallback), `format_hkt_timestamp`, `iso_date_age_days` | *(stdlib only)* |
| [`scripts/common/core_analysis/parsing.py`](../../scripts/common/core_analysis/parsing.py) | L0 | `clean_text`, finite-guarded `parse_float`, `safe_median`, `fmt_num` | *(stdlib only)* |
| [`scripts/common/core_analysis/timeseries.py`](../../scripts/common/core_analysis/timeseries.py) | L0 | Provider-neutral `compute_percentile`, `rms_annualized_vol`, `calendar_delta`, `history_has_recent_values` | *(stdlib only)* |
| [`scripts/common/core_analysis/move.py`](../../scripts/common/core_analysis/move.py) | L0 | `MOVE_SERIES_ID`, `MoveObservation`, `MoveRegime` (`85`/`100`/`120`), `classify_move_regime`, `MoveSummary` (`chg_1w_bars` + `chg_1w_calendar`), `summarize_move` | *(stdlib only)* |
| [`scripts/common/core_analysis/credit_oas.py`](../../scripts/common/core_analysis/credit_oas.py) | L0 | `CREDIT_OAS_SERIES_PREFIX`, `CreditLadder` (bps), `compute_ladder_spreads`, `CreditRegime`, `classify_credit_regime` | *(stdlib only)* |
| [`scripts/common/core_analysis/ohlcv.py`](../../scripts/common/core_analysis/ohlcv.py) | L0 | Frozen `OhlcvBar` and typed `compute_ohlcv_core(bars, *, rv_decimals=...)` | *(stdlib only)* |
| [`scripts/common/core_analysis/cds.py`](../../scripts/common/core_analysis/cds.py) | L0 | Provider-neutral frozen `CdsObservation` | *(stdlib only)* |
| [`scripts/common/core_analysis/event_odds.py`](../../scripts/common/core_analysis/event_odds.py) | L0 | Provider-neutral `BinaryEventQuote`, `ThresholdQuote`, `SurvivalCurveSummary`, PAVA `enforce_monotone_survival`, `summarize_survival_curve`, `is_liquid_event_quote`, `format_book_liquidity_tag` | *(stdlib only)* |
| [`scripts/common/core_analysis/hysteresis.py`](../../scripts/common/core_analysis/hysteresis.py) | L0 | Frozen `HysteresisPolicy`, `evaluate_hysteresis`, `replay_hysteresis_note` *(ops protocols live in [`scripts/ops/protocols.py`](../../scripts/ops/protocols.py))* | *(stdlib only)* |
| [`scripts/common/transport/errors.py`](../../scripts/common/transport/errors.py) | L1 | `ErrorStyle` / `_STYLE_HANDLERS`, `classify_fetch_error(exc, style=...)`, and `is_http_auth_or_blocked(exc)` (HTTP `401`/`403` fail-fast signal) for both `httpx.*` and `urllib.error.*` | `httpx` |
| [`scripts/common/transport/http.py`](../../scripts/common/transport/http.py) | L1 | Thread-safe lazy pooled `httpx.Client` (`max_connections=24`, `max_keepalive_connections=12`), `tenacity` retry loop, streaming `max_bytes` reader (`read_bounded`), `http_request`, `http_get_bytes`, `http_get_text`, `send_webhook`; re-exports `run_parallel` | `httpx`, `tenacity` |
| [`scripts/common/transport/concurrency.py`](../../scripts/common/transport/concurrency.py) | L1 | Deterministic `run_parallel` executor and `collect_feeds_parallel` (per-worker isolated `feed_states` merged in input key order) | *(stdlib only)* |
| [`scripts/common/tauric/schemas.py`](../../scripts/common/tauric/schemas.py) | L1 | Pydantic v2 Tauric error envelope schemas (`TauricErrorDetail`, `TauricErrorEnvelope`) | `pydantic` |
| [`scripts/common/tauric/ports.py`](../../scripts/common/tauric/ports.py) | L1 | `@runtime_checkable` Tauric transport ports (`TauricRateLimiter`, `TauricResponseCache`) | *(stdlib only)* |
| [`scripts/common/tauric/rate_limit.py`](../../scripts/common/tauric/rate_limit.py) | L1 | Thread + POSIX `flock` sliding-window limiter (`FileBackedTauricRateLimiter`, `55 / 62s`) and Tauric run-stats telemetry | *(stdlib only)* |
| [`scripts/common/tauric/cache.py`](../../scripts/common/tauric/cache.py) | L1 | Canonical cache keys, `extract_tauric_error_envelope`, atomic `FileTauricCache` (`1800s` positive & terminal-404 `retry == "never"` negative cache) | `pydantic` (via `tauric_schemas`) |
| [`scripts/common/tauric/client.py`](../../scripts/common/tauric/client.py) | L1 | `TAURIC_BASE_URL`, `TAURIC_MAX_BYTES = 1_500_000`, `TauricRequestConfig`, DIP-compliant `TauricClient`, `tauric_http_get`, `tauric_http_post`, `parse_tauric_http_error`, lazy forwarding `fetch_tauric_move_series` | `httpx`, `pydantic` |
| [`scripts/common/tauric/feeds.py`](../../scripts/common/tauric/feeds.py) | L1 | Shared Tauric dataset adapters: `tauric_move_observations`, `parse_tauric_move_bars`, `fetch_tauric_move_series`, `tauric_credit_ladder`, `parse_tauric_credit_ladder`, `fetch_tauric_ohlcv_series`, `fetch_tauric_options_bundle`, `fetch_tauric_security_enrichment` | `httpx`, `pydantic` |
| [`scripts/common/adapters/gloom.py`](../../scripts/common/adapters/gloom.py) | L1 | Gloom Data 5Y CDS schema & adapter (`GloomCdsSnapshot` -> `CdsObservation`) | `pydantic` |
| [`scripts/common/adapters/kalshi.py`](../../scripts/common/adapters/kalshi.py) | L1 | Kalshi public API transport & parsers (`fetch_kalshi_open_markets`, `parse_recession_odds`, `parse_macro_distribution`, `fetch_kalshi_macro_expectations` for `KXRECSSNBER`, `KXCPIYOY`, `KXCPI`, `KXPAYROLLS`, `KXU3`) | *(stdlib only)* |
| [`scripts/common/adapters/ohlcv.py`](../../scripts/common/adapters/ohlcv.py) | L1 | Vendor-neutral `coerce_ohlcv_bars(raw)` (`$`, `%`, `,` cleanup, sort, first-seen dedup -> `list[OhlcvBar]`) | *(stdlib only)* |
| [`scripts/common/transport/feed_state.py`](../../scripts/common/transport/feed_state.py) | L1 | `make_feed_state`, `format_feed_status_badge`, `format_feed_provenance_rows`, `render_feed_provenance_markdown`; re-exports `clean_text`, `classify_fetch_error` | `pydantic`, `jinja2` |
| [`scripts/common/adapters/html_parsers.py`](../../scripts/common/adapters/html_parsers.py) | L1 | `extract_html_tables`, `extract_visible_text`, `parse_finviz_screener_html`, `extract_finviz_snapshot_cells`, `extract_jsonld_scripts` | `beautifulsoup4` |
| [`scripts/common/adapters/finviz.py`](../../scripts/common/adapters/finviz.py) | L1 | `build_finviz_screener_url` and `fetch_finviz_screener_views` (injectable `fetch_html`, `sleep_fn`, `on_error`, 401/403 short-circuit) | `beautifulsoup4`, `httpx` |
| [`scripts/common/adapters/rss.py`](../../scripts/common/adapters/rss.py) | L1 | `RssEntry`, `build_google_news_rss_url`, and `parse_rss_feed` (UTC RFC-2822 timestamps, optional unescape & suffix strip) | *(stdlib only)* |
| [`scripts/common/io/monitor_io.py`](../../scripts/common/io/monitor_io.py) | L1 | `emit_report_output` (UTF-8 file or stdout) and `dispatch_webhook_safe` (fault-isolated sender injection) | `httpx` (via `http`) |
| [`scripts/common/io/templates.py`](../../scripts/common/io/templates.py) | L1 | Cached `jinja2.Environment` rooted at `scripts/templates/` and `render_template(...)` | `jinja2` |
| [`scripts/common/io/csv_history.py`](../../scripts/common/io/csv_history.py) | L1 | `Sequence`/`Mapping`-typed `write_csv_rows`, `upsert_csv_rows`, `load_csv_by_date`, `load_dated_csv_rows`, `find_prior_csv_value`, `load_latest_csv_snapshot` | *(stdlib only)* |
| [`scripts/common/io/svg.py`](../../scripts/common/io/svg.py) | L1 | `svg_escape` and `render_svg_document(..., background=..., stroke=..., extra_attrs=...)` (via `svg_document.svg.j2`) | `jinja2` |

Each `scripts/monitors/monitor_*.py` entrypoint preserves its standalone `sys.path` bootstrap (`_REPO_ROOT` inserted before `from scripts.common...`). Thin module-level transport bindings are retained where monitors expose them so unit tests patching `mock.patch.object(mod, "http_get" | "tauric_http_get", ...)` remain isolated from network code: `ai_credit`, `fedwatch`, `positioning`, and `stock` define both `http_get` and `tauric_http_get`; `cybersecurity` defines `http_get` only; `gpu_rent` defines neither (calling `scripts.common.transport.http.http_request` / `gpu_rent.ornn` directly). Extracted domain fetchers, charts, and Markdown renderers live in Layer 2 subpackages under `scripts/monitors/`:

| Subpackage (L2) | Modules | Primary Responsibility |
| :--- | :--- | :--- |
| `scripts/monitors/ai_credit/` | `render.py` | SVG dual-axis charts & Markdown report sections (incl. provenance table) |
| `scripts/monitors/cybersecurity/` | `render.py`, `threats.py` | CISA KEV / Ransomware.live / SEC EFTS 8-K fetchers, SVG dashboard & Markdown briefing |
| `scripts/monitors/fedwatch/` | `fomc.py`, `rates.py`, `render.py` | Kalshi/Polymarket FOMC fetchers, Treasury/NY Fed fetchers, SVG yield-curve chart & Markdown briefing |
| `scripts/monitors/gpu_rent/` | `charts.py`, `ornn.py`, `report_context.py` | Ornn OCPI/OTPI adapters, SVG trend charts, and Jinja2 report context builders |
| `scripts/monitors/positioning/` | `render.py` | SVG vol/dispersion chart & Markdown briefing (incl. provenance table) |
| `scripts/monitors/stock/` | `news.py`, `render.py`, `sec.py`, `tauric.py` | News dedup/tagging, SEC EDGAR/XBRL/Form 4/8-K parsers, Tauric options/enrichment adapters & Markdown sections (incl. provenance table) |

See [`clean-architecture-and-code-standards.md`](./clean-architecture-and-code-standards.md) for the 4-layer dependency rule, provider-neutral `core_analysis/` standard, core design rules (`ADR-03`), and `INV-CA-1..10`.

### 3.2 `httpx` + `tenacity` Retry, Concurrency & Caching Mechanics

- **Client lifecycle:** `get_http_client()` lazily initializes a process-wide `httpx.Client(follow_redirects=True, http2=False, limits=httpx.Limits(max_connections=24, max_keepalive_connections=12))` guarded by `_CLIENT_LOCK` (`threading.Lock`) and registered with `atexit.register(close_http_client)`. Callers may pass an explicit `client=` override for deterministic testing.
- **Bounded cross-host concurrency (`run_parallel` / `collect_feeds_parallel`):** All 6 monitors execute independent upstream host groups concurrently via `collect_feeds_parallel` / `run_parallel(tasks, max_workers=...)`, returning results in deterministic input key order while isolating a **per-worker local `feed_states` dict** merged back in canonical input order after join. Rate-sensitive single hosts remain strictly serialized within their worker (`Finviz`, `SEC EDGAR` 10 req/s Fair Access, and `Gloom Data` `pace_sec=0.25`).
- **Finviz 401/403 short-circuit & `/tmp` daily cache:** `is_http_auth_or_blocked(exc)` halts fallback screener views and `quote.ashx` loops immediately on HTTP `401`/`403` across `stock`, `fedwatch`, `cybersecurity`, `positioning`, and `ai_credit`. In `monitor_stock.py`, peer (`finviz_peer:<tk>`) and ETF benchmark (`finviz_etf:<tk>`) snapshots are cached atomically per `ref_date` in `/tmp/dmm_stock_cache_<date>.json` (guarded by `_DAILY_CACHE_LOCK` + `os.replace`) so watchlist runs fetch shared ETFs and peers once per day.
- **Retry predicate (`_is_retryable_httpx_exc`):**
  - **Retryable:** `httpx.TimeoutException`, `httpx.TransportError`, and `httpx.HTTPStatusError` where `status_code in {408, 429, 500, 502, 503, 504}`.
  - **Non-retryable (fail fast on attempt 1):** `400`, `401`, `403`, `404`, and all other non-listed 4xx codes; `ValueError` raised by `max_bytes` overflow; JSON/HTML parsing failures.
- **Backoff policy (`_run_with_retry`):**
  - Production default: `retries = 3`, `wait_exponential_jitter(initial=0.5, max=4.0)`, `reraise=True`.
  - Test override: when `wait_max <= 0`, switches to `tenacity.wait_none()` so retry tests execute without sleeping.
- **Streaming byte bound (`read_bounded`):**
  - Requests execute via `active_client.stream(...)` and accumulate `resp.iter_bytes()`.
  - If `total > max_bytes`, `ValueError(f"response exceeded {max_bytes} bytes")` is raised immediately without buffering the rest of the body into memory (`TAURIC_MAX_BYTES = 1_500_000`; SEC EDGAR debt JSON `4_000_000`).
- **Session-cookie special case (FINRA TRACE):**
  - `monitor_ai_credit.py:fetch_finra_bond_spreads` uses a scoped `with httpx.Client(follow_redirects=True, http2=False, timeout=30.0) as client:` so the seed `GET` captures FINRA's `XSRF-TOKEN` cookie even when FINRA intentionally responds with HTTP `400` (no `raise_for_status()` on the seed request). All subsequent `trace_post` calls run inside the same context manager with `X-XSRF-TOKEN` attached and `resp.raise_for_status()` enforced.

### 3.3 Error Classification & Provenance Envelope Matrix

`classify_fetch_error(exc, style=...)` and `parse_tauric_http_error(exc, style=...)` accept **both** live `httpx.*` exceptions and legacy `urllib.error.*` exceptions used in unit tests:

| Input Exception | `style="standard"` (`stock`, `fedwatch`, `positioning`, `gpu-rent`) | `style="compact"` (`ai-credit`) | `retryable` |
| :--- | :--- | :--- | :---: |
| HTTP `429` | `"rate_limited (HTTP 429)"` | `"http_429"` | `True` |
| HTTP `500`–`599` | `"upstream_5xx (HTTP <code>)"` | `"http_<code>"` | `True` |
| HTTP `401` / `403` | `"auth_error (HTTP <code>)"` | `"http_<code>"` | `False` |
| HTTP `408` | `"http_error (HTTP 408)"` | `"http_408"` | `False` (std) / `True` (cmp) |
| Other HTTP `4xx` | `"http_error (HTTP <code>)"` | `"http_<code>"` | `False` |
| Timeout (`httpx.TimeoutException` / `TimeoutError`) | `"timeout"` | `"timeout"` | `True` |
| Transport / `URLError` | `"network_error (<detail>)"` | `"network_error"` (or `"timeout"` if timeout reason) | `True` |
| JSON / `ValueError` | `"malformed_payload (<Type>)"` | `"parse_error (<Type>)"` | `True` (std) / `False` (cmp) |
| XML (`ET.ParseError`) | `"malformed_payload (ParseError)"` | `"error (ParseError)"` *(falls through)* | `True` (std) / `True` (cmp) |
| `KeyError` | `"fetch_error (KeyError)"` | `"parse_error (KeyError)"` | `True` (std) / `False` (cmp) |
| Tauric JSON `{error: {code, retry}}` | `retry=="never"` → `(code, False)`; `later/soon/immediate/always` → `(f"{code} (HTTP {status})", True)` | `http_<code> (<err_code>)` honoring `never` / `immediate` / `backoff` / `later` | Per hint |

> **Known Classifier Mismatches (documented, not yet changed):** (1) `_classify_standard` marks HTTP `408` as `retryable=False` even though `RETRYABLE_STATUS_CODES` in `scripts/common/transport/http.py` retries `408`; (2) `ValueError` raised by `read_bounded` (`max_bytes` overflow) is not distinguished from payload parse errors, so `_classify_standard` labels it `malformed_payload (ValueError)` with `retryable=True` even though retrying an oversized response will fail identically; (3) `_classify_compact` omits `ET.ParseError`, so malformed XML falls through to `"error (ParseError)"` with `retryable=True`.
>
> **Provenance Table Normalization Note:** In `scripts/common/transport/feed_state.py`, `format_feed_provenance_rows` sets `badge` to `` `OK` `` / `` `DEGRADED` `` / `` `UNAVAILABLE` `` and displays `retryable` as `"—"` whenever `status == "ok"` (even if a caller passed `retryable=True`), otherwise `"yes"` / `"no"`. Rendered uniformly via [`scripts/templates/feed_provenance.md.j2`](../../scripts/templates/feed_provenance.md.j2) across FedWatch, GPU Rent, Positioning, AI Credit, and Stock monitors. Cybersecurity does not currently emit a Feed Provenance table.

### 3.4 Boundary Validation, HTML Parsing & Template Contracts

- **Pydantic v2 (`models.py`):**
  - `FeedState`: validates provenance dict fields (`extra="ignore"`).
  - `TauricErrorEnvelope` / `TauricErrorDetail`: parses Tauric HTTP error JSON strictly before fallback.
  - `WatchlistItem`: strips and uppercases `ticker`, rejects blank tickers, preserves extra watchlist metadata (`extra="allow"`).
  - `ReportIndexEntry`: enforces `extra="forbid"` and `issueNumber >= 0` for `data/reports/index.json`.
  - `GloomCdsSnapshot`: enforces `extra="forbid"` on parsed Gloom 5Y CDS prints (`date`, `spread_bp`, `change_bp`, `trades`).
- **BeautifulSoup4 (`html_parsers.py`):**
  - Parses with Python's built-in `"html.parser"` (no C `lxml` dependency).
  - Uses `" ".join(el.get_text().split())` — **not** `get_text(strip=True)` — so inline sibling nodes such as `<span>$4</span><span>.50</span> &amp; up` preserve exact spacing (`"$4.50 & up"`).
  - `extract_visible_text` decomposes `<script>`, `<style>`, and `<svg>` and inserts `\n` after block tags (`p`, `div`, `li`, `tr`, `h1`–`h4`) to preserve multi-line price regex compatibility.
- **Jinja2 (`templates.py` + `scripts/templates/`):**
  - Configured with `autoescape=False` (Markdown/SVG targets; XML escaping handled explicitly via `svg_escape`), `trim_blocks=True`, `lstrip_blocks=True`, `keep_trailing_newline=True`.
  - Current templates: [`svg_document.svg.j2`](../../scripts/templates/svg_document.svg.j2), [`feed_provenance.md.j2`](../../scripts/templates/feed_provenance.md.j2), [`gpu_rent_report.md.j2`](../../scripts/templates/gpu_rent_report.md.j2).

### 3.5 Loop B Normative Invariants

- **`INV-RT-1` (Bounded Retries, Zero Non-Retryable Waste):** Transient `408`/`429`/`5xx`/transport faults allow up to 3 total attempts (2 retries) with jitter via `stop_after_attempt(3)`; `400`/`401`/`403`/`404` fail on attempt 1.
- **`INV-RT-2` (Memory-Safe Streaming Caps):** Bounded endpoints stream via `iter_bytes()` and abort with `ValueError` once `total > max_bytes`.
- **`INV-RT-3` (Dual Exception Parity):** Error classifiers return identical semantics for both live `httpx.*` exceptions and legacy `urllib.error.*` test mocks.
- **`INV-RT-4` (Validated Data Boundaries):** `watchlist.json`, `data/reports/index.json`, `FeedState`, `TauricErrorEnvelope`, and Gloom CDS prints pass Pydantic v2 validation before downstream use/persistence.
- **`INV-RT-5` (Whitespace-Faithful DOM Extraction):** `html_parsers.py` collapses whitespace cleanly without stripping spaces around inline tags/entities.
- **`INV-RT-6` (Uniform Provenance Table):** FedWatch, GPU Rent, Positioning, AI Credit, and Stock emit the Feed Provenance table via `render_feed_provenance_markdown` and `feed_provenance.md.j2` (Cybersecurity currently omits a provenance table).

---

## 4. Loop C — Developer & CI Quality-Gate Loop

### 4.1 Trigger, Concurrency & Ordered Pipeline ([`.github/workflows/ci.yml`](../../.github/workflows/ci.yml))

- **Triggers:** Every `pull_request` and every `push` to `main` except changes solely under `data/**`, `playbooks/**`, or `docs/**`. *(Known gap: direct docs-only pushes to `main` bypass `architecture-and-docs` link and `docs/README.md` index checks; PRs remain covered.)*
- **Concurrency:** `group: ci-${{ github.ref }}`, `cancel-in-progress: true` so rapid pushes supersede stale runs.
- **Jobs:**
  - `python-and-web` (`ubuntu-latest`, `astral-sh/setup-uv@v5` cached Python `3.12`, Node `22`):
    1. `uv sync --frozen` (installs runtime + dev groups strictly matching `uv.lock`)
    2. `uv run python -m py_compile scripts/monitors/*.py scripts/monitors/*/*.py scripts/common/*.py scripts/common/*/*.py scripts/ops/*.py`
    3. `uv run ruff check scripts tests` (`select = ["E4", "E7", "E9", "F", "I", "B"]`, `target-version = "py312"`, `line-length = 120`, `E402` allowed only on standalone `sys.path`-guarded entrypoints)
    4. `uv run mypy scripts/common scripts/ops` *(shared/ops typing scope across all **38** files with `check_untyped_defs = true` and `warn_unused_ignores = true` — not full `--strict`; legacy multi-thousand-line monitor scripts are excluded from blocking `mypy` until incrementally annotated)*
    5. `uv run pytest -v` (`testpaths = ["tests/python"]`, `pythonpath = ["."]`)
    6. `python3 scripts/ops/verify_gates.py` *(invoked on **stock** system `python3`, proving the gate runner stays 100% stdlib-only)*
    7. `node --check web/server.js && node --check web/app.js && node tests/web/check_summary_contract.js && node tests/web/test_portfolio_reconciliation.js`

### 4.2 Ten Cross-Layer Gates in [`scripts/ops/verify_gates.py`](../../scripts/ops/verify_gates.py)

All 10 gates are registered as uniform `GateSpec(name, check)` entries invoked with a shared `GateContext(root, strict_reports)`. Any `FAIL` exits `1` and blocks CI; `WARN` never fails the run.

| Gate Key | What It Enforces | Key Mechanism |
| :--- | :--- | :--- |
| `coverage-boundary` | Every `monitor_*.py` (or a referenced `scripts/templates/*.j2` template) emits `### Coverage Boundary` **and** a test asserts it; published reports carry it (`WARN` when stale, `FAIL` with `--strict-reports`). | `BOUNDARY_SRC_RE`, `TEMPLATE_REF_RE`, `BOUNDARY_HEADING_RE` |
| `gitignore-csv` | Every `data/*.csv` referenced in workflows survives `.gitignore`. | `git check-ignore -q` |
| `svg-chain` | Workflow chart → `web/server.js` raw loader → `web/app.js` `formatInline` allowlist → `/api/...svg` route. | Cross-file regex trace |
| `workflows` | Single `22:00`–`22:45 UTC` cron on `daily-monitors-dag.yml`, HKT mirror across `MACRO_MONITORS` + `stockMonitors` in `web/server.js`, zero duplicate crons & required `workflow_dispatch:` on `*-daily-monitor.yml`, zero raw `pip install`, `[skip ci]` + `for attempt in` push-retry (inline or inside `.github/actions/commit-monitor-data/action.yml`). | YAML text scan + composite action lookup |
| `dependency-policy` | Every import in `scripts/**/*.py` is stdlib, `scripts.*`, or allowlisted in `pyproject.toml` `[project].dependencies` with `uv.lock` present; **`scripts/ops/verify_gates.py` itself is stdlib-only**; `web/package.json` has zero npm deps; no `Dockerfile`. | Stdlib `tomllib` + `DIST_TO_IMPORT` + `IMPORT_RE` |
| `secrets` | No hardcoded GitHub PAT, Google API key, Slack webhook, or Discord webhook in tracked files. | `SECRET_PATTERNS` across `git ls-files` |
| `skills-catalog` | Every `.agents/skills/*/SKILL.md` has valid frontmatter and is listed in `AGENTS.md` + `README.md`; no dangling skill refs. | `parse_frontmatter` |
| `brief-hubs` | Every id in `web/server.js` `hubDefs` corresponds to a published `data/reports/<id>.md`. | `hubDefs` regex vs `data/reports/*.md` |
| `agents-md` | Every repo path cited in backticks in `AGENTS.md` exists, and every verification command in Section 4 runs in `.github/workflows/ci.yml`. | Path existence + substring match vs `ci.yml` |
| `architecture-and-docs` | Layer 0 domain purity (`core_analysis/*.py` — zero forbidden external/system adapters `httpx`/`tenacity`/`bs4`/`jinja2`/`urllib`/`requests`/`subprocess`/`socket`/`http.client` or L1–L3 imports, zero provider tokens in filenames/identifiers/docstrings via `INV-CA-9`), Layer 1 inward rule (no outward `scripts.monitors` / `scripts.ops` imports), exhaustive `scripts/common/` module classification (`INV-CA-10`), relative link integrity across `docs/**/*.md` (fenced code blocks ignored), every `monitor_*.py` has `docs/specs/<slug>/*.md`, every `docs/architecture/*.md` & `docs/specs/**/*.md` linked from `docs/README.md`, zero stale stdlib-only claims in `docs/specs/`. | `ast.parse` (`_layer0_import_violations`, `_layer0_provider_token_violations`, `_layer1_import_violations`) + `FENCED_CODE_RE` + `MD_LINK_RE` + `STALE_STDLIB_CLAIM_RE` |

### 4.3 Dependency Allowlist Governance Procedure

To add or remove a Python dependency:
1. Decide **runtime** (`[project].dependencies`) vs. **dev-only** (`[dependency-groups].dev`). Prefer dev-only whenever daily crons do not import it.
2. Update `pyproject.toml` with a bounded version constraint. If the distribution name differs from its import name (e.g., `beautifulsoup4` → `bs4`), add the mapping to `DIST_TO_IMPORT` in `scripts/ops/verify_gates.py`.
3. Regenerate `uv.lock` via `uv lock && uv sync`. Commit **both** `pyproject.toml` and `uv.lock`.
4. Confirm `python3 scripts/ops/verify_gates.py` reports `[PASS] dependency-policy` and update `AGENTS.md` + `README.md` if the curated runtime list changed.
5. Never add third-party imports to `scripts/ops/verify_gates.py` or `web/package.json`, and never introduce a `Dockerfile` (Cloud Run Starter Tier `--no-build`).

### 4.4 Loop C Normative Invariants

- **`INV-CI-1` (Lockfile Parity):** Both local verification and CI run `uv sync --frozen` (and daily crons `--no-dev`); drift between `pyproject.toml` and `uv.lock` fails immediately.
- **`INV-CI-2` (Stdlib Gate Independence):** `scripts/ops/verify_gates.py` uses Python 3.12 stdlib only (`argparse`, `ast`, `collections.abc`, `dataclasses`, `pathlib`, `re`, `subprocess`, `sys`, `tomllib`) and runs under stock `python3`.
- **`INV-CI-3` (Allowlist Enforcement):** Any import under `scripts/**/*.py` outside stdlib / `scripts` / `[project].dependencies` fails `dependency-policy`.
- **`INV-CI-4` (Zero-Dep Web & Starter-Tier Guard):** `web/package.json` declares zero `dependencies`/`devDependencies`, and no tracked `Dockerfile` / `Dockerfile.*` exists.
- **`INV-CI-5` (Doc-to-CI Parity):** Every command listed in `AGENTS.md` Section 4 runs in `.github/workflows/ci.yml`, verified automatically by `gate_agents_md`.

---

## 5. Failure Mode & Effects Analysis (FMEA)

| Failure Mode | Trigger | Loop / Guard | Observed Behavior / Recovery |
| :--- | :--- | :--- | :--- |
| Transient upstream `429` / `503` / timeout | Rate limit or flaky vendor endpoint | Loop B (`http.py` + `tenacity`) | Up to 3 total attempts (2 retries) with `0.5s–4.0s` jitter; if exhausted, monitor catches exception, marks feed `retryable=True` in Provenance table, logs `[warn]`, and still publishes partial report. |
| Permanent `400` / `401` / `403` / `404` | Bad auth, missing resource (e.g., Tauric `not_published`) | Loop B (`_is_retryable_httpx_exc`, `parse_tauric_http_error`) | Fails fast on attempt 1 (zero wasted retries/quota), records `retryable=False` in Provenance table. |
| Oversized HTTP response | Upstream sends multi-MB payload / runaway stream | Loop B (`read_bounded`) | Aborts mid-stream once `total > max_bytes`, raises `ValueError` without exhausting runner RAM. |
| DAG overlaps manual dispatch (`git push` race) | `daily-monitors-dag.yml` and a manual `*-daily-monitor.yml` run concurrently (different concurrency groups) | Loop A (`commit-monitor-data`) | `git rebase --abort` + progressive sleep (`3/6/9/12s`, zero trailing sleep after attempt 5) + `git pull --rebase --no-tags origin main && git push`, up to 5 attempts. Resolves non-overlapping fast-forward/rebase races only; **a content conflict on the same history CSV aborts and fails identically on all 5 attempts**. |
| Push contention still fails after 5 attempts | Extended outage or manual branch lock | Loop A (`commit-monitor-data`) | Emits `::error::git push failed after 5 attempts` and exits `1` (workflow alert triggers manual `gh workflow run`). |
| Inline shell interpolation of dispatch inputs | Manual `workflow_dispatch` on `daily-monitors-dag.yml` receives `monitor` / `ticker` inputs | Loop A (`daily-monitors-dag.yml`) | Mitigated: inputs are passed via `env:` (`INPUT_MONITOR`, `INPUT_TICKER`) and double-quoted in `run:` rather than interpolated with `${{ }}`. |
| `pyproject.toml` modified without `uv lock` | Developer edits deps manually | Loop A & Loop C (`uv sync --frozen`) | Fails immediately before running monitors or tests. |
| Unapproved import added in `scripts/` | Agent or PR adds e.g. `import pandas` | Loop C (`gate_dependency_policy`) | Blocks merge with explicit `unapproved import` error. |
| Non-stdlib import added to `verify_gates.py` | Accidental helper import in gate script | Loop C (`gate_dependency_policy` + stock `python3`) | Fails both static import check and stock `python3` execution in CI. |
| Malformed `data/watchlist.json` entry | Empty ticker or invalid JSON edited via UI | Loop A (`run_stocks_watchlist.py` + `WatchlistItem`) | Raises Pydantic `ValidationError` before launching `monitor_stock.run_stock_monitor` or commenting on Issues. |
| FINRA TRACE omits `XSRF-TOKEN` cookie | Upstream anti-bot or API change | Loop B (`monitor_ai_credit.py`) | Raises explicit `RuntimeError("FINRA TRACE did not issue XSRF-TOKEN cookie")`; `monitor_ai_credit.py` degrades bond section gracefully via caller `try/except`. |
| Jinja2 or monitor edit breaks dashboard regex | Changed heading/metric format | Loop C (`tests/web/check_summary_contract.js`) | Executes the **real** `extractSummaryMetrics` sliced from `web/server.js` against `data/reports/*.md` and fails CI. |

---

## 6. Verification Traceability Matrix & Peer-Review Checklist

### 6.1 Invariant → Test / Gate Mapping

| Invariant(s) | Automated Verification |
| :--- | :--- |
| `INV-WF-1`, `INV-WF-2`, `INV-WF-3`, `INV-WF-4` | [`gate_workflows`](../../scripts/ops/verify_gates.py) + `test_workflow_gate_dag_mode_accepts_good_and_flags_duplicate_cron_or_drift`, `test_workflow_gate_flags_missing_dag_slot_retry_and_skipci`, `test_workflow_gate_validates_composite_action`, `test_repo_workflows_pass_against_real_tree` in [`tests/python/test_verify_gates.py`](../../tests/python/test_verify_gates.py) + `test_run_daily_dag_orchestrator` in [`tests/python/test_common.py`](../../tests/python/test_common.py) |
| `INV-WF-5`, `INV-WF-6` | `gate_gitignore_csv`, `gate_svg_chain` in [`scripts/ops/verify_gates.py`](../../scripts/ops/verify_gates.py) + `test_wave1_workflow_cron_and_gitignore_contract` in [`tests/python/monitors/test_monitor_stock_institutional.py`](../../tests/python/monitors/test_monitor_stock_institutional.py) |
| `INV-RT-1`, `INV-RT-2` | `test_httpx_retry_and_max_bytes_and_webhook_with_respx`, `test_is_http_auth_or_blocked_and_run_parallel` in [`tests/python/test_common.py`](../../tests/python/test_common.py) + `test_finviz_403_short_circuit_and_etf_cache` in [`tests/python/monitors/test_monitor_stock_institutional.py`](../../tests/python/monitors/test_monitor_stock_institutional.py) |
| `INV-RT-3` | `test_classify_fetch_error_urllib_and_httpx`, `test_parse_tauric_http_error_styles` in [`tests/python/test_common.py`](../../tests/python/test_common.py) |
| `INV-RT-4` | `test_clean_text_and_make_feed_state`, `test_pydantic_models` in [`tests/python/test_common.py`](../../tests/python/test_common.py) |
| `INV-RT-5` | `test_html_parsers_beautifulsoup` in [`tests/python/test_common.py`](../../tests/python/test_common.py) (covers inline `<span>$4</span><span>.50</span> &amp; up`) |
| `INV-RT-6` | `test_format_and_render_feed_provenance_markdown`, `test_svg_and_gpu_rent_jinja2_templates` in [`tests/python/test_common.py`](../../tests/python/test_common.py) |
| `INV-CI-1` | `uv sync --frozen` in [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml) + `test_dependency_policy_gate` (`uv.lock` missing) |
| `INV-CI-2`, `INV-CI-3`, `INV-CI-4` | `gate_dependency_policy` + `test_dependency_policy_gate` in [`tests/python/test_verify_gates.py`](../../tests/python/test_verify_gates.py) |
| `INV-CI-5` | `gate_agents_md` + `test_agents_md_gate_flags_missing_path_and_command_not_in_ci` in [`tests/python/test_verify_gates.py`](../../tests/python/test_verify_gates.py) |
| `INV-CA-1..10` | `gate_architecture_and_docs` + `test_architecture_and_docs_gate` + `test_layer0_provider_tokens_extra_imports_and_unclassified_module` + `test_gates_uniform_spec_and_run_clean` + `test_repo_workflows_pass_against_real_tree` in [`tests/python/test_verify_gates.py`](../../tests/python/test_verify_gates.py) + [`tests/python/test_layer0_parity.py`](../../tests/python/test_layer0_parity.py) + `test_time_utils_dst_and_age`, `test_parsing_helpers`, `test_analytics_helpers`, `test_publish_report_fresh_update_and_corrupt_recovery`, `test_run_stocks_watchlist_helpers`, `test_protocols_and_hysteresis_replay`, `test_concurrency_collect_feeds_parallel`, `test_tauric_client_dip_injection`, `test_rss_finviz_csv_snapshot_and_monitor_io`, `test_dag_custom_stage_ocp_and_github_issue_tracker` in [`tests/python/test_common.py`](../../tests/python/test_common.py) |

### 6.2 Peer-Review Sign-Off Checklist

- [ ] **Retry / failure semantics:** Confirm `{408, 429, 500, 502, 503, 504}` and transport errors retry, while `401`/`403`/`404` fail immediately without burning quota.
- [ ] **FINRA TRACE session scope:** Confirm all `trace_post(...)` calls execute inside the `with httpx.Client(...)` block that captured `XSRF-TOKEN`.
- [ ] **Push-retry safety:** Confirm `commit-monitor-data/action.yml` enforces `[skip ci]`, skips missing paths, runs `git rebase --abort` on contention, and fails loudly after 5 attempts.
- [ ] **Allowlist boundary:** Confirm `pyproject.toml` lists only the 5 approved runtime packages (`httpx`, `tenacity`, `pydantic`, `beautifulsoup4`, `jinja2`), `verify_gates.py` runs under stock `python3`, `web/package.json` stays zero-dep, and no `Dockerfile` was added.
- [ ] **Contract & privacy parity:** Confirm `tests/web/check_summary_contract.js` passes against live `data/reports/*.md`, `data/` and `web/` were not hand-edited, and IBKR CSV analysis remains 100% client-side.
- [ ] **Clean Architecture & Docs:** Confirm `python3 scripts/ops/verify_gates.py` reports **10/10 gates clean** including `architecture-and-docs` (AST Layer 0 + Layer 1 purity, doc links, monitor→spec coverage, `docs/README.md` indexing, stale stdlib-only claim checks).
- [ ] **DAG CSV dependency parity:** Confirm the wave comments in `scripts/ops/run_daily_dag.py` and the §2.1 table match actual upstream CSV reads across `scripts/monitors/` (including cross-day feedback edges such as `ai-credit-history.csv` → `fedwatch`).
- [ ] **Known deferred item (documented for reviewers):** `mypy` currently gates `scripts/common` and `scripts/ops` (**27 files**, 0 errors, `check_untyped_defs = true`); expanding `mypy` to the 6 legacy `scripts/monitors/monitor_*.py` scripts is intentionally deferred to avoid unrelated refactors of existing analytics code.
