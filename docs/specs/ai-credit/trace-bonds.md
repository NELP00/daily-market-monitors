# AI Credit Stress Monitor — FINRA TRACE Cash Bond Hygiene, Ecosystem & Basis Spec (`v4`)

> **Single Purpose:** Enforce all-tenor FINRA TRACE odd-lot Winsorization (including `1D`/`1W` spread deltas and 7-session tape reconciliation), strict date-aligned **matched-intersection** CDS-vs-bond `Excess Basis`, `ust_curve > 5d` & per-bond staleness/roll-down guards, daily-liquid **AI Power / DC REIT / Private-Credit BDC** cash bonds, and analytical convertible **straight-bond floor** valuation in [`scripts/monitors/monitor_ai_credit.py`](../../../scripts/monitors/monitor_ai_credit.py).

## 1. Problem Statement
In `v2`/`v3`:
1. `_compute_spread_changes` ran *before* `annotate_bond_hygiene` on raw un-Winsorized `g_spread_bp` and used unbounded `dates[-6]`.
2. The 7-session cash bond tape showed raw `g_spread_bp` next to Winsorized `Hyperscaler Avg` without `⚠️` markers.
3. `hyp_basis` could mix a partial-issuer CDS average against the 4-issuer bond average, and `ust_curve` lacked the `> 5d` staleness degradation check.
4. No cash credit benchmarks existed for AI Power IPPs, IG Data-Center REITs, or Private-Credit BDCs (`GEV`, `CEG`, `VST`, `TLN`, `EQIX`, `DLR`, `OBDC`, `ARCC`).
5. `CRWV 1.75% Dec '31 Conv` showed `Option-adj*` without quantifying its straight-bond floor vs. embedded equity-call option value.

## 2. Normative Invariants

### `INV-AC-TRACE-1` — All-Tenor Odd-Lot Detection, Winsorized `1W` & Tape Reconciliation
- Run `annotate_bond_hygiene(entry, ref_date=..., is_hy=...)` (`is_hy=True` for `CRWV*` and `TLN`) on **every** bond bucket (`bonds_5y`, `bonds_10y`, `bonds_front`, `bonds_convert`, `bonds_ecosystem`) **BEFORE** calling `_compute_spread_changes(entry["daily"], value_key="effective_g_spread_bp")`.
- `_compute_spread_changes` strictly bounds `chg_1w` to `[5, 10]` calendar days (closest to 7d), falling back to `dates[-6]` only if `<= 11` calendar days old (never reporting a 30d gap as `1W Chg`).
- Every derived aggregate — `Hyperscaler Avg`, `5s10s`, front-end slopes, `Excess Basis`, `1W Chg`, and `classify_regime` — uses `effective_g_spread_bp`.
- The **Recent 7-Session Cash Bond Spread Tape** marks Winsorized outlier prints with `⚠️` and includes a reconciliation footnote.

### `INV-AC-TRACE-2` — Strict Date-Aligned, Matched-Intersection CDS-vs-Bond Basis
- `_lookup_cds_for_date_strict(series_map, ticker, target_date, max_lag_days=2)` suppresses cross-week basis mismatches (`> 2d`).
- Compute `hyp_basis` strictly over the **exact matched intersection** of non-stale hyperscalers having both a 5Y bond print on `hyp_dt` and a `<= 2d` date-aligned 5Y CDS print (`len(matched_pairs) >= 2`), both in Markdown and in `crwv_excess_basis_bp` CSV persistence.

### `INV-AC-TRACE-3` — Per-Bond & Treasury Staleness (`> 5d`) + Roll-Down (`< 1.5Y`) Guards
- Check `ust_age = _csv_row_age_days(ust_latest_date, ref_date)`; degrade `feed_states["ust_curve"]` when `ust_age > UST_STALE_MAX_AGE_DAYS` (`5` calendar days).
- Stale bonds (`> 5d`) carry `[STALE Xd]` and are excluded from latest averages when non-stale peers exist; `< 1.5Y` bonds carry `[ROLL <1.5Y]`.

### `INV-AC-TRACE-4` — Analytical Convertible Straight-Bond Floor (`convertible_straight_bond_floor`)
- For `CRWV 1.75% Dec '31 Conv` (`21873SAE8`): render `Option-adj*` and compute the semi-annual straight-bond floor discounted at `CRWV`'s comparable `9.75% Oct '31` straight-bond YTM, showing `straight-bond floor ~XX.X (+YY.Y pts eq-opt)`.

### `INV-AC-TRACE-5` — 8-Bond AI Power, Data-Center REIT & Private-Credit BDC Ecosystem Panel
- Fetch 8 daily-liquid verified CUSIPs in the **same 2 batched TRACE POSTs** (zero extra HTTP calls):
  - **AI Power Equip & IPPs:** `GEV` (`36828AAA9`), `CEG` (`210385AK6`), `VST` (`92840VBA9`), `TLN` (`87422VAQ1` — HY).
  - **IG Data-Center REITs:** `EQIX` (`29444UBU9`), `DLR` (`25389JAU0`).
  - **Private-Credit BDCs:** `OBDC` (`69121KAL8` — Blue Owl Cap Corp), `ARCC` (`04010LBK8` — Ares Capital peer).
- Render `### AI Power, Data-Center REIT & Private-Credit BDC Cash Spreads (FINRA TRACE)` and report `AI Power IPP Avg`, `IG DC REIT Avg`, and **`OBDC − ARCC`** spread.

## 3. Verification
- Unit tests `test_wave2_trace_all_tenor_winsorize_basis_date_align_and_convert` and `test_v4_trace_ecosystem_bonds_winsorized_1w_matched_basis_and_conv_floor` in [`tests/python/monitors/test_monitor_ai_credit.py`](../../../tests/python/monitors/test_monitor_ai_credit.py) verify all 5 invariants.
