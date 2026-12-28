# Positioning Regime Classification Specification

**Status:** Normative logic specification for [`classify_positioning_regime`](../scripts/monitor_positioning.py), [`compute_factor_stress`](../scripts/monitor_positioning.py), and [`classify_term_structure`](../scripts/monitor_positioning.py)  
**Verified By:** [`tests/test_monitor_positioning.py`](../tests/test_monitor_positioning.py)  
**Consumer Contract:** [`web/server.js`](../web/server.js) extracts `regime` via `/\*\*Positioning Regime:\s*`([^`]+)`\*\*/`.

---

## 1. Single Purpose

This spec governs **headline systematic-flow regime classification** — the top-line `Positioning Regime` label and `Desk Stance` banner shown on the dashboard overview card and executive snapshot.

It is intentionally separate from:
- **PM Book Directive sizing** (`docs/positioning-scorecard-spec.md`), which aggregates 9 signals into a `-17..+12` Gross/Net score.
- **CTA trend & cliff computation** (`docs/positioning-cta-shock-spec.md`), which supplies `weighted_cta` and downside `has_trigger_cliff`.

---

## 2. Shared Derived Inputs (Zero Drift Across Modules)

To prevent the headline regime banner from contradicting the PM Book Directive scorecard on the same trading day, these shared helper definitions are normative:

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
*(Aligned 1:1 with Scorecard Signal 7 in `docs/positioning-scorecard-spec.md`.)*

### 2.3 CTA Score Input (`build_markdown` wiring)

`build_markdown` **MUST** pass notional-weighted `weighted_cta` (`50% SPY / 35% QQQ / 15% IWM`) — **not** equal-weighted `composite_cta` — into `classify_positioning_regime`, matching the CTA headline label and Scorecard Signal 5.

---

## 3. Input Contract & Missing-Data Policy

All numeric thresholds **MUST** test `val is not None` explicitly. Missing (`None`) inputs **MUST NOT** satisfy a positive trigger (for example, missing CFTC COT `es_pct = None` cannot trigger `CROWDED / AIR-POCKET` or `ASYMMETRIC LONG`).

| Parameter | Type / Unit | Missing (`None`) Behavior |
| :--- | :--- | :--- |
| `vix` | `float \| None` (CBOE VIX close) | Skips `>= 25.0` and `<= 13.0` checks |
| `vix_ratio` | `float \| None` (`VIX / VIX3M`) | Skips `>= 1.00` and `<= 0.93` checks |
| `cta_score` | `int` (notional-weighted `-100..+100`) | Required (`0` if equity CTA rows unavailable) |
| `vol_ctrl_alloc` | `float \| None` (`%`) | Skips `>= 115.0` check (blocks `CROWDED / AIR-POCKET`) |
| `es_pct` | `float \| None` (`0..100` 52W COT pct) | Blocks both `CROWDED / AIR-POCKET` (`>= 80.0`) and `ASYMMETRIC LONG` (`<= 40.0`) |
| `vix9d_ratio` | `float \| None` (`VIX9D / VIX`) | Skips `>= 1.08` check |
| `vvix` | `float \| None` (CBOE VVIX) | Skips `>= 110.0` check |
| `skew` | `float \| None` (CBOE SKEW) | Skips `>= 145.0` check |
| `has_trigger_cliff` | `bool` | Downside sell-cliff flag from `positioning-cta-shock-spec.md` (`0.0 <= sma <= 1.5`) |
| `factor_stress` | `bool` | Output of `compute_factor_stress(smh_sma200, mtum_sma200)` |
| `correlation_pinch` | `bool` | Output of `analyze_dispersion_correlation(... )["pinch"]` |
| `vol_ctrl_flow` | `str \| None` | `"FORCED SELLING"` triggers `MECHANICAL FLUSH` (aligning with Scorecard circuit breaker) |

---

## 4. Regime Evaluation Precedence (Strict Top-to-Bottom)

| Priority | Regime Label | Exact Condition |
| :---: | :--- | :--- |
| **1** | `MECHANICAL FLUSH` | `(vix_ratio is not None and vix_ratio >= 1.00)` **OR** `(vix9d_ratio is not None and vix9d_ratio >= 1.08)` **OR** `(vix is not None and vix >= 25.0)` **OR** `cta_score <= -35` **OR** `vol_ctrl_flow == "FORCED SELLING"` |
| **2** | `CROWDED / AIR-POCKET` | `(vix is not None and vix <= 13.0)` **AND** `(vol_ctrl_alloc is not None and vol_ctrl_alloc >= 115.0)` **AND** `cta_score >= 60` **AND** `(es_pct is not None and es_pct >= 80.0)` |
| **3** | `FRAGILE / TRIGGER CLIFF` | (`has_trigger_cliff` **AND** (`factor_stress` **OR** `correlation_pinch` **OR** `(skew is not None and skew >= 145.0)` **OR** `(vvix is not None and vvix >= 110.0)`)) **OR** (`factor_stress` **AND** (`(skew is not None and skew >= 145.0)` **OR** `correlation_pinch`)) |
| **4** | `ASYMMETRIC LONG` | `(vix_ratio is not None and vix_ratio <= 0.93)` **AND** `cta_score >= 10` **AND** `not factor_stress` **AND** `not correlation_pinch` **AND** `(es_pct is not None and es_pct <= 40.0)` |
| **5** | `STOCK-PICKER GRIND` | Default fallback when none of Priorities 1–4 match |

---

## 5. Mandatory Logic Audit Invariants (Enforced by Unit Tests)

1. **Circuit-Breaker Alignment:** Whenever `vix_ratio >= 1.00` or `vol_ctrl_flow == "FORCED SELLING"` (the Scorecard `forced_unwind` triggers), `classify_positioning_regime` **MUST** return `MECHANICAL FLUSH` — never `STOCK-PICKER GRIND` or `ASYMMETRIC LONG`.
2. **No False Crowding Without COT:** If `es_pct is None`, `CROWDED / AIR-POCKET` **MUST NOT** fire even when `vix <= 13`, `vol_ctrl_alloc >= 115`, and `cta_score >= 60`.
3. **Zero-Percentile Fidelity:** `es_pct = 0.0` satisfies `es_pct <= 40.0` for `ASYMMETRIC LONG`.
4. **Threshold Parity:** `compute_factor_stress(-7.0, 0.0)` is `False` (matching Scorecard Signal 7), while `compute_factor_stress(-10.0, 0.0)` and `compute_factor_stress(0.0, -5.0)` are `True`; `classify_term_structure(0.95)` is `Flat / Watch` and `classify_term_structure(0.94)` is `Contango (Calm)`.
5. **Precedence Dominance:** A `MECHANICAL FLUSH` condition overrides `CROWDED / AIR-POCKET`, `FRAGILE / TRIGGER CLIFF`, and `ASYMMETRIC LONG`.
6. **All-`None` Safety:** Calling `classify_positioning_regime(None, None, 0, None, None)` never raises and returns `STOCK-PICKER GRIND`.
