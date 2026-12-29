# AI Credit Stress Monitor (`v3`) — Architecture, Provenance, CSV Schema & SVG Spec

**Document Version:** `3.0`  
**Effective Date:** `2026-12-28`  
**Status:** Normative system specification for [`scripts/monitor_ai_credit.py`](../scripts/monitor_ai_credit.py) and [`.github/workflows/ai-credit-daily-monitor.yml`](../.github/workflows/ai-credit-daily-monitor.yml)  
**Verified By:** [`tests/test_monitor_ai_credit.py`](../tests/test_monitor_ai_credit.py) (`test_wave1_config_resilient_fetch_provenance_csv_and_svg`)

---

## 1. Single Purpose

This spec governs the **runtime architecture, immutable per-run configuration, resilient per-issuer ingestion, 38-column backward-compatible `ai-credit-history.csv` schema, 11-feed provenance state machine, dual-panel SVG rendering contract, and honest HKT/US-market clock handling** of `monitor_ai_credit.py`.

It is intentionally separate from:
- **Upstream/downstream cross-monitor CSV contracts** (`docs/ai-credit-cross-monitor-spec.md`).
- **5Y CDS series math & liquidity hygiene** (`docs/ai-credit-cds-hygiene-spec.md`).
- **FINRA TRACE odd-lot filtering, curves & basis** (`docs/ai-credit-trace-bonds-spec.md`).
- **Credit-equity tape, SEC debt filings & news hygiene** (`docs/ai-credit-equity-spv-filings-spec.md`).
- **Regime precedence & bounded PM scorecard** (`docs/ai-credit-regime-scorecard-spec.md`).
- **Feed grading & free-vs-paid roadmap** (`docs/ai-credit-data-audit-and-paid-roadmap.md`).

---

## 2. Immutable Configuration & Deterministic Clock (`AiCreditConfig`)

### 2.1 No Import-Time Mutable Globals
- Introduce `@dataclass(frozen=True) class AiCreditConfig` with fields:
  - `tauric_api_key: str = ""`
  - `sec_user_agent: str = "DailyMarketMonitors/1.0 (https://github.com/NELP00/daily-market-monitors)"`
  - `history_path: Path = Path("data/ai-credit-history.csv")`
  - `chart_path: Path = Path("data/ai-credit-trend.svg")`
  - `fedwatch_csv_path: Path = Path("data/fedwatch-history.csv")`
  - `gpu_csv_path: Path = Path("data/gpu-rent-history.csv")`
- `config_from_env(...)` reads `TAURIC_API_KEY` and `SEC_USER_AGENT` fresh at runtime (never freezing empty/stale values at import time).

### 2.2 Deterministic `now_utc`, US Market Date & Honest HKT Heading
- `build_markdown(...)` accepts optional `now_utc: Optional[dt.datetime] = None` (defaulting to `dt.datetime.now(dt.timezone.utc)` when omitted) so all staleness checks, report headers, and unit tests are deterministic.
- `us_market_date(now_utc)`: converts `now_utc` to US Eastern (`UTC-5` standard / DST-safe market reference date via `UTC-5`) so `22:30 UTC` (`06:30 HKT`) evaluates against the just-closed US trading date rather than the next calendar day in HKT.
- Report heading **MUST** render the actual run HKT timestamp (`## AI Credit Stress Daily Monitor — YYYY-MM-DD HH:MM HKT`), never a hardcoded `(06:30 HKT)` string that misrepresents manual/delayed runs.

---

## 3. Resilient Per-Issuer Fetching & Error Isolation

