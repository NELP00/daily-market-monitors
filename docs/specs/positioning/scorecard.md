# PM Positioning Scorecard Specification (`build_pm_positioning_scorecard`)

**Document Version:** `4.0`  
**Effective Date:** `2026-12-28`  
**Status:** Normative logic specification for [`build_pm_positioning_scorecard`](../../../scripts/monitors/monitor_positioning.py)  
**Verified By:** [`tests/python/monitors/test_monitor_positioning.py`](../../../tests/python/monitors/test_monitor_positioning.py) (`test_regime_classification_calendar_and_pm_scorecard`, `test_pm_scorecard_spec_bounds_edge_cases_and_monotonicity`, `test_v4_scorecard_and_regime_audit_fixes`)  
**Consumer Contract:** [`web/server.js`](../../../web/server.js) extracts `pmScore` via `/Scorecard\s+\*\*([+-]?\d+)\*\*/`.

---

## 1. Purpose, Non-Goals & Calibration Disclosure

`build_pm_positioning_scorecard(ctx)` converts 9 cross-asset positioning, volatility, flow, and macro-veto inputs into a deterministic **PM Book Directive** (Gross/Net sizing stance) so calm headline `VIX` cannot mask fragile internals (live vol spikes, dispersion pinch, macro correlation contagion, tail skew, CTA sell cliffs / fresh breaches, Risk-Parity stress, or macro/credit vetoes).

**Model-Tier Disclosure (MRM Peer Review):** All 9 signal point weights, thresholds, and the 5-band directive cutoffs (`-10, -3, +2, +5`) are **Tier C discretionary PM risk guardrails**, with Logic v2 bounds `[-14, +11]` (vol cluster `#1+#3+#6` capped at `[-3, +3]`), calibrated against a 1Y CBOE/Tauric replay (270 CBOE sessions, 197 aligned equity sessions). See [`docs/specs/positioning/architecture-provenance.md`](./architecture-provenance.md) §1 and §7 for the historical v4 numerical trace.

**Non-goals:**
- It does **not** observe proprietary prime-brokerage Gross/Net leverage, single-name VIP crowding, or signed 0DTE dealer gamma (`GEX`). See `docs/specs/positioning/data-audit-and-paid-roadmap.md` and the report's `Coverage Boundary`.
- It does **not** perform network I/O; it is a pure deterministic function of `ctx`.

---

## 2. Input Contract & Missing-Data Policy

Every numeric check **MUST** test `val is not None` explicitly. Never use Python truthiness (`val or 0`, `val or 50`) because:
- `0.0` is a valid extreme value (e.g., `es_cot_pct = 0.0` is the 0th 52-week percentile — maximum bearish washout).
- `None` represents a missing/degraded feed and **MUST NOT** silently satisfy a bullish threshold.

