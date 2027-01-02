# Cybersecurity Theme Monitor (`v2`) — Architecture, Methodology & Provenance Spec

**Document Version:** `2.0`  
**Effective Date:** `2026-12-29`  
**Status:** Normative peer-review specification for [`scripts/monitors/monitor_cybersecurity.py`](../../../scripts/monitors/monitor_cybersecurity.py) and [`.github/workflows/cybersecurity-daily-monitor.yml`](../../../.github/workflows/cybersecurity-daily-monitor.yml)  
**Verified By:** [`tests/python/monitors/test_monitor_cybersecurity.py`](../../../tests/python/monitors/test_monitor_cybersecurity.py), [`tests/web/check_summary_contract.js`](../../../tests/web/check_summary_contract.js), [`scripts/ops/verify_gates.py`](../../../scripts/ops/verify_gates.py)  
**Consumer Contract:** [`web/server.js`](../../../web/server.js) (`extractSummaryMetrics`, `MACRO_MONITORS[].scheduleHkt` synced to the daily DAG in [`workflow-loops-and-architecture-spec.md`](../../architecture/workflow-loops-and-architecture-spec.md) §2.1)

---

## 1. Single Purpose, Model Tiers & Validation Disclosure

`monitor_cybersecurity.py` delivers a daily institutional briefing on the 14-stock Cybersecurity equity universe, ETF relative strength (`CIBR`, `HACK`, `BUG` vs. `IGV` & `QQQ`), valuation-vs-growth dispersion, threat-demand telemetry (CISA KEV, ransomware.live leak sites, SEC EDGAR `8-K` Item 1.05 / 8.01), implied estimate revisions, and a 9-signal PM sizing scorecard.

| Tier | Definition | Examples in `monitor_cybersecurity.py` |
| :--- | :--- | :--- |
| **Tier A — Direct Public / Regulatory Telemetry** | Exact counts and quoted fundamentals | 14-stock Finviz snapshot & ETF prices, CISA KEV catalog dates/vendors, ransomware.live monthly victim counts, SEC EFTS `8-K` Item `1.05` / `8.01` hits, 3 history CSVs. |
| **Tier B — Literature / Street-Standard Approximations** | Standard equity comps & proxy derivations | Rule of 40 (`Sales Growth + FCF/Margin proxy`), `EV/Sales ÷ Growth`, implied Fwd EPS proxy (`Price ÷ Fwd P/E`), 4W revision delta across `>= 28D` comps snapshots, batch-adjusted KEV velocity (vendor-day clustering to dampen bulk dumps). |
| **Tier C — Discretionary PM Heuristics** | Desk-calibrated regime & scorecard rules | 5 theme regimes (`±4% / -5%` vs `IGV`, `>= 20%` breakout, `>= 1.35x` KEV spike), 9-signal scorecard (`max = 14`, threat capped at `±1`), macro discount-rate veto (`Real 10Y >= 2.50%`, `+20 bp` 4W jump, fragile positioning regex). |

> **Validation Status Disclosure:** Deterministically verified by 6 unit-test suites in [`tests/python/monitors/test_monitor_cybersecurity.py`](../../../tests/python/monitors/test_monitor_cybersecurity.py), `verify_gates.py`, and `check_summary_contract.js`. No multi-year historical backtest of scorecard weights or implied-EPS revision proxies has been performed.

---

## 2. Architecture & Data Flow

- **Runtime:** Python 3.12 via locked [`uv`](../../../pyproject.toml) 5-package runtime allowlist (`httpx`, `tenacity`, `pydantic`, `beautifulsoup4`, `jinja2`). Uses `CybersecurityConfig` / `config_from_env` and delegates `_parse_float`, `_median`, `_f`, `HysteresisPolicy` / `replay_hysteresis_note`, `fetch_finviz_screener_views`, `rss.py`, `render_svg_document(..., background=None)`, `HKT`, and `emit_report_output` to [`scripts/common/`](../../../scripts/common/__init__.py) while retaining `statistics` for `pstdev` and `compute_universe_stats`.
- **Modular Renderers:** `build_markdown()` packs `CyberReportContext` and delegates to `_render_cyber_executive_and_scorecard(ctx)`, `_render_cyber_etf_and_subsector_sections`, `_render_cyber_comps_and_threat_sections`, and `_render_cyber_vendor_news_and_boundary`.
- **Schedule & Persistence:** Scheduled via [`daily-monitors-dag.yml`](../../../.github/workflows/daily-monitors-dag.yml) downstream of `fedwatch` and `positioning` (see [`workflow-loops-and-architecture-spec.md`](../../architecture/workflow-loops-and-architecture-spec.md) §2.1 for wave order & cadence); [`cybersecurity-daily-monitor.yml`](../../../.github/workflows/cybersecurity-daily-monitor.yml) is `workflow_dispatch`-only. CSVs, SVG, and report sync via **Firestore** (`sync-monitor-firestore`, not Git).

