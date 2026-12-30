# Clean Architecture & Code Standards Specification

**Document Version:** `1.4`  
**Effective Date:** `2026-12-30`  
**Status:** Normative architecture & coding standard for `scripts/` (`common/`, `monitors/`, `ops/`, `templates/`)  
**Companion Architecture Spec:** [`workflow-loops-and-architecture-spec.md`](./workflow-loops-and-architecture-spec.md)  
**Verified By:** [`scripts/ops/verify_gates.py`](../../scripts/ops/verify_gates.py) (`architecture-and-docs`, `dependency-policy`), [`tests/python/test_common.py`](../../tests/python/test_common.py), [`tests/python/test_layer0_parity.py`](../../tests/python/test_layer0_parity.py), [`tests/python/test_verify_gates.py`](../../tests/python/test_verify_gates.py), `tests/python/monitors/test_monitor_*.py`

---

## 1. Layered Architecture with Selective Ports (4 Layers)

The Python codebase under `scripts/` follows a **layered architecture with selective ports** and an **inward-pointing dependency rule** (pragmatic rather than strict textbook hexagonal/clean architecture: Layer 2 monitors still hold domain calculations alongside feed orchestration and thin transport bindings). Inner layers contain pure, **provider-independent** analysis, schemas, and domain policies with zero network, scraping, or templating imports; outer layers adapt external providers, filesystem persistence, CLI entrypoints, and CI orchestration.

```mermaid
flowchart TB
    subgraph L3["Layer 3 — Ops & CI Entrypoints (scripts/ops/)"]
        OPS0["protocols.py (IssueTracker, ReportPublisher, MonitorStage)"]
        OPS1["publish_report.py"]
        OPS2["github_issues.py (GitHubIssueTracker)"]
        OPS3["run_stocks_watchlist.py (StockMonitorRunner)"]
        OPS4["run_daily_dag.py (DagExecutionContext + MonitorStage)"]
        OPS5["verify_gates.py (stdlib only, GateSpec)"]
    end

    subgraph L2["Layer 2 — Monitor Application Services (scripts/monitors/)"]
        M1["monitor_gpu_rent.py"]
        M2["monitor_fedwatch.py"]
        M3["monitor_ai_credit.py"]
        M4["monitor_positioning.py"]
        M5["monitor_cybersecurity.py"]
        M6["monitor_stock.py"]
        MSUB["<name>/*.py subpackages (*Deps injection)"]
    end

    subgraph L1["Layer 1 — Infrastructure & Presentation Adapters (scripts/common/ + templates/)"]
        A1["http.py (httpx + tenacity)"]
        A2["concurrency.py (run_parallel, collect_feeds_parallel)"]
        A3["tauric.py / tauric_ports.py / tauric_schemas.py"]
        A4["tauric_rate_limit.py (flock limiter & stats)"]
        A5["tauric_cache.py (positive & terminal-404 cache)"]
        A6["tauric_feeds.py (shared Tauric datasets)"]
        A7["gloom.py & ohlcv_adapters.py (vendor/raw adapters)"]
        A8["errors.py & feed_state.py (provenance table)"]
        A9["html_parsers.py (BeautifulSoup4)"]
        A10["finviz.py & rss.py (screener & RSS adapters)"]
        A11["csv_history.py (CSV I/O, snapshots & WoW)"]
        A12["monitor_io.py (output & safe webhook)"]
        A13["svg.py & templates.py (Jinja2)"]
        TPL["scripts/templates/*.j2"]
    end

    subgraph L0["Layer 0 — Pure Provider-Neutral Domain Core (scripts/common/, zero I/O)"]
        D1["models.py (FeedState, WatchlistItem, ReportIndexEntry)"]
        D2["protocols.py (HysteresisPolicy)"]
        D3["time_utils.py (HKT & DST US Eastern)"]
        D4["parsing.py (clean_text, finite parse_float)"]
        D5["analytics.py (hysteresis policy evaluation)"]
        D6["core_analysis/ (stats, move, credit_oas, ohlcv, cds)"]
    end

    L3 --> L2
    L3 --> L1
    L3 --> L0
    L2 --> L1
    L2 --> L0
    L1 --> L0
    A13 --> TPL
```

> **Inward & Provider-Neutrality Rules (Enforced by AST Gate):** Layer 0 modules (`models.py`, `time_utils.py`, `parsing.py`, `analytics.py`, `protocols.py`, and `scripts/common/core_analysis/*.py`) **MUST NOT** import `httpx`, `tenacity`, `bs4`, `jinja2`, `urllib`, `requests`, `subprocess`, `socket`, `http.client`, any Layer 1 adapter module, `scripts.monitors`, or `scripts.ops` (`_layer0_import_violations`), and **MUST NOT** contain provider tokens in module names, identifiers, or docstrings (`_layer0_provider_token_violations`, `INV-CA-9`). All Layer 1 adapter modules **MUST NOT** import outward into `scripts.monitors` or `scripts.ops` (`_layer1_import_violations`, absolute or relative), and every `scripts/common/**/*.py` file (except root `__init__.py`) **MUST** be explicitly classified (`INV-CA-10`). Checked automatically on every run of `python3 scripts/ops/verify_gates.py` via `ast.parse`.

### 1.1 Provider-Neutral Layer 0 per Data Kind (Option A — Enforced Standard)

As additional data kinds and distributors are onboarded, **Layer 0 stays completely independent of data providers**:

