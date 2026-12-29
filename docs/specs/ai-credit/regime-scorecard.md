# AI Credit Stress Monitor — Safe Regime Classification, Scorecard, Transmission Matrix & Web Contract Spec (`v4`)

> **Single Purpose:** Define fail-closed `classify_regime` semantics, the recalibrated deterministic 8-signal **AI Credit Stress Scorecard** (`-10..+5`), 5 canonical **PM Sizing Directives**, the **3-Tier AI Datacenter & Power Transmission Matrix**, prioritized **Desk Alerts**, and backward-compatible [`web/server.js`](../../../web/server.js) / [`web/app.js`](../../../web/app.js) dashboard summary extraction for [`scripts/monitors/monitor_ai_credit.py`](../../../scripts/monitors/monitor_ai_credit.py).

## 1. Problem Statement
In `v3`, the scorecard double-penalized flat `ELEVATED` sessions into `DEFENSIVE / CUT LEVERAGED AI BETA` (`-6`) because:
- Pillar 4 penalized `CRWV 1.75% Dec '31 Conv < 85` solely for its low coupon rather than audited 12M debt-wall coverage or true straight-bond floor distress (`< 65`).
- Pillar 6 relied on calendar `YTD` (resetting Jan 1) without real cash BDC credit (`OBDC` / `OBDC − ARCC`).
- Pillar 7 awarded `+1` even when `gpu-rent-history.csv` had `< 5d` history (`drift=None`).
- Pillar 8 penalized `CRWV` `8-K` Item `1.01`/`2.03` liquidity extensions identically to `Item 2.04` default acceleration.

## 2. Normative Invariants

### `INV-AC-REGIME-1` — Fail-Closed `classify_regime` & Magnitude Tie-Breaking
- When both `orcl_bp is None` and `crwv_bp is None` (without overriding cash-bond stress), MUST return `("DATA UNAVAILABLE", ...)` — never `NORMALIZING`.
- When either `orcl_bp is None` or `crwv_bp is None` (partial CDS loss without overriding acute stress), MUST return `("PARTIAL DATA / VERIFY CDS", ...)` rather than `NORMALIZING`.
- Callers pass Winsorized `orcl_5s10s`. Conflicting `ELEVATED` 1W moves break by normalized stress velocity (`orcl_1w / 10.0 + crwv_1w / 50.0 >= 0`).

