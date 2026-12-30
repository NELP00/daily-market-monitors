# Cloud GPU Rental Pricing Monitor (`v2`) — Architecture, Methodology & Provenance Spec

**Document Version:** `2.3`  
**Effective Date:** `2026-12-29`  
**Status:** Normative peer-review specification for [`scripts/monitors/monitor_gpu_rent.py`](../../../scripts/monitors/monitor_gpu_rent.py), [`scripts/templates/gpu_rent_report.md.j2`](../../../scripts/templates/gpu_rent_report.md.j2), and [`.github/workflows/gpu-rent-daily-monitor.yml`](../../../.github/workflows/gpu-rent-daily-monitor.yml)  
**Verified By:** [`tests/python/monitors/test_monitor_gpu_rent.py`](../../../tests/python/monitors/test_monitor_gpu_rent.py), [`tests/python/test_common.py`](../../../tests/python/test_common.py) (`test_svg_and_gpu_rent_jinja2_templates`), [`tests/web/check_summary_contract.js`](../../../tests/web/check_summary_contract.js), [`scripts/ops/verify_gates.py`](../../../scripts/ops/verify_gates.py)  
**Consumer Contract:** [`web/server.js`](../../../web/server.js) (`extractSummaryMetrics`, `MACRO_MONITORS[].scheduleHkt = '06:20 HKT'`), [`web/app.js`](../../../web/app.js) (`IMPAIRED` Collateral Regime → `11.25%` neocloud sub-cap), [`monitor_ai_credit.py`](../../../scripts/monitors/monitor_ai_credit.py) (collateral coverage + `gpu-market-index.csv` fallback), [`monitor_stock.py`](../../../scripts/monitors/monitor_stock.py) (`NBIS` pricing power & AI compute demand pulse)

---

## 1. Single Purpose, Model Tiers & Validation Disclosure

`monitor_gpu_rent.py` runs **first** in the daily cron DAG at **`22:20 UTC` (`06:20 HKT`)**, capturing the **5 highest-value non-redundant public feeds** (`Ornn OCPI`, `Ornn OTPI`, `Gloom Data GPU Index & Daily Settle`, `Nebius AI Cloud`, `CoreWeave`) across core institutional training/inference tiers (`B300`, `B200`, `H200 SXM`, `H100 SXM`, plus `A100 SXM4` & `RTX PRO 6000 WS` on Ornn) plus **AI inference output pricing** (`Closed` vs. `Open` weight-class composites and 4 frontier labs), persisting dual CSV histories for downstream collateral and pricing-power analytics.

| Tier | Definition | Examples in `monitor_gpu_rent.py` |
| :--- | :--- | :--- |
| **Tier A — Transacted Benchmarks & Direct Quotes** | Settled trades, published rate cards & clearing proxies | **Ornn OCPI** volume-weighted winsorized transacted neocloud settles (Bloomberg `ORNNH100`, `ORNNB200`; 6 institutional GPUs, consumer `RTX 5090` excluded), **Ornn OTPI** OpenRouter-backed volume-weighted `$/Mtok` inference output pricing (`closed` 3-lab & `open` 8-lab composites + 4 frontier labs), **Gloom Data** multi-cloud list index & daily settle (`b300`, `b200`, `h200`, `h100`), **Nebius** on-demand (`NBIS`), **CoreWeave** on-demand/spot/`NVL72` (`CRWV`). |
| **Tier B — Comparative Spread & Drift Ratios** | Deterministic relative differences | Ornn OCPI 5D-median-smoothed `30D` drift (primary collateral drift signal), `DoD (1D)` / `WoW (1W)` / `MoM (1M)` / `3M (90D)` deltas across all 6 institutional GPUs, Ornn OTPI 5D-median-smoothed `1W`/`1M`/`3M` deltas + `Closed / Open` frontier premium ratio (`5D med`, spot, and `3M ago` baseline), same-vendor Gloom `List→Settle` spread (never mixing vendors), YoY / launch % change vs. Dec 2025 base, Nebius vs. Ornn OCPI / Gloom Index / CoreWeave %. |
| **Tier C — Qualitative Signal Flags & Collateral Regime** | Desk-readable pricing-power commentary & neocloud haircut banner | `evaluate_gpu_collateral_regime` (`DATA UNAVAILABLE`, `IMPAIRED — 0.75x NEOCLOUD HAIRCUT`, `SOFTENING — WATCH`, `STABLE / FIRM` — strictly GPU rental clearing drift / same-vendor Gloom `List→Settle`, unchanged by OTPI), `_build_otpi_section` frontier-vs-open diagnostic callout (`Frontier Warning` / `Bifurcated` / `Firm` / `Softening`), and `_build_pricing_signals` narrative bullets. |

