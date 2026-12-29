# AI Credit Stress Monitor — Safe Regime Classification, Scorecard & Web Contract Spec (`v3`)

> **Single Purpose:** Define fail-closed `classify_regime` semantics (preventing false `NORMALIZING` on feed outage), the deterministic 8-signal **AI Credit Stress Scorecard** (`-10..+5`), 5 canonical **PM Sizing Directives**, prioritized **Desk Alerts**, and backward-compatible [`web/server.js`](../web/server.js) / [`web/app.js`](../web/app.js) dashboard summary extraction for [`scripts/monitor_ai_credit.py`](../scripts/monitor_ai_credit.py).

## 1. Problem Statement
In `v2`, `classify_regime(None, None)` coerced missing CDS feeds to `0.0` and silently classified a total Gloom outage as **`NORMALIZING`** — the single worst possible false-calm failure mode on a credit stress monitor. Additionally, `classify_regime` broke widening-vs-tightening conflicts by order of `if` statements rather than net stress magnitude, and the monitor lacked an institutional multi-signal scorecard mapping credit/bond/SPV/macro/SEC telemetry into a single PM sizing directive and dashboard badge.

## 2. Normative Invariants

### `INV-AC-REGIME-1` — Fail-Closed `classify_regime` & Magnitude Tie-Breaking
- When **both** `orcl_bp is None` and `crwv_bp is None` (and no overriding `hyp_5y_bp >= 85.0` or `orcl_5s10s <= 0.0` cash-bond stress is present), `classify_regime` MUST return `("DATA UNAVAILABLE", ...)` — NEVER `NORMALIZING`.
- When `orcl_5s10s` is supplied, callers MUST pass the Winsorized `5s10s` slope (`docs/ai-credit-trace-bonds-spec.md`) so single-day TRACE odd-lots cannot trigger false `ACUTE STRESS`.
- Within the `ELEVATED` band (`ORCL >= 300` or `CRWV >= 1,000`):
  - If one core issuer widens beyond its trigger (`ORCL > +5 bp` or `CRWV > +25 bp`) while the other tightens beyond its trigger (`ORCL <= -5 bp` or `CRWV <= -20 bp`), compare normalized stress velocity (`orcl_1w / 10.0 + crwv_1w / 50.0`): widening wins if `>= 0.0`, otherwise tightening wins.

### `INV-AC-SCORE-1` — Deterministic Bounded 8-Signal AI Credit Stress Scorecard (`-10..+5`)
- Implement pure, zero-I/O `evaluate_credit_scorecard(...) -> Dict[str, Any]` producing:
  - `score`: integer strictly clamped to `[-10, +5]` (negative = tighter financial conditions / higher AI credit stress; positive = constructive / normalizing AI funding).
  - `active_signals` / `max_signals` (`8`), `components` (list of `(name, delta, detail)` rows), `alerts` (prioritized list of high-signal desk alerts), and `directive` (one of 5 canonical **PM Sizing Directives**):
    1. `<= -6` (or `regime in ("HYPERSCALER CONTAGION", "ACUTE STRESS")`): **`DEFENSIVE / CUT LEVERAGED AI BETA`**
    2. `-5..-3`: **`CAUTIOUS / NO NEW NEOCLOUD ADDS`**
    3. `-2..0`: **`SELECTIVE / HEDGE SPV & DURATION`**
    4. `+1..+2`: **`CONSTRUCTIVE / QUALITY AI INFRA ONLY`**
    5. `>= +3`: **`RISK-ON / FUNDING NORMALIZING`**
    - Override: when `regime == "DATA UNAVAILABLE"` (or `active_signals < 2`), `directive = "HOLD / VERIFY CREDIT FEEDS"`.
