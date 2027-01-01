# AI Credit Stress Monitor (`v4.1`) — Architecture, Provenance, CSV Schema & SVG Spec

**Document Version:** `4.1`  
**Effective Date:** `2026-12-29`  
**Status:** Normative system specification for [`scripts/monitors/monitor_ai_credit.py`](../../../scripts/monitors/monitor_ai_credit.py) and [`.github/workflows/ai-credit-daily-monitor.yml`](../../../.github/workflows/ai-credit-daily-monitor.yml)  
**Verified By:** [`tests/python/monitors/test_monitor_ai_credit.py`](../../../tests/python/monitors/test_monitor_ai_credit.py) (`test_wave1_config_resilient_fetch_provenance_csv_and_svg`, `test_v4_*`)

---

## 1. Single Purpose

This spec governs the **runtime architecture, immutable per-run configuration, resilient per-issuer ingestion, 46-column backward-compatible `ai-credit-history.csv` schema, 12-feed provenance state machine, dual-panel SVG rendering contract, and honest HKT/US-market clock handling** of `monitor_ai_credit.py`.

It runs on Python 3.12 via the locked [`uv`](../../../pyproject.toml) 5-package runtime allowlist (`httpx`, `tenacity`, `pydantic`, `beautifulsoup4`, `jinja2`), delegating shared Layer 0/1 helpers (`HKT`, `us_market_date`, `iso_date_age_days(..., clamp_non_negative=True)`, `parse_float`, `core_analysis.move.summarize_move`, `tauric_feeds.tauric_move_observations`, `core_analysis.credit_oas.compute_ladder_spreads`, `tauric_feeds.tauric_credit_ladder`, `HysteresisPolicy` / `replay_hysteresis_note`, `collect_feeds_parallel`, `fetch_finviz_screener_views`, `rss.py`, `load_dated_csv_rows` / `find_prior_csv_value`, `render_svg_document`, `render_feed_provenance_markdown`, `classify_fetch_error`, `emit_report_output`) to [`scripts/common/`](../../../scripts/common/__init__.py). `main()` isolates feed collection and history merge into `_collect_ai_credit_feeds` and `_merge_ai_credit_history`; `evaluate_credit_scorecard()` decomposes scoring via `CreditScorecardInputs` across 5 pillar helpers; and `build_markdown()` packs `AiCreditReportContext` across its `_render_aic_*` helpers.

It is intentionally separate from:
- **Upstream/downstream cross-monitor CSV contracts** (`docs/specs/ai-credit/cross-monitor.md`).
- **5Y CDS series math & liquidity hygiene** (`docs/specs/ai-credit/cds-hygiene.md`).
- **FINRA TRACE odd-lot filtering, curves, ecosystem bonds & basis** (`docs/specs/ai-credit/trace-bonds.md`).
- **Credit-equity tape, SEC debt filings, XBRL balance sheets & news hygiene** (`docs/specs/ai-credit/equity-spv-filings.md`).
- **Regime precedence, transmission matrix & bounded PM scorecard** (`docs/specs/ai-credit/regime-scorecard.md`).
- **Feed grading & free-vs-paid roadmap** (`docs/specs/ai-credit/data-audit-and-paid-roadmap.md`).

---

## 2. Immutable Configuration & Deterministic Clock (`AiCreditConfig`)

### 2.1 No Import-Time Mutable Globals
- `@dataclass(frozen=True) class AiCreditConfig` with fields:
  - `tauric_api_key: str = ""`
  - `sec_user_agent: str = "IbkrPortfolioAnalyzer contact@ibkr-analyzer.local"` (`SEC_DEFAULT_USER_AGENT`, overridable via `SEC_USER_AGENT`)
  - `history_path: Path = Path("data/ai-credit-history.csv")`
  - `chart_path: Path = Path("data/ai-credit-trend.svg")`
  - `fedwatch_csv_path: Path = Path("data/fedwatch-history.csv")`
  - `gpu_csv_path: Path = Path("data/gpu-rent-history.csv")`
  - `gpu_index_csv_path: Path = Path("data/gpu-market-index.csv")`
- `config_from_env(...)` reads `TAURIC_API_KEY` and `SEC_USER_AGENT` fresh at runtime (never freezing empty/stale values at import time).