```mermaid
flowchart LR
    subgraph Sources["$0 Public Feeds + Upstream CSVs"]
        FV["Finviz Batch\n(14 Stocks + ETFs)"]
        KEV["CISA KEV Catalog\n(batch-adj velocity)"]
        RSW["ransomware.live\n(+ monthly cache CSV)"]
        SEC["SEC EFTS 8-K\n(Item 1.05 & 8.01)"]
        RSS["Cyber News RSS"]
        UP["fedwatch-history.csv &\npositioning-history.csv"]
    end

    subgraph Core["monitor_cybersecurity.py"]
        UNI["derive_stock_metrics &\ncompute_universe_stats"]
        THR["analyze_cisa_kev &\nanalyze_ransomware"]
        REV["compute_revisions\n(>=28D implied Fwd EPS)"]
        REG["classify_cyber_regime &\nbuild_pm_scorecard"]
    end

    subgraph Out["Published Artifacts"]
        MD["data/reports/cybersecurity.md"]
        CSV1["cybersecurity-history.csv (33 cols)"]
        CSV2["cybersecurity-comps-history.csv (10 cols)"]
        CSV3["cybersecurity-ransomware-monthly.csv (4 cols)"]
        SVG["cybersecurity-trend.svg (840x440)"]
    end

    FV --> UNI
    KEV --> THR
    RSW --> THR
    UNI --> REV
    UNI --> REG
    THR --> REG
    REV --> REG
    UP --> REG
    REG --> MD
    SEC --> MD
    RSS --> MD
    REG --> CSV1
    UNI --> CSV2
    THR --> CSV3
    THR --> SVG
    UNI --> SVG
```

---

## 3. Universe, Regimes & 9-Signal PM Sizing Scorecard

### 3.1 Tracked 14-Stock Universe (`CYBER_UNIVERSE`)
- **Platform (4):** `CRWD` (CrowdStrike), `PANW` (Palo Alto Networks), `FTNT` (Fortinet), `CHKP` (Check Point)
- **Zero-Trust / Edge (3):** `ZS` (Zscaler), `NET` (Cloudflare), `NTSK` (Netskope)
- **Identity & Data (4):** `OKTA` (Okta), `SAIL` (SailPoint), `RBRK` (Rubrik), `VRNS` (Varonis)
- **Mid-Cap / Exposure (3):** `S` (SentinelOne), `QLYS` (Qualys), `TENB` (Tenable)
- **ETF Benchmarks:** `CIBR` (Core), `HACK` (Broad), `BUG` (Pure Cyber), `IGV` (Software benchmark), `QQQ` (Tech)

### 3.2 Five Theme Regimes (`classify_cyber_regime`, top-to-bottom precedence)

| Priority | Regime Label | Trigger Condition |
| :-: | :--- | :--- |
| 0 | `DATA UNAVAILABLE` | All primary ETF/universe/threat inputs (`cibr_1m`, `cibr_vs_igv_1m`, `cibr_sma200`, `med_ps`, `med_rsi`, `kev_velocity`) are `None` *(fail-closed, `INV-PM-2`)* |
| 1 | `PARABOLIC / CROWDED BREAKOUT` | (`cibr_1m >= 20%` OR `cibr_sma200 >= 20%`) AND (`med_rsi >= 65` OR `med_ps >= 12x`) |
| 2 | `MULTIPLE COMPRESSION / RISK-OFF` | `cibr_sma200 < 0%` OR `cibr_vs_igv_1m <= -5%` |
| 3 | `AI-SAFE-HAVEN LEADERSHIP` | `cibr_vs_igv_1m >= +4%` AND (`cibr_sma200 is None` OR `cibr_sma200 >= 0%`) |
| 4 | `BREACH-DRIVEN DEMAND SPIKE` | `kev_velocity >= 1.35x` (batch-adjusted 12M baseline) |
| 5 | `SELECTIVE / PLATFORM DISPERSION` | Default fallback |

### 3.3 Nine-Signal PM Sizing Scorecard (`build_pm_scorecard`, `max = 14`)

