# Tauric API Usage Specification

**Scope:** Single source of truth for all optional `api.tauric.ai` integrations in `scripts/common/tauric/` and `scripts/monitors/` (transport, pacing, caching, byte bounds, endpoint catalog & error mapping).  
**Companion Specs:** [`clean-architecture-and-code-standards.md`](./clean-architecture-and-code-standards.md) (`INV-CA-7`, `INV-CA-9`, `ADR-03`) · [`workflow-loops-and-architecture-spec.md`](./workflow-loops-and-architecture-spec.md)  
**Implementation:** [`tauric/client.py`](../../scripts/common/tauric/client.py), [`tauric/feeds.py`](../../scripts/common/tauric/feeds.py), [`tauric/rate_limit.py`](../../scripts/common/tauric/rate_limit.py), [`tauric/cache.py`](../../scripts/common/tauric/cache.py), [`tauric/ports.py`](../../scripts/common/tauric/ports.py), [`tauric/schemas.py`](../../scripts/common/tauric/schemas.py)  
**Verified By:** [`test_common.py`](../../tests/python/test_common.py) (`test_tauric_*`), [`test_core_analysis_ohlcv.py`](../../tests/python/test_core_analysis_ohlcv.py)

---

## 1. Transport, Auth, Pacing & Caching Contract

| Setting | Normative Value / Behavior |
| :--- | :--- |
| **Base URL & Auth** | `https://api.tauric.ai` with `Authorization: Bearer $TAURIC_API_KEY` (`3,000 req/day`). **Always optional:** when `TAURIC_API_KEY` is unset, skip network calls and record `not_configured (TAURIC_API_KEY unset)` (`retryable=False`). |
| **Byte Bound & Retries** | `TAURIC_MAX_BYTES = 1_500_000` (streamed via `read_bounded`). Retries up to 3 attempts (`0.5s–4.0s` jitter) **only** on `{408, 429, 500, 502, 503, 504}` and transport timeouts; `400`/`401`/`403`/`404` fail fast on attempt 1. |
| **Rate Limiting** | Cross-thread + POSIX `flock` sliding window in [`tauric/rate_limit.py`](../../scripts/common/tauric/rate_limit.py): **`55` calls / `62.0s`** (`TAURIC_RATE_LIMIT_MAX_CALLS` / `TAURIC_RATE_LIMIT_WINDOW_SEC`), dynamically tightened by server rate-limit headers (`server_limit - 5`) and `Retry-After`. State path: `TAURIC_RATE_STATE_PATH` (default `/tmp/dmm_tauric_rate_state.json`). |
| **Positive Cache** | Canonicalized query-key file cache in [`tauric/cache.py`](../../scripts/common/tauric/cache.py) (`TAURIC_CACHE_DIR`, default `/tmp/dmm_tauric_http_cache`; `TAURIC_CACHE_TTL_SEC`, default `1800.0s`). Reused across waves inside `daily-monitors-dag.yml`. |
| **Negative Cache** | Caches **only** `HTTP 404` bodies (capped at `4096` bytes) whose Pydantic-validated JSON error envelope (`TauricErrorEnvelope`) sets `error.retry == "never"` (e.g. `not_published`, `not_supported`). Prevents repeat burst consumption on uncovered tickers. |
| **DAG Telemetry** | `run_daily_dag.py` resets stats at start and prints `format_tauric_run_stats()` at completion (`live_ok`, `live_404`, `live_429`, `cache_hits`, `neg_cache_hits`, `paced`, `quota`). |

---

## 2. Endpoint Catalog & Shared Layer 1 Helpers