1. **Per-kind analysis modules (`scripts/common/core_analysis/`):** Each data kind gets a cohesive, provider-free module holding canonical typed inputs, summary math, series identifier constant, and regime cutoffs/enum:
   - [`scripts/common/core_analysis/__init__.py`](../../scripts/common/core_analysis/__init__.py) — docstring-only package marker (no eager imports).
   - [`scripts/common/core_analysis/stats.py`](../../scripts/common/core_analysis/stats.py) — generic pure time-series helpers (`calendar_delta`, `compute_percentile`, `rms_annualized_vol`, `history_has_recent_values`).
   - [`scripts/common/core_analysis/move.py`](../../scripts/common/core_analysis/move.py) — `MOVE_SERIES_ID = "ice_bofa_move"`, `MoveObservation`, `MoveRegime` (`CONTAINED` `<85` · `MODERATE` `85–100` · `ELEVATED` `100–120` · `ACUTE` `≥120`), `classify_move_regime`, `MoveSummary`, `summarize_move`.
   - [`scripts/common/core_analysis/credit_oas.py`](../../scripts/common/core_analysis/credit_oas.py) — `CREDIT_OAS_SERIES_PREFIX = "ice_bofa_oas"`, `CreditLadder` (always bps), `compute_ladder_spreads(ladder, decimals)`, `CreditRegime` (`TAIL_DECOMPRESSION` · `BROAD_HY_WIDENING` · `ORDERLY`), `classify_credit_regime`.
   - [`scripts/common/core_analysis/ohlcv.py`](../../scripts/common/core_analysis/ohlcv.py) — typed `OhlcvBar` and `compute_ohlcv_core(bars, *, rv_decimals)`.
   - [`scripts/common/core_analysis/cds.py`](../../scripts/common/core_analysis/cds.py) — provider-neutral `CdsObservation`.
2. **Option A — Cutoffs vs. Narrative Ownership:** Layer 0 owns numeric regime **cutoffs** and returns a canonical regime enum. Layer 2 monitors map each enum member to monitor-specific Markdown narrative wording; monitors **MUST NOT** re-encode regime cutoff ladders inline once a kind is migrated.
3. **Per-provider Layer 1 adapters:** Payload parsing, field naming, unit conversions (e.g. `% pts × 100 → bps`), string token cleanup (`"$"`, `"%"`, `","`), `"series:"` prefix stripping, error envelopes, and transport ports live in Layer 1 ([`tauric_feeds.py`](../../scripts/common/tauric_feeds.py), [`tauric_schemas.py`](../../scripts/common/tauric_schemas.py), [`tauric_ports.py`](../../scripts/common/tauric_ports.py), [`gloom.py`](../../scripts/common/gloom.py), [`ohlcv_adapters.py`](../../scripts/common/ohlcv_adapters.py), etc.).
4. **Distributor vs. Proxy Rule:** Automatic fallback is permitted **only** across distributors of the **same canonical `series_id`** (e.g. two vendors serving the ICE BofA MOVE Index). Market proxies (e.g. `TLT` realized vol used in place of `MOVE`) **MUST** remain explicit, separately labelled fallbacks in Layer 2 — never disguised as the same series inside Layer 1.
5. **Open Analysis Decision (D3 — intentionally deferred):** Two different `MOVE` 1W change definitions coexist today and are preserved verbatim as separate named fields (`chg_1w_bars` = 5-bar delta rounded 2 dp in `fedwatch`/`positioning`; `chg_1w_calendar` = 5–10-day calendar window rounded 1 dp in `ai-credit`) until an explicit analysis review unifies them.
6. **Clean Layer Boundaries for Non-Domain Ports & Schemas:** `TauricErrorDetail` / `TauricErrorEnvelope` live in [`scripts/common/tauric_schemas.py`](../../scripts/common/tauric_schemas.py) (L1), `TauricRateLimiter` / `TauricResponseCache` live in [`scripts/common/tauric_ports.py`](../../scripts/common/tauric_ports.py) (L1), `IssueTracker` / `ReportPublisher` / `MonitorStage` live in [`scripts/ops/protocols.py`](../../scripts/ops/protocols.py) (L3, typing `MonitorStage.run(wave, ctx: DagExecutionContext)` under `TYPE_CHECKING`), and `GloomCdsSnapshot` lives in [`scripts/common/gloom.py`](../../scripts/common/gloom.py) (L1) converting to L0 `CdsObservation`. `HysteresisPolicy` stays in Layer 0 [`protocols.py`](../../scripts/common/protocols.py).

---

## 2. Module Ownership & Allowed-Dependency Matrix

