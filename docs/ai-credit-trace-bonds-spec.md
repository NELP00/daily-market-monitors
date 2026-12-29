# AI Credit Stress Monitor — FINRA TRACE Cash Bond Hygiene & Basis Spec (`v3`)

> **Single Purpose:** Enforce all-tenor FINRA TRACE odd-lot Winsorization, strict date-aligned CDS-vs-bond `Excess Basis`, per-bond print staleness and maturity roll-down guards, and proper convertible-bond distortion framing in [`scripts/monitor_ai_credit.py`](../scripts/monitor_ai_credit.py).

## 1. Problem Statement
In `v2`, `monitor_ai_credit.py`:
1. Applied `compute_trace_quality` only to `5Y` bonds — leaving `10Y` and `2Y`/`3.5Y` bonds unguarded — and even on `5Y` bonds only printed a cosmetic `⚠️` while still feeding raw odd-lot prints directly into `Hyperscaler Avg`, `5s10s`, `Excess Basis`, and `classify_regime` (risking false `ACUTE STRESS` triggers from a single retail odd-lot print).
2. Allowed `_lookup_cds_for_date` to silently fall back to `ds["latest"]` across arbitrary multi-day/cross-week gaps, contaminating `Excess Basis` with unsynchronized timestamps.
3. Lacked per-bond `lastTradeDate` staleness (`> 5d`) and maturity roll-down (`< 1.5Y` remaining) guards.
4. Displayed raw `G-spread` (`~270 bp`) for `CRWV 1.75% Dec '31 Conv` in the Front-End table without clearly separating its embedded equity call option from straight credit spreads.

## 2. Normative Invariants

### `INV-AC-TRACE-1` — All-Tenor Odd-Lot Detection & Winsorized Composites
- Run `compute_trace_quality(daily, is_hy=...)` on **every** bond bucket (`bonds_5y`, `bonds_10y`, `bonds_front`, `bonds_convert`), storing:
  - `med_3d_bp`: 3-session median G-spread.
  - `odd_lot_flag`: `True` when `|latest - prev| >= thresh` or `|latest - med_3d_bp| >= thresh` (`20 bp` IG / `75 bp` HY).
  - `effective_spread_bp`: `med_3d_bp` when `odd_lot_flag` is `True` and `med_3d_bp is not None`, otherwise `latest["g_spread_bp"]`.
- Every derived aggregate — `Hyperscaler Avg` (`5Y` & `10Y`), `5s10s` slope, `2s5s`/`3.5s5s` front-end slope, `Excess Basis`, and `classify_regime` inputs — MUST use `effective_spread_bp` (Winsorized).
- Markdown tables still show the raw print alongside `(3D Med)` and `⚠️` so desk analysts retain full transparency.

### `INV-AC-TRACE-2` — Strict Date-Aligned CDS-vs-Bond Basis
- Replace silent cross-week fallback in `_lookup_cds_for_date` with `_lookup_cds_for_date_strict(series_map, ticker, target_date, max_lag_days=2) -> Tuple[Optional[float], str, Optional[int]]`:
  - Exact date match returns `(spread_bp, target_date, 0)`.
  - Otherwise searches nearest available CDS session within `abs(cds_date - target_date) <= max_lag_days` calendar days (returning `(spread_bp, cds_date, lag_days)`).
  - If the closest CDS date differs by `> max_lag_days` (e.g., holiday or multi-day feed outage), returns `(None, nearest_date, lag_days)` so `Excess Basis` renders `—` instead of a fabricated cross-week number.
  - Any `1 <= lag_days <= max_lag_days` alignment is explicitly surfaced in the table footnote.

### `INV-AC-TRACE-3` — Per-Bond Staleness (`> 5d`) & Roll-Down (`< 1.5Y`) Guards
- Compute for every benchmark bond relative to `ref_date = us_market_date(now_utc)`:
  - `print_age_days = max(0, (ref_date - latest_date).days)` and `stale_bond = (print_age_days > 5)`.
  - `rem_years = (maturity_date - latest_date).days / 365.25` and `short_tenor_flag = (rem_years < 1.5)`.
- Stale bonds (`> 5d`) carry a visible `[STALE Xd]` badge in the benchmark column and are excluded from the latest `Hyperscaler Avg` whenever `>= 3` non-stale hyperscalers print on the target window.
- Bonds rolling below `1.5Y` remaining maturity carry a `[ROLL <1.5Y]` badge prompting CUSIP rotation.

### `INV-AC-TRACE-4` — Convertible Option-Distortion Framing & TRACE/UST Provenance
- For `CRWV 1.75% Dec '31 Conv` (`21873SAE8`):
  - Render the G-Spread cell as `Option-adj*` (rather than comparing raw ~270 bp directly against straight `9.75%` 1,065 bp HoldCo debt), and report dollar-price distress (`< 85` busted credit-sensitive, `85–100` balanced/credit-capped, `> 100` equity-driven) plus price spread vs. `CRWV` straight 5Y bond (`conv_px - straight_px`) when available.
  - Footnote explicitly explains why a `1.75%` convertible's raw G-spread is distorted by embedded equity-call value and low coupon.
- `fetch_finra_bond_spreads(now_utc, feed_states=...)` records real status & error provenance for both `ust_curve` and `finra_trace`, degrading `finra_trace` with explicit counts when odd-lot spikes or stale benchmark bonds are detected.

## 3. Verification
- Unit test `test_wave2_trace_all_tenor_winsorize_basis_date_align_and_convert` in [`tests/test_monitor_ai_credit.py`](../tests/test_monitor_ai_credit.py) asserts:
  1. Single-day retail odd-lot spike on `ORCL 10Y` (or `5Y`) is Winsorized via `effective_spread_bp` so `5s10s` does NOT falsely invert and `classify_regime` does NOT falsely trigger `ACUTE STRESS`.
  2. `_lookup_cds_for_date_strict` matches exact dates (`lag=0`), allows `<= 2d` lag with metadata, and returns `None` when CDS vs. bond dates diverge by `> 2d` (suppressing phantom `Excess Basis`).
  3. Per-bond `stale_bond` (`> 5d`) and `short_tenor_flag` (`< 1.5Y`) badges appear in Markdown.
  4. `CRWV` convertible renders `Option-adj*` and busted-price distress framing instead of misleading raw G-spread comparison.
