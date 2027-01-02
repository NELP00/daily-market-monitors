# Documentation & Specification Index

Normative architecture docs and domain-level institutional specifications for **Daily Market Monitors**.

## Architecture (`docs/architecture/`)

| Document | Scope |
| :--- | :--- |
| [`clean-architecture-and-code-standards.md`](./architecture/clean-architecture-and-code-standards.md) | Concise 4-layer architecture (`v2.0`, L0–L3), provider-neutral `core_analysis/` (Option A), core design rules (`ADR-03`), AST purity & `INV-CA-1..10` |
| [`workflow-loops-and-architecture-spec.md`](./architecture/workflow-loops-and-architecture-spec.md) | Daily 5-wave polymorphic DAG (SSoT §2.1 ↔ `DAG_WAVES`) + Firestore sync, layered `scripts/common/` runtime adapters, 50-file typed shared/ops layer, 10 `GateSpec` CI gates (`INV-CA-9`/`10`), FMEA & traceability |
| [`tauric-api-usage-spec.md`](./architecture/tauric-api-usage-spec.md) | Optional Tauric API integration spec (`v1.0`): `55/62s` flock pacing, `1800s` canonical + terminal-404 caching, full `/v1/` endpoint catalog (OHLCV, options, enrichment, MOVE, OAS, VTS, NG), `ADR-03` & error taxonomy |
| [`open-source-companion-stack-proposal.md`](./architecture/open-source-companion-stack-proposal.md) | Non-normative RFC: shortlisted local companion stack (`edgartools`, `skfolio`, `QuantStats`, deferred `ib_async`/`QuantLib`/`qlib`), Firestore read-only isolation diagram & superseded/out-of-scope tools |

## Portfolio-Level PM & Trader Decision Governance

| Document | Scope |
| :--- | :--- |
| [`pm-decision-framework.md`](./specs/pm-decision-framework.md) | Normative cross-monitor decision spec: low-frequency long-biased thematic pod scope, 5-level waterfall, `min()` conflict precedence, book/theme/vol-normalized `% NAV` budgets, asymmetric hysteresis, trade lifecycle/stops, client-side IBKR reconciliation & `INV-PM-1..10` |

## Domain Specifications (`docs/specs/`)

### AI Credit Stress — [`scripts/monitors/monitor_ai_credit.py`](../scripts/monitors/monitor_ai_credit.py)
- [`architecture-provenance.md`](./specs/ai-credit/architecture-provenance.md) — `AiCreditConfig`, DST-aware US clock, `scripts/common/` + `ai_credit/render.py`, 47-col CSV (`transmission_stage`), 12-feed provenance & dual/compact SVG
- [`cross-monitor.md`](./specs/ai-credit/cross-monitor.md) — Firestore-synced cross-monitor flow, row-coherent `<=7d` FedWatch/GPU CSV ingestion (`gpu-market-index.csv` fallback), downstream consumers & 7 web regexes (9 fields)
- [`cds-hygiene.md`](./specs/ai-credit/cds-hygiene.md) — Deterministic `1D`/`1W`/`1M`/`60D Pctl [Nd]`, extended JSON-LD issuers, `>5d` staleness, live-rate ISDA `500c` upfront (`40%r`/`20%r`) & `ORCL − Ford` / `OBDC − ARCC`
- [`trace-bonds.md`](./specs/ai-credit/trace-bonds.md) — All-tenor FINRA TRACE odd-lot Winsorization, matched-intersection `<=2d` CDS–bond basis, 8 ecosystem bonds & `CRWV` Conv straight-bond floor
- [`equity-spv-filings.md`](./specs/ai-credit/equity-spv-filings.md) — 12-stock / 5-ETF Finviz tape (`52W DD` guard & `IGV`→BDC spillover), SEC XBRL 12M maturity wall, T+0 debt radar (`is_distress`), backfill-only Tauric OAS/`MOVE` & hardened RSS
- [`regime-scorecard.md`](./specs/ai-credit/regime-scorecard.md) — Fail-closed regime, 8-signal `-10..+5` scorecard, 3-tier transmission matrix, hysteresis, 5 `PM Directives` & `web/` contract
- [`data-audit-and-paid-roadmap.md`](./specs/ai-credit/data-audit-and-paid-roadmap.md) — 12-feed audit, mode-aware Coverage Boundary & paid-data ROI roadmap