| Layer | Module | Primary Responsibility | Allowed Dependencies | Forbidden Dependencies |
| :-: | :--- | :--- | :--- | :--- |
| **L0** | [`scripts/common/core_analysis/stats.py`](../../scripts/common/core_analysis/stats.py) | Provider-neutral `compute_percentile`, `rms_annualized_vol`, `calendar_delta`, `history_has_recent_values` | stdlib (`datetime`, `math`, `collections.abc`), L0 (`parsing`) | L1, L2, L3, third-party |
| **L0** | [`scripts/common/core_analysis/move.py`](../../scripts/common/core_analysis/move.py) | `MOVE_SERIES_ID`, `MoveObservation`, `MoveRegime` (`CONTAINED`/`MODERATE`/`ELEVATED`/`ACUTE`), cutoffs (`85`/`100`/`120`), `classify_move_regime`, `MoveSummary` (`chg_1w_bars` + `chg_1w_calendar`), `summarize_move` | stdlib, `core_analysis.stats` | L1, L2, L3, third-party |
| **L0** | [`scripts/common/core_analysis/credit_oas.py`](../../scripts/common/core_analysis/credit_oas.py) | `CREDIT_OAS_SERIES_PREFIX`, `CreditLadder` (bps), `CreditLadderSpreads`, `compute_ladder_spreads`, `CreditRegime` (`ORDERLY`/`BROAD_HY_WIDENING`/`TAIL_DECOMPRESSION`), `classify_credit_regime` | stdlib (`collections.abc`, `dataclasses`, `enum`) | L1, L2, L3, third-party |
| **L0** | [`scripts/common/core_analysis/ohlcv.py`](../../scripts/common/core_analysis/ohlcv.py) | Frozen `OhlcvBar` and pure `compute_ohlcv_core(bars: Sequence[OhlcvBar], *, rv_decimals=...)` (log returns, RMS RV, overnight gap share) | stdlib (`math`, `dataclasses`, `collections.abc`), `core_analysis.stats` | L1, L2, L3, third-party |
| **L0** | [`scripts/common/core_analysis/cds.py`](../../scripts/common/core_analysis/cds.py) | Provider-neutral frozen `CdsObservation(date, spread_bp, change_bp, trades)` | stdlib (`dataclasses`) | L1, L2, L3, third-party |
| **L0** | [`scripts/common/models.py`](../../scripts/common/models.py) | Provider-neutral Pydantic v2 boundary schemas (`FeedState`, `WatchlistItem`, `ReportIndexEntry`) | stdlib, `pydantic` | L1, L2, L3, `httpx`, `tenacity`, `bs4`, `jinja2`, `urllib`, `requests` |
| **L0** | [`scripts/common/protocols.py`](../../scripts/common/protocols.py) | Provider-neutral frozen domain policy (`HysteresisPolicy`) | stdlib (`collections.abc`, `dataclasses`) | L1, L2, L3, third-party |
| **L0** | [`scripts/common/time_utils.py`](../../scripts/common/time_utils.py) | `HKT` (`UTC+8`), DST-aware `us_market_date` (`ZoneInfo("America/New_York")` w/ `UTC-5` fallback), `format_hkt_timestamp`, `iso_date_age_days(clamp_non_negative=...)` | stdlib (`datetime`, `zoneinfo`) | L1, L2, L3, third-party |
| **L0** | [`scripts/common/parsing.py`](../../scripts/common/parsing.py) | `clean_text`, finite-guarded `parse_float` (`strip_tokens`, `regex_extract`), `safe_median`, `fmt_num` | stdlib (`math`, `re`, `statistics`) | L1, L2, L3, third-party |
| **L0** | [`scripts/common/analytics.py`](../../scripts/common/analytics.py) | `evaluate_hysteresis`, `replay_hysteresis_note`; re-exports `compute_percentile`, `rms_annualized_vol` | stdlib, `core_analysis.stats`, `scripts.common.parsing`, `scripts.common.protocols` | L1, L2, L3, third-party |
| **L1** | [`scripts/common/errors.py`](../../scripts/common/errors.py) | `ErrorStyle`, OCP `_STYLE_HANDLERS` (`_classify_standard` / `_classify_compact`), `classify_fetch_error`, `is_http_auth_or_blocked` for `httpx.*` and legacy `urllib.error.*` | stdlib, `httpx` | L2, L3 |
| **L1** | [`scripts/common/http.py`](../../scripts/common/http.py) | Pooled `httpx.Client`, `tenacity` jitter retry loop, exported `read_bounded` (reads error body before `raise_for_status()`), `send_webhook`; re-exports `run_parallel` | stdlib, `httpx`, `tenacity`, `concurrency` | L2, L3 |
| **L1** | [`scripts/common/concurrency.py`](../../scripts/common/concurrency.py) | Bounded `run_parallel` executor and `collect_feeds_parallel` (isolated per-worker `feed_states` merged in deterministic input key order) | stdlib (`concurrent.futures`, `typing`) | L2, L3 |
| **L1** | [`scripts/common/tauric_schemas.py`](../../scripts/common/tauric_schemas.py) | Pydantic v2 Tauric error envelope schemas (`TauricErrorDetail`, `TauricErrorEnvelope`) | stdlib, `pydantic` | L2, L3 |
| **L1** | [`scripts/common/tauric_ports.py`](../../scripts/common/tauric_ports.py) | `@runtime_checkable` Tauric transport ports (`TauricRateLimiter`, `TauricResponseCache`) | stdlib only | L2, L3 |
| **L1** | [`scripts/common/tauric_rate_limit.py`](../../scripts/common/tauric_rate_limit.py) | `TAURIC_RATE_LIMIT_MAX_CALLS = 55`, `TAURIC_RATE_LIMIT_WINDOW_SEC = 62.0`, `FileBackedTauricRateLimiter` (thread + POSIX `flock`), run-stats telemetry (`reset_tauric_rate_state`, `reset_tauric_run_stats`, `get_tauric_run_stats`, `format_tauric_run_stats`) | stdlib only | L2, L3 |
| **L1** | [`scripts/common/tauric_cache.py`](../../scripts/common/tauric_cache.py) | `TAURIC_DEFAULT_CACHE_TTL_SEC = 1800.0`, `TAURIC_NEG_CACHE_MAX_BYTES = 4096`, `canonicalize_tauric_cache_key`, `extract_tauric_error_envelope`, atomic `FileTauricCache` (positive + terminal-404 `retry == "never"` negative cache) | stdlib (`urllib.parse`), `pydantic`, L0 (`parsing`), L1 (`tauric_schemas`) | L2, L3 |
| **L1** | [`scripts/common/tauric.py`](../../scripts/common/tauric.py) | `TAURIC_BASE_URL`, `TAURIC_MAX_BYTES = 1_500_000`, `TauricRequestConfig`, DIP-compliant `TauricClient` (injectable `client`, `rate_limiter`, `response_cache`), `tauric_http_get`, `tauric_http_post`, `parse_tauric_http_error`, lazy forwarding `fetch_tauric_move_series` | stdlib (`urllib.error`), `httpx`, L1 (`http`, `errors`, `tauric_ports`, `tauric_rate_limit`, `tauric_cache`, `tauric_feeds`) | L2, L3 |
| **L1** | [`scripts/common/tauric_feeds.py`](../../scripts/common/tauric_feeds.py) | Shared Tauric dataset adapters & helpers: `tauric_move_observations`, `parse_tauric_move_bars`, `fetch_tauric_move_series`, `tauric_credit_ladder`, `parse_tauric_credit_ladder`, `fetch_tauric_ohlcv_series(limit=260)`, `extract_options_breakdown_totals` + 2-RTT `fetch_tauric_options_bundle`, `fetch_tauric_credit_ladder` (`parse_tauric_oas_observations`, `history_has_recent_oas`, `series_calendar_delta`, `TAURIC_OAS_HISTORY_COLS`), `fetch_tauric_security_enrichment` | stdlib (`urllib.parse`), L0 (`core_analysis.credit_oas`, `core_analysis.move`, `core_analysis.stats`, `parsing`), `concurrency`, `feed_state`, `tauric` | L2, L3 |
| **L1** | [`scripts/common/gloom.py`](../../scripts/common/gloom.py) | Gloom Data 5Y CDS schema & adapter (`GloomCdsSnapshot` with `.to_observation() -> CdsObservation`) | stdlib, `pydantic`, L0 (`core_analysis.cds`) | L2, L3 |
| **L1** | [`scripts/common/ohlcv_adapters.py`](../../scripts/common/ohlcv_adapters.py) | Vendor-neutral OHLCV ingestion adapter `coerce_ohlcv_bars(raw)` (`$`, `%`, `,` string cleanup, stable sort, first-seen dedup -> `list[OhlcvBar]`) | stdlib, L0 (`core_analysis.ohlcv`, `parsing`) | L2, L3 |
| **L1** | [`scripts/common/feed_state.py`](../../scripts/common/feed_state.py) | `make_feed_state`, `format_feed_status_badge`, `format_feed_provenance_rows`, `render_feed_provenance_markdown`; re-exports `clean_text`, `classify_fetch_error` | L0 (`models`, `parsing`), `errors`, `templates` *(pydantic transitive via `models`)* | L2, L3 |
| **L1** | [`scripts/common/csv_history.py`](../../scripts/common/csv_history.py) | `Sequence`/`Mapping`-typed `write_csv_rows`, `upsert_csv_rows`, `load_csv_by_date`, `load_dated_csv_rows`, `find_prior_csv_value`, `load_latest_csv_snapshot` (staleness guard, sparse fallbacks, WoW deltas) | L0 (`parsing`, `time_utils`) | L2, L3 |
| **L1** | [`scripts/common/html_parsers.py`](../../scripts/common/html_parsers.py) | BeautifulSoup4 HTML table, visible-text, Finviz snapshot/screener, and JSON-LD extractors (`"html.parser"`) | stdlib, `bs4` | L2, L3 |
| **L1** | [`scripts/common/finviz.py`](../../scripts/common/finviz.py) | `build_finviz_screener_url` and `fetch_finviz_screener_views` (injectable `fetch_html`, `sleep_fn`, `on_error`, 401/403 fail-fast, dash strip) | `errors`, `html_parsers` | L2, L3 |
| **L1** | [`scripts/common/rss.py`](../../scripts/common/rss.py) | `RssEntry`, `build_google_news_rss_url`, `parse_rss_feed` (UTC RFC-2822 dates, optional HTML unescape & source-suffix strip) | stdlib (`datetime`, `email.utils`, `html`, `urllib.parse`, `xml.etree.ElementTree`) | L2, L3 |
| **L1** | [`scripts/common/monitor_io.py`](../../scripts/common/monitor_io.py) | `emit_report_output` (UTF-8 file write or stdout) and `dispatch_webhook_safe` (fault-isolated sender injection) | `http` | L2, L3 |
| **L1** | [`scripts/common/templates.py`](../../scripts/common/templates.py) | Cached `jinja2.Environment` rooted at `scripts/templates/` and `render_template(...)` | stdlib, `jinja2` | L2, L3 |
| **L1** | [`scripts/common/svg.py`](../../scripts/common/svg.py) | `svg_escape` and `render_svg_document(..., background="#0f172a"\|None, stroke="", extra_attrs="")` | L1 (`templates`) | L2, L3 |
| **L2** | `scripts/monitors/monitor_*.py` & `scripts/monitors/<name>/*.py` | Domain orchestration, frozen `*Config`/`*ReportContext`/`*Deps`/`CreditScorecardInputs`/`StockSnapshotContext` dataclasses, `collect_feeds_parallel`, `replay_hysteresis_note`, monitor-local scoring & narrative mapping, `_render_*` builders, thin `main()` via `emit_report_output` | L0, L1, approved `pyproject.toml` deps | Cross-monitor runtime imports |
| **L3** | [`scripts/ops/protocols.py`](../../scripts/ops/protocols.py) | `@runtime_checkable` ops orchestration protocols (`IssueTracker`, `ReportPublisher`, `MonitorStage` typed with `DagExecutionContext`/`MonitorRunResult` under `TYPE_CHECKING`) | stdlib only | L2 |
| **L3** | [`scripts/ops/publish_report.py`](../../scripts/ops/publish_report.py) | `publish_report(...) -> ReportIndexEntry`, corrupt `index.json` recovery with `[warn]` to `sys.stderr`, thin `main(argv)` | L0 (`models`) | L2 |
| **L3** | [`scripts/ops/github_issues.py`](../../scripts/ops/github_issues.py) | `load_open_issues_map`, thread-safe `GitHubIssueTracker` (implements `IssueTracker`), `make_cached_issue_resolver`, `append_step_summary` | stdlib (`json`, `subprocess`, `threading`, `pathlib`) | L2 |
| **L3** | [`scripts/ops/run_daily_dag.py`](../../scripts/ops/run_daily_dag.py) | Unified 5-wave DAG runner (`DagExecutionContext`, `MacroMonitorStage`, `StocksWatchlistStage`, `build_stage_registry`, polymorphic `run_dag(..., stages=...)`); prints `format_tauric_run_stats()` | L1 (`concurrency`, `tauric`), L3 (`protocols`, `github_issues`, `publish_report`, `run_stocks_watchlist`), subprocess for macro monitors | Direct in-process import of `monitor_*` |
| **L3** | [`scripts/ops/run_stocks_watchlist.py`](../../scripts/ops/run_stocks_watchlist.py) | `load_watchlist`, `select_watchlist_targets`, `build_stock_monitor_env`, injectable `StockMonitorRunner = Callable[..., str]` (defaulting to lazy `importlib.import_module("scripts.monitors.monitor_stock").run_stock_monitor` to reuse the pooled `httpx.Client` across tickers), `run_ticker_pipeline`, thin `main(argv)` | L0 (`models`), L3 (`protocols`, `github_issues`, `publish_report`), lazy `importlib` seam for `monitor_stock` | Hard-coupled top-level import of `monitor_stock` |
| **L3** | [`scripts/ops/verify_gates.py`](../../scripts/ops/verify_gates.py) | Cross-layer CI gate runner (**10 uniform `GateSpec` gates**, including AST Layer 0 + Layer 1 purity & doc hygiene) | **Python 3.12 stdlib only** | All third-party packages & `scripts.common` |

