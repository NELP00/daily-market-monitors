# Cloud GPU Rental Pricing Monitor — Architecture, Methodology & Provenance

Normative for [`monitor_gpu_rent.py`](../../../scripts/monitors/monitor_gpu_rent.py), [`gpu_rent/{charts,ornn,report_context}.py`](../../../scripts/monitors/gpu_rent/__init__.py), [`gpu_rent_report.md.j2`](../../../scripts/templates/gpu_rent_report.md.j2), and [`gpu-rent-daily-monitor.yml`](../../../.github/workflows/gpu-rent-daily-monitor.yml). Tests: [`test_monitor_gpu_rent.py`](../../../tests/python/monitors/test_monitor_gpu_rent.py), [`test_common.py`](../../../tests/python/test_common.py) (`test_svg_and_gpu_rent_jinja2_templates`), [`check_summary_contract.js`](../../../tests/web/check_summary_contract.js), [`verify_gates.py`](../../../scripts/ops/verify_gates.py). Consumers: [`web/server.js`](../../../web/server.js) (`extractSummaryMetrics`, `scheduleHkt`, `/api/ornn-{ocpi,otpi}-trend`), [`web/app.js`](../../../web/app.js) (`IMPAIRED` → `11.25%` neocloud cap), [`monitor_ai_credit.py`](../../../scripts/monitors/monitor_ai_credit.py), [`monitor_stock.py`](../../../scripts/monitors/monitor_stock.py).

**Scope:** Runs in the daily DAG ([`workflow-loops-and-architecture-spec.md`](../../architecture/workflow-loops-and-architecture-spec.md) §2.1) across **5 curated `$0` public feeds** (Ornn OCPI, Ornn OTPI, Gloom Index/Settle, Nebius, CoreWeave), producing the GPU collateral regime, inference token pricing diagnostics, 2 CSVs, and 2 SVGs for downstream monitors.

## 1. Model Tiers & Architecture

| Tier *(definitions: [`pm-decision-framework.md`](../pm-decision-framework.md) §1)* | Inputs / Rules |
| :--- | :--- |
| **Tier A** | Ornn OCPI volume-weighted winsorized transacted neocloud settles (6 institutional GPUs: `B300`, `B200`, `H200 SXM`, `H100 SXM`, `A100 SXM4`, `RTX PRO 6000 WS`; consumer `RTX 5090` excluded); Ornn OTPI OpenRouter-backed `$/Mtok` output pricing (`closed` 3-lab, `open` 8-lab, 4 frontier labs); Gloom multi-cloud list index & settle (`b300`/`b200`/`h200`/`h100`); Nebius (`NBIS`) OD; CoreWeave (`CRWV`) OD/Spot/`GB200`/`GB300 NVL72`. |
| **Tier B** | Ornn OCPI 5D-median `30D` drift + `1D`/`1W`/`1M`/`3M` deltas; Ornn OTPI 5D-median `1W`/`1M`/`3M` deltas + `Closed/Open` moat ratio; same-vendor Gloom `List→Settle` spread (never mixing vendors); YoY vs. Dec 2025 base; Nebius vs. Ornn/Gloom/CoreWeave %. |
| **Tier C** | `evaluate_gpu_collateral_regime` (`-8%`/`-30%` impaired, `-5%`/`-20%` softening), OTPI diagnostic callouts (`Frontier Warning`, `Bifurcated`, `Firm`, `Softening`), and `_build_pricing_signals` bullets (public rates/OpenRouter are proxies, not private multi-year cluster or enterprise API deals). |

- **Runtime & Rendering:** Python 3.12 ([`pyproject.toml`](../../../pyproject.toml)), `GpuRentConfig` / `config_from_env`, concurrent 5-feed fetch (`collect_feeds_parallel`), view-model builders in [`gpu_rent/report_context.py`](../../../scripts/monitors/gpu_rent/report_context.py), rendered through [`gpu_rent_report.md.j2`](../../../scripts/templates/gpu_rent_report.md.j2) with `### Feed Provenance & Health` (`FEED_PROVENANCE_ORDER`: `ornn`, `ornn_otpi`, `gloom_index`, `nebius`, `coreweave`) placed directly before `### Coverage Boundary`.
- **Schedule & Persistence:** Scheduled via [`daily-monitors-dag.yml`](../../../.github/workflows/daily-monitors-dag.yml) (see [`workflow-loops-and-architecture-spec.md`](../../architecture/workflow-loops-and-architecture-spec.md) §2.1 for wave order & cadence); [`gpu-rent-daily-monitor.yml`](../../../.github/workflows/gpu-rent-daily-monitor.yml) is `workflow_dispatch`-only. Prior CSVs pull from and updated CSVs/SVGs/reports push to **Firestore** via `sync-monitor-firestore` ([`sync_firestore.py`](../../../scripts/ops/sync_firestore.py)); nothing generated is committed to Git.

