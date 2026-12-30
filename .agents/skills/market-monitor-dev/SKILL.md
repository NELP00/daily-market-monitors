---
name: market-monitor-dev
description: Build, extend, or debug automated daily market monitors in scripts/monitors/, scripts/common/, scripts/ops/, scripts/templates/, and .github/workflows/ while preserving the locked uv dependency allowlist, report publishing, .gitignore CSV allowlisting, and composite-action GitHub Actions conventions.
---
# Market Monitor Development Runbook

Use this skill when adding a new daily market monitor, modifying an existing `scripts/monitors/monitor_*.py` script, or updating `.github/workflows/*-daily-monitor.yml`. Pair it with `free-market-data-sources` before picking APIs, `institutional-report-auditor` before shipping, and `dashboard-wire-and-deploy` when exposing a new monitor on `https://daily-market-monitors.cloud.run`.

## Architecture Contract

1. **Shared `scripts/common/` Layer & Locked `uv` Allowlist**
   - Put **provider-neutral per-data-kind analysis** (typed canonical inputs, summary math, regime cutoffs/enums under Option A) in `scripts/common/core_analysis/<kind>.py` (Layer 0, zero vendor tokens or raw payload parsing). Put vendor-specific payload parsing, unit conversions, error schemas, and transport ports in Layer 1 (`tauric_feeds.py`, `tauric_schemas.py`, `tauric_ports.py`, `gloom.py`, `ohlcv_adapters.py`, etc.), and keep monitor-specific Markdown narrative wording in Layer 2.
   - Reuse `scripts/common/` (`core_analysis/`, `protocols.py`, `analytics.py`, `http.py`, `concurrency.py`, `feed_state.py`, `tauric.py`, `tauric_ports.py`, `tauric_schemas.py`, `tauric_rate_limit.py`, `tauric_cache.py`, `tauric_feeds.py`, `gloom.py`, `ohlcv_adapters.py`, `html_parsers.py`, `finviz.py`, `rss.py`, `models.py`, `templates.py`, `csv_history.py`, `monitor_io.py`, `svg.py`) rather than duplicating HTTP/retry, concurrency, HTML/RSS/Finviz parsing, hysteresis replay, provenance, or report/webhook I/O inside `scripts/monitors/monitor_*.py`.
   - `scripts/ops/verify_gates.py` enforces Layer 0 purity (no HTTP/BS4/Jinja2/`subprocess`/`socket`/`http.client`/L1–L3 imports and zero provider tokens via `INV-CA-9`), forbids Layer 1 outward imports into `scripts.monitors`/`scripts.ops`, and requires every `scripts/common/` module to be classified in `LAYER0_MODULES`, `core_analysis/`, or `LAYER1_ADAPTER_MODULES` (`INV-CA-10`) via `ast.parse`.
   - Only imports from Python 3.12 stdlib, `scripts.*`, and `[project].dependencies` in `pyproject.toml` (`httpx`, `tenacity`, `pydantic`, `beautifulsoup4`, `jinja2`) locked in `uv.lock` are allowed. `scripts/ops/verify_gates.py` must stay **stdlib-only**.
   - Never add raw `pip install` steps to workflows; use `./.github/actions/setup-monitor-env` (`astral-sh/setup-uv@v5` + `uv sync --frozen --no-dev`) and `uv run --no-sync python`.

2. **Verified Free Data & Graceful Degradation**
   - Consult `free-market-data-sources` before adding any HTTP endpoint (never rely on Yahoo Finance 429s, Stooq bot blocks, FRED timeouts, or mixed stock+ETF Finviz queries).
   - Wrap each independent data source in `try/except`, log `[warn] ...` to `sys.stderr`, and still emit a valid Markdown report with all available sections.

