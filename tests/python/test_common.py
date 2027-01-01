"""Unit tests for shared scripts/common helpers (httpx, tenacity, pydantic, bs4, jinja2)."""

from __future__ import annotations

import datetime as dt
import io
import json
import tempfile
import time
import unittest
import urllib.error
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

import httpx
import respx
from pydantic import ValidationError

from scripts.common.adapters.finviz import fetch_finviz_screener_views
from scripts.common.adapters.gloom import GloomCdsSnapshot
from scripts.common.adapters.html_parsers import (
    extract_finviz_snapshot_cells,
    extract_html_tables,
    extract_jsonld_scripts,
    extract_visible_text,
    parse_finviz_screener_html,
)
from scripts.common.adapters.ohlcv import coerce_ohlcv_bars
from scripts.common.adapters.rss import build_google_news_rss_url, parse_rss_feed
from scripts.common.core_analysis.hysteresis import (
    HysteresisPolicy,
    evaluate_hysteresis,
    replay_hysteresis_note,
)
from scripts.common.core_analysis.models import FeedState, ReportIndexEntry, WatchlistItem
from scripts.common.core_analysis.ohlcv import compute_ohlcv_core
from scripts.common.core_analysis.parsing import fmt_num, safe_median
from scripts.common.core_analysis.time_utils import HKT, format_hkt_timestamp, iso_date_age_days, us_market_date
from scripts.common.core_analysis.timeseries import compute_percentile
from scripts.common.io.csv_history import (
    find_prior_csv_value,
    load_csv_by_date,
    load_dated_csv_rows,
    load_latest_csv_snapshot,
    parse_float,
    upsert_csv_rows,
    write_csv_rows,
)
from scripts.common.io.monitor_io import dispatch_webhook_safe, emit_report_output
from scripts.common.io.svg import render_svg_document, svg_escape
from scripts.common.tauric.cache import FileTauricCache
from scripts.common.tauric.client import (
    TAURIC_DEFAULT_CACHE_TTL_SEC,
    TauricClient,
    TauricRequestConfig,
    canonicalize_tauric_cache_key,
    fetch_tauric_move_series,
    format_tauric_run_stats,
    get_tauric_run_stats,
    parse_tauric_http_error,
    reset_tauric_rate_state,
    reset_tauric_run_stats,
    tauric_http_get,
    tauric_http_post,
)
from scripts.common.tauric.feeds import (
    TAURIC_DEFAULT_OHLCV_LIMIT,
    extract_options_breakdown_totals,
    fetch_tauric_credit_ladder,
    fetch_tauric_ohlcv_series,
    fetch_tauric_options_bundle,
    fetch_tauric_security_enrichment,
    history_has_recent_oas,
    parse_tauric_credit_ladder,
    parse_tauric_move_bars,
    parse_tauric_oas_observations,
    series_calendar_delta,
)
from scripts.common.tauric.ports import TauricRateLimiter, TauricResponseCache
from scripts.common.tauric.rate_limit import FileBackedTauricRateLimiter
from scripts.common.transport.concurrency import collect_feeds_parallel
from scripts.common.transport.errors import classify_fetch_error as direct_classify_fetch_error
from scripts.common.transport.errors import is_http_auth_or_blocked
from scripts.common.transport.feed_state import (
    classify_fetch_error,
    clean_text,
    format_feed_provenance_rows,
    make_feed_state,
    render_feed_provenance_markdown,
)
from scripts.common.transport.http import close_http_client, get_http_client, http_get_bytes, run_parallel, send_webhook
from scripts.monitors import monitor_gpu_rent as mgr
from scripts.ops.github_issues import GitHubIssueTracker, append_step_summary
from scripts.ops.protocols import IssueTracker, MonitorStage
from scripts.ops.publish_report import publish_report
from scripts.ops.run_daily_dag import (
    MACRO_SPECS,
    MacroMonitorStage,
    MonitorRunResult,
    StocksWatchlistStage,
    resolve_waves,
    run_dag,
)
from scripts.ops.run_daily_dag import main as dag_main
from scripts.ops.run_stocks_watchlist import (
    build_stock_monitor_env,
    load_open_issues_map,
    make_cached_issue_resolver,
    run_ticker_pipeline,
    select_watchlist_targets,
)


