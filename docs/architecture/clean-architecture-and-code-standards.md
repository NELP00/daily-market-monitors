# Clean Architecture & Code Standards Specification

**Version:** `2.0` · **Date:** `2026-12-30` · **Scope:** `scripts/` (`common/`, `monitors/`, `ops/`, `templates/`)  
**Companion Spec:** [`workflow-loops-and-architecture-spec.md`](./workflow-loops-and-architecture-spec.md) *(per-module inventory in §3.1, HTTP/retry mechanics, DAG & CI loops)*  
**Verified By:** [`scripts/ops/verify_gates.py`](../../scripts/ops/verify_gates.py), [`tests/python/test_common.py`](../../tests/python/test_common.py), [`tests/python/test_layer0_parity.py`](../../tests/python/test_layer0_parity.py), [`tests/python/test_verify_gates.py`](../../tests/python/test_verify_gates.py), `tests/python/monitors/`

---

## 1. The 4 Layers & Dependency Rule

Dependencies point **inward only** (`L3 → L2 → L1 → L0`). Layer 0 is pure, provider-independent analysis with zero I/O; outer layers handle vendor adapters, monitor orchestration, and CI/ops entrypoints.

```mermaid
flowchart TB
    L3["L3 — Ops & CI (scripts/ops/)"]
    L2["L2 — Monitors (scripts/monitors/)"]
    L1["L1 — Adapters & Templates (scripts/common/, scripts/templates/)"]
    L0["L0 — Pure Provider-Neutral Core (scripts/common/core_analysis/)"]
    L3 --> L2
    L3 --> L1
    L3 --> L0
    L2 --> L1
    L2 --> L0
    L1 --> L0
```

| Layer | Location | Owns | May Import |
| :---: | :--- | :--- | :--- |
| **L0** | `scripts/common/core_analysis/*` | Provider-neutral analysis (`cds`, `credit_oas`, `event_odds`, `macro_plumbing`, `market_internals`, `move`, `ohlcv`, `positioning_diagnostics`, `timeseries`, `valuation_earnings`, `vol_signals`), `hysteresis` (`HysteresisPolicy`), `models`, `parsing`, `time_utils` | stdlib, other L0 (`pydantic` in `models.py` only) |
| **L1** | `scripts/common/{tauric,adapters,transport,io}/*`, `scripts/templates/*.j2` | Tauric client/cache/feeds/ports/rate_limit/schemas (`tauric/`), source parsers (`adapters/`), HTTP/errors/concurrency/provenance (`transport/`), CSV/SVG/templates/CLI output (`io/`) | stdlib, L0, other L1, 5 allowlisted deps |
| **L2** | `scripts/monitors/monitor_*.py`, `scripts/monitors/<name>/*.py` | Per-monitor orchestration, local scoring, enum-to-Markdown narrative wording, `*Config`/`*ReportContext`/`*Deps` | stdlib, L0, L1, 5 allowlisted deps *(no cross-monitor imports)* |
| **L3** | `scripts/ops/*.py` | Ops protocols (`protocols.py`), DAG & watchlist runners, GitHub Issues, report publishing, Firestore sync (`sync_firestore.py`), stdlib-only gate runner (`verify_gates.py`), read-only calibration audit (`eval_positioning_signals.py`) | stdlib, L0, L1, L3 *(L2 only via subprocess or lazy `StockMonitorRunner`)* |

> **AST-Enforced Rule:** `python3 scripts/ops/verify_gates.py` parses `scripts/common/**/*.py` via `ast` to enforce L0 purity & provider-neutrality (`INV-CA-9`), forbid L1 outward imports into `scripts.monitors`/`scripts.ops` (`INV-CA-1`), and require every module under `scripts/common/` (except root `__init__.py`) to live in `core_analysis/` (L0) or `LAYER1_PACKAGES` (`adapters/`, `io/`, `tauric/`, `transport/`) (`INV-CA-10`). Full module inventory lives in [`workflow-loops-and-architecture-spec.md`](./workflow-loops-and-architecture-spec.md) §3.1.

---

## 2. Core Design Rules

