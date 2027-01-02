# Documentation & Specification Index

Normative architecture docs and domain-level institutional specifications for **Daily Market Monitors**.

> **Single Sources of Truth (link, don't duplicate):** Daily 5-wave DAG order & schedule → [`workflow-loops-and-architecture-spec.md`](./architecture/workflow-loops-and-architecture-spec.md) §2.1 (`DAG_WAVES`) · `scripts/common/` module inventory & CI gates → [`workflow-loops-and-architecture-spec.md`](./architecture/workflow-loops-and-architecture-spec.md) §3.1/§4.2 · Runtime allowlist → [`pyproject.toml`](../pyproject.toml) · Tauric transport/pacing/cache → [`tauric-api-usage-spec.md`](./architecture/tauric-api-usage-spec.md) §1 · Model Tiers (`A/B/C`), cross-monitor cutoffs, TTLs & label caps → [`pm-decision-framework.md`](./specs/pm-decision-framework.md) · Web summary regexes → `extractSummaryMetrics` in [`web/server.js`](../web/server.js) · Active watchlist → [`data/watchlist.json`](../data/watchlist.json). *(Git history is the spec version SSoT.)*

## Architecture (`docs/architecture/`)

| Document | Scope |
| :--- | :--- |
| [`clean-architecture-and-code-standards.md`](./architecture/clean-architecture-and-code-standards.md) | 4-layer architecture (L0–L3), provider-neutral `core_analysis/` (Option A), core design rules (`ADR-03`), AST purity & `INV-CA-1..10` |
| [`workflow-loops-and-architecture-spec.md`](./architecture/workflow-loops-and-architecture-spec.md) | Daily 5-wave polymorphic DAG (SSoT §2.1 ↔ `DAG_WAVES`) + Firestore sync, canonical `scripts/common/` inventory (SSoT §3.1), 10 `GateSpec` CI gates, FMEA & traceability |
| [`tauric-api-usage-spec.md`](./architecture/tauric-api-usage-spec.md) | Optional Tauric API SSoT: flock pacing, canonical + terminal-404 caching, byte bounds, full `/v1/` endpoint catalog, `ADR-03` & error taxonomy |
| [`open-source-companion-stack-proposal.md`](./architecture/open-source-companion-stack-proposal.md) | Non-normative RFC: shortlisted local companion stack (`edgartools`, `skfolio`, `QuantStats`, deferred `ib_async`/`QuantLib`/`qlib`), Firestore read-only isolation diagram & superseded/out-of-scope tools |

## Portfolio-Level PM & Trader Decision Governance

| Document | Scope |
| :--- | :--- |
| [`pm-decision-framework.md`](./specs/pm-decision-framework.md) | Normative cross-monitor decision SSoT: pod mandate, Model Tier `A/B/C` taxonomy, cross-monitor threshold & TTL reference, 5-level waterfall, `min()` conflict precedence, book/theme/vol-normalized `% NAV` budgets, asymmetric hysteresis, trade lifecycle/stops, client-side IBKR reconciliation & `INV-PM-1..10` |

## Domain Specifications (`docs/specs/`)

### AI Credit Stress — [`scripts/monitors/monitor_ai_credit.py`](../scripts/monitors/monitor_ai_credit.py)
- [`architecture-provenance.md`](./specs/ai-credit/architecture-provenance.md) — `AiCreditConfig`, DST-aware US clock, `scripts/common/` + `ai_credit/render.py`, `ai-credit-history.csv` schema, 12-feed provenance & dual/compact SVG
- [`cross-monitor.md`](./specs/ai-credit/cross-monitor.md) — Firestore-synced cross-monitor flow, row-coherent FedWatch/GPU CSV ingestion (`gpu-market-index.csv` fallback), downstream consumers & producer web summary tokens
- [`cds-hygiene.md`](./specs/ai-credit/cds-hygiene.md) — Deterministic `1D`/`1W`/`1M`/`60D Pctl [Nd]`, extended JSON-LD issuers, `>5d` staleness, live-rate ISDA `500c` upfront (`40%r`/`20%r`) & `ORCL − Ford` / `OBDC − ARCC`
- [`trace-bonds.md`](./specs/ai-credit/trace-bonds.md) — All-tenor FINRA TRACE odd-lot Winsorization, matched-intersection `<=2d` CDS–bond basis, 8 ecosystem bonds & `CRWV` Conv straight-bond floor
- [`equity-spv-filings.md`](./specs/ai-credit/equity-spv-filings.md) — 12-stock / 5-ETF Finviz tape (`52W DD` guard & `IGV`→BDC spillover), SEC XBRL 12M maturity wall, T+0 debt radar (`is_distress`), backfill-only Tauric OAS/`MOVE` & hardened RSS
- [`regime-scorecard.md`](./specs/ai-credit/regime-scorecard.md) — Fail-closed regime, 8-signal `-10..+5` scorecard, 3-tier transmission matrix, hysteresis, 5 `PM Directives` & `web/` contract
- [`data-audit-and-paid-roadmap.md`](./specs/ai-credit/data-audit-and-paid-roadmap.md) — 12-feed audit, mode-aware Coverage Boundary & paid-data ROI roadmap

### Systematic Positioning — [`scripts/monitors/monitor_positioning.py`](../scripts/monitors/monitor_positioning.py)
- [`architecture-provenance.md`](./specs/positioning/architecture-provenance.md) — System architecture, modular renderers, `positioning-history.csv` schema, 12-feed provenance, producer web tokens & FMEA
- [`scorecard.md`](./specs/positioning/scorecard.md) — 9-signal `[-14, +11]` PM Gross/Net sizing scorecard, MECE 5-pillar breakdown, 7-item healing checklist & circuit breaker
- [`regime.md`](./specs/positioning/regime.md) — Headline regime classification, dynamic drivers & parity
- [`cta-shock.md`](./specs/positioning/cta-shock.md) — CTA trend, directional cliffs, TSMOM & 5-scenario shock matrix
- [`vol-control.md`](./specs/positioning/vol-control.md) — Exact 21D C2C roll-off Vol-Control & Risk-Parity
- [`vol-options.md`](./specs/positioning/vol-options.md) — 19-series CBOE vol curve, live-VIX guard, roll-off Post-Crush VRP, 42D Spot-Up/Vol-Up, `25Δ` skew, `OVX` alert, 4-tier banner precedence & options walls
- [`market-internals.md`](./specs/positioning/market-internals.md) — Hardened `RSP−SPY` & Cyclicals−Defensives rotational breadth, 1Y-pct Kaufman ER, `RSP/QQQ` RSI/200D, `SMH`/`IGV` factor-shock containment & chunked Finviz batching
- [`cot-calendar.md`](./specs/positioning/cot-calendar.md) — CFTC COT caveats, `VIXpiration`/US-market calendar & cross-CSV staleness
- [`data-audit-and-paid-roadmap.md`](./specs/positioning/data-audit-and-paid-roadmap.md) — Source grades, Coverage Boundaries & free-vs-paid roadmap

### Stocks Watchlist — [`scripts/monitors/monitor_stock.py`](../scripts/monitors/monitor_stock.py)
- [`architecture-provenance.md`](./specs/stock/architecture-provenance.md) — `StockConfig`, `stock/` subpackages, `stocks-history.csv` schema, 18-feed provenance, producer web tokens & Firestore DAG sync
- [`cross-monitor.md`](./specs/stock/cross-monitor.md) — Row-coherent macro CSV linking, WoW deltas, Henry Hub NG/`UNG`, and built-in `TICKER_PROFILES` routing (overridable via [`data/watchlist.json`](../data/watchlist.json))
- [`sec-filings.md`](./specs/stock/sec-filings.md) — Non-derivative Form 4 / Up-C / `10b5-1`, `SCHEDULE_13D_X01`, iXBRL `8-K` (incl. `Item 2.04`), 14d/90d insider signals & tiered dilution
- [`execution-vol-options.md`](./specs/stock/execution-vol-options.md) — C2C RV (`Tauric`/`YahooChart`), DMA cliffs, 60D OLS beta/pair hedge, earnings countdown + var-stripped move, options Greeks & Trade Expression
- [`fundamentals-peers.md`](./specs/stock/fundamentals-peers.md) — Up-C/financials guards, audited SEC XBRL, Finviz batch peers (`ai_semis` incl.), strict `EV/Sales`, `1M/3M` revisions & 63D EPS/PE quadrant
- [`news-catalyst.md`](./specs/stock/news-catalyst.md) — Entity anti-collision, semantic Jaccard `0.55` dedup, non-Latin suppression, mega-cap prioritization & Tauric brief TTLs
- [`scorecard.md`](./specs/stock/scorecard.md) — 8-signal `-12..+7` `PM Sizing Directive`, hard caps/vetoes & fail-closed `DATA UNAVAILABLE`
- [`data-audit-and-paid-roadmap.md`](./specs/stock/data-audit-and-paid-roadmap.md) — 18-feed audit, mode-/sector-aware Coverage Boundary (`ai_semis` incl.) & paid-data ROI roadmap

### FedWatch & US Rates — [`scripts/monitors/monitor_fedwatch.py`](../scripts/monitors/monitor_fedwatch.py)
- [`architecture-and-methodology.md`](./specs/fedwatch/architecture-and-methodology.md) — Kalshi FOMC + macro odds (`KXRECSSNBER`, `KXCPIYOY`, `KXCPI`, `KXPAYROLLS`, `KXU3`) + Polymarket reconciliation, Treasury nominal+real curve, NY Fed plumbing, 7 rates regimes + fail-closed `DATA UNAVAILABLE`, `fedwatch-history.csv`, SVG & web contract

### Cybersecurity Theme — [`scripts/monitors/monitor_cybersecurity.py`](../scripts/monitors/monitor_cybersecurity.py)
- [`architecture-and-methodology.md`](./specs/cybersecurity/architecture-and-methodology.md) — 14-stock universe, CISA KEV batch-adj velocity, ransomware/SEC `8-K`, 5 regimes, 9-signal scorecard (`max=14`), 3 CSVs, SVG & web contract

### Cloud GPU Rental Pricing — [`scripts/monitors/monitor_gpu_rent.py`](../scripts/monitors/monitor_gpu_rent.py)
- [`architecture-and-methodology.md`](./specs/gpu-rent/architecture-and-methodology.md) — 5 curated sources (Ornn OCPI/OTPI, Gloom Index & Settle, Nebius, CoreWeave), Jinja2 `gpu_rent_report.md.j2`, 2 CSVs, OCPI & OTPI SVGs, web contract & `/api/ornn-{ocpi,otpi}-trend` proxies

## Monitor Artifact & Test Matrix

| Monitor | CSV Output(s) *(Producer Schema SSoT)* | SVG(s) | Primary Tests |
| :--- | :--- | :--- | :--- |
| **`gpu-rent`** | `gpu-rent-history.csv`, `gpu-market-index.csv` | `gpu-rent-trend.svg`, `gpu-rent-otpi-trend.svg` | [`test_monitor_gpu_rent.py`](../tests/python/monitors/test_monitor_gpu_rent.py) |
| **`fedwatch`** | `fedwatch-history.csv` | `fedwatch-trend.svg` | [`test_monitor_fedwatch.py`](../tests/python/monitors/test_monitor_fedwatch.py) |
| **`ai-credit`** | `ai-credit-history.csv` | `ai-credit-trend.svg` | [`test_monitor_ai_credit.py`](../tests/python/monitors/test_monitor_ai_credit.py) |
| **`positioning`** | `positioning-history.csv` | `positioning-trend.svg` | [`test_monitor_positioning.py`](../tests/python/monitors/test_monitor_positioning.py) |
| **`cybersecurity`** | `cybersecurity-{history,comps-history,ransomware-monthly}.csv` | `cybersecurity-trend.svg` | [`test_monitor_cybersecurity.py`](../tests/python/monitors/test_monitor_cybersecurity.py) |
| **`stocks`** | `stocks-history.csv` | — | [`test_monitor_stock_institutional.py`](../tests/python/monitors/test_monitor_stock_institutional.py) |

*Enforced continuously by `python3 scripts/ops/verify_gates.py` (`architecture-and-docs` gate: AST L0/L1 purity, doc link integrity, no `#L...` line anchors, monitor→spec coverage, `docs/README.md` indexing, `DAG_WAVES` ↔ §2.1 parity, `scripts/common/` ↔ §3.1 parity, CSV schema parity, `web/app.js` ↔ Python label parity, and stale stdlib-only claim checks).*
