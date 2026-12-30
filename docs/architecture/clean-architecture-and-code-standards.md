# Clean Architecture & Code Standards Specification

**Document Version:** `1.1`  
**Effective Date:** `2026-12-30`  
**Status:** Normative architecture & coding standard for `scripts/` (`common/`, `monitors/`, `ops/`, `templates/`)  
**Companion Architecture Spec:** [`workflow-loops-and-architecture-spec.md`](./workflow-loops-and-architecture-spec.md)  
**Verified By:** [`scripts/ops/verify_gates.py`](../../scripts/ops/verify_gates.py) (`architecture-and-docs`, `dependency-policy`), [`tests/python/test_common.py`](../../tests/python/test_common.py), [`tests/python/test_verify_gates.py`](../../tests/python/test_verify_gates.py)

---

## 1. Concentric 4-Layer Architecture

The Python codebase under `scripts/` follows a strict **inward-pointing dependency rule**. Inner layers contain pure domain logic and schemas with zero network, scraping, or templating imports; outer layers adapt external APIs, filesystem persistence, CLI entrypoints, and CI orchestration.

```mermaid
flowchart TB
    subgraph L3["Layer 3 — Ops & CI Entrypoints (scripts/ops/)"]
        OPS1["publish_report.py"]
        OPS2["run_stocks_watchlist.py"]
        OPS3["verify_gates.py (stdlib only)"]
        OPS4["run_daily_dag.py (5-wave DAG runner)"]
    end

    subgraph L2["Layer 2 — Monitor Application Services (scripts/monitors/)"]
        M1["monitor_gpu_rent.py"]
        M2["monitor_fedwatch.py"]
        M3["monitor_ai_credit.py"]
        M4["monitor_positioning.py"]
        M5["monitor_cybersecurity.py"]
        M6["monitor_stock.py"]
    end

    subgraph L1["Layer 1 — Infrastructure & Presentation Adapters (scripts/common/ + templates/)"]
        A1["http.py (httpx + tenacity)"]
        A2["tauric.py (rate limit, cache, POST, telemetry)"]
        A3["errors.py (HTTP/network classifier)"]
        A4["feed_state.py (provenance table)"]
        A5["html_parsers.py (BeautifulSoup4)"]
        A6["csv_history.py (idempotent CSV I/O)"]
        A7["svg.py & templates.py (Jinja2)"]
        A8["tauric_feeds.py (shared Tauric datasets)"]
        TPL["scripts/templates/*.j2"]
    end

    subgraph L0["Layer 0 — Pure Domain Core (scripts/common/, zero I/O)"]
        D1["models.py (Pydantic v2 schemas)"]
        D2["time_utils.py (HKT & DST US Eastern)"]
        D3["parsing.py (clean_text, finite parse_float)"]
        D4["analytics.py (percentiles, OHLCV, Tauric bars/OAS)"]
    end

    L3 --> L2
    L3 --> L1
    L3 --> L0
    L2 --> L1
    L2 --> L0
    L1 --> L0
    A7 --> TPL
```

> **Inward Rule (Enforced by AST Gate):** Layer 0 modules (`models.py`, `time_utils.py`, `parsing.py`, `analytics.py`) **MUST NOT** import `httpx`, `tenacity`, `bs4`, `jinja2`, `urllib`, `requests`, any Layer 1 adapter module, `scripts.monitors`, or `scripts.ops`. Checked automatically on every run of `python3 scripts/ops/verify_gates.py` via `ast.parse`.

---

## 2. Module Ownership & Allowed-Dependency Matrix

