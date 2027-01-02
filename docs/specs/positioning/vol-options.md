# Volatility Term Structure, Dispersion Pinch, VRP, Hedge Selection & Options Spec

**Document Version:** `4.0`  
**Effective Date:** `2026-12-28`  
**Status:** Normative logic specification for [`fetch_cboe_series`](../../../scripts/monitors/monitor_positioning.py), [`compute_percentile`](../../../scripts/monitors/monitor_positioning.py), [`_fmt_pct_rank`](../../../scripts/monitors/monitor_positioning.py), [`analyze_vol_term_structure`](../../../scripts/monitors/monitor_positioning.py), [`analyze_dispersion_correlation`](../../../scripts/monitors/monitor_positioning.py), [`recommend_hedge_structure`](../../../scripts/monitors/monitor_positioning.py), [`parse_cboe_daily_options_payload`](../../../scripts/monitors/monitor_positioning.py), [`summarize_cboe_options`](../../../scripts/monitors/monitor_positioning.py), [`fetch_cboe_options_stats`](../../../scripts/monitors/monitor_positioning.py), and [`parse_tauric_options_positioning`](../../../scripts/monitors/monitor_positioning.py)  
**Verified By:** [`tests/python/monitors/test_monitor_positioning.py`](../../../tests/python/monitors/test_monitor_positioning.py) (`test_dispersion_correlation_and_cboe_options_parsing`, `test_vol_options_spec_date_alignment_pinch_and_cboe_reads`, `test_v4_vol_term_structure_alignment_live_guard_and_hedge_recommender`, `test_v4_tauric_options_walls_vixpiration_cot_staleness_and_provenance`, `test_p2_hedge_structure_fail_closed_and_vvix_guard`)  
**Consumer Contract:** [`web/server.js`](../../../web/server.js) extracts `vix` (`/VIX\s+\*\*([\d.]+)\*\*/`), `vixRatio` (`/Ratio\s+\*\*([\d.]+)\*\*/`), `skew` (`/SKEW\s+\*\*([\d.]+)\*\*/`), and `cor1m` (`/COR1M\s+\*\*([\d.]+%)\*\*/`). See [`docs/specs/positioning/architecture-provenance.md`](./architecture-provenance.md) §3 for the non-hijack ordering rule on `Live Vol Divergence Alert`.

---

## 1. Single Purpose

This spec governs **19-series CBOE ingestion, date-aligned 6-point volatility term structure, asymmetric live-VIX staleness protection, Variance Risk Premium (`VRP`), dispersion/correlation pinch & cross-asset vol analytics, 6-tier vol-surface hedge selection, CBOE daily options Put/Call decomposition, and optional Tauric unsigned OI walls / near-expiry gamma proxy**.

It is intentionally separate from:
- **PM Book Directive Scorecard** (`docs/specs/positioning/scorecard.md`), which consumes `vix_ratio`, `effective_vix_ratio`, `vix9d_ratio` (Signal 1), `cor1m`, `vxn_spread`, `pinch` (Signal 2), `skew`, `vvix` (Signal 3), `equity_pc`/`spx_pc` (Signal 4), and `vxtlt` (Signal 9).
- **Headline Regime Classification** (`docs/specs/positioning/regime.md`), which consumes `pinch`, `vix_live`, and `vix_live_ratio`.

---

## 2. CBOE 19-Series Ingestion, Empirical Percentile & Rank Display

### 2.1 CBOE Official CSV Column Mapping (`CBOE_URLS`, `tail=260`)
All 19 official CBOE daily CSVs are fetched from `https://cdn.cboe.com/api/global/us_indices/daily_prices/<FILE>` and truncated to the last `260` valid `(YYYY-MM-DD, float)` pairs (`%m/%d/%Y` and `%Y-%m-%d` date formats accepted):
- **Column `"CLOSE"` (12 series):** `VIX1D`, `VIX9D`, `VIX`, `VIX3M`, `VIX6M`, `VIX1Y`, `COR1M`, `COR3M`, `COR6M`, `COR1Y`, `VXN`, `RVX`.
- **Series-named value column (7 series):** `VVIX` (`"VVIX"`), `SKEW` (`"SKEW"`), `DSPX` (`"DSPX"`), `VIXEQ` (`"VIXEQ"`), `VXTLT` (`"VXTLT"`), `GVZ` (`"GVZ"`), `OVX` (`"OVX"`). `fetch_cboe_series` checks `value_col`, `value_col.upper()`, `"CLOSE"`, `"Close"` in order so upstream column casing changes degrade safely.