3. **Report Publishing, Coverage Boundary & Cross-Layer Markdown Contract**
   - Output Markdown with `--output <path>` and timestamps in **Hong Kong Time (HKT / UTC+8)**.
   - Publish to `data/reports/<id>.md` and update `data/reports/index.json` using `scripts/ops/publish_report.py`.
   - Preserve exact summary lines/table headers parsed by `web/server.js` (`extractSummaryMetrics`), or coordinate regex updates in the same PR.
   - **Mandatory Free-Data Coverage Boundary:** Every `scripts/monitors/monitor_*.py` report MUST end with a domain-specific `### Coverage Boundary — What Free Public Data Cannot Observe` (or numbered `### N. Coverage Boundary ...`) section (inline or in a referenced `scripts/templates/*.j2` template) detailing exact latency, unsigned-flow, or private-market blind spots (no generic boilerplate) and assert it in unit tests.

4. **SVG Trend Charts, CSV History & `.gitignore` Allowlisting**
   - Append to `data/<id>-history.csv` idempotently by date (replace today's row on re-run) and generate self-contained dark-theme SVGs under `data/<id>-trend.svg` (reusing `scripts/common/svg.py` / `scripts/templates/svg_document.svg.j2` where helpful).
   - **CRITICAL:** Root `.gitignore` ignores `*.csv` by default — always add `!data/<id>-history.csv` to `.gitignore` when introducing a new history CSV.

5. **GitHub Actions Schedule, Composite Actions & Commits**
   - Scheduled daily runs execute inside the single unified 5-wave DAG `.github/workflows/daily-monitors-dag.yml` (`20 22 * * *` / `06:20 HKT`), mirrored by `web/server.js` `MACRO_MONITORS[].scheduleHkt` and `stockMonitors[].scheduleHkt`. Individual `*-daily-monitor.yml` files stay `workflow_dispatch`-only (zero duplicate crons); `python3 scripts/ops/verify_gates.py` enforces DAG window, HKT mirror, and dispatch-only rules.
   - Reuse `./.github/actions/setup-monitor-env`, `./.github/actions/publish-monitor-issue`, and `./.github/actions/commit-monitor-data` in daily workflows.
   - `.github/actions/commit-monitor-data/action.yml` enforces `[skip ci]` and the 5-attempt `git pull --rebase --no-tags origin main && git push` retry loop (protecting against concurrent manual dispatches and scheduled DAG runs).
   - Every monitor needs `tests/python/monitors/test_monitor_<name>.py` covering graceful degradation with empty inputs, the `Coverage Boundary` section, and the exact summary rows `web/server.js` parses.

## Verification Checklist

Run the executable gates first; they cover most boxes below mechanically:

```bash
uv sync --frozen
uv run python -m py_compile scripts/monitors/*.py scripts/monitors/*/*.py scripts/common/*.py scripts/common/core_analysis/*.py scripts/ops/*.py
uv run ruff check scripts tests
uv run mypy scripts/common scripts/ops
uv run pytest -v
python3 scripts/ops/verify_gates.py        # Coverage Boundary, CSV allowlist, SVG chain, crons, dependency-policy, secrets, skills catalog
node tests/web/check_summary_contract.js   # real extractSummaryMetrics (sliced from server.js) vs data/reports/*.md
```

- [ ] Lint, type checks, and unit tests pass, including tests for the new/modified monitor.
- [ ] Report has a domain-specific `Coverage Boundary` section asserted by a unit test (`coverage-boundary` gate fails if script/template or test lacks it).
- [ ] Live dry-run (`uv run --no-sync python scripts/monitors/monitor_<name>.py --output /tmp/x.md`) produces valid Markdown, CSV, and SVG without 429s or broken parsers — the one check that needs the network, so it is manual.
- [ ] New history CSV is allowlisted in `.gitignore`; new SVG is proxied in `web/server.js` + `web/app.js` (`gitignore-csv`, `svg-chain` gates).
- [ ] New monitor id added to `REQUIRED` in `tests/web/check_summary_contract.js`.
- [ ] No API keys or secrets are logged or written into `data/reports/` (`secrets` gate scans tracked files).