```mermaid
flowchart LR
    subgraph Sources["5 Curated $0 Public Sources"]
        OR["Ornn OCPI\n(6 Institutional GPUs, 90D)"]
        OT["Ornn OTPI\n(Closed/Open + 4 Labs)"]
        GL["Gloom Index & Settle"]
        NB["Nebius (NBIS)"]
        CW["CoreWeave (CRWV + NVL72)"]
    end

    subgraph Core["monitor_gpu_rent.py + gpu_rent/ + Jinja2"]
        BM["build_markdown & charts.py"]
        TPL["gpu_rent_report.md.j2"]
    end

    subgraph Out["Firestore Artifacts & Downstream Consumers"]
        MD["reports/gpu-rent.md"]
        CSV1["gpu-rent-history.csv (19 cols)"]
        CSV2["gpu-market-index.csv (6 cols)"]
        SVG1["gpu-rent-trend.svg (920x640)"]
        SVG2["gpu-rent-otpi-trend.svg (920x560)"]
        AIC["ai-credit"]
        STK["stocks"]
    end

    OR & OT & GL & NB & CW --> BM --> TPL --> MD
    OR & OT & GL & NB & CW --> CSV1 --> AIC & STK
    GL --> CSV2 --> AIC
    GL & OR & NB --> SVG1
    OT --> SVG2
```

## 2. Sources, Collateral Regime & OTPI Diagnostics

### 2.1 Five Active Feeds (Retired in `v2.2`: Lambda, RunPod, Vast.ai, Gloom Overview, Google News RSS, Ornn `RTX 5090`)

| Source | Endpoint | Fetcher | Extracted Fields |
| :--- | :--- | :--- | :--- |
| **Ornn OCPI** | `api.ornnai.com/api/daily-index/all` + `/api/gpu/{gpu}/index-history` | `fetch_ornn_ocpi` | Primary transacted settles & 90D daily history (`1D`/`1W`/`1M`/`3M`) for 6 institutional GPUs (`ORNNH100`/`ORNNB200` on Bloomberg). |
| **Ornn OTPI** | `api.ornnai.com/api/otpi/weight-class` + `/api/otpi` (`delta=95` → ~91D) | `fetch_ornn_otpi` | Output `$/Mtok`: `closed` (3 labs) vs. `open` (8 labs) + 4 frontier labs (`anthropic`, `google`, `openai`, `deepseek`); 5D-median-smoothed deltas (`_ornn_smoothed_pct_chg`). |
| **Gloom Index** | `gloom.sh/gpu-prices/{b300,b200,h200,h100}` | `fetch_gloom_gpu_index` | Multi-cloud posted list index (`2025-01+` monthly backfill) & same-vendor `List→Settle` spread. |
| **Nebius** | `nebius.com/prices` | `fetch_nebius_prices` | `B300`, `B200`, `H200 SXM`, `H100 SXM`, `L40S` OD rates (`NBIS` pricing power). |
| **CoreWeave** | `coreweave.com/pricing` | `fetch_coreweave_prices` | `B300`, `B200`, `H200 SXM`, `H100 SXM`, `A100 SXM`, `L40S` OD/Spot + `GB200`/`GB300 NVL72`. |

### 2.2 Collateral Regime Precedence (`evaluate_gpu_collateral_regime`)

Drift priority across benchmark GPUs (`B300`, `B200`, `H100 SXM`): (1) **Ornn OCPI 30D** 5D-median-smoothed drift (`_ornn_smoothed_30d_drift`) → (2) **CSV Settle 30D** (`ornn_*` if `>= 5d`, else Gloom `settle_*` if `>= 5d`) → (3) **Gloom Index 30D** (`gpu-market-index.csv`). `List→Settle` is strictly **same-vendor Gloom only** (`settle_latest / latest - 1`).

| Priority | Regime Label | Trigger |
| :-: | :--- | :--- |
| 0 | `DATA UNAVAILABLE` | No Ornn data, no Gloom data, and no settle drifts *(fail-closed, freeze `ai_neocloud` adds)* |
| 1 | `IMPAIRED — 0.75x NEOCLOUD HAIRCUT` | Worst ~30D drift `<= -8.0%` **OR** worst `List→Settle <= -30.0%` (`impaired=True`, `pm-decision-framework.md §4.1`) |
| 2 | `SOFTENING — WATCH` | Worst ~30D drift `<= -5.0%` **OR** worst `List→Settle <= -20.0%` |
| 3 | `STABLE / FIRM` | Otherwise |

- **OTPI Diagnostic Role (`_build_otpi_section`, `0` override on collateral regime):** Classifies 5D-median `closed_30d` / `open_30d` / `open_90d`: `Frontier Warning` (`closed_30d <= -15%`), `Bifurcated` (`closed_30d >= -5%` and (`open_30d <= -8%` or `open_90d <= -20%`)), `Firm` (`closed_30d >= 0%`), else `Softening`.

## 3. Outputs, Web Contracts & Interactive Proxies