| # | Signal Pillar | Scoring Rule | Range |
| :-: | :--- | :--- | :-: |
| 1 | Relative Strength & Trend | `cibr_sma200 < 0` → `-2`; else vs `IGV` 1M (`>=4%`→`+2`, `>0`→`+1`, `>-5%`→`-1`, else `-2`) | `-2..+2` |
| 2 | Breadth | `% > 50-DMA`: `>=75%`→`+1`, `<=40%`→`-1`, else `0` | `-1..+1` |
| 3 | Fundamental Momentum | `med_rule40 >= 40` & `growth >= 15%` → `+2`; `>=30` → `+1`; `<20` → `-1`; else `0` | `-1..+2` |
| 4 | Valuation vs. Growth | `EV/Sales ÷ Growth`: `<=0.5x`→`+1`, `<=1.0x`→`0`, `<=1.5x`→`-1`, else `-2` | `-2..+1` |
| 5 | Price vs. Sell-Side Targets | Median target upside: `>=15%`→`+1`, `>=0%`→`0`, `>=-5%`→`-1`, else `-2` | `-2..+1` |
| 6 | Extension / Crowding | `sma50>=15%` or `RSI>=70` → `-2`; `sma50>=8%` or `RSI>=65` → `-1`; pullback w/ `sma200>0` → `+1` | `-2..+1` |
| 7 | Threat Demand (lagging) | `>=1` of batch-adj KEV / ransomware velocity `>=1.25x` → `+1`; both `<0.8x` → `-1` | `-1..+1` |
| 8 | Estimate Revisions (proxy) | 4W implied Fwd EPS delta (`>=28D` comps): `>=+2%`→`+2`, `>0`→`+1`, `<=-2%`→`-2`, `<0`→`-1` | `-2..+2` |
| 9 | Macro Discount Rate & Positioning | `-1` each for `real_10y >= 2.50%`, `4W Δ >= +0.20pp`, positioning regex (`MECHANICAL|FLUSH|CROWDED|AIR-POCKET|FRAGILE|CLIFF|RISK-OFF|DELEVER|LIQUIDATION|MAX DEFENSIVE`) or `pm_score <= -10` / `MAX DEFENSIVE` call; `+1` if `real_10y < 1.75%` & falling; clamped *(upstream CSV reads enforce `<= 7d` freshness TTL vs `us_market_date(now_utc)`)* | `-2..+2` |

**PM Sizing Calls:** core-missing → `HOLD / VERIFY CYBER FEEDS`; `>= +5` → `OVERWEIGHT / PRESS`; `+2..+4` → `CONSTRUCTIVE / HOLD CORE, ADD ON DIPS`; `-1..+1` → `NEUTRAL / NO NEW GROSS — TRIM EXTENDED`; `<= -2` → `UNDERWEIGHT / DE-GROSS`. Hard caps (unless already `UNDERWEIGHT / DE-GROSS`): `PARABOLIC / CROWDED BREAKOUT` caps `OVERWEIGHT`/`CONSTRUCTIVE` to `NEUTRAL / NO NEW GROSS — TRIM EXTENDED`; stale `fedwatch` or `positioning` CSV (`> 7d`) caps `OVERWEIGHT`/`CONSTRUCTIVE` to `NEUTRAL / NO NEW GROSS — STALE MACRO CSV`. `compute_revisions` filters split/outlier moves (`abs(chg) > 150.0%`) and runs Layer 0 `detect_fy_rollover_step` (`|ΔFwd EPS_1d| >= 18%` on `|ΔPrice_1d| < 5%`) to suppress mechanical fiscal-year roll-overs (`⚠️ FY roll`) from distorting Signal 8. `compute_universe_quadrants` applies Layer 0 `classify_eps_pe_quadrant` (`>= 63` sessions, FY-rollover & price-trend guarded, `0` scorecard points) across `cybersecurity-comps-history.csv` and renders the universe quadrant summary below Section 3. `build_markdown` runs `evaluate_hysteresis` across prior `cybersecurity-history.csv` rows to render `> **Hysteresis / Confirmation:**` immediately below `> **PM Sizing Call:**`.

---

## 4. Three CSV Persistence Schemas & Dual-Panel SVG

All 3 CSVs sync via **Firestore** (not tracked in Git):

1. **`data/cybersecurity-history.csv` (33 columns, v1 + v2 appended):**
   `date,cibr_price,cibr_1m_pct,hack_1m_pct,bug_1m_pct,igv_1m_pct,cibr_vs_igv_1m,cibr_vs_igv_ytd,med_ps,med_fwd_pe,med_gross_margin,med_rsi,kev_7d,kev_30d,kev_12m_avg,sec_105_30d,real_10y,regime,kev_velocity_raw,kev_velocity_adj,kev_fresh_30d,kev_edge_30d,ransom_victims_30d,ransom_velocity,sec_801_30d,med_sales_growth,med_rule40,med_evs_to_growth,med_tgt_upside,breadth_50d,cibr_vs_sma50,pm_score,pm_call`
2. **`data/cybersecurity-comps-history.csv` (10 columns, enables `>= 28D` revision proxy):**
   `date,ticker,price,fwd_pe,fwd_eps,ps,ev_sales,sales_qoq,target,recom`
3. **`data/cybersecurity-ransomware-monthly.csv` (4 columns, monthly cache for `--ransomware-cache`):**
   `month,victims,us_victims,fetched_at`