### 2.2 Deterministic `now_utc`, US Market Date & Honest HKT Heading
- `build_markdown(...)` accepts optional `now_utc: Optional[dt.datetime] = None` (defaulting to `dt.datetime.now(dt.timezone.utc)` when omitted) so all staleness checks, report headers, and unit tests are deterministic.
- `us_market_date(now_utc)` (from [`scripts/common/core_analysis/time_utils.py`](../../../scripts/common/core_analysis/time_utils.py)): converts `now_utc` to DST-aware US Eastern (`ZoneInfo("America/New_York")`, falling back to fixed `UTC-5` only if system `tzdata` is unavailable) so `22:30 UTC` (`06:30 HKT`) evaluates against the just-closed US trading date rather than the next calendar day in HKT.
- Report heading **MUST** render the actual run HKT timestamp (`## AI Credit Stress Daily Monitor — YYYY-MM-DD HH:MM HKT`) via shared `HKT`, never a hardcoded `(06:30 HKT)` string that misrepresents manual/delayed runs.

---

## 3. Resilient Per-Issuer Fetching & Error Isolation

### 3.1 Never Crash on a Single Gloom CDS Failure (`fetch_all_gloom_cds`)
- `fetch_all_gloom_cds(issuers=ALL_CDS_ISSUERS, ref_date=mkt_date, feed_states=feed_states, pace_sec=0.25)` fetches **7 core** (`ORCL`, `CRWV`, `META`, `GOOG`, `AMZN`, `MSFT`, `F`) + **3 extended** (`SFTBY`, `NVDA`, `AVGO`) issuers directly from Gloom JSON-LD/HTML pages:
  - Wraps each issuer fetch in `try/except`, pacing requests politely (`pace_sec=0.25`) and storing a safe empty structure on failure.
  - Records exact per-issuer error reasons (e.g., `F: http_502`, `MSFT: timeout`) and retryability into `feed_states["gloom_cds"]`.
  - Sets `status="ok"` only when all core issuers succeed and are fresh (`<= CDS_STALE_MAX_AGE_DAYS = 5` days) with no explicit `0`-trade core dealer marks; sets `"degraded"` on partial misses, `0`-trade core marks, or stale core issuers (`ORCL`/`CRWV`/`F > 5d`). Stale extended issuers (`SFTBY`/`NVDA`/`AVGO > 5d`) are annotated `[ext stale: ...]` in detail without masking healthy core telemetry.

### 3.2 Real Error Provenance Across All 12 Feeds (`FEED_PROVENANCE_ORDER`)

| Order | Key | Source Label | Degradation / Failure Semantics |
| :-: | :--- | :--- | :--- |
| 1 | `gloom_cds` | `Gloom Data (5Y CDS)` | `ok` (7/7 core live & fresh), `degraded` (partial issuers, `0`-trade core marks, or core `>5d` stale), `unavailable` (0 issuers). |
| 2 | `finra_trace` | `FINRA TRACE (Cash Bonds)` | `ok` (6/6 5Y + 8/8 ecosystem live, fresh), `degraded` (partial or odd-lot/stale prints), `unavailable` (real XSRF/HTTP/timeout reason). |
| 3 | `ust_curve` | `U.S. Treasury (Par Curve)` | `ok` (fresh curve `<=5d`), `degraded` (stale `>5d` per `UST_STALE_MAX_AGE_DAYS`), `unavailable` (real HTTP/parse reason). |
| 4 | `finviz_proxies` | `Finviz (Credit-Equity Tape)` | `ok` (12 stocks + 4 ETFs loaded), `degraded` (partial group), `unavailable` (real HTTP/429 reason). |
| 5 | `sec_edgar_debt` | `SEC EDGAR (ORCL / CRWV Debt)` | `ok` (both issuers queried), `degraded` (1 issuer failed), `unavailable` (both failed). |
| 6 | `sec_xbrl_fundamentals` | `SEC XBRL (ORCL / CRWV Balance Sheet)` | `ok` (both issuers parsed), `degraded` (1 issuer failed), `unavailable` (both failed). |
| 7 | `fedwatch_csv` | `Local CSV (fedwatch-history.csv)` | `ok` (fresh `<=7d`), `degraded` (stale `>7d` — excluded from active score), `unavailable` (missing). |
| 8 | `gpu_rent_csv` | `Local CSV (gpu-rent-history.csv)` | `ok` (fresh `<=7d`; notes `idx fallback` or `drift N/A (<5d)`), `degraded` (stale `>7d` — excluded from active score), `unavailable` (missing). |
| 9 | `tauric_credit_oas` | `Tauric (Corporate OAS Ladder)` | `ok` (fresh `<=7d`, includes observation history count), `degraded` (stale `>7d`), `unavailable` (`not_configured` `retryable=False` or real HTTP error). |
| 10 | `tauric_thesis_crwv` | `Tauric (CRWV Thesis)` | `ok` (fresh `<=30d`), `degraded` (stale `>30d`), `unavailable` (`not_configured` or real HTTP error). |
| 11 | `tauric_thesis_orcl` | `Tauric (ORCL Thesis)` | `ok` (fresh `<=30d`), `degraded` (stale `>30d`), `unavailable` (`not_configured` or real HTTP error). |
| 12 | `news_rss` | `Google News (Credit RSS)` | `ok` (headlines found), `degraded` (`no_matching_headlines`), `unavailable` (HTTP/XML error). |

