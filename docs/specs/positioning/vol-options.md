# Vol Term Structure, Dispersion, VRP, Hedge Selection & Options Spec

**Normative for** `fetch_cboe_series`, `compute_percentile`, `_fmt_pct_rank`, `analyze_vol_term_structure`, `analyze_dispersion_correlation`, `recommend_hedge_structure`, `parse_cboe_daily_options_payload`, `summarize_cboe_options`, `fetch_cboe_options_stats`, `parse_tauric_options_positioning` in [`monitor_positioning.py`](../../../scripts/monitors/monitor_positioning.py), and Layer 0 [`vol_signals.py`](../../../scripts/common/core_analysis/vol_signals.py). **Tests:** [`test_monitor_positioning.py`](../../../tests/python/monitors/test_monitor_positioning.py) (`test_dispersion_correlation_and_cboe_options_parsing`, `test_vol_options_spec_date_alignment_pinch_and_cboe_reads`, `test_v4_vol_term_structure_alignment_live_guard_and_hedge_recommender`, `test_v4_tauric_options_walls_vixpiration_cot_staleness_and_provenance`, `test_p2_hedge_structure_fail_closed_and_vvix_guard`). **Consumers:** [`web/server.js`](../../../web/server.js) regexes for `vix`, `vixRatio`, `skew`, `cor1m` (see [`architecture-provenance.md`](./architecture-provenance.md) §3, incl. the `Live Vol Divergence Alert` non-hijack rule); [`scorecard.md`](./scorecard.md) Signals 1–4, 9; [`regime.md`](./regime.md) (`pinch`, `vix_live`, `vix_live_ratio`).

## 1. CBOE Ingestion & Percentiles

- **19 daily CSVs** from `cdn.cboe.com/api/global/us_indices/daily_prices/<FILE>`, last 260 valid `(date, float)` rows (`%m/%d/%Y` or ISO).
  - `CLOSE` column: `VIX1D VIX9D VIX VIX3M VIX6M VIX1Y COR1M COR3M COR6M COR1Y VXN RVX`.
  - Series-named column: `VVIX SKEW DSPX VIXEQ VXTLT GVZ OVX` (lookup order `value_col`, upper, `CLOSE`, `Close`).
- **`compute_percentile(value, series)`** (Tier A): empty → None (never `50.0`); else `round(#{x <= value} / n × 100, 1)`.
- **`_fmt_pct_rank`:** None → `—`; `(0, 1)` → `<1st`; `0.0` → `0th`; else English ordinal.

## 2. Term Structure & Live-VIX Guard (`analyze_vol_term_structure`)

- **Date alignment:** `vix_ratio` (VIX/VIX3M), `vix9d_ratio`, `vix1d_ratio`, `v3_v6_ratio`, `v3_v1y_ratio` divide values from the latest **common** date (`_aligned_latest_pair`, 3 dp; None if no common date or denominator `<= 0`). Tenors lagging `vix_date` go to `lagged_series`, set `stale_mismatch`, and mark `cboe_indices` `DEGRADED`.
- `vix_5d` = 5 sessions back; `vix1y` = CBOE primary, Tauric `vix_1y` only if CBOE empty. Also exports `vix_5d_chg`, `days_vix_backwardation`.
- **Live VIX** (Tauric, only when `vix_live_date > vix_date`): `vix_live_is_newer`, `vix_live_gap = live − vix`, `vix_live_ratio = live / vix3m`, `vix_live_spike = gap >= 1.5 or gap/vix >= 10%`.
- **Asymmetric rule:** if newer and `gap > 0`, `effective_vix_ratio = max(vix_ratio, vix_live_ratio)`; used by Signal 1, regime, hedge selector and `forced_unwind`. Live dips never lower it.

## 3. VRP (computed in `build_markdown`)

| Field | Definition |
| :--- | :--- |
| `vrp` | `VIX − rv_1m_used` (C2C `rv_21d` if Tauric OHLCV, else Parkinson; None if either missing) |
| `vrp_fwd` | `VIX − rv_ewma` (λ = 0.94) |
| `vrp_5d` | `VIX − rv_5d` |
| CSV `vrp_c2c` | `VIX − rv_21d_c2c` only; blank without C2C, so Parkinson never contaminates history |

`VRP > 0` = IV carry premium; `<= -2` = index gamma underpriced.

## 4. Dispersion & Cross-Asset Vol (`analyze_dispersion_correlation`)

