"""Unit tests for shared scripts/common helpers (httpx, tenacity, pydantic, bs4, jinja2)."""

from __future__ import annotations

import datetime as dt
import io
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path

import httpx
import respx
from pydantic import ValidationError

from scripts.common.csv_history import load_csv_by_date, parse_float, upsert_csv_rows
from scripts.common.feed_state import (
    classify_fetch_error,
    clean_text,
    format_feed_provenance_rows,
    make_feed_state,
    render_feed_provenance_markdown,
)
from scripts.common.html_parsers import (
    extract_finviz_snapshot_cells,
    extract_html_tables,
    extract_jsonld_scripts,
    extract_visible_text,
    parse_finviz_screener_html,
)
from scripts.common.http import close_http_client, http_get_bytes, send_webhook
from scripts.common.models import FeedState, GloomCdsSnapshot, ReportIndexEntry, WatchlistItem
from scripts.common.svg import render_svg_document, svg_escape
from scripts.common.tauric import parse_tauric_http_error
from scripts.monitors import monitor_gpu_rent as mgr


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

    def test_svg_and_gpu_rent_jinja2_templates(self) -> None:
        self.assertEqual(svg_escape('A < B & "C"'), "A &lt; B &amp; &quot;C&quot;")
        doc = render_svg_document(100, 50, ['<text x="5" y="10">hi</text>'])
        self.assertIn('viewBox="0 0 100 50"', doc)
        self.assertIn('<rect width="100" height="50" rx="12" fill="#0f172a"/>', doc)
        self.assertIn('<text x="5" y="10">hi</text>', doc)
        self.assertIn("</svg>", doc)

        md = mgr.build_markdown(
            nebius={"B200": {"on_demand": 5.5}},
            coreweave={},
            lambda_data={},
            runpod={},
            vast={},
            gloom_index={"B200": {"latest": 6.0, "monthly": {"2025-12-01": 7.0}}},
            gloom_overview=[],
            market_rows=[],
            news=[],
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


if __name__ == "__main__":
    unittest.main()
