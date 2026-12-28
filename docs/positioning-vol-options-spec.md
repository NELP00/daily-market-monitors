# Dispersion Pinch, Percentiles & CBOE Options Split Specification

**Status:** Normative logic specification for [`compute_percentile`](../scripts/monitor_positioning.py), [`analyze_dispersion_correlation`](../scripts/monitor_positioning.py), [`parse_cboe_daily_options_payload`](../scripts/monitor_positioning.py), and [`summarize_cboe_options`](../scripts/monitor_positioning.py)  
**Verified By:** [`tests/test_monitor_positioning.py`](../tests/test_monitor_positioning.py)

---

## 1. Single Purpose

This spec governs **volatility dispersion/correlation pinch detection, empirical percentile calculation, and official CBOE daily options Put/Call & Open-Interest sentiment decomposition**.

It is intentionally separate from:
- **PM Book Directive Scorecard** (`docs/positioning-scorecard-spec.md`), which consumes `cor1m`, `vxn_spread`, `pinch` (Signal 2), and `equity_pc`/`spx_pc` (Signal 4).
- **Headline Regime Classification** (`docs/positioning-regime-spec.md`), which consumes `pinch` (`FRAGILE / TRIGGER CLIFF`).

---

## 2. Empirical Percentile (`compute_percentile(value, series)`)

- If `series` is empty → return `None` (**never** fabricate `50.0`).
- Otherwise:
  $$\text{pct} = \text{round}\!\left(\frac{|\{x \in \text{series} : x \le \text{value}\}|}{|\text{series}|} \times 100.0,\ 1\right)$$
- Strictly bounded in `[0.0, 100.0]`.

---

## 3. Date-Aligned Dispersion & Cross-Index Vol (`analyze_dispersion_correlation`)

### 3.1 Session Date Alignment Rule

Cross-series spreads (`DSPX − VIX`, `COR3M − COR1M`, `VXN − VIX`, `RVX − VIX`) **MUST** subtract values from the **latest common trading date** present in both series. Never subtract `series_a[-1]` from `series_b[-1]` when their session dates disagree.

- If two series share no common date (or either is empty), that spread is `None`.
- Expose `stale_mismatch: bool` (`True` when the latest date of `COR1M` or `DSPX` differs from the latest date of `VIX`) and `aligned_dates: dict[str, str]` for audit traceability.

### 3.2 Pinch & Correlation Spike Logic

- **Correlation Pinch (`pinch: bool`):**
  - When `disp_spread is not None` (date-aligned `DSPX − VIX` available):
    ```text
    pinch = cor1m is not None
        AND (cor1m <= 14.0 OR (cor1m_pct is not None AND cor1m_pct <= 15.0))
        AND disp_spread >= 15.0
    ```
  - When `disp_spread is None` (`DSPX` unavailable or date-misaligned):
    ```text
    pinch = cor1m is not None AND cor1m <= 10.0
    ```
    *(Prevents false pinch alerts on moderate `COR1M` when `DSPX` fails, while still catching extreme single-digit correlation pinches.)*
- **Correlation Stress (`corr_spike: bool`):**
  `cor1m is not None and cor1m >= 32.0`.
- **Read Precedence:** `pinch` > `corr_spike` > `"Normal index correlation / dispersion regime"`.

---

## 4. CBOE Daily Options Parsing & Sentiment Split

### 4.1 Payload Parsing (`parse_cboe_daily_options_payload`)

- Extracts case-insensitive ratio keys from `payload["ratios"]` (`TOTAL`, `EQUITY`, `INDEX`, `EXCHANGE TRADED PRODUCTS`, `SPX + SPXW + SPXO`, `CBOE VOLATILITY INDEX (VIX)`).
- Extracts `VOLUME` and `OPEN INTEREST` books for `SUM OF ALL PRODUCTS`, `EQUITY OPTIONS`, `SPX + SPXW + SPXO`, and `CBOE VOLATILITY INDEX (VIX)`:
  - `oi_pc = round(oi_put / oi_call, 2)` iff `oi_call > 0`, else `None`.
  - `oi_cp = round(oi_call / oi_put, 2)` iff `oi_put > 0`, else `None`.

### 4.2 5-Session Summary & Read Precedence (`summarize_cboe_options`)

- Empty `daily_snapshots` returns `{}`.
- Sorts snapshots chronologically by `date`; `latest = ordered[-1]`.
- 5-session averages (`_avg5`) average all non-`None` values across `ordered[-5:]`; return `None` if no valid values exist.
- All comparisons use explicit `is not None` (never `spx_spot or 0`).

| Priority | Exact Condition | Institutional Read |
| :---: | :--- | :--- |
| **1** | `eq_spot is not None and eq_spot <= 0.48` **AND** `spx_spot is not None and spx_spot >= 0.78` | `**Retail single-stock call froth vs. institutional SPX/VIX hedging**` *(aligned with Scorecard Signal 4 `-1`)* |
| **2** | `eq_spot is not None and eq_spot >= 0.80` | `**Broad retail put capitulation / fear (contrarian support)**` *(aligned with Scorecard Signal 4 `+2`)* |
| **3** | `spx_spot is not None and spx_spot >= 1.10` | `**Heavy institutional index put buying active**` |
| **4** | Otherwise | `Balanced options put/call flow` |

---

## 5. Mandatory Logic Audit Invariants (Enforced by Unit Tests)

1. **No Fabricated Empty Percentile:** `compute_percentile(15.0, []) is None`.
2. **Date-Aligned Spread Integrity:** When `VIX` has a newer date (`T`) than `DSPX` (`T-1`), `disp_spread` uses the aligned `T-1` pair (not `DSPX(T-1) - VIX(T)`) and sets `stale_mismatch = True`; when series share no common date, `disp_spread is None`.
3. **No False Pinch Without `DSPX`:** With `DSPX` missing (`[]`), `COR1M = 13.0%` yields `pinch == False`, whereas extreme single-digit `COR1M = 9.5%` yields `pinch == True`.
4. **Zero-OI Safety:** `oi_call == 0` or `oi_put == 0` yields `oi_pc = None` / `oi_cp = None` without raising `ZeroDivisionError`.
5. **Options Read Parity:** Exact boundary tests for all 4 `summarize_cboe_options` read states, plus empty list returning `{}` and chronological sorting regardless of input order.