### Systematic Positioning (`v4.3`) — [`scripts/monitors/monitor_positioning.py`](../scripts/monitors/monitor_positioning.py)
- [`architecture-provenance.md`](./specs/positioning/architecture-provenance.md) — System architecture, `uv` allowlist & modular renderers, 78-col CSV schema, 12-feed provenance & FMEA
- [`scorecard.md`](./specs/positioning/scorecard.md) — 9-signal `[-14, +11]` PM Gross/Net sizing scorecard, MECE 5-pillar breakdown, 7-item healing checklist & circuit breaker
- [`regime.md`](./specs/positioning/regime.md) — Headline regime classification, dynamic drivers & parity
- [`cta-shock.md`](./specs/positioning/cta-shock.md) — CTA trend, directional cliffs, TSMOM & 5-scenario shock matrix
- [`vol-control.md`](./specs/positioning/vol-control.md) — Exact 21D C2C roll-off Vol-Control & Risk-Parity
- [`vol-options.md`](./specs/positioning/vol-options.md) — 19-series CBOE vol curve, live-VIX guard, roll-off Post-Crush VRP, 42D Spot-Up/Vol-Up, `25Δ` skew, `OVX` alert, 4-tier banner precedence & options walls
- [`market-internals.md`](./specs/positioning/market-internals.md) — Hardened `RSP−SPY` & Cyclicals−Defensives rotational breadth, 1Y-pct Kaufman ER, `RSP/QQQ` RSI/200D, `SMH`/`IGV` factor-shock containment & chunked Finviz batching
- [`cot-calendar.md`](./specs/positioning/cot-calendar.md) — CFTC COT caveats, `VIXpiration`/US-market calendar & cross-CSV staleness
- [`data-audit-and-paid-roadmap.md`](./specs/positioning/data-audit-and-paid-roadmap.md) — Source grades, Coverage Boundaries & free-vs-paid roadmap

### Stocks Watchlist — [`scripts/monitors/monitor_stock.py`](../scripts/monitors/monitor_stock.py)
- [`architecture-provenance.md`](./specs/stock/architecture-provenance.md) — `StockConfig`, `uv` allowlist & `stock/` subpackages, 40-col `stocks-history.csv`, 18-feed provenance, 9 web regexes & Firestore DAG sync
- [`cross-monitor.md`](./specs/stock/cross-monitor.md) — Row-coherent `<=7d` macro CSV linking, WoW deltas, Henry Hub NG/`UNG`, and `TICKER_PROFILES` (`NBIS`/`BE`/`EROC`/`RKT`/`NVDA`/`AVGO`)
- [`sec-filings.md`](./specs/stock/sec-filings.md) — Non-derivative Form 4 / Up-C / `10b5-1`, `SCHEDULE_13D_X01`, iXBRL `8-K` (incl. `Item 2.04`), 14d/90d insider signals & tiered dilution
- [`execution-vol-options.md`](./specs/stock/execution-vol-options.md) — C2C RV (`Tauric`/`YahooChart`), DMA cliffs, 60D OLS beta/pair hedge, earnings countdown + var-stripped move, options Greeks & Trade Expression
- [`fundamentals-peers.md`](./specs/stock/fundamentals-peers.md) — Up-C/financials guards, audited SEC XBRL, Finviz batch peers (`ai_semis` incl.), strict `EV/Sales`, `1M/3M` revisions & 63D EPS/PE quadrant
- [`news-catalyst.md`](./specs/stock/news-catalyst.md) — Entity anti-collision, semantic Jaccard `0.55` dedup, non-Latin suppression, mega-cap prioritization & Tauric brief TTLs
- [`scorecard.md`](./specs/stock/scorecard.md) — 8-signal `-12..+7` `PM Sizing Directive`, hard caps/vetoes & fail-closed `DATA UNAVAILABLE`
- [`data-audit-and-paid-roadmap.md`](./specs/stock/data-audit-and-paid-roadmap.md) — 18-feed audit, mode-/sector-aware Coverage Boundary (`ai_semis` incl.) & paid-data ROI roadmap