> **Validation Status Disclosure:** Deterministically verified by 8 unit-test methods in [`tests/python/monitors/test_monitor_gpu_rent.py`](../../../tests/python/monitors/test_monitor_gpu_rent.py), Jinja2 template verification in [`tests/python/test_common.py`](../../../tests/python/test_common.py), and `check_summary_contract.js`. Public list/spot/transacted index rates and OpenRouter-backed token prices are explicitly disclosed as proxies rather than private multi-year take-or-pay cluster contracts or direct enterprise API spend.

---

## 2. Architecture, 5 Curated Sources & Jinja2 Rendering

- **Runtime:** Python 3.12 via locked [`uv`](../../../pyproject.toml) 5-package runtime allowlist (`httpx`, `tenacity`, `pydantic`, `beautifulsoup4`, `jinja2`). Uses `GpuRentConfig` / `config_from_env`, `collect_feeds_parallel`, `load_csv_by_date` / `write_csv_rows`, `render_svg_document`, `render_template`, `classify_fetch_error` / `make_feed_state` / `render_feed_provenance_markdown`, `parse_float`, `HKT`, `emit_report_output`, and `dispatch_webhook_safe` from [`scripts/common/`](../../../scripts/common/__init__.py).
- **Template-Driven Report:** `build_markdown()` prepares structured view models via `evaluate_gpu_collateral_regime`, `_build_ornn_rows`, `_build_gloom_index_rows`, `_build_provider_rows`, `_build_reserved_lines`, `_build_otpi_section`, `_build_pricing_signals`, and `render_feed_provenance_markdown` (`FEED_PROVENANCE_ORDER`: `ornn`, `ornn_otpi`, `gloom_index`, `nebius`, `coreweave`), then renders [`scripts/templates/gpu_rent_report.md.j2`](../../../scripts/templates/gpu_rent_report.md.j2) placing `### Feed Provenance & Health` immediately **before** the literal final `### Coverage Boundary — What Free Public Data Cannot Observe` heading checked by `verify_gates.py`.
- **Schedule:** Daily Wave 1 in [`daily-monitors-dag.yml`](../../../.github/workflows/daily-monitors-dag.yml) (`20 22 * * *` / `22:20 UTC` / `06:20 HKT`); manual `workflow_dispatch` via [`gpu-rent-daily-monitor.yml`](../../../.github/workflows/gpu-rent-daily-monitor.yml); commits via `.github/actions/commit-monitor-data` with `[skip ci]`.

### Five Curated Public Pricing Sources

| Source | Endpoint | Fetcher | Role & Extracted Fields |
| :--- | :--- | :--- | :--- |
| **Ornn OCPI** | `https://api.ornnai.com/api/daily-index/all` + `/api/gpu/{gpu}/index-history` | `fetch_ornn_ocpi` | Primary transacted clearing benchmark & 90D daily history (`DoD 1D`, `WoW 1W`, `MoM 1M`, `3M 90D`) for all 6 institutional GPUs (`B300`, `B200`, `H200 SXM`, `H100 SXM`, `A100 SXM4`, `RTX PRO 6000 WS`); `ORNNH100`/`ORNNB200` on Bloomberg. |
| **Ornn OTPI** | `https://api.ornnai.com/api/otpi/weight-class?startDate=...&endDate=...` + `/api/otpi?startDate=...&endDate=...` | `fetch_ornn_otpi` | Inference **output** pricing (`$/Mtok`, trailing ~91D free window via `delta=95` clamp): 11-lab `closed` (3) vs. `open` (8) weight-class composites + 4 frontier labs (`anthropic`, `google`, `openai`, `deepseek`). Uses **5D-median smoothing** (`_ornn_smoothed_pct_chg`) for `1W`/`1M`/`3M` deltas to damp single-day model-mix spikes. |
| **Gloom Index & Settle** | `https://gloom.sh/gpu-prices/{b300,b200,h200,h100}` | `fetch_gloom_gpu_index` | Multi-cloud posted list benchmark, `2025-01+` monthly backfill, and same-vendor `List→Settle` discounting overhang. |
| **Nebius (`NBIS`)** | `https://nebius.com/prices` | `fetch_nebius_prices` | Direct portfolio holding pricing power (`B300`, `B200`, `H200 SXM`, `H100 SXM`, `L40S` on-demand). |
| **CoreWeave (`CRWV`)** | `https://www.coreweave.com/pricing` | `fetch_coreweave_prices` | Primary AI credit-stress peer (`B300`, `B200`, `H200 SXM`, `H100 SXM`, `A100 SXM`, `L40S` OD/Spot + `GB200`/`GB300 NVL72` racks). |