- The 8 transparent signals (bounded individually so no single feed dominates):
  1. **Core 5Y CDS Regime & Momentum (`-3..+2`):** `ORCL >= 400` or `CRWV >= 1300` (`-3`); `ELEVATED (WIDENING)` (`-2`); `ELEVATED` (`-1`); `ELEVATED (TIGHTENING)` (`0`); `NORMALIZING` (`+2`).
  2. **Hyperscaler IG Contagion (`-2..+1`):** `hyp_5y_bp >= 85` (`-2`); `>= 70` (`-1`); `< 60` (`+1`); else `0`.
  3. **Idiosyncratic AI Premium (`-1..+1`):** `ORCL − Ford >= 175 bp` or `ORCL − BBB OAS >= 200 bp` (`-1`); `ORCL − Ford <= 80 bp` (`+1`); else `0`.
  4. **Credit Curve & Refi Wall (`-2..+1`):** `orcl_5s10s <= 0` or front-end slope `< 0` (`-2`); `crwv_conv_px < 85` (`-1`); `orcl_5s10s >= 25` and front-end `>= 40` (`+1`).
  5. **CDS-vs-Bond Excess Basis (`-1..0`):** `crwv_excess_basis_bp >= 100` or `orcl_excess_basis_bp >= 50` (`-1` — hedgers paying steep CDS premium over cash bonds); else `0`.
  6. **Private-Credit SPV & Equity Divergence (`-2..0`):** `OWL YTD <= -20%` or `BIZD` stressed (`-1`); `CRWV` equity squeeze divergence (`eq_1m >= 15%` & `bond_px < 85`) (`-1`).
  7. **Upstream Macro Rates & GPU Collateral (`-2..+1`):** Fresh (`<= 7d`) `real_rate_squeeze` (`-1`); fresh `collateral_impairment` (`-1`); both fresh and benign (`+1`). Stale (`> 7d`) upstream rows contribute strictly `0`.
  8. **SEC Debt / Issuance / Distress Radar (`-1..0`):** Active (`<= 30d`) `8-K` Item `2.04` / `2.03` or `424B2`/`424B5` debt-supply overhang on `ORCL` or `CRWV` (`-1`); else `0`.
- Render `### AI Credit Stress Scorecard & PM Desk Directive` directly beneath the Stress Regime callout (with a single parseable headline line: `**Credit Scorecard: \`{score:+d}\` (\`{active}/8\` signals) · PM Directive: \`{directive}\`**`) and persist `stress_regime`, `credit_stress_score`, and `desk_directive` into `data/ai-credit-history.csv`.

### `INV-AC-WEB-1` — Backward-Compatible Dashboard Summary Contract
- [`web/server.js`](../web/server.js) (`extractSummaryMetrics`, `ai-credit` branch):
  - Preserve existing required keys verbatim: `regime`, `orclCds`, `orclWow`, `crwvCds`, `crwvWow` (`tests/check_summary_contract.js` `REQUIRED['ai-credit'] = ['regime', 'orclCds', 'crwvCds']` MUST pass against both existing `v2` and new `v3` reports).
  - Add optional `v3` keys:
    - `creditScore` (from `**Credit Scorecard: \`([+-]?\d+)\``)
    - `deskDirective` (from `PM Directive: \`([^`]+)\``)
    - `orclFordPrem` (from `` `ORCL − Ford` **([+-]?[\d.,]+\s*bp)** ``)
    - `crwvBondPx` (from CoreWeave 5Y bond table row price)
- [`web/app.js`](../web/app.js) (`renderOverviewCards`, `ai-credit` branch):
  - Treat `DATA UNAVAILABLE` with neutral/warning styling, keep `pill-neg` on `ACUTE STRESS` / `HYPERSCALER CONTAGION` / `ELEVATED (WIDENING)`, and display `Score {creditScore}` + `ORCL {orclCds}` + `CRWV {crwvCds}` (and `vs F {orclFordPrem}` when space permits) cleanly in the overview card footer.

## 3. Verification
- Unit test `test_wave3_regime_safety_scorecard_directives_and_web_contract` in [`tests/test_monitor_ai_credit.py`](../tests/test_monitor_ai_credit.py) asserts:
  1. `classify_regime(None, None)` returns `"DATA UNAVAILABLE"` (never `"NORMALIZING"`), and conflicting 1W CDS moves resolve by net normalized velocity.
  2. `evaluate_credit_scorecard` stays bounded in `[-10, +5]`, maps cleanly across all 5 PM Sizing Directives + `HOLD / VERIFY CREDIT FEEDS`, ignores stale (`> 7d`) upstream rows, and emits prioritized Desk Alerts.
  3. Node `check_summary_contract.js` passes on committed reports AND `web/server.js` `extractSummaryMetrics` parses all required + new optional `v3` keys (`regime`, `orclCds`, `orclWow`, `crwvCds`, `crwvWow`, `creditScore`, `deskDirective`, `orclFordPrem`, `crwvBondPx`) from generated `v3` Markdown.
