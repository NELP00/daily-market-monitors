# Documentation & Specification Index

Normative architecture docs and domain-level institutional specifications for **Daily Market Monitors**.

## Architecture (`docs/architecture/`)

| Document | Scope |
| :--- | :--- |
| [`workflow-loops-and-architecture-spec.md`](./architecture/workflow-loops-and-architecture-spec.md) | Daily cron/composite-action loop, `scripts/common/` `httpx`+`tenacity`+Pydantic+`bs4`+Jinja2 pipeline, CI quality-gate loop, `dependency-policy` allowlist, FMEA & traceability |

## Domain Specifications (`docs/specs/`)

### AI Credit Stress (`v4`) — [`scripts/monitors/monitor_ai_credit.py`](../scripts/monitors/monitor_ai_credit.py)
- [`architecture-provenance.md`](./specs/ai-credit/architecture-provenance.md) — `AiCreditConfig`, resilient per-issuer CDS fetch, 46-col CSV, 12-feed provenance & dual/compact SVG
- [`cross-monitor.md`](./specs/ai-credit/cross-monitor.md) — Row-coherent `<=7d` FedWatch rates & GPU collateral CSV ingestion (`gpu-market-index.csv` fallback)
- [`cds-hygiene.md`](./specs/ai-credit/cds-hygiene.md) — Deterministic `1D`/`1W`/`1M`/`60D Pctl [Nd]`, extended JSON-LD issuers, `>5d` staleness, live-rate ISDA `500c` upfront (`40%r`/`20%r`) & `ORCL − Ford` / `OBDC − ARCC`
- [`trace-bonds.md`](./specs/ai-credit/trace-bonds.md) — All-tenor FINRA TRACE odd-lot Winsorization, matched-intersection `<=2d` CDS–bond basis, 8 ecosystem bonds & `CRWV` Conv straight-bond floor
- [`equity-spv-filings.md`](./specs/ai-credit/equity-spv-filings.md) — 12-stock Finviz tape (`52W DD` guard), SEC EDGAR XBRL 12M maturity wall, T+0 debt radar (`is_distress`), Tauric OAS history/`MOVE` & hardened RSS
- [`regime-scorecard.md`](./specs/ai-credit/regime-scorecard.md) — Fail-closed regime, recalibrated 8-signal `-10..+5` scorecard, transmission matrix, 5 `PM Directives` & `web/` contract
- [`data-audit-and-paid-roadmap.md`](./specs/ai-credit/data-audit-and-paid-roadmap.md) — 12-feed audit, mode-aware Coverage Boundary & paid-data ROI roadmap

### Systematic Positioning (`v4`) — [`scripts/monitors/monitor_positioning.py`](../scripts/monitors/monitor_positioning.py)
- [`architecture-provenance.md`](./specs/positioning/architecture-provenance.md) — System architecture, 50-col CSV schema, 11-feed provenance, FMEA & worked trace
- [`scorecard.md`](./specs/positioning/scorecard.md) — 9-signal `[-17, +12]` PM Gross/Net sizing scorecard & circuit breaker
- [`regime.md`](./specs/positioning/regime.md) — Headline regime classification, dynamic drivers & parity
- [`cta-shock.md`](./specs/positioning/cta-shock.md) — CTA trend, directional cliffs, TSMOM & 5-scenario shock matrix
- [`vol-control.md`](./specs/positioning/vol-control.md) — Exact 21D C2C roll-off Vol-Control & Risk-Parity
- [`vol-options.md`](./specs/positioning/vol-options.md) — 19-series CBOE vol curve, live-VIX guard, VRP, hedge selector & options walls
- [`cot-calendar.md`](./specs/positioning/cot-calendar.md) — CFTC COT caveats, `VIXpiration`/US-market calendar & cross-CSV staleness
- [`data-audit-and-paid-roadmap.md`](./specs/positioning/data-audit-and-paid-roadmap.md) — Source grades, Coverage Boundaries & free-vs-paid roadmap

### Stocks Watchlist (`v3` / `v4`) — [`scripts/monitors/monitor_stock.py`](../scripts/monitors/monitor_stock.py)
- [`architecture-provenance.md`](./specs/stock/architecture-provenance.md) — `StockConfig`, 26-col `stocks-history.csv`, 15-feed provenance & `06:45 HKT` schedule
- [`cross-monitor.md`](./specs/stock/cross-monitor.md) — Row-coherent `<=7d` macro CSV linking & v4 positioning fields
- [`sec-filings.md`](./specs/stock/sec-filings.md) — Non-derivative Form 4 / `10b5-1` / `SCHEDULE_13D_X01` / iXBRL `8-K` & tiered dilution
- [`execution-vol-options.md`](./specs/stock/execution-vol-options.md) — OHLCV C2C RV, DMA cliffs, earnings countdown & options liquidity/OI walls
- [`fundamentals-peers.md`](./specs/stock/fundamentals-peers.md) — Up-C/financials guards, Finviz batch peers, ETF benchmark alpha & consensus divergence
- [`news-catalyst.md`](./specs/stock/news-catalyst.md) — Entity anti-collision, suffix dedup, peer read-throughs & Tauric staleness
- [`scorecard.md`](./specs/stock/scorecard.md) — 8-signal `PM Sizing Directive` & hard vetoes
- [`data-audit-and-paid-roadmap.md`](./specs/stock/data-audit-and-paid-roadmap.md) — 15-feed audit, mode-/sector-aware Coverage Boundary & paid-data ROI roadmap