| `ctx` Key | Type / Unit | Signal | Missing (`None`) Policy |
| :--- | :--- | :---: | :--- |
| `vix_ratio` | `float \| None` (date-aligned `VIX / VIX3M`) | 1, Circuit Breaker | Fallback when `effective_vix_ratio` is omitted; if both `None`, Signal 1 scores `0` (missing) |
| `effective_vix_ratio` | `float \| None` (`max(vix_ratio, vix_live_ratio)` on live spike) | 1, Circuit Breaker | Defaults to `vix_ratio` when omitted; asymmetrically overrides stale EOD contango when live VIX spikes |
| `vix9d_ratio` | `float \| None` (`VIX9D / VIX`) | 1 | Optional modifier; does not block `+2` if `effective_vix_ratio <= 0.82` |
| `vix1d`, `vix_live`, `vix_live_is_newer` | `float \| bool \| None` | 1 (display / provenance) | Live VIX guard annotation appended when `vix_live_is_newer` and `effective_vix_ratio > vix_ratio` |
| `cor1m` | `float \| None` (`%`) | 2 | U-shaped risk: `<= 16%` (`-1`), `18..28%` (`+1`), `>= 32%` (`-1`), `>= 45%` (`-2`) |
| `disp_spread` | `float \| None` (`DSPX − VIX`, pts) | 2 (display) | Displayed as `—` |
| `vxn_spread` | `float \| None` (`VXN − VIX`, pts) | 2 | Skips `>= 6.0` check if `None` |
| `corr_pinch` | `bool` | 2 | Defaults to `False` |
| `skew` | `float \| None` (CBOE SKEW) | 3 | Skips `>= 150` and `< 135` checks if `None` |
| `vvix` | `float \| None` (CBOE VVIX) | 3 | `>= 125.0` fires direct `-2` (acute vol-of-vol panic even when SKEW compresses); `>= 110.0` subtracts `1` |
| `equity_pc` | `float \| None` (CBOE Equity P/C) | 4 | Signal 4 scores `0` (missing) |
| `equity_pc_5d`, `vix_oi_cp` | `float \| None` | 4 (display) | Displayed as `—` |
| `spx_pc` | `float \| None` (CBOE SPX P/C) | 4 | Required for `-1` froth branch (`eq_pc <= 0.48` & `spx_pc >= 0.90`); `spx_pc >= 1.35` treated as hedged/neutral (`0`) |
| `weighted_cta` | `int \| float \| None` (`-100..+100`) | 5 | Signal 5 scores `0` if `None` (missing) |
| `eq_cta` | `int \| float \| None` | 5 (display) | Displayed as `—` |
| `shock_down15_delta` | `int \| float \| None` (`-1.5%` CTA Δ) | 5 | Required (`<= -20`) for cliff/fresh-breach `-2` branch |
| `has_cliff` | `bool` | 5 | Downside sell cliff (`0.0 <= sma <= 1.5`) on `SPY`/`QQQ` |
| `has_fresh_breach` | `bool` | 5 | Active fresh 50D/200D breach (`-1.5 <= sma < 0.0`) on `SPY`/`QQQ` — prevents non-monotonic score jump on DMA break |
| `vol_ctrl_flow` | `str \| None` (`MECHANICAL BUYING` / `NEUTRAL` / `FORCED SELLING`) | 6, Circuit Breaker | Signal 6 scores `0` if missing/neutral |
| `vol_ctrl_alloc` | `float \| None` (`%`) | 6 | Caps `+2` upgrade when already near leverage ceiling (`>= 125.0%`) |
| `vol_ctrl_delta_5d` | `float \| None` (pp) | 6 | Upgrades `MECHANICAL BUYING` from `+1` to `+2` when `>= 4.0` and `alloc < 125%` |
| `vol_ctrl_be` | `float \| None` (`%/day`) | 6 (display) | Displayed as `—` |
| `smh_sma200`, `mtum_sma200` | `float \| None` (`%` vs 200D) | 7 | Required (`> 0`) for `+2`; `smh <= -10` or `mtum <= -5` triggers `-1`/`-2` |
| `sphb_splv_1w` | `float \| None` (`%`) | 7 | Upgrades stress to `-2` when `< -1.5`, and fires fast `-1` pod-liquidation guard when `<= -3.5` before 200D breaks |
| `rsp_spy_1m` | `float \| None` (`%`) | 7 | Required (`>= -0.5`) for `+2` branch (missing breadth **cannot** award `+2`) |
| `es_cot_pct`, `rty_cot_pct`, `vix_cot_pct`, `jpy_cot_pct` | `float \| None` (`0..100`) | 8 | Tested with `is not None`; `0.0` is valid (`es_cot_pct <= 25.0` → `+1`) |
| `cot_stale` | `bool` | 8 | When `True` (`> 14d` old), Signal 8 scores `0` and records missing |
| `iwm_sma200` | `float \| None` (`%` vs 200D) | 8 | Context for `RTY`: `rty_cot_pct >= 85` penalizes iff `iwm_sma200 is None or iwm_sma200 < 0.0` (while `>= 90` always penalizes) |
| `fxy_1w`, `jpy_lev_net` | `float \| int \| None` | 8 | `jpy_cot_pct <= 15.0` AND `fxy_1w >= 1.5` fires `-1` Yen carry-unwind squeeze; `jpy_lev_net` alone is display context |
| `spy_rel_vol` | `float \| None` (`x` avg vol) | 9 | Soft `-1` cap only if macro & credit buckets are clean (`sc == 0`) |
| `real_10y`, `move_spot`, `vxtlt`, `rp_stress` | `float \| bool \| None` | 9 | Rates / bond-vol / Risk-Parity veto bucket (`-1`): `real_10y >= 2.50`, `move_spot >= 105.0`, (`move_spot is None` & `vxtlt >= 15.5`), or `rp_stress` |
| `orcl_cds`, `crwv_cds`, `ccc_oas_bp` | `float \| None` (bp) | 9 | Credit stress veto bucket (`-1`): `orcl >= 250`, `crwv >= 800`, or `ccc_oas >= 1000` |

---

## 3. Signal-by-Signal Truth Table & Achievable Bounds

