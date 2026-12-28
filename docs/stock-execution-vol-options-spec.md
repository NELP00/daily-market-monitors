# Stock Monitor (`v3`) — Execution Triggers, Volatility, Earnings Window & Options Flow Spec

**Document Version:** `3.0`  
**Effective Date:** `2026-12-28`  
**Status:** Normative logic specification for [`compute_ohlcv_analytics`](../scripts/monitor_stock.py), [`parse_tauric_ohlcv_history`](../scripts/monitor_stock.py), [`fetch_tauric_ohlcv`](../scripts/monitor_stock.py), [`compute_execution_metrics`](../scripts/monitor_stock.py), [`format_earnings_label`](../scripts/monitor_stock.py), [`format_tauric_calendar_label`](../scripts/monitor_stock.py), [`resolve_earnings_event`](../scripts/monitor_stock.py), [`fetch_options_flow`](../scripts/monitor_stock.py), [`parse_tauric_options_positioning`](../scripts/monitor_stock.py), and [`fetch_tauric_options`](../scripts/monitor_stock.py)  
**Verified By:** [`tests/test_monitor_stock_institutional.py`](../tests/test_monitor_stock_institutional.py) (`test_wave2_execution_dma_ohlcv_earnings_and_options_guards`)

---

## 1. Single Purpose

This spec governs **single-stock quantitative execution & risk-sizing metrics**: exact `20/50/200-DMA` triggers and trigger-cliffs, close-to-close realized volatility and overnight gap share (via optional Tauric 260D OHLCV) vs. labeled Parkinson range fallback, `VRP`, `1σ` weekly vs. binary earnings move, US-Eastern earnings countdown, options flow staleness/liquidity/OI-wall diagnostics, and thin-tape guards.

It is intentionally separate from:
- **Fundamental valuation & peer comps** (`docs/stock-fundamentals-peers-spec.md`).
- **PM sizing scorecard assembly** (`docs/stock-scorecard-spec.md`), which consumes `exec_m`, `earnings_info`, and `options_flow` as read-only inputs.

---

## 2. Close-to-Close OHLCV Analytics (`compute_ohlcv_analytics` & Optional Tauric `/history`)

When `TAURIC_API_KEY` is configured, `fetch_tauric_ohlcv(ticker, api_key, feed_states)` fetches `/v1/securities/{sym}/history?interval=1d&limit=260` (same verified endpoint as `monitor_positioning.py` v4).
- Validates non-empty chronological daily bars with positive `close` (`price_basis` verified when present).
- Computes:
  - **Zero-Mean Annualized RMS Realized Volatility:** $\text{RV}_N = \sqrt{\frac{252}{N} \sum_{i=1}^{N} (\ln(C_i / C_{i-1}))^2} \times 100$ for `rv_5d`, `rv_10d`, `rv_21d`, `rv_63d`.
  - **Overnight Gap Share (`gap_vol_ratio`):** $\text{RV}_{\text{gap},21} / \text{RV}_{21}$ using $\ln(O_i / C_{i-1})$ over the trailing 21 sessions (flags gap-dominated single-stock risk when `>= 0.65`).
  - **Exact Simple Moving Averages:** `dma20`, `dma50`, `dma200` directly from settled closes (mean of last `20`, `50`, `200` closes).
  - **True Range `ATR(14)`:** Average of $\max(H_i - L_i, |H_i - C_{i-1}|, |L_i - C_{i-1}|)$ over trailing 14 sessions.
  - **Exact Trailing Returns:** `perf_1w` (`5` sessions), `perf_1m` (`21` sessions), `perf_ytd` (vs. last close of prior calendar year).

---

## 3. DMA Triggers, Cross-Feed Consistency, Cliffs & Volatility (`compute_execution_metrics`)