All shared L0/L1 symbols are also re-exported from [`scripts/common/__init__.py`](../../scripts/common/__init__.py) for convenient import discovery (L3 ops protocols live strictly in [`scripts/ops/protocols.py`](../../scripts/ops/protocols.py)).

---

## 3. Clean Code & SOLID Principles Standards Across `scripts/`

### 3.1 SOLID Principles Compliance Matrix

| Principle | How Applied in `scripts/` | Primary Evidence |
| :--- | :--- | :--- |
| **S — Single Responsibility** | Transport, pacing, caching, concurrency, RSS, Finviz multi-view fetch, report/webhook I/O, and GitHub Issue tracking each live in a single focused module; oversized monitor functions are decomposed into cohesive builders (`evaluate_credit_scorecard` 5 pillar helpers, `_render_stock_snapshot_table` 5 row builders, `_render_stock_peer_table` / `_render_stock_cross_monitor_section`). | `tauric_rate_limit.py`, `tauric_cache.py`, `concurrency.py`, `rss.py`, `finviz.py`, `monitor_io.py`, `github_issues.py`, `monitor_ai_credit.py`, `monitor_stock.py` |
| **O — Open / Closed** | New error styles, DAG stages, CI gates, and monitor hysteresis scales register declaratively without editing core dispatch loops. | `ErrorStyle` / `_STYLE_HANDLERS` in `errors.py`, `MonitorStage` registry in `run_daily_dag.py`, `GateSpec` tuple in `verify_gates.py`, `HysteresisPolicy` + `replay_hysteresis_note` in `analytics.py` |
| **L — Liskov Substitution** | Shared persistence and orchestration contracts accept covariant `Sequence`/`Mapping` inputs and uniform call signatures so stubs and production implementations are drop-in interchangeable. | `Sequence[str]` / `Sequence[Mapping[str, Any]]` in `csv_history.py`, uniform `GateSpec.check(GateContext)`, uniform `MonitorStage.run(wave, ctx)` |
| **I — Interface Segregation** | Wide implicit module coupling is replaced with narrow `@runtime_checkable` protocols in their owning layer (`tauric_ports.py` in L1, `scripts/ops/protocols.py` in L3) and cohesive frozen parameter objects (`*Config`, `*ReportContext`, `*Deps`, `CreditScorecardInputs`, `StockSnapshotContext`) so callers depend only on what they use. | `scripts/common/tauric_ports.py` (`TauricRateLimiter`, `TauricResponseCache`), `scripts/ops/protocols.py` (`IssueTracker`, `ReportPublisher`, `MonitorStage`), monitor config/context dataclasses |
| **D — Dependency Inversion** | High-level clients, fetchers, and orchestrators depend on protocols/callables rather than concrete globals, disk paths, or `subprocess`. | `TauricClient` injecting `TauricRateLimiter` / `TauricResponseCache`, `fetch_finviz_screener_views` injecting `fetch_html` / `sleep_fn`, `DagExecutionContext` injecting `IssueTracker` / `ReportPublisher`, `run_stocks_watchlist` injecting `StockMonitorRunner` |

