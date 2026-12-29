# Cloud GPU Rental Pricing Monitor (`v2`) — Architecture, Methodology & Provenance Spec

**Document Version:** `2.1`  
**Effective Date:** `2026-12-29`  
**Status:** Normative peer-review specification for [`scripts/monitors/monitor_gpu_rent.py`](../../../scripts/monitors/monitor_gpu_rent.py), [`scripts/templates/gpu_rent_report.md.j2`](../../../scripts/templates/gpu_rent_report.md.j2), and [`.github/workflows/gpu-rent-daily-monitor.yml`](../../../.github/workflows/gpu-rent-daily-monitor.yml)  
**Verified By:** [`tests/python/monitors/test_monitor_gpu_rent.py`](../../../tests/python/monitors/test_monitor_gpu_rent.py), [`tests/python/test_common.py`](../../../tests/python/test_common.py) (`test_svg_and_gpu_rent_jinja2_templates`), [`tests/web/check_summary_contract.js`](../../../tests/web/check_summary_contract.js), [`scripts/ops/verify_gates.py`](../../../scripts/ops/verify_gates.py)  
**Consumer Contract:** [`web/server.js`](../../../web/server.js) (`extractSummaryMetrics`, `MACRO_MONITORS[].scheduleHkt = '06:20 HKT'`), [`web/app.js`](../../../web/app.js) (`IMPAIRED` Collateral Regime → `11.25%` neocloud sub-cap), [`monitor_ai_credit.py`](../../../scripts/monitors/monitor_ai_credit.py) (collateral coverage + `gpu-market-index.csv` fallback), [`monitor_stock.py`](../../../scripts/monitors/monitor_stock.py) (`NBIS` pricing power & AI compute demand pulse)

---

## 1. Single Purpose, Model Tiers & Validation Disclosure

`monitor_gpu_rent.py` runs **first** in the daily cron DAG at **`22:20 UTC` (`06:20 HKT`)**, capturing free public on-demand, reserved, and spot hourly rental quotes across 6 cloud/index sources (`B300`, `B200`, `H200 SXM`, `H100 SXM` plus broader AMD/inference tiers), persisting dual CSV histories for downstream collateral/pricing-power analytics.

| Tier | Definition | Examples in `monitor_gpu_rent.py` |
| :--- | :--- | :--- |
| **Tier A — Direct Published Quotes / Clearing Proxies** | Exact listed hourly rates & API quotes | Nebius on-demand, CoreWeave on-demand/spot, Lambda on-demand/reserved, RunPod Secure Cloud GraphQL, Vast.ai spot bundles median/min/availability, Gloom multi-cloud index & daily settle proxies (`b300`, `b200`, `h200`, `h100`). |
| **Tier B — Comparative Spread Ratios** | Deterministic relative differences | List→Settle spread, YoY / launch % change vs. Dec 2025 base, Nebius vs. public market index premium/discount %. |
| **Tier C — Qualitative Signal Flags & Collateral Regime** | Desk-readable pricing-power commentary & neocloud haircut banner | `evaluate_gpu_collateral_regime` (`DATA UNAVAILABLE`, `IMPAIRED — 0.75x NEOCLOUD HAIRCUT`, `SOFTENING — WATCH`, `STABLE / FIRM`) + `_build_pricing_signals` narrative bullets. |

> **Validation Status Disclosure:** Deterministically verified by 4 unit-test suites in [`tests/python/monitors/test_monitor_gpu_rent.py`](../../../tests/python/monitors/test_monitor_gpu_rent.py), Jinja2 template verification in [`tests/python/test_common.py`](../../../tests/python/test_common.py), and `check_summary_contract.js`. Public list/spot rates are explicitly disclosed as proxies rather than private multi-year take-or-pay cluster contracts.

---

## 2. Architecture, Sources & Jinja2 Rendering