Every signal is clamped to `[-2, +2]` via `max(-2, min(2, score))`.  
**Vol-Cluster Cap (Logic v2):** Signals **1** (Vol Term Structure), **3** (Dealer Vol-of-Vol), and **6** (Vol-Control) are summed and clamped to **`[-3, +3]`** (`vol_cluster_adj` recorded explicitly) to prevent triple-counting correlated volatility moves.  
**Exact achievable total range: `SCORECARD_MIN_SCORE = -14` to `SCORECARD_MAX_SCORE = +11`.**

| # | Signal Name | Bounds | Evaluation Order & Exact Conditions |
| :---: | :--- | :---: | :--- |
| **1** | **Vol Term Structure** *(vol cluster)* | `[-2, +2]` | Let `vr = effective_vix_ratio if not None else vix_ratio`:<br>1. `vr is None` → `0` (missing)<br>2. `vr >= 1.02` → `-2`<br>3. `vr >= 0.95` OR (`vix9d_ratio >= 1.12` AND `vr >= 0.90`) → `-1`<br>4. `vr <= 0.82` AND (`vix9d_ratio is None or vix9d_ratio <= 0.88`) → `+2`<br>5. `vr <= 0.90` → `+1`<br>6. Otherwise → `0` |
| **2** | **Dispersion / Correlation Pinch** | `[-2, +1]` | 1Y-percentile-gated when `cor1m_n >= 120`: pinch requires `cor1m_pct <= 10th` **and** `cor1m <= 20%` **and** `disp_spread >= 15`; spike fires at `>= 90th` or `>= 45%`. Short-history fallback keeps legacy fixed bands (`<=14%`, `>=32%`). |
| **3** | **Dealer Vol-of-Vol (SKEW = Cost)** *(vol cluster)* | `[-2, +1]` | **`SKEW` is decoupled from scoring** (used strictly for hedge wing selection). `VVIX >= 125` → `-2`; `VVIX >= 85th pct` (`<120 obs` fallback `>= 110`) → `-1`; `VVIX <= 40th pct` (fallback `< 92`) → `+1`. |
| **4** | **Options Sentiment Split** | `[-1, +2]` | Evaluates 5D smoothed `equity_pc_5d` / `spx_pc_5d` when available. `eq_eval <= 0.48 & spx_eval >= 0.90` → `-1`; `eq_eval >= 0.80` → `+2`; `spx_eval >= 1.35` → `0` *(recalibrated hedged book, not panic)*; `0.55 <= eq_eval <= 0.72` → `+1`. |
| **5** | **CTA Trend & Convexity** | `[-2, +2]` | Primary score = notional-weighted vol-scaled **`TSMOM`** when OHLCV history is available (DMA fallback). Symmetric convexity: `upside_asym = (shock_up20_delta >= abs(shock_down15_delta) + 10)`. Short CTAs with `upside_asym` score `+1`; constructive + `upside_asym` scores `+2`; fresh breach/cliff offset by `upside_asym` scores `0` / `-1`. |
| **6** | **Vol-Control Marginal Flow** *(vol cluster)* | `[-2, +2]` | Uses 21D roll-off pipeline alongside 5D flow: `FORCED SELLING` → `-2`; `delta_21d >= +20pp` (w/ `delta_5d >= 0`, `alloc < 125%`) → `+2`; `delta_21d >= +10pp` or `MECHANICAL BUYING` → `+1` (`+2` if `delta_5d >= 4pp & alloc < 125%`); `MILD TRIMMING` → `-1`. |
| **7** | **Factor, Breadth & Pod Tape** | `[-2, +2]` | 1. (`smh_sma200 <= -10.0`) OR (`mtum_sma200 <= -5.0`) → `-2` if (`sphb_splv_1w < -1.5`) else `-1`<br>2. (`sphb_splv_1m <= -5.0`) OR (`sphb_splv_1w <= -4.5` AND (`sphb_splv_1m is None` or `sphb_splv_1m < 0.0`)) → `-1`<br>3. `smh_sma200 > 0` AND `mtum_sma200 > 0` AND `rsp_spy_1m >= -0.5` → `+2`<br>4. Otherwise → `0` |
| **8** | **CFTC Fast-Money & Carry COT** | `[-2, +1]` | If `cot_stale` OR (`es_cot_pct is None and rty_cot_pct is None and vix_cot_pct is None`) → `0` (missing). `vix_cot_pct <= 20` → `-1`; `rty_trap or jpy_squeeze` → `-1`; `elif es_cot_pct <= 25` → `+1`. |
| **9** | **Liquidity, Real-Rate & Credit Veto** | `[-2, 0]` | Rates/bond-vol bucket (`-1`): `real_10y >= 2.50` OR `MOVE >= P85 (60D) & >= 95` (fallback `>= 105`) OR (`move_spot is None & VXTLT >= 85th pct` / fallback `>= 15.5`) OR `rp_stress`. Credit bucket (`-1`): `orcl >= 250` OR `crwv >= 800` OR `ccc_oas >= 1000`. |