### 3.2 Cross-Cutting Clean Code Practices

1. **Single-Responsibility Decomposition:**
   - Oversized `build_markdown()` functions across `monitor_fedwatch.py`, `monitor_cybersecurity.py`, `monitor_positioning.py`, `monitor_ai_credit.py`, and `monitor_stock.py` pass frozen `*ReportContext` / `StockSnapshotContext` objects into focused `_render_*` builders (and `CreditScorecardInputs` into 5 pillar helpers inside `evaluate_credit_scorecard`), while `monitor_gpu_rent.py` feeds structured builders into [`gpu_rent_report.md.j2`](../../scripts/templates/gpu_rent_report.md.j2).
   - Cohesive fetch/render modules live in per-monitor subpackages (`scripts/monitors/{ai_credit,cybersecurity,fedwatch,gpu_rent,positioning,stock}/`) and accept frozen `*Deps` dataclasses (e.g. `StockTauricFetchDeps`, `FedWatchRatesDeps`, `GpuRentOrnnDeps`, `CyberRenderDeps`, `PositioningRenderDeps`, `AiCreditRenderDeps`) for explicit dependency injection.
   - `main()` entrypoints isolate network fan-out into `_collect_*` helpers backed by `collect_feeds_parallel(...)` and delegate output/webhooks to `emit_report_output` and `dispatch_webhook_safe`.