### 3.1 Cross-Feed DMA Consistency Rule (Fixes Finnhub/Finviz Timestamp Mismatch)
- **Priority 1:** Use exact `dma20`, `dma50`, `dma200` from `tauric_ohlcv` when available.
- **Priority 2 (Finviz Fallback):** Finviz computes `SMA20`, `SMA50`, `SMA200` percentage distances relative to **Finviz's own `Price`**. Therefore, back-solving `DMA = ref_px / (1 + sma_pct / 100)` **MUST** use `finviz_px = _parse_float(pos.get("Price"))` whenever positive, falling back to `spot_px` **only** if `finviz_px` is unavailable.
- Once `dma20/50/200` are known, current distances `dist_dma{20,50,200}_pct` are computed consistently against `spot_px`: `((spot_px / dma) - 1.0) * 100.0`.

### 3.2 Trigger-Cliff & ATR Framing (Tier C Heuristics)
- **Trigger-Cliff Window (`±2.0%` around `50D` or `200D`):**
  - `0.0 <= dist <= 2.0`: `cliff_support` (sitting directly above `50D`/`200D` sell cliff).
  - `-2.0 <= dist < 0.0`: `cliff_breach` (fresh `50D`/`200D` breakdown/reclaim inflection zone).
- **ATR Distance:** When `atr_14 > 0` and `dma50` (or `dma200`) is present, compute `dist_dma50_atr = (spot_px - dma50) / atr_14` so stops can be framed in ATR multiples.

### 3.3 Realized Vol, VRP & `1σ` Weekly Move
- **RV Hierarchy:**
  1. `tauric_ohlcv["rv_21d"]` → `rv_1m`, `rv_source = "C2C 21D"` (plus `rv_1w = tauric_ohlcv["rv_5d"]`, `gap_vol_ratio`).
  2. Finviz `Volatility` monthly range (`vol_parts[1] * 0.60 * sqrt(252)`) → `rv_1m`, `rv_source = "Parkinson est."`.
- **VRP (`iv_30d - rv_1m`):** `<= -5.0` → `"Options cheap vs RV"`; `>= +10.0` → `"Options rich vs RV"`; else `"Fairly priced vs RV"`.
- **`1σ` 1W Move:** `wk_pct = eff_vol / sqrt(52)`, `wk_usd = spot_px * (wk_pct / 100)`. Record `wk_move_basis = "IV"` (when `iv_30d` used) or `"RV"` (fallback). When `upcoming_binary` is `True`, annotate event-driven gap warning so diffusive `IV / sqrt(52)` is never mistaken for earnings-day move.

### 3.4 Thin-Tape Liquidity Guard (Gate 3 Mandatory)
- Parse `rel_vol = _parse_float(pos.get("Rel Volume"))`.
- If `rel_vol is not None and rel_vol < 0.65`: set `thin_tape = True`. Rendered Markdown **MUST** display a visible thin-tape warning (`⚠️ Thin tape (<0.65x avg)`) and propagate to Desk Alerts.

---

## 4. US-Eastern Earnings Countdown (`resolve_earnings_event`)

All earnings countdowns **MUST** be evaluated against `us_market_date(now_utc)` (`America/New_York`), never `now_hkt.date()` (which leads US Eastern by 13–14 hours).

### 4.1 Complete Boundary Table (Fixes `delta == -1` → `_(in -1d)_` Bug)

| `delta = (earnings_date - mkt_date).days` | Rendered Tag | `upcoming_binary` |
| :--- | :--- | :---: |
| `delta < -1` | `_(past — awaiting next date)_` | `False` |
| `delta == -1` | `_(reported yesterday — post-earnings reaction)_` | `False` |
| `delta == 0` | `⚠️ _(earnings today)_` | `True` |
| `1 <= delta <= 14` | `⚠️ _(upcoming binary event in {delta}d)_` | `True` |
| `delta > 14` | `_(in {delta}d)_` | `False` |

- `resolve_earnings_event(tauric_calendar, positioning, mkt_date)` prefers Tauric `/calendar` over Finviz `Earnings` and returns `{label, upcoming_binary, days_to_earnings, source, date}` so `upcoming_binary` is **never discarded**.

---

## 5. Options Flow Staleness, Liquidity & Optional Tauric OI Walls