### 2.2 Empirical Percentile (`compute_percentile(value, series)`) & Rank Display (`_fmt_pct_rank`)
- **Tier A Identity:** If `series` is empty → return `None` (**never** fabricate `50.0`). Otherwise:
  $$\text{pct} = \text{round}\!\left(\frac{|\{x \in \text{series} : x \le \text{value}\}|}{|\text{series}|} \times 100.0,\ 1\right) \in [0.0,\ 100.0]$$
- Display formatting (`_fmt_pct_rank`): `None` → `"—"`, values in `(0.0, 1.0)` (e.g., `0.4%` at a 1-year low) render as `"<1st"` rather than misleading `"0th"`; `0.0` renders `"0th"`; other values use standard English ordinals (`1st`, `2nd`, `3rd`, `11th..13th`, `Nth`).

---

## 3. Date-Aligned 6-Point Vol Term Structure & Live-VIX Guard (`analyze_vol_term_structure`)

### 3.1 Strict Session-Date Alignment
All 6-point CBOE vol-curve ratios (`vix_ratio = VIX/VIX3M`, `vix9d_ratio = VIX9D/VIX`, `vix1d_ratio = VIX1D/VIX`, `v3_v6_ratio = VIX3M/VIX6M`, `v3_v1y_ratio = VIX3M/VIX1Y`) **MUST** divide values from the **latest common trading date** via `_aligned_latest_pair` (returning `None` if no common date exists or denominator `<= 0`), rounded to `3` decimals. Never divide `series_a[-1]` by `series_b[-1]` when session dates disagree.
- `vix_5d` = `vix_series[-6][1]` when `len(vix_series) >= 6` (5-trading-day lookback), else `None`.
- `vix1y` uses CBOE's free `vix1y_series[-1][1]` as primary, falling back to `tauric_vts.get("vix_1y")` only when `vix1y_series` is empty.
- Any tenor among `(VIX1D, VIX9D, VIX3M, VIX6M, VIX1Y)` whose latest date disagrees with `vix_date` is recorded as `"<LBL>:<DATE>"` in `lagged_series`, sets `stale_mismatch = True`, and marks `cboe_indices` as `DEGRADED` in `Feed Provenance & Health`.

### 3.2 Asymmetric Live-VIX Staleness Guard
Because CBOE CSVs are settled EOD while Finviz ETF prices and optional Tauric live `VIX` update on newer sessions:
- When `tauric_vts["vix_live"]` is non-null AND `vix_date` and `vix_live_date` are non-empty with ISO string comparison `vix_live_date > vix_date`:
  - `vix_live_is_newer = True`
  - `vix_live_gap = round(vix_live - vix, 2)` (when `vix is not None`)
  - `vix_live_ratio = round(vix_live / vix3m, 3)` (when `vix3m is not None and vix3m > 0`)
  - `vix_live_spike = True` iff `vix_live_gap >= 1.5` **OR** `(vix is not None and vix > 0 and vix_live_gap / vix >= 0.10)`.
- **Asymmetric Protective Rule:** When `vix_live_is_newer` and `vix_live_ratio is not None` and `vix_live_gap > 0`:
  $$\text{effective\_vix\_ratio} = \max(\text{vix\_ratio},\ \text{vix\_live\_ratio})$$
  (or `vix_live_ratio` if `vix_ratio is None`). Live vol spikes immediately downgrade stale EOD contango in Scorecard Signal 1, Regime Priority 1, `recommend_hedge_structure`, and the `forced_unwind` circuit breaker. Live intraday *dips* (`vix_live_gap <= 0`) do **not** lower `effective_vix_ratio` before market close.

---

## 4. Variance Risk Premium (`VRP`) Definition