| Layer | Module | Primary Responsibility | Allowed Dependencies | Forbidden Dependencies |
| :-: | :--- | :--- | :--- | :--- |
| **L0** | [`scripts/common/models.py`](../../scripts/common/models.py) | Pydantic v2 boundary schemas (`FeedState`, `TauricErrorDetail`, `TauricErrorEnvelope`, `WatchlistItem`, `ReportIndexEntry`, `GloomCdsSnapshot`) | stdlib, `pydantic` | L1, L2, L3, `httpx`, `tenacity`, `bs4`, `jinja2`, `urllib`, `requests` |
| **L0** | [`scripts/common/time_utils.py`](../../scripts/common/time_utils.py) | `HKT` (`UTC+8`), DST-aware `us_market_date` (`ZoneInfo("America/New_York")` w/ `UTC-5` fallback), `format_hkt_timestamp`, `iso_date_age_days(clamp_non_negative=...)` | stdlib (`datetime`, `zoneinfo`) | L1, L2, L3, third-party |
| **L0** | [`scripts/common/parsing.py`](../../scripts/common/parsing.py) | `clean_text`, finite-guarded `parse_float` (`strip_tokens`, `regex_extract`), `safe_median`, `fmt_num` | stdlib (`math`, `re`, `statistics`) | L1, L2, L3, third-party |
| **L0** | [`scripts/common/analytics.py`](../../scripts/common/analytics.py) | `compute_percentile`, `compute_ohlcv_core(rv_decimals=...)`, `parse_tauric_move_bars`, `parse_tauric_credit_ladder` | stdlib, `scripts.common.parsing` | L1, L2, L3, third-party |
| **L1** | [`scripts/common/errors.py`](../../scripts/common/errors.py) | `classify_fetch_error(exc, style="standard"\|"compact")` for both `httpx.*` and legacy `urllib.error.*` exceptions | stdlib, `httpx` | L2, L3 |
| **L1** | [`scripts/common/http.py`](../../scripts/common/http.py) | Pooled `httpx.Client`, `tenacity` jitter retry loop, exported `read_bounded` (reads error body before `raise_for_status()`), `run_parallel`, `send_webhook` | stdlib, `httpx`, `tenacity` | L2, L3 |
| **L1** | [`scripts/common/tauric.py`](../../scripts/common/tauric.py) | `TAURIC_BASE_URL`, `TAURIC_MAX_BYTES = 1_500_000`, thread + POSIX `flock` sliding-window limiter (`55 / 62s`), `canonicalize_tauric_cache_key`, `1800s` positive & terminal-404 (`retry == "never"`) negative cache, `tauric_http_get`, `tauric_http_post`, `parse_tauric_http_error`, telemetry (`get_tauric_run_stats`, `reset_tauric_run_stats`, `format_tauric_run_stats`), injectable `fetch_tauric_move_series` | L0, `http`, `errors`, `feed_state`, `pydantic` | L2, L3 |
| **L1** | [`scripts/common/tauric_feeds.py`](../../scripts/common/tauric_feeds.py) | Shared Tauric dataset adapters & pure helpers: `fetch_tauric_ohlcv_series(limit=260)`, `extract_options_breakdown_totals` + 2-RTT `fetch_tauric_options_bundle`, `fetch_tauric_credit_ladder` (`parse_tauric_oas_observations`, `history_has_recent_oas`, `series_calendar_delta`, `TAURIC_OAS_HISTORY_COLS`), `fetch_tauric_security_enrichment` (`TAURIC_SECURITY_ENRICHMENT_ENDPOINTS`) | L0, `http`, `tauric` | L2, L3 |
| **L1** | [`scripts/common/feed_state.py`](../../scripts/common/feed_state.py) | `make_feed_state`, `format_feed_status_badge`, `format_feed_provenance_rows`, `render_feed_provenance_markdown`; re-exports `clean_text`, `classify_fetch_error` | L0, `errors`, `templates`, `pydantic` | L2, L3 |
| **L1** | [`scripts/common/csv_history.py`](../../scripts/common/csv_history.py) | `write_csv_rows`, `upsert_csv_rows`, schema-projected/stripped `load_csv_by_date`; re-exports `parse_float` | stdlib, `parsing` | L2, L3 |
| **L1** | [`scripts/common/html_parsers.py`](../../scripts/common/html_parsers.py) | BeautifulSoup4 HTML table, visible-text, Finviz snapshot/screener, and JSON-LD extractors (`"html.parser"`) | stdlib, `bs4` | L2, L3 |
| **L1** | [`scripts/common/templates.py`](../../scripts/common/templates.py) | Cached `jinja2.Environment` rooted at `scripts/templates/` and `render_template(...)` | stdlib, `jinja2` | L2, L3 |
| **L1** | [`scripts/common/svg.py`](../../scripts/common/svg.py) | `svg_escape` and `render_svg_document(..., background="#0f172a"\|None, stroke="", extra_attrs="")` | L1 (`templates`) | L2, L3 |
| **L2** | `scripts/monitors/monitor_*.py` | Domain orchestration, feed collection (`_collect_*`), pure scoring/regime logic, section renderers (`_render_*`), thin `main()` | L0, L1, approved `pyproject.toml` deps | Cross-monitor runtime imports |
| **L3** | [`scripts/ops/publish_report.py`](../../scripts/ops/publish_report.py) | `publish_report(...) -> ReportIndexEntry`, corrupt `index.json` recovery with `[warn]` to `sys.stderr`, thin `main(argv)` | L0 (`models`) | L2 |
| **L3** | [`scripts/ops/run_daily_dag.py`](../../scripts/ops/run_daily_dag.py) | Unified 5-wave DAG runner (`resolve_waves`, `run_dag`); resets Tauric run stats in `main()` and prints `format_tauric_run_stats()` in `_print_summary()` | L0, L1 (`tauric`), subprocess invocation of L2/L3 | Direct in-process import of `monitor_*` |
| **L3** | [`scripts/ops/run_stocks_watchlist.py`](../../scripts/ops/run_stocks_watchlist.py) | `load_watchlist`, `select_watchlist_targets`, `build_stock_monitor_env`, injectable `run_ticker_pipeline(..., runner=..., issue_resolver=...)`, thin `main(argv)` | L0 (`models`), subprocess invocation of L2/L3 | Direct in-process import of `monitor_stock` |
| **L3** | [`scripts/ops/verify_gates.py`](../../scripts/ops/verify_gates.py) | Cross-layer CI gate runner (**10 gates**, including AST Layer 0 purity & doc hygiene) | **Python 3.12 stdlib only** | All third-party packages & `scripts.common` |

