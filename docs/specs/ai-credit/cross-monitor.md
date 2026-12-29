# AI Credit Stress Monitor (`v3`) — Cross-Monitor Upstream & Downstream Contract Spec

**Document Version:** `3.0`  
**Effective Date:** `2026-12-28`  
**Status:** Normative integration specification for [`load_upstream_macro_context`](../../../scripts/monitors/monitor_ai_credit.py) and downstream consumers ([`monitor_positioning.py`](../../../scripts/monitors/monitor_positioning.py), [`monitor_stock.py`](../../../scripts/monitors/monitor_stock.py), [`web/server.js`](../../../web/server.js))  
**Verified By:** [`tests/python/monitors/test_monitor_ai_credit.py`](../../../tests/python/monitors/test_monitor_ai_credit.py) (`test_wave1_cross_monitor_fedwatch_gpu_coherence_and_ttl`)

---

## 1. Single Purpose

This spec governs **all cross-monitor CSV interfaces** touching `monitor_ai_credit.py`:
1. **Upstream ingestion** of same-morning [`data/fedwatch-history.csv`](../../../data/fedwatch-history.csv) (`06:25 HKT`) and [`data/gpu-rent-history.csv`](../../../data/gpu-rent-history.csv) (`06:20 HKT`) with row coherence and `<= 7d` staleness TTL.
2. **Analytical decomposition** derived from those upstream links (rates-vs-credit all-in borrowing cost and neocloud GPU collateral revenue coverage).
3. **Downstream schema guarantees** protecting `monitor_positioning.py` (`06:35 HKT`), `monitor_stock.py` (`06:45 HKT`), and `web/server.js` (`/brief/*` & overview cards).

It is intentionally separate from:
- **System provenance & 38-column CSV persistence** (`docs/specs/ai-credit/architecture-provenance.md`).
- **Credit stress scorecard scoring weights** (`docs/specs/ai-credit/regime-scorecard.md`).

---

## 2. Daily Execution Order & Causal DAG (HKT / UTC)

```text
06:20 HKT (22:20 UTC)  gpu-rent-daily-monitor.yml   ──▶ data/gpu-rent-history.csv
06:25 HKT (22:25 UTC)  fedwatch-daily-monitor.yml   ──▶ data/fedwatch-history.csv
                                                               │
                                                               ▼
06:30 HKT (22:30 UTC)  ai-credit-daily-monitor.yml  ──▶ data/ai-credit-history.csv  (+ ai-credit.md + SVG)
                                                               │
                                         ┌─────────────────────┴─────────────────────┐
                                         ▼                                           ▼
06:35 HKT (22:35 UTC)  positioning-daily-monitor.yml             06:45 HKT (22:45 UTC)  stocks-daily-monitor.yml
```

Because `gpu-rent` (`06:20 HKT`) and `fedwatch` (`06:25 HKT`) both complete **before** `ai-credit` (`06:30 HKT`), `monitor_ai_credit.py` consumes fresh same-morning rates and GPU spot clearing prices with zero extra network calls.

---

## 3. Row-Coherent Upstream CSV Ingestion & `<= 7d` Staleness TTL (`load_upstream_macro_context`)

- **Max Age TTL:** `CROSS_CONTEXT_MAX_AGE_DAYS = 7` (calendar days relative to `us_market_date(now_utc)`).
- **Row Coherence Rule:** Always read the latest chronologically valid row by `date` (`YYYY-MM-DD`). Never stitch mismatched columns across different dates silently.
- **Staleness Suppression:** If `age_days > 7`:
  - Mark `_meta["stale"] = True`, `_meta["date"] = latest_date`, `_meta["age_days"] = age_days`.
  - Strip numeric values from the returned snapshot so stale rates or GPU prices **NEVER** trigger active credit-scorecard alerts or false collateral warnings.
  - Record `status="degraded"` and `reason="stale >7d (...)"` in `feed_states["fedwatch_csv"]` or `feed_states["gpu_rent_csv"]`.

### 3.1 Upstream Link A: `data/fedwatch-history.csv` (All-In Borrowing Cost Decomposition)
- **Columns consumed:** `date`, `us5y`, `us10y`, `real_10y`, `be_10y`, `effr`, `sofr`, `regime`.
- **Credit Decomposition:**
  - `All-In Funding Cost = UST_5Y + Spread` (e.g., `ORCL` 5Y YTM `8.01%` = `4.87%` UST + `314 bp` credit spread; `CRWV` 5Y YTM `15.52%` = `4.87%` UST + `1,065 bp` credit spread).
  - Computes 1W change in `us5y` and `us10y` (from `fedwatch-history.csv` rows `5–9` calendar days earlier when present) so the report explicitly states whether issuer all-in borrowing costs moved due to **rates beta (`ΔUST`)** vs. **idiosyncratic credit spread (`ΔG-Spread`)**.
  - Flags **`REAL-RATE REFI SQUEEZE`** when fresh `real_10y >= 2.50%` or `us10y >= 4.75%` (compounding refinancing risk on sub-IG/BBB- AI CapEx issuers).