Computed in `build_markdown` to separate rich-IV carry environments from underpriced-gamma environments:
$$\text{VRP} = \text{round}\!\left(\text{VIX}_{\text{EOD}} - \text{RV}_{1\text{M,used}},\ 1\right)$$
- **Source precedence:** Uses `vc_details["rv_1m_used"]`, which prefers true 21-day close-to-close RMS RV (`spy_ohlcv["rv_21d"]`, `price_basis: "split_dividend_adjusted"`) when Tauric OHLCV is available, falling back to Finviz Parkinson `rv_1m_est` in zero-key mode. Returns `None` if either `vix` or `rv_1m_used` is `None`.
- **CSV persistence distinction:** `positioning-history.csv` persists `vrp_c2c = round(vix - rv_21d_c2c, 1)` strictly from C2C RV (blank `""` when Tauric OHLCV is absent) so Parkinson approximations never contaminate longitudinal C2C VRP series.
- **Sign convention:** `VRP > 0` = implied vol trades at a carry premium over realized vol; `VRP <= -2.0` = implied index vol trades materially below realized vol (index gamma is underpriced).

---

## 5. Dispersion, Correlation Term Structure & Cross-Asset Vol (`analyze_dispersion_correlation`)

### 5.1 Date-Aligned Cross-Series Spreads
Every cross-series spread uses `_aligned_latest_pair` (returning `None` if no common trading date exists):
- `disp_spread = round(DSPX - VIX, 1)`
- `cor_slope = round(COR3M - COR1M, 1)`
- `cor_1y_1m_slope = round(COR1Y - COR1M, 1)` (`>= +5.0` pts appends sharp mean-reversion tension note during pinch)
- `vix_vixeq_ratio = round(VIX / VIXEQ, 3)` (denominator `> 0`; constituent-vol cross-check via free CBOE `VIXEQ`)
- `vxn_spread = round(VXN - VIX, 2)`, `rvx_spread = round(RVX - VIX, 2)`
- Free cross-asset CBOE vol series with 1Y empirical percentiles: `VXTLT` (20Y Treasury ETF vol — free zero-key duration-vol proxy), `GVZ` (Gold vol), `OVX` (Oil vol).
- `stale_mismatch = True` iff `vix_dt is not None` and (`cor1m_dt != vix_dt` OR `dspx_dt != vix_dt`).

### 5.2 Pinch & Correlation Spike Logic
- **Correlation Pinch (`pinch: bool`):**
  - When `disp_spread is not None`:
    ```text
    pinch = cor1m is not None
        AND (cor1m <= 14.0 OR (cor1m_pct is not None AND cor1m_pct <= 15.0))
        AND disp_spread >= 15.0
    ```
  - When `disp_spread is None`: `pinch = cor1m is not None AND cor1m <= 10.0`.
- **Correlation Stress (`corr_spike: bool`):** `cor1m is not None and cor1m >= 32.0`.
- **Read Precedence:** `pinch` > `corr_spike` > `"Normal index correlation / dispersion regime"`.

---

## 6. Vol-Surface-Aware Optimal Hedge Expression (`recommend_hedge_structure`)

In `build_markdown`, `recommend_hedge_structure` is called with `vix=vix`, `vix_ratio=eff_vix_ratio` (so live-VIX backwardation immediately triggers Priority 1), `vvix=vvix`, `skew=skew`, `cor1m=disp["cor1m"]`, `vrp=vrp`. Strict top-to-bottom precedence:

| Priority | Condition | Optimal Trade Expression |
| :---: | :--- | :--- |
| **0** | All 6 inputs (`vrp`, `vix`, `skew`, `vix_ratio`, `cor1m`, `vvix`) are `None` | Fail-closed: hold existing hedges — vol-surface feeds unavailable; verify live `VIX`/`SKEW` before sizing new options. |
| **1** | `(vix_ratio is not None and vix_ratio >= 1.00)` **OR** `(vix is not None and vix >= 25.0)` | Monetize / roll existing hedges — avoid paying peak backwardation vol; use put-spread collars or call overwrites rather than fresh naked puts. |
| **2** | `vrp is not None and vrp <= -2.0` AND `(vix is None or vix < 22.0)` | Negative VRP (index gamma underpriced): if `skew >= 145.0` → ATM/25Δ `SPX`/`QQQ` put spreads (sell rich OTM wing), adding `+ VIX call spreads` only when `vvix is None or vvix < 110.0` (else skip `VIX` calls with elevated `VVIX`); else → outright ATM/25Δ puts or calendar put spreads. |
| **3** | `vvix is not None and vvix >= 115.0` | Elevated vol-of-vol (`VVIX >= 115`): use defined-risk `SPX`/`QQQ` put spreads or collars; avoid buying expensive `VIX` calls. |
| **4** | `skew is not None and skew >= 145.0` | Steep OTM tail skew: fund `SPX`/`QQQ` 25Δ/10Δ put spreads (monetizing rich lower wing); append `" or VIX call spreads (exploiting depressed VVIX < 90)"` iff `vvix is not None and vvix < 90.0`. |
| **5** | `vix is not None and vix <= 16.0` AND `(skew is None or skew < 135.0)` | Low VIX + flat crash skew: outright OTM `SPX`/`QQQ` puts or put backspreads offer asymmetric cheap convexity. |
| **6** | `cor1m is not None and cor1m <= 14.0` | Dispersion pinch: favor index (`SPX`/`QQQ`) put spreads over single-stock puts for correlation-snapback convexity. |
| **7** | Otherwise | Standard 1–2M `SPX`/`QQQ` put spreads sized to net beta. |

---

## 7. CBOE Daily Options Split & Optional Tauric Unsigned OI Walls

### 7.1 CBOE Daily Options (`fetch_cboe_options_stats` / `parse_cboe_daily_options_payload` / `summarize_cboe_options`)
- `fetch_cboe_options_stats` queries `https://cdn.cboe.com/data/us/options/market_statistics/daily/{date}_daily_options` over the last `lookback=5` trading dates from `vix_series`.
- Extracts case-insensitive ratio keys (`TOTAL`, `EQUITY`, `INDEX`, `EXCHANGE TRADED PRODUCTS`, `SPX + SPXW + SPXO`, `CBOE VOLATILITY INDEX (VIX)`) and `VOLUME`/`OPEN INTEREST` books (`oi_pc = round(oi_put / oi_call, 2)` if `oi_call > 0` else `None`; `oi_cp = round(oi_call / oi_put, 2)` if `oi_put > 0` else `None`).
- Sorts chronologically by ISO date; 5-session averages ignore `None`.
- Read precedence (synced 1:1 with Scorecard Signal 4):
  1. `eq_spot <= 0.48` AND `spx_spot >= 0.78` → `Retail single-stock call froth vs. institutional SPX/VIX hedging`
  2. `eq_spot >= 0.80` → `Broad retail put capitulation / fear (contrarian support)`
  3. `spx_spot >= 1.10` → `Heavy institutional index put buying active`
  4. Otherwise → `Balanced options put/call flow`

### 7.2 Optional Tauric `SPY`/`QQQ` Options Positioning (`parse_tauric_options_positioning`)
- Requires `underlying.close > 0` (raises `ValueError` otherwise).
- **Nearest-Expiry Concentration:** Sorts `expiry_payload["data"]` ascending by `expiry`; `nearest_vol_share_pct = round((near_vol / tot_vol) * 100.0, 1)` when `tot_vol > 0`; extracts `max_pain` and `max_pain_dist_pct`.
- **Tactical OI Walls:** Call Wall = strike with max Call OI inside `[0.98 * S, 1.15 * S]` (fallback `>= 0.98 * S`; requires Call OI `> 0`). Put Wall = strike with max Put OI inside `[0.85 * S, 1.02 * S]` (fallback `<= 1.02 * S`; requires Put OI `> 0`).
- **Unsigned OI-Convention Near-Expiry Gamma Proxy (`near_gex_m`, `$M` per 1% spot move):**
  $$\text{OI-GEX}_{\$M/1\%} = \text{round}\!\left(\sum_{c} s_c \cdot \Gamma_c \cdot \text{OI}_c \cdot M_c \cdot S^2 \cdot 0.01 / 10^6,\ 1\right)$$
  where $s_c = +1$ for calls, $s_c = -1$ for puts, $M_c = \text{multiplier}$ (default `100.0`), skipping rows with missing `gamma` or `OI <= 0`.