All shared symbols are also re-exported from [`scripts/common/__init__.py`](../../scripts/common/__init__.py) for convenient import discovery.

---

## 3. Clean Code Standards Applied Across `scripts/`

1. **Single-Responsibility Decomposition:**
   - Oversized `build_markdown()` functions across `monitor_fedwatch.py`, `monitor_cybersecurity.py`, `monitor_positioning.py`, `monitor_ai_credit.py`, and `monitor_stock.py` are split into focused `_render_*` section builders plus dedicated history-row builders (e.g., `_build_positioning_history_row`), while `monitor_gpu_rent.py` extracts `_build_gloom_index_rows`, `_build_provider_rows`, `_build_reserved_lines`, and `_build_pricing_signals` feeding [`gpu_rent_report.md.j2`](../../scripts/templates/gpu_rent_report.md.j2).
   - `main()` entrypoints isolate network fan-out into `_collect_*` / `_merge_*` helpers (`_collect_ai_credit_feeds`, `_merge_ai_credit_history`, `_collect_stock_feeds`) so orchestration reads top-to-bottom.
2. **Injectable Seams & Backward-Compatible Test Isolation:**
   - Shared transport functions accept explicit callables (`fetch_tauric_move_series(..., tauric_get=..., parse_fn=..., classify_error=...)`, `fetch_tauric_ohlcv_series`, `fetch_tauric_options_bundle`, `fetch_tauric_credit_ladder`, `fetch_tauric_security_enrichment`) and ops pipelines accept injectable runners (`run_ticker_pipeline(..., runner=..., issue_resolver=...)`), eliminating subprocess/network flakiness in tests.
   - Monitor modules retain module-level `http_get` and `tauric_http_get` bindings so existing `mock.patch.object(mod, "http_get" | "tauric_http_get", ...)` unit tests remain hermetic.
3. **Explicit Time-Zone Correctness (No Fixed Offsets for US Markets):**
   - Report timestamps always use `HKT` (`scripts.common.time_utils.HKT`, `UTC+8`).
   - US trading dates always use DST-aware `us_market_date(now_utc)` (`ZoneInfo("America/New_York")`, falling back to `UTC-5` only if system `tzdata` is absent). The legacy static `UTC-5` offset previously inside `monitor_ai_credit.py` has been replaced.
   - Age-calculation sign semantics are explicit via `iso_date_age_days(..., clamp_non_negative=True|False)` (`False` in `monitor_positioning.py`, `True` in `monitor_ai_credit.py` and `monitor_stock.py`).
4. **Numeric Hygiene & Finite Float Guards:**
   - `parse_float`, `safe_median`, and `fmt_num` reject `bool`, blanks, `"-"`, `NaN`, and `±Inf` via `math.isfinite`, preventing silent `nan` propagation into Markdown tables or history CSVs.
