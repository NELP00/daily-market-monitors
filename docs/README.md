# Documentation & Specification Index

Normative architecture docs and domain-level institutional specifications for **Daily Market Monitors**.

## Architecture (`docs/architecture/`)

| Document | Scope |
| :--- | :--- |
| [`clean-architecture-and-code-standards.md`](./architecture/clean-architecture-and-code-standards.md) | Concise 4-layer architecture (`v2.0`, L0–L3), provider-neutral `core_analysis/` (Option A), core design rules (`ADR-03`), AST purity & `INV-CA-1..10` |
| [`workflow-loops-and-architecture-spec.md`](./architecture/workflow-loops-and-architecture-spec.md) | Daily 5-wave polymorphic DAG + Firestore sync, layered `scripts/common/` runtime adapters, 50-file typed shared/ops layer, 10 `GateSpec` CI gates (`INV-CA-9`/`10`), FMEA & traceability |
| [`tauric-api-usage-spec.md`](./architecture/tauric-api-usage-spec.md) | Optional Tauric API integration spec (`v1.0`): `55/62s` flock pacing, `1800s` canonical + terminal-404 caching, full `/v1/` endpoint catalog (OHLCV, options, enrichment, MOVE, OAS, VTS, NG), `ADR-03` & error taxonomy |
| [`open-source-companion-stack-proposal.md`](./architecture/open-source-companion-stack-proposal.md) | Peer-review RFC *(non-normative)*: Tier 1–3 open-source companion tools (`edgartools`, `ib_async`, `skfolio`, `OpenBB V5`, `QuantStats`, `TradingAgents`, `FinRobot`, `qlib`, `LEAN`), rejected HFT/crypto repos, isolation diagram & sign-off checklist |

## Portfolio-Level PM & Trader Decision Governance

| Document | Scope |
| :--- | :--- |
| [`pm-decision-framework.md`](./specs/pm-decision-framework.md) | Normative cross-monitor decision spec (`v1.3`): low-frequency long-biased thematic pod scope, 5-level waterfall, `min()` conflict precedence, book/theme/vol-normalized `% NAV` budgets, asymmetric hysteresis, trade lifecycle/stops, client-side IBKR reconciliation, live worked trace & `INV-PM-1..10` |

## Domain Specifications (`docs/specs/`)

### AI Credit Stress (`v4.1`) — [`scripts/monitors/monitor_ai_credit.py`](../scripts/monitors/monitor_ai_credit.py)
- [`architecture-provenance.md`](./specs/ai-credit/architecture-provenance.md) — `AiCreditConfig`, DST-aware US clock, shared `scripts/common/` delegation, 46-col CSV, 12-feed provenance & dual/compact SVG
- [`cross-monitor.md`](./specs/ai-credit/cross-monitor.md) — Row-coherent `<=7d` FedWatch rates & GPU collateral CSV ingestion (`gpu-market-index.csv` fallback)
- [`cds-hygiene.md`](./specs/ai-credit/cds-hygiene.md) — Deterministic `1D`/`1W`/`1M`/`60D Pctl [Nd]`, extended JSON-LD issuers, `>5d` staleness, live-rate ISDA `500c` upfront (`40%r`/`20%r`) & `ORCL − Ford` / `OBDC − ARCC`
- [`trace-bonds.md`](./specs/ai-credit/trace-bonds.md) — All-tenor FINRA TRACE odd-lot Winsorization, matched-intersection `<=2d` CDS–bond basis, 8 ecosystem bonds & `CRWV` Conv straight-bond floor
- [`equity-spv-filings.md`](./specs/ai-credit/equity-spv-filings.md) — 12-stock Finviz tape (`52W DD` guard), SEC EDGAR XBRL 12M maturity wall, T+0 debt radar (`is_distress`), Tauric OAS history/`MOVE` & hardened RSS
- [`regime-scorecard.md`](./specs/ai-credit/regime-scorecard.md) — Fail-closed regime, recalibrated 8-signal `-10..+5` scorecard, transmission matrix, 5 `PM Directives` & `web/` contract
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