- **Mandatory Honesty Rule:** Must always be labeled as an *unsigned OI-convention proxy* (never represented as signed OPRA customer-origin GEX) and excluded from Scorecard/Regime triggers.

---

## 8. Parameter Calibration & Model-Tier Disclosure

| Parameter | Value | Tier | Economic / Empirical Rationale |
| :--- | :--- | :---: | :--- |
| Date-aligned ratios, `compute_percentile`, `VRP`, `OI-GEX` formula | Exact definitions | **Tier A** | Zero-parameter mathematical/exchange identities. |
| `vix_live_spike` (`>= +1.5 pts` or `>= +10%`) | `+1.5` / `+10%` | **Tier C** | Filters minor intraday quote noise while flagging genuine gap-ups (`+2.28 pts` on `2026-12-28`). |
| `COR1M <= 14%` & `DSPX−VIX >= 15` (`pinch`); `>= 32%` (`corr_spike`) | `14%`, `15 pts`, `32%` | **Tier C** | Bottom-decile S&P 1M implied correlation (`~8–14%`) historically characterizes dispersion-pod pinning; `>= 32%` signals macro contagion. |
| `VRP <= -2.0`, `SKEW >= 145`, `VVIX < 90`, `VIX <= 16` | `-2.0`, `145`, `90`, `16` | **Tier C** | Vol-surface heuristics avoiding expensive far-OTM puts when crash wings are rich (`SKEW >= 145`) and capturing cheap vol-of-vol (`VVIX < 90`). |
| Tactical Wall Band (`[0.98S, 1.15S]` / `[0.85S, 1.02S]`) | `±15%` / `±2%` | **Tier C** | Filters far-OTM LEAPS/lottery OI strikes (e.g., `$500` puts or `$850` calls on `$700` SPY) so walls reflect actionable near-term dealer strikes. |

---

## 9. Mandatory Logic Audit Invariants & Test Traceability

| ID | Invariant | Enforcing Unit Test (`tests/python/monitors/test_monitor_positioning.py`) |
| :--- | :--- | :--- |
| **INV-VO-1** | `compute_percentile(15.0, []) is None`; `_fmt_pct_rank(0.4) == "<1st"`; `_fmt_pct_rank(0.0) == "0th"`. | `test_vol_options_spec_date_alignment_pinch_and_cboe_reads`, `test_v4_vol_term_structure_alignment_live_guard_and_hedge_recommender` |
| **INV-VO-2** | Lagged `VIX9D`/`DSPX`/`COR1M` strictly pair on latest common trading date (`stale_mismatch=True`); disjoint dates return `None`. | `test_vol_options_spec_date_alignment_pinch_and_cboe_reads`, `test_v4_vol_term_structure_alignment_live_guard_and_hedge_recommender` |
| **INV-VO-3** | Newer-session live VIX spike raises `effective_vix_ratio` & sets `vix_live_spike=True`; live intraday dip or same-date quote never alters `effective_vix_ratio`. | `test_v4_vol_term_structure_alignment_live_guard_and_hedge_recommender` |
| **INV-VO-4** | `COR1M = 13.0%` without `DSPX` yields `pinch=False`; `COR1M = 9.5%` yields `pinch=True`; `cor_1y_1m_slope >= 5.0` appends tension note. | `test_vol_options_spec_date_alignment_pinch_and_cboe_reads`, `test_v4_vol_term_structure_alignment_live_guard_and_hedge_recommender` |
| **INV-VO-5** | All 8 `recommend_hedge_structure` priority branches (`0..7`) resolve deterministically (`all None` → fail-closed hold; `VVIX >= 115` precedes `SKEW >= 145`; `VRP <= -2` skips `VIX` calls when `VVIX >= 110`). | `test_v4_vol_term_structure_alignment_live_guard_and_hedge_recommender`, `test_p2_hedge_structure_fail_closed_and_vvix_guard` |
| **INV-VO-6** | Zero Call/Put OI yields `None` without `ZeroDivisionError`; all 4 CBOE options read states sort chronologically. | `test_dispersion_correlation_and_cboe_options_parsing`, `test_vol_options_spec_date_alignment_pinch_and_cboe_reads` |
| **INV-VO-7** | `parse_tauric_options_positioning` filters out-of-band strikes (`[0.98S, 1.15S]` / `[0.85S, 1.02S]`) and computes exact signed-convention `near_gex_m`. | `test_v4_tauric_options_walls_vixpiration_cot_staleness_and_provenance` |