### Retired Feeds (Removed in `v2.2`)

- **Lambda (`lambda.ai/pricing`):** Fragile HTML table scraper; zero downstream consumers; already represented in Gloom's 14-cloud list index.
- **RunPod (`api.runpod.io/graphql`):** Retail/developer pod rate card; zero downstream consumers.
- **Vast.ai (`console.vast.ai/api/v0/bundles/`):** Thin P2P spot marketplace (often 2–4 H100 SXM GPUs causing ±15–20% noise); superseded by Ornn OCPI + CoreWeave Spot.
- **Gloom Overview (`gloom.sh/gpu-prices`):** Redundant extra HTML scrape; `A100` and `RTX PRO 6000` already ship inside Ornn's single JSON call.
- **Google News RSS (`news.google.com/rss/search`):** Uncurated keyword query returning off-topic articles (e.g. cloud-seeding rain news); curated `NBIS`/`CRWV` news and filings already live in `monitor_stock.py` and `monitor_ai_credit.py`.
- **Ornn `RTX 5090`:** Consumer gaming GPU excluded from `ORNN_EXTRA_GPUS` so OCPI tracks institutional tiers only.

### Collateral Regime Drift Precedence

`evaluate_gpu_collateral_regime()` classifies `DATA UNAVAILABLE` / `IMPAIRED — 0.75x NEOCLOUD HAIRCUT` / `SOFTENING — WATCH` / `STABLE / FIRM` using:
1. **Priority 1 — `Ornn OCPI 30D`:** 5D-median-smoothed ~30D drift (`_ornn_smoothed_30d_drift`) across `B300`, `B200`, `H100 SXM` (suppresses single-day holiday/thin-deal ticks).
2. **Priority 2 — `CSV Settle 30D`:** Dated CSV history (`ornn_*` if ≥5 valid days, else Gloom `settle_*` if ≥5 valid days).
3. **Priority 3 — `Gloom Index 30D`:** Fallback to `gpu-market-index.csv` list index drift.
- **`List→Settle` Spread:** Strictly **same-vendor Gloom only** (`settle_latest / latest - 1`) — never mixes Gloom's hyperscaler-blended list index with Ornn's neocloud-only OCPI settle.
- **OTPI Role (Diagnostic Context Only):** Ornn OTPI does **not** alter `evaluate_gpu_collateral_regime()` thresholds (`pm-decision-framework.md §4.1`); it pairs with OCPI to distinguish commodity/open-weight deflation (`open` falling while `closed` holds firm) from frontier AI demand erosion (`closed` 1M 5D-median `≤ -15%`).

```mermaid
flowchart LR
    subgraph Sources["5 Curated Free Public Sources"]
        OR["Ornn OCPI API\n(Transacted + 90D Hist)"]
        OT["Ornn OTPI API\n(Closed/Open + 4 Labs)"]
        GL["Gloom GPU Index\n& Daily Settle"]
        NB["Nebius\n(NBIS Holding)"]
        CW["CoreWeave\n(CRWV Peer + NVL72)"]
    end

    subgraph Core["monitor_gpu_rent.py + Jinja2"]
        BM["build_markdown\n(collateral + OTPI + provenance)"]
        TPL["gpu_rent_report.md.j2"]
    end

    subgraph Out["Artifacts & Downstream Consumers"]
        MD["data/reports/gpu-rent.md"]
        CSV1["data/gpu-rent-history.csv (19 cols)"]
        CSV2["data/gpu-market-index.csv (6 cols)"]
        SVG["data/gpu-rent-trend.svg (920x640 dual-panel)"]
        AIC["ai-credit (06:30 HKT)"]
        STK["stocks / NBIS (06:45 HKT)"]
    end

    OR & OT & GL & NB & CW --> BM --> TPL --> MD
    OR & OT & GL & NB & CW --> CSV1 --> AIC & STK
    GL --> CSV2 --> AIC
    GL & OR & NB --> SVG
```

---

## 3. CSV Persistence Schemas & SVG Chart

