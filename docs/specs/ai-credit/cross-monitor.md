# AI Credit Stress Monitor — Cross-Monitor Upstream & Downstream Contracts

Normative for `load_upstream_macro_context` in [`monitor_ai_credit.py`](../../../scripts/monitors/monitor_ai_credit.py) and downstream consumers ([`monitor_fedwatch.py`](../../../scripts/monitors/monitor_fedwatch.py), [`monitor_positioning.py`](../../../scripts/monitors/monitor_positioning.py), [`monitor_stock.py`](../../../scripts/monitors/monitor_stock.py), [`web/server.js`](../../../web/server.js)). Tests: [`test_monitor_ai_credit.py`](../../../tests/python/monitors/test_monitor_ai_credit.py) (`test_wave1_cross_monitor_fedwatch_gpu_coherence_and_ttl`, `test_v4_tauric_oas_history_attribution_jan1_drawdown_gpu_fallback_and_scorecard`, `test_wave1_config_resilient_fetch_provenance_csv_and_svg`).

## 1. Unified 5-Wave DAG Order (`22:20 UTC` / `06:20 HKT`, Firestore-Synced)

```text
Wave 1 (parallel): gpu-rent + fedwatch  ──▶  gpu-rent-history.csv, gpu-market-index.csv, fedwatch-history.csv
                                                           │
                                                           ▼
Wave 2:            ai-credit            ──▶  ai-credit-history.csv (47 cols) + ai-credit.md + SVG
                                                           │
                      ┌────────────────────────┬───────────┴────────────┐
                      ▼                        ▼                        ▼
Wave 3: positioning   │  Wave 5: stocks        │  Next-day Wave 1: fedwatch (credit_stress, <=7d)
```

All CSVs pull from and push to Firestore (`ibkr-portfolio-db`) via `sync-monitor-firestore` so Wave 2 consumes fresh same-morning Wave 1 outputs with zero extra network calls.

## 2. Upstream CSV Ingestion & `<= 7d` TTL (`load_upstream_macro_context`)

`CROSS_CONTEXT_MAX_AGE_DAYS = 7` (relative to `us_market_date(now_utc)`). Always read the latest valid ISO-dated row (zero silent cross-row stitching). When `age_days > 7`: set `_meta["stale"] = True`, strip all numeric fields so stale data never fires alerts, and mark provenance `degraded` (`stale >7d`).

- **Link A — `fedwatch-history.csv` (All-In Funding Cost):** Reads `date`, `us5y`, `us10y`, `real_10y`, `be_10y`, `effr`, `sofr`, `regime`, `recession_prob_pct`, `cpi_yoy_implied`, `nfp_implied_k`. Computes `us5y_1w_bp` / `us10y_1w_bp` (`5–9d` lookback) to separate rates beta (`ΔUST`) from credit spread (`ΔG-Spread`) in `All-In Funding = UST_5Y + Spread`; flags `real_rate_squeeze` when fresh `real_10y >= 2.50%` or `us10y >= 4.75%`.
- **Link B — `gpu-rent-history.csv` + `gpu-market-index.csv` Fallback (Neocloud Collateral):** Reads `settle_{h100,b200,b300}`, `coreweave_{h100,b200}`, `nebius_{h100,b200}` (and `gpu-market-index.csv` `{h100,b200,b300}_idx`). Computes `<= 35d` drift (`drift_source="daily_settle"`), falling back to `gpu-market-index.csv` (`14–65d` MoM, `drift_source="market_index"`) if `< 5d` daily settle exists. When `drift_source == "none"` (`has_drift=False`), renders `Drift N/A (<5d settle history)` and **withholds** the Pillar 7 `+1` bonus. Active drift `<= -8%` flags `COLLATERAL IMPAIRMENT RISK` vs. balance-sheet/technical stress when GPU rates hold firm.

## 3. Downstream Contracts

- **`monitor_fedwatch.py` (next-day Wave 1):** Reads `stress_regime`, `transmission_stage`, `orcl_5y_bp`, `crwv_5y_bp`, `hyperscaler_bond_5y_bp`, `tauric_ccc_oas_bp` (`<= 7d`).
- **`monitor_positioning.py` (Wave 3):** Reads `date`, `orcl_5y_bp`, `crwv_5y_bp`, `ford_5y_bp` on latest non-empty CDS row.
- **`monitor_stock.py` (Wave 5):** Reads `date`, `crwv_5y_bp`, `orcl_5y_bp`, `ford_5y_bp`, `stress_regime`, `transmission_stage`, `desk_directive`, plus T-1 fallback `crwv_bond_5y_bp` and `hyperscaler_bond_5y_bp`.
- **`web/server.js` (`extractSummaryMetrics`, 7 regexes → 9 fields; CI requires `regime`, `orclCds`, `crwvCds`):**

```text
regime              /\*\*Stress Regime:\s*`([^`]+)`\*\*/
orclCds, orclWow    /\|\s*\*\*Oracle\s*\(`ORCL`\)\*\*\s*\|\s*\*\*([\d.,]+\s*bp)\*\*\|?[^|]*\|[^|]*\|\s*\*\*([+-]?[\d.,]+\s*bp|—)\*\*/
crwvCds, crwvWow    /\|\s*\*\*CoreWeave\s*\(`CRWV`\)\*\*\s*\|\s*\*\*([\d.,]+\s*bp)\*\*\|?[^|]*\|[^|]*\|\s*\*\*([+-]?[\d.,]+\s*bp|—)\*\*/
creditScore         /\*\*Credit Scorecard:\s*`([+-]?\d+)`/
deskDirective       /PM Directive:\s*`([^`]+)`/
orclFordPrem        /`ORCL\s*[−-]\s*Ford`\s*\*\*([+-]?[\d.,]+\s*bp)\*\*/
crwvBondPx          /\|\s*\*\*CoreWeave\*\*\s*\(`CRWV`\)\s*\|[^|]+\|[^|]+\|\s*([\d.]+)\s*\|/
```

## 4. Invariants & Test Traceability (`test_monitor_ai_credit.py`)

| ID | Invariant | Enforcing Test |
| :--- | :--- | :--- |
| **INV-AC-CROSS-1** | `> 7d` `fedwatch`/`gpu-rent` CSV sets `stale=True`, strips numerics, marks provenance `degraded`, and fires zero alerts. | `test_wave1_cross_monitor_fedwatch_gpu_coherence_and_ttl` |
| **INV-AC-CROSS-2** | Rates-vs-credit decomposition, `gpu-market-index.csv` fallback (`< 5d`), and `has_drift=False` honest `Drift N/A` guard. | `test_wave1_cross_monitor_fedwatch_gpu_coherence_and_ttl`, `test_v4_tauric_oas_history_attribution_jan1_drawdown_gpu_fallback_and_scorecard` |
| **INV-AC-CROSS-3** | Markdown matches all `web/server.js` regexes; `ai-credit-history.csv` keeps cols `1..38` intact (`47` total). | `test_wave1_config_resilient_fetch_provenance_csv_and_svg`, `test_wave3_regime_safety_scorecard_directives_and_web_contract` |
