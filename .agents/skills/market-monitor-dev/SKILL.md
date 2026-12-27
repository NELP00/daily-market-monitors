---
name: market-monitor-dev
description: Build, extend, or debug automated daily market monitors in scripts/ and .github/workflows/ while preserving zero-dependency Python 3.12 stdlib, report publishing, .gitignore CSV allowlisting, and GitHub Actions conventions.
---

# Market Monitor Development Runbook

Use this skill when adding a new daily market monitor, modifying an existing `scripts/monitor_*.py` script, or updating `.github/workflows/*-daily-monitor.yml`. Pair it with `free-market-data-sources` before picking APIs, `institutional-report-auditor` before shipping, and `dashboard-wire-and-deploy` when exposing a new monitor on `https://daily-market-monitors.cloud.run`.

## Architecture Contract

1. **Zero External Dependencies**
   - Every script in `scripts/` MUST run on stock Python 3.12 (`urllib.request`, `json`, `csv`, `re`, `statistics`, `xml.etree.ElementTree`, `datetime`, `pathlib`).
   - Do not add `pip install` steps to workflows unless explicitly requested by the user.

2. **Verified Free Data & Graceful Degradation**
   - Consult `free-market-data-sources` before adding any HTTP endpoint (never rely on Yahoo Finance 429s, Stooq bot blocks, FRED timeouts, or mixed stock+ETF Finviz queries).
   - Wrap each independent data source in `try/except`, log `[warn] ...` to `sys.stderr`, and still emit a valid Markdown report with all available sections.

3. **Report Publishing, Coverage Boundary & Cross-Layer Markdown Contract**
   - Output Markdown with `--output <path>` and timestamps in **Hong Kong Time (HKT / UTC+8)**.
   - Publish to `data/reports/<id>.md` and update `data/reports/index.json` using `scripts/publish_report.py`.
   - Preserve exact summary lines/table headers parsed by `web/server.js` (`extractSummaryMetrics`), or coordinate regex updates in the same PR.
   - **Mandatory Free-Data Coverage Boundary:** Every `scripts/monitor_*.py` report MUST end with a domain-specific `### Coverage Boundary — What Free Public Data Cannot Observe` (or numbered `### N. Coverage Boundary ...`) section detailing exact latency, unsigned-flow, or private-market blind spots (no generic boilerplate) and assert it in unit tests.

4. **SVG Trend Charts, CSV History & `.gitignore` Allowlisting**
   - Append to `data/<id>-history.csv` idempotently by date (replace today's row on re-run) and generate self-contained dark-theme SVGs under `data/<id>-trend.svg` using pure Python string formatting.
   - **CRITICAL:** Root `.gitignore` ignores `*.csv` by default — always add `!data/<id>-history.csv` to `.gitignore` when introducing a new history CSV.

5. **GitHub Actions Schedule & Commits**
   - Give every `*-daily-monitor.yml` a unique, simple daily cron in the `22:00`–`22:45 UTC` (`06:00–06:45 HKT`) window and mirror it in `web/server.js` `MACRO_MONITORS[].scheduleHkt`. Slots are **not** listed here (a hand-kept list drifts); the `workflows` gate in `python3 scripts/verify_gates.py` enforces uniqueness and the HKT mirror.
   - **Staggering alone is not enough.** GitHub delays cron starts (the 22:20 GPU run started 22:51 on 2026-12-26), so monitors still collide on `git push` — that run failed with `cannot lock ref 'refs/heads/main'` and lost its data commit. Every commit step MUST use the retry loop (`for attempt in 1 2 3 4 5; do if git pull --rebase origin main && git push; then exit 0; fi; git rebase --abort ...`), copied from any existing workflow, and every automated commit message MUST include `[skip ci]`.
   - Every monitor needs `tests/test_monitor_<name>.py` covering graceful degradation with empty inputs, the `Coverage Boundary` section, and the exact summary rows `web/server.js` parses.

## Verification Checklist

Run the executable gates first; they cover most boxes below mechanically:

```bash
python3 -m py_compile scripts/*.py && python3 -m unittest discover -s tests -p "test_*.py" -v
python3 scripts/verify_gates.py        # Coverage Boundary, CSV allowlist, SVG chain, crons, deps, secrets, skills catalog
node tests/check_summary_contract.js   # real extractSummaryMetrics (sliced from server.js) vs data/reports/*.md
```

- [ ] Unit tests pass, including a test for the new/modified monitor.
- [ ] Report has a domain-specific `Coverage Boundary` section asserted by a unit test (`coverage-boundary` gate fails if script or test lacks it).
- [ ] Live dry-run (`python3 scripts/monitor_<name>.py --output /tmp/x.md`) produces valid Markdown, CSV, and SVG without 429s or broken parsers — the one check that needs the network, so it is manual.
- [ ] New history CSV is allowlisted in `.gitignore`; new SVG is proxied in `web/server.js` + `web/app.js` (`gitignore-csv`, `svg-chain` gates).
- [ ] New monitor id added to `REQUIRED` in `tests/check_summary_contract.js`.
- [ ] No API keys or secrets are logged or written into `data/reports/` (`secrets` gate scans tracked files).
