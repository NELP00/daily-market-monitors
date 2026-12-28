#!/usr/bin/env python3
"""Unit tests for institutional watchlist v2 upgrades in scripts/monitor_stock.py."""

from __future__ import annotations

import datetime as dt
import io
import json
import sys
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import monitor_stock as ms


class TestInstitutionalStockMonitor(unittest.TestCase):
    def test_parse_human_number_and_ev_sales(self) -> None:
        self.assertAlmostEqual(ms._parse_human_number("36.41B") or 0.0, 36.41e9)
        self.assertAlmostEqual(ms._parse_human_number("259.60M") or 0.0, 259.6e6)
        self.assertIsNone(ms._parse_human_number("-"))
        self.assertEqual(
            ms.compute_ev_sales({"Enterprise Value": "36.41B", "Sales": "2.19B"}),
            "16.6x",
        )

    def test_sotp_catalyst_tag_matches_nbis_assets(self) -> None:
        sotp_pattern = dict(ms.CATALYST_RULES)["SOTP / ASSETS"]
        self.assertIsNotNone(sotp_pattern.search("ClickHouse valuation jumps in secondary sale"))
        self.assertIsNotNone(sotp_pattern.search("Avride expands autonomous robotaxi fleet"))
        self.assertIsNone(sotp_pattern.search("Standard quarterly conference call scheduled"))

    def test_earnings_label_execution_math_and_13d_fix(self) -> None:
        past_lbl, past_bin = ms.format_earnings_label("Nov 12 BMO", dt.date(2026, 12, 26))
        self.assertIn("past — awaiting next date", past_lbl)
        self.assertFalse(past_bin)

        soon_lbl, soon_bin = ms.format_earnings_label("Jan 07 AMC", dt.date(2026, 12, 26))
        self.assertIn("upcoming binary event", soon_lbl)
        self.assertTrue(soon_bin)

        em = ms.compute_execution_metrics(
            95.17,
            {"SMA50": "-21.58%", "SMA200": "-47.01%", "Volatility": "6.5% 8.5%", "ATR (14)": "8.40", "Target Price": "204.96"},
            {"iv_30d": "85.1%"},
        )
        self.assertAlmostEqual(em["dma50"], 95.17 / (1 - 0.2158), places=2)
        self.assertGreater(em["wk_move_usd"], 10.0)
        self.assertGreater(em["target_upside_pct"], 100.0)
        self.assertIn("iv_read", em)

        xml_13d = b"<edgarSubmission><reportingPersonName>Daniel Gilbert</reportingPersonName><classPercent>55.0</classPercent></edgarSubmission>"
        self.assertIn("active/control stake", ms.summarize_13g_xml(xml_13d, form="SCHEDULE 13D/A") or "")
        self.assertIn("passive stake", ms.summarize_13g_xml(xml_13d, form="SCHEDULE 13G") or "")

        rkt_excl = ms.TICKER_EXCLUDE_PATTERNS["RKT"]
        self.assertIsNotNone(rkt_excl.search("How Investors May Respond To Reckitt Benckiser Group (LSE:RKT)"))
        self.assertIsNone(rkt_excl.search("Rocket Companies (NYSE:RKT) Joins S&P 500"))

    def test_scorecard_flags_cluster_selling_and_macro(self) -> None:
        filings = [
            {"form": "4", "date": "2026-12-22", "description": "COO sold 100,000 shares"},
            {"form": "4", "date": "2026-12-22", "description": "GC sold 12,500 shares"},
            {"form": "4", "date": "2026-12-22", "description": "CFO disposed 125,000 shares"},
            {"form": "424B5", "date": "2026-12-18", "description": "Prospectus supplement offering"},
        ]
        trend, flags = ms.synthesize_stock_scorecard(
            "EROC",
            {"SMA50": "-10.0%", "SMA200": "-25.0%", "Short Float": "56.02%"},
            {"iv_30d": "116.9%"},
            filings,
            {"fedwatch": {"us10y": "5.04", "real_10y": "2.87"}, "positioning": {"regime": "FRAGILE / TRIGGER CLIFF"}},
            dt.date(2026, 12, 26),
        )
        self.assertEqual(trend, "DOWNTREND (<50D & <200D)")
        joined = " ".join(flags)
        self.assertIn("EXTREME SHORT CROWDING", joined)
        self.assertIn("CLUSTER INSIDER SELLING", joined)
        self.assertIn("MATERIAL DILUTION / OFFERING", joined)
        self.assertIn("REAL-RATE HEADWIND", joined)

    def test_tauric_digest_and_thesis_parsing_and_provenance(self) -> None:
        with self.assertRaises(ValueError):
            ms.parse_tauric_digest({"bad": True})
        with self.assertRaises(ValueError):
            ms.parse_tauric_thesis({"content": {}})

        # Unset key -> not_configured, retryable=False
        st_unset: dict[str, dict] = {}
        self.assertIsNone(ms.fetch_tauric_digest("NBIS", "", feed_states=st_unset))
        self.assertIsNone(ms.fetch_tauric_thesis("NBIS", "", feed_states=st_unset))
        self.assertEqual(st_unset["tauric_digest"]["status"], "unavailable")
        self.assertIn("not_configured", st_unset["tauric_digest"]["reason"])
        self.assertFalse(st_unset["tauric_digest"]["retryable"])
        self.assertFalse(st_unset["tauric_thesis"]["retryable"])

        # HTTP 404 not_published with retry=never (e.g., EROC) -> retryable=False
        st_404: dict[str, dict] = {}
        err_body = io.BytesIO(
            json.dumps({"error": {"code": "not_published", "retry": "never", "message": "No digest"}}).encode("utf-8")
        )
        err_404 = urllib.error.HTTPError("https://api.tauric.ai", 404, "Not Found", {}, err_body)
        with mock.patch.object(ms, "tauric_http_get", side_effect=err_404):
            self.assertIsNone(ms.fetch_tauric_digest("EROC", "dummy-key", feed_states=st_404))
        self.assertEqual(st_404["tauric_digest"]["reason"], "not_published")
        self.assertFalse(st_404["tauric_digest"]["retryable"])

        # HTTP 429 -> retryable=True
        st_429: dict[str, dict] = {}
        err_429 = urllib.error.HTTPError("https://api.tauric.ai", 429, "Too Many Requests", {}, io.BytesIO(b"{}"))
        with mock.patch.object(ms, "tauric_http_get", side_effect=err_429):
            self.assertIsNone(ms.fetch_tauric_thesis("NBIS", "dummy-key", feed_states=st_429))
        self.assertIn("rate_limited", st_429["tauric_thesis"]["reason"])
        self.assertTrue(st_429["tauric_thesis"]["retryable"])

        # Valid digest & thesis responses -> ok
        digest_bytes = json.dumps(
            {
                "digest_date": "2026-12-28",
                "generated_at": "2026-12-28T07:40:00Z",
                "content": {
                    "headline": "Cantor Fitzgerald cuts Nebius to Neutral on 2027 funding risk",
                    "bullets": [
                        {"text": "Downgraded from Overweight to Neutral.", "polarity": "negative", "event_type": "analyst_rating"},
                        {"text": "Backlog remains above $40B.", "polarity": "positive", "event_type": "other"},
                    ],
                    "watch_items": ["Whether Q4 revenue lands within guidance range."],
                },
            }
        ).encode("utf-8")
        thesis_bytes = json.dumps(
            {
                "revision": "rv_test",
                "generated_at": "2026-12-28T08:33:00Z",
                "content": {
                    "narrative": "Nebius is a high-growth neocloud balancing $40B+ backlog against 2027 capex funding.",
                    "drivers": [{"text": "Q3 revenue grew 571% YoY to $980.8M."}],
                    "risks": [{"text": "2027 capex plan of $40B-$45B requires significant external financing."}],
                    "catalysts": [{"text": "Q4 2026 earnings and Vineland delivery update."}],
                    "open_questions": [{"text": "How will 2027 capex be financed without heavy dilution?"}],
                },
            }
        ).encode("utf-8")

        st_ok: dict[str, dict] = {}
        with mock.patch.object(ms, "tauric_http_get", return_value=digest_bytes):
            digest = ms.fetch_tauric_digest("NBIS", "dummy-key", feed_states=st_ok)
        with mock.patch.object(ms, "tauric_http_get", return_value=thesis_bytes):
            thesis = ms.fetch_tauric_thesis("NBIS", "dummy-key", feed_states=st_ok)
        self.assertIsNotNone(digest)
        self.assertIsNotNone(thesis)
        self.assertEqual(st_ok["tauric_digest"]["status"], "ok")
        self.assertEqual(st_ok["tauric_thesis"]["status"], "ok")

    def test_build_markdown_includes_institutional_tearsheet(self) -> None:
        positioning = {
            "Price": "95.17",
            "Market Cap": "27.88B",
            "Enterprise Value": "36.41B",
            "Sales": "2.19B",
            "P/S": "12.73",
            "P/B": "2.27",
            "Forward P/E": "45.0",
            "Sales Q/Q": "185.0%",
            "Gross Margin": "62.0%",
            "Oper. Margin": "-18.0%",
            "Current Ratio": "3.20",
            "Cash/sh": "25.35",
            "Debt/Eq": "1.30",
            "Shs Outstand": "259.60M",
            "Shs Float": "243.83M",
            "52W High": "299.86 -68.26%",
            "SMA50": "-21.58%",
            "SMA200": "-47.01%",
            "Perf Week": "-7.01%",
            "Earnings": "Nov 12 BMO",
            "Short Float": "23.60%",
            "Target Price": "204.96",
            "Volatility": "6.5% 8.5%",
        }
        peers = [
            {
                "ticker": "CRWV",
                "name": "CoreWeave",
                "pos": {
                    "Price": "57.05",
                    "Market Cap": "32.13B",
                    "Enterprise Value": "92.76B",
                    "Sales": "9.89B",
                    "Sales Q/Q": "120.0%",
                    "Gross Margin": "58.0%",
                    "Debt/Eq": "16.45",
                    "Short Float": "26.67%",
                    "Perf Week": "10.54%",
                    "Perf Month": "33.90%",
                    "Perf YTD": "-20.33%",
                },
            }
        ]
        cross = {
            "gpu": {
                "date": "2026-12-26",
                "nebius_b300": "9.50",
                "settle_b300": "8.08",
                "coreweave_b300": "18.80",
            },
            "credit": {
                "date": "2026-12-24",
                "crwv_5y_bp": "1154.4",
                "crwv_bond_5y_bp": "1065.1",
                "orcl_5y_bp": "356.5",
                "hyperscaler_bond_5y_bp": "54.4",
            },
            "fedwatch": {"date": "2026-12-24", "us10y": "5.04", "real_10y": "2.87", "be_10y": "2.17", "regime": "REAL-RATE SHOCK (5%+ UST)"},
            "positioning": {"date": "2026-12-24", "regime": "FRAGILE / TRIGGER CLIFF", "vix": "14.82", "skew": "152.37", "cta_score": "-4"},
        }
        tauric_digest = {
            "digest_date": "2026-12-28",
            "generated_at": "2026-12-28T07:40:00Z",
            "headline": "Cantor Fitzgerald cuts Nebius to Neutral on 2027 funding risk",
            "bullets": [
                {"text": "Downgraded from Overweight to Neutral.", "polarity": "negative", "event_type": "analyst_rating"},
            ],
            "watch_items": ["Whether Q4 revenue lands within guidance range."],
        }
        tauric_thesis = {
            "revision": "rv_test",
            "generated_at": "2026-12-28T08:33:00Z",
            "narrative": "High-growth AI infrastructure provider balancing backlog against funding risk.",
            "drivers": ["$40B+ investment-grade backlog."],
            "risks": ["$40B-$45B 2027 capex financing requirements."],
            "catalysts": ["Q4 2026 earnings report."],
            "open_questions": ["Share issuance vs. asset-backed debt mix?"],
        }
        feed_states = {
            "tauric_digest": ms.make_feed_state("Tauric (`Security Digest`)", "ok", as_of="2026-12-28", detail="1 bullets"),
            "tauric_thesis": ms.make_feed_state("Tauric (`Live Thesis`)", "ok", as_of="2026-12-28", detail="1 drivers · 1 risks"),
        }
        md = ms.build_markdown(
            quote=None,
            positioning=positioning,
            options_flow={"iv_30d": "85.1%", "iv_rank": "14"},
            sentiment={},
            filings=[],
            news_items=[],
            now_utc=dt.datetime(2026, 12, 26, 10, 0, tzinfo=dt.timezone.utc),
            peer_comps=peers,
            cross_context=cross,
            tauric_digest=tauric_digest,
            tauric_thesis=tauric_thesis,
            feed_states=feed_states,
        )
        self.assertIn("**Setup Trend: `DOWNTREND (<50D & <200D)`**", md)
        self.assertIn("**PM Sizing Directive:", md)
        self.assertIn("**Valuation & EV**", md)
        self.assertIn("**Growth & Margins**", md)
        self.assertIn("**Execution & Risk Sizing**", md)
        self.assertIn("EV/Sales **16.6x**", md)
        self.assertIn("**Balance Sheet & Dilution**", md)
        self.assertIn("Cash/sh **$25.35** _(multi-class/Up-C:", md)
        self.assertNotIn("Est. Cash **~$6.58B**", md)
        self.assertIn("### Institutional Relative Value & Macro Read-Across", md)
        self.assertIn("| CRWV | $57.05 |", md)
        self.assertIn("GPU Pricing Power (2026-12-26)", md)
        self.assertIn("CRWV 5Y CDS **1,154.4 bp** [ELEVATED (1,000–1,300 bp)]", md)
        self.assertIn("Rates & Discount-Rate Backdrop", md)
        self.assertIn("Systematic Positioning Gate", md)
        self.assertIn("### Tauric AI Daily Digest & Thesis", md)
        self.assertIn("Cantor Fitzgerald cuts Nebius to Neutral", md)
        self.assertIn("`[analyst rating]`", md)
        self.assertIn("**Key Risks:**", md)
        self.assertIn("### Feed Provenance & Health", md)
        self.assertIn("Tauric (`Security Digest`) | `OK` | 2026-12-28", md)
        self.assertIn("Coverage Boundary — What Free Public Data Cannot Observe", md)

    def test_tauric_analyst_calendar_and_research_parsers_and_rendering(self):
        analyst_raw = {
            "recommendation": "buy",
            "target_mean_price": 218.2727,
            "target_median_price": 219.0,
            "target_low_price": 84.0,
            "target_high_price": 380.0,
            "number_of_analysts": 22,
            "ratings_total": 24,
            "strong_buy": 4,
            "buy": 12,
            "hold": 7,
            "sell": 1,
            "strong_sell": 0,
            "trailing_eps": -0.28,
            "forward_eps": -2.9063,
        }
        parsed_analyst = ms.parse_tauric_analyst(analyst_raw)
        self.assertEqual(parsed_analyst["recommendation"], "buy")
        self.assertAlmostEqual(parsed_analyst["target_mean"], 218.2727, places=4)
        self.assertEqual(parsed_analyst["strong_buy"], 4)
        self.assertEqual(parsed_analyst["buy"], 12)
        self.assertEqual(parsed_analyst["num_analysts"], 22)
        self.assertAlmostEqual(parsed_analyst["forward_eps"], -2.9063, places=4)

        cal_raw = {
            "earnings": {
                "earnings_date": "2027-02-11",
                "currency": "USD",
                "eps_estimate": -0.86,
                "revenue_estimate": 1204957290,
            }
        }
        parsed_cal = ms.parse_tauric_calendar(cal_raw)
        self.assertEqual(parsed_cal["earnings_date"], "2027-02-11")
        self.assertAlmostEqual(parsed_cal["eps_estimate"], -0.86)
        self.assertAlmostEqual(parsed_cal["revenue_estimate"], 1204957290.0)

        lbl_far, flag_far = ms.format_tauric_calendar_label(parsed_cal, dt.date(2026, 12, 28))
        self.assertFalse(flag_far)
        self.assertIn("**2027-02-11** _(in 45d)_", lbl_far)
        self.assertIn("Est. EPS **-$0.86**", lbl_far)
        self.assertIn("Est. Rev **$1.20B**", lbl_far)

        lbl_near, flag_near = ms.format_tauric_calendar_label(parsed_cal, dt.date(2027, 2, 1))
        self.assertTrue(flag_near)
        self.assertIn("upcoming binary event in 10d", lbl_near)

        res_raw = {
            "stance": "neutral",
            "prepared_for": "2026-12-28",
            "generated_at": "2026-12-28T10:47:37.887589Z",
        }
        parsed_res = ms.parse_tauric_research(res_raw)
        self.assertEqual(parsed_res["stance"], "neutral")
        self.assertEqual(parsed_res["prepared_for"], "2026-12-28")

        with self.assertRaises(ValueError):
            ms.parse_tauric_analyst({})
        with self.assertRaises(ValueError):
            ms.parse_tauric_calendar({"earnings": {}})
        with self.assertRaises(ValueError):
            ms.parse_tauric_research({"stance": ""})

        # Unset API key records explicit non-retryable provenance without crashing
        states: dict = {}
        self.assertIsNone(ms.fetch_tauric_analyst("NBIS", "", feed_states=states))
        self.assertIsNone(ms.fetch_tauric_calendar("NBIS", "", feed_states=states))
        self.assertIsNone(ms.fetch_tauric_research("NBIS", "", feed_states=states))
        for k in ("tauric_analyst", "tauric_calendar", "tauric_research"):
            self.assertEqual(states[k]["status"], "unavailable")
            self.assertFalse(states[k]["retryable"])
            self.assertIn("not_configured", states[k]["reason"])

        # Markdown rendering preserves web/server.js Mean Target regex contract
        md = ms.build_markdown(
            quote={"price": 100.0, "change_pct": 1.5, "change": 1.48},
            positioning={"Price": "100.00", "Earnings": "Nov 12 BMO", "Target Price": "150.00"},
            options_flow={},
            sentiment={},
            filings=[],
            news_items=[],
            now_utc=dt.datetime(2026, 12, 28, 10, 0, tzinfo=dt.timezone.utc),
            tauric_analyst=parsed_analyst,
            tauric_calendar=parsed_cal,
            tauric_research=parsed_res,
        )
        self.assertIn("**Earnings Calendar** | **2027-02-11** _(in 45d)_ · Est. EPS **-$0.86** · Est. Rev **$1.20B** _(Tauric)_", md)
        self.assertIn("**16 Buy** (4 SB / 12 B) / 7 Hold / 1 Sell (22 analysts · `BUY`)", md)
        self.assertIn("Mean Target **$218.27** (**+118.3%**) (Med $219.00 · Range $84.00–$380.00)", md)
        self.assertIn("Fwd EPS **-$2.91** (TTM -$0.28)", md)
        self.assertIn("> **Tauric Research Stance:** ⚪ `NEUTRAL` _(prepared 2026-12-28)_", md)
        self.assertIn("Tauric (`Analyst Consensus`) | `OK`", md)
        self.assertIn("Tauric (`Earnings Calendar`) | `OK`", md)
        self.assertIn("Tauric (`Research Stance`) | `OK` | 2026-12-28", md)

    def test_wave1_stock_config_cik_and_provenance(self) -> None:
        # INV-ARCH-1: Safe SEC_CIK normalization (never 0000000000)
        self.assertEqual(ms.normalize_sec_cik("1513845"), "0001513845")
        self.assertEqual(ms.normalize_sec_cik(""), "")
        self.assertEqual(ms.normalize_sec_cik("0"), "")
        self.assertEqual(ms.normalize_sec_cik("0000000000"), "")
        self.assertEqual(ms.normalize_sec_cik("INVALID"), "")

        states_cik: dict = {}
        with mock.patch.object(ms, "http_get", side_effect=AssertionError("should not call EDGAR for empty CIK")):
            self.assertEqual(ms.fetch_sec_filings_edgar("", feed_states=states_cik), [])
        self.assertEqual(states_cik["sec_filings"]["reason"], "cik_unconfigured")
        self.assertFalse(states_cik["sec_filings"]["retryable"])

        # INV-ARCH-2: No mutable global leakage when StockConfig is passed
        cfg = ms.StockConfig(ticker="RKT", company_name="Rocket Companies", sec_cik="", lookback_hours=24)
        md = ms.build_markdown(
            quote=None,
            positioning={"Price": "15.64", "SMA50": "5.0%", "SMA200": "8.0%"},
            options_flow={},
            sentiment={},
            filings=[],
            news_items=[],
            now_utc=dt.datetime(2026, 12, 28, 15, 0, tzinfo=dt.timezone.utc),
            config=cfg,
        )
        self.assertIn("## RKT Daily Briefing", md)
        self.assertIn("### SEC EDGAR Filings\n", md)
        self.assertNotIn("0000000000", md)
        self.assertIn("Last 24h", md)

        # INV-ARCH-3: Non-Tauric fetchers record real HTTP/timeout errors in feed_states
        err_states: dict = {}
        err_429 = urllib.error.HTTPError("https://finviz.com", 429, "Too Many Requests", {}, io.BytesIO(b""))
        with mock.patch.object(ms, "http_get", side_effect=err_429):
            self.assertEqual(ms.fetch_finviz_positioning("NBIS", feed_states=err_states), {})
        self.assertEqual(err_states["finviz_positioning"]["status"], "unavailable")
        self.assertIn("rate_limited", err_states["finviz_positioning"]["reason"])
        self.assertTrue(err_states["finviz_positioning"]["retryable"])

        with mock.patch.object(ms, "http_get", side_effect=TimeoutError("timed out")):
            self.assertEqual(ms.fetch_options_flow("NBIS", feed_states=err_states), {})
            self.assertEqual(ms.fetch_news("NBIS", dt.datetime(2026, 12, 28, 15, 0, tzinfo=dt.timezone.utc), api_key="", feed_states=err_states), [])
        self.assertEqual(err_states["optioncharts_flow"]["status"], "unavailable")
        self.assertIn("timeout", err_states["optioncharts_flow"]["reason"])
        self.assertEqual(err_states["news_feed"]["status"], "unavailable")
        self.assertTrue(err_states["news_feed"]["retryable"])

    def test_wave1_cross_monitor_row_coherence_staleness_and_v4_fields(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / "data"
            data_dir.mkdir()

            # INV-XM-1: ai-credit has blank bond cols on 2026-12-24 and populated values on 2026-12-23
            (data_dir / "ai-credit-history.csv").write_text(
                "date,orcl_5y_bp,crwv_5y_bp,crwv_bond_5y_bp,hyperscaler_bond_5y_bp\n"
                "2026-12-23,356.2,1154.4,1065.1,54.4\n"
                "2026-12-24,356.5,1154.4,,\n",
                encoding="utf-8",
            )
            # INV-XM-3: positioning has both legacy cta_score (-17) and canonical v4 cta_weighted_score (-7) + pm_score/pm_call
            (data_dir / "positioning-history.csv").write_text(
                "date,vix,skew,cta_score,cta_weighted_score,regime,pm_score,pm_call,move\n"
                "2026-12-24,14.82,152.37,-17,-7,FRAGILE / TRIGGER CLIFF,-11,MAX DEFENSIVE / DE-GROSS,82.73\n",
                encoding="utf-8",
            )
            # INV-XM-2: fedwatch is >7d stale (2026-12-10 vs ref 2026-12-28 = 18d)
            (data_dir / "fedwatch-history.csv").write_text(
                "date,us10y,real_10y,be_10y,regime\n"
                "2026-12-10,5.10,2.95,2.15,REAL-RATE SHOCK (5%+ UST)\n",
                encoding="utf-8",
            )
            (data_dir / "gpu-rent-history.csv").write_text(
                "date,nebius_b300,settle_b300,coreweave_b300\n"
                "2026-12-28,9.50,8.08,18.80\n",
                encoding="utf-8",
            )

            fs: dict = {}
            ctx = ms.load_cross_monitor_context(
                "NBIS",
                repo_root=root,
                ref_date=dt.date(2026, 12, 28),
                feed_states=fs,
            )
            # Row-coherent true date attribution for sparse bond columns
            self.assertEqual(ctx["credit"]["date"], "2026-12-24")
            self.assertEqual(ctx["credit"]["crwv_bond_5y_bp"], "1065.1")
            self.assertEqual(ctx["credit"]["_meta"]["col_dates"]["crwv_bond_5y_bp"], "2026-12-23")
            # v4 canonical CTA score & PM fields
            self.assertEqual(ctx["positioning"]["cta_score_effective"], "-7")
            self.assertEqual(ctx["positioning"]["pm_score"], "-11")
            # Stale fedwatch suppressed from numeric fields & triggers degraded provenance
            self.assertTrue(ctx["fedwatch"]["_meta"]["stale"])
            self.assertNotIn("real_10y", ctx["fedwatch"])
            self.assertEqual(fs["cross_monitor_csvs"]["status"], "degraded")
            self.assertIn("fedwatch", fs["cross_monitor_csvs"]["reason"])

            # Rendered Markdown must annotate [2026-12-23], show CTA -7/100 & PM -11, and suppress stale REAL-RATE HEADWIND
            md = ms.build_markdown(
                quote=None,
                positioning={"Price": "95.17", "SMA50": "-10%", "SMA200": "-20%"},
                options_flow={},
                sentiment={},
                filings=[],
                news_items=[],
                now_utc=dt.datetime(2026, 12, 28, 15, 0, tzinfo=dt.timezone.utc),
                cross_context=ctx,
                config=ms.StockConfig(ticker="NBIS"),
                feed_states=fs,
            )
            self.assertIn("5Y Bond G-Spread 1,065.1 bp [2026-12-23]", md)
            self.assertIn("Hyperscaler 5Y Bond Avg **54.4 bp** [2026-12-23]", md)
            self.assertIn("CTA **-7/100** · PM **-11** (`MAX DEFENSIVE / DE-GROSS`)", md)
            self.assertIn("_Stale (>7d, last 2026-12-10)", md)
            self.assertNotIn("REAL-RATE HEADWIND", md)

            # INV-XM-4: Unknown ticker resolves to default profile & respects watchlist override
            prof_default = ms.resolve_ticker_profile("NVDA")
            self.assertEqual(prof_default["macro_links"], ("fedwatch", "positioning"))
            prof_custom = ms.resolve_ticker_profile("NVDA", {"theme": "ai_semis", "macro_links": ["gpu", "fedwatch"]})
            self.assertEqual(prof_custom["theme"], "ai_semis")
            self.assertEqual(prof_custom["macro_links"], ("gpu", "fedwatch"))

    def test_wave1_stocks_history_csv_upsert_and_prior_delta(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "stocks-history.csv"
            row1 = ms.build_stock_history_row(
                market_date=dt.date(2026, 12, 20),
                ticker="NBIS",
                quote={"price": 90.0, "change_pct": -1.2},
                positioning={"Market Cap": "26.0B", "Enterprise Value": "34.0B", "Sales": "2.0B", "Short Float": "22.0%"},
                options_flow={"iv_30d": "80.0%", "iv_rank": "12"},
                exec_m={"price": 90.0, "iv_30d": 80.0, "rv_1m": 75.0, "vrp": 5.0},
                tauric_analyst={"target_mean": 200.0, "forward_eps": -2.5},
                setup_trend="DOWNTREND (<50D & <200D)",
                alert_count=2,
            )
            ms.update_stocks_history_csv(csv_path, row1)
            # Upsert same (date, ticker) with updated price -> must replace, not duplicate
            row1_upd = dict(row1, price=91.5)
            ms.update_stocks_history_csv(csv_path, row1_upd)
            # Add another ticker & later date
            row2 = dict(row1, date="2026-12-27", price=95.17, target_mean=218.27)
            row_rkt = dict(row1, date="2026-12-27", ticker="RKT", price=15.64)
            ms.update_stocks_history_csv(csv_path, row2)
            ms.update_stocks_history_csv(csv_path, row_rkt)

            lines = csv_path.read_text(encoding="utf-8").strip().splitlines()
            self.assertEqual(len(lines), 4)  # header + 3 unique (date, ticker) rows
            prior = ms.load_prior_stock_snapshot(csv_path, "NBIS", "2026-12-28")
            self.assertEqual(prior["prev"]["date"], "2026-12-27")
            self.assertEqual(prior["wow"]["date"], "2026-12-20")
            self.assertEqual(prior["wow"]["price"], "91.5")

    def test_wave1_webhook_summary_and_finnhub_quote_timestamp(self) -> None:
        # Finnhub quote preserves Unix timestamp -> US Eastern as_of date
        q_bytes = json.dumps({"c": 95.17, "d": -0.14, "dp": -0.15, "h": 97.6, "l": 94.52, "pc": 95.31, "t": 1798146000}).encode("utf-8")
        st: dict = {}
        with mock.patch.object(ms, "http_get", return_value=q_bytes):
            q = ms.fetch_quote_finnhub("NBIS", "dummy", feed_states=st)
        self.assertIsNotNone(q)
        self.assertEqual(q["prev_close"], 95.31)
        self.assertEqual(q["as_of"], "2026-12-24")
        self.assertEqual(st["finnhub_quote"]["as_of"], "2026-12-24")

        # Structured webhook summary stays <= 1900 chars and never splits Markdown tables
        big_md = (
            "## NBIS Daily Briefing — 2026-12-28 06:45 HKT\n\n"
            "**Setup Trend: `DOWNTREND (<50D & <200D)`**\n"
            "> **Desk Alerts:** **HEAVY SHORT INTEREST**\n\n"
            "| Metric | Snapshot |\n| :--- | :--- |\n"
            "| **Last Price** | **$95.17** (**-0.15%**) |\n"
            "| **Short Interest** | **23.60%** of float |\n\n"
            "### SEC EDGAR Filings (CIK 0001513845)\n"
            + "".join(f"- **`4`** (2026-12-03) — Filing item {i} " + ("x" * 120) + "\n" for i in range(20))
        )
        summary = ms.format_webhook_summary(big_md, max_chars=600)
        self.assertLessEqual(len(summary), 600)
        self.assertIn("## NBIS Daily Briefing", summary)
        self.assertIn("- **Last Price**: **$95.17**", summary)
        self.assertNotIn("| :--- |", summary)

    def test_wave1_workflow_cron_and_gitignore_contract(self) -> None:
        repo_root = Path(__file__).resolve().parent.parent
        wf = (repo_root / ".github" / "workflows" / "stocks-daily-monitor.yml").read_text(encoding="utf-8")
        self.assertIn("cron: '45 22 * * *'", wf)
        self.assertIn("--history-csv", wf)
        self.assertIn("data/stocks-history.csv", wf)
        gi = (repo_root / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("!data/stocks-history.csv", gi)
        srv = (repo_root / "web" / "server.js").read_text(encoding="utf-8")
        self.assertIn("scheduleHkt: '06:45 HKT'", srv)

    def test_wave2_sec_form4_13d_ixbrl_dilution_and_mspr(self) -> None:
        # INV-SEC-1 & INV-SEC-2: Form 4 nonDerivativeTransaction holds 301,736 followed by derivativeTransaction holds 0
        form4_xml = b"""<ownershipDocument>
            <aff10b5One>1</aff10b5One>
            <reportingOwner>
                <reportingOwnerId><rptOwnerName>Froutan Paul</rptOwnerName></reportingOwnerId>
                <reportingOwnerRelationship><officerTitle>Chief Operating Officer</officerTitle></reportingOwnerRelationship>
            </reportingOwner>
            <nonDerivativeTable>
                <nonDerivativeTransaction>
                    <transactionCoding><transactionCode>S</transactionCode></transactionCoding>
                    <transactionAmounts>
                        <transactionShares><value>100000</value></transactionShares>
                        <transactionPricePerShare><value>8.14</value></transactionPricePerShare>
                        <transactionAcquiredDisposedCode><value>D</value></transactionAcquiredDisposedCode>
                    </transactionAmounts>
                    <postTransactionAmounts>
                        <sharesOwnedFollowingTransaction><value>301736</value></sharesOwnedFollowingTransaction>
                    </postTransactionAmounts>
                </nonDerivativeTransaction>
            </nonDerivativeTable>
            <derivativeTable>
                <derivativeTransaction>
                    <transactionCoding><transactionCode>C</transactionCode></transactionCoding>
                    <transactionAmounts>
                        <transactionShares><value>401736</value></transactionShares>
                        <transactionAcquiredDisposedCode><value>D</value></transactionAcquiredDisposedCode>
                    </transactionAmounts>
                    <postTransactionAmounts>
                        <sharesOwnedFollowingTransaction><value>0</value></sharesOwnedFollowingTransaction>
                    </postTransactionAmounts>
                </derivativeTransaction>
            </derivativeTable>
        </ownershipDocument>"""
        parsed_f4 = ms.parse_form4_xml(form4_xml)
        self.assertEqual(parsed_f4["post_common_shares"], 301736.0)
        self.assertTrue(parsed_f4["is_10b5_1"])
        self.assertEqual(parsed_f4["open_market_sale_shares"], 100000.0)
        self.assertIn("holds 301,736 shares after", parsed_f4["summary"])
        self.assertNotIn("holds 0 shares after", parsed_f4["summary"])
        self.assertIn("[10b5-1]", parsed_f4["summary"])

        # Code J renders human-readable verb
        form4_j = b"""<ownershipDocument>
            <reportingOwner><reportingOwnerId><rptOwnerName>Rizik Matthew</rptOwnerName></reportingOwnerId></reportingOwner>
            <nonDerivativeTable><nonDerivativeTransaction>
                <transactionCoding><transactionCode>J</transactionCode></transactionCoding>
                <transactionAmounts><transactionShares><value>12261</value></transactionShares></transactionAmounts>
            </nonDerivativeTransaction></nonDerivativeTable>
        </ownershipDocument>"""
        self.assertIn("other transfer (J)", ms.summarize_form4_xml(form4_j) or "")

        # INV-SEC-3: SCHEDULE_13D_X01 schema tags + XSL prefix stripping
        self.assertEqual(
            ms._strip_sec_xsl_prefix("https://www.sec.gov/Archives/edgar/data/1569007/001/xslSCHEDULE_13D_X01/primary_doc.xml"),
            "https://www.sec.gov/Archives/edgar/data/1569007/001/primary_doc.xml",
        )
        xml_13d_x01 = b"""<edgarSubmission>
            <nameOfReportingPerson>Daniel Gilbert</nameOfReportingPerson>
            <aggregateAmountOwned>363469883</aggregateAmountOwned>
            <percentOfClass>55.2</percentOfClass>
            <dateOfEvent>2026-12-04</dateOfEvent>
        </edgarSubmission>"""
        s_13d = ms.summarize_13g_xml(xml_13d_x01, form="SCHEDULE 13D/A") or ""
        self.assertIn("active/control stake", s_13d)
        self.assertIn("363,469,883 shares", s_13d)
        self.assertIn("55.2% stake", s_13d)

        # INV-SEC-4: iXBRL header & postal boilerplate stripped; 8-K item codes decoded
        ixbrl_html = b"""<html><body>
            <ix:header><ix:hidden>http://fasb.org/srt/2026#ChiefExecutiveOfficerMember</ix:hidden></ix:header>
            <p>1076 ER Amsterdam, the Netherlands.</p>
            <p>(Address of Principal Executive Offices)</p>
            <p>Pursuant to Section 13 or 15(d) of the Securities Exchange Act of 1934</p>
            <p>Nebius announces $1.5B expansion of New Jersey Blackwell GPU cluster capacity.</p>
        </body></html>"""
        snip = ms.summarize_html_filing(ixbrl_html, form="8-K", items=["2.02", "8.01"]) or ""
        self.assertNotIn("fasb.org", snip)
        self.assertNotIn("1076 ER Amsterdam", snip)
        self.assertNotIn("Address of Principal", snip)
        self.assertIn("Item 2.02 (Results of Operations)", snip)
        self.assertIn("New Jersey Blackwell GPU cluster", snip)

        # INV-SEC-5: Tiered dilution separation (S-8 vs 424B5/F-3ASR) & distinct insider discretionary vs 10b5-1
        filings_mix = [
            {"form": "4", "date": "2026-12-22", "description": "Alice sold 10k", "meta": {"owner": "Alice", "is_10b5_1": False, "open_market_sale_shares": 10000, "open_market_sale_usd": 500000}},
            {"form": "4", "date": "2026-12-22", "description": "Bob sold 20k", "meta": {"owner": "Bob", "is_10b5_1": False, "open_market_sale_shares": 20000, "open_market_sale_usd": 1000000}},
            {"form": "S-8", "date": "2026-12-18", "description": "Employee plan"},
        ]
        sig_s8 = ms.extract_insider_signals(filings_mix, dt.date(2026, 12, 28))
        self.assertTrue(sig_s8["cluster_discretionary"])
        self.assertEqual(sig_s8["material_dilution_forms"], [])
        self.assertEqual(sig_s8["routine_equity_forms"], ["S-8"])

        filings_424 = filings_mix + [{"form": "424B5", "date": "2026-12-20", "description": "ATM offering"}]
        sig_424 = ms.extract_insider_signals(filings_424, dt.date(2026, 12, 28))
        self.assertEqual(sig_424["material_dilution_forms"], ["424B5"])

        # INV-SEC-6: MSPR > 60d staleness guard
        stale_old, age_old = ms.check_mspr_staleness("2026-05", dt.date(2026, 12, 28))
        self.assertTrue(stale_old)
        self.assertGreater(age_old or 0, 180)
        stale_new, _ = ms.check_mspr_staleness("2026-12", dt.date(2026, 12, 28))
        self.assertFalse(stale_new)

    def test_wave2_execution_dma_ohlcv_earnings_and_options_guards(self) -> None:
        # INV-EX-1: Cross-feed DMA consistency (Finnhub live 105 vs Finviz 100 & SMA50 -20% -> DMA50 = 125.00, not 131.25)
        em_fv = ms.compute_execution_metrics(
            105.0,
            {"Price": "100.00", "SMA50": "-20.00%", "SMA200": "-1.10%", "Rel Volume": "0.21", "ATR (14)": "5.00"},
            {"iv_30d": "80.0%"},
        )
        self.assertAlmostEqual(em_fv["dma50"], 125.0, places=2)
        self.assertAlmostEqual(em_fv["dist_dma50_pct"], -16.0, places=2)
        self.assertTrue(em_fv["thin_tape"])  # Rel Volume 0.21 < 0.65

        # INV-EX-4: Trigger-cliff support (+1.2% above 50D) & fresh breach (-1.1% below 200D)
        em_cliff = ms.compute_execution_metrics(
            100.0,
            {"Price": "100.00", "SMA50": "1.20%", "SMA200": "-1.10%", "Rel Volume": "1.10"},
            {},
        )
        self.assertTrue(em_cliff["has_trigger_cliff"])
        self.assertEqual(len(em_cliff["cliff_support"]), 1)
        self.assertEqual(len(em_cliff["cliff_breach"]), 1)
        self.assertFalse(em_cliff["thin_tape"])

        # INV-EX-2: OHLCV close-to-close RV, exact DMAs & gap share override Parkinson
        bars = []
        base = dt.date(2026, 2, 1)
        px = 100.0
        for i in range(60):
            d = base + dt.timedelta(days=i)
            px = px * (1.02 if i % 2 == 0 else 0.985)
            bars.append({"date": d.isoformat(), "open": px * 0.99, "high": px * 1.03, "low": px * 0.97, "close": px, "volume": 1000000})
        ohlcv = ms.parse_tauric_ohlcv_history({"price_basis": "split_dividend_adjusted", "data": bars})
        self.assertEqual(ohlcv["bars"], 60)
        self.assertIsNotNone(ohlcv["rv_21d"])
        self.assertIsNotNone(ohlcv["dma50"])
        self.assertIsNotNone(ohlcv["gap_vol_ratio"])
        em_ohlcv = ms.compute_execution_metrics(
            px,
            {"Price": f"{px:.2f}", "Volatility": "2.0% 2.0%"},
            {"iv_30d": "50.0%"},
            tauric_ohlcv=ohlcv,
            earnings_info={"upcoming_binary": True},
        )
        self.assertEqual(em_ohlcv["rv_source"], "C2C 21D")
        self.assertEqual(em_ohlcv["dma_source"], "OHLCV")
        self.assertTrue(em_ohlcv["earnings_inside_window"])

        # INV-EX-3: Earnings delta == -1 renders reported yesterday (never in -1d)
        y_fv, y_bin = ms.format_earnings_label("Dec 27 AMC", dt.date(2026, 12, 28))
        self.assertIn("reported yesterday", y_fv)
        self.assertNotIn("-1d", y_fv)
        self.assertFalse(y_bin)
        y_tc, y_tc_bin = ms.format_tauric_calendar_label({"earnings_date": "2026-12-27", "eps_estimate": 1.0}, dt.date(2026, 12, 28))
        self.assertIn("reported yesterday", y_tc)
        self.assertNotIn("-1d", y_tc)
        self.assertFalse(y_tc_bin)

        # INV-EX-5: Options liquidity (<1,000), staleness (>5d), and OI ratio
        opt = ms.annotate_options_flow(
            {"opt_volume": "343", "opt_date": "Dec 15, 2026", "pc_vol_ratio": "0.36", "total_oi": "18.41K", "avg_oi_30d": "20.03K"},
            ref_date=dt.date(2026, 12, 28),
        )
        self.assertEqual(opt["opt_date_iso"], "2026-12-15")
        self.assertEqual(opt["opt_illiquid"], "true")
        self.assertEqual(opt["opt_stale"], "true")
        self.assertAlmostEqual(float(opt["oi_vs_30d_ratio"]), 0.92, places=2)

        # INV-EX-6: Tauric options breakdown Call/Put Walls & Max Pain
        t_opt = ms.parse_tauric_options_positioning(
            "NBIS",
            {"data": [{"volume": {"call": 50000, "put": 30000}, "open_interest": {"call": 900000, "put": 800000}}]},
            {"session_date": "2026-12-24", "underlying": {"close": 95.17}, "data": [{"expiry": "2027-01-02", "volume": {"call": 20000, "put": 10000}, "max_pain": 95.0}]},
            {"session_date": "2026-12-24", "data": [
                {"strike": 85.0, "open_interest": {"call": 1000, "put": 45000}},
                {"strike": 105.0, "open_interest": {"call": 60000, "put": 2000}},
            ]},
        )
        self.assertEqual(t_opt["call_wall"], 105.0)
        self.assertEqual(t_opt["put_wall"], 85.0)
        self.assertEqual(t_opt["max_pain"], 95.0)
        self.assertAlmostEqual(t_opt["nearest_vol_share_pct"], 37.5, places=1)
        with self.assertRaises(ValueError):
            ms.parse_tauric_options_positioning("NBIS", {}, {"underlying": {}}, {})

    def test_wave3_fundamentals_upc_financials_batch_peers_and_consensus(self) -> None:
        # INV-FUND-1: Up-C / multi-class cash guard suppresses scaled cash on EROC (4.54x) and scales cleanly on single-class
        eroc_pos = {
            "Price": "8.77",
            "Market Cap": "1.92B",
            "Enterprise Value": "2.40B",
            "Cash/sh": "2.50",
            "Shs Outstand": "48.17M",
        }
        fh_eroc = ms.compute_fundamental_health(8.77, eroc_pos, ms.resolve_ticker_profile("EROC"))
        self.assertTrue(fh_eroc["multi_class_mismatch"])
        self.assertIsNone(fh_eroc["est_cash"])
        self.assertGreater(fh_eroc["share_ratio"], 4.0)

        single_pos = {
            "Price": "100.00",
            "Market Cap": "10.00B",
            "Enterprise Value": "11.50B",
            "Cash/sh": "12.00",
            "Shs Outstand": "100.00M",
        }
        fh_single = ms.compute_fundamental_health(100.0, single_pos, ms.DEFAULT_TICKER_PROFILE)
        self.assertFalse(fh_single["multi_class_mismatch"])
        self.assertAlmostEqual(fh_single["est_cash"], 1.2e9, places=0)

        # INV-FUND-2: Financials guard on RKT never emits "Implied Net Debt"
        rkt_cfg = ms.StockConfig(ticker="RKT", company_name="Rocket Companies", sec_cik="")
        md_rkt = ms.build_markdown(
            quote={"price": 15.64, "change_pct": 1.2},
            positioning={
                "Price": "15.64",
                "Market Cap": "44.00B",
                "Enterprise Value": "69.10B",
                "Cash/sh": "3.10",
                "Shs Outstand": "1.90B",
                "P/B": "3.20",
            },
            options_flow={},
            sentiment={},
            filings=[],
            news_items=[],
            now_utc=dt.datetime(2026, 12, 28, 15, 0, tzinfo=dt.timezone.utc),
            config=rkt_cfg,
        )
        self.assertNotIn("Implied Net Debt", md_rkt)
        self.assertIn("financials/warehouse lines", md_rkt)
        self.assertIn("multi-class/Up-C", md_rkt)

        # INV-FUND-3: snapshot-table2 isolation + duplicate EPS next Y disambiguation + 52W split
        fv_html = (
            '<table><tr><td>Price</td><td>999.99</td></tr></table>'
            '<table class="snapshot-table2">'
            '<tr><td>Price</td><td>95.17</td><td>EPS next Y</td><td>-2.50</td>'
            '<td>EPS next Y</td><td>42.50%</td><td>52W High</td><td>299.86 -68.26%</td>'
            '<td>52W Low</td><td>73.52 29.45%</td></tr></table>'
        )
        parsed_fv = ms.parse_finviz_quote_html(fv_html)
        self.assertEqual(parsed_fv["Price"], "95.17")
        self.assertEqual(parsed_fv["EPS next Y"], "-2.50")
        self.assertEqual(parsed_fv["EPS next Y %"], "42.50%")
        fh_52w = ms.compute_fundamental_health(95.17, parsed_fv)
        self.assertAlmostEqual(fh_52w["hi_52w_px"], 299.86, places=2)
        self.assertEqual(fh_52w["hi_52w_pct"], "-68.26%")
        self.assertAlmostEqual(fh_52w["lo_52w_px"], 73.52, places=2)
        self.assertEqual(fh_52w["lo_52w_pct"], "+29.45%")
        self.assertAlmostEqual(fh_52w["range_52w_pos_pct"], 9.6, places=1)

        # INV-FUND-4: Finviz batch screener parser + peer median + ETF benchmark alpha + subject spot price parity
        scr_html = (
            '<div role="row">'
            '<div data-column-id="ticker"><span>CRWV</span></div>'
            '<div data-column-id="price">57.05</div>'
            '<div data-column-id="evSales">10.0</div>'
            '<div data-column-id="PB">4.0</div>'
            '<div data-column-id="perf1w">10.00%</div>'
            '<div data-column-id="perf4w">20.00%</div>'
            '<div data-column-id="perfYtd">-10.00%</div>'
            '<div data-column-id="shortFloat">26.00%</div>'
            '</div>'
            '<div role="row">'
            '<div data-column-id="ticker"><span>IREN</span></div>'
            '<div data-column-id="price">12.50</div>'
            '<div data-column-id="evSales">6.0</div>'
            '<div data-column-id="PB">2.0</div>'
            '<div data-column-id="perf1w">-2.00%</div>'
            '<div data-column-id="perf4w">4.00%</div>'
            '<div data-column-id="perfYtd">10.00%</div>'
            '<div data-column-id="shortFloat">14.00%</div>'
            '</div>'
        )
        scr_rows = ms._parse_finviz_screener_html(scr_html, ["CRWV", "IREN"])
        self.assertIn("CRWV", scr_rows)
        self.assertIn("IREN", scr_rows)
        peers = [
            {"ticker": "CRWV", "name": "CoreWeave", "pos": ms._normalize_screener_row_to_pos(scr_rows["CRWV"])},
            {"ticker": "IREN", "name": "IREN", "pos": ms._normalize_screener_row_to_pos(scr_rows["IREN"])},
        ]
        benchmarks = {
            "QQQ": {"Perf Week": "1.00%", "Perf Month": "3.00%", "Perf YTD": "15.00%"},
            "SMH": {"Perf Week": "2.50%", "Perf Month": "6.00%", "Perf YTD": "22.00%"},
        }
        subj_pos = {
            "Price": "94.00",
            "Enterprise Value": "32.00B",
            "Sales": "2.00B",
            "P/B": "4.50",
            "Perf Week": "-5.00%",
            "Perf Month": "10.00%",
            "Perf YTD": "-5.00%",
            "Short Float": "24.50%",
            "Target Price": "150.00",
        }
        rv = ms.compute_relative_value("NBIS", 98.50, subj_pos, peers, benchmarks)
        self.assertEqual(rv["peer_count"], 2)
        self.assertAlmostEqual(rv["medians"]["ev_sales"], 8.0, places=2)
        self.assertAlmostEqual(rv["medians"]["pb"], 3.0, places=2)
        self.assertAlmostEqual(rv["medians"]["short_float"], 20.0, places=2)
        self.assertAlmostEqual(rv["evs_prem_pct"], 100.0, places=1)
        self.assertAlmostEqual(rv["pb_prem_pct"], 50.0, places=1)
        qqq_a = next(x for x in rv["benchmark_alpha"] if x["etf"] == "QQQ")
        self.assertAlmostEqual(qqq_a["excess_1w"], -6.0, places=2)
        self.assertAlmostEqual(qqq_a["excess_1m"], 7.0, places=2)

        # INV-FUND-5: >=15% target divergence & WoW drift from prior_snapshot
        prior = {"wow": {"target_mean": "200.00", "short_float_pct": "22.00"}}
        tauric_an = {
            "recommendation": "buy",
            "target_mean": 218.0,
            "target_median": 219.0,
            "target_low": 100.0,
            "target_high": 350.0,
            "num_analysts": 20,
            "strong_buy": 4,
            "buy": 12,
            "hold": 4,
            "sell": 0,
            "strong_sell": 0,
            "trailing_eps": -0.5,
            "forward_eps": -1.5,
        }
        cons = ms.reconcile_analyst_consensus(98.50, subj_pos, {}, tauric_an, prior)
        self.assertTrue(cons["has_divergence"])
        self.assertAlmostEqual(cons["divergence_pct"], 45.3, places=1)
        self.assertAlmostEqual(cons["tgt_delta_usd"], 18.0, places=2)
        self.assertAlmostEqual(cons["si_delta_pts"], 2.5, places=2)

        md_nbis = ms.build_markdown(
            quote={"price": 98.50, "change_pct": 2.0},
            positioning=subj_pos,
            options_flow={},
            sentiment={},
            filings=[],
            news_items=[],
            now_utc=dt.datetime(2026, 12, 28, 15, 0, tzinfo=dt.timezone.utc),
            peer_comps=peers,
            benchmark_etfs=benchmarks,
            tauric_analyst=tauric_an,
            prior_snapshot=prior,
        )
        self.assertIn("| **NBIS** | $98.50 |", md_nbis)
        self.assertIn("| **Peer Median** |", md_nbis)
        self.assertIn("Relative Alpha vs Benchmarks", md_nbis)
        self.assertIn("Finviz tgt $150.00", md_nbis)
        self.assertIn("Target WoW **+$18.00**", md_nbis)
        self.assertIn("SI WoW **+2.50 pts**", md_nbis)

    def test_wave3_news_disambiguation_dedup_sentiment_and_tauric_staleness(self) -> None:
        # INV-NEWS-1 & INV-NEWS-2 & INV-NEWS-3: Zero Yahoo RSS, entity anti-collision, publisher-suffix dedup
        now_utc = dt.datetime(2026, 12, 28, 15, 0, tzinfo=dt.timezone.utc)
        called_urls: list[str] = []

        rss_xml = (
            '<?xml version="1.0" encoding="UTF-8"?><rss><channel>'
            '<item><title>Why Nebius Stock Is Likely to Struggle in 2027 - The Motley Fool</title>'
            '<link>https://example.com/1</link><pubDate>Mon, 28 Dec 2026 12:00:00 GMT</pubDate><source>The Motley Fool</source></item>'
            '<item><title>Why Nebius Stock Is Likely to Struggle in 2027</title>'
            '<link>https://example.com/2</link><pubDate>Mon, 28 Dec 2026 11:00:00 GMT</pubDate><source>Finnhub</source></item>'
            '<item><title>NBIS Stock Price, News, Quote and History - Yahoo Finance</title>'
            '<link>https://example.com/3</link><pubDate>Mon, 28 Dec 2026 10:00:00 GMT</pubDate><source>Yahoo</source></item>'
            '<item><title>CoreWeave Wins $5B Hyperscaler Contract Backlog - Reuters</title>'
            '<link>https://example.com/4</link><pubDate>Mon, 28 Dec 2026 09:00:00 GMT</pubDate><source>Reuters</source></item>'
            '</channel></rss>'
        ).encode("utf-8")

        def _fake_http(url: str, *args, **kwargs) -> bytes:
            called_urls.append(url)
            self.assertNotIn("feeds.finance.yahoo.com", url)
            if "finnhub.io" in url:
                return json.dumps([
                    {
                        "headline": "Why Nebius Stock Is Likely to Struggle in 2027",
                        "url": "https://example.com/fh1",
                        "source": "Motley Fool",
                        "datetime": int((now_utc - dt.timedelta(hours=2)).timestamp()),
                    },
                    {
                        "headline": "CoreWeave Wins $5B Hyperscaler Contract Backlog",
                        "url": "https://example.com/fh2",
                        "source": "Reuters",
                        "datetime": int((now_utc - dt.timedelta(hours=3)).timestamp()),
                    },
                ]).encode("utf-8")
            return rss_xml

        with mock.patch.object(ms, "http_get", side_effect=_fake_http):
            items = ms.fetch_news("NBIS", now_utc, company_name="Nebius Group", api_key="fh-key")

        self.assertTrue(all("feeds.finance.yahoo.com" not in u for u in called_urls))
        struggle_items = [i for i in items if "Struggle in 2027" in i["title"]]
        self.assertEqual(len(struggle_items), 1)
        self.assertFalse(any("Quote and History" in i["title"] for i in items))

        # Entity anti-collision checks across EROC and RKT
        self.assertFalse(ms.is_headline_relevant("Vettel loses out to Loeb in Race Of Champions", "EROC", "ERock Resources"))
        self.assertFalse(ms.is_headline_relevant("Amazon Leo needs rockets! SpaceX Starship launch update", "RKT", "Rocket Companies"))
        self.assertTrue(ms.is_headline_relevant("Rocket Companies (NYSE:RKT) Beats Q4 Mortgage Origination Estimates", "RKT", "Rocket Companies"))

        # INV-NEWS-4: Peer read-through excluded from subject headline sentiment; bearish words calibrated
        crwv_item = next(i for i in items if "CoreWeave" in i["title"])
        self.assertTrue(crwv_item["is_peer_readthrough"])
        sent = ms.compute_headline_sentiment([
            {"title": "Why Nebius Stock Is Likely to Struggle in 2027", "is_peer_readthrough": False},
            {"title": "AI Bubble May Burst As Capex Slows", "is_peer_readthrough": False},
            {"title": "CoreWeave Wins $5B Hyperscaler Contract Backlog", "is_peer_readthrough": True},
        ])
        self.assertEqual(sent["bear"], 2)
        self.assertEqual(sent["bull"], 0)
        self.assertEqual(sent["label"], "Bearish")

        # INV-NEWS-5: Tauric qualitative staleness (>14d digest, >30d thesis/research)
        st_stale: dict[str, dict] = {}
        old_digest = json.dumps({
            "digest_date": "2026-12-01",
            "generated_at": "2026-12-01T08:00:00Z",
            "content": {"headline": "Old digest headline", "bullets": [{"text": "Old bullet", "polarity": "negative", "event_type": "other"}]},
        }).encode("utf-8")
        old_thesis = json.dumps({
            "revision": "rv_old",
            "generated_at": "2026-11-10T08:00:00Z",
            "content": {"narrative": "Old thesis narrative", "drivers": ["Driver 1"]},
        }).encode("utf-8")
        with mock.patch.object(ms, "tauric_http_get", return_value=old_digest):
            d_obj = ms.fetch_tauric_digest("NBIS", "tk", ref_date=dt.date(2026, 12, 28), feed_states=st_stale)
        with mock.patch.object(ms, "tauric_http_get", return_value=old_thesis):
            t_obj = ms.fetch_tauric_thesis("NBIS", "tk", ref_date=dt.date(2026, 12, 28), feed_states=st_stale)
        self.assertTrue(d_obj["stale"])
        self.assertTrue(t_obj["stale"])
        self.assertEqual(st_stale["tauric_digest"]["status"], "degraded")
        self.assertEqual(st_stale["tauric_thesis"]["status"], "degraded")

        md_stale = ms.build_markdown(
            quote=None,
            positioning={"Price": "95.00"},
            options_flow={},
            sentiment={},
            filings=[],
            news_items=[crwv_item],
            now_utc=now_utc,
            tauric_digest=d_obj,
            tauric_thesis=t_obj,
            feed_states=st_stale,
        )
        self.assertIn("_(stale >14d)_", md_stale)
        self.assertIn("_(stale >30d)_", md_stale)
        self.assertIn("`[PEER READ-THROUGH]`", md_stale)
        self.assertIn("Tauric Digest: 0+ / 1−", md_stale)

    def test_wave3_pm_sizing_scorecard_directives_and_vetoes(self) -> None:
        today = dt.date(2026, 12, 28)

        # INV-SC-1: Routine S-8 alone contributes 0 points and NEVER escalates to MATERIAL DILUTION
        s8_sc = ms.evaluate_stock_scorecard(
            "NBIS",
            {"SMA50": "5.0%", "SMA200": "12.0%"},
            {},
            [{"form": "S-8", "date": "2026-12-20", "description": "Employee equity plan"}],
            {},
            today,
        )
        self.assertEqual(s8_sc["sizing_score"], 2)
        self.assertEqual(s8_sc["sizing_directive"], "STANDARD WEIGHT (0.75x–1.0x)")
        self.assertFalse(any("DILUTION" in a for a in s8_sc["desk_alerts"]))

        # INV-SC-2: Binary earnings & Extreme Vol hard-cap even a clean UPTREND at HALF WEIGHT (0.5x)
        bin_sc = ms.evaluate_stock_scorecard(
            "NBIS",
            {"SMA50": "8.0%", "SMA200": "15.0%"},
            {},
            [],
            {"positioning": {"regime": "ASYMMETRIC LONG"}},
            today,
            exec_m={"vrp": -8.0},
            earnings_info={"upcoming_binary": True, "days_to_earnings": 5},
        )
        self.assertEqual(bin_sc["sizing_directive"], "HALF WEIGHT / TACTICAL ONLY (0.5x)")
        self.assertTrue(any("BINARY EARNINGS IN 5d" in a for a in bin_sc["desk_alerts"]))

        vol_sc = ms.evaluate_stock_scorecard(
            "BE",
            {"SMA50": "8.0%", "SMA200": "15.0%"},
            {"iv_30d": "115.0%"},
            [],
            {"positioning": {"regime": "ASYMMETRIC LONG"}},
            today,
            exec_m={"vrp": -8.0, "iv_30d": 115.0},
        )
        self.assertEqual(vol_sc["sizing_directive"], "HALF WEIGHT / TACTICAL ONLY (0.5x)")
        self.assertTrue(any("EXTREME VOL" in a for a in vol_sc["desk_alerts"]))

        # INV-SC-3: Thin-tape (<0.65x), trigger-cliff breach, and CRWV CDS >= 1000 bp on NBIS enter Desk Alerts
        sig_sc = ms.evaluate_stock_scorecard(
            "NBIS",
            {"SMA50": "-1.2%", "SMA200": "5.0%", "Rel Volume": "0.52"},
            {},
            [],
            {"credit": {"crwv_5y_bp": "1154.4"}},
            today,
            exec_m={"cliff_breach": ["50D (-1.2%)"], "rel_vol": 0.52, "thin_tape": True},
        )
        joined_sig = " ".join(sig_sc["desk_alerts"])
        self.assertIn("TRIGGER CLIFF BREACH", joined_sig)
        self.assertIn("THIN TAPE", joined_sig)
        self.assertIn("NEOCLOUD CREDIT OVERHANG", joined_sig)

        # INV-SC-4: MECHANICAL FLUSH caps at QUARTER WEIGHT; combined vetoes (score <= -7) return NO NEW ADDS
        flush_sc = ms.evaluate_stock_scorecard(
            "NBIS",
            {"SMA50": "5.0%", "SMA200": "10.0%"},
            {},
            [],
            {"positioning": {"regime": "MECHANICAL FLUSH", "pm_score": "-6"}},
            today,
        )
        self.assertEqual(flush_sc["sizing_directive"], "QUARTER WEIGHT / DEFENSIVE (0.25x)")

        veto_sc = ms.evaluate_stock_scorecard(
            "NBIS",
            {"SMA50": "-12.0%", "SMA200": "-25.0%", "Short Float": "35.0%"},
            {"iv_30d": "110.0%"},
            [{"form": "424B5", "date": "2026-12-20", "description": "Shelf offering"}],
            {"credit": {"crwv_5y_bp": "1400.0"}, "positioning": {"regime": "MECHANICAL FLUSH", "pm_score": "-10"}},
            today,
            earnings_info={"upcoming_binary": True, "days_to_earnings": 3},
        )
        self.assertLessEqual(veto_sc["sizing_score"], -7)
        self.assertEqual(veto_sc["sizing_directive"], "NO NEW ADDS / MACRO & EVENT VETO")

        # INV-SC-5: All-missing boundary & clean uptrend FULL WEIGHT boundary
        empty_sc = ms.evaluate_stock_scorecard("XYZ", {}, {}, [], {}, today)
        self.assertEqual(empty_sc["setup_trend"], "UNCLASSIFIED TREND")
        self.assertEqual(empty_sc["sizing_score"], 0)
        self.assertEqual(empty_sc["sizing_directive"], "STANDARD WEIGHT (0.75x–1.0x)")

        full_sc = ms.evaluate_stock_scorecard(
            "NBIS",
            {"SMA50": "6.0%", "SMA200": "18.0%"},
            {},
            [],
            {"positioning": {"regime": "ASYMMETRIC LONG"}},
            today,
            exec_m={"vrp": -6.0},
        )
        self.assertGreaterEqual(full_sc["sizing_score"], 3)
        self.assertEqual(full_sc["sizing_directive"], "FULL WEIGHT / CORE ADD (1.0x)")

    def test_wave4_coverage_boundary_modes_and_sectors(self) -> None:
        # INV-AUD-1: Free $0 mode vs Tauric-enhanced mode boundary differentiation
        free_nbis = "\n".join(
            ms.build_coverage_boundary(
                ms.resolve_ticker_profile("NBIS"),
                tauric_ohlcv_active=False,
                tauric_options_active=False,
                tauric_analyst_active=False,
            )
        )
        self.assertIn("### Coverage Boundary — What Free Public Data Cannot Observe", free_nbis)
        self.assertIn("Parkinson range RV misses overnight", free_nbis)
        self.assertIn("IBKR SLB, ORTEX, or S3 Partners", free_nbis)

        tauric_nbis = "\n".join(
            ms.build_coverage_boundary(
                ms.resolve_ticker_profile("NBIS"),
                tauric_ohlcv_active=True,
                tauric_options_active=True,
                tauric_analyst_active=True,
            )
        )
        self.assertIn("### Coverage Boundary — What Free Public Data Cannot Observe", tauric_nbis)
        self.assertIn("Tauric 260D split-adjusted OHLCV resolves true close-to-close", tauric_nbis)
        self.assertIn("Tauric Call/Put OI Walls & Max Pain are unsigned", tauric_nbis)

        # INV-AUD-2: Sector-specific blind-spot disclosure across ai_neocloud, ai_power_grid, mortgage_fintech
        self.assertIn("Neocloud Cluster Delivery & Private Credit Covenants", free_nbis)
        pwr = "\n".join(ms.build_coverage_boundary(ms.resolve_ticker_profile("BE")))
        self.assertIn("Interconnection Queues & Behind-the-Meter PPA Terms", pwr)
        fin = "\n".join(ms.build_coverage_boundary(ms.resolve_ticker_profile("RKT")))
        self.assertIn("Daily Lock Volumes, Gain-on-Sale", fin)


if __name__ == "__main__":
    unittest.main()