1. **`data/gpu-rent-history.csv` (19 columns, allowlisted via `!data/gpu-rent-history.csv`):**
   ```text
   date,nebius_b300,nebius_b200,nebius_h200,nebius_h100,coreweave_b300,coreweave_b200,coreweave_h200,coreweave_h100,settle_b300,settle_b200,settle_h200,settle_h100,ornn_b300,ornn_b200,ornn_h200,ornn_h100,otpi_closed,otpi_open
   ```
   `otpi_closed` and `otpi_open` persist 4-decimal `$/Mtok` weight-class settles for long-horizon tracking past Ornn's rolling 91-day free window. Retired `lambda_*`, `runpod_*`, and `vast_*` columns had zero downstream consumers.
2. **`data/gpu-market-index.csv` (6 columns, allowlisted via `!data/gpu-market-index.csv`):**
   ```text
   date,granularity,b300_idx,b200_idx,h200_idx,h100_idx
   ```
   Used by `monitor_ai_credit.py` as a fallback collateral-drift series whenever daily `gpu-rent-history.csv` has `< 5d` of clearing-settle history.
3. **SVG Chart (`data/gpu-rent-trend.svg`, `generate_trend_svg`):** Dual-panel **`920 × 640 px`** dark-theme vector SVG rendered via `render_svg_document`: **Top panel** = Ornn OCPI 90D daily transacted trend (`1D / 1W / 1M` legend callouts + Nebius OD diamonds); **Bottom panel** = Gloom multi-cloud posted list index (`2025-01` → present, Ornn squares + Nebius diamonds). Falls back cleanly to single-panel **`880 × 390 px`** when Ornn 90D history is unavailable.

---

## 4. Downstream Contracts (`web/server.js` & Cross-Monitor)