---

## 4. Circuit Breaker & 5-Band Directive Mapping

### Hard Circuit Breaker (`forced_unwind`)
```text
forced_unwind = (vr_eff is not None and vr_eff >= 1.0)
             OR (vol_ctrl_flow == "FORCED SELLING")
```
When `forced_unwind` is `True`, the directive **MUST** immediately override any score to `MAX DEFENSIVE / DE-GROSS — FORCED LIQUIDATION GUARD`, and `forced_unwind_reasons` lists the exact tripped trigger(s) (tagging `"Live VIX/VIX3M"` when triggered by a newer-session live vol spike vs. `"VIX/VIX3M"` on EOD backwardation).

### Directive Bands (Synced 1:1 with Markdown Legend)

| Condition | PM Book Directive (`call`) |
| :--- | :--- |
| `data_unavailable` (all core vol/CTA/flow signals missing) and not `forced_unwind` | `HOLD / VERIFY POSITIONING FEEDS` *(fail-closed, `INV-PM-2`)* |
| `forced_unwind` **OR** `total <= -10` | `MAX DEFENSIVE / DE-GROSS — FORCED LIQUIDATION GUARD` |
| `-9 <= total <= -3` (and not `forced_unwind`) | `DEFENSIVE / HEDGED — TRIM HIGH-BETA GROSS, TIGHT NET, OWN CHEAP INDEX PUTS` |
| `-2 <= total <= +1` (and not `forced_unwind`) | `NEUTRAL / SELECTIVE — CAP GROSS, TIGHT NET, OWN INDEX HEDGES` |
| `+2 <= total <= +4` (and not `forced_unwind`) | `CONSTRUCTIVE — HOLD CORE GROSS, ADD ON 20D PULLBACKS` |
| `total >= +5` (and not `forced_unwind`) | `EXPAND GROSS & NET (+15-25% BETA) — PRESS BREAKOUTS` |

*(Reports also render `> **Hysteresis / Confirmation:** ...` computed via `scripts.common.core_analysis.hysteresis.evaluate_hysteresis` across prior `positioning-history.csv` rows with `date < session_date`, where `session_date` takes the max valid ISO date across `vix_date`, newer `vix_live_date`, and `spy_ohlcv["as_of"]`, clamped `<= us_market_date(now_utc)`.)*

---

## 5. Return Schema & Mandatory Audit Invariants

`build_pm_positioning_scorecard(ctx)` returns `{rows, total, vol_cluster_raw, vol_cluster_capped, vol_cluster_adj, min_score: -14, max_score: 11, max: 11, forced_unwind, forced_unwind_reasons, missing_signals, active_signals, data_unavailable, execution_flags, call}` (`max` retained as a backward-compatible alias for `max_score`).