- **Aligned spreads:** `disp_spread = DSPX − VIX`, `cor_slope = COR3M − COR1M`, `cor_1y_1m_slope = COR1Y − COR1M` (`>= 5` adds a mean-reversion tension note during pinch), `vix_vixeq_ratio`, `vxn_spread = VXN − VIX`, `rvx_spread = RVX − VIX`; `VXTLT`, `GVZ`, `OVX` with 1Y percentiles. `stale_mismatch` if `COR1M` or `DSPX` date ≠ VIX date.
- **Pinch / spike:**

| Mode | Pinch (with `disp_spread`) | Pinch (no `disp_spread`) | `corr_spike` |
| :--- | :--- | :--- | :--- |
| Percentile (`cor1m_n >= 120`) | pct `<= 10` & `COR1M <= 20` & disp `>= 15` | pct `<= 10` & `COR1M <= 12` | pct `>= 90` or `COR1M >= 45` |
| Fallback (`< 120` obs) | `COR1M <= 14` & disp `>= 15` | `COR1M <= 10` | `COR1M >= 32` |

  Read: pinch > spike > `Normal index correlation / dispersion regime`.
- **Vol divergence:** 1Y percentiles of `VXN − VIX` and `RVX − VIX` classify `BROAD SYSTEMIC STRESS` / `IDIOSYNCRATIC TECH/SEMI STRESS` / `MACRO INDEX HEDGE BID` / `NORMAL`; `ovx_alert` if `ovx_pct >= 90`.

## 5. Optimal Hedge Expression (`recommend_hedge_structure`)

Called with `vix_ratio = effective_vix_ratio` and `cor1m_pinch = disp["pinch"]`. First match wins:

| # | Condition | Expression |
| :-: | :--- | :--- |
| 0 | `vix, vix_ratio, vvix, skew, cor1m, vrp, vrp_fwd` all None | Hold existing hedges; verify feeds (fail-closed) |
| 1 | `vix_ratio >= 1.00` or `VIX >= 25` | Monetize / roll; collars or call overwrites, no fresh naked puts |
| 2 | **Gamma cheap:** `vrp <= -2`, `vrp_fwd` None or `<= -2`, `vrp_5d` None or `<= 0`, `VIX < 22` | `SKEW >= 150` → ATM/25Δ put spreads (+ `VIX` call spreads only if `VVIX` None or `< 110`); else outright ATM/25Δ puts or calendars |
| 3 | **Transitioning VRP:** `vrp <= -2`, `vrp_5d > 0`, `VIX < 22` | Defined-risk put spreads/collars; appends Post-Crush Healing note when active |
| 4 | **Rich fwd VRP:** `vrp_fwd >= 4`, `VIX < 22` | Financed put spreads or collars |
| 5 | `VVIX >= 115` | Defined-risk spreads/collars; no `VIX` calls |
| 6 | `SKEW >= 150` | 25Δ/10Δ put spreads (+ `VIX` call spreads if `VVIX < 90`) |
| 7 | `spot_up_vol_up` | Zero-cost collars / cheap 1–2M put spreads |
| 8 | `VIX <= 16` and (`SKEW` None or `< 140`) | Outright OTM puts / backspreads |
| 9 | `cor1m_pinch` True (or None and `COR1M <= 14`) | Index put spreads over single-stock puts |
| 10 | otherwise | Standard 1–2M put spreads sized to net beta |

## 6. Phase 1 Vol Signals ([`vol_signals.py`](../../../scripts/common/core_analysis/vol_signals.py), 0 scorecard points)

- **Post-Crush VRP Healing** (`detect_post_crush_vrp_healing`): `vrp <= -2`, `vrp_5d > 0`, `effective_vix_ratio < 1.00`, and roll-off projects buying (`delta_21d_pp >= 10` or `delta_5d_pp >= 1.5`, see [`vol-control.md`](./vol-control.md)).
- **42D Spot-Up / Vol-Up** (`compute_spot_vol_euphoria`): aligned `SPY/VIX` and `QQQ/VXN` up-day vol-up rate (`>= 8` up days), fires on `pct_1y >= 85` & `rate >= 35%`, or session burst `ret >= +0.5%` & `Δvol >= +0.5`.
- **25Δ skew:** `fetch_tauric_options_positioning` uses `chain_mode="two_expiry"` (`moneyness` sort, `second_expiry_min_dte=14`) and [`extract_chain_25d_skew`](../../../scripts/common/tauric/feeds.py); percentiles gate at `>= 60` logged sessions; CBOE `SKEW` is the zero-key fallback.
- **Banner precedence** (`resolve_desk_banner_precedence`): Tier 1 (`forced_unwind`, live VIX spike, `BROAD SYSTEMIC STRESS`) suppresses Tier 3–4 constructive banners; Tier 2 (`OVX >= 90th`, Signal 9 `-2`) appends a macro/energy caveat to Tier 3 constructive banners. All stay unscored pending a 60–90 session audit ([`eval_positioning_signals.py`](../../../scripts/ops/eval_positioning_signals.py)).

