# AI Credit Stress Monitor — FINRA TRACE Cash Bonds, Ecosystem & Basis

Normative for `fetch_finra_bond_spreads`, `annotate_bond_hygiene`, `_compute_spread_changes`, `_lookup_cds_for_date_strict`, and `convertible_straight_bond_floor` in [`monitor_ai_credit.py`](../../../scripts/monitors/monitor_ai_credit.py). Tests: [`test_monitor_ai_credit.py`](../../../tests/python/monitors/test_monitor_ai_credit.py) (`test_wave2_trace_all_tenor_winsorize_basis_date_align_and_convert`, `test_v4_trace_ecosystem_bonds_winsorized_1w_matched_basis_and_conv_floor`, `test_trace_odd_lot_quality_detector`).

**Scope:** All-tenor FINRA TRACE odd-lot Winsorization, bounded `1W` spread deltas, date-aligned matched-intersection CDS–bond `Excess Basis`, `ust_curve > 5d` & per-bond staleness/roll-down guards, 8 ecosystem bonds, and convertible straight-bond floor pricing.

## Normative Invariants

- **`INV-AC-TRACE-1` — All-Tenor Odd-Lot Winsorization & Bounded `1W`:** Run `annotate_bond_hygiene(entry, ref_date=..., is_hy=...)` (`is_hy=True` for `CRWV*` and `TLN`) on **every** bucket (`bonds_5y`, `bonds_10y`, `bonds_front`, `bonds_convert`, `bonds_ecosystem`) **before** `_compute_spread_changes(..., value_key="effective_g_spread_bp")`. `chg_1w` is bounded to `[5, 10]` calendar days (closest to 7d; `dates[-6]` fallback only if `<= 11d`). All derived aggregates (`Hyperscaler Avg`, `5s10s`, front slopes, `Excess Basis`, `1W Chg`, `classify_regime`) use `effective_g_spread_bp`; the 7-session tape marks Winsorized prints with `⚠️` and a footnote.
- **`INV-AC-TRACE-2` — Strict Matched-Intersection CDS-vs-Bond Basis:** `_lookup_cds_for_date_strict(series_map, ticker, target_date, max_lag_days=2)` suppresses `> 2d` mismatches. `hyp_basis` computes strictly over the exact intersection of non-stale hyperscalers having both a 5Y bond print on `hyp_dt` and a `<= 2d` 5Y CDS print (`len(matched_pairs) >= 2`), matching `crwv_excess_basis_bp` in CSV.
- **`INV-AC-TRACE-3` — Per-Bond & Treasury Staleness (`> 5d`) + Roll-Down (`< 1.5Y`):** Degrades `ust_curve` when `ust_age > 5d` (`UST_STALE_MAX_AGE_DAYS`). Stale bonds (`> 5d`) carry `[STALE Xd]` and drop from averages when fresh peers exist; `< 1.5Y` bonds carry `[ROLL <1.5Y]`.
- **`INV-AC-TRACE-4` — Convertible Straight-Bond Floor (`convertible_straight_bond_floor`):** For `CRWV 1.75% Dec '31 Conv` (`21873SAE8`), renders `Option-adj*` plus semi-annual straight-bond floor discounted at `CRWV 9.75% Oct '31` YTM (`straight-bond floor ~XX.X (+YY.Y pts eq-opt)`).
- **`INV-AC-TRACE-5` — 8-Bond Ecosystem Panel (Zero Extra HTTP Calls):** Batched inside the same 2 TRACE POSTs:
  - **AI Power Equip & IPPs:** `GEV` (`36828AAA9`), `CEG` (`210385AK6`), `VST` (`92840VBA9`), `TLN` (`87422VAQ1` — HY).
  - **IG DC REITs:** `EQIX` (`29444UBU9`), `DLR` (`25389JAU0`).
  - **Private-Credit BDCs:** `OBDC` (`69121KAL8`), `ARCC` (`04010LBK8`).
  - Reports `AI Power IPP Avg`, `IG DC REIT Avg`, and `OBDC − ARCC` spread.