5. **Bounded I/O & No Silent Failure Swallowing:**
   - Outbound HTTP streams through `http.py:read_bounded`, raises `ValueError` once `total > max_bytes`, and drains error response bodies before `raise_for_status()` so streamed `httpx` errors never hit `ResponseNotRead`.
   - `publish_report.py` logs `[warn]` to `sys.stderr` whenever an existing `index.json` fails JSON parsing or is not a JSON object before resetting it cleanly.
6. **Dead Code Removal & Literal Contract Preservation:**
   - Removed unused private helpers discovered during review (`_format_feed_status_badge` in 4 monitors; `_lookup_cds_for_date` and `_cds_5d_trades` in `monitor_ai_credit.py`).
   - Every monitor retains its literal `### Coverage Boundary` heading (inline or in its referenced `.j2` template) and byte-compatible `web/server.js` summary rows.

---

## 4. Architecture Decision Records (ADRs)

### ADR-01: Curated `uv` Runtime Allowlist vs. Stdlib-Only `verify_gates.py`
- **Context:** Daily monitors previously re-implemented HTTP retries, XML/HTML regex scraping, CSV upserts, and Markdown tables using stdlib only, leading to duplication and brittle parsing. Conversely, CI quality gates must execute reliably under stock `python3` even before activating a venv.
- **Decision:** Allow exactly 5 locked runtime packages in [`pyproject.toml`](../../pyproject.toml) / [`uv.lock`](../../uv.lock) (`httpx`, `tenacity`, `pydantic`, `beautifulsoup4`, `jinja2`) for `scripts/common/` and monitors, while keeping `scripts/ops/verify_gates.py` 100% Python 3.12 stdlib-only and `web/package.json` zero-dependency.
- **Consequences:** Eliminates duplicated plumbing across 6 monitors while keeping gate execution zero-bootstrap and Cloud Run Starter Tier free of `Dockerfile` / npm dependencies.

### ADR-02: Layer 0 Domain Purity Enforced via Stdlib `ast` Gate
- **Context:** Pure regex import scanning misses edge cases such as multiline imports, `from scripts.common import http`, or relative imports (`from .errors import ...`).
- **Decision:** Inspect Layer 0 modules (`models.py`, `time_utils.py`, `parsing.py`, `analytics.py`) with `ast.parse` inside `gate_architecture_and_docs` in [`scripts/ops/verify_gates.py`](../../scripts/ops/verify_gates.py), forbidding both external adapter packages and outward imports into Layer 1/2/3 modules.
- **Consequences:** Guarantees pure domain logic stays fast to test and free of network/template side effects with zero extra tooling dependencies.

### ADR-03: Injectable Adapter Seams Preserving `mock.patch.object` Contracts
- **Context:** Refactoring monitors to delegate directly into `scripts/common/` must not break existing unit tests that patch `mod.http_get` or `mod.tauric_http_get`.
- **Decision:** Parameterize shared orchestrators (`fetch_tauric_move_series`, `run_ticker_pipeline`, and the `tauric_feeds.py` adapters: `fetch_tauric_ohlcv_series`, `fetch_tauric_options_bundle`, `fetch_tauric_credit_ladder`, `fetch_tauric_security_enrichment`) with default-bound callables and keep thin monitor-level transport bindings.
- **Consequences:** All existing mock seams stay intact while new code gains direct constructor/argument injection for isolated unit tests.

### ADR-04: Tauric Transport vs. Shared Dataset Adapters & Negative Caching
- **Context:** The Tauric API enforces a rolling `60 req / 60s` burst limit across all waves of the daily 5-wave DAG (`20m` workflow timeout) and returns deterministic `HTTP 404` (`retry: "never"`) coverage gaps on unsupported tickers/endpoints. Multiple monitors also fetch overlapping datasets (`SPY`/`QQQ` OHLCV, `MOVE`, credit OAS ladder, options breakdowns) with different domain analytics.
- **Decision:** Separate low-level transport, cross-process `flock` pacing, canonical query-param caching (`TAURIC_DEFAULT_CACHE_TTL_SEC = 1800.0`, exceeding the `20m` DAG timeout), `POST` support, and run telemetry in [`scripts/common/tauric.py`](../../scripts/common/tauric.py) from reusable endpoint bundles in [`scripts/common/tauric_feeds.py`](../../scripts/common/tauric_feeds.py). Negative-cache only `HTTP 404` responses with `retry == "never"` (never transient `retry == "later"` errors). Keep domain-specific options math (positioning's signed-convention `±15%` walls vs. stock's unsigned gross OI-GEX, 25Δ skew, and `±20%` walls) in Layer 2 monitors.
- **Consequences:** Shared datasets hit live API once per DAG run, repeat coverage gaps incur zero wasted burst slots, and adding new monitors reuses canonical fetchers without leaking domain assumptions into Layer 1.