class TestCommonHelpers(unittest.TestCase):
    def tearDown(self) -> None:
        close_http_client()

    def test_clean_text_and_make_feed_state(self) -> None:
        self.assertEqual(clean_text("  hello \n\t world  "), "hello world")
        self.assertEqual(clean_text(None), "")
        st = make_feed_state("Feed A", "ok", as_of="2026-12-28", retryable=False, detail="fine")
        validated = FeedState.model_validate(st)
        self.assertEqual(validated.source, "Feed A")
        self.assertEqual(validated.status, "ok")
        self.assertEqual(validated.as_of, "2026-12-28")
        self.assertFalse(validated.retryable)

    def test_pydantic_models(self) -> None:
        item = WatchlistItem.model_validate({"ticker": "  nbis ", "companyName": "Nebius", "cik": "0001513845", "extra": 1})
        self.assertEqual(item.ticker, "NBIS")
        self.assertEqual(item.model_dump()["extra"], 1)
        with self.assertRaises(ValidationError):
            WatchlistItem.model_validate({"ticker": "   "})

        entry = ReportIndexEntry(issueNumber=12, issueUrl="https://github.com/o/r/issues/12", updatedAt="2026-12-28T00:00:00Z")
        self.assertEqual(entry.issueNumber, 12)
        with self.assertRaises(ValidationError):
            ReportIndexEntry.model_validate({"issueNumber": -1, "issueUrl": "u", "updatedAt": "t"})

        snap = GloomCdsSnapshot(date="2026-12-28", spread_bp=356.6)
        self.assertEqual(snap.model_dump(), {"date": "2026-12-28", "spread_bp": 356.6, "change_bp": None, "trades": None})

    def test_classify_fetch_error_urllib_and_httpx(self) -> None:
        self.assertIs(direct_classify_fetch_error, classify_fetch_error)
        err_429 = urllib.error.HTTPError("https://example.com", 429, "Too Many Requests", {}, None)
        err_503 = urllib.error.HTTPError("https://example.com", 503, "Unavailable", {}, None)
        err_401 = urllib.error.HTTPError("https://example.com", 401, "Unauthorized", {}, None)
        self.assertEqual(classify_fetch_error(err_429, style="standard"), ("rate_limited (HTTP 429)", True))
        self.assertEqual(classify_fetch_error(err_503, style="standard"), ("upstream_5xx (HTTP 503)", True))
        self.assertEqual(classify_fetch_error(err_401, style="standard"), ("auth_error (HTTP 401)", False))
        self.assertEqual(classify_fetch_error(err_503, style="compact"), ("http_503", True))
        self.assertEqual(classify_fetch_error(ValueError("bad"), style="compact"), ("parse_error (ValueError)", False))
        self.assertEqual(classify_fetch_error(TimeoutError("t"), style="standard"), ("timeout", True))

        req = httpx.Request("GET", "https://example.com")
        hx_429 = httpx.HTTPStatusError("429", request=req, response=httpx.Response(429, request=req))
        hx_503 = httpx.HTTPStatusError("503", request=req, response=httpx.Response(503, request=req))
        hx_403 = httpx.HTTPStatusError("403", request=req, response=httpx.Response(403, request=req))
        self.assertEqual(classify_fetch_error(hx_429, style="standard"), ("rate_limited (HTTP 429)", True))
        self.assertEqual(classify_fetch_error(hx_503, style="compact"), ("http_503", True))
        self.assertEqual(classify_fetch_error(hx_403, style="standard"), ("auth_error (HTTP 403)", False))
        self.assertEqual(classify_fetch_error(httpx.ReadTimeout("timeout", request=req), style="standard"), ("timeout", True))

    def test_parse_tauric_http_error_styles(self) -> None:
        body = json.dumps({"error": {"code": "not_published", "retry": "never"}}).encode("utf-8")
        err_std = urllib.error.HTTPError("https://api.tauric.ai", 404, "Not Found", {}, io.BytesIO(body))
        self.assertEqual(parse_tauric_http_error(err_std, style="standard"), ("not_published", False))

        body2 = json.dumps({"error": {"code": "rate_limit", "retry": "backoff"}}).encode("utf-8")
        err_cmp = urllib.error.HTTPError("https://api.tauric.ai", 429, "Too Many Requests", {}, io.BytesIO(body2))
        self.assertEqual(parse_tauric_http_error(err_cmp, style="compact"), ("http_429 (rate_limit)", True))

        req = httpx.Request("GET", "https://api.tauric.ai/v1/test")
        hx_404 = httpx.HTTPStatusError("404", request=req, response=httpx.Response(404, content=body, request=req))
        hx_429 = httpx.HTTPStatusError("429", request=req, response=httpx.Response(429, content=body2, request=req))
        self.assertEqual(parse_tauric_http_error(hx_404, style="standard"), ("not_published", False))
        self.assertEqual(parse_tauric_http_error(hx_429, style="compact"), ("http_429 (rate_limit)", True))

    def test_format_and_render_feed_provenance_markdown(self) -> None:
        states = {
            "a": make_feed_state("Feed A", "ok", as_of="2026-12-28", retryable=True, detail="10 rows"),
            "b": make_feed_state("Feed B", "unavailable", reason="timeout", retryable=True),
        }
        rows = format_feed_provenance_rows(states, keys=["a", "b"])
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["badge"], "`OK`")
        self.assertEqual(rows[0]["retryable"], "—")
        self.assertEqual(rows[1]["badge"], "`UNAVAILABLE`")
        self.assertEqual(rows[1]["as_of"], "—")
        self.assertEqual(rows[1]["retryable"], "yes")

        md = render_feed_provenance_markdown(states, preferred_order=("b", "a"), heading="### 5. Feed Provenance & Health")
        self.assertIn("### 5. Feed Provenance & Health\n| Feed | Status | As Of | Detail / Reason | Retryable |", md)
        self.assertLess(md.index("Feed B"), md.index("Feed A"))
        self.assertIn("| Feed A | `OK` | 2026-12-28 | 10 rows | — |", md)
        self.assertIn("| Feed B | `UNAVAILABLE` | — | timeout | yes |", md)

    def test_html_parsers_beautifulsoup(self) -> None:
        html = """
        <html>
          <head><style>.x{}</style><script>var a=1;</script>
          <script type="application/ld+json">{"@type": "Dataset", "val": 123}</script></head>
          <body>
            <div>2026</div><div>Dec</div><div>$4.50</div>
            <table class="snapshot-table2">
              <tr><th>Col1</th><td><span>$4</span><span>.50</span> &amp; up</td></tr>
            </table>
            <div role="row">
              <div data-column-id="ticker"><span>1</span><span>NBIS</span></div>
              <div data-column-id="price">95.10</div>
              <div data-column-id="perf1w">-</div>
            </div>
          </body>
        </html>
        """
        tables = extract_html_tables(html)
        self.assertEqual(tables, [[["Col1", "$4.50 & up"]]])
        vis = extract_visible_text(html)
        self.assertIn("2026\nDec\n$4.50", vis)
        self.assertNotIn("var a=1", vis)
        parsed = parse_finviz_screener_html(html, ["NBIS"], strip_dashes=True)
        self.assertEqual(parsed["NBIS"]["price"], "95.10")
        self.assertNotIn("perf1w", parsed["NBIS"])
        cells = extract_finviz_snapshot_cells(html, table_class="snapshot-table2")
        self.assertEqual(cells, ["$4.50 & up"])
        ld = extract_jsonld_scripts(html)
        self.assertEqual(ld, [{"@type": "Dataset", "val": 123}])

    def test_csv_history_and_parse_float(self) -> None:
        self.assertEqual(parse_float("356.6 bp", regex_extract=True), 356.6)
        self.assertIsNone(parse_float(True))
        self.assertIsNone(parse_float("-"))
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "hist.csv"
            rows = upsert_csv_rows(p, ["date", "val"], [{"date": "2026-12-28", "val": "1.5"}])
            self.assertEqual(rows, [{"date": "2026-12-28", "val": "1.5"}])
            rows2 = upsert_csv_rows(p, ["date", "val"], [{"date": "2026-12-28", "val": "2.0"}])
            self.assertEqual(rows2, [{"date": "2026-12-28", "val": "2.0"}])
            loaded = load_csv_by_date(p)
            self.assertEqual(loaded["2026-12-28"]["val"], "2.0")

            p2 = Path(td) / "proj.csv"
            write_csv_rows(
                p2,
                ["date", "a", "b"],
                [{"date": " 2026-12-29 ", "a": " 3.1 ", "b": " ignore ", "extra": "x"}],
            )
            proj = load_csv_by_date(p2, columns=["date", "a"], strip_values=True)
            self.assertEqual(proj, {"2026-12-29": {"date": "2026-12-29", "a": "3.1"}})

    def test_time_utils_dst_and_age(self) -> None:
        # Winter EST (UTC-5): 04:30 UTC is previous US date; 22:30 UTC is same US date
        self.assertEqual(us_market_date(dt.datetime(2026, 12, 29, 4, 30, tzinfo=dt.timezone.utc)), dt.date(2026, 12, 28))
        self.assertEqual(us_market_date(dt.datetime(2026, 12, 28, 22, 30, tzinfo=dt.timezone.utc)), dt.date(2026, 12, 28))
        # Summer EDT (UTC-4): 03:30 UTC is previous US date; 04:30 UTC is same US date (naive treated as UTC)
        self.assertEqual(us_market_date(dt.datetime(2026, 7, 15, 3, 30)), dt.date(2026, 7, 14))
        self.assertEqual(us_market_date(dt.datetime(2026, 7, 15, 4, 30, tzinfo=dt.timezone.utc)), dt.date(2026, 7, 15))
        self.assertEqual(HKT.utcoffset(None), dt.timedelta(hours=8))
        self.assertEqual(format_hkt_timestamp(dt.datetime(2026, 12, 28, 22, 20)), "2026-12-29 06:20 HKT")
        self.assertEqual(iso_date_age_days("2026-12-30", dt.date(2026, 12, 28), clamp_non_negative=True), 0)
        self.assertEqual(iso_date_age_days("2026-12-30", dt.date(2026, 12, 28), clamp_non_negative=False), -2)
        self.assertEqual(iso_date_age_days("2026-12-25", dt.date(2026, 12, 28)), 3)
        self.assertIsNone(iso_date_age_days("bad-date", dt.date(2026, 12, 28)))

    def test_parsing_helpers(self) -> None:
        self.assertEqual(parse_float("+$1,234.50%", strip_tokens=(",", "$", "%")), 1234.5)
        self.assertIsNone(parse_float("NaN"))
        self.assertIsNone(parse_float("inf"))
        self.assertIsNone(parse_float("N/A"))
        self.assertEqual(safe_median([3.0, 1.0, 2.0]), 2.0)
        self.assertEqual(safe_median([1.0, 3.0]), 2.0)
        self.assertIsNone(safe_median([]))
        self.assertEqual(fmt_num(12.345, ".1f", "%"), "12.3%")
        self.assertEqual(fmt_num(None, ".1f", "%", default="—"), "—")
        self.assertEqual(fmt_num(float("nan"), ".1f"), "—")

    def test_analytics_helpers(self) -> None:
        self.assertEqual(compute_percentile(20.0, [10.0, 20.0, 30.0, 40.0]), 50.0)
        self.assertIsNone(compute_percentile(10.0, []))

        # Build 70 bars with duplicate date and unsorted tail to verify dedup/sorting + RV rounding
        base = dt.date(2026, 9, 1)
        bars = []
        px = 100.0
        for i in range(70):
            px *= 1.01 if i % 2 == 0 else 0.992
            bars.append({"date": (base + dt.timedelta(days=i)).isoformat(), "open": px * 0.995, "high": px * 1.01, "low": px * 0.99, "close": px, "volume": 1000})
        bars.append({"date": bars[-1]["date"], "open": 999.0, "close": 999.0, "volume": 1})  # duplicate ignored
        bars.reverse()
        core2 = compute_ohlcv_core(coerce_ohlcv_bars(bars), rv_decimals=2)
        core1 = compute_ohlcv_core(coerce_ohlcv_bars(bars), rv_decimals=1)
        self.assertEqual(len(core2["cleaned"]), 70)
        self.assertIsNotNone(core2["rv_5d"])
        self.assertIsNotNone(core2["rv_63d"])
        self.assertIsNotNone(core2["gap_vol_ratio"])
        self.assertEqual(round(core2["rv_21d"], 1), core1["rv_21d"])
        self.assertEqual(compute_ohlcv_core(coerce_ohlcv_bars([bars[0]])), {})

        move = parse_tauric_move_bars({"data": [{"date": f"2026-12-{d:02d}", "close": 90.0 + d} for d in range(1, 26)]})
        self.assertEqual(move["date"], "2026-12-25")
        self.assertEqual(move["spot"], 115.0)
        self.assertEqual(move["chg_1w"], 5.0)
        self.assertEqual(move["chg_1m"], 21.0)
        self.assertEqual(move["pct_60d"], 100.0)
        with self.assertRaises(ValueError):
            parse_tauric_move_bars({"data": []})

        tiers, keys, latest_dt = parse_tauric_credit_ladder(
            {
                "data": [
                    {"label": "bbb", "series": {"key": "series:hy.bbb"}, "latest": {"value": 1.234, "period": {"end": "2026-12-27"}}},
                    {"label": "ccc", "series": {"key": "series:hy.ccc"}, "latest": {"value": 9.876, "period": {"end": "2026-12-28"}}},
                    {"label": "aaa", "latest": {"value": 0.5, "period": {"end": "2026-12-26"}}},
                ]
            },
            allowed_ratings=("BBB", "CCC"),
            decimals=1,
        )
        self.assertEqual(tiers, {"BBB": 123.4, "CCC": 987.6})
        self.assertEqual(keys, {"BBB": "hy.bbb", "CCC": "hy.ccc"})
        self.assertEqual(latest_dt, "2026-12-28")
        with self.assertRaises(ValueError):
            parse_tauric_credit_ladder({"data": [{"label": "BBB", "latest": {"value": True}}]})

    def test_fetch_tauric_move_series_injected(self) -> None:
        states: dict[str, dict] = {}
        payload_bytes = json.dumps(
            {"data": [{"date": "2026-12-27", "close": 95.0}, {"date": "2026-12-28", "close": 98.5}]}
        ).encode("utf-8")
        res = fetch_tauric_move_series(
            "secret-key",
            tauric_get=lambda path, key: payload_bytes,
            parse_fn=parse_tauric_move_bars,
            feed_states=states,
            source_label="Tauric MOVE",
        )
        self.assertIsNotNone(res)
        self.assertEqual(res["spot"], 98.5)
        self.assertEqual(states["tauric_move"]["status"], "ok")

        states_err: dict[str, dict] = {}
        res_err = fetch_tauric_move_series(
            "secret-key",
            tauric_get=lambda path, key: (_ for _ in ()).throw(RuntimeError("boom")),
            parse_fn=parse_tauric_move_bars,
            feed_states=states_err,
            source_label="Tauric MOVE",
        )
        self.assertIsNone(res_err)
        self.assertEqual(states_err["tauric_move"]["status"], "unavailable")

        states_skip: dict[str, dict] = {}
        self.assertIsNone(
            fetch_tauric_move_series(
                "",
                tauric_get=lambda path, key: payload_bytes,
                parse_fn=parse_tauric_move_bars,
                feed_states=states_skip,
                source_label="Tauric MOVE",
            )
        )
        self.assertEqual(states_skip["tauric_move"]["status"], "unavailable")
        self.assertFalse(states_skip["tauric_move"]["retryable"])

    def test_publish_report_fresh_update_and_corrupt_recovery(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            inp = root / "in.md"
            inp.write_text("# Briefing\n", encoding="utf-8")
            reports = root / "reports"

            entry = publish_report(
                "NBIS",
                inp,
                reports_dir=reports,
                issue_number=7,
                repo="NELP00/daily-market-monitors",
                updated_at="2026-12-28T22:45:00Z",
            )
            self.assertEqual(entry.issueNumber, 7)
            self.assertEqual((reports / "nbis.md").read_text(encoding="utf-8"), "# Briefing\n")
            idx = json.loads((reports / "index.json").read_text(encoding="utf-8"))
            self.assertEqual(idx["nbis"]["issueUrl"], "https://github.com/NELP00/daily-market-monitors/issues/7")

            # Preserves existing issueNumber when omitted
            entry2 = publish_report("nbis", inp, reports_dir=reports, updated_at="2026-12-29T22:45:00Z")
            self.assertEqual(entry2.issueNumber, 7)

            # Recovers cleanly from corrupt index.json and logs [warn] to stderr
            (reports / "index.json").write_text("{corrupt", encoding="utf-8")
            err_buf = io.StringIO()
            with redirect_stderr(err_buf):
                entry3 = publish_report("nbis", inp, reports_dir=reports, issue_number=9, updated_at="2026-12-30T00:00:00Z")
            self.assertEqual(entry3.issueNumber, 9)
            self.assertIn("[warn]", err_buf.getvalue())

    def test_run_stocks_watchlist_helpers(self) -> None:
        wl = [
            {"ticker": "NBIS", "companyName": "Nebius", "cik": "0001513845"},
            {"ticker": "BE", "companyName": "Bloom Energy", "cik": "0001664703"},
        ]
        self.assertEqual(len(select_watchlist_targets(wl)), 2)
        self.assertEqual([t["ticker"] for t in select_watchlist_targets(wl, " be ")], ["BE"])
        env = build_stock_monitor_env(wl[0], base_env={"PATH": "/usr/bin"})
        self.assertEqual(env["MONITOR_TICKER"], "NBIS")
        self.assertEqual(env["COMPANY_NAME"], "Nebius")
        self.assertEqual(env["SEC_CIK"], "0001513845")
        self.assertEqual(env["NEWS_LOOKBACK_HOURS"], "36")

        calls: list[list[str]] = []
        monitor_calls: list[tuple[str, str, str]] = []
        publish_calls: list[tuple[str, Path, int, str]] = []

        def fake_runner(cmd: list[str], *, env: dict[str, str], check: bool) -> None:
            calls.append(cmd)
            self.assertTrue(check)
            self.assertEqual(env["MONITOR_TICKER"], "NBIS")

        def fake_monitor(item: dict[str, object], *, out_file: str, history_csv: str, env: dict[str, str]) -> str:
            monitor_calls.append((str(item["ticker"]), out_file, history_csv))
            return "digest body"

        def fake_publisher(mon_id: str, input_path: Path, *, issue_number: int, repo: str) -> None:
            publish_calls.append((mon_id, input_path, issue_number, repo))

        gh_calls: list[list[str]] = []

        def fake_check_output(cmd: list[str], *, env: dict[str, str], text: bool) -> str:
            gh_calls.append(cmd)
            if cmd[:3] == ["gh", "issue", "list"]:
                return json.dumps(
                    [
                        {"number": 9, "title": "NBIS Daily News & Catalyst Monitor"},
                        {"number": 4, "title": "NBIS Daily News & Catalyst Monitor"},
                    ]
                )
            return "https://github.com/NELP00/daily-market-monitors/issues/17\n"

        open_issues = load_open_issues_map({}, check_output=fake_check_output)
        self.assertEqual(open_issues, {"NBIS Daily News & Catalyst Monitor": "4"})
        resolver = make_cached_issue_resolver(open_issues, check_output=fake_check_output)
        self.assertEqual(resolver("NBIS", "Nebius", {}), "4")
        self.assertEqual(resolver("BE", "Bloom Energy", {}), "17")
        self.assertEqual(resolver("BE", "Bloom Energy", {}), "17")
        self.assertEqual(len([c for c in gh_calls if c[:3] == ["gh", "issue", "list"]]), 1)
        self.assertEqual(len([c for c in gh_calls if c[:3] == ["gh", "issue", "create"]]), 1)

        with tempfile.TemporaryDirectory() as td:
            summary = Path(td) / "summary.md"
            digest_path = Path(td) / "nbis-digest.md"
            digest_path.write_text("digest body", encoding="utf-8")
            with mock.patch("scripts.ops.run_stocks_watchlist.Path", return_value=digest_path):
                issue_num = run_ticker_pipeline(
                    wl[0],
                    history_csv="data/stocks-history.csv",
                    repo="NELP00/daily-market-monitors",
                    summary_path=str(summary),
                    py_exe="python3",
                    base_env={"PATH": "/usr/bin"},
                    runner=fake_runner,
                    issue_resolver=lambda t, c, e: "42",
                    monitor_runner=fake_monitor,
                    publisher=fake_publisher,
                )
            self.assertEqual(issue_num, "42")
            self.assertEqual(monitor_calls, [("NBIS", "nbis-digest.md", "data/stocks-history.csv")])
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0][:4], ["gh", "issue", "comment", "42"])
            self.assertEqual(publish_calls, [("nbis", digest_path, 42, "NELP00/daily-market-monitors")])
            summary_txt = summary.read_text(encoding="utf-8")
            self.assertIn("**Daily Monitor Updated — NBIS**", summary_txt)
            self.assertIn("https://daily-market-monitors.cloud.run", summary_txt)
            self.assertNotIn("digest body", summary_txt)

            def failing_monitor(item: dict[str, object], *, out_file: str, history_csv: str, env: dict[str, str]) -> str:
                raise RuntimeError("monitor failed")

            with self.assertRaises(RuntimeError):
                run_ticker_pipeline(
                    wl[0],
                    history_csv="data/stocks-history.csv",
                    repo="NELP00/daily-market-monitors",
                    py_exe="python3",
                    base_env={},
                    runner=fake_runner,
                    issue_resolver=lambda t, c, e: "42",
                    monitor_runner=failing_monitor,
                    publisher=fake_publisher,
                )

    def test_svg_and_gpu_rent_jinja2_templates(self) -> None:
        self.assertEqual(svg_escape('A < B & "C"'), "A &lt; B &amp; &quot;C&quot;")
        doc = render_svg_document(100, 50, ['<text x="5" y="10">hi</text>'])
        self.assertIn('viewBox="0 0 100 50"', doc)
        self.assertIn('<rect width="100" height="50" rx="12" fill="#0f172a"/>', doc)
        self.assertIn('<text x="5" y="10">hi</text>', doc)
        self.assertIn("</svg>", doc)
        doc_custom = render_svg_document(
            120,
            60,
            ['<circle cx="10" cy="10" r="5"/>'],
            background=None,
            stroke="#334155",
            extra_attrs='role="img"',
        )
        self.assertIn('role="img"', doc_custom)
        self.assertNotIn("<rect", doc_custom)

        md = mgr.build_markdown(
            nebius={"B200": {"on_demand": 5.5}},
            coreweave={},
            gloom_index={"B200": {"latest": 6.0, "monthly": {"2025-12-01": 7.0}}},
            market_rows=[],
            history_rows=[],
            now_utc=dt.datetime(2026, 12, 28, 22, 20, tzinfo=dt.timezone.utc),
        )
        self.assertIn("## Cloud GPU Rental Pricing Briefing — 2026-12-29 06:20 HKT", md)
        self.assertIn("### Coverage Boundary — What Free Public Data Cannot Observe", md)
        self.assertIn("| **B200** | $7.00 (Dec '25) | **$6.00** | **-14.3%** | — | — | **-8.3%** |", md)

    def test_httpx_retry_and_max_bytes_and_webhook_with_respx(self) -> None:
        with respx.mock(assert_all_called=True) as mock_router:
            retry_route = mock_router.get("https://example.com/retry").mock(
                side_effect=[
                    httpx.Response(429, text="slow down"),
                    httpx.Response(503, text="busy"),
                    httpx.Response(200, content=b"ok-bytes"),
                ]
            )
            no_retry_route = mock_router.get("https://example.com/missing").mock(
                return_value=httpx.Response(404, text="nope")
            )
            big_route = mock_router.get("https://example.com/big").mock(
                return_value=httpx.Response(200, content=b"0123456789")
            )
            hook_route = mock_router.post("https://example.com/hook").mock(
                return_value=httpx.Response(204)
            )

            with httpx.Client() as client:
                self.assertEqual(
                    http_get_bytes("https://example.com/retry", retries=3, wait_max=0.0, client=client),
                    b"ok-bytes",
                )
                self.assertEqual(retry_route.call_count, 3)

                with self.assertRaises(httpx.HTTPStatusError):
                    http_get_bytes("https://example.com/missing", retries=3, wait_max=0.0, client=client)
                self.assertEqual(no_retry_route.call_count, 1)

                with self.assertRaises(ValueError):
                    http_get_bytes("https://example.com/big", max_bytes=5, retries=1, wait_max=0.0, client=client)
                self.assertEqual(big_route.call_count, 1)

                status = send_webhook("https://example.com/hook", "x" * 2000, max_chars=100, wait_max=0.0, client=client)
                self.assertEqual(status, 204)
                sent_body = json.loads(hook_route.calls[0].request.content.decode("utf-8"))
                self.assertTrue(sent_body["content"].endswith("\n...(truncated)"))
                self.assertEqual(sent_body["content"], sent_body["text"])

    def test_is_http_auth_or_blocked_and_run_parallel(self) -> None:
        def _status_err(code: int) -> httpx.HTTPStatusError:
            req = httpx.Request("GET", "https://example.com")
            return httpx.HTTPStatusError(f"HTTP {code}", request=req, response=httpx.Response(code, request=req))

        self.assertTrue(is_http_auth_or_blocked(_status_err(401)))
        self.assertTrue(is_http_auth_or_blocked(_status_err(403)))
        self.assertFalse(is_http_auth_or_blocked(_status_err(404)))
        self.assertFalse(is_http_auth_or_blocked(_status_err(429)))
        self.assertFalse(is_http_auth_or_blocked(_status_err(500)))
        self.assertTrue(is_http_auth_or_blocked(urllib.error.HTTPError("https://example.com", 403, "Forbidden", None, None)))  # type: ignore[arg-type]
        self.assertFalse(is_http_auth_or_blocked(urllib.error.HTTPError("https://example.com", 503, "Unavailable", None, None)))  # type: ignore[arg-type]
        self.assertFalse(is_http_auth_or_blocked(RuntimeError("boom")))

        self.assertEqual(run_parallel({}), {})
        self.assertEqual(run_parallel({"only": lambda: 7}, max_workers=4), {"only": 7})
        self.assertEqual(run_parallel({"a": lambda: 1, "b": lambda: 2}, max_workers=1), {"a": 1, "b": 2})

        def _delayed(val: str, delay: float) -> str:
            time.sleep(delay)
            return val

        ordered = run_parallel(
            {
                "slow": lambda: _delayed("first", 0.04),
                "fast": lambda: _delayed("second", 0.0),
                "mid": lambda: _delayed("third", 0.02),
            },
            max_workers=3,
        )
        self.assertEqual(list(ordered.keys()), ["slow", "fast", "mid"])
        self.assertEqual(ordered, {"slow": "first", "fast": "second", "mid": "third"})

        with self.assertRaises(KeyError):
            run_parallel({"ok": lambda: 1, "bad": lambda: (_ for _ in ()).throw(KeyError("missing"))}, max_workers=2)

        clients = run_parallel({f"c{i}": get_http_client for i in range(6)}, max_workers=6)
        first_client = clients["c0"]
        self.assertTrue(all(c is first_client for c in clients.values()))

    def test_run_daily_dag_orchestrator(self) -> None:
        self.assertEqual(len(resolve_waves("all")), 5)
        self.assertEqual(resolve_waves("ai-credit"), [("ai-credit",)])
        with self.assertRaises(ValueError):
            resolve_waves("nonexistent")

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            wl_path = root / "watchlist.json"
            wl_path.write_text(json.dumps([{"ticker": "NBIS", "companyName": "Nebius", "cik": "0001513845"}]), encoding="utf-8")
            summary = root / "summary.md"
            gh_list_calls = 0
            exec_order: list[str] = []
            published: list[tuple[str, int]] = []

            def fake_check_output(cmd: list[str], *, env: dict[str, str], text: bool) -> str:
                nonlocal gh_list_calls
                if cmd[:3] == ["gh", "issue", "list"]:
                    gh_list_calls += 1
                    return json.dumps(
                        [
                            {"number": 7, "title": "GPU Rental Pricing Daily Monitor"},
                            {"number": 6, "title": "FedWatch & US Rates Daily Monitor"},
                            {"number": 8, "title": "AI Credit Stress Daily Monitor"},
                            {"number": 9, "title": "Systematic Flows & Positioning Daily Monitor"},
                            {"number": 10, "title": "Cybersecurity Theme Daily Monitor"},
                            {"number": 11, "title": "NBIS Daily News & Catalyst Monitor"},
                        ]
                    )
                raise AssertionError(f"unexpected check_output: {cmd}")

            def fake_runner(cmd: list[str], *, env: dict[str, str], check: bool) -> None:
                if cmd[:3] == ["gh", "issue", "comment"]:
                    return
                script_name = Path(cmd[1]).stem
                if script_name == "monitor_ai_credit":
                    exec_order.append("ai-credit")
                    raise RuntimeError("boom in ai-credit")
                exec_order.append(script_name.removeprefix("monitor_").replace("_", "-"))

            def fake_monitor(item: dict[str, object], *, out_file: str, history_csv: str, env: dict[str, str]) -> str:
                exec_order.append(f"stocks:{str(item['ticker']).lower()}")
                return "nbis body"

            def fake_publisher(mon_id: str, input_path: Path, *, issue_number: int, repo: str) -> None:
                published.append((mon_id, issue_number))

            with mock.patch("scripts.ops.run_daily_dag.Path", return_value=root / "digest.md"), mock.patch(
                "scripts.ops.run_stocks_watchlist.Path", return_value=root / "digest.md"
            ):
                (root / "digest.md").write_text("digest", encoding="utf-8")
                results = run_dag(
                    only="all",
                    watchlist_path=wl_path,
                    history_csv=str(root / "stocks-history.csv"),
                    repo="NELP00/daily-market-monitors",
                    summary_path=str(summary),
                    base_env={"PATH": "/usr/bin"},
                    py_exe="python3",
                    runner=fake_runner,
                    check_output=fake_check_output,
                    monitor_runner=fake_monitor,
                    publisher=fake_publisher,
                )

            self.assertEqual(gh_list_calls, 1)
            self.assertEqual(set(exec_order[:2]), {"gpu-rent", "fedwatch"})
            self.assertEqual(exec_order[2:], ["ai-credit", "positioning", "cybersecurity", "stocks:nbis"])
            by_id = {r.monitor_id: r for r in results}
            self.assertTrue(by_id["gpu-rent"].ok)
            self.assertFalse(by_id["ai-credit"].ok)
            self.assertTrue(by_id["positioning"].ok)
            self.assertTrue(by_id["cybersecurity"].ok)
            self.assertTrue(by_id["stocks:nbis"].ok)
            self.assertEqual(len(published), 5)
            self.assertNotIn(("ai-credit", 8), published)
            self.assertIn(("stocks:nbis", 11) if False else ("nbis", 11), published)
            self.assertEqual(summary.read_text(encoding="utf-8").count("Daily Monitor Updated"), 5)

            with mock.patch("scripts.ops.run_daily_dag.run_dag", return_value=results):
                self.assertEqual(dag_main(["--only", "all"]), 1)
            with mock.patch("scripts.ops.run_daily_dag.run_dag", return_value=[by_id["gpu-rent"]]):
                self.assertEqual(dag_main(["--only", "gpu-rent"]), 0)

    def test_evaluate_hysteresis(self) -> None:
        # 1. fast_derisk always wins at T+0
        res_fast = evaluate_hysteresis([("2026-12-28", 4, 5.0)], 0, -10.0, fast_derisk=True)
        self.assertEqual(res_fast["effective_rank"], 0)
        self.assertTrue(res_fast["confirmed"])
        self.assertTrue(res_fast["freeze_adds"])
        self.assertEqual(res_fast["status"], "FAST DE-RISK (T+0)")

        # 2. Initial (no prior history)
        res_init = evaluate_hysteresis([], 2, 0.0)
        self.assertEqual(res_init["effective_rank"], 2)
        self.assertTrue(res_init["confirmed"])
        self.assertFalse(res_init["freeze_adds"])
        self.assertEqual(res_init["status"], "INITIAL (no prior history)")

        # 3. Pending downgrade freezes adds T+0 and holds prior effective rank; 2nd session confirms
        res_dg1 = evaluate_hysteresis([("2026-12-28", 3, 2.0)], 2, 1.0, confirm_sessions=2)
        self.assertEqual(res_dg1["effective_rank"], 3)
        self.assertFalse(res_dg1["confirmed"])
        self.assertTrue(res_dg1["freeze_adds"])
        self.assertIn("PENDING DOWNGRADE (1/2", res_dg1["status"])

        res_dg2 = evaluate_hysteresis([("2026-12-27", 3, 2.0), ("2026-12-28", 1, -4.0)], 2, -1.0, confirm_sessions=2)
        # Confirmed downgrade (2 consecutive sessions below rank 3)
        self.assertEqual(res_dg2["effective_rank"], 2)
        self.assertTrue(res_dg2["confirmed"])
        self.assertTrue(res_dg2["freeze_adds"])
        self.assertIn("CONFIRMED DOWNGRADE (2/2", res_dg2["status"])

        res_dg_day2 = evaluate_hysteresis([("2026-12-27", 3, 2.0), ("2026-12-28", 2, -1.0)], 2, -1.0, confirm_sessions=2)
        self.assertEqual(res_dg_day2["effective_rank"], 2)
        self.assertTrue(res_dg_day2["confirmed"])
        self.assertTrue(res_dg_day2["freeze_adds"])
        self.assertIn("CONFIRMED DOWNGRADE (2/2", res_dg_day2["status"])

        # Confirmed downgrade via streak >= confirm_sessions (prior already <= current_rank)
        res_dg_conf = evaluate_hysteresis([("2026-12-28", 3, 2.0)], 2, 1.0, confirm_sessions=1)
        self.assertEqual(res_dg_conf["effective_rank"], 2)
        self.assertTrue(res_dg_conf["confirmed"])
        self.assertTrue(res_dg_conf["freeze_adds"])
        self.assertIn("CONFIRMED DOWNGRADE", res_dg_conf["status"])

        # 4. Upgrade deadband & confirmation
        res_up_db_fail = evaluate_hysteresis(
            [("2026-12-27", 1, -4.0), ("2026-12-28", 2, -2.0)],
            2,
            -2.0,
            band_cutoff=-2.0,
            confirm_sessions=2,
        )
        # Day 2 at band cutoff (0pt buffer) stays unconfirmed pending >=1pt deadband
        self.assertEqual(res_up_db_fail["effective_rank"], 1)
        self.assertFalse(res_up_db_fail["confirmed"])
        self.assertEqual(res_up_db_fail["streak"], 2)
        self.assertIn("needs >=1pt buffer", res_up_db_fail["status"])

        res_up_db_pass = evaluate_hysteresis(
            [("2026-12-27", 1, -4.0), ("2026-12-28", 2, -1.5)],
            2,
            -1.0,
            band_cutoff=-2.0,
            confirm_sessions=2,
        )
        self.assertEqual(res_up_db_pass["effective_rank"], 2)
        self.assertTrue(res_up_db_pass["confirmed"])
        self.assertFalse(res_up_db_pass["freeze_adds"])
        self.assertIn("CONFIRMED UPGRADE (2/2 sessions)", res_up_db_pass["status"])

        # 1-day unconfirmed spike reverting to baseline stays CONFIRMED (no phantom downgrade)
        res_revert = evaluate_hysteresis(
            [("2026-12-27", 2, 0.0), ("2026-12-28", 3, 2.5)],
            2,
            0.0,
            band_cutoffs={3: 2.0, 2: -2.0},
            confirm_sessions=2,
        )
        self.assertEqual(res_revert["effective_rank"], 2)
        self.assertTrue(res_revert["confirmed"])
        self.assertFalse(res_revert["freeze_adds"])
        self.assertEqual(res_revert["status"], "CONFIRMED (1 session)")

        # Following reverted spike, next baseline session counts consecutive streak = 2 (not 3)
        res_revert_streak = evaluate_hysteresis(
            [("2026-12-26", 2, 0.0), ("2026-12-27", 3, 2.5), ("2026-12-28", 2, 0.0)],
            2,
            0.0,
            band_cutoffs={3: 2.0, 2: -2.0},
            confirm_sessions=2,
        )
        self.assertEqual(res_revert_streak["streak"], 2)
        self.assertEqual(res_revert_streak["status"], "CONFIRMED (2 sessions)")

        # fast_derisk blocks upgrades instead of accelerating them
        res_fast_up = evaluate_hysteresis(
            [("2026-12-28", 0, -8.0)],
            1,
            -5.0,
            fast_derisk=True,
            confirm_sessions=2,
        )
        self.assertEqual(res_fast_up["effective_rank"], 0)
        self.assertFalse(res_fast_up["confirmed"])
        self.assertTrue(res_fast_up["freeze_adds"])
        self.assertIn("PENDING UPGRADE", res_fast_up["status"])

        res_up_needs_buf = evaluate_hysteresis(
            [("2026-12-28", 1, -4.0)],
            2,
            -1.5,
            band_cutoff=-2.0,
            confirm_sessions=1,
        )
        self.assertEqual(res_up_needs_buf["effective_rank"], 1)
        self.assertFalse(res_up_needs_buf["confirmed"])
        self.assertIn("needs >=1pt buffer", res_up_needs_buf["status"])

        res_up_ok = evaluate_hysteresis(
            [("2026-12-28", 1, -4.0)],
            2,
            -1.0,
            band_cutoff=-2.0,
            confirm_sessions=1,
        )
        self.assertEqual(res_up_ok["effective_rank"], 2)
        self.assertTrue(res_up_ok["confirmed"])
        self.assertIn("CONFIRMED UPGRADE", res_up_ok["status"])

        # 5. Same band streak
        res_same = evaluate_hysteresis([("2026-12-26", 3, 2.0), ("2026-12-27", 2, 0.0), ("2026-12-28", 2, 0.5)], 2, 0.2)
        self.assertEqual(res_same["streak"], 3)
        self.assertEqual(res_same["status"], "CONFIRMED (3 sessions)")

    def test_tauric_rate_limit_429_cache_and_streamed_error(self) -> None:
        # 1. Streamed httpx error reads body before raise_for_status (no ResponseNotRead) and does not retry 404
        calls_404 = 0

        def _handler_404(request: httpx.Request) -> httpx.Response:
            nonlocal calls_404
            calls_404 += 1
            return httpx.Response(
                404,
                headers={"X-Ratelimit-Limit": "60", "X-Ratelimit-Remaining": "59", "X-Ratelimit-Reset": "60"},
                stream=httpx.ByteStream(b'{"error":{"code":"not_published","retry":"never"}}'),
            )

        with tempfile.TemporaryDirectory() as td:
            rate_path = Path(td) / "rate.json"
            cache_dir = Path(td) / "cache"
            with httpx.Client(transport=httpx.MockTransport(_handler_404)) as client:
                with self.assertRaises(httpx.HTTPStatusError) as cm_http:
                    http_get_bytes("https://api.tauric.ai/v1/securities/EROC/digest", retries=2, wait_max=0.0, client=client)
                self.assertEqual(parse_tauric_http_error(cm_http.exception), ("not_published", False))

                with self.assertRaises(httpx.HTTPStatusError) as cm_tauric:
                    tauric_http_get(
                        "/v1/securities/EROC/digest",
                        "dummy-key",
                        retries=3,
                        client=client,
                        rate_state_path=rate_path,
                        cache_dir=cache_dir,
                        cache_ttl_sec=900.0,
                    )
                self.assertEqual(parse_tauric_http_error(cm_tauric.exception), ("not_published", False))
            self.assertEqual(calls_404, 2)
            # 404 responses must never be cached
            self.assertEqual(list(cache_dir.glob("*.bin")), [])

            # 2. Sliding-window rate limiter paces once max_calls reached and sleeps until oldest expiry
            reset_tauric_rate_state(rate_path)
            clock = [1000.0]
            sleeps: list[float] = []

            def _now() -> float:
                return clock[0]

            def _sleep(sec: float) -> None:
                sleeps.append(sec)
                clock[0] += sec

            ok_calls = 0

            def _handler_ok(request: httpx.Request) -> httpx.Response:
                nonlocal ok_calls
                ok_calls += 1
                return httpx.Response(
                    200,
                    headers={"X-Ratelimit-Limit": "60", "X-Ratelimit-Remaining": str(60 - ok_calls)},
                    content=json.dumps({"n": ok_calls}).encode("utf-8"),
                )

            with httpx.Client(transport=httpx.MockTransport(_handler_ok)) as client:
                for idx in range(3):
                    tauric_http_get(
                        f"/v1/securities/T{idx}/research",
                        "dummy-key",
                        client=client,
                        rate_limit_max_calls=2,
                        rate_limit_window_sec=60.0,
                        rate_state_path=rate_path,
                        cache_dir=cache_dir,
                        cache_ttl_sec=0.0,
                        now_fn=_now,
                        sleep_fn=_sleep,
                    )
                    clock[0] += 1.0
            self.assertEqual(ok_calls, 3)
            self.assertEqual(len(sleeps), 1)
            self.assertGreaterEqual(sleeps[0], 58.0)

            # 3. HTTP 429 with Retry-After cools down and succeeds on retry
            reset_tauric_rate_state(rate_path)
            clock[0] = 2000.0
            sleeps.clear()
            attempt_429 = 0

            def _handler_429(request: httpx.Request) -> httpx.Response:
                nonlocal attempt_429
                attempt_429 += 1
                if attempt_429 == 1:
                    return httpx.Response(
                        429,
                        headers={"Retry-After": "7", "X-Ratelimit-Limit": "60", "X-Ratelimit-Remaining": "0"},
                        stream=httpx.ByteStream(b'{"error":{"code":"rate_limited","retry":"later"}}'),
                    )
                return httpx.Response(
                    200,
                    headers={"X-Ratelimit-Limit": "60", "X-Ratelimit-Remaining": "59"},
                    content=b'{"ok":true}',
                )

            with httpx.Client(transport=httpx.MockTransport(_handler_429)) as client:
                raw = tauric_http_get(
                    "/v1/securities/NVDA/research",
                    "dummy-key",
                    retries=3,
                    client=client,
                    rate_state_path=rate_path,
                    cache_dir=cache_dir,
                    cache_ttl_sec=60.0,
                    now_fn=_now,
                    sleep_fn=_sleep,
                )
            self.assertEqual(raw, b'{"ok":true}')
            self.assertEqual(attempt_429, 2)
            self.assertEqual(len(sleeps), 1)
            self.assertAlmostEqual(sleeps[0], 7.5, places=1)

            # 4. Short-TTL response cache serves repeat path with 0 HTTP calls until TTL expires
            cache_hits_calls = 0

            def _handler_cache(request: httpx.Request) -> httpx.Response:
                nonlocal cache_hits_calls
                cache_hits_calls += 1
                return httpx.Response(200, content=f'{{"call":{cache_hits_calls}}}'.encode("utf-8"))

            with httpx.Client(transport=httpx.MockTransport(_handler_cache)) as client:
                b1 = tauric_http_get(
                    "/v1/markets/credit/spreads",
                    "dummy-key",
                    client=client,
                    cache_dir=cache_dir,
                    cache_ttl_sec=900.0,
                )
                b2 = tauric_http_get(
                    "/v1/markets/credit/spreads",
                    "dummy-key",
                    client=client,
                    cache_dir=cache_dir,
                    cache_ttl_sec=900.0,
                )
                # Expire cache by passing a future clock
                future_t = time.time() + 1200.0
                b3 = tauric_http_get(
                    "/v1/markets/credit/spreads",
                    "dummy-key",
                    client=client,
                    cache_dir=cache_dir,
                    cache_ttl_sec=900.0,
                    now_fn=lambda: future_t,
                )
            self.assertEqual(b1, b'{"call":1}')
            self.assertEqual(b2, b'{"call":1}')
            self.assertEqual(b3, b'{"call":2}')
            self.assertEqual(cache_hits_calls, 2)

    def test_tauric_canonical_neg_cache_post_and_telemetry(self) -> None:
        self.assertEqual(TAURIC_DEFAULT_CACHE_TTL_SEC, 1800.0)
        self.assertEqual(
            canonicalize_tauric_cache_key("/v1/securities/SPY/history?limit=260&interval=1d"),
            canonicalize_tauric_cache_key("/v1/securities/SPY/history?interval=1d&limit=260"),
        )

        with tempfile.TemporaryDirectory() as td:
            rate_path = Path(td) / "rate.json"
            cache_dir = Path(td) / "cache"
            reset_tauric_rate_state(rate_path)

            # 1. Reordered query params hit the same positive cache entry (1 HTTP call total)
            get_calls = 0

            def _handler_canonical(request: httpx.Request) -> httpx.Response:
                nonlocal get_calls
                get_calls += 1
                return httpx.Response(
                    200,
                    headers={"X-Ratelimit-Limit": "60", "X-Ratelimit-Remaining": "59", "X-Quota-Remaining": "2950", "X-Quota-Limit": "3000"},
                    content=b'{"bars":260}',
                )

            with httpx.Client(transport=httpx.MockTransport(_handler_canonical)) as client:
                r1 = tauric_http_get(
                    "/v1/securities/SPY/history?interval=1d&limit=260",
                    "dummy-key",
                    client=client,
                    rate_state_path=rate_path,
                    cache_dir=cache_dir,
                )
                r2 = tauric_http_get(
                    "/v1/securities/SPY/history?limit=260&interval=1d",
                    "dummy-key",
                    client=client,
                    rate_state_path=rate_path,
                    cache_dir=cache_dir,
                )
            self.assertEqual(r1, b'{"bars":260}')
            self.assertEqual(r2, b'{"bars":260}')
            self.assertEqual(get_calls, 1)

            # 2. Terminal 404 (retry=='never') is negative-cached; retry=='later' 404 is NOT cached
            neg_calls: dict[str, int] = {"never": 0, "later": 0}

            def _handler_404(request: httpx.Request) -> httpx.Response:
                if "EROC" in request.url.path:
                    neg_calls["never"] += 1
                    return httpx.Response(
                        404,
                        headers={"X-Ratelimit-Limit": "60", "X-Ratelimit-Remaining": "58"},
                        stream=httpx.ByteStream(b'{"error":{"code":"not_published","retry":"never"}}'),
                    )
                neg_calls["later"] += 1
                return httpx.Response(
                    404,
                    headers={"X-Ratelimit-Limit": "60", "X-Ratelimit-Remaining": "57"},
                    stream=httpx.ByteStream(b'{"error":{"code":"not_available_yet","retry":"later"}}'),
                )

            with httpx.Client(transport=httpx.MockTransport(_handler_404)) as client:
                with self.assertRaises(httpx.HTTPStatusError) as e1:
                    tauric_http_get("/v1/securities/EROC/digest", "k", client=client, rate_state_path=rate_path, cache_dir=cache_dir)
                with self.assertRaises(httpx.HTTPStatusError) as e2:
                    tauric_http_get("/v1/securities/EROC/digest", "k", client=client, rate_state_path=rate_path, cache_dir=cache_dir)
                self.assertEqual(parse_tauric_http_error(e1.exception), ("not_published", False))
                self.assertEqual(parse_tauric_http_error(e2.exception), ("not_published", False))

                with self.assertRaises(httpx.HTTPStatusError):
                    tauric_http_get("/v1/securities/TEMP/digest", "k", client=client, rate_state_path=rate_path, cache_dir=cache_dir)
                with self.assertRaises(httpx.HTTPStatusError):
                    tauric_http_get("/v1/securities/TEMP/digest", "k", client=client, rate_state_path=rate_path, cache_dir=cache_dir)

            self.assertEqual(neg_calls["never"], 1)
            self.assertEqual(neg_calls["later"], 2)

            # 3. tauric_http_post sends JSON body, never caches, shares rate limiter & telemetry
            post_calls = 0
            seen_payloads: list[dict] = []

            def _handler_post(request: httpx.Request) -> httpx.Response:
                nonlocal post_calls
                post_calls += 1
                self.assertEqual(request.method, "POST")
                self.assertEqual(request.headers.get("Content-Type"), "application/json")
                seen_payloads.append(json.loads(request.content.decode("utf-8")))
                return httpx.Response(
                    200,
                    headers={"X-Ratelimit-Limit": "60", "X-Ratelimit-Remaining": "55", "X-Quota-Remaining": "2945", "X-Quota-Limit": "3000"},
                    content=b'{"data":[{"symbol":"NVDA"}]}',
                )

            with httpx.Client(transport=httpx.MockTransport(_handler_post)) as client:
                p1 = tauric_http_post("/v1/quotes", "k", {"symbols": ["NVDA", "AVGO"]}, client=client, rate_state_path=rate_path)
                p2 = tauric_http_post("/v1/quotes", "k", {"symbols": ["NVDA", "AVGO"]}, client=client, rate_state_path=rate_path)
            self.assertEqual(p1, b'{"data":[{"symbol":"NVDA"}]}')
            self.assertEqual(p2, b'{"data":[{"symbol":"NVDA"}]}')
            self.assertEqual(post_calls, 2)
            self.assertEqual(seen_payloads[0], {"symbols": ["NVDA", "AVGO"]})

            # 4. Telemetry counts & format_tauric_run_stats, plus reset_tauric_run_stats preserving timestamps
            stats = get_tauric_run_stats(rate_path)
            self.assertEqual(stats["live_ok"], 3)          # 1 GET + 2 POST
            self.assertEqual(stats["cache_hits"], 1)       # reordered SPY GET
            self.assertEqual(stats["live_404"], 3)         # 1 EROC + 2 TEMP
            self.assertEqual(stats["neg_cache_hits"], 1)   # cached EROC 404
            self.assertEqual(stats["quota_remaining"], 2945)
            self.assertEqual(stats["quota_limit"], 3000)

            summary_line = format_tauric_run_stats(stats)
            self.assertIn("live_ok=3", summary_line)
            self.assertIn("live_404=3", summary_line)
            self.assertIn("cache_hits=1", summary_line)
            self.assertIn("neg_cache_hits=1", summary_line)
            self.assertIn("quota=2945/3000", summary_line)

            saved_ts_count = len(json.loads(rate_path.read_text(encoding="utf-8"))["timestamps"])
            self.assertEqual(saved_ts_count, 6)
            reset_tauric_run_stats(rate_path)
            after_reset = json.loads(rate_path.read_text(encoding="utf-8"))
            self.assertEqual(len(after_reset["timestamps"]), 6)
            self.assertEqual(get_tauric_run_stats(rate_path)["live_ok"], 0)
            self.assertEqual(format_tauric_run_stats(get_tauric_run_stats(rate_path)), "")

    def test_tauric_feeds_shared_adapters(self) -> None:
        # 1. fetch_tauric_ohlcv_series uses canonical limit=260 path, supports parse_fn & validates dict
        seen_ohlcv: list[str] = []

        def _get_ohlcv(path: str, api_key: str) -> bytes:
            seen_ohlcv.append(path)
            if "BAD" in path:
                return b"[1,2,3]"
            return b'{"data":[{"date":"2026-12-29","close":100.0}]}'

        raw_p = fetch_tauric_ohlcv_series("spy", "k", tauric_get=_get_ohlcv)
        self.assertEqual(raw_p["data"][0]["close"], 100.0)
        parsed_p = fetch_tauric_ohlcv_series(
            "SPY",
            "k",
            parse_fn=lambda p: {"n": len(p["data"])},
            tauric_get=_get_ohlcv,
        )
        self.assertEqual(parsed_p, {"n": 1})
        self.assertEqual(
            seen_ohlcv,
            [
                f"/v1/securities/SPY/history?interval=1d&limit={TAURIC_DEFAULT_OHLCV_LIMIT}",
                f"/v1/securities/SPY/history?interval=1d&limit={TAURIC_DEFAULT_OHLCV_LIMIT}",
            ],
        )
        with self.assertRaises(ValueError):
            fetch_tauric_ohlcv_series("BAD", "k", tauric_get=_get_ohlcv)

        # 2. extract_options_breakdown_totals prefers explicit total_payload, else sums exp_rows
        exp_rows = [
            {"expiry": "2026-12-30", "volume": {"call": 10, "put": 5}, "open_interest": {"call": 100, "put": 80}},
            {"expiry": "2027-01-02", "volume": {"call": 20, "put": 15}, "open_interest": {"call": 200, "put": 120}},
        ]
        self.assertEqual(extract_options_breakdown_totals(None, exp_rows), (50, 300, 200))
        explicit_tot = {"data": [{"volume": {"call": 90, "put": 10}, "open_interest": {"call": 500, "put": 400}}]}
        self.assertEqual(extract_options_breakdown_totals(explicit_tot, exp_rows), (100, 500, 400))

        # 3. fetch_tauric_options_bundle: unpaginated two_expiry, paginated two_expiry, and nearest w/ chain error hook
        with self.assertRaises(ValueError):
            fetch_tauric_options_bundle("SPY", "k", chain_mode="invalid", tauric_get=lambda p, k: b"{}")

        def _make_opt_getter(next_cursor: str | None, fail_chain: bool = False):
            paths: list[str] = []

            def _get(path: str, api_key: str) -> bytes:
                paths.append(path)
                if "by=expiry" in path:
                    body: dict[str, object] = {"data": exp_rows}
                    if next_cursor:
                        body["next_cursor"] = next_cursor
                    return json.dumps(body).encode("utf-8")
                if "by=strike" in path:
                    return b'{"data":[{"strike":100}]}'
                if path.endswith("/options/breakdown"):
                    return json.dumps(explicit_tot).encode("utf-8")
                if "/options?" in path:
                    if fail_chain:
                        raise RuntimeError("chain timeout")
                    return json.dumps({"path": path}).encode("utf-8")
                raise AssertionError(f"unexpected options path: {path}")

            return paths, _get

        p_unpag, g_unpag = _make_opt_getter(None)
        tot_u, _exp_u, _stk_u, ch_u = fetch_tauric_options_bundle("nvda", "k", chain_mode="two_expiry", tauric_get=g_unpag)
        self.assertIsNone(tot_u)
        self.assertEqual(len(ch_u), 2)
        self.assertEqual(len(p_unpag), 4)  # expiry + strike + 2 chains (no ungrouped total)
        self.assertFalse(any(p.endswith("/options/breakdown") for p in p_unpag))

        p_pag, g_pag = _make_opt_getter("cur-2")
        tot_p, _exp_p, _stk_p, ch_p = fetch_tauric_options_bundle("NVDA", "k", chain_mode="two_expiry", tauric_get=g_pag)
        self.assertEqual(tot_p, explicit_tot)
        self.assertEqual(len(ch_p), 2)
        self.assertEqual(len(p_pag), 5)  # adds ungrouped total fallback
        self.assertTrue(any(p.endswith("/options/breakdown") for p in p_pag))

        chain_errs: list[str] = []
        p_near, g_near = _make_opt_getter(None, fail_chain=True)
        tot_n, _exp_n, _stk_n, ch_n = fetch_tauric_options_bundle(
            "SPY",
            "k",
            chain_mode="nearest",
            chain_limit=60,
            tauric_get=g_near,
            on_chain_error=lambda exc, lbl: chain_errs.append(f"{lbl}:{exc}"),
        )
        self.assertIsNone(tot_n)
        self.assertEqual(ch_n, [None])
        self.assertEqual(chain_errs, ["nearest:chain timeout"])
        self.assertTrue(any("expiry=nearest&sort=moneyness&limit=60" in p for p in p_near))

        # 4. fetch_tauric_credit_ladder + OAS helpers
        obs_parsed = parse_tauric_oas_observations(
            {"data": [{"period": {"end": "2026-12-22"}, "value": 1.15}, {"period": {"end": "2026-12-29"}, "value": 1.21}]}
        )
        self.assertEqual(obs_parsed, {"2026-12-22": 115.0, "2026-12-29": 121.0})
        self.assertEqual(series_calendar_delta(obs_parsed, "2026-12-29", 5, 10, 7), 6.0)
        fresh_csv = {
            "2026-12-22": {"tauric_aa_oas_bp": "68", "tauric_bbb_oas_bp": "122", "tauric_b_oas_bp": "399", "tauric_ccc_oas_bp": "1341"},
            "2026-12-28": {"tauric_aa_oas_bp": "68", "tauric_bbb_oas_bp": "121", "tauric_b_oas_bp": "393", "tauric_ccc_oas_bp": "1339"},
        }
        self.assertTrue(history_has_recent_oas(fresh_csv, "2026-12-29"))
        self.assertFalse(history_has_recent_oas({"2026-12-22": fresh_csv["2026-12-22"]}, "2026-12-29"))

        credit_paths: list[str] = []
        obs_errs: list[str] = []

        def _get_credit(path: str, api_key: str, **kwargs: object) -> bytes:
            credit_paths.append(path)
            if path == "/v1/markets/credit/spreads":
                return b'{"ok":true}'
            if "oas.ccc" in path:
                raise RuntimeError("obs fail")
            return json.dumps(
                {"data": [{"period": {"end": "2026-12-22"}, "value": 1.0}, {"period": {"end": "2026-12-29"}, "value": 1.08}]}
            ).encode("utf-8")

        def _parse_credit(_payload: object) -> dict[str, object]:
            return {
                "date": "2026-12-29",
                "tiers_bp": {"AA": 68.0, "BBB": 121.0, "BB": 215.0, "B": 393.0, "CCC": 1339.0},
                "series_keys": {"AA": "oas.aa", "BBB": "oas.bbb", "BB": "oas.bb", "B": "oas.b", "CCC": "oas.ccc"},
            }

        c_nohist = fetch_tauric_credit_ladder("k", parse_fn=_parse_credit, fetch_history=False, tauric_get=_get_credit)
        self.assertNotIn("history_bp", c_nohist)
        self.assertEqual(credit_paths, ["/v1/markets/credit/spreads"])

        credit_paths.clear()
        c_skip = fetch_tauric_credit_ladder(
            "k", parse_fn=_parse_credit, fetch_history=True, existing_history=fresh_csv, tauric_get=_get_credit
        )
        self.assertTrue(c_skip["csv_covered"])
        self.assertEqual(c_skip["history_bp"], {})
        self.assertEqual(credit_paths, ["/v1/markets/credit/spreads"])

        credit_paths.clear()
        c_bf = fetch_tauric_credit_ladder(
            "k",
            parse_fn=_parse_credit,
            fetch_history=True,
            existing_history=None,
            tauric_get=_get_credit,
            on_obs_error=lambda lbl, slug, exc: obs_errs.append(f"{lbl}:{slug}:{exc}"),
        )
        self.assertFalse(c_bf["csv_covered"])
        self.assertEqual(len(credit_paths), 5)  # spreads + AA/BBB/B/CCC (never BB)
        self.assertFalse(any("/oas.bb/" in p for p in credit_paths))
        self.assertEqual(set(c_bf["history_bp"].keys()), {"AA", "BBB", "B"})
        self.assertEqual(c_bf["chg_1w_bp"]["BBB"], 8.0)
        self.assertEqual(obs_errs, ["CCC:oas.ccc:obs fail"])

        # 5. fetch_tauric_security_enrichment supports subset include, dedup, single-key, error capture & rejects unknown
        enr_paths: list[str] = []

        def _get_enr(path: str, api_key: str) -> bytes:
            enr_paths.append(path)
            if path.endswith("/analyst"):
                raise RuntimeError("boom")
            return json.dumps({"path": path}).encode("utf-8")

        enr = fetch_tauric_security_enrichment(
            "nvda", "k", include=("digest", "analyst", "digest"), tauric_get=_get_enr
        )
        self.assertEqual(set(enr.keys()), {"digest", "analyst"})
        self.assertEqual(len(enr_paths), 2)
        self.assertEqual(enr["digest"][0], {"path": "/v1/securities/NVDA/digest"})
        self.assertIsNone(enr["digest"][1])
        self.assertIsNone(enr["analyst"][0])
        self.assertIsInstance(enr["analyst"][1], RuntimeError)

        enr_one = fetch_tauric_security_enrichment("nvda", "k", include=("calendar",), tauric_get=_get_enr)
        self.assertEqual(enr_one["calendar"][0], {"path": "/v1/securities/NVDA/calendar"})
        self.assertEqual(fetch_tauric_security_enrichment("nvda", "k", include=(), tauric_get=_get_enr), {})
        with self.assertRaises(ValueError):
            fetch_tauric_security_enrichment("nvda", "k", include=("unknown",), tauric_get=_get_enr)

    def test_protocols_and_hysteresis_replay(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            limiter = FileBackedTauricRateLimiter(root / "rl.json")
            cache = FileTauricCache(root / "cache")
            tracker = GitHubIssueTracker({})
            macro_stage = MacroMonitorStage(MACRO_SPECS["gpu-rent"])
            stocks_stage = StocksWatchlistStage(root / "watchlist.json", str(root / "h.csv"), "")
            self.assertIsInstance(limiter, TauricRateLimiter)
            self.assertIsInstance(cache, TauricResponseCache)
            self.assertIsInstance(tracker, IssueTracker)
            self.assertIsInstance(macro_stage, MonitorStage)
            self.assertIsInstance(stocks_stage, MonitorStage)

        policy = HysteresisPolicy(
            directive_col="directive",
            score_col="score",
            band_cutoffs={3: 2.0, 2: 0.0, 1: -2.0},
            date_cols=("date", "market_date"),
            confirm_sessions=2,
            freeze_suffix=" (hold adds)",
            unavailable_note="`FAST DE-RISK (T+0)` (unavailable)",
        )
        rank_fn = lambda d: {"ON": 3, "NEUTRAL": 2, "DEF": 1}.get(d)  # noqa: E731

        # Empty history returns ""
        self.assertEqual(
            replay_hysteresis_note(
                [],
                session_date="2026-12-29",
                current_directive="ON",
                current_score=4.0,
                rank_fn=rank_fn,
                policy=policy,
            ),
            "",
        )
        # Confirmed steady state
        rows_steady = [
            {"date": "2026-12-25", "directive": "ON", "score": "4"},
            {"market_date": "2026-12-28", "directive": "ON", "score": "4"},
        ]
        self.assertIn(
            "CONFIRMED (3 sessions)",
            replay_hysteresis_note(
                rows_steady,
                session_date="2026-12-29",
                current_directive="ON",
                current_score=4.0,
                rank_fn=rank_fn,
                policy=policy,
            ),
        )
        # Pending upgrade freezes/holds prior cap (no freeze_adds on pending upgrade)
        rows_def = [
            {"date": "2026-12-25", "directive": "NEUTRAL", "score": "0.5"},
            {"date": "2026-12-28", "directive": "NEUTRAL", "score": "0.5"},
        ]
        self.assertIn(
            "PENDING UPGRADE",
            replay_hysteresis_note(
                rows_def,
                session_date="2026-12-29",
                current_directive="ON",
                current_score=4.0,
                rank_fn=rank_fn,
                policy=policy,
            ),
        )
        # Fast de-risk with freeze suffix and suppressed suffix
        dr_note = replay_hysteresis_note(
            rows_steady,
            session_date="2026-12-29",
            current_directive="DEF",
            current_score=-4.0,
            rank_fn=rank_fn,
            policy=policy,
            fast_derisk=True,
        )
        self.assertEqual(dr_note, "`FAST DE-RISK (T+0)` (hold adds)")
        self.assertEqual(
            replay_hysteresis_note(
                rows_steady,
                session_date="2026-12-29",
                current_directive="DEF",
                current_score=-4.0,
                rank_fn=rank_fn,
                policy=policy,
                fast_derisk=True,
                suppress_freeze_suffix=True,
            ),
            "`FAST DE-RISK (T+0)`",
        )
        # Unavailable directive falls back to unavailable_note
        self.assertEqual(
            replay_hysteresis_note(
                rows_steady,
                session_date="2026-12-29",
                current_directive="UNKNOWN",
                current_score=None,
                rank_fn=rank_fn,
                policy=policy,
                unavailable=True,
            ),
            "`FAST DE-RISK (T+0)` (unavailable)",
        )

    def test_concurrency_collect_feeds_parallel(self) -> None:
        def _slow(fs: dict[str, dict[str, object]]) -> str:
            time.sleep(0.02)
            fs["slow_feed"] = {"status": "ok"}
            return "slow"

        def _fast(fs: dict[str, dict[str, object]]) -> str:
            fs["fast_feed"] = {"status": "ok"}
            return "fast"

        vals, merged = collect_feeds_parallel({"first": _slow, "second": _fast}, max_workers=2)
        self.assertEqual(list(vals.keys()), ["first", "second"])
        self.assertEqual(vals, {"first": "slow", "second": "fast"})
        self.assertEqual(list(merged.keys()), ["slow_feed", "fast_feed"])

    def test_tauric_client_dip_injection(self) -> None:
        class _StubLimiter:
            def __init__(self) -> None:
                self.acquires = 0
                self.stats: dict[str, int] = {}

            def acquire(self, **kwargs: object) -> float:
                self.acquires += 1
                return 0.0

            def record_feedback(self, headers: object, **kwargs: object) -> float:
                return 0.0

            def record_stat(self, *, counter: str = "", delta: int = 1, **kwargs: object) -> None:
                if counter:
                    self.stats[counter] = self.stats.get(counter, 0) + delta

            def get_stats(self) -> dict[str, object]:
                return dict(self.stats)

            def reset_stats(self) -> None:
                self.stats.clear()

            def reset_all(self) -> None:
                self.stats.clear()

        class _StubCache:
            def __init__(self) -> None:
                self.pos: dict[str, bytes] = {}
                self.neg: dict[str, tuple[int, bytes]] = {}

            def get_positive(self, path: str, **kwargs: object) -> bytes | None:
                return self.pos.get(path)

            def set_positive(self, path: str, data: bytes, **kwargs: object) -> None:
                self.pos[path] = data

            def get_negative(self, path: str, **kwargs: object) -> tuple[int, bytes] | None:
                return self.neg.get(path)

            def set_negative(self, path: str, status_code: int, raw_body: bytes, **kwargs: object) -> None:
                self.neg[path] = (status_code, raw_body)

        calls: list[tuple[str, str]] = []

        def _handler(request: httpx.Request) -> httpx.Response:
            calls.append((request.method, request.url.path))
            if request.url.path == "/v1/missing":
                return httpx.Response(
                    404,
                    json={"error": {"code": "not_found", "retry": "never"}},
                )
            return httpx.Response(200, json={"method": request.method, "path": request.url.path})

        stub_limiter = _StubLimiter()
        stub_cache = _StubCache()
        self.assertIsInstance(stub_limiter, TauricRateLimiter)
        self.assertIsInstance(stub_cache, TauricResponseCache)

        with httpx.Client(transport=httpx.MockTransport(_handler)) as client:
            tc = TauricClient(client=client, rate_limiter=stub_limiter, response_cache=stub_cache)
            get_cfg = TauricRequestConfig(method="GET", path="/v1/ok?b=2&a=1", api_key="k", cache_ttl_sec=60.0)
            body1 = tc.request(get_cfg)
            body2 = tc.request(get_cfg)
            self.assertEqual(body1, body2)
            self.assertEqual(stub_limiter.acquires, 1)
            self.assertEqual(stub_limiter.stats.get("cache_hits"), 1)

            miss_cfg = TauricRequestConfig(method="GET", path="/v1/missing", api_key="k", cache_ttl_sec=60.0)
            with self.assertRaises(httpx.HTTPStatusError):
                tc.request(miss_cfg)
            with self.assertRaises(httpx.HTTPStatusError):
                tc.request(miss_cfg)
            self.assertEqual(stub_limiter.stats.get("neg_cache_hits"), 1)

            post_cfg = TauricRequestConfig(method="POST", path="/v1/ok", api_key="k", json_body={"x": 1})
            tc.request(post_cfg)
            tc.request(post_cfg)
            self.assertEqual(sum(1 for m, _ in calls if m == "POST"), 2)

    def test_rss_finviz_csv_snapshot_and_monitor_io(self) -> None:
        # 1. RSS URL builder & parser
        url = build_google_news_rss_url("ORCL credit stress")
        self.assertIn("news.google.com/rss/search?", url)
        self.assertIn("ORCL+credit+stress", url)
        xml = (
            "<rss><channel>"
            "<item><title>Bond &amp; CDS Update - Reuters</title><link>https://example.com/1</link>"
            "<pubDate>Tue, 29 Dec 2026 12:00:00 +0000</pubDate><source>Reuters</source></item>"
            "<item><title>Bad Date Item</title><link>https://example.com/2</link>"
            "<pubDate>not-a-date</pubDate></item>"
            "</channel></rss>"
        )
        entries = parse_rss_feed(xml, default_source="Google News", strip_source_suffix=True, unescape_html=True)
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0].title, "Bond & CDS Update")
        self.assertEqual(entries[0].source, "Reuters")
        self.assertEqual(entries[0].published, dt.datetime(2026, 12, 29, 12, 0, tzinfo=dt.timezone.utc))
        self.assertEqual(entries[1].source, "Google News")
        self.assertIsNone(entries[1].published)

        # 2. Finviz multi-view merge, dash strip, fake sleep, on_error & 403 fail-fast
        sleeps: list[float] = []
        errs: list[str] = []
        html_v1 = (
            '<div role="row">'
            '<div data-column-id="ticker"><span>ORCL</span></div>'
            '<div data-column-id="price">180.00</div>'
            '<div data-column-id="change">-</div>'
            "</div>"
        )
        html_v2 = (
            '<div role="row">'
            '<div data-column-id="ticker"><span>ORCL</span></div>'
            '<div data-column-id="perfWeek">+2.50%</div>'
            '<div data-column-id="price">180.00</div>'
            "</div>"
        )
        data = fetch_finviz_screener_views(
            ["ORCL"],
            ["111", "141"],
            fetch_html=lambda u: html_v1 if "v=111" in u else html_v2,
            keep_keys=("price", "change", "perfWeek"),
            delay_sec=0.25,
            sleep_fn=sleeps.append,
            strip_dashes=True,
        )
        self.assertEqual(sleeps, [0.25])
        self.assertEqual(data["ORCL"], {"price": "180.00", "perfWeek": "+2.50%"})

        seen_views: list[str] = []

        def _blocked(u: str) -> str:
            seen_views.append(u)
            raise urllib.error.HTTPError(u, 403, "Forbidden", None, None)

        res_blk = fetch_finviz_screener_views(
            ["ORCL"],
            ["111", "141"],
            fetch_html=_blocked,
            sleep_fn=lambda _: None,
            stop_on_blocked=True,
            on_error=lambda v, e: errs.append(f"{v}:{type(e).__name__}"),
        )
        self.assertEqual(res_blk, {})
        self.assertEqual(len(seen_views), 1)
        self.assertEqual(errs, ["111:HTTPError"])

        # 3. CSV dated-row loader, prior value lookup, and snapshot staleness/fallback/WoW
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            missing = root / "missing.csv"
            self.assertEqual(load_dated_csv_rows(missing), ([], "missing"))
            self.assertTrue(load_latest_csv_snapshot(missing)["_meta"]["missing"])

            bad = root / "bad.csv"
            bad.write_text("date,val\nnot-a-date,1\n", encoding="utf-8")
            self.assertTrue(load_latest_csv_snapshot(bad)["_meta"]["missing"])

            good = root / "hist.csv"
            good.write_text(
                "date,cds,bond\n"
                "2026-12-22,100.0,150.0\n"
                "2026-12-27,104.0,155.0\n"
                "2026-12-29,110.0,\n",
                encoding="utf-8",
            )
            dated, err = load_dated_csv_rows(good)
            self.assertEqual(err, "")
            self.assertEqual(len(dated), 3)
            self.assertEqual(find_prior_csv_value(dated, dt.date(2026, 12, 29), "cds"), 100.0)

            snap = load_latest_csv_snapshot(
                good,
                ref_date=dt.date(2026, 12, 29),
                max_age_days=7,
                fallback_cols=("bond",),
                wow_cols=("cds",),
            )
            self.assertFalse(snap["_meta"]["stale"])
            self.assertEqual(snap["cds"], "110.0")
            self.assertEqual(snap["bond"], "155.0")
            self.assertEqual(snap["_meta"]["col_dates"]["bond"], "2026-12-27")
            self.assertEqual(snap["_meta"]["wow_deltas"]["cds"], 10.0)

            stale = load_latest_csv_snapshot(good, ref_date=dt.date(2027, 1, 20), max_age_days=7)
            self.assertTrue(stale["_meta"]["stale"])

            # 4. monitor_io output & webhook safety
            out_md = root / "report.md"
            emit_report_output("hello md", out_md)
            self.assertEqual(out_md.read_text(encoding="utf-8"), "hello md")
            stdout_buf = io.StringIO()
            with mock.patch("sys.stdout", stdout_buf):
                emit_report_output("stdout md", None)
            self.assertEqual(stdout_buf.getvalue(), "stdout md\n")

            sent: list[tuple[str, str]] = []
            self.assertFalse(dispatch_webhook_safe("  ", "body", sender=lambda u, m: sent.append((u, m))))
            self.assertTrue(dispatch_webhook_safe("https://hook", "body", sender=lambda u, m: sent.append((u, m))))
            self.assertEqual(sent, [("https://hook", "body")])
            err_buf = io.StringIO()
            with redirect_stderr(err_buf):
                ok = dispatch_webhook_safe(
                    "https://hook", "body", sender=lambda _u, _m: (_ for _ in ()).throw(RuntimeError("net down"))
                )
            self.assertFalse(ok)
            self.assertIn("Webhook delivery failed", err_buf.getvalue())

    def test_dag_custom_stage_ocp_and_github_issue_tracker(self) -> None:
        class _CustomStage:
            @property
            def stage_id(self) -> str:
                return "gpu-rent"

            def run(self, wave: int, ctx: object) -> list[MonitorRunResult]:
                return [MonitorRunResult("custom:gpu", wave, True, 0.01, issue_number="77")]

        custom = _CustomStage()
        self.assertIsInstance(custom, MonitorStage)
        results = run_dag(
            only="gpu-rent",
            base_env={"GITHUB_REPOSITORY": "NELP00/daily-market-monitors"},
            check_output=lambda *args, **kwargs: "[]",
            stages={"gpu-rent": custom},
        )
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].monitor_id, "custom:gpu")
        self.assertEqual(results[0].issue_number, "77")

        cmds: list[list[str]] = []
        tracker = GitHubIssueTracker(
            {"Existing": "12"},
            check_output=lambda cmd, **kwargs: (cmds.append(cmd) or "https://github.com/x/y/issues/42\n"),
            runner=lambda cmd, **kwargs: cmds.append(cmd),
        )
        self.assertEqual(tracker.resolve_or_create("Existing", "b", {}), "12")
        self.assertEqual(tracker.resolve_or_create("New One", "body", {}), "42")
        self.assertEqual(tracker.resolve_or_create("New One", "body", {}), "42")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            digest = root / "d.md"
            digest.write_text("# Digest", encoding="utf-8")
            tracker.comment("42", digest, {})
            summary = root / "summary.md"
            append_step_summary("", digest)
            append_step_summary(str(summary), root / "nonexistent.md")
            self.assertFalse(summary.exists())
            append_step_summary(str(summary), digest)
            self.assertEqual(summary.read_text(encoding="utf-8"), "# Digest\n")
        self.assertEqual(cmds[0][:3], ["gh", "issue", "create"])
        self.assertEqual(cmds[1][:4], ["gh", "issue", "comment", "42"])


if __name__ == "__main__":
    unittest.main()