### `INV-AC-SCORE-1` — Recalibrated 8-Signal AI Credit Stress Scorecard (`-10..+5`) & `transmission_stage`
- Pure, zero-I/O `evaluate_credit_scorecard(...)` produces `score` clamped to `[-10, +5]`, `active_signals`, `max_signals` (`8`), `directive`, `transmission_stage`, `components`, and `alerts`.
- Canonical directives: `<= -6` (or `HYPERSCALER CONTAGION`/`ACUTE STRESS`) `DEFENSIVE / CUT LEVERAGED AI BETA`; `-5..-3` `CAUTIOUS / NO NEW NEOCLOUD ADDS`; `-2..0` `SELECTIVE / HEDGE SPV & DURATION`; `+1..+2` `CONSTRUCTIVE / QUALITY AI INFRA ONLY`; `>= +3` `RISK-ON / FUNDING NORMALIZING`; override `HOLD / VERIFY CREDIT FEEDS` on `DATA UNAVAILABLE`, `PARTIAL DATA / VERIFY CDS`, or `active < 2`.
- The 8 recalibrated signals:
  1. **Core 5Y CDS Regime (`-3..+2`):** `ORCL >= 400`, `CRWV >= 1300`, or `regime in ("ACUTE STRESS", "HYPERSCALER CONTAGION")` (`-3`); `ELEVATED (WIDENING)` (`-2`); `ELEVATED` (`-1`); `ELEVATED (TIGHTENING)` or `PARTIAL DATA / VERIFY CDS` (`0`); `NORMALIZING` (`+2`).
  2. **Hyperscaler IG Contagion (`-2..+1`):** `>= 85` (`-2`); `>= 70` (`-1`); `< 60` (`+1`); else `0`.
  3. **Idiosyncratic AI Premium (`-1..+1`):** `ORCL − Ford >= 175` or fresh `ORCL − BBB >= 200` (`-1`); `ORCL − Ford <= 80` (`+1`); ignores stale Tauric OAS (`tauric_oas_stale=True`).
  4. **Curve & Audited 12M Refi Wall (`-2..+1`):** `inv_5s10s` or `inv_front` (`-2`); `crwv_12m_wall_squeeze` (XBRL `cash / debt_due_12m < 1.0x`) OR `crwv_conv_px < 65.0` (`-1`); steep cash curves without 12M wall squeeze (`+1`); low-coupon `65–85` convert noted without false `-1`.
  5. **CDS-vs-Bond Excess Basis (`-1..0`):** `crwv_excess_basis >= 100` or `orcl_excess_basis >= 50` (`-1`); else `0`.
  6. **SPV & Equity Divergence (`-2..0`):** SPV stress (`-1`) if `owl_ytd <= -20%`, `owl_dd_52w <= -25%`, `bizd_stressed` (200D/YTD/`52W DD <= -15%`), `obdc_5y_bp >= 210`, OR `obdc_arcc_spread >= 50`; `CRWV` equity squeeze divergence (`-1`).
  7. **Upstream Macro Rates & GPU Collateral (`-2..+1`):** Fresh `real_rate_squeeze` (`-1`); fresh `has_drift` + `collateral_impairment` (`B300`/`B200`/`H100` drift `<= -8%` **or** `List→Settle <= -30%`, checked even when `<5d` settle drift exists) (`-1`); `+1` only when fresh, `has_drift=True`, no `soft_gpu_drift` (`<= -5%`), no `list_to_settle_impairment`, `us10y < 4.50%`, and `real_10y < 2.25%`.
  8. **SEC Debt / Issuance / Distress Radar (`-1..0`):** `-1` on `Item 2.04` default/acceleration, `424B2`/`424B5` debt takedowns, or `ORCL` IG `Item 2.03`; `0` (`Runway/financing watch`) on non-default `CRWV` `Item 1.01`/`2.03` extensions. (`fetch_sec_debt_filings` returns `None` when `ok_count == 0`.)
- **Tiered AI Datacenter & Power Transmission (`transmission_stage`, persisted as col 47 in `ai-credit-history.csv`):**
  - `SYSTEMIC HYPERSCALER CONTAGION` (`hyp_5y_bp >= 85`)
  - `INFRASTRUCTURE CONTAGION WATCH` (`power_ipp_avg_bp >= 175` or `dc_reit_avg_bp >= 165`)
  - `CONTAINED TO NEOCLOUD / SPV` (default — Tier 1 Hyperscalers/GEV & Tier 2 Power IPPs/DC REITs intact while Tier 3 ORCL/CRWV/OBDC absorb stress).
- **Asymmetric Hysteresis (`evaluate_hysteresis`):** Evaluates `desk_directive` rank and `credit_stress_score` across prior dated `ai-credit-history.csv` rows (`band_cut = {4: 3.0, 3: 1.0, 2: -2.0, 1: -5.0}`, `fast_derisk` on `ACUTE STRESS`/`HYPERSCALER CONTAGION`/`DATA UNAVAILABLE`/`PARTIAL DATA / VERIFY CDS` or `SYSTEMIC HYPERSCALER CONTAGION`), rendering `> **Hysteresis / Confirmation:**` immediately below `> **Transmission Stage:**`.

### `INV-AC-WEB-1` — Backward-Compatible Dashboard Summary Contract
- Preserve all required and optional keys parsed by [`web/server.js`](../../../web/server.js) `extractSummaryMetrics`: `regime`, `orclCds`, `orclWow`, `crwvCds`, `crwvWow`, `creditScore`, `deskDirective`, `orclFordPrem`, `crwvBondPx`.

## 3. Verification
- Unit tests `test_wave3_regime_safety_scorecard_directives_and_web_contract`, `test_v4_tauric_oas_history_attribution_jan1_drawdown_gpu_fallback_and_scorecard`, `test_p0_p1_fail_closed_b300_lts_and_transmission_stage`, and `test_p2_hysteresis_banner_and_fast_derisk` in [`tests/python/monitors/test_monitor_ai_credit.py`](../../../tests/python/monitors/test_monitor_ai_credit.py) verify all invariants.