---

## 5. Normative Invariants & Verification Traceability

| Invariant | Normative Requirement | Automated Enforcement |
| :--- | :--- | :--- |
| **`INV-CA-1`** | Layer 0 modules (`models.py`, `time_utils.py`, `parsing.py`, `analytics.py`) have zero imports of forbidden external adapters or Layer 1/2/3 modules. | `gate_architecture_and_docs` (AST check) in [`scripts/ops/verify_gates.py`](../../scripts/ops/verify_gates.py) + `test_architecture_and_docs_gate` in [`tests/python/test_verify_gates.py`](../../tests/python/test_verify_gates.py) |
| **`INV-CA-2`** | `scripts/ops/verify_gates.py` uses Python 3.12 stdlib only and runs under stock `python3`. | `gate_dependency_policy` + `.github/workflows/ci.yml` |
| **`INV-CA-3`** | `us_market_date` uses DST-aware `America/New_York` (w/ `UTC-5` fallback); `HKT` is always `UTC+8`; `iso_date_age_days` makes clamping explicit. | `test_time_utils_dst_and_age` in [`tests/python/test_common.py`](../../tests/python/test_common.py) |
| **`INV-CA-4`** | Numeric helpers (`parse_float`, `safe_median`, `fmt_num`) reject `NaN`/`Inf` and booleans; `compute_ohlcv_core` supports explicit `rv_decimals` parity (`positioning=2`, `stock=1`). | `test_parsing_helpers`, `test_analytics_helpers` in [`tests/python/test_common.py`](../../tests/python/test_common.py) |
| **`INV-CA-5`** | Shared ops entrypoints (`publish_report`, `run_ticker_pipeline`) expose clean return values/injection seams and emit `[warn]` on corrupt `index.json` recovery. | `test_publish_report_fresh_update_and_corrupt_recovery`, `test_run_stocks_watchlist_helpers` in [`tests/python/test_common.py`](../../tests/python/test_common.py) |
| **`INV-CA-6`** | Every `monitor_*.py` has normative docs under `docs/specs/<slug>/`, every doc under `docs/architecture/` and `docs/specs/` is indexed in `docs/README.md`, zero relative links are broken (ignoring fenced code blocks), and zero stale stdlib-only claims remain in `docs/specs/`. | `gate_architecture_and_docs` + `test_architecture_and_docs_gate` + `test_repo_workflows_pass_against_real_tree` |
| **`INV-CA-7`** | Tauric transport enforces cross-process rate limiting, canonical query-param caching (`1800s`), terminal-only `404` (`retry == "never"`) negative caching, and hermetic behavior when `client` is injected without `rate_state_path`/`cache_dir`. | `test_tauric_rate_limit_429_cache_and_streamed_error`, `test_tauric_canonical_neg_cache_post_and_telemetry`, `test_tauric_feeds_shared_adapters` in [`tests/python/test_common.py`](../../tests/python/test_common.py) |

---

## 6. Peer-Review Sign-Off Checklist

- [ ] **Layer boundaries:** Confirm no Layer 0 module imports HTTP, BS4, Jinja2, or Layer 1–3 code (`python3 scripts/ops/verify_gates.py` reports `[PASS] architecture-and-docs`).
- [ ] **Type coverage:** Confirm `uv run mypy scripts/common scripts/ops` passes with `0` errors across all 19 shared/ops modules.
- [ ] **Behavioral parity:** Confirm monitor decompositions changed zero dashboard summary regex outputs (`node tests/web/check_summary_contract.js` passes all 11 reports) and kept `### Coverage Boundary` intact.
- [ ] **DST & sign semantics:** Confirm `monitor_ai_credit.py` uses DST-aware `us_market_date` and `monitor_positioning.py` preserves `clamp_non_negative=False` for `_csv_row_age_days`.
- [ ] **Zero scope creep:** Confirm `pyproject.toml`, `uv.lock`, `web/`, and `data/` are unmodified.
- [ ] **Known deferred scope:** Expanding strict `mypy` into the 6 multi-thousand-line monitor scripts under `scripts/monitors/` remains intentionally deferred until analytics functions are typed incrementally.
