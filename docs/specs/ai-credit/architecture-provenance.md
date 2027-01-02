# AI Credit Stress Monitor — Architecture, Provenance, CSV Schema & SVG

Normative for [`monitor_ai_credit.py`](../../../scripts/monitors/monitor_ai_credit.py), [`ai_credit/render.py`](../../../scripts/monitors/ai_credit/render.py), and [`ai-credit-daily-monitor.yml`](../../../.github/workflows/ai-credit-daily-monitor.yml). Tests: [`test_monitor_ai_credit.py`](../../../tests/python/monitors/test_monitor_ai_credit.py) (`test_wave1_config_resilient_fetch_provenance_csv_and_svg`, `test_v4_*`, `test_p0_p1_*`, `test_p2_*`, `test_tauric_*`, `test_phase5_*`), [`test_layer0_parity.py`](../../../tests/python/test_layer0_parity.py).

**Scope:** Runtime plumbing, immutable `AiCreditConfig`, per-issuer fault isolation, 12-feed provenance state machine, 47-column `ai-credit-history.csv`, and dual/compact SVG chart contract. Sibling specs: [`cross-monitor.md`](./cross-monitor.md), [`cds-hygiene.md`](./cds-hygiene.md), [`trace-bonds.md`](./trace-bonds.md), [`equity-spv-filings.md`](./equity-spv-filings.md), [`regime-scorecard.md`](./regime-scorecard.md), [`data-audit-and-paid-roadmap.md`](./data-audit-and-paid-roadmap.md).

## 1. Runtime, `AiCreditConfig` & Deterministic Clock

- **Stack & Layering:** Python 3.12 via locked `uv` 5-package allowlist (`httpx`, `tenacity`, `pydantic`, `beautifulsoup4`, `jinja2`). Delegates shared Layer 0/1 helpers (`HKT`, `us_market_date`, `iso_date_age_days`, `parse_float`, `core_analysis.{move,credit_oas,macro_plumbing,hysteresis}`, `tauric_feeds`, `collect_feeds_parallel`, `fetch_finviz_screener_views`, `rss.py`, `load_dated_csv_rows`, `render_svg_document`, `render_feed_provenance_markdown`, `classify_fetch_error(style="compact")`, `emit_report_output`) to [`scripts/common/`](../../../scripts/common/__init__.py) and Markdown/SVG rendering (`AiCreditReportContext`) to [`ai_credit/render.py`](../../../scripts/monitors/ai_credit/render.py). `main()` isolates fan-out/merge in `_collect_ai_credit_feeds` / `_merge_ai_credit_history`; `evaluate_credit_scorecard()` decomposes scoring via `CreditScorecardInputs`.
- **Schedule & Persistence:** Scheduled via [`daily-monitors-dag.yml`](../../../.github/workflows/daily-monitors-dag.yml) (see [`workflow-loops-and-architecture-spec.md`](../../architecture/workflow-loops-and-architecture-spec.md) §2.1 for wave order & cadence); [`ai-credit-daily-monitor.yml`](../../../.github/workflows/ai-credit-daily-monitor.yml) is `workflow_dispatch`-only. CSVs/SVGs/reports sync via **Firestore** (`sync-monitor-firestore`, not Git).
- **`AiCreditConfig` (frozen dataclass):** `tauric_api_key`, `sec_user_agent` (`SEC_DEFAULT_USER_AGENT`, overridable via `SEC_USER_AGENT`), `history_path` (`data/ai-credit-history.csv`), `chart_path` (`data/ai-credit-trend.svg`), `fedwatch_csv_path`, `gpu_csv_path`, `gpu_index_csv_path`. `config_from_env(...)` reads env vars fresh at runtime (no import-time freezing).
- **Clock:** `build_markdown(..., now_utc=...)` evaluates staleness against DST-aware `us_market_date(now_utc)` (`America/New_York`, `UTC-5` fallback) and prints the actual run HKT timestamp (`## AI Credit Stress Daily Monitor — YYYY-MM-DD HH:MM HKT`).

## 2. Fault-Isolated Fetching & 12-Feed Provenance (`FEED_PROVENANCE_ORDER`)

`fetch_all_gloom_cds` fetches **7 core** (`ORCL`, `CRWV`, `META`, `GOOG`, `AMZN`, `MSFT`, `F`) + **3 extended** (`SFTBY`, `NVDA`, `AVGO`) issuers with `pace_sec=0.25` and per-issuer `try/except`: `ok` only when all 7 core succeed, are fresh (`<= 5d`), and have no explicit `0`-trade core dealer marks; stale extended issuers annotate `[ext stale: ...]` without masking healthy core feeds.