Verbatim regexes executed by `extractSummaryMetrics` in [`web/server.js`](../../../web/server.js#L305-L311) (unscoped, **first-match-wins**):

| Summary Field | Exact Regex in `web/server.js` | Producer Output (`gpu_rent_report.md.j2`) |
| :--- | :--- | :--- |
| `b200` | `/\|\s*\*\*B200\*\*\s*\|\s*\*\*\$([\d.]+)\*\*/` | Direct Neocloud Rates row: `\| **B200** \| **$x.xx** \| ...` |
| `h200` | `/\|\s*\*\*H200 SXM\*\*\s*\|\s*\*\*\$([\d.]+)\*\*/` | Direct Neocloud Rates row: `\| **H200 SXM** \| **$x.xx** \| ...` |
| `h100` | `/\|\s*\*\*H100 SXM\*\*\s*\|\s*\*\*\$([\d.]+)\*\*/` | Direct Neocloud Rates row: `\| **H100 SXM** \| **$x.xx** \| ...` |

> **Regex Non-Collision Invariant:** Ornn OCPI table rows intentionally format column 2 as `**$x.xx/hr**` (including `/hr` inside `**...**`), and Ornn OTPI rows use non-GPU labels formatted as `**$0.xxxx/Mtok**`, so `web/server.js`'s unscoped regex skips both Ornn tables and cleanly extracts **Nebius** on-demand prices.

- **Interactive Dashboard Chart (`GET /api/ornn-ocpi-trend`):** [`web/server.js`](../../../web/server.js) also exposes a 15-minute cached, zero-key Node.js 22 proxy to Ornn OCPI (`/api/daily-index/all` + 6 institutional `/api/gpu/{gpu}/index-history` series) with stale-while-error fallback, powering the interactive **Ornn OCPI Clearing Trend** widget (`1W`/`1M`/`3M`, `Core 4`/`All 6`, `Nebius OD` diamonds, clickable legend, hover crosshair) inside the **GPU Rent** tab of [`web/app.js`](../../../web/app.js).

---

## 5. Failure Mode & Effects Analysis (FMEA)

| Failure Mode | Mitigation / Fallback Behavior |
| :--- | :--- |
| One or more feeds timeout or change schema | Each `fetch_*` degrades independently to `{}` (and `fetch_ornn_otpi` degrades independently per endpoint: `weight-class` vs. per-lab) and records `ok`/`degraded`/`unavailable` in `feed_states`; `build_markdown()` omits missing sections or renders `"—"` cells + `### Feed Provenance & Health` without crashing. |
| Single-day holiday/thin-deal tick on Ornn OCPI | `_ornn_smoothed_30d_drift` uses 5D-median smoothing on `>=10` daily points so a single outlier print cannot falsely trigger `IMPAIRED`. |
| Single-day model-mix spike on Ornn OTPI | Because OTPI is **not mix-purged** (flagship vs. mini/flash routing or output/input share shifts can swing a lab ±50–100% in 1 day), `_ornn_smoothed_pct_chg` computes **5D-median-smoothed** `1W`/`1M`/`3M` deltas and displays `5D Med` alongside raw spot. |
| OpenRouter sampling bias on Ornn OTPI | Disclosed directly in `COVERAGE_BOUNDARY`: OTPI captures OpenRouter paid API router flow only — not direct enterprise Bedrock/Azure/Vertex contracts or consumer subscriptions. |
| Cross-vendor basis false alarm | `List→Settle` uses Gloom list vs. Gloom settle only; Ornn OCPI is compared against Nebius and tracked via its own `30D`/`90D` history. |
| `< 5d` daily settle history in `gpu-rent-history.csv` | Downstream `monitor_ai_credit.py` falls back to monthly trend from `gpu-market-index.csv` with explicit provenance disclosure. |
| Template edit drops Coverage Boundary or table formatting | Caught by `verify_gates.py` (`coverage-boundary` template scan) and `tests/web/check_summary_contract.js`. |

---

## 6. Coverage Boundary & Traceability Matrix

### Coverage Boundary (rendered from `COVERAGE_BOUNDARY` in [`gpu_rent_report.md.j2`](../../../scripts/templates/gpu_rent_report.md.j2))
- **Multi-Year Reserved / Take-or-Pay Cluster Pricing:** Ornn OCPI transacted neocloud settles (free tier capped at 90D history), Gloom list/settle proxies, and Nebius/CoreWeave rate cards do not observe negotiated 3–5 year bare-metal deals (`10k+` GPUs).
- **Real Fleet Utilization, Queue Depth & Sell-Through:** List rates can remain sticky while utilization softens (or firm only on thin spot inventory); true utilization and GPU-hour gross margins only surface quarterly in earnings or channel checks.
- **Inference Token Mix, Volume & Direct Enterprise Spend (Ornn OTPI Blind Spots):** OpenRouter-backed, non-mix-purged token prices (trailing 90D free window, no `OTVI`/`WCI` volume or request intensity, no direct enterprise AWS/Azure/GCP contracts or consumer subscriptions).

### Invariant → Test Traceability

| Invariant | Verification |
| :--- | :--- |
| Collateral regime classification, Ornn 5D-median smoothing & provenance order | `test_collateral_regime_classification_and_provenance_order` in [`test_monitor_gpu_rent.py`](../../../tests/python/monitors/test_monitor_gpu_rent.py) |
| Ornn OCPI parsing, `RTX 5090` filter, 19-col CSV & dual/single-panel SVG | `test_ornn_ocpi_parsing_rendering_and_csv` in [`test_monitor_gpu_rent.py`](../../../tests/python/monitors/test_monitor_gpu_rent.py) |
| Ornn OTPI parsing, 5D-median spike damping, `Closed/Open` callout, signal bullet & 4-dec CSV | `test_ornn_otpi_parsing_smoothing_rendering_and_csv` in [`test_monitor_gpu_rent.py`](../../../tests/python/monitors/test_monitor_gpu_rent.py) |
| Graceful full-outage, OCPI-error & OTPI partial/total-error degradation | `test_degrades_gracefully_with_no_provider_data`, `test_ornn_ocpi_degrades_gracefully_on_error`, `test_ornn_otpi_degrades_gracefully_on_partial_and_total_error` in [`test_monitor_gpu_rent.py`](../../../tests/python/monitors/test_monitor_gpu_rent.py) |
| Domain-specific Coverage Boundary (incl. Ornn OTPI) as final section | `test_coverage_boundary_is_domain_specific_and_last_section` in [`test_monitor_gpu_rent.py`](../../../tests/python/monitors/test_monitor_gpu_rent.py) + `verify_gates.py` |
| Dashboard regex non-collision (`B200`, `H200 SXM`, `H100 SXM` match Nebius, not Ornn OCPI/OTPI) | `test_summary_rows_match_dashboard_regexes` in [`test_monitor_gpu_rent.py`](../../../tests/python/monitors/test_monitor_gpu_rent.py) + `node tests/web/check_summary_contract.js` |
| Jinja2 template rendering & Gloom base/YoY formatting | `test_svg_and_gpu_rent_jinja2_templates` in [`tests/python/test_common.py`](../../../tests/python/test_common.py) |