| ID | Invariant | Enforcing Unit Test (`tests/python/monitors/test_monitor_positioning.py`) |
| :--- | :--- | :--- |
| **INV-SC-1** | **Exact Bounds & 5-Band Cutoffs:** Extreme bullish fixture hits `+11`; extreme bearish hits `-14`; exact boundary scores `+5, +4, +2, +1, -2, -3, -9, -10` map to the exact expected bands. | `test_pm_scorecard_spec_bounds_edge_cases_and_monotonicity`, `test_v2_percentile_cor1m_and_vol_cluster_cap` |
| **INV-SC-2** | **All-`None` & Falsy-Zero Safety:** `{}` scores `0` (`NEUTRAL / SELECTIVE`) without raising; `es_cot_pct = 0.0` awards `+1`; missing `rsp_spy_1m` blocks Signal 7 `+2`. | `test_pm_scorecard_spec_bounds_edge_cases_and_monotonicity` |
| **INV-SC-3** | **Live-VIX Staleness Protection:** Stale EOD `vix_ratio = 0.792` with newer `effective_vix_ratio = 0.916` downgrades Signal 1 from `+2` to `0`; `effective_vix_ratio = 1.03` trips `forced_unwind` citing `"Live VIX/VIX3M"`. | `test_v4_scorecard_and_regime_audit_fixes` |
| **INV-SC-4** | **CTA Cliff-to-Breach Monotonicity:** Transitioning from `has_cliff=True` (`+0.36%`) to `has_fresh_breach=True` (`-0.25%`) never improves Signal 5 (`-2 → -2 / -1`, never `0`). | `test_v4_scorecard_and_regime_audit_fixes` |
| **INV-SC-5** | **Options, Correlation, Vol-of-Vol & Cap Parity:** `spx_pc >= 1.35` with neutral `equity_pc = 0.60` scores `0` (hedged); `cor1m` pinch/spike percentile-gated at `>=120 obs` (legacy `<=14%`, `>=32%` fallback); `vvix = 130` with low `skew` → `-2`; `skew = 155` alone does not deduct; `vol_ctrl_alloc >= 125%` caps Signal 6 at `+1`; `NEUTRAL` 5D flow caps conditional 21D pipeline at `+1`. | `test_v4_scorecard_and_regime_audit_fixes`, `test_v2_regime_level_vs_flow_and_rerisking`, `test_v2_percentile_cor1m_and_vol_cluster_cap` |
| **INV-SC-6** | **COT Staleness, Carry Squeeze & `RTY` Context:** `cot_stale=True` scores `0` and marks Signal 8 missing; `jpy_cot_pct = 10` + `fxy_1w = +2.0` deducts `-1`; `rty_cot_pct = 87` with `iwm_sma200 = +3.0` does not falsely penalize, whereas `iwm_sma200 = -2.0` or `rty_cot_pct = 91` does. | `test_v4_scorecard_and_regime_audit_fixes` |
| **INV-SC-7** | **Free `VXTLT` & Risk-Parity Veto:** With `move_spot = None`, `vxtlt = 16.0` fires Signal 9 (`-1`); `move_spot = 80.0` takes precedence over `vxtlt = 16.5`; `rp_stress = True` fires Signal 9 (`-1`). | `test_v4_scorecard_and_regime_audit_fixes` |
| **INV-SC-8** | **Directional Monotonicity:** Worsening any bearish risk factor (`vix_ratio`, `skew`, `vvix`, `smh_sma200`, `real_10y`, `move_spot`, `orcl_cds`, `crwv_cds`, `ccc_oas_bp`) never increases `total`. | `test_pm_scorecard_spec_bounds_edge_cases_and_monotonicity` |

---

## 6. Phase 2: MECE 5-Pillar Breakdown & 7-Item Healing Checklist (`positioning_diagnostics.py`)

Implemented in Layer 0 [`scripts/common/core_analysis/positioning_diagnostics.py`](../../../scripts/common/core_analysis/positioning_diagnostics.py) with **zero competing composite index**:

- **MECE 5-Pillar Subtotals (`decompose_scorecard_pillars`):** Strictly partitions the 9 scorecard rows into 5 non-overlapping pillars — **Vol & Carry** (`#1 + #3`, `[-4..+3]`), **Dispersion & Options** (`#2 + #4`, `[-3..+3]`), **Systematic Flows** (`#5 + #6`, `[-4..+4]`), **Factor & Futures** (`#7 + #8`, `[-4..+3]`), and **Macro & Credit Veto** (`#9`, `[-2..0]`). Exact algebraic identity:
  $$\sum_{p=1}^{5} \text{pillar}_p + \text{vol\_cluster\_adj} \equiv \text{pm\_score["total"]}$$
  Persisted to `positioning-history.csv` (`pillar_*`) so 5D pillar deltas (`5..10` calendar-day lookback, closest to `7d`) surface which pillars are healing first vs. lagging.
- **7-Item Mechanical Healing Checklist (`build_healing_checklist`):** Auto-rendered under stress, fragility, crowding, or active-healing regimes (`MECHANICAL FLUSH`, `FRAGILE / TRIGGER CLIFF`, `CROWDED / AIR-POCKET`, `SYSTEMATIC RE-RISKING`, `total < 2`, or `forced_unwind`). Reports `PASS` / `WARN` / `FAIL` / `UNAVAIL` across: (1) Vol Term Structure, (2) Dealer Vol-of-Vol, (3) Vol-Control Roll-Off / Post-Crush Healing, (4) CTA Trend & Cliffs, (5) Factor & Pod Tape, (6) Corporate Buyback Window (single-source-of-truth with `compute_mechanical_calendar`), and (7) Macro & Credit Veto (`Signal 9` + `OVX`).