- **`data/gpu-rent-history.csv` (19 cols):** `date,nebius_{b300,b200,h200,h100},coreweave_{b300,b200,h200,h100},settle_{b300,b200,h200,h100},ornn_{b300,b200,h200,h100},otpi_closed,otpi_open` (`otpi_*` saved to 4 decimals to extend history past Ornn's ~91D free window).
- **`data/gpu-market-index.csv` (6 cols):** `date,granularity,b300_idx,b200_idx,h200_idx,h100_idx` (`ai-credit` fallback when daily settle history `< 5d`).
- **SVGs ([`gpu_rent/charts.py`](../../../scripts/monitors/gpu_rent/charts.py)):**
  - `data/gpu-rent-trend.svg` (`generate_trend_svg` → `/api/gpu-trend.svg`): **`920 × 640`** dual-panel (Top: Ornn OCPI 90D daily + Nebius OD diamonds; Bottom: Gloom list index `2025-01+` + Ornn squares/Nebius diamonds); falls back to **`880 × 390`** single-panel without Ornn history.
  - `data/gpu-rent-otpi-trend.svg` (`generate_otpi_trend_svg` → `/api/gpu-rent-otpi-trend.svg`): **`920 × 560`** dual-panel 5D-rolling-median SVG (Top: Closed Frontier labs + composite; Bottom: Open-Weight + `Closed/Open` moat; max 90 pts, no-op if `< 2`).
- **Web Summary Contract (`extractSummaryMetrics` in [`web/server.js`](../../../web/server.js), regex SSoT; enforced by [`check_summary_contract.js`](../../../tests/web/check_summary_contract.js)):** Unscoped first-match extraction for `b200`, `h200`, and `h100` (`| **B200** | **$x.xx** |`, `| **H200 SXM** | **$x.xx** |`, `| **H100 SXM** | **$x.xx** |`). *Non-Collision Invariant:* Ornn OCPI formats col 2 as `**$x.xx/hr**` and OTPI uses non-GPU labels (`**$0.xxxx/Mtok**`), so unscoped matches skip both Ornn tables and extract **Nebius** OD rows.
- **Interactive Dashboard Proxies (`web/server.js`):** 15-min cached `$0` proxies with stale-while-error fallback: `GET /api/ornn-ocpi-trend` (OCPI 6 GPUs + Nebius overlay) and `GET /api/ornn-otpi-trend` (OTPI weight-class + 4 labs).

## 4. Failure Modes & Coverage Boundary

| Failure Mode | Mitigation / Fallback |
| :--- | :--- |
| Feed timeout / schema change | Independent degradation per fetcher (and per OTPI endpoint: `weight-class` vs. per-lab) → `feed_states`; missing sections omitted cleanly. |
| Single-day Ornn OCPI / OTPI spike | 5D-median smoothing (`_ornn_smoothed_30d_drift` on `>= 10` pts; `_ornn_smoothed_pct_chg` on OTPI) damps thin-deal or model-mix jumps. |
| Cross-vendor `List→Settle` distortion | Strictly Gloom list vs. Gloom settle only. |
| `< 5d` daily settle CSV history | `evaluate_gpu_collateral_regime` & `monitor_ai_credit.py` fall back to `gpu-market-index.csv`. |
| Template regression | Caught by `verify_gates.py` (`coverage-boundary`, `svg-chain`) and `check_summary_contract.js`. |

**Coverage Boundary (`gpu_rent_report.md.j2` `COVERAGE_BOUNDARY`):** Cannot observe (1) private 3–5 yr take-or-pay bare-metal cluster pricing (`10k+` GPUs; Ornn free history caps at ~90D), (2) real fleet utilization, queue depth, or GPU-hour gross margins, or (3) non-mix-purged inference token volume (`OTVI`/`WCI`) and direct enterprise Bedrock/Azure/Vertex or consumer API spend beyond OpenRouter.

## 5. Invariant → Test Traceability

| Invariant | Verification |
| :--- | :--- |
| Collateral regime thresholds, Ornn 5D-median smoothing & provenance order | `test_collateral_regime_classification_and_provenance_order` ([`test_monitor_gpu_rent.py`](../../../tests/python/monitors/test_monitor_gpu_rent.py)) |
| Ornn OCPI parsing, `RTX 5090` filter, 19-col CSV & dual/single-panel SVG | `test_ornn_ocpi_parsing_rendering_and_csv` |
| Ornn OTPI parsing, 5D-median damping, `Closed/Open` callout & 4-dec CSV | `test_ornn_otpi_parsing_smoothing_rendering_and_csv` |
| Ornn OTPI `920×560` SVG generation & Jinja2 template embedding | `test_ornn_otpi_trend_svg_and_template_embedding` |
| Graceful full-outage, OCPI-error & OTPI partial/total-error degradation | `test_degrades_gracefully_with_no_provider_data`, `test_ornn_ocpi_degrades_gracefully_on_error`, `test_ornn_otpi_degrades_gracefully_on_partial_and_total_error` |
| Coverage Boundary (incl. OTPI) as final section | `test_coverage_boundary_is_domain_specific_and_last_section` + `verify_gates.py` |
| Dashboard regex non-collision (`B200`/`H200 SXM`/`H100 SXM` → Nebius) | `test_summary_rows_match_dashboard_regexes` + `node tests/web/check_summary_contract.js` |
| Jinja2 template rendering & Gloom base/YoY formatting | `test_svg_and_gpu_rent_jinja2_templates` ([`test_common.py`](../../../tests/python/test_common.py)) |