---

## Logic v2 Amendment (2027-01)
- `analyze_dispersion_correlation` gates `pinch` and `corr_spike` on 1Y empirical percentiles when `cor1m_n >= 120` (`<= 10th pct & <= 20% & disp_spread >= 15` for pinch; `>= 90th pct or >= 45%` for spike). Below 120 observations, legacy fixed thresholds apply.
- `recommend_hedge_structure` accepts `vrp_fwd` (`VIX − EWMA RV`) and `vrp_5d` (`VIX − 5D RV`). "Negative VRP / underpriced gamma" requires `vrp <= -2.0`, `vrp_fwd <= -2.0`, and `vrp_5d <= 0.0`. Decaying realized vol emits a `Transitioning VRP` defined-risk spread directive; `vrp_fwd >= +4.0` emits a `Rich forward VRP` financed-spread/collar directive. `SKEW` wing threshold raised to `150.0`.

## Phase 1 Vol-Surface & Precedence Amendment (2027-01)
- **Layer 0 Module (`scripts/common/core_analysis/vol_signals.py`):** Pure provider-neutral stdlib helpers (`detect_post_crush_vrp_healing`, `compute_spot_vol_euphoria`, `compute_vol_divergence_regime`, `resolve_desk_banner_precedence`).
- **Roll-Off-Linked Post-Crush VRP Healing:** Fires strictly when `vrp_21d <= -2.0`, `vrp_5d > 0.0`, `effective_vix_ratio < 1.00`, and exact Vol-Control roll-off projects mechanical buying (`delta_21d_pp >= +10.0` or `delta_5d_pp >= +1.5`). Refines the `Transitioning VRP` hedge directive without introducing a competing roll-off estimate. `analyze_vol_term_structure` also exports `vix_5d_chg` and `days_vix_backwardation`.
- **42D `Spot-Up / Vol-Up` & `two_expiry` `25Δ` Skew:** `compute_spot_vol_euphoria` measures rolling 42-session up-day vol-up frequency on date-aligned `SPY`/`VIX` and `QQQ`/`VXN` (`>= 8` up days) ranked against its trailing 1Y rolling distribution (`pct_1y >= 85` & `rate >= 35%`, or acute session burst `ret >= +0.50%` & `d_vol >= +0.50 pts`). `fetch_tauric_options_positioning` uses `chain_mode="two_expiry"` (`chain_sort="moneyness"`, `second_expiry_min_dte=14`) to extract an unsigned EOD `25Δ` Put−Call IV skew snapshot via shared [`extract_chain_25d_skew`](../../../scripts/common/tauric/feeds.py) (rolling percentiles gate at `>= 60` logged sessions; CBOE `SKEW` serves strictly as zero-key fallback). Inserts a `Spot-Up / Vol-Up` collar/put-spread branch in `recommend_hedge_structure` after `SKEW >= 150` and before low-VIX/generic fallbacks.
- **Cross-Index Vol Divergence & `OVX` Alert:** `analyze_dispersion_correlation` computes 1Y percentiles on date-aligned `VXN − VIX` and `RVX − VIX` spreads (omitting redundant `VIXEQ/VIX`), classifies `BROAD SYSTEMIC STRESS` / `IDIOSYNCRATIC TECH/SEMI STRESS` / `MACRO INDEX HEDGE BID` / `NORMAL`, and flags `ovx_alert` when `ovx_pct >= 90.0`.
- **4-Tier Desk Banner Precedence:** Tier 1 (`forced_unwind`, live `VIX` spike, `BROAD SYSTEMIC STRESS`) suppresses Tier 3–4 constructive banners (`post_crush_vrp`, `idiosyncratic_tech_vol`); Tier 2 (`OVX >= 90th`, Signal 9 `-2`) appends a macro/energy veto caveat to Tier 3 constructive alerts. All diagnostic banners remain **0 scorecard points** pending a 60–90 session forward-return audit (`scripts/ops/eval_positioning_signals.py`).