### FedWatch & US Rates (`v2.1`) — [`scripts/monitors/monitor_fedwatch.py`](../scripts/monitors/monitor_fedwatch.py)
- [`architecture-and-methodology.md`](./specs/fedwatch/architecture-and-methodology.md) — Kalshi FOMC + macro odds (`KXRECSSNBER`, `KXCPIYOY`, `KXCPI`, `KXPAYROLLS`, `KXU3`) + Polymarket reconciliation, Treasury nominal+real curve, NY Fed plumbing, 7 rates regimes + fail-closed DATA UNAVAILABLE, 25-col CSV, SVG & 4 web regexes (6 fields)

### Cybersecurity Theme (`v2.0`) — [`scripts/monitors/monitor_cybersecurity.py`](../scripts/monitors/monitor_cybersecurity.py)
- [`architecture-and-methodology.md`](./specs/cybersecurity/architecture-and-methodology.md) — 14-stock universe, CISA KEV batch-adj velocity, ransomware/SEC `8-K`, 5 regimes, 9-signal scorecard (`max=14`), 3 CSVs, SVG & 7 web regexes

### Cloud GPU Rental Pricing — [`scripts/monitors/monitor_gpu_rent.py`](../scripts/monitors/monitor_gpu_rent.py)
- [`architecture-and-methodology.md`](./specs/gpu-rent/architecture-and-methodology.md) — 5 curated sources (Ornn OCPI/OTPI, Gloom Index & Settle, Nebius, CoreWeave), Jinja2 `gpu_rent_report.md.j2`, 19-col + 6-col CSVs, dual-panel OCPI (`920×640`) & OTPI (`920×560`) SVGs, 3 web regexes & `/api/ornn-{ocpi,otpi}-trend` proxies

## Peer-Review Readiness Matrix

*Unified 5-wave DAG order and schedule (`22:20 UTC` / `06:20 HKT`) are defined solely in [`workflow-loops-and-architecture-spec.md`](./architecture/workflow-loops-and-architecture-spec.md) §2.1 (parity-checked against `DAG_WAVES` in [`run_daily_dag.py`](../scripts/ops/run_daily_dag.py)).*

| Monitor | Spec Version | CSV Schema(s) | SVG | Web Contract | Primary Tests |
| :--- | :---: | :--- | :---: | :---: | :--- |
| **`gpu-rent`** | `v2.3` | 19-col + 6-col index | `920×640` / `880×390` + OTPI `920×560` | 3 regexes | [`test_monitor_gpu_rent.py`](../tests/python/monitors/test_monitor_gpu_rent.py) |
| **`fedwatch`** | `v2.2` | 25-col | `840×440` | 4 regexes (6 fields) | [`test_monitor_fedwatch.py`](../tests/python/monitors/test_monitor_fedwatch.py) |
| **`ai-credit`** | `v4.1` | 47-col | dual/compact | 7 regexes (9 fields) | [`test_monitor_ai_credit.py`](../tests/python/monitors/test_monitor_ai_credit.py) |
| **`positioning`** | `v4.3` | 78-col | `820×460` / `300` | 7 regexes | [`test_monitor_positioning.py`](../tests/python/monitors/test_monitor_positioning.py) |
| **`cybersecurity`** | `v2.0` | 33-col + 10-col + 4-col | `840×440` | 7 regexes | [`test_monitor_cybersecurity.py`](../tests/python/monitors/test_monitor_cybersecurity.py) |
| **`stocks`** | `v4.4` | 40-col | — | 9 regexes (11 fields) | [`test_monitor_stock_institutional.py`](../tests/python/monitors/test_monitor_stock_institutional.py) |

*Enforced continuously by `python3 scripts/ops/verify_gates.py` (`architecture-and-docs` gate: AST Layer 0 + Layer 1 purity, doc link integrity, monitor→spec coverage, `docs/README.md` indexing, `DAG_WAVES` ↔ §2.1 parity, and stale stdlib-only claim checks).*