### 3.2 Upstream Link B: `data/gpu-rent-history.csv` + `data/gpu-market-index.csv` Fallback (Neocloud GPU Collateral)
- **Columns consumed:** `date`, `settle_h100`, `settle_h200`, `settle_b200`, `settle_b300`, `coreweave_h100`, `coreweave_b200`, `coreweave_b300`, `nebius_h100`, `nebius_b200` (and `h100_idx`, `b200_idx`, `b300_idx` in `data/gpu-market-index.csv`).
- **Credit Collateral Read:**
  - Computes `<= 35d` drift in `settle_h100`, `settle_b200`, and `settle_b300` (`drift_source = "daily_settle"`).
  - **Index Fallback (`v4`):** When `gpu-rent-history.csv` has `< 5d` of daily settle rows (so `settle_*_drift_pct` is `None`), falls back to `data/gpu-market-index.csv` (`14–65d` MoM lookback, `drift_source = "market_index"`).
  - **No False-Stable Guard:** When `drift_source == "none"` (`has_drift = False`), the report explicitly renders `Drift N/A (<5d settle history) — collateral trend unconfirmed` and **withholds** the Pillar 7 `+1` bonus.
  - **Fundamental vs. Technical Stress Separation:**
    - Active drift `<= -8%` while `CRWV` CDS/bonds widen → **`COLLATERAL IMPAIRMENT RISK`** (GPU-SPV debt-service coverage eroding).
    - Positive/stable drift while `CRWV` CDS widens → **balance-sheet / technical hedging stress** rather than unit-economics collapse.

---

## 4. Downstream Backward-Compatibility Guarantees

`monitor_ai_credit.py` **MUST** preserve these exact downstream contracts:
1. **`monitor_positioning.py` (`data/ai-credit-history.csv`):** Expects columns `date`, `orcl_5y_bp`, `crwv_5y_bp`, `ford_5y_bp` on the latest non-empty CDS row.
2. **`monitor_stock.py` (`data/ai-credit-history.csv`):** Expects `date`, `crwv_5y_bp`, `orcl_5y_bp`, `crwv_bond_5y_bp`, `hyperscaler_bond_5y_bp` (and allows T-1 fallback on bond columns when TRACE lags holiday CDS marks).
3. **`web/server.js` (`extractSummaryMetrics`):**
   - `regime`: `/\*\*Stress Regime:\s*`([^`]+)`\*\*/`
   - `orclCds`, `orclWow`: `/\|\s*\*\*Oracle\s*\(`ORCL`\)\*\*\s*\|\s*\*\*([\d.,]+\s*bp)\*\*\|?[^|]*\|[^|]*\|\s*\*\*([+-]?[\d.,]+\s*bp|—)\*\*/`
   - `crwvCds`, `crwvWow`: `/\|\s*\*\*CoreWeave\s*\(`CRWV`\)\*\*\s*\|\s*\*\*([\d.,]+\s*bp)\*\*\|?[^|]*\|[^|]*\|\s*\*\*([+-]?[\d.,]+\s*bp|—)\*\*/`

---

## 5. Mandatory Audit Invariants & Test Traceability

| ID | Invariant | Enforcing Unit Test (`tests/python/monitors/test_monitor_ai_credit.py`) |
| :--- | :--- | :--- |
| **INV-AC-CROSS-1** | **Row Coherence & `<= 7d` Staleness Suppression:** A `fedwatch-history.csv` or `gpu-rent-history.csv` row older than 7 days sets `_meta["stale"] = True`, strips numeric values, marks provenance `degraded`, and never enters active credit alerts. | `test_wave1_cross_monitor_fedwatch_gpu_coherence_and_ttl` |
| **INV-AC-CROSS-2** | **Rates-vs-Credit, GPU Index Fallback & `has_drift` Guard:** Fresh `fedwatch` + `gpu-rent` (with `gpu-market-index.csv` fallback when `< 5d` settle exists and honest `Drift N/A` when neither exists) decompose cleanly. | `test_wave1_cross_monitor_fedwatch_gpu_coherence_and_ttl`, `test_v4_tauric_oas_history_attribution_jan1_drawdown_gpu_fallback_and_scorecard` |
| **INV-AC-CROSS-3** | **Downstream Contract Preservation:** Generated Markdown always matches `web/server.js` regexes, and `ai-credit-history.csv` preserves all 38 legacy/`v3` columns in exact order (`46` columns total). | `test_wave1_config_resilient_fetch_provenance_csv_and_svg` |