## 7. Options Flow

- **CBOE daily options** (`fetch_cboe_options_stats`, last 5 trading dates): ratio keys `TOTAL`, `EQUITY`, `INDEX`, `EXCHANGE TRADED PRODUCTS`, `SPX + SPXW + SPXO`, `CBOE VOLATILITY INDEX (VIX)` plus volume/OI books (`oi_pc`, `oi_cp` None on zero denominators); sorted by date; averages skip None. Read (`summarize_cboe_options`, 5D values when `>= 3` sessions; shares `PositioningThresholds` cutoffs with Signal 4): `eq <= 0.48` & `spx >= 0.90` → retail call froth vs institutional hedging; `eq >= 0.80` → retail put capitulation; `spx >= 1.35` → heavy institutional index hedging (hedged book, not panic); else balanced.
- **Tauric `SPY`/`QQQ`** (`parse_tauric_options_positioning`; `close > 0` required): nearest-expiry volume share, `max_pain` and distance; Call Wall = max call OI in `[0.98S, 1.15S]`, Put Wall = max put OI in `[0.85S, 1.02S]` (open-ended fallbacks). Near-expiry proxy:

$$\text{OI-GEX}_{\$M/1\%} = \sum_c s_c\,\Gamma_c\,\text{OI}_c\,M_c\,S^2 \cdot 0.01 / 10^6,\quad s_c = +1 \text{ call},\ -1 \text{ put}$$

  Always labelled an **unsigned OI-convention proxy** (never signed OPRA GEX) and excluded from scorecard/regime.

## 8. Calibration

| Parameter | Tier | Basis |
| :--- | :-: | :--- |
| Aligned ratios, percentile, VRP, OI-GEX | A | Identities |
| Live spike `+1.5` / `+10%` | C | Filters quote noise |
| Pinch/spike percentile gates and fallbacks | C | 1Y CBOE replay; bottom-decile COR1M pinning |
| VRP `-2` / `+4`, `SKEW 150`, `VVIX 90/110/115`, `VIX 16/22/25` | C | Vol-surface heuristics |
| Wall bands `[0.98, 1.15]` / `[0.85, 1.02]` | C | Excludes far-OTM lottery OI |

## 9. Invariants

| ID | Invariant | Test |
| :--- | :--- | :--- |
| **INV-VO-1** | `compute_percentile(15.0, []) is None`; `_fmt_pct_rank(0.4) == "<1st"`; `_fmt_pct_rank(0.0) == "0th"`. | `test_vol_options_spec_date_alignment_pinch_and_cboe_reads`, `test_v4_vol_term_structure_alignment_live_guard_and_hedge_recommender` |
| **INV-VO-2** | Lagged `VIX9D`/`DSPX`/`COR1M` pair on the latest common date (`stale_mismatch`); disjoint dates → None. | same as above |
| **INV-VO-3** | Newer live spike raises `effective_vix_ratio` and sets `vix_live_spike`; live dips or same-date quotes never change it. | `test_v4_vol_term_structure_alignment_live_guard_and_hedge_recommender` |
| **INV-VO-4** | Fallback mode: `COR1M 13%` without `DSPX` → no pinch; `9.5%` → pinch; `cor_1y_1m_slope >= 5` adds tension note. | `test_vol_options_spec_date_alignment_pinch_and_cboe_reads`, `test_v4_vol_term_structure_alignment_live_guard_and_hedge_recommender` |
| **INV-VO-5** | Every `recommend_hedge_structure` branch (§5) is deterministic: all-None → hold; `VVIX >= 115` precedes `SKEW >= 150`; gamma-cheap skips `VIX` calls when `VVIX >= 110`. | `test_v4_vol_term_structure_alignment_live_guard_and_hedge_recommender`, `test_p2_hedge_structure_fail_closed_and_vvix_guard` |
| **INV-VO-6** | Zero call/put OI → None (no `ZeroDivisionError`); all 4 CBOE reads sort chronologically. | `test_dispersion_correlation_and_cboe_options_parsing`, `test_vol_options_spec_date_alignment_pinch_and_cboe_reads` |
| **INV-VO-7** | Tauric walls filter out-of-band strikes and `near_gex_m` is exact. | `test_v4_tauric_options_walls_vixpiration_cot_staleness_and_provenance` |