| Dataset | Exact Endpoint & Canonical Query | Shared L1 Helper (`tauric/feeds.py`) | L0 Analyzer (`core_analysis/`) | Key Rules & Quirks |
| :--- | :--- | :--- | :--- | :--- |
| **Daily OHLCV** | `/v1/securities/{SYM}/history?interval=1d&limit=260` | `fetch_tauric_ohlcv_series`, `fetch_tauric_ohlcv_tape` | [`ohlcv.py`](../../scripts/common/core_analysis/ohlcv.py) (`compute_ohlcv_core`, `compute_ohlcv_snapshot`) | **Always use `limit=260`** so monitors share one cache entry. `price_basis: "split_dividend_adjusted"`. Latest EOD bar may carry `status: "unsettled"` post-close. Some ETFs (e.g. `UUP`) return `404 not_supported`. |
| **Options Bundle** | `/v1/securities/{SYM}/options/breakdown?by=expiry&limit=50`, `?by=strike&sort=open_interest&limit=30`, `/options?expiry={nearest\|YYYY-MM-DD}&limit=100` | `fetch_tauric_options_bundle`, `extract_options_breakdown_totals` | *(monitor-local)* | 2-RTT fan-out: RTT 1 (`by=expiry`) fails fast on unsupported symbols; RTT 2 queries ungrouped `/options/breakdown` only if `next_cursor` is present. OI walls are **unsigned** (never claim signed dealer GEX). |
| **Security Enrichment** | `/v1/securities/{SYM}/{digest,thesis,analyst,calendar,research}` | `fetch_tauric_security_enrichment` | *(monitor-local)* | Parallel fetch for any subset of the 5 endpoints; uncovered symbols return `404 not_published` (`retry: "never"`). |
| **ICE BofA MOVE** | `/v1/series/us.volatility_index.move/history?interval=1d&limit=60` | `fetch_tauric_move_series`, `tauric_move_observations` | [`move.py`](../../scripts/common/core_analysis/move.py) (`summarize_move`, `classify_move_regime`) | Shared across `fedwatch`, `positioning`, and `ai-credit` via cache. Never disguise `TLT` RV proxy as `MOVE` inside L1. |
| **Corporate OAS Ladder** | `/v1/markets/credit/spreads` + `/v1/series/{slug}/observations?limit=35` | `fetch_tauric_credit_ladder`, `tauric_credit_ladder`, `parse_tauric_oas_observations` | [`credit_oas.py`](../../scripts/common/core_analysis/credit_oas.py) (`compute_ladder_spreads`, `classify_credit_regime`) | API returns **percentage points** — multiply by `100` for bps in L1 and strip `"series:"` prefix from series keys. Observation history is fetched **only** when local CSV lacks recent coverage (`history_has_recent_oas`). |
| **Equity Vol Term** | `/v1/markets/equity/volatility-term-structure` | *(direct via `tauric_http_get` in `positioning`)* | *(monitor-local)* | Supplies `VIX1Y` backup and live spot `VIX` staleness guard against CBOE EOD `VIX`. |
| **Nat Gas Futures** | `/v1/futures/NG/continuous/quote`, `/v1/futures/NG/continuous/history?limit=25` | *(direct via `tauric_http_get` in `stock`)* | *(monitor-local)* | Optional fuel-cost context for power/energy names (`BE`, `EROC`). |

---

## 3. Integration & Architecture Rules (`ADR-03` + Option A)

1. **Always route through Layer 1 + monitor-level binding:** Every monitor using Tauric defines a thin `tauric_http_get(path, api_key, timeout=18)` wrapper delegating to `scripts.common.tauric.tauric_http_get` and passes `tauric_get=tauric_http_get` into `tauric/feeds.py` helpers. Never instantiate raw `httpx.Client` for Tauric or bypass `TauricClient` pacing/caching.
2. **Keep Layer 0 provider-free (`INV-CA-9`):** Parse JSON payloads, strip `"series:"` prefixes, convert `% pts → bps`, and format Finviz-compatible quote dicts ([`adapters/ohlcv.py`](../../scripts/common/adapters/ohlcv.py)) strictly in **Layer 1**. Pass canonical typed objects (`OhlcvBar`, `MoveObservation`, `CreditLadder`) into `scripts/common/core_analysis/`.
3. **Preserve cache-key uniformity:** Use canonical query parameters (`interval=1d&limit=260` for OHLCV, `interval=1d&limit=60` for MOVE) so downstream DAG monitors hit `FileTauricCache` instead of spending duplicate daily quota.
4. **Fail closed & degrade gracefully:** Every Tauric call must be isolated per symbol/endpoint. Missing `TAURIC_API_KEY` or `404` (`not_published` / `not_supported`) must degrade cleanly without crashing the monitor or polluting CSV history with fabricated zeros.
5. **Wire CI workflows consistently:** Any monitor that reads `TAURIC_API_KEY` must have `TAURIC_API_KEY: ${{ secrets.TAURIC_API_KEY }}` in both `.github/workflows/daily-monitors-dag.yml` and its manual `*-daily-monitor.yml` workflow.

---

## 4. Error Classification & Provenance Contract

Use `parse_tauric_http_error(exc, style="standard" | "compact")` from [`tauric/client.py`](../../scripts/common/tauric/client.py) to convert `httpx.HTTPStatusError` (or legacy `urllib.error.HTTPError` mocks) into `(reason, retryable)` for `Feed Provenance & Health`:

| Tauric Error Envelope (`error.retry`) | `style="standard"` (`fedwatch`, `positioning`, `stock`, `cybersecurity`) | `style="compact"` (`ai-credit`) | `retryable` |
| :--- | :--- | :--- | :---: |
| `never` / `change_request` (e.g. `404 not_published`, `not_supported`) | `"{code}"` | `"http_{status} ({code})"` | `False` |
| `later` / `soon` / `immediate` / `always` / `backoff` | `"{code} (HTTP {status})"` | `"http_{status} ({code})"` | `True` |
| Non-JSON / non-envelope HTTP or transport error | Delegates to `classify_fetch_error(exc, style=...)` | Delegates to `classify_fetch_error(exc, style="compact")` | Per HTTP status |