### 5.1 OptionCharts Hygiene (`fetch_options_flow`)
- **Date Staleness:** Parse `opt_date` (`%b %d, %Y`, e.g., `"Dec 24, 2026"`) to ISO `opt_date_iso`. If `ref_date` is provided and `(ref_date - opt_date_obj).days > 5`, set `opt_stale = "true"` and mark `optioncharts_flow` `degraded` (`reason="stale_options_date (>5d)"`).
- **Low-Volume / Illiquid Options Guard:** Parse `opt_volume` via `_parse_human_number`. If `vol < 1_000` contracts, set `opt_illiquid = "true"`, flag `⚠️ thin options tape` next to P/C Vol, and mark `optioncharts_flow` `degraded`.
- **OI Ratio:** When both `total_oi` and `avg_oi_30d` are positive, compute `oi_vs_30d_ratio = total_oi / avg_oi_30d` (e.g., `0.93x`).
- **Zero IV-Rank Sanity Flag:** If `iv_rank == "0"` while `iv_30d >= 35%`, annotate `_(verify 52W low vs. feed reset)_` so a `0` IV Rank on high-vol names (`BE`, `RKT`) is not blindly treated as cheap vol without cross-check.

### 5.2 Optional Tauric Options Breakdown (`parse_tauric_options_positioning` & `fetch_tauric_options`)
- When `TAURIC_API_KEY` is configured, fetches `/v1/securities/{sym}/options/breakdown`, `?by=expiry&limit=10`, and `?by=strike&sort=open_interest&limit=30`.
- Extracts `session_date`, `nearest_expiry`, `nearest_vol_share_pct`, `max_pain`, `call_wall` (`[spot*0.98, spot*1.20]` fallback `>= spot*0.98`), `put_wall` (`[spot*0.80, spot*1.02]` fallback `<= spot*1.02`), `pc_oi_ratio`, and `total_vol` / `total_oi` (unsigned OI convention). Degrades cleanly on HTTP 404 `not_published` (`retryable=False`).

---

## 6. Mandatory Logic Audit Invariants & Test Traceability

| ID | Invariant | Enforcing Unit Test (`tests/test_monitor_stock_institutional.py`) |
| :--- | :--- | :--- |
| **INV-EX-1** | **Cross-Feed DMA Consistency:** When Finnhub `price=105.0` while Finviz `Price=100.0` and `SMA50=-20.0%`, `dma50 = 100.0 / 0.80 = 125.00` (NOT `105.0 / 0.80 = 131.25`), and `dist_dma50_pct = (105/125 - 1)*100 = -16.0%`. | `test_wave2_execution_dma_ohlcv_earnings_and_options_guards` |
| **INV-EX-2** | **OHLCV Close-to-Close Priority & Gap Share:** When `tauric_ohlcv` is supplied, `compute_execution_metrics` uses exact `rv_21d` (`rv_source="C2C 21D"`), `dma20/50/200`, and surfaces `gap_vol_ratio`. | `test_wave2_execution_dma_ohlcv_earnings_and_options_guards` |
| **INV-EX-3** | **Earnings `delta == -1` Boundary:** Both `format_earnings_label` and `format_tauric_calendar_label` render `reported yesterday — post-earnings reaction` when `delta == -1` (never `in -1d`) and `upcoming_binary=True` for `0 <= delta <= 14`. | `test_wave2_execution_dma_ohlcv_earnings_and_options_guards` |
| **INV-EX-4** | **Trigger-Cliff & Thin-Tape Guards:** `SMA50 = +1.2%` fires `cliff_support`; `SMA200 = -1.1%` fires `cliff_breach`; `Rel Volume = 0.21` fires `thin_tape=True`. | `test_wave2_execution_dma_ohlcv_earnings_and_options_guards` |
| **INV-EX-5** | **Options Liquidity & Staleness Guards:** `opt_volume = "343"` flags `opt_illiquid`, `opt_date` `> 5d` flags `opt_stale`, and `total_oi/avg_oi_30d` computes `oi_vs_30d_ratio`. | `test_wave2_execution_dma_ohlcv_earnings_and_options_guards` |
| **INV-EX-6** | **Tauric Options Breakdown Parser:** `parse_tauric_options_positioning` extracts Call Wall, Put Wall, Max Pain, and nearest-expiry share while rejecting malformed payloads with `ValueError`. | `test_wave2_execution_dma_ohlcv_earnings_and_options_guards` |