---

## 4. Backward-Compatible 46-Column `data/ai-credit-history.csv` Schema

All **38 existing columns** (`1..26` legacy + `27..38` `v3`) retain their exact names and positions so existing historical rows and downstream readers (`monitor_positioning.py`, `monitor_stock.py`, `web/server.js`) remain 100% compatible. Eight append-safe `v4` columns (`39..46`) are added:

| # | New `v4` Column | Semantics |
| :-: | :--- | :--- |
| 39 | `eqix_bond_5y_bp` | Equinix (`EQIX`) Winsorized ~5Y IG Data-Center REIT G-spread (bp) |
| 40 | `dlr_bond_5y_bp` | Digital Realty (`DLR`) Winsorized ~3Y–5Y IG Data-Center REIT G-spread (bp) |
| 41 | `ceg_bond_5y_bp` | Constellation Energy (`CEG`) Winsorized ~5Y AI Nuclear IPP G-spread (bp) |
| 42 | `vst_bond_5y_bp` | Vistra (`VST`) Winsorized ~5Y AI Power IPP G-spread (bp) |
| 43 | `tln_bond_5y_bp` | Talen Energy (`TLN`) Winsorized ~5Y AI Nuclear HY G-spread (bp) |
| 44 | `obdc_bond_5y_bp` | Blue Owl Capital Corp (`OBDC`) Winsorized ~5Y Private-Credit BDC G-spread (bp) |
| 45 | `arcc_bond_5y_bp` | Ares Capital (`ARCC`) Winsorized ~5Y Broad BDC Peer G-spread (bp) |
| 46 | `tauric_aa_oas_bp` | Optional Tauric broad `AA` corporate OAS (bp, date-exact stamping) |

---

## 5. Dual-Panel SVG Trend Chart Contract (`generate_svg_chart`)

1. **Panel 1 (`5Y CDS`):** Includes **`Ford (F)`** as a dashed neutral non-AI benchmark (`#94a3b8`, `dash="3,3"`) alongside `ORCL`, `META`, `GOOG`, `AMZN`, `MSFT` (left axis) and `CRWV` (right axis).
2. **Regime Threshold Guides:** Horizontal guide lines on Panel 1 at `ORCL 300 bp` / `400 bp` (left axis, when within axis bounds).
3. **Layout Safety (No Blank Top Gap):** When `len(cds_pts) < 2` and `len(bond_pts) >= 2`, render Panel 2 at the top (`mt=74`, `H=405`); when both have `< 2` points, render the placeholder card cleanly.

---

## 6. Mandatory Audit Invariants & Test Traceability

| ID | Invariant | Enforcing Unit Test (`tests/python/monitors/test_monitor_ai_credit.py`) |
| :--- | :--- | :--- |
| **INV-AC-ARCH-1** | **Single-Issuer Fault Isolation:** HTTP 502/503 on one issuer never crashes `fetch_all_gloom_cds`; remaining issuers load cleanly and `feed_states["gloom_cds"]` records `status="degraded"` + exact error reason. | `test_wave1_config_resilient_fetch_provenance_csv_and_svg` |
| **INV-AC-ARCH-2** | **No Import-Time Key Freezing & Honest Clock:** `config_from_env()` reads live env vars; `build_markdown(..., now_utc=...)` renders the real HKT timestamp (`HH:MM HKT`). | `test_wave1_config_resilient_fetch_provenance_csv_and_svg` |
| **INV-AC-ARCH-3** | **46-Column Backward-Compatible CSV:** Loading a legacy 26-column CSV preserves all old rows and writes all 46 columns cleanly with columns `1..38` unchanged. | `test_wave1_config_resilient_fetch_provenance_csv_and_svg` |
| **INV-AC-ARCH-4** | **SVG `Ford` Benchmark, Threshold Guides & Bond-Only Layout:** Dual-panel SVG includes `FORD` legend/series and `300`/`400` threshold guides; bond-only renders compact `height="405"`. | `test_wave1_config_resilient_fetch_provenance_csv_and_svg` |
| **INV-AC-ARCH-5** | **Core Staleness Degradation (`CDS >5d`, `UST >5d`):** Stale core CDS or Treasury curve rows degrade feed provenance explicitly. | `test_v4_cds_staleness_extended_issuers_and_sample_size_badge`, `test_v4_trace_ecosystem_bonds_winsorized_1w_matched_basis_and_conv_floor` |