- **Runtime:** Python 3.12 via locked [`uv`](../../../pyproject.toml) 5-package runtime allowlist (`httpx`, `tenacity`, `pydantic`, `beautifulsoup4`, `jinja2`). Uses `load_csv_by_date` / `write_csv_rows`, `render_svg_document`, `render_template`, `classify_fetch_error` / `make_feed_state` / `render_feed_provenance_markdown`, `parse_float`, and `HKT` from [`scripts/common/`](../../../scripts/common/__init__.py).
- **Template-Driven Report:** `build_markdown()` prepares structured view models via `evaluate_gpu_collateral_regime`, `_build_gloom_index_rows`, `_build_provider_rows`, `_build_reserved_lines`, `_build_pricing_signals`, and `render_feed_provenance_markdown` (`FEED_PROVENANCE_ORDER`: `gloom_index`, `nebius`, `coreweave`, `lambda`, `runpod`, `vast`, `gpu_news`), then renders [`scripts/templates/gpu_rent_report.md.j2`](../../../scripts/templates/gpu_rent_report.md.j2) placing `### Feed Provenance & Health` immediately **before** the literal final `### Coverage Boundary — What Free Public Data Cannot Observe` heading checked by `verify_gates.py`.
- **Schedule:** Daily Wave 1 in [`daily-monitors-dag.yml`](../../../.github/workflows/daily-monitors-dag.yml) (`20 22 * * *` / `22:20 UTC` / `06:20 HKT`); manual `workflow_dispatch` via [`gpu-rent-daily-monitor.yml`](../../../.github/workflows/gpu-rent-daily-monitor.yml); commits via `.github/actions/commit-monitor-data` with `[skip ci]`.

### Six Free Public Pricing Sources (+ News RSS)

| Source | Endpoint | Fetcher | Extracted GPUs / Fields |
| :--- | :--- | :--- | :--- |
| **Nebius** | `https://nebius.com/prices` | `fetch_nebius_prices` | `B300`, `B200`, `H200`, `H100` on-demand |
| **CoreWeave** | `https://www.coreweave.com/pricing` | `fetch_coreweave_prices` | `B300`, `B200`, `H200`, `H100` on-demand & spot |
| **Lambda** | `https://lambda.ai/pricing` | `fetch_lambda_prices` | `B300`, `B200`, `H100` on-demand + reserved cluster lines |
| **RunPod** | `https://api.runpod.io/graphql` | `fetch_runpod_prices` | `B300`, `B200`, `H200`, `H100` Secure Cloud |
| **Vast.ai** | `https://console.vast.ai/api/v0/bundles/` | `fetch_vast_spot_prices` | `B300`, `B200`, `H200`, `H100` spot median, min, avail count |
| **Gloom Index** | `https://gloom.sh/gpu-prices` & `/{slug}` | `fetch_gloom_overview`, `fetch_gloom_gpu_index` | `b300`, `b200`, `h200`, `h100` monthly base + daily settle; AMD/inference overview |
| **News RSS** | Google News RSS | `fetch_gpu_pricing_news` | Top 5 GPU compute & neocloud pricing headlines |

```mermaid
flowchart LR
    subgraph Sources["6 Free Cloud / Index Sources"]
        NB["Nebius"]
        CW["CoreWeave"]
        LM["Lambda"]
        RP["RunPod GraphQL"]
        VA["Vast.ai Bundles"]
        GL["Gloom GPU Index\n& Daily Settle"]
    end

    subgraph Core["monitor_gpu_rent.py + Jinja2"]
        BM["build_markdown\n(collateral + provenance + 4 _build_* helpers)"]
        TPL["gpu_rent_report.md.j2"]
    end

    subgraph Out["Artifacts & Downstream Consumers"]
        MD["data/reports/gpu-rent.md"]
        CSV1["data/gpu-rent-history.csv (24 cols)"]
        CSV2["data/gpu-market-index.csv (6 cols)"]
        SVG["data/gpu-rent-trend.svg (880x390)"]
        AIC["ai-credit (06:30 HKT)"]
        STK["stocks / NBIS (06:45 HKT)"]
    end

    NB & CW & LM & RP & VA & GL --> BM --> TPL --> MD
    NB & CW & LM & RP & VA & GL --> CSV1 --> AIC & STK
    GL --> CSV2 --> AIC
    GL & NB --> SVG
```

---

## 3. CSV Persistence Schemas & SVG Chart

1. **`data/gpu-rent-history.csv` (24 columns, allowlisted via `!data/gpu-rent-history.csv`):**
   ```text
   date,nebius_b300,nebius_b200,nebius_h200,nebius_h100,coreweave_b300,coreweave_b200,coreweave_h200,coreweave_h100,lambda_b300,lambda_b200,lambda_h100,runpod_b300,runpod_b200,runpod_h200,runpod_h100,vast_b300,vast_b200,vast_h200,vast_h100,settle_b300,settle_b200,settle_h200,settle_h100
   ```