2. **Injectable Seams & Backward-Compatible Test Isolation:**
   - Shared transport functions accept explicit callables (`TauricClient`, `fetch_tauric_move_series`, `fetch_tauric_ohlcv_series`, `fetch_tauric_options_bundle`, `fetch_tauric_credit_ladder`, `fetch_tauric_security_enrichment`, `fetch_finviz_screener_views`), and ops pipelines accept injectable `IssueTracker`, `ReportPublisher`, `MonitorStage`, and `StockMonitorRunner`.
   - Monitor modules retain their module-level transport bindings where used (`http_get` in `positioning`, `fedwatch`, `cybersecurity`, `ai_credit`, `stock`; `tauric_http_get` in `positioning`, `fedwatch`, `ai_credit`, `stock`; `gpu_rent` uses neither directly) and `run_daily_dag.py` / `run_stocks_watchlist.py` keep local `Path(...)` calls so existing `mock.patch` unit tests remain hermetic.
3. **Explicit Time-Zone Correctness (No Fixed Offsets for US Markets):**
   - Report timestamps always use `HKT` (`scripts.common.time_utils.HKT`, `UTC+8`).
   - US trading dates always use DST-aware `us_market_date(now_utc)` (`ZoneInfo("America/New_York")`, falling back to `UTC-5` only if system `tzdata` is absent).
   - Age-calculation sign semantics are explicit via `iso_date_age_days(..., clamp_non_negative=True|False)` (`False` in `monitor_positioning.py`; `True` in `monitor_fedwatch.py`, `monitor_ai_credit.py`, `monitor_stock.py`, and `scripts/monitors/stock/tauric.py`).
4. **Numeric Hygiene & Finite Float Guards:**
   - `parse_float`, `safe_median`, and `fmt_num` reject `bool`, blanks, `"-"`, `NaN`, and `±Inf` via `math.isfinite`, preventing silent `nan` propagation into Markdown tables or history CSVs.
5. **Bounded I/O & No Silent Failure Swallowing:**
   - Outbound HTTP streams through `http.py:read_bounded`, raises `ValueError` once `total > max_bytes`, and drains error response bodies before `raise_for_status()` so streamed `httpx` errors never hit `ResponseNotRead`.
   - `publish_report.py` logs `[warn]` to `sys.stderr` whenever an existing `index.json` fails JSON parsing or is not a JSON object before resetting it cleanly.
6. **Coverage Boundary & Literal Contract Preservation:**
   - Every monitor retains its literal `### Coverage Boundary` heading (inline or in its referenced `.j2` template) and byte-compatible `web/server.js` summary rows.

---

## 4. Architecture Decision Records (ADRs)

### ADR-01: Curated `uv` Runtime Allowlist vs. Stdlib-Only `verify_gates.py`
- **Context:** Daily monitors previously re-implemented HTTP retries, XML/HTML regex scraping, CSV upserts, and Markdown tables using stdlib only, leading to duplication and brittle parsing. Conversely, CI quality gates must execute reliably under stock `python3` even before activating a venv.
- **Decision:** Allow exactly 5 locked runtime packages in [`pyproject.toml`](../../pyproject.toml) / [`uv.lock`](../../uv.lock) (`httpx`, `tenacity`, `pydantic`, `beautifulsoup4`, `jinja2`) for `scripts/common/` and monitors, while keeping `scripts/ops/verify_gates.py` 100% Python 3.12 stdlib-only and `web/package.json` zero-dependency.
- **Consequences:** Eliminates duplicated plumbing across 6 monitors while keeping gate execution zero-bootstrap and Cloud Run Starter Tier free of `Dockerfile` / npm dependencies.

### ADR-02: Layer 0 & Layer 1 Dependency Purity Enforced via Stdlib `ast` Gate
- **Context:** Pure regex import scanning misses edge cases such as multiline imports, `from scripts.common import http`, or relative imports (`from .errors import ...`, `from ..tauric_feeds import ...`).
- **Decision:** Inspect every `scripts/common/**/*.py` module (except root `__init__.py`) inside `gate_architecture_and_docs` in [`scripts/ops/verify_gates.py`](../../scripts/ops/verify_gates.py), requiring explicit Layer 0 (`LAYER0_MODULES` + `core_analysis/*.py`) or Layer 1 (`LAYER1_ADAPTER_MODULES`) classification (`INV-CA-10`), forbidding external/system adapter packages and provider tokens in Layer 0 (`_layer0_import_violations`, `_layer0_provider_token_violations`, `INV-CA-9`), and forbidding outward L2/L3 imports in both Layer 0 and Layer 1.
- **Consequences:** Guarantees pure provider-neutral domain logic stays fast to review/test and Layer 1 adapters remain reusable with zero extra tooling dependencies.

### ADR-03: Injectable Adapter Seams Preserving `mock.patch.object` Contracts
- **Context:** Refactoring monitors to delegate directly into `scripts/common/` must not break existing unit tests that patch `mod.http_get`, `mod.tauric_http_get`, or `run_daily_dag.Path`.
- **Decision:** Parameterize shared orchestrators (`TauricClient`, `fetch_tauric_move_series`, `fetch_finviz_screener_views`, `run_ticker_pipeline`, and `tauric_feeds.py` adapters) with default-bound callables and keep thin monitor-level transport bindings plus local `Path(...)` instantiations in ops entrypoints.
- **Consequences:** All existing mock seams stay intact while new code gains direct constructor/argument injection for isolated unit tests.