### Stocks Watchlist (`v4.1`) — [`scripts/monitors/monitor_stock.py`](../scripts/monitors/monitor_stock.py)
- [`architecture-provenance.md`](./specs/stock/architecture-provenance.md) — `StockConfig`, `uv` allowlist & modular renderers, 35-col `stocks-history.csv`, 18-feed provenance & `06:20 HKT` DAG Wave 5 schedule
- [`cross-monitor.md`](./specs/stock/cross-monitor.md) — Row-coherent `<=7d` macro CSV linking & v4 positioning fields
- [`sec-filings.md`](./specs/stock/sec-filings.md) — Non-derivative Form 4 / `10b5-1` / `SCHEDULE_13D_X01` / iXBRL `8-K` & tiered dilution
- [`execution-vol-options.md`](./specs/stock/execution-vol-options.md) — OHLCV C2C RV, DMA cliffs, earnings countdown & options liquidity/OI walls
- [`fundamentals-peers.md`](./specs/stock/fundamentals-peers.md) — Up-C/financials guards, Finviz batch peers, ETF benchmark alpha & consensus divergence
- [`news-catalyst.md`](./specs/stock/news-catalyst.md) — Entity anti-collision, suffix dedup, peer read-throughs & Tauric staleness
- [`scorecard.md`](./specs/stock/scorecard.md) — 8-signal `PM Sizing Directive` & hard vetoes
- [`data-audit-and-paid-roadmap.md`](./specs/stock/data-audit-and-paid-roadmap.md) — 18-feed audit, mode-/sector-aware Coverage Boundary & paid-data ROI roadmap

### FedWatch & US Rates (`v2.1`) — [`scripts/monitors/monitor_fedwatch.py`](../scripts/monitors/monitor_fedwatch.py)
- [`architecture-and-methodology.md`](./specs/fedwatch/architecture-and-methodology.md) — Kalshi FOMC + macro odds (`KXRECSSNBER`, `KXCPIYOY`, `KXCPI`, `KXPAYROLLS`, `KXU3`) + Polymarket reconciliation, Treasury nominal+real curve, NY Fed plumbing, 7 rates regimes + fail-closed DATA UNAVAILABLE, 25-col CSV, SVG & 4 web regexes (6 fields)

### Cybersecurity Theme (`v2.0`) — [`scripts/monitors/monitor_cybersecurity.py`](../scripts/monitors/monitor_cybersecurity.py)
- [`architecture-and-methodology.md`](./specs/cybersecurity/architecture-and-methodology.md) — 14-stock universe, CISA KEV batch-adj velocity, ransomware/SEC `8-K`, 5 regimes, 9-signal scorecard (`max=14`), 3 CSVs, SVG & 7 web regexes

### Cloud GPU Rental Pricing (`v2.3`) — [`scripts/monitors/monitor_gpu_rent.py`](../scripts/monitors/monitor_gpu_rent.py)
- [`architecture-and-methodology.md`](./specs/gpu-rent/architecture-and-methodology.md) — 5 curated sources (Ornn OCPI/OTPI, Gloom Index & Settle, Nebius, CoreWeave), Jinja2 `gpu_rent_report.md.j2`, 19-col + 6-col CSVs, dual-panel `920×640` SVG, 3 web regexes & downstream consumers

## Peer-Review Readiness Matrix

| Monitor | Spec Version | DAG Schedule (UTC / HKT) | CSV Schema(s) | SVG | Web Contract | Primary Tests |
| :--- | :---: | :--- | :--- | :---: | :---: | :--- |
| **`gpu-rent`** | `v2.3` | `22:20` / `06:20` (Wave 1) | 19-col + 6-col index | `920×640` / `880×390` | 3 regexes | [`test_monitor_gpu_rent.py`](../tests/python/monitors/test_monitor_gpu_rent.py) |
| **`fedwatch`** | `v2.1` | `22:20` / `06:20` (Wave 1) | 21-col | `840×440` | 6 regexes | [`test_monitor_fedwatch.py`](../tests/python/monitors/test_monitor_fedwatch.py) |
| **`ai-credit`** | `v4.1` | `22:20` / `06:20` (Wave 2) | 46-col | dual/compact | summary contract | [`test_monitor_ai_credit.py`](../tests/python/monitors/test_monitor_ai_credit.py) |
| **`positioning`** | `v4.3` | `22:20` / `06:20` (Wave 3) | 78-col | `820×460` / `300` | 7 regexes | [`test_monitor_positioning.py`](../tests/python/monitors/test_monitor_positioning.py) |
| **`cybersecurity`** | `v2.0` | `22:20` / `06:20` (Wave 4) | 33-col + 10-col + 4-col | `840×440` | 7 regexes | [`test_monitor_cybersecurity.py`](../tests/python/monitors/test_monitor_cybersecurity.py) |
| **`stocks`** | `v4.1` | `22:20` / `06:20` (Wave 5) | 35-col | — | summary contract | [`test_monitor_stock_institutional.py`](../tests/python/monitors/test_monitor_stock_institutional.py) |

*Enforced continuously by `python3 scripts/ops/verify_gates.py` (`architecture-and-docs` gate: AST Layer 0 + Layer 1 purity, doc link integrity, monitor→spec coverage, `docs/README.md` indexing, and stale stdlib-only claim checks).*