### 3.1 Never Crash on a Single Gloom CDS Failure (`fetch_all_gloom_cds`)
- In `v2`, `series_map = {tkr: fetch_gloom_cds(tkr) for tkr in CDS_ISSUERS}` crashed the entire monitor if *any* 1 of 7 issuers returned a transient HTTP 502 or timeout.
- In `v3`, `fetch_all_gloom_cds(issuers=CDS_ISSUERS, feed_states=feed_states, pace_sec=0.25)`:
  - Wraps each issuer fetch in `try/except`, pacing requests politely (`pace_sec=0.25` between issuers) and storing a safe empty structure `{"ticker": tkr, "url": url, "daily": {}, "sorted_dates": [], "latest": None, "peers": [], "error": reason}` on failure.
  - Records exact per-issuer error reasons (e.g., `F: http_502`, `MSFT: timeout`) and retryability into `feed_states["gloom_cds"]`.
  - Sets `status="ok"` when all core + benchmark issuers succeed (`len(live) == len(CDS_ISSUERS)`), `"degraded"` when `>= 1` issuer succeeds with partial misses (or `0`-trade holiday marks on core `ORCL`/`CRWV`), and `"unavailable"` only when `0` issuers succeed.

### 3.2 Real Error Provenance Across All 11 Feeds (`FEED_PROVENANCE_ORDER`)

| Order | Key | Source Label | Degradation / Failure Semantics |
| :-: | :--- | :--- | :--- |
| 1 | `gloom_cds` | `Gloom Data (5Y CDS)` | `ok` (all live), `degraded` (partial issuers or `0`-trade core marks), `unavailable` (0 issuers). |
| 2 | `finra_trace` | `FINRA TRACE (Cash Bonds)` | `ok` (6/6 5Y live, fresh), `degraded` (partial or odd-lot/stale prints), `unavailable` (real XSRF/HTTP/timeout reason). |
| 3 | `ust_curve` | `U.S. Treasury (Par Curve)` | `ok` (fresh curve loaded), `degraded` (stale >5d), `unavailable` (real HTTP/parse reason). |
| 4 | `finviz_proxies` | `Finviz (Credit-Equity Tape)` | `ok` (stocks + ETFs loaded), `degraded` (partial group), `unavailable` (real HTTP/429 reason). |
| 5 | `sec_edgar_debt` | `SEC EDGAR (ORCL / CRWV Debt)` | `ok` (both issuers queried), `degraded` (1 issuer failed), `unavailable` (both failed). |
| 6 | `fedwatch_csv` | `Local CSV (fedwatch-history.csv)` | `ok` (fresh `<=7d`), `degraded` (stale `>7d` — excluded from active score), `unavailable` (missing). |
| 7 | `gpu_rent_csv` | `Local CSV (gpu-rent-history.csv)` | `ok` (fresh `<=7d`), `degraded` (stale `>7d` — excluded from active score), `unavailable` (missing). |
| 8 | `tauric_credit_oas` | `Tauric (Corporate OAS Ladder)` | `ok` (fresh `<=7d`), `degraded` (stale `>7d`), `unavailable` (`not_configured` `retryable=False` or real HTTP error). |
| 9 | `tauric_thesis_crwv` | `Tauric (CRWV Thesis)` | `ok` (fresh `<=30d`), `degraded` (stale `>30d`), `unavailable` (`not_configured` or real HTTP error). |
| 10 | `tauric_thesis_orcl` | `Tauric (ORCL Thesis)` | `ok` (fresh `<=30d`), `degraded` (stale `>30d`), `unavailable` (`not_configured` or real HTTP error). |
| 11 | `news_rss` | `Google News (Credit RSS)` | `ok` (headlines found), `degraded` (`no_matching_headlines`), `unavailable` (HTTP/XML error). |

---

## 4. Backward-Compatible 38-Column `data/ai-credit-history.csv` Schema

All **26 existing columns** retain their exact names and positions (`1..26`) so existing 55 historical rows and downstream readers (`monitor_positioning.py`, `monitor_stock.py`, `web/server.js`) remain 100% compatible. Twelve append-safe `v3` columns (`27..38`) are added:

| # | New Column | Semantics |
| :-: | :--- | :--- |
| 27 | `crwv_bond_5y_px` | CoreWeave 5Y HoldCo cash bond dollar price (e.g., `81.00`) |
| 28 | `orcl_bond_5y_px` | Oracle 5Y cash bond dollar price (e.g., `97.75`) |
| 29 | `crwv_conv_px` | CoreWeave `1.75% Dec '31` convertible dollar price (e.g., `76.55`) |
| 30 | `orcl_5s10s_bp` | Odd-lot-cleaned Oracle `10Y − 5Y` G-spread slope (bp) |
| 31 | `crwv_excess_basis_bp` | Date-aligned CoreWeave excess CDS-bond basis vs. hyperscaler raw basis (bp) |
| 32 | `orcl_ford_prem_bp` | Idiosyncratic AI premium: `ORCL 5Y CDS − Ford 5Y CDS` (bp) |
| 33 | `tauric_bbb_oas_bp` | Optional Tauric broad `BBB` corporate OAS (bp) — enables WoW OAS attribution |
| 34 | `tauric_b_oas_bp` | Optional Tauric broad `B` corporate OAS (bp) |
| 35 | `tauric_ccc_oas_bp` | Optional Tauric broad `CCC` corporate OAS (bp) |
| 36 | `stress_regime` | Canonical headline `Stress Regime` string |
| 37 | `credit_stress_score` | Bounded integer PM Credit Stress Score (`-10..+5`) |
| 38 | `desk_directive` | Canonical PM Credit Sizing & Hedge Directive |

---

## 5. Dual-Panel SVG Trend Chart Contract (`generate_svg_chart`)

1. **Panel 1 (`5Y CDS`):** Include **`Ford (F)`** as a dashed neutral non-AI benchmark (`#94a3b8`, `dash="3,3"`) alongside `ORCL`, `META`, `GOOG`, `AMZN`, `MSFT` (left axis) and `CRWV` (right axis).
2. **Regime Threshold Guides:** Draw subtle horizontal guide lines on Panel 1 at `ORCL 300 bp` / `400 bp` (left axis, when within axis bounds) so PMs visually see proximity to normalization and fallen-angel thresholds.
3. **Layout Safety (No Blank Top Gap):** When `len(cds_pts) < 2` and `len(bond_pts) >= 2`, render Panel 2 at the top (`mt=74`, `H=405`) instead of leaving a 400px blank top panel; when both have `< 2` points, render the placeholder card cleanly.

---

## 6. Mandatory Audit Invariants & Test Traceability

| ID | Invariant | Enforcing Unit Test (`tests/test_monitor_ai_credit.py`) |
| :--- | :--- | :--- |
| **INV-AC-ARCH-1** | **Single-Issuer Fault Isolation:** HTTP 502 on `F` or `MSFT` never crashes `fetch_all_gloom_cds`; remaining issuers load cleanly and `feed_states["gloom_cds"]` records `status="degraded"` + exact error reason (`retryable=True`). | `test_wave1_config_resilient_fetch_provenance_csv_and_svg` |
| **INV-AC-ARCH-2** | **No Import-Time Key Freezing & Honest Clock:** `config_from_env()` reads live env vars; `build_markdown(..., now_utc=...)` renders the real HKT timestamp (`HH:MM HKT`), not a hardcoded `(06:30 HKT)`. | `test_wave1_config_resilient_fetch_provenance_csv_and_svg` |
| **INV-AC-ARCH-3** | **38-Column Backward-Compatible CSV:** Loading a legacy 26-column CSV preserves all old rows and writes all 38 columns cleanly with existing 26 columns in exact order. | `test_wave1_config_resilient_fetch_provenance_csv_and_svg` |
| **INV-AC-ARCH-4** | **SVG `Ford` Benchmark, Threshold Guides & Bond-Only Layout:** Dual-panel SVG includes `FORD` legend/series and `300`/`400` threshold guides; bond-only (`len(cds_pts) < 2`) renders compact `height="405"` without a blank top panel. | `test_wave1_config_resilient_fetch_provenance_csv_and_svg` |