2. **`data/gpu-market-index.csv` (6 columns, allowlisted via `!data/gpu-market-index.csv`):**
   ```text
   date,granularity,b300_idx,b200_idx,h200_idx,h100_idx
   ```
   Used by `monitor_ai_credit.py` as a fallback collateral-drift series whenever daily `gpu-rent-history.csv` has `< 5d` of clearing-settle history.
3. **SVG Chart (`data/gpu-rent-trend.svg`, `generate_trend_svg`):** `880 × 390 px`, rendered via `render_svg_document(width, height, svg, background="#0f172a", radius=12, stroke="#1e293b", ...)`.

---

## 4. Downstream Contracts (`web/server.js` & Cross-Monitor)

Verbatim regexes executed by `extractSummaryMetrics` in [`web/server.js`](../../../web/server.js#L305-L311):

| Summary Field | Exact Regex in `web/server.js` | Producer Output (`gpu_rent_report.md.j2`) |
| :--- | :--- | :--- |
| `b200` | `/\|\s*\*\*B200\*\*\s*\|\s*\*\*\$([\d.]+)\*\*/` | Live Provider Rates row: `\| **B200** \| **$x.xx** \| ...` |
| `h200` | `/\|\s*\*\*H200 SXM\*\*\s*\|\s*\*\*\$([\d.]+)\*\*/` | Live Provider Rates row: `\| **H200 SXM** \| **$x.xx** \| ...` |
| `h100` | `/\|\s*\*\*H100 SXM\*\*\s*\|\s*\*\*\$([\d.]+)\*\*/` | Live Provider Rates row: `\| **H100 SXM** \| **$x.xx** \| ...` |

---

## 5. Failure Mode & Effects Analysis (FMEA)

| Failure Mode | Mitigation / Fallback Behavior |
| :--- | :--- |
| One or more cloud pricing pages change HTML or timeout | Each `fetch_*` degrades independently to `{}` / `[]`, records `ok`/`degraded`/`unavailable` in `feed_states`, and `build_markdown()` renders `"—"` cells + `### Feed Provenance & Health` without crashing (`test_degrades_gracefully_with_no_provider_data`). |
| `< 5d` daily settle history in `gpu-rent-history.csv` | Downstream `monitor_ai_credit.py` falls back to monthly trend from `gpu-market-index.csv` with explicit provenance disclosure. |
| Template edit drops Coverage Boundary or table formatting | Caught by `verify_gates.py` (`coverage-boundary` template scan) and `tests/web/check_summary_contract.js`. |

---

## 6. Coverage Boundary & Traceability Matrix

### Coverage Boundary (rendered from `COVERAGE_BOUNDARY` in [`gpu_rent_report.md.j2`](../../../scripts/templates/gpu_rent_report.md.j2))
- **Multi-Year Reserved / Take-or-Pay Cluster Pricing:** Public pages show on-demand / spot list rates and Gloom clearing proxies; negotiated 3–5 year bare-metal deals (`10k+` GPUs) do not print publicly.
- **Real Fleet Utilization, Queue Depth & Sell-Through:** List rates can remain sticky while utilization softens (or firm on thin spot inventory); true utilization and GPU-hour gross margins only surface quarterly in earnings or channel checks.

### Invariant → Test Traceability

| Invariant | Verification |
| :--- | :--- |
| Collateral regime classification & provenance table ordering | `test_collateral_regime_classification_and_provenance_order` in [`test_monitor_gpu_rent.py`](../../../tests/python/monitors/test_monitor_gpu_rent.py) |
| Graceful full-outage degradation | `test_degrades_gracefully_with_no_provider_data` in [`test_monitor_gpu_rent.py`](../../../tests/python/monitors/test_monitor_gpu_rent.py) |
| Domain-specific Coverage Boundary as final section | `test_coverage_boundary_is_domain_specific_and_last_section` in [`test_monitor_gpu_rent.py`](../../../tests/python/monitors/test_monitor_gpu_rent.py) + `verify_gates.py` |
| Dashboard regex rows (`B200`, `H200 SXM`, `H100 SXM`) | `test_summary_rows_match_dashboard_regexes` in [`test_monitor_gpu_rent.py`](../../../tests/python/monitors/test_monitor_gpu_rent.py) + `node tests/web/check_summary_contract.js` |
| Jinja2 template rendering & Gloom base/YoY formatting | `test_svg_and_gpu_rent_jinja2_templates` in [`tests/python/test_common.py`](../../../tests/python/test_common.py) |