| # | Key | Source Label | Degradation / Failure Semantics |
| :-: | :--- | :--- | :--- |
| 1 | `gloom_cds` | `Gloom Data (5Y CDS)` | `ok` (7/7 core fresh, no `0`-trade core); `degraded` (partial, `0`-trade core, or core `>5d`); `unavailable` (0). |
| 2 | `finra_trace` | `FINRA TRACE (Cash Bonds)` | `ok` (6/6 5Y + 8/8 ecosystem live & fresh); `degraded` (partial/odd-lot/stale); `unavailable` (XSRF/HTTP/timeout). |
| 3 | `ust_curve` | `U.S. Treasury (Par Curve)` | `ok` (`<= 5d`); `degraded` (`> 5d`); `unavailable` (HTTP/parse). |
| 4 | `finviz_proxies` | `Finviz (Credit-Equity Tape)` | `ok` (12 stocks + 5 ETFs incl. `IGV`); `degraded` (partial); `unavailable` (HTTP/429). |
| 5 | `sec_edgar_debt` | `SEC EDGAR (ORCL / CRWV Debt)` | `ok` (both); `degraded` (1 failed); `unavailable` (both failed). |
| 6 | `sec_xbrl_fundamentals` | `SEC XBRL (ORCL / CRWV Balance Sheet)` | `ok` (both); `degraded` (1 failed); `unavailable` (both failed). |
| 7 | `fedwatch_csv` | `Local CSV (fedwatch-history.csv)` | `ok` (`<= 7d`); `degraded` (`> 7d`, excluded from score); `unavailable` (missing). |
| 8 | `gpu_rent_csv` | `Local CSV (gpu-rent-history.csv)` | `ok` (`<= 7d`, notes `idx fallback` / `drift N/A (<5d)`); `degraded` (`> 7d`); `unavailable` (missing). |
| 9 | `tauric_credit_oas` | `Tauric (Corporate OAS Ladder)` | `ok` (`<= 7d`); `degraded` (`> 7d`); `unavailable` (`not_configured` `retryable=False` or HTTP error). |
| 10 | `tauric_thesis_crwv` | `Tauric (CRWV Thesis)` | `ok` (`<= 30d`); `degraded` (`> 30d`); `unavailable` (`not_configured` or HTTP error). |
| 11 | `tauric_thesis_orcl` | `Tauric (ORCL Thesis)` | `ok` (`<= 30d`); `degraded` (`> 30d`); `unavailable` (`not_configured` or HTTP error). |
| 12 | `news_rss` | `Google News (Credit RSS)` | `ok` (headlines found); `degraded` (`no_matching_headlines`); `unavailable` (HTTP/XML). |

## 3. 47-Column `data/ai-credit-history.csv` (`HISTORY_FIELDS`) & SVG Chart

Columns `1..26` (legacy) and `27..38` (`v3`) retain exact names/positions for downstream readers (`fedwatch`, `positioning`, `stock`, `web/server.js`). Append-only columns `39..47`:
- `39–45` ecosystem TRACE 5Y G-spreads (bp): `eqix_bond_5y_bp`, `dlr_bond_5y_bp`, `ceg_bond_5y_bp`, `vst_bond_5y_bp`, `tln_bond_5y_bp`, `obdc_bond_5y_bp`, `arcc_bond_5y_bp`.
- `46` `tauric_aa_oas_bp` (date-exact broad `AA` OAS, bp); `47` `transmission_stage` (3-tier transmission label).

**SVG (`generate_svg_chart` → `data/ai-credit-trend.svg`):** Panel 1 (`5Y CDS`) plots `Ford (F)` dashed (`#94a3b8`, `dash="3,3"`) alongside `ORCL`, `META`, `GOOG`, `AMZN`, `MSFT` (left axis) and `CRWV` (right axis) with `ORCL 300/400 bp` threshold guides. When `len(cds_pts) < 2` and `len(bond_pts) >= 2`, renders compact bond-only card (`mt=74`, `H=405`); placeholder card if both `< 2`.

## 4. Invariants & Test Traceability (`test_monitor_ai_credit.py`)

| ID | Invariant | Enforcing Test |
| :--- | :--- | :--- |
| **INV-AC-ARCH-1** | Single-issuer HTTP error never crashes `fetch_all_gloom_cds`; logs `degraded` + exact reason. | `test_wave1_config_resilient_fetch_provenance_csv_and_svg` |
| **INV-AC-ARCH-2** | `config_from_env` reads live env vars; `build_markdown(..., now_utc=...)` renders real HKT clock. | `test_wave1_config_resilient_fetch_provenance_csv_and_svg` |
| **INV-AC-ARCH-3** | Backward-compatible 47-col CSV upgrades legacy 26/38-col rows preserving cols `1..38`. | `test_wave1_config_resilient_fetch_provenance_csv_and_svg`, `test_p0_p1_fail_closed_b300_lts_and_transmission_stage` |
| **INV-AC-ARCH-4** | SVG includes `FORD` benchmark + `300/400` guides; bond-only renders `height="405"`. | `test_wave1_config_resilient_fetch_provenance_csv_and_svg` |
| **INV-AC-ARCH-5** | Core CDS (`> 5d`) or UST (`> 5d`) staleness degrades provenance explicitly. | `test_v4_cds_staleness_extended_issuers_and_sample_size_badge`, `test_v4_trace_ecosystem_bonds_winsorized_1w_matched_basis_and_conv_floor` |