### ADR-04: Tauric Transport vs. Shared Dataset Adapters & Negative Caching
- **Context:** The Tauric API enforces a rolling burst limit across all waves of the daily 5-wave DAG (`20m` workflow timeout) — paced conservatively in code at `TAURIC_RATE_LIMIT_MAX_CALLS = 55` per `TAURIC_RATE_LIMIT_WINDOW_SEC = 62.0` (`scripts/common/tauric_rate_limit.py`) — and returns deterministic `HTTP 404` (`retry: "never"`) coverage gaps on unsupported tickers/endpoints. Multiple monitors also fetch overlapping datasets (`SPY`/`QQQ` OHLCV, `MOVE`, credit OAS ladder, options breakdowns) with different domain analytics.
- **Decision:** Separate low-level transport (`tauric.py`), cross-process `flock` pacing (`tauric_rate_limit.py`), canonical query-param caching (`tauric_cache.py`, `TAURIC_DEFAULT_CACHE_TTL_SEC = 1800.0`), and reusable endpoint bundles (`tauric_feeds.py`). Negative-cache only `HTTP 404` responses with `retry == "never"`. Keep domain-specific options math in Layer 2 monitors.
- **Consequences:** Shared datasets hit live API once per DAG run, repeat coverage gaps incur zero wasted burst slots, and adding new monitors reuses canonical fetchers without leaking domain assumptions into Layer 1.

### ADR-05: SOLID Protocol Segregation, Transport SRP & Polymorphic DAG/Gate Registries
- **Context:** As the shared runtime and ops layers grew, `tauric.py` mixed HTTP transport, rate limiting, caching, and dataset parsing; `run_daily_dag.py` and `verify_gates.py` had special-cased branches per stage/gate; and 4 monitors duplicated hysteresis replay, RSS parsing, Finviz multi-view loops, and report/webhook I/O.
- **Decision:** Keep provider-neutral `HysteresisPolicy` in Layer 0 `protocols.py` while homing transport ports (`TauricRateLimiter`, `TauricResponseCache`) in Layer 1 `tauric_ports.py` and ops orchestration protocols (`IssueTracker`, `ReportPublisher`, `MonitorStage`) in Layer 3 `scripts/ops/protocols.py`; split `tauric_rate_limit.py`, `tauric_cache.py`, `tauric_schemas.py`, `gloom.py`, `ohlcv_adapters.py`, `concurrency.py`, `rss.py`, `finviz.py`, `monitor_io.py`, and `github_issues.py`; isolate per-kind analysis in `core_analysis/`; introduce `TauricClient` / `TauricRequestConfig` with DIP injection; drive `run_daily_dag.py` with `DagExecutionContext` + `MonitorStage` (`MacroMonitorStage`, `StocksWatchlistStage`) and `verify_gates.py` with uniform `GateContext` + `GateSpec`; and replace multi-dozen-kwarg renderer signatures with frozen `*Config` / `*ReportContext` / `CreditScorecardInputs` / `StockSnapshotContext` dataclasses.
- **Consequences:** New error styles, data kinds, DAG stages, gates, and monitor hysteresis policies extend declaratively (OCP); unit tests swap in-memory fakes with zero disk/network leakage (DIP/LSP); and monitor files lose duplicated plumbing without altering Markdown, CSV, SVG, or `web/server.js` contracts.

---

## 5. Normative Invariants & Verification Traceability