1. **Provider-neutral Layer 0 (Option A):** Each data kind lives in `scripts/common/core_analysis/<kind>.py` (`timeseries`, `event_odds`, `move`, `credit_oas`, `ohlcv`, `cds`, `macro_plumbing`, `market_internals`, `positioning_diagnostics`, `valuation_earnings`, `vol_signals`) with canonical typed inputs, summary math, series ID constants, and regime cutoffs/enums. Layer 1 owns vendor parsing, unit conversions (e.g. `% pts × 100 → bps`), error schemas, and transport ports (`tauric/{feeds,schemas,ports}.py`, `adapters/{gloom,kalshi,ohlcv,finviz,rss,html_parsers}.py`, `transport/*`, `io/*`). Layer 2 maps L0 enums to monitor-specific Markdown wording and must not duplicate cutoff ladders. Layer 3 ops protocols (`IssueTracker`, `ReportPublisher`, `MonitorStage`) live in [`scripts/ops/protocols.py`](../../scripts/ops/protocols.py).
2. **Distributor vs. proxy rule:** Automatic fallback is permitted only across distributors of the same canonical `series_id` (e.g. two vendors serving `ice_bofa_move`). Market proxies (e.g. `TLT` realized vol for `MOVE`) must stay explicit, separately labelled fallbacks in Layer 2.
3. **Injectable seams & mock-safe bindings (`ADR-03`):** Shared adapters and ops pipelines accept callable/protocol injection (`TauricClient`, `fetch_tauric_*`, `fetch_finviz_screener_views`, `IssueTracker`, `ReportPublisher`, `MonitorStage`, `StockMonitorRunner`), while monitors retain module-level `http_get`/`tauric_http_get` bindings where used (`gpu_rent` uses neither directly), frozen `*Config`/`*ReportContext`/`*Deps` dataclasses, and local `Path(...)` calls in ops scripts so existing `mock.patch` unit tests remain hermetic.
4. **Time & numeric hygiene:** Report timestamps always use `HKT` (`UTC+8`); US trading dates use DST-aware `us_market_date` (`America/New_York`, `UTC-5` fallback); `iso_date_age_days` requires explicit `clamp_non_negative`; `parse_float`, `safe_median`, and `fmt_num` reject `bool`, `NaN`, and `±Inf` via `math.isfinite`.
5. **Bounded I/O & explicit failures:** Outbound HTTP streams through [`http.py`](../../scripts/common/transport/http.py) `read_bounded` and drains error bodies before `raise_for_status()`; Tauric enforces cross-process `flock` pacing (`55 / 62s`) and canonical caching (`1800s`, terminal `404` `retry == "never"` negative cache); [`publish_report.py`](../../scripts/ops/publish_report.py) logs `[warn]` to `sys.stderr` on corrupt `index.json` recovery.
6. **Dependency & contract budget:** Exactly 5 locked runtime deps in [`pyproject.toml`](../../pyproject.toml)/[`uv.lock`](../../uv.lock) (`httpx`, `tenacity`, `pydantic`, `beautifulsoup4`, `jinja2`), stdlib-only [`verify_gates.py`](../../scripts/ops/verify_gates.py), zero-dep `web/`, no `Dockerfile`, and literal `### Coverage Boundary` + `web/server.js` summary contract preservation.

---

## 3. Enforced Invariants (`INV-CA-1..10`)

| ID | Requirement | Automated Enforcement |
| :--- | :--- | :--- |
| **`INV-CA-1`** | L0 has zero forbidden external/system or L1–L3 imports; L1 has zero outward `scripts.monitors`/`scripts.ops` imports. | `verify_gates.py` (`gate_architecture_and_docs`) + `test_verify_gates.py` |
| **`INV-CA-2`** | `scripts/ops/verify_gates.py` uses Python 3.12 stdlib only and runs under stock `python3`. | `verify_gates.py` (`gate_dependency_policy`) + `ci.yml` |
| **`INV-CA-3`** | `us_market_date` is DST-aware (`America/New_York`, `UTC-5` fallback); `HKT` is `UTC+8`; `iso_date_age_days` clamping is explicit. | `test_common.py` (`test_time_utils_dst_and_age`) |
| **`INV-CA-4`** | Numeric helpers reject `bool`/`NaN`/`±Inf`; `core_analysis.ohlcv.compute_ohlcv_core` preserves `rv_decimals` parity on typed `OhlcvBar` inputs. | `test_common.py` + `test_core_analysis_ohlcv.py` |
| **`INV-CA-5`** | Shared ops entrypoints expose clean injection seams and log `[warn]` to `sys.stderr` on corrupt `index.json` recovery. | `test_common.py` (`test_publish_report_*`, `test_run_stocks_watchlist_*`, `test_dag_*`) |
| **`INV-CA-6`** | Every `monitor_*.py` has `docs/specs/<slug>/`, every doc is indexed in `docs/README.md`, zero broken relative links, zero stale stdlib-only claims. | `verify_gates.py` (`gate_architecture_and_docs`) + `test_verify_gates.py` |
| **`INV-CA-7`** | Tauric enforces cross-process pacing, canonical `1800s` caching, terminal-only `404` negative caching, and hermetic injected-client behavior. | `test_common.py` (`test_tauric_*`) |
| **`INV-CA-8`** | Concrete adapters satisfy `@runtime_checkable` protocols (`tauric_ports.py`, `scripts/ops/protocols.py`); `HysteresisPolicy`, `MonitorStage`, and `GateSpec` extend declaratively. | `test_common.py` + `test_verify_gates.py` |
| **`INV-CA-9`** | **Provider-neutral L0:** zero provider tokens (`tauric`, `gloom`, `finviz`, `cboe`, `finra`, `kalshi`, `polymarket`, `ornn`, `edgar`, `fred`, `yahoo`) in L0 filenames/identifiers/docstrings, and zero `subprocess`/`socket`/`http.client` imports. | `verify_gates.py` (`_layer0_provider_token_violations`, `_layer0_import_violations`) + `test_verify_gates.py` + `test_layer0_parity.py` |
| **`INV-CA-10`** | **Exhaustive classification:** every `scripts/common/**/*.py` file (except root `__init__.py`) is explicitly listed in L0 or L1; unclassified modules fail CI. | `verify_gates.py` (`gate_architecture_and_docs`) + `test_verify_gates.py` |

---

## 4. Verification & Deferred Scope

- **Verification commands:** Run the full suite in [`AGENTS.md`](../../AGENTS.md) §4 (`uv run mypy scripts/common scripts/ops` checks all **50** shared/ops files with `check_untyped_defs = true`, not `strict = true`).
- **Intentionally deferred:** unifying `MOVE` 1W change definitions (D3: `chg_1w_bars` vs. `chg_1w_calendar`), making `scripts/common/__init__.py` lazy/docstring-only, and extending `mypy` or decomposing large XBRL/FINRA TRACE parsers inside `scripts/monitors/`.
