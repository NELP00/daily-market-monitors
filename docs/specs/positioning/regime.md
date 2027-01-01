# Positioning Regime Classification Specification

**Document Version:** `4.0`  
**Effective Date:** `2026-12-28`  
**Status:** Normative logic specification for [`classify_positioning_regime`](../../../scripts/monitors/monitor_positioning.py), [`compute_factor_stress`](../../../scripts/monitors/monitor_positioning.py), and [`classify_term_structure`](../../../scripts/monitors/monitor_positioning.py)  
**Verified By:** [`tests/python/monitors/test_monitor_positioning.py`](../../../tests/python/monitors/test_monitor_positioning.py) (`test_regime_classification_calendar_and_pm_scorecard`, `test_regime_spec_precedence_parity_and_missing_data`, `test_v4_scorecard_and_regime_audit_fixes`)  
**Consumer Contract:** [`web/server.js`](../../../web/server.js) extracts `regime` via `/\*\*Positioning Regime:\s*`([^`]+)`\*\*/`; [`web/app.js`](../../../web/app.js) maps the canonical regime labels (incl. `SYSTEMATIC RE-RISKING` → `pill-pos`) to semantic pill colors (`pill-neg` / `pill-pos` / `pill-neu`).

---

## 1. Single Purpose

This spec governs **headline systematic-flow regime classification** — the top-line `Positioning Regime` label and dynamic active-driver `Desk Stance` banner shown on the dashboard overview card and executive snapshot.

It is intentionally separate from:
- **PM Book Directive sizing** (`docs/specs/positioning/scorecard.md`), which aggregates 9 signals into a `-14..+11` Gross/Net score.
- **Vol-Surface Hedge Selection** (`docs/specs/positioning/vol-options.md` §6), which generates the immediately following `Optimal Hedge Expression` callout via `recommend_hedge_structure(...)` without duplicating text inside `Desk Stance`.
- **CTA trend & cliff computation** (`docs/specs/positioning/cta-shock.md`), which supplies `weighted_cta`, `has_trigger_cliff`, and `has_fresh_breach`.

---

## 2. Shared Derived Inputs (Zero Drift Across Modules)

### 2.1 Term-Structure Label (`classify_term_structure(vix_ratio)`)

| Condition | Label |
| :--- | :--- |
| `vix_ratio is None` | `Unavailable` |
| `vix_ratio >= 1.00` | `Backwardation (Stress)` |
| `vix_ratio >= 0.95` | `Flat / Watch` *(aligned with Scorecard Signal 1 `>= 0.95`)* |
| Otherwise (`< 0.95`) | `Contango (Calm)` |

### 2.2 Factor Stress Flag (`compute_factor_stress(smh_sma200, mtum_sma200)`)
```text
factor_stress = (smh_sma200 is not None and smh_sma200 <= -10.0)
             OR (mtum_sma200 is not None and mtum_sma200 <= -5.0)
```
*(Aligned 1:1 with Scorecard Signal 7.)*

### 2.3 CTA Score & Effective Vol-Ratio Caller Contract
- `build_markdown` **MUST** pass notional-weighted `weighted_cta` (`50% SPY / 35% QQQ / 15% IWM`) — never equal-weighted `composite_cta`.
- Inside `classify_positioning_regime`:
  ```text
  eff_vr = vix_ratio
  if vix_live_ratio is not None and (eff_vr is None or vix_live_ratio > eff_vr):
      eff_vr = vix_live_ratio
  ```
- **Caller Guard (Synced with `docs/specs/positioning/vol-options.md` §3.2):** Callers (`build_markdown`) **MUST** pass `vix_live` and `vix_live_ratio` **only when `vts["vix_live_is_newer"]` is `True`** (`vix_live_date > vix_date`); `analyze_vol_term_structure` guarantees `vix_live_ratio is None` otherwise, preserving asymmetric protection (live spikes escalate stress; live dips never relax settled EOD stress).

---

## 3. Input Contract & Missing-Data Policy

All numeric thresholds **MUST** test `val is not None` explicitly. Missing (`None`) inputs **MUST NOT** satisfy a positive trigger.

| Parameter | Type / Unit | Missing (`None`) Behavior |
| :--- | :--- | :--- |
| `vix` | `float \| None` (CBOE VIX close) | Skips `>= 25.0` and `<= 13.0` checks |
| `vix_ratio` | `float \| None` (date-aligned `VIX / VIX3M`) | Skips `>= 1.00` and `<= 0.93` checks (unless `vix_live_ratio` supplied) |
| `cta_score` | `int` (notional-weighted `-100..+100`) | Required (`0` if equity CTA rows unavailable) |
| `vol_ctrl_alloc` | `float \| None` (`%`) | Blocks `CROWDED / AIR-POCKET` |
| `es_pct` | `float \| None` (`0..100` 52W COT pct; `None` if stale `> 14d`) | Blocks both `CROWDED / AIR-POCKET` (`>= 80.0`) and `ASYMMETRIC LONG` (`<= 40.0`) |
| `vix9d_ratio` | `float \| None` (`VIX9D / VIX`) | Skips `>= 1.08` check |
| `vvix` | `float \| None` (CBOE VVIX) | Skips `>= 110.0` check |
| `skew` | `float \| None` (CBOE SKEW) | Skips `>= 150.0` check |
| `has_trigger_cliff` | `bool` | Downside sell-cliff (`0.0 <= sma <= 1.5`) on `SPY`/`QQQ` |
| `has_fresh_breach` | `bool` | Active fresh 50D/200D breach/reclaim zone (`-1.5 <= sma < 0.0`) on `SPY`/`QQQ` |
| `factor_stress` | `bool` | Output of `compute_factor_stress(smh_sma200, mtum_sma200)` |
| `correlation_pinch` | `bool` | Output of `analyze_dispersion_correlation(...)["pinch"]` |
| `vol_ctrl_flow` | `str \| None` | `"FORCED SELLING"` triggers `MECHANICAL FLUSH` |
| `vix_live`, `vix_live_ratio` | `float \| None` | Newer-session live VIX guard (pass `None` when not newer); can trigger `MECHANICAL FLUSH` or block `ASYMMETRIC LONG` |

---

## 4. Regime Evaluation Precedence (Strict Top-to-Bottom)

| Priority | Canonical Regime Label | UI Pill (`web/app.js`) | Exact Condition |
| :---: | :--- | :---: | :--- |
| **0** | `DATA UNAVAILABLE` | `pill-neu` | All core vol/CTA/positioning inputs missing and `cta_score == 0` *(fail-closed, `INV-PM-2`)* |
| **1** | `MECHANICAL FLUSH` | `pill-neg` | `(eff_vr >= 1.00)` **OR** (`vix9d_ratio >= 1.08` **AND** (`eff_vr >= 0.95` **OR** `vix >= 20.0`)) **OR** `(vix >= 25.0)` **OR** `(vix_live >= 25.0)` **OR** `(tsmom_5d_chg <= -30 and rv_5d > rv_21d)` *(active flow, NOT static level)* **OR** `vol_ctrl_flow == "FORCED SELLING"` |
| **2** | `FRAGILE / TRIGGER CLIFF` | `pill-neg` | (`(has_trigger_cliff or has_fresh_breach)` **AND** (`factor_stress` **OR** `correlation_pinch` **OR** `skew >= 150.0` **OR** `vvix_elevated`)) **OR** (`factor_stress` **AND** (`skew >= 150.0` **OR** `correlation_pinch`)) **OR** (`correlation_pinch` **AND** (`skew >= 150.0` **OR** `vvix_elevated`)) *(appends **Flow tailwind** note if `rerisk_pipeline` is also active)* |
| **3** | `CROWDED / AIR-POCKET` | `pill-neg` | At least **3 of 4** crowding gauges (`vix <= 14.5`, `vol_ctrl_alloc >= 90.0`, `cta_score >= 50`, `es_pct >= 80.0`) **AND** `(eff_vr is None or eff_vr <= 0.92)` |
| **4** | `SYSTEMATIC RE-RISKING` | `pill-pos` | `eff_vr <= 0.95` **AND** ((`vol_ctrl_alloc <= 70.0` **AND** `vol_ctrl_delta_21d >= 10.0` **AND** (`cta_score <= 0` **OR** `es_pct <= 35.0`)) **OR** `flush_exhausted` (`prior_10d_max_vr >= 1.00` and `eff_vr < 0.98`)) |
| **5** | `ASYMMETRIC LONG` | `pill-pos` | `(eff_vr <= 0.93)` **AND** `cta_score >= 10` **AND** `not has_fresh_breach` **AND** `not factor_stress` **AND** `not correlation_pinch` **AND** `(es_pct is not None and es_pct <= 40.0)` |
| **6** | `STOCK-PICKER GRIND` | `pill-neu` | Default fallback when none of Priorities 0–5 match |

### 4.1 Dynamic Desk Stance Integrity (`FRAGILE / TRIGGER CLIFF`)
When Priority 2 fires, `Desk Stance` dynamically joins **only** the active driver fragments that actually evaluated `True`:
- `has_trigger_cliff` → `` `SPY`/`QQQ` sitting at 50D/200D CTA sell cliffs ``
- `has_fresh_breach` → `` active `SPY`/`QQQ` fresh 50D/200D breach/whipsaw zone ``
- `factor_stress` → `` AI-beta/momentum (`SMH`/`MTUM`) factor drawdown ``
- `correlation_pinch` → `` extreme `COR1M` dispersion pinch ``
- `skew >= 150.0` → `` elevated tail skew (`SKEW` <val>) ``
- `vvix_elevated` (1Y `>= 85th pct`, `<120 obs` fallback `>= 110`) → `` stressed vol-of-vol (`VVIX` <val>) ``

If `rerisk_pipeline` is simultaneously true, `Desk Stance` appends a **Flow tailwind:** note flagging the 21D Vol-Control re-leveraging pipeline / post-backwardation unclench.

---

## 5. Parameter Calibration & Model-Tier Disclosure

Logic v2 (2027-01) separates **positioning level** from **active flow** and centralizes cutoffs in `PositioningThresholds`, calibrated against a 1Y CBOE/Tauric replay (270 CBOE sessions, 197 aligned equity sessions). `MECHANICAL FLUSH` requires active flow (`TSMOM` 5D plunge with expanding RV, `VIX/VIX3M >= 1.0`, `VIX >= 25`, or Vol-Control `FORCED SELLING`) rather than static short CTA levels. `SYSTEMATIC RE-RISKING` avoids cybersecurity veto regex keywords (`MECHANICAL|FLUSH|DELEVER|...`) and sits **below** `FRAGILE / TRIGGER CLIFF`.

---

## 6. Mandatory Logic Audit Invariants & Test Traceability

| ID | Invariant | Enforcing Unit Test (`tests/python/monitors/test_monitor_positioning.py`) |
| :--- | :--- | :--- |
| **INV-REG-1** | **Circuit-Breaker & Live-VIX Alignment:** `vix_ratio >= 1.00`, `vix_live_ratio >= 1.00`, `vix_live >= 25.0`, active `tsmom_5d_chg <= -30 & rv_5d > rv_21d`, or `vol_ctrl_flow == "FORCED SELLING"` returns `MECHANICAL FLUSH`. | `test_regime_spec_precedence_parity_and_missing_data`, `test_v2_regime_level_vs_flow_and_rerisking` |
| **INV-REG-2** | **Calm-Surface Pinch + Skew Fragility & Flow Tailwind:** `FRAGILE / TRIGGER CLIFF` outranks `SYSTEMATIC RE-RISKING` and appends `Flow tailwind:` when re-leveraging conditions also hold. | `test_v2_regime_level_vs_flow_and_rerisking` |
| **INV-REG-3** | **Crowded 3-of-4 Rule:** 3 of 4 crowding gauges fire `CROWDED / AIR-POCKET`; 2 of 4 stays `STOCK-PICKER GRIND`. | `test_regime_spec_precedence_parity_and_missing_data` |
| **INV-REG-4** | **Zero-Percentile Fidelity:** `es_pct = 0.0` satisfies `ASYMMETRIC LONG` when other guards are clean. | `test_regime_spec_precedence_parity_and_missing_data` |
| **INV-REG-5** | **Level vs. Flow Separation:** Static short CTA level in calm contango with positive 21D Vol-Control pipeline returns `SYSTEMATIC RE-RISKING`, never `MECHANICAL FLUSH`. | `test_v2_regime_level_vs_flow_and_rerisking` |
| **INV-REG-6** | **All-`None` Safety & Term/Factor Parity:** `classify_positioning_regime(None, None, 0, None, None)` returns `DATA UNAVAILABLE`; `classify_term_structure` (`0.95 / 1.00`) and `compute_factor_stress` (`-10 / -5`) match Scorecard Signals 1 and 7. | `test_regime_spec_precedence_parity_and_missing_data` |