| Invariant | Normative Requirement | Automated Enforcement |
| :--- | :--- | :--- |
| **`INV-CA-1`** | Layer 0 modules (`models.py`, `time_utils.py`, `parsing.py`, `analytics.py`, `protocols.py`, `core_analysis/*.py`) have zero imports of forbidden external/system adapters or L1–L3 modules; Layer 1 adapters have zero outward imports into `scripts.monitors` or `scripts.ops`. | `gate_architecture_and_docs` (`_layer0_import_violations`, `_layer1_import_violations`) in [`scripts/ops/verify_gates.py`](../../scripts/ops/verify_gates.py) + `test_architecture_and_docs_gate` in [`tests/python/test_verify_gates.py`](../../tests/python/test_verify_gates.py) |
| **`INV-CA-2`** | `scripts/ops/verify_gates.py` uses Python 3.12 stdlib only and runs under stock `python3`. | `gate_dependency_policy` + `.github/workflows/ci.yml` |
| **`INV-CA-3`** | `us_market_date` uses DST-aware `America/New_York` (w/ `UTC-5` fallback); `HKT` is always `UTC+8`; `iso_date_age_days` makes clamping explicit. | `test_time_utils_dst_and_age` in [`tests/python/test_common.py`](../../tests/python/test_common.py) |
| **`INV-CA-4`** | Numeric helpers (`parse_float`, `safe_median`, `fmt_num`) reject `NaN`/`Inf` and booleans; `core_analysis.ohlcv.compute_ohlcv_core` supports explicit `rv_decimals` parity (`positioning=2`, `stock=1`) on typed `OhlcvBar` inputs and delegates to `rms_annualized_vol`. | `test_parsing_helpers`, `test_analytics_helpers` in [`tests/python/test_common.py`](../../tests/python/test_common.py); [`tests/python/test_core_analysis_ohlcv.py`](../../tests/python/test_core_analysis_ohlcv.py) |
| **`INV-CA-5`** | Shared ops entrypoints (`publish_report`, `run_ticker_pipeline`, `GitHubIssueTracker`) expose clean return values/injection seams and emit `[warn]` on corrupt `index.json` recovery. | `test_publish_report_fresh_update_and_corrupt_recovery`, `test_run_stocks_watchlist_helpers`, `test_dag_custom_stage_ocp_and_github_issue_tracker` in [`tests/python/test_common.py`](../../tests/python/test_common.py) |
| **`INV-CA-6`** | Every `monitor_*.py` has normative docs under `docs/specs/<slug>/`, every doc under `docs/architecture/` and `docs/specs/` is indexed in `docs/README.md`, zero relative links are broken (ignoring fenced code blocks), and zero stale stdlib-only claims remain in `docs/specs/`. | `gate_architecture_and_docs` + `test_architecture_and_docs_gate` + `test_repo_workflows_pass_against_real_tree` |
| **`INV-CA-7`** | Tauric transport enforces cross-process rate limiting, canonical query-param caching (`1800s`), terminal-only `404` (`retry == "never"`) negative caching, and hermetic behavior when `client` is injected without `rate_state_path`/`cache_dir`. | `test_tauric_rate_limit_429_cache_and_streamed_error`, `test_tauric_canonical_neg_cache_post_and_telemetry`, `test_tauric_feeds_shared_adapters` in [`tests/python/test_common.py`](../../tests/python/test_common.py) |
| **`INV-CA-8`** | Concrete adapters conform to `@runtime_checkable` protocols (`tauric_ports.py`, `scripts/ops/protocols.py`); `TauricClient` accepts injected limiter/cache stubs; `replay_hysteresis_note` evaluates declarative `HysteresisPolicy`; `run_dag` executes custom `MonitorStage` implementations polymorphically; and `verify_gates.GATES` contains uniform `GateSpec` records. | `test_protocols_and_hysteresis_replay`, `test_concurrency_collect_feeds_parallel`, `test_tauric_client_dip_injection`, `test_rss_finviz_csv_snapshot_and_monitor_io`, `test_dag_custom_stage_ocp_and_github_issue_tracker` in [`tests/python/test_common.py`](../../tests/python/test_common.py); `test_gates_uniform_spec_and_run_clean` in [`tests/python/test_verify_gates.py`](../../tests/python/test_verify_gates.py) |
| **`INV-CA-9`** | **Provider-neutral Layer 0:** Layer 0 modules (including `scripts/common/core_analysis/*.py`) contain zero provider tokens in module names, identifiers, or docstrings (`tauric`, `gloom`, `finviz`, `cboe`, `finra`, `kalshi`, `polymarket`, `ornn`, `edgar`, `fred`, `yahoo`), zero raw-payload/unit-conversion parsing, and zero `subprocess`, `socket`, or `http.client` imports. Regime cutoffs/enums live in Layer 0; monitor narrative wording stays in Layer 2. | `_layer0_provider_token_violations` + `_layer0_import_violations` in [`scripts/ops/verify_gates.py`](../../scripts/ops/verify_gates.py) + `test_layer0_provider_tokens_extra_imports_and_unclassified_module` in [`tests/python/test_verify_gates.py`](../../tests/python/test_verify_gates.py); behavioral lock in [`tests/python/test_layer0_parity.py`](../../tests/python/test_layer0_parity.py) |
| **`INV-CA-10`** | **Exhaustive module classification:** Every `scripts/common/**/*.py` module (other than root `__init__.py`) is explicitly classified as Layer 0 (`core_analysis/*` or `LAYER0_MODULES`) or Layer 1 (`LAYER1_ADAPTER_MODULES`); unclassified modules fail the gate rather than being silently skipped. | `gate_architecture_and_docs` in [`scripts/ops/verify_gates.py`](../../scripts/ops/verify_gates.py) + `test_layer0_provider_tokens_extra_imports_and_unclassified_module` in [`tests/python/test_verify_gates.py`](../../tests/python/test_verify_gates.py) |

---

## 6. Peer-Review Sign-Off Checklist

- [ ] **Layer boundaries:** Confirm no Layer 0 module imports HTTP, BS4, Jinja2, `subprocess`, `socket`, `http.client`, or L1–L3 code, no Layer 0 module contains provider tokens, no Layer 1 adapter imports L2–L3 code, and no `scripts/common/` module is unclassified (`python3 scripts/ops/verify_gates.py` reports `[PASS] architecture-and-docs`).
- [ ] **Type coverage:** Confirm `uv run mypy scripts/common scripts/ops` passes with `0` errors (`python_version = "3.12"`, `warn_unused_ignores = true`, `check_untyped_defs = true` — **not** `strict = true`) across all **38** shared/ops modules (including `__init__.py` files).
- [ ] **Behavioral parity:** Confirm monitor decompositions changed zero dashboard summary regex outputs (`node tests/web/check_summary_contract.js` passes all 11 reports), kept [`test_layer0_parity.py`](../../tests/python/test_layer0_parity.py) green, and kept `### Coverage Boundary` intact.
- [ ] **DST & sign semantics:** Confirm `monitor_ai_credit.py` uses DST-aware `us_market_date` and `monitor_positioning.py` preserves `clamp_non_negative=False` for `_csv_row_age_days`.
- [ ] **Zero scope creep:** Confirm `pyproject.toml`, `uv.lock`, `web/`, and `data/` are unmodified.
- [ ] **Known deferred scope:** Expanding `mypy` (`check_untyped_defs = true` or `strict = true`) into the 6 multi-thousand-line monitor scripts under `scripts/monitors/`, decomposing large domain XBRL/FINRA TRACE parsers, unifying `MOVE` 1W change definitions (D3: `chg_1w_bars` vs. `chg_1w_calendar`), and making `scripts/common/__init__.py` docstring-only/lazy remain intentionally deferred.