**Dual-Panel SVG (`data/cybersecurity-trend.svg`, `840 × 440 px`):** Rendered via `render_svg_document(w, h, els, background=None)` (transparent wrapper over inner `#0f172a` card). Top panel = 12M CISA KEV monthly adds (bars) + ransomware leak-site victims (line); Bottom panel = Cyber (`CIBR`) vs. `IGV` / `QQQ` relative performance.

---

## 5. Downstream Web Contract (`web/server.js`)

Verbatim regexes executed by `extractSummaryMetrics` in [`web/server.js`](../../../web/server.js#L371-L386):

| Summary Field | Exact Regex in `web/server.js` | Producer Output |
| :--- | :--- | :--- |
| `regime` | `/\*\*Theme Regime:\s*`([^`]+)`\*\*/` | `**Theme Regime: \`<LABEL>\`**` |
| `cibr1m` | ``/`CIBR`\s+\*\*([+-]?[\d.]+%)\*\*\s+1M/`` | `` `CIBR` **+x.x%** 1M `` |
| `vsIgv1m` | ``/vs\s+`IGV`\s+\*\*([+-]?[\d.]+%)\*\*\s+1M/`` | `` vs `IGV` **+x.x%** 1M `` |
| `kev30d` | `/\*\*30D:\s*(\d+)\*\*/` | `**30D: <N>**` |
| `medPs` | `/Median P\/S\s+\*\*([\d.]+x)\*\*/` | `Median P/S **x.xx**` |
| `pmCall` | `/\*\*PM Sizing Call:\s*`([^`]+)`\*\*/` | `**PM Sizing Call: \`<CALL>\`**` |
| `pmScore` | `/Scorecard\s+\*\*([+-]?\d+)\*\*/` | `Scorecard **+N**` |

---

## 6. Failure Mode & Effects Analysis (FMEA)

| Failure Mode | Mitigation / Fallback Behavior |
| :--- | :--- |
| Single vendor bulk-dumps historical CVEs into CISA KEV | Vendor-day batch-adjusted velocity dampens single-day spikes before feeding regime & scorecard. |
| ransomware.live unavailable or rate-limited | Falls back to `--ransomware-cache` (`cybersecurity-ransomware-monthly.csv`); degrades threat row gracefully. |
| `< 28D` comps history for implied Fwd EPS revisions | Signal 8 scores `0` with explicit `"Building history (needs >=28D of comps snapshots)"` message. |
| Upstream `fedwatch` / `positioning` CSV stale or missing | Signal 9 skips missing components gracefully without crashing or inventing macro values. |

---

## 7. Coverage Boundary & Traceability Matrix

### Coverage Boundary (`COVERAGE_BOUNDARY`)
- **Bookings quality:** billings, cRPO, ARR net-new, NRR, and gross retention only surface quarterly in earnings.
- **Consensus revisions:** FactSet/Visible Alpha revenue & FCF revisions are paywalled; implied Fwd EPS (`Price ÷ Fwd P/E`) is a proxy sensitive to stale Finviz estimate refreshes.
- **CISO budgets & pricing:** Gartner/IDC spend surveys, channel checks, discounting, and Microsoft E5 / Google-Wiz bundling pressure are unobservable in free feeds.

### Invariant → Test Traceability

| Invariant | Verification |
| :--- | :--- |
| CISA KEV batch-adjusted velocity & attack-surface mix | `test_analyze_cisa_kev_batch_adjusted_and_surface` in [`test_monitor_cybersecurity.py`](../../../tests/python/monitors/test_monitor_cybersecurity.py) |
| Stock metrics & earnings flag derivation | `test_derive_stock_metrics_and_earnings_flag` in [`test_monitor_cybersecurity.py`](../../../tests/python/monitors/test_monitor_cybersecurity.py) |
| Ransomware dedupe & SEC `8-K` Item 1.05/8.01 parsing | `test_analyze_ransomware_and_sec_parsing` in [`test_monitor_cybersecurity.py`](../../../tests/python/monitors/test_monitor_cybersecurity.py) |
| Comps revisions (`>=28D`), split-outlier guard, hysteresis & 9-signal scorecard | `test_revisions_and_pm_scorecard`, `test_p2_revision_outlier_guard_and_hysteresis` in [`test_monitor_cybersecurity.py`](../../../tests/python/monitors/test_monitor_cybersecurity.py) |
| 5-regime classification precedence | `test_classify_cyber_regime` in [`test_monitor_cybersecurity.py`](../../../tests/python/monitors/test_monitor_cybersecurity.py) |
| Dashboard contract (7 regexes), SVG & Coverage Boundary | `test_build_markdown_dashboard_contract_and_svg` + `node tests/web/check_summary_contract.js` |
