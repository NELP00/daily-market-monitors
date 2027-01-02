#!/usr/bin/env python3
"""Unit tests for institutional watchlist v2 upgrades in scripts/monitors/monitor_stock.py."""

from __future__ import annotations

import datetime as dt
import io
import json
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

import httpx

from scripts.monitors import monitor_stock as ms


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
            prof_default = ms.resolve_ticker_profile("ACME")
            self.assertEqual(prof_default["macro_links"], ("fedwatch", "positioning"))
            prof_custom = ms.resolve_ticker_profile("ACME", {"theme": "ai_semis", "macro_links": ["gpu", "fedwatch"]})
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
        repo_root = Path(__file__).resolve().parents[3]
        dag_wf = (repo_root / ".github" / "workflows" / "daily-monitors-dag.yml").read_text(encoding="utf-8")
        self.assertIn("cron: '20 22 * * *'", dag_wf)
        self.assertIn("scripts/ops/run_daily_dag.py", dag_wf)
        self.assertIn("sync-monitor-firestore", dag_wf)
        wf = (repo_root / ".github" / "workflows" / "stocks-daily-monitor.yml").read_text(encoding="utf-8")
        self.assertNotIn("cron:", wf)
        self.assertIn("workflow_dispatch:", wf)
        self.assertIn("--history-csv", wf)
        self.assertIn("data/stocks-history.csv", wf)
        self.assertIn("sync-monitor-firestore", wf)
        srv = (repo_root / "web" / "server.js").read_text(encoding="utf-8")
        self.assertIn("scheduleHkt: '06:20 HKT'", srv)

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
        self.assertTrue(any("THIN TAPE" in f for f in sig_sc["execution_flags"]))
        self.assertEqual(sig_sc["sizing_score"], -1)  # +1 pullback -1 cliff_breach -1 CRWV CDS, 0 thin_tape
        self.assertIn("NEOCLOUD CREDIT OVERHANG", joined_sig)

        # INV-SC-4: MECHANICAL FLUSH enforces hard NO NEW ADDS veto; combined vetoes (score <= -7) also return NO NEW ADDS
        flush_sc = ms.evaluate_stock_scorecard(
            "NBIS",
            {"SMA50": "5.0%", "SMA200": "10.0%"},
            {},
            [],
            {"positioning": {"regime": "MECHANICAL FLUSH", "pm_score": "-6"}},
            today,
        )
        self.assertEqual(flush_sc["sizing_directive"], "NO NEW ADDS / MACRO & EVENT VETO")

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

        # INV-SC-5: All-missing boundary fails closed to NO NEW ADDS / DATA UNAVAILABLE & clean uptrend FULL WEIGHT boundary
        empty_sc = ms.evaluate_stock_scorecard("XYZ", {}, {}, [], {}, today)
        self.assertEqual(empty_sc["setup_trend"], "UNCLASSIFIED TREND")
        self.assertEqual(empty_sc["sizing_score"], 0)
        self.assertEqual(empty_sc["sizing_directive"], "NO NEW ADDS / DATA UNAVAILABLE")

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

    # ── v4.0 Institutional AI Datacenter & Power Upgrade Tests ──

    def test_v4_watchlist_wiring_and_provenance_fixes(self) -> None:
        import tempfile

        # INV-ARCH-7 & INV-XM-4: load_watchlist_entry + config_from_env auto-load overrides from data/watchlist.json
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "data").mkdir(parents=True)
            wl_data = [
                {
                    "ticker": "VRT",
                    "companyName": "Vertiv Holdings",
                    "cik": "1674101",
                    "theme": "ai_power_grid",
                    "factor_benchmark": "GRID",
                    "benchmarks": ["GRID", "SMH", "SPY"],
                    "peers": ["ETN", "GEV", "BE"],
                    "macro_links": ["gpu", "credit", "fedwatch", "positioning", "energy"],
                }
            ]
            (root / "data" / "watchlist.json").write_text(json.dumps(wl_data), encoding="utf-8")
            entry = ms.load_watchlist_entry("vrt", repo_root=root)
            self.assertIsNotNone(entry)
            cfg = ms.config_from_env(ticker="VRT", repo_root=root)
            self.assertEqual(cfg.sec_cik, "0001674101")
            prof = cfg.resolved_profile()
            self.assertEqual(prof["theme"], "ai_power_grid")
            self.assertEqual(prof["factor_benchmark"], "GRID")
            self.assertEqual(list(prof["peers"]), ["ETN", "GEV", "BE"])

            # fetch_peer_comps honors profile["peers"] override
            with mock.patch.object(ms, "fetch_finviz_batch_peers", return_value=[{"ticker": "ETN", "name": "ETN", "data": {}}]) as m_batch:
                peers = ms.fetch_peer_comps("VRT", profile=prof)
                self.assertEqual(len(peers), 1)
                passed_peers = m_batch.call_args[0][0]
                self.assertEqual([t for t, _ in passed_peers], ["ETN", "GEV", "BE"])

            # INV-ARCH-4: 26-column legacy stocks-history.csv upgrades cleanly to 35-column v4 schema
            csv_path = root / "data" / "stocks-history.csv"
            legacy_cols = ms.STOCK_HISTORY_COLUMNS[:26]
            legacy_row = ",".join(["2026-12-27", "BE", "200.0", "1.5"] + [""] * 22)
            csv_path.write_text(",".join(legacy_cols) + "\n" + legacy_row + "\n", encoding="utf-8")
            v4_row = ms.build_stock_history_row(
                market_date=dt.date(2026, 12, 28),
                ticker="BE",
                quote={"price": 209.7, "change_pct": -1.28},
                positioning={"Market Cap": "62.00B", "Enterprise Value": "62.33B"},
                options_flow={"iv_30d": "73.4%"},
                exec_m={"rv_1m": 109.0, "vrp": -35.6},
                tauric_analyst={"target_mean": 274.68, "forward_eps": 5.38},
                setup_trend="COUNTER-TREND BOUNCE (>50D, <200D)",
                sizing_directive="NO NEW ADDS / MACRO & EVENT VETO",
                alert_count=5,
                factor_beta={"spy": {"beta": 3.92}, "theme": {"beta": 2.91, "r2": 0.76}, "primary": {"idio_z_1d": -1.19}},
                tauric_options={"skew_25d_pts": 2.0, "oi_gex_m": 19.3},
                sec_xbrl={"cash": 2486.7e6, "rpo": 1800e6, "fcf": 41.6e6},
            )
            ms.update_stocks_history_csv(csv_path, v4_row)
            lines = csv_path.read_text(encoding="utf-8").splitlines()
            self.assertEqual(lines[0].split(","), ms.STOCK_HISTORY_COLUMNS)
            self.assertEqual(len(lines), 3)
            self.assertIn("2.91,0.76,-1.19,2,19.3,2486.7,1800,41.6", lines[2])

        # INV-ARCH-3 & INV-XM-2: _build_stock_feed_states fallback flags stale cross_monitor_csvs as degraded
        stale_ctx = {
            "fedwatch": {"_meta": {"date": "2026-12-01", "age_days": 27, "stale": True}},
            "positioning": {"_meta": {"date": "2026-12-24", "age_days": 4, "stale": False}, "regime": "BALANCED"},
        }
        fb_states = ms._build_stock_feed_states(
            None, {"Price": "100"}, {}, [], [], None, None, cross_context=stale_ctx
        )
        self.assertEqual(fb_states["cross_monitor_csvs"]["status"], "degraded")
        self.assertIn("stale", fb_states["cross_monitor_csvs"]["reason"])

        # INV-ARCH-7: Single-pass _compute_stock_analytics_bundle matches inline build_markdown identically
        now_utc = dt.datetime(2026, 12, 28, 22, 45, tzinfo=dt.timezone.utc)
        cfg_be = ms.StockConfig(ticker="BE", company_name="Bloom Energy", sec_cik="0001664703")
        pos_be = {"Price": "210.00", "Market Cap": "62.00B", "Enterprise Value": "62.33B", "Sales": "3.83B", "SMA50": "6.0%", "SMA200": "-8.0%", "Short Float": "8.57%"}
        bundle = ms._compute_stock_analytics_bundle(
            None, pos_be, {}, {}, [], now_utc, [], None, config=cfg_be
        )
        md_inline = ms.build_markdown(None, pos_be, {}, {}, [], [], now_utc, [], None, config=cfg_be)
        md_bundled = ms.build_markdown(None, pos_be, {}, {}, [], [], now_utc, [], None, config=cfg_be, _analytics=bundle)
        self.assertEqual(md_inline, md_bundled)

    def test_v4_sec_xbrl_fundamentals_and_strict_peer_valuation(self) -> None:
        ref = dt.date(2026, 12, 28)

        # INV-FUND-6: Same-period BS coherence rejects zombie historical tags + ProfitLoss beats older NetIncomeLoss
        be_payload = {
            "facts": {
                "us-gaap": {
                    "CashAndCashEquivalentsAtCarryingValue": {
                        "units": {"USD": [{"end": "2026-09-30", "filed": "2026-11-05", "form": "10-Q", "val": 2_486_700_000}]}
                    },
                    "ShortTermInvestments": {
                        # Zombie 2019 tag — MUST NOT be added to 2026-09-30 cash!
                        "units": {"USD": [{"end": "2019-12-31", "filed": "2020-03-01", "form": "10-K", "val": 999_000_000}]}
                    },
                    "LongTermDebtNoncurrent": {
                        "units": {"USD": [{"end": "2026-09-30", "filed": "2026-11-05", "form": "10-Q", "val": 2_477_000_000}]}
                    },
                    "ConvertibleDebtNoncurrent": {
                        # Zombie 2021 tag — MUST be ignored
                        "units": {"USD": [{"end": "2021-12-31", "filed": "2022-03-01", "form": "10-K", "val": 500_000_000}]}
                    },
                    "Revenues": {
                        "units": {"USD": [{"start": "2026-01-01", "end": "2026-09-30", "filed": "2026-11-05", "form": "10-Q", "val": 3_050_000_000}]}
                    },
                    "NetIncomeLoss": {
                        # Retired tag from 2023 — must lose to newer ProfitLoss
                        "units": {"USD": [{"start": "2023-01-01", "end": "2023-09-30", "filed": "2023-11-05", "form": "10-Q", "val": -100_000_000}]}
                    },
                    "ProfitLoss": {
                        "units": {"USD": [{"start": "2026-01-01", "end": "2026-09-30", "filed": "2026-11-05", "form": "10-Q", "val": 521_500_000}]}
                    },
                    "NetCashProvidedByUsedInOperatingActivities": {
                        "units": {"USD": [{"start": "2026-01-01", "end": "2026-09-30", "filed": "2026-11-05", "form": "10-Q", "val": 272_900_000}]}
                    },
                    "PaymentsToAcquirePropertyPlantAndEquipment": {
                        "units": {"USD": [{"start": "2026-01-01", "end": "2026-09-30", "filed": "2026-11-05", "form": "10-Q", "val": 231_300_000}]}
                    },
                }
            }
        }
        be_x = ms.parse_sec_xbrl_fundamentals(be_payload, ref_date=ref)
        self.assertAlmostEqual(be_x["cash"], 2_486_700_000.0)
        self.assertAlmostEqual(be_x["total_debt"], 2_477_000_000.0)
        self.assertAlmostEqual(be_x["fcf"], 41_600_000.0)
        self.assertAlmostEqual(be_x["cash_conversion_pct"], 52.3, places=1)
        self.assertFalse(be_x["fpi_annual_lag"])

        # INV-FUND-6: Untagged CapEx MUST leave fcf=None (never fabricate FCF = OCF) and extract investing_cf + RPO + Prepay
        eroc_payload = {
            "facts": {
                "us-gaap": {
                    "CashAndCashEquivalentsAtCarryingValue": {
                        "units": {"USD": [{"end": "2026-09-30", "filed": "2026-11-12", "form": "10-Q", "val": 548_700_000}]}
                    },
                    "LongTermDebt": {
                        "units": {"USD": [{"end": "2026-09-30", "filed": "2026-11-12", "form": "10-Q", "val": 0}]}
                    },
                    "RevenueRemainingPerformanceObligation": {
                        "units": {"USD": [{"end": "2026-09-30", "filed": "2026-11-12", "form": "10-Q", "val": 1_800_000_000}]}
                    },
                    "ContractWithCustomerLiabilityCurrent": {
                        "units": {"USD": [{"end": "2026-09-30", "filed": "2026-11-12", "form": "10-Q", "val": 490_600_000}]}
                    },
                    "OperatingLeaseLiability": {
                        "units": {"USD": [{"end": "2026-09-30", "filed": "2026-11-12", "form": "10-Q", "val": 37_788_000}]}
                    },
                    "Revenues": {
                        "units": {"USD": [{"start": "2026-01-01", "end": "2026-09-30", "filed": "2026-11-12", "form": "10-Q", "val": 224_500_000}]}
                    },
                    "NetCashProvidedByUsedInOperatingActivities": {
                        "units": {"USD": [{"start": "2026-01-01", "end": "2026-09-30", "filed": "2026-11-12", "form": "10-Q", "val": 248_168_000}]}
                    },
                    "NetCashProvidedByUsedInInvestingActivities": {
                        "units": {"USD": [{"start": "2026-01-01", "end": "2026-09-30", "filed": "2026-11-12", "form": "10-Q", "val": -29_586_000}]}
                    },
                }
            }
        }
        eroc_x = ms.parse_sec_xbrl_fundamentals(eroc_payload, ref_date=ref)
        self.assertIsNone(eroc_x["capex"])
        self.assertIsNone(eroc_x["fcf"])
        self.assertAlmostEqual(eroc_x["investing_cf"], -29_586_000.0)
        self.assertAlmostEqual(eroc_x["rpo"], 1_800_000_000.0)
        self.assertAlmostEqual(eroc_x["customer_prepay"], 490_600_000.0)
        self.assertAlmostEqual(eroc_x["lease_liab"], 37_788_000.0)

        # FPI 20-F annual lag (>180d) & negative-FCF runway calculation
        fpi_payload = {
            "facts": {
                "us-gaap": {
                    "CashAndCashEquivalentsAtCarryingValue": {
                        "units": {"USD": [{"end": "2025-12-31", "filed": "2026-04-15", "form": "20-F", "val": 1_000_000_000}]}
                    },
                    "Revenues": {
                        "units": {"USD": [{"start": "2025-01-01", "end": "2025-12-31", "filed": "2026-04-15", "form": "20-F", "val": 500_000_000}]}
                    },
                    "NetCashProvidedByUsedInOperatingActivities": {
                        "units": {"USD": [{"start": "2025-01-01", "end": "2025-12-31", "filed": "2026-04-15", "form": "20-F", "val": -200_000_000}]}
                    },
                    "PaymentsToAcquirePropertyPlantAndEquipment": {
                        "units": {"USD": [{"start": "2025-01-01", "end": "2025-12-31", "filed": "2026-04-15", "form": "20-F", "val": 800_000_000}]}
                    },
                }
            }
        }
        fpi_x = ms.parse_sec_xbrl_fundamentals(fpi_payload, ref_date=ref)
        self.assertTrue(fpi_x["fpi_annual_lag"])
        self.assertAlmostEqual(fpi_x["cash_runway_q"], 4.0, places=1)

        # INV-FUND-7: Strict EV/Sales vs P/S separation + subject XBRL EV/Ann.Sales & Tauric Fwd P/E fallbacks
        peers = [
            {"ticker": "GEV", "name": "GE Vernova", "pos": {"EV/Sales": "4.0", "P/S": "3.8", "Forward P/E": "30.0", "P/B": "10.0"}},
            {"ticker": "VRT", "name": "Vertiv", "pos": {"EV/Sales": "6.0", "P/S": "5.5", "Forward P/E": "20.0", "P/B": "12.0"}},
            # Peer with ONLY P/S (no EV/Sales) — MUST NOT contaminate EV/Sales median (must remain 5.0, not 6.0!)
            {"ticker": "NOEV", "name": "NoEV Corp", "pos": {"P/S": "99.0", "Forward P/E": "40.0", "P/B": "14.0"}},
        ]
        rv = ms.compute_relative_value(
            "EROC",
            8.40,
            {"Enterprise Value": "1.55B", "Market Cap": "1.85B", "P/B": "7.95"},
            peers,
            sec_xbrl=eroc_x,
            tauric_analyst={"forward_eps": 1.05},
        )
        self.assertAlmostEqual(rv["medians"]["ev_sales"], 5.0, places=2)
        self.assertEqual(rv["subj_evs_basis"], "EV/Ann.Sales (XBRL)")
        self.assertAlmostEqual(rv["subj_evs"], 1.55e9 / eroc_x["revenue_ann"], places=2)
        self.assertAlmostEqual(rv["subj_fpe"], 8.0, places=2)

        # FPI annual lag MUST suppress XBRL EV/Ann.Sales fallback
        rv_lag = ms.compute_relative_value(
            "NBIS", 90.0, {"Enterprise Value": "35.0B"}, peers, sec_xbrl=fpi_x
        )
        self.assertIsNone(rv_lag["subj_evs"])

    def test_v4_factor_beta_yahoo_ohlcv_and_options_greeks(self) -> None:
        # INV-EX-2: Yahoo Chart v8 JSON parser computes split/dividend-adjusted close_series & RV
        base_ts = int(dt.datetime(2026, 9, 1, 14, 30, tzinfo=dt.timezone.utc).timestamp())
        ts_list = [base_ts + i * 86400 for i in range(45)]
        closes = [100.0 * (1.005 if i % 2 == 0 else 0.997) ** (i % 7 + 1) for i in range(45)]
        y_payload = {
            "chart": {
                "result": [
                    {
                        "timestamp": ts_list,
                        "indicators": {
                            "quote": [{"open": closes, "high": [c * 1.01 for c in closes], "low": [c * 0.99 for c in closes], "close": closes, "volume": [1_000_000] * 45}],
                            "adjclose": [{"adjclose": [c * 0.5 for c in closes]}],  # 2:1 split adjustment
                        },
                    }
                ]
            }
        }
        y_parsed = ms.parse_yahoo_chart_ohlcv(y_payload)
        self.assertEqual(y_parsed["source"], "YahooChart")
        self.assertEqual(y_parsed["bars"], 45)
        self.assertAlmostEqual(y_parsed["close"], closes[-1] * 0.5, places=3)
        self.assertIsNotNone(y_parsed["rv_21d"])

        # INV-EX-7: 60D OLS Factor Beta, R^2, Idiosyncratic z-score & R^2 >= 0.25 hedge ratio gate
        start_d = dt.date(2026, 10, 1)
        dates = [(start_d + dt.timedelta(days=i)).isoformat() for i in range(62)]
        b_rets = [0.01 * ((-1) ** i) + (0.004 if i % 3 == 0 else -0.002) for i in range(61)]
        bench_px = [100.0]
        stock_hi_r2 = [100.0]
        stock_lo_r2 = [100.0]
        for i, rb in enumerate(b_rets):
            bench_px.append(bench_px[-1] * (1.0 + rb))
            # High-R^2 theme stock: beta=2.5 + tiny noise, plus +5% idiosyncratic shock on final day
            noise = 0.001 * ((i % 3) - 1) if i < 60 else 0.05
            stock_hi_r2.append(stock_hi_r2[-1] * (1.0 + 2.5 * rb + noise))
            # Orthogonal low-R^2 stock (uncorrelated pattern)
            orth = 0.015 if (i % 5 in (0, 1)) else -0.01
            stock_lo_r2.append(stock_lo_r2[-1] * (1.0 + orth))

        bench_series = list(zip(dates, bench_px, strict=True))
        hi_fb = ms.compute_factor_beta_alpha(
            {"close_series": list(zip(dates, stock_hi_r2, strict=True))},
            {"GRID": bench_series, "SPY": bench_series},
            {"factor_benchmark": "GRID"},
        )
        self.assertEqual(hi_fb["primary_etf"], "GRID")
        self.assertAlmostEqual(hi_fb["theme"]["beta"], 2.5, delta=0.15)
        self.assertGreater(hi_fb["theme"]["r2"], 0.85)
        self.assertGreater(hi_fb["theme"]["idio_z_1d"], 2.5)
        self.assertIsNotNone(hi_fb["theme"]["hedge_per_100"])

        lo_reg = ms._ols_beta_regression(list(zip(dates, stock_lo_r2, strict=True)), bench_series)
        self.assertLess(lo_reg["r2"], 0.25)
        self.assertIsNone(lo_reg["hedge_per_100"])

        # INV-EX-6: Tauric near-expiry options chain Greeks (25D skew, unsigned OI-GEX, term ratio, straddle, ATM spread)
        front_chain = {
            "underlying": {"close": 200.0},
            "data": [
                {"contract": {"right": "call", "strike": 200.0, "multiplier": 100}, "implied_volatility": 0.60, "delta": 0.52, "gamma": 0.02, "open_interest": 1000, "book": {"bid": 5.8, "ask": 6.2}},
                {"contract": {"right": "put", "strike": 200.0, "multiplier": 100}, "implied_volatility": 0.62, "delta": -0.48, "gamma": 0.02, "open_interest": 1000, "book": {"bid": 5.8, "ask": 6.2}},
                {"contract": {"right": "call", "strike": 220.0, "multiplier": 100}, "implied_volatility": 0.58, "delta": 0.24, "gamma": 0.01, "open_interest": 500, "book": {"bid": 2.0, "ask": 2.2}},
                {"contract": {"right": "put", "strike": 180.0, "multiplier": 100}, "implied_volatility": 0.64, "delta": -0.26, "gamma": 0.01, "open_interest": 500, "book": {"bid": 2.1, "ask": 2.3}},
            ],
        }
        next_chain = {
            "underlying": {"close": 200.0},
            "data": [
                {"contract": {"right": "call", "strike": 200.0, "multiplier": 100}, "implied_volatility": 0.70, "delta": 0.53, "gamma": 0.015, "open_interest": 800, "book": {"bid": 9.8, "ask": 10.2}},
                {"contract": {"right": "put", "strike": 200.0, "multiplier": 100}, "implied_volatility": 0.70, "delta": -0.47, "gamma": 0.015, "open_interest": 800, "book": {"bid": 9.8, "ask": 10.2}},
                {"contract": {"right": "call", "strike": 225.0, "multiplier": 100}, "implied_volatility": 0.68, "delta": 0.25, "gamma": 0.008, "open_interest": 400, "book": {"bid": 3.0, "ask": 3.2}},
                {"contract": {"right": "put", "strike": 175.0, "multiplier": 100}, "implied_volatility": 0.72, "delta": -0.25, "gamma": 0.008, "open_interest": 400, "book": {"bid": 3.2, "ask": 3.4}},
            ],
        }
        parsed_opt = ms.parse_tauric_options_positioning(
            "BE",
            {"data": [{"volume": {"call": 10000, "put": 8000}, "open_interest": {"call": 50000, "put": 40000}}]},
            {"underlying": {"close": 200.0}, "session_date": "2026-12-24", "data": [{"expiry": "2026-12-31", "max_pain": 202.0, "volume": {"call": 5000, "put": 4000}}, {"expiry": "2027-01-08", "max_pain": 205.0, "volume": {"call": 2000, "put": 2000}}]},
            {"underlying": {"close": 200.0}, "session_date": "2026-12-24", "data": [{"strike": 220.0, "open_interest": {"call": 9000, "put": 100}}, {"strike": 195.0, "open_interest": {"call": 200, "put": 8500}}]},
            front_chain_payload=front_chain,
            next_chain_payload=next_chain,
        )
        self.assertAlmostEqual(parsed_opt["front_atm_iv_pct"], 61.0, places=1)
        self.assertAlmostEqual(parsed_opt["next_atm_iv_pct"], 70.0, places=1)
        self.assertAlmostEqual(parsed_opt["iv_term_ratio"], 0.87, places=2)
        self.assertAlmostEqual(parsed_opt["skew_25d_pts"], 4.0, places=1)  # next expiry 72 - 68 = +4.0 pts
        self.assertAlmostEqual(parsed_opt["front_straddle_pct"], 6.0, places=1)  # (6+6)/200 = 6.0%
        self.assertAlmostEqual(parsed_opt["front_atm_ba_pct"], 6.7, places=1)  # 0.4/6.0 = 6.67%
        self.assertGreater(parsed_opt["oi_gex_m"], 0.0)
        self.assertTrue(any("Max Pain" in p for p in parsed_opt["pin_notes"]))

        # Live Tauric ATM IV fallback when OptionCharts IV is missing/stale
        em_fb = ms.compute_execution_metrics(
            200.0, {"Price": "200.00"}, {"iv_30d": "99.0%", "opt_stale": "true"}, tauric_options=parsed_opt
        )
        self.assertAlmostEqual(em_fb["iv_30d"], 70.0, places=1)
        self.assertEqual(em_fb["iv_source"], "Tauric ATM")

    def test_v4_trade_expression_selector(self) -> None:
        hedge = {"primary_etf": "GRID", "primary": {"beta": 2.91, "r2_pct": 76.0, "hedge_per_100": 291}}

        # INV-EX-8: Liquidity veto overrides everything else while retaining pair-hedge suffix
        ex_thin = ms.recommend_stock_trade_expression(
            {"sizing_directive": "FULL WEIGHT / CORE ADD (1.0x)"},
            {"vrp": -20.0, "iv_30d": 65.0},
            {"opt_illiquid": "true"},
            None,
            hedge,
        )
        self.assertIn("Cash delta only", ex_thin)
        self.assertIn("Pair hedge: ~$150 `GRID`", ex_thin)
        self.assertIn("capped 1.5x", ex_thin)

        ex_wide = ms.recommend_stock_trade_expression(
            {"sizing_directive": "STANDARD WEIGHT (0.75x–1.0x)"},
            {"vrp": -10.0, "iv_30d": 45.0},
            {},
            {"front_atm_ba_pct": 25.0},
        )
        self.assertIn("wide ATM spread 25%", ex_wide)

        # NO NEW ADDS + cheap VRP -> protective puts / put spreads
        ex_veto_cheap = ms.recommend_stock_trade_expression(
            {"sizing_directive": "NO NEW ADDS / MACRO & EVENT VETO"},
            {"vrp": -22.0, "iv_30d": 73.0},
            {"iv_rank": "10"},
            {"front_atm_ba_pct": 3.0},
            hedge,
        )
        self.assertIn("protective puts / put spreads are cheap", ex_veto_cheap)

        # Binary earnings -> defined-risk vertical spreads
        ex_bin = ms.recommend_stock_trade_expression(
            {"sizing_directive": "HALF WEIGHT / TACTICAL ONLY (0.5x)"},
            {"earnings_inside_window": True, "iv_30d": 70.0},
            {},
        )
        self.assertIn("Binary earnings", ex_bin)

        # Short crowding + call-skew bid -> avoid naked short calls
        ex_sqz = ms.recommend_stock_trade_expression(
            {"sizing_directive": "STANDARD WEIGHT (0.75x–1.0x)"},
            {"iv_30d": 75.0, "vrp": 0.0},
            {},
            {"skew_25d_pts": -5.0, "front_atm_ba_pct": 4.0},
            positioning={"Short Float": "32.0%"},
        )
        self.assertIn("avoid naked short calls", ex_sqz)

        # Cheap VRP in normal vol -> call spreads / stock-replacement
        ex_cheap = ms.recommend_stock_trade_expression(
            {"sizing_directive": "FULL WEIGHT / CORE ADD (1.0x)"},
            {"vrp": -12.0, "iv_30d": 65.0},
            {"iv_rank": "15"},
        )
        self.assertIn("stock-replacement calls", ex_cheap)

        # Rich VRP -> finance longs / covered-call overwrites
        ex_rich = ms.recommend_stock_trade_expression(
            {"sizing_directive": "STANDARD WEIGHT (0.75x–1.0x)"},
            {"vrp": 14.0, "iv_30d": 60.0},
            {},
        )
        self.assertIn("covered-call overwrites", ex_rich)

    def test_v4_scorecard_vol_guard_offtaker_cds_and_xbrl_runway(self) -> None:
        today = dt.date(2026, 12, 28)

        # INV-SC-6: VRP <= -5% awards +1 at IV 70%, but 0 at IV 90% (chaos guard)
        sc_ok_iv = ms.evaluate_stock_scorecard(
            "BE", {"SMA50": "5.0%", "SMA200": "10.0%"}, {}, [], {}, today, exec_m={"vrp": -10.0, "iv_30d": 70.0}
        )
        sc_hi_iv = ms.evaluate_stock_scorecard(
            "BE", {"SMA50": "5.0%", "SMA200": "10.0%"}, {}, [], {}, today, exec_m={"vrp": -10.0, "iv_30d": 90.0}
        )
        self.assertEqual(sc_ok_iv["sizing_score"], 3)
        self.assertEqual(sc_hi_iv["sizing_score"], 2)

        # INV-SC-7: dc_offtaker ORCL CDS >= 250 bp (-1) & >= 400 bp (-2)
        sc_orcl_250 = ms.evaluate_stock_scorecard(
            "BE", {}, {}, [], {"credit": {"orcl_5y_bp": "356.5"}}, today
        )
        sc_orcl_400 = ms.evaluate_stock_scorecard(
            "EROC", {}, {}, [], {"credit": {"orcl_5y_bp": "425.0"}}, today
        )
        self.assertEqual(sc_orcl_250["sizing_score"], -1)
        self.assertTrue(any("OFFTAKER CREDIT OVERHANG" in a for a in sc_orcl_250["desk_alerts"]))
        self.assertEqual(sc_orcl_400["sizing_score"], -2)
        self.assertTrue(any("OFFTAKER CREDIT ACUTE STRESS" in a for a in sc_orcl_400["desk_alerts"]))

        # INV-SC-7: Fresh XBRL <6Q runway deducts -1; FPI lag suppresses it; OCF/NI <60% + |idio_z|>=2.2 emit info notes
        sc_xbrl_fresh = ms.evaluate_stock_scorecard(
            "BE",
            {},
            {},
            [],
            {},
            today,
            sec_xbrl={"fpi_annual_lag": False, "cash_runway_q": 4.2, "cash_conversion_pct": 52.3, "net_income": 521e6},
            factor_beta={"primary_etf": "GRID", "primary": {"idio_1d_pct": -8.4, "idio_z_1d": -2.6}},
        )
        self.assertEqual(sc_xbrl_fresh["sizing_score"], -2)
        self.assertEqual(sc_xbrl_fresh["sizing_directive"], "NO NEW ADDS / MACRO & EVENT VETO")
        joined = " ".join(sc_xbrl_fresh["desk_alerts"])
        self.assertIn("SHORT CASH RUNWAY (4.2Q", joined)
        self.assertIn("Working-capital drag (XBRL OCF/NI 52%", joined)
        self.assertIn("IDIOSYNCRATIC SHOCK", joined)

        sc_xbrl_fpi = ms.evaluate_stock_scorecard(
            "NBIS",
            {},
            {},
            [],
            {},
            today,
            sec_xbrl={"fpi_annual_lag": True, "cash_runway_q": 3.5, "cash_conversion_pct": 40.0, "net_income": 100e6},
        )
        self.assertEqual(sc_xbrl_fpi["sizing_score"], 0)
        self.assertFalse(any("SHORT CASH RUNWAY" in a for a in sc_xbrl_fpi["desk_alerts"]))

    def test_v4_cross_monitor_wow_deltas_and_energy_fuel(self) -> None:
        import tempfile

        # INV-XM-5: _load_csv_snapshot computes exact WoW deltas from [4, 14]-day prior row
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "ai-credit-history.csv"
            p.write_text(
                "date,crwv_5y_bp,orcl_5y_bp\n"
                "2026-12-17,1175.2,355.5\n"
                "2026-12-24,1154.4,356.5\n",
                encoding="utf-8",
            )
            snap = ms._load_csv_snapshot(
                p, ref_date=dt.date(2026, 12, 28), wow_cols=("crwv_5y_bp", "orcl_5y_bp")
            )
            wow = snap["_meta"]["wow_deltas"]
            self.assertAlmostEqual(wow["crwv_5y_bp"], -20.8, places=1)
            self.assertAlmostEqual(wow["orcl_5y_bp"], 1.0, places=1)

        # INV-XM-5: fetch_natgas_fuel_context isolates zero-key mode from cached Tauric NG quotes
        ref = dt.date(2026, 12, 28)
        fs: dict[str, dict[str, object]] = {}
        with mock.patch.object(ms, "_read_daily_cache", return_value={"ng_price": 2.75, "ng_chg_1m_pct": -15.0}):
            res_zero = ms.fetch_natgas_fuel_context(
                "",
                benchmark_etfs={"UNG": {"Price": "8.96", "Perf Week": "-11.8%", "Perf Month": "-13.0%"}},
                ref_date=ref,
                feed_states=fs,
            )
        self.assertIsNotNone(res_zero)
        self.assertNotIn("ng_price", res_zero)
        self.assertEqual(res_zero["ung_price"], "8.96")
        self.assertEqual(fs["energy_fuel"]["source"], "Fuel Input (`UNG $0 Proxy`)")

        # INV-XM-3: Rendered BE markdown surfaces GPU demand pulse, Power Fuel Input, and US HY CCC OAS
        now_utc = dt.datetime(2026, 12, 28, 22, 45, tzinfo=dt.timezone.utc)
        cfg_be = ms.StockConfig(ticker="BE", company_name="Bloom Energy", sec_cik="0001664703")
        ctx = {
            "gpu": {"date": "2026-12-28", "settle_b300": "8.08", "coreweave_b300": "18.80", "_meta": {"date": "2026-12-28", "stale": False, "col_dates": {}, "wow_deltas": {}}},
            "credit": {"date": "2026-12-24", "orcl_5y_bp": "356.5", "_meta": {"date": "2026-12-24", "stale": False, "col_dates": {}, "wow_deltas": {"orcl_5y_bp": 1.0}}},
            "positioning": {"date": "2026-12-24", "regime": "FRAGILE / TRIGGER CLIFF", "vix": "14.8", "skew": "152.3", "cta_weighted_score": "-7", "pm_score": "-11", "ccc_oas_bp": "1332", "_meta": {"date": "2026-12-24", "stale": False, "col_dates": {}, "wow_deltas": {}}},
        }
        md = ms.build_markdown(
            None,
            {"Price": "209.70", "Short Float": "8.57%"},
            {},
            {},
            [],
            [],
            now_utc,
            [],
            ctx,
            config=cfg_be,
            energy_fuel={"ung_price": "8.96", "ung_1w": "-11.8%", "ung_1m": "-13.0%"},
        )
        self.assertIn("AI Compute Demand Pulse (GPU Spot Rent)", md)
        self.assertIn("Power Fuel Input", md)
        self.assertIn("US HY CCC OAS **1,332 bp** [DISTRESSED]", md)

    def test_v4_form4_upc_derivatives_and_html_badges(self) -> None:
        # INV-SEC-7: Up-C Form 4 with 0 Class A remaining + 1,925,460 derivative/Up-C units
        upc_xml = b"""<?xml version="1.0"?>
        <ownershipDocument>
          <aff10b5One>1</aff10b5One>
          <reportingOwner>
            <reportingOwnerId><rptOwnerName>Froutan Paul</rptOwnerName></reportingOwnerId>
            <reportingOwnerRelationship><isOfficer>1</isOfficer><officerTitle>Chief Operating Officer</officerTitle></reportingOwnerRelationship>
          </reportingOwner>
          <nonDerivativeTable>
            <nonDerivativeTransaction>
              <transactionCoding><transactionCode>S</transactionCode></transactionCoding>
              <transactionAmounts>
                <transactionShares><value>100000</value></transactionShares>
                <transactionPricePerShare><value>8.14</value></transactionPricePerShare>
                <transactionAcquiredDisposedCode><value>D</value></transactionAcquiredDisposedCode>
              </transactionAmounts>
              <postTransactionAmounts><sharesOwnedFollowingTransaction><value>0</value></sharesOwnedFollowingTransaction></postTransactionAmounts>
            </nonDerivativeTransaction>
          </nonDerivativeTable>
          <derivativeTable>
            <derivativeHolding>
              <postTransactionAmounts><sharesOwnedFollowingTransaction><value>1925460</value></sharesOwnedFollowingTransaction></postTransactionAmounts>
            </derivativeHolding>
          </derivativeTable>
        </ownershipDocument>"""
        parsed = ms.parse_form4_xml(upc_xml)
        self.assertEqual(parsed["post_common_shares"], 0)
        self.assertEqual(parsed["post_derivative_shares"], 1_925_460)
        self.assertIn("holds 0 Class A + 1,925,460 derivative/Up-C units after", parsed["summary"])
        self.assertIn("[10b5-1]", parsed["summary"])

        # INV-SEC-4 & INV-SEC-7: Cover-page boilerplate rejection + SEC_FILING_EVENT_BADGES
        html_doc = b"""<html><body>
          <p>Former name, former address and former fiscal year, if changed since last report: N/A</p>
          <p>Securities registered pursuant to Section 12(b) of the Act:</p>
          <p>Class A common stock, par value $0.01 per share</p>
          <p>Company entered into a 400 MW power purchase agreement and priced $1.0 billion convertible senior notes with capped call transactions.</p>
        </body></html>"""
        summary = ms.summarize_html_filing(html_doc, form="8-K", items=["1.01"])
        self.assertIsNotNone(summary)
        self.assertNotIn("Former name", summary)
        self.assertNotIn("Securities registered", summary)
        self.assertNotIn("par value", summary)
        self.assertIn("Item 1.01", summary)
        self.assertIn("[CONVERTIBLE / DEBT]", summary)
        self.assertIn("[PPA / CONTRACT]", summary)

    def test_v4_news_semantic_dedup_nonlatin_and_ai_dc_catalysts(self) -> None:
        # INV-NEWS-3: Possessive normalization + stop-word Jaccard >= 0.55 collapses cross-wire rewrites
        s1 = ms.normalize_headline_key("Mizuho’s Jordan Klein Names Bloom Energy Top Long Idea for 2027 - Yahoo Finance")
        s2 = ms.normalize_headline_key("Bloom Energy stock: Mizuho names top 2027 long idea - AD HOC NEWS")
        self.assertGreaterEqual(ms._token_jaccard(s1, s2), 0.55)

        # INV-NEWS-6: Non-Latin reprint suppression when English headline exists
        rss_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0"><channel>
          <item><title>Bloom Energy signs 500 MW ERCOT behind-the-meter PPA with hyperscaler - Reuters</title><link>https://ex.com/1</link><pubDate>Mon, 28 Dec 2026 15:00:00 GMT</pubDate><source>Reuters</source></item>
          <item><title>Bloom Energy \xeb\xb8\x94\xeb\xa3\xb8\xec\x97\x90\xeb\x84\x88\xec\xa7\x80 PPA - \xed\x95\x9c\xea\xb5\xad\xea\xb2\xbd\xec\xa0\x9c</title><link>https://ex.com/2</link><pubDate>Mon, 28 Dec 2026 16:00:00 GMT</pubDate><source>\xed\x95\x9c\xea\xb5\xad\xea\xb2\xbd\xec\xa0\x9c</source></item>
          <item><title>Bloom Energy prices convertible senior notes with capped call financing - Bloomberg</title><link>https://ex.com/3</link><pubDate>Mon, 28 Dec 2026 14:00:00 GMT</pubDate><source>Bloomberg</source></item>
        </channel></rss>"""
        with mock.patch.object(ms, "http_get", return_value=rss_xml):
            items = ms.fetch_news(
                "BE",
                dt.datetime(2026, 12, 28, 18, 0, tzinfo=dt.timezone.utc),
                company_name="Bloom Energy",
                api_key="",
            )
        self.assertEqual(len(items), 2)
        self.assertFalse(any(ms._has_non_latin_script(it["title"]) for it in items))
        all_tags = {t for it in items for t in it["tags"]}
        self.assertIn("CAPACITY / DC", all_tags)
        self.assertIn("CONTRACTS", all_tags)
        self.assertIn("FINANCING", all_tags)

    def test_v4_coverage_boundary_fpi_and_yahoo_ohlcv(self) -> None:
        # INV-AUD-1 & INV-AUD-2: YahooChart $0 OHLCV label, FPI 20-F XBRL lag disclosure, and AI thesis verification caveat
        y_boundary = "\n".join(
            ms.build_coverage_boundary(
                ms.resolve_ticker_profile("BE"),
                tauric_ohlcv_active=True,
                ohlcv_source="YahooChart",
                tauric_options_active=False,
                tauric_analyst_active=False,
                xbrl_fpi_lag=False,
            )
        )
        self.assertIn("Yahoo Chart (`$0`) 260D split-adjusted OHLCV", y_boundary)
        self.assertNotIn("Foreign Private Issuer (`20-F`)", y_boundary)

        fpi_boundary = "\n".join(
            ms.build_coverage_boundary(
                ms.resolve_ticker_profile("NBIS"),
                tauric_ohlcv_active=True,
                ohlcv_source="Tauric",
                tauric_options_active=True,
                tauric_analyst_active=True,
                xbrl_fpi_lag=True,
            )
        )
        self.assertIn("Foreign Private Issuer (`20-F`) XBRL Cadence", fpi_boundary)
        self.assertIn("third-party AI thesis narratives should always be verified against primary SEC filings", fpi_boundary)

    def test_finviz_403_short_circuit_and_etf_cache(self) -> None:
        def _http_403(url: str) -> Exception:
            req = httpx.Request("GET", url)
            resp = httpx.Response(403, request=req)
            return httpx.HTTPStatusError("403 Forbidden", request=req, response=resp)

        seen_peer_urls: list[str] = []

        def fake_peer_get(url: str, timeout: int = 16, **kwargs: object) -> bytes:
            seen_peer_urls.append(url)
            raise _http_403(url)

        with mock.patch.object(ms, "http_get", side_effect=fake_peer_get), mock.patch.object(ms.time, "sleep"):
            rows = ms.fetch_finviz_batch_peers([("CRWV", "CoreWeave"), ("IREN", "IREN")])
        self.assertEqual(rows, [])
        # 1 screener.ashx v=152 call (no 4 legacy retries) + 1 quote.ashx fallback call (stops on 403)
        self.assertEqual(len([u for u in seen_peer_urls if "screener.ashx" in u]), 1)
        self.assertEqual(len([u for u in seen_peer_urls if "quote.ashx" in u]), 1)

        seen_etf_urls: list[str] = []

        def fake_etf_403(url: str, timeout: int = 16, **kwargs: object) -> bytes:
            seen_etf_urls.append(url)
            raise _http_403(url)

        with mock.patch.object(ms, "http_get", side_effect=fake_etf_403), mock.patch.object(ms.time, "sleep"):
            etf_res = ms.fetch_benchmark_etfs(("SPY", "QQQ"))
        self.assertEqual(etf_res, {})
        self.assertEqual(len(seen_etf_urls), 1)

        cache_store: dict[str, object] = {}
        fetch_calls = 0

        def fake_etf_view(view: str, tickers: list[str], columns: str = "") -> dict[str, dict[str, str]]:
            nonlocal fetch_calls
            fetch_calls += 1
            return {tk: {"price": "500.00", "perf1w": "1.2%"} for tk in tickers}

        ref_day = dt.date(2026, 12, 29)
        with (
            mock.patch.object(ms, "_fetch_finviz_screener_view", side_effect=fake_etf_view),
            mock.patch.object(ms, "_read_daily_cache", side_effect=lambda k, d: cache_store.get(k)),
            mock.patch.object(ms, "_write_daily_cache", side_effect=lambda k, v, d: cache_store.__setitem__(k, v)),
            mock.patch.object(ms.time, "sleep"),
        ):
            first = ms.fetch_benchmark_etfs(("SPY", "QQQ"), ref_date=ref_day)
            second = ms.fetch_benchmark_etfs(("SPY", "QQQ"), ref_date=ref_day)
        self.assertEqual(first, second)
        self.assertEqual(first["SPY"]["Price"], "500.00")
        self.assertEqual(fetch_calls, len(ms.FINVIZ_ETF_VIEWS))

    def test_v42_xbrl_trajectories_revisions_own_valuation_90d_insider_and_dedup(self) -> None:
        import tempfile

        today = dt.date(2026, 12, 28)

        # 1A. Multi-quarter SEC XBRL trajectories (RPO QoQ/YoY, rev YoY, GM bps, OCF/NI pp, CapEx/Rev pp, diluted shares YoY)
        xbrl_payload = {
            "facts": {
                "us-gaap": {
                    "CashAndCashEquivalentsAtCarryingValue": {
                        "units": {"USD": [{"end": "2026-09-30", "filed": "2026-11-05", "form": "10-Q", "val": 1_000e6}]}
                    },
                    "RevenueRemainingPerformanceObligation": {
                        "units": {
                            "USD": [
                                {"end": "2025-09-30", "filed": "2025-11-05", "form": "10-Q", "val": 1_000e6},
                                {"end": "2026-06-30", "filed": "2026-08-05", "form": "10-Q", "val": 1_250e6},
                                {"end": "2026-09-30", "filed": "2026-11-05", "form": "10-Q", "val": 1_500e6},
                            ]
                        }
                    },
                    "Revenues": {
                        "units": {
                            "USD": [
                                {"start": "2025-01-01", "end": "2025-09-30", "filed": "2025-11-05", "form": "10-Q", "val": 400e6},
                                {"start": "2026-01-01", "end": "2026-09-30", "filed": "2026-11-05", "form": "10-Q", "val": 500e6},
                            ]
                        }
                    },
                    "GrossProfit": {
                        "units": {
                            "USD": [
                                {"start": "2025-01-01", "end": "2025-09-30", "filed": "2025-11-05", "form": "10-Q", "val": 160e6},
                                {"start": "2026-01-01", "end": "2026-09-30", "filed": "2026-11-05", "form": "10-Q", "val": 225e6},
                            ]
                        }
                    },
                    "NetCashProvidedByUsedInOperatingActivities": {
                        "units": {
                            "USD": [
                                {"start": "2025-01-01", "end": "2025-09-30", "filed": "2025-11-05", "form": "10-Q", "val": 40e6},
                                {"start": "2026-01-01", "end": "2026-09-30", "filed": "2026-11-05", "form": "10-Q", "val": 80e6},
                            ]
                        }
                    },
                    "ProfitLoss": {
                        "units": {
                            "USD": [
                                {"start": "2025-01-01", "end": "2025-09-30", "filed": "2025-11-05", "form": "10-Q", "val": 50e6},
                                {"start": "2026-01-01", "end": "2026-09-30", "filed": "2026-11-05", "form": "10-Q", "val": 80e6},
                            ]
                        }
                    },
                    "PaymentsToAcquirePropertyPlantAndEquipment": {
                        "units": {
                            "USD": [
                                {"start": "2025-01-01", "end": "2025-09-30", "filed": "2025-11-05", "form": "10-Q", "val": 80e6},
                                {"start": "2026-01-01", "end": "2026-09-30", "filed": "2026-11-05", "form": "10-Q", "val": 75e6},
                            ]
                        }
                    },
                    "WeightedAverageNumberOfDilutedSharesOutstanding": {
                        "units": {
                            "shares": [
                                {"start": "2025-01-01", "end": "2025-09-30", "filed": "2025-11-05", "form": "10-Q", "val": 100e6},
                                {"start": "2026-01-01", "end": "2026-09-30", "filed": "2026-11-05", "form": "10-Q", "val": 115e6},
                            ]
                        }
                    },
                }
            }
        }
        xb = ms.parse_sec_xbrl_fundamentals(xbrl_payload, ref_date=today)
        self.assertAlmostEqual(xb["rpo_qoq_pct"], 20.0, places=1)
        self.assertAlmostEqual(xb["rpo_yoy_pct"], 50.0, places=1)
        self.assertAlmostEqual(xb["rev_yoy_pct"], 25.0, places=1)
        self.assertAlmostEqual(xb["gm_pct"], 45.0, places=1)
        self.assertEqual(xb["gm_yoy_bps"], 500)
        self.assertAlmostEqual(xb["cash_conversion_yoy_pp"], 20.0, places=1)
        self.assertAlmostEqual(xb["capex_intensity_yoy_pp"], -5.0, places=1)
        self.assertAlmostEqual(xb["shares_yoy_pct"], 15.0, places=1)

        # Missing prior periods return None without fabricating
        xb_min = ms.parse_sec_xbrl_fundamentals(
            {"facts": {"us-gaap": {"CashAndCashEquivalentsAtCarryingValue": {"units": {"USD": [{"end": "2026-09-30", "filed": "2026-11-05", "form": "10-Q", "val": 50e6}]}}}}},
            ref_date=today,
        )
        self.assertIsNone(xb_min["rpo_yoy_pct"])
        self.assertIsNone(xb_min["rev_yoy_pct"])
        self.assertIsNone(xb_min["shares_yoy_pct"])

        # 1A dei instant shares fallback
        xb_dei = ms.parse_sec_xbrl_fundamentals(
            {
                "facts": {
                    "us-gaap": {"CashAndCashEquivalentsAtCarryingValue": {"units": {"USD": [{"end": "2026-09-30", "filed": "2026-11-05", "form": "10-Q", "val": 50e6}]}}},
                    "dei": {"EntityCommonStockSharesOutstanding": {"units": {"shares": [{"end": "2025-09-30", "filed": "2025-11-05", "form": "10-Q", "val": 50e6}, {"end": "2026-09-30", "filed": "2026-11-05", "form": "10-Q", "val": 55e6}]}}},
                }
            },
            ref_date=today,
        )
        self.assertAlmostEqual(xb_dei["shares_yoy_pct"], 10.0, places=1)

        # 1B. load_prior_stock_snapshot (m1/m3/history_stats), own_val min_obs=15, and 1M/3M revisions + turnaround guard
        with tempfile.TemporaryDirectory() as tmp:
            csv_p = Path(tmp) / "stocks-history.csv"
            for i in range(1, 20):
                d = (today - dt.timedelta(days=i * 5)).isoformat()
                ms.update_stocks_history_csv(
                    csv_p,
                    {
                        "date": d,
                        "ticker": "BE",
                        "ev_sales": 10.0 + i * 0.5,
                        "fwd_pe": 20.0 + i,
                        "pb": 5.0 + i * 0.2,
                        "target_mean": 200.0 if i >= 6 else 220.0,
                        "fwd_eps": -0.50 if i >= 14 else 2.00,
                        "short_float_pct": 10.0 + i * 0.1,
                    },
                )
            prior = ms.load_prior_stock_snapshot(csv_p, "BE", today.isoformat())
            self.assertIn("m1", prior)
            self.assertIn("m3", prior)
            self.assertGreaterEqual(prior["history_stats"]["obs_count"], 15)

        ov_empty = ms.compute_own_valuation_context(15.0, 25.0, 6.0, {"ev_sales_series": [10.0] * 14})
        self.assertEqual(ov_empty, {})
        ov_full = ms.compute_own_valuation_context(15.0, 25.0, 6.0, prior["history_stats"])
        self.assertIn("ev_sales_pctl", ov_full)
        self.assertIn("fwd_pe_pctl", ov_full)
        self.assertIn("pb_pctl", ov_full)

        cons = ms.reconcile_analyst_consensus(
            200.0,
            {"Target Price": "240.00", "Short Float": "8.0%"},
            {},
            {"target_mean": 240.0, "forward_eps": 2.20},
            prior,
        )
        self.assertAlmostEqual(cons["revisions"]["1m"]["tgt_pct"], 20.0, places=1)
        self.assertAlmostEqual(cons["revisions"]["1m"]["fwd_eps_pct"], 10.0, places=1)
        self.assertTrue(cons["revisions"]["3m"]["eps_turnaround"])
        self.assertIsNone(cons["revisions"]["3m"]["fwd_eps_pct"])

        # 1C. 90-day cumulative Form 4 analysis (% float & max % stake sold)
        filings_90d = [
            {
                "form": "4",
                "date": (today - dt.timedelta(days=25)).isoformat(),
                "description": "CFO sold",
                "url": "https://www.sec.gov/Archives/edgar/data/1664703/f4-1.xml",
                "meta": {"owner": "Alice CFO", "is_10b5_1": False, "open_market_sale_shares": 100_000, "open_market_sale_usd": 3_000_000, "post_common_shares": 400_000, "post_derivative_shares": 0},
            },
            {
                "form": "4",
                "date": (today - dt.timedelta(days=45)).isoformat(),
                "description": "CEO sold",
                "url": "https://www.sec.gov/Archives/edgar/data/1664703/f4-2.xml",
                "meta": {"owner": "Bob CEO", "is_10b5_1": False, "open_market_sale_shares": 150_000, "open_market_sale_usd": 3_500_000, "post_common_shares": 850_000, "post_derivative_shares": 0},
            },
        ]
        ins = ms.extract_insider_signals(filings_90d, today, shs_float=40_000_000)
        self.assertFalse(ins["cluster_discretionary"])  # outside 14d
        self.assertTrue(ins["sustained_discretionary_selling_90d"])  # 2 discr >= $5M and 0.625% float
        self.assertAlmostEqual(ins["sale_pct_of_float_90d"], 0.625, places=3)
        self.assertAlmostEqual(ins["max_seller_pct_sold_90d"], 20.0, places=1)

        # 10b5-1-only sale >=0.50% of float MUST NOT trigger sustained_discretionary_selling_90d
        filings_10b5_only = [
            {
                "form": "4",
                "date": (today - dt.timedelta(days=20)).isoformat(),
                "description": "CEO sold [10b5-1]",
                "meta": {"owner": "Bob CEO", "is_10b5_1": True, "open_market_sale_shares": 320_000, "open_market_sale_usd": 8_000_000, "post_common_shares": 680_000, "post_derivative_shares": 0},
            },
        ]
        ins_plan = ms.extract_insider_signals(filings_10b5_only, today, shs_float=40_000_000)
        self.assertAlmostEqual(ins_plan["sale_pct_of_float_90d"], 0.8, places=3)
        self.assertFalse(ins_plan["sustained_discretionary_selling_90d"])

        # 2A. Macro Signal 7/8 de-duplication & [-12, +7] ceiling & FPI suppression
        sc_dedup = ms.evaluate_stock_scorecard(
            "BE",
            {"SMA50": "5.0%", "SMA200": "10.0%"},
            {},
            [],
            {"fedwatch": {"real_10y": "2.87"}, "positioning": {"regime": "FRAGILE / TRIGGER CLIFF", "pm_score": "-10"}},
            today,
        )
        # +2 uptrend -1 real_10y (s7_deducted=1) -1 FRAGILE (NO extra -1 for pm_score <= -8!) = 0
        # P0 cap_veto: pm_score <= -10 enforces NO NEW ADDS even when score is 0
        self.assertEqual(sc_dedup["sizing_score"], 0)
        self.assertEqual(sc_dedup["sizing_directive"], "NO NEW ADDS / MACRO & EVENT VETO")
        macro_flags = [f for f in sc_dedup["risk_flags"] if "MACRO FLOWS:" in f]
        self.assertEqual(len(macro_flags), 1)
        self.assertIn("`FRAGILE / TRIGGER CLIFF` / `MAX DEFENSIVE` · PM -10 — no new adds", macro_flags[0])
        self.assertEqual(" ".join(sc_dedup["desk_alerts"]).count("PM -10"), 1)

        sc_no_s7 = ms.evaluate_stock_scorecard(
            "BE",
            {"SMA50": "5.0%", "SMA200": "10.0%"},
            {},
            [],
            {"positioning": {"regime": "FRAGILE / TRIGGER CLIFF", "pm_score": "-10"}},
            today,
        )
        # +2 uptrend -1 FRAGILE -1 pm_score <= -8 (since s7_deducted==0) = 0
        self.assertEqual(sc_no_s7["sizing_score"], 0)

        sc_fpi_lag = ms.evaluate_stock_scorecard(
            "NBIS",
            {"SMA50": "5.0%", "SMA200": "10.0%"},
            {},
            [],
            {},
            today,
            sec_xbrl={"fpi_annual_lag": True, "shares_yoy_pct": 25.0, "rpo_yoy_pct": 50.0},
        )
        # +2 uptrend only; lagged 20-F XBRL dilution/inflection contribute 0 pts
        self.assertEqual(sc_fpi_lag["sizing_score"], 2)

        sc_max_bull = ms.evaluate_stock_scorecard(
            "BE",
            {"SMA50": "5.0%", "SMA200": "10.0%"},
            {},
            [{"form": "4", "date": today.isoformat(), "description": "CEO bought 10,000 shares"}],
            {"positioning": {"regime": "ASYMMETRIC LONG"}},
            today,
            exec_m={"vrp": -8.0, "iv_30d": 65.0},
            sec_xbrl={"fpi_annual_lag": False, "rpo_yoy_pct": 50.0, "gm_yoy_bps": 400, "rev_yoy_pct": 30.0},
            consensus={"revisions": {"1m": {"tgt_pct": 12.0, "fwd_eps_pct": 8.0}}},
        )
        self.assertEqual(sc_max_bull["sizing_score"], 7)  # +2 +1 +1 +1 +1 +1 = +7

        # 2A. build_markdown renders new v4.2 sections + webhook summary includes them + server.js regex safe
        md = ms.build_markdown(
            {"price": 200.0, "change_pct": 1.5},
            {"Price": "200.00", "Market Cap": "20.00B", "Enterprise Value": "20.50B", "Sales": "1.00B", "Forward P/E": "25.00", "P/B": "6.00", "Target Price": "240.00", "Shs Float": "40M", "Rel Volume": "0.42", "SMA50": "5.0%", "SMA200": "10.0%"},
            {},
            {},
            filings_90d,
            [],
            dt.datetime(2026, 12, 28, 22, 0, tzinfo=dt.timezone.utc),
            config=ms.StockConfig(ticker="BE", sec_cik="0001664703"),
            sec_xbrl=xb,
            prior_snapshot=prior,
            tauric_analyst={"strong_buy": 5, "buy": 3, "hold": 2, "sell": 0, "strong_sell": 0, "target_mean": 240.0, "forward_eps": 2.20},
        )
        self.assertIn("range -12..+7", md)
        self.assertIn("> **Execution Timing Flags:**", md)
        self.assertIn("XBRL Multi-Q Trajectory", md)
        self.assertIn("1M Rev:", md)
        self.assertIn("90D Form 4:", md)
        self.assertIn("pctl /", md)
        self.assertIn("Shares YoY **+15.0%** ⚠️", md)
        hook = ms.format_webhook_summary(md)
        self.assertIn("XBRL Multi-Q Trajectory", hook)
        self.assertIn("Execution Timing Flags", hook)

    def test_p0_p1_vetoes_caps_greeks_hysteresis_and_history_score(self) -> None:
        today = dt.date(2026, 12, 28)

        # 1. _ols_beta_regression caps pair hedge at 150 while preserving raw hedge
        b_pts = [(today - dt.timedelta(days=40 - i), 100.0 * (1.005 ** i) * (1.01 if i % 2 == 0 else 0.99)) for i in range(30)]
        s_pts = [(today - dt.timedelta(days=40 - i), 100.0 * (1.012 ** i) * (1.022 if i % 2 == 0 else 0.978)) for i in range(30)]
        reg = ms._ols_beta_regression(s_pts, b_pts)
        self.assertIsNotNone(reg)
        assert reg is not None
        self.assertTrue(reg["hedge_capped"])
        self.assertEqual(reg["hedge_per_100"], 150)
        self.assertGreater(reg["hedge_per_100_raw"], 150)

        # 2. parse_tauric_options_chain_greeks ignores zero-bid quotes
        rows_zero_bid = {
            "underlying": {"close": 100.0},
            "data": [
                {"contract": {"strike": 100, "right": "call"}, "implied_volatility": 0.60, "delta": 0.50, "gamma": 0.02, "open_interest": 1000, "book": {"bid": 0.0, "ask": 5.0}},
                {"contract": {"strike": 100, "right": "put"}, "implied_volatility": 0.62, "delta": -0.50, "gamma": 0.02, "open_interest": 1000, "book": {"bid": 4.0, "ask": 4.4}},
            ],
        }
        gr = ms.parse_tauric_options_chain_greeks(rows_zero_bid, spot_fallback=100.0)
        # Only put has bid > 0; spread = (4.4-4.0)/4.2 = 9.52% (not polluted by zero-bid call's 200%)
        self.assertIsNotNone(gr["atm_ba_pct"])
        self.assertLess(gr["atm_ba_pct"], 12.0)

        # 3. parse_tauric_options_positioning prefers ~30D next expiry for exec_atm_ba_pct
        front_chain = {
            "underlying": {"close": 100.0},
            "data": [
                {"contract": {"strike": 100, "right": "call"}, "implied_volatility": 0.60, "delta": 0.50, "gamma": 0.02, "open_interest": 500, "book": {"bid": 2.0, "ask": 3.0}},
                {"contract": {"strike": 100, "right": "put"}, "implied_volatility": 0.60, "delta": -0.50, "gamma": 0.02, "open_interest": 500, "book": {"bid": 2.0, "ask": 3.0}},
            ],
        }
        next_chain = {
            "underlying": {"close": 100.0},
            "data": [
                {"contract": {"strike": 100, "right": "call"}, "implied_volatility": 0.55, "delta": 0.50, "gamma": 0.015, "open_interest": 800, "book": {"bid": 5.0, "ask": 5.2}},
                {"contract": {"strike": 100, "right": "put"}, "implied_volatility": 0.55, "delta": -0.50, "gamma": 0.015, "open_interest": 800, "book": {"bid": 5.0, "ask": 5.2}},
            ],
        }
        t_pos = ms.parse_tauric_options_positioning(
            "BE",
            {"data": [{"volume": {"call": 750, "put": 750}, "open_interest": {"call": 2500, "put": 2500}}]},
            {
                "underlying": {"close": 100.0},
                "data": [
                    {"expiry": "2027-01-02", "volume": {"call": 400, "put": 400}},
                    {"expiry": "2027-01-30", "volume": {"call": 350, "put": 350}},
                ],
            },
            {"data": []},
            front_chain_payload=front_chain,
            next_chain_payload=next_chain,
        )
        self.assertIsNotNone(t_pos["next_atm_ba_pct"])
        self.assertEqual(t_pos["exec_atm_ba_pct"], t_pos["next_atm_ba_pct"])
        self.assertGreater(t_pos["front_atm_ba_pct"], t_pos["exec_atm_ba_pct"])

        # 4. recommend_stock_trade_expression: defensive no-calls + opt_unverified fail-closed
        ex_def = ms.recommend_stock_trade_expression(
            {"sizing_directive": "QUARTER WEIGHT / DEFENSIVE (0.25x)", "setup_trend": "DOWNTREND (<50D & <200D)"},
            {"vrp": -12.0, "iv_30d": 55.0},
            {"iv_rank": "10"},
            {"exec_atm_ba_pct": 3.0},
        )
        self.assertNotIn("stock-replacement calls", ex_def.lower())
        self.assertIn("defensive posture", ex_def.lower())
        self.assertIn("protective put spreads", ex_def.lower())
        self.assertIn("avoid naked call-spread chasing", ex_def.lower())

        ex_unv = ms.recommend_stock_trade_expression(
            {"sizing_directive": "STANDARD WEIGHT (0.75x–1.0x)"},
            {"vrp": -12.0, "iv_30d": 55.0},
            {"opt_unverified": "true", "iv_rank": "10"},
            None,
        )
        self.assertIn("Cash delta only", ex_unv)
        self.assertIn("options liquidity unverified", ex_unv)

        # 5. compute_execution_metrics uses max(iv_30d, rv_1m) for 1σ weekly move
        em_rv = ms.compute_execution_metrics(
            100.0,
            {"Price": "100.00", "Volatility": "4.0% 5.0%"},
            {"iv_30d": "40.0", "opt_stale": "false"},
            earnings_info={},
        )
        self.assertGreater(em_rv["rv_1m"], 40.0)
        self.assertEqual(em_rv["wk_move_basis"], "RV")
        self.assertAlmostEqual(em_rv["wk_move_pct"], round(em_rv["rv_1m"] / (52.0 ** 0.5), 1), places=1)

        # 6. Fresh 20-F sets fpi_annual_lag=False while keeping is_fpi_20f=True
        xbrl_20f = {
            "facts": {
                "us-gaap": {
                    "CashAndCashEquivalentsAtCarryingValue": {
                        "units": {"USD": [{"val": 500_000_000, "end": "2026-09-30", "form": "20-F", "filed": "2026-10-15"}]}
                    },
                    "Revenues": {
                        "units": {"USD": [{"val": 400_000_000, "start": "2025-10-01", "end": "2026-09-30", "form": "20-F", "filed": "2026-10-15"}]}
                    },
                }
            }
        }
        parsed_20f = ms.parse_sec_xbrl_fundamentals(xbrl_20f, ref_date=today)
        self.assertIsNotNone(parsed_20f)
        assert parsed_20f is not None
        self.assertFalse(parsed_20f["fpi_annual_lag"])
        self.assertTrue(parsed_20f["is_fpi_20f"])

        # 7. 8-K Item 2.04 debt default (-3, cap_veto) & material dilution (cap_veto)
        filings_default = [{"form": "8-K", "date": "2026-12-20", "items": ["2.04"], "description": "Item 2.04 Triggering Events"}]
        ins_def = ms.extract_insider_signals(filings_default, today)
        self.assertTrue(ins_def["debt_default_8k_30d"])
        sc_def = ms.evaluate_stock_scorecard("BE", {"SMA50": "5.0%", "SMA200": "10.0%"}, {}, filings_default, {}, today)
        self.assertEqual(sc_def["sizing_score"], -1)  # +2 uptrend - 3 Item 2.04
        self.assertTrue(sc_def["cap_veto"])
        self.assertEqual(sc_def["sizing_directive"], "NO NEW ADDS / MACRO & EVENT VETO")

        filings_dil = [{"form": "424B5", "date": "2026-12-20", "description": "Equity offering"}]
        sc_dil = ms.evaluate_stock_scorecard("BE", {"SMA50": "5.0%", "SMA200": "10.0%"}, {}, filings_dil, {}, today)
        self.assertTrue(sc_dil["cap_veto"])
        self.assertEqual(sc_dil["sizing_directive"], "NO NEW ADDS / MACRO & EVENT VETO")

        # 8. Stale upstream CSV fails closed to NO NEW ADDS
        sc_stale = ms.evaluate_stock_scorecard(
            "BE",
            {"SMA50": "5.0%", "SMA200": "10.0%"},
            {},
            [],
            {"fedwatch": {"_meta": {"stale": True, "age_days": 10}, "real_10y": "2.00"}},
            today,
        )
        self.assertTrue(sc_stale["cap_veto"])
        self.assertEqual(sc_stale["sizing_directive"], "NO NEW ADDS / MACRO & EVENT VETO")

        # 9. ai_neocloud GPU impairment (-1, cap_half), systemic credit contagion (cap_quarter), CAUTIOUS neocloud (cap_veto)
        sc_gpu = ms.evaluate_stock_scorecard(
            "NBIS",
            {"SMA50": "5.0%", "SMA200": "10.0%"},
            {},
            [],
            {"gpu": {"collateral_impairment": True, "worst_gpu_drift_pct": "-10.5", "worst_list_to_settle_pct": "-32.0"}},
            today,
        )
        self.assertEqual(sc_gpu["sizing_score"], 1)  # +2 - 1
        self.assertEqual(sc_gpu["sizing_directive"], "HALF WEIGHT / TACTICAL ONLY (0.5x)")

        sc_sys = ms.evaluate_stock_scorecard(
            "BE",
            {"SMA50": "5.0%", "SMA200": "10.0%"},
            {},
            [],
            {"credit": {"hyperscaler_bond_5y_bp": "92.0", "transmission_stage": "SYSTEMIC HYPERSCALER CONTAGION"}},
            today,
        )
        self.assertEqual(sc_sys["sizing_score"], 0)  # +2 - 2
        self.assertEqual(sc_sys["sizing_directive"], "QUARTER WEIGHT / DEFENSIVE (0.25x)")

        sc_caut = ms.evaluate_stock_scorecard(
            "NBIS",
            {"SMA50": "5.0%", "SMA200": "10.0%"},
            {},
            [],
            {"credit": {"desk_directive": "CAUTIOUS / NO NEW NEOCLOUD ADDS"}},
            today,
        )
        self.assertTrue(sc_caut["cap_veto"])
        self.assertEqual(sc_caut["sizing_directive"], "NO NEW ADDS / MACRO & EVENT VETO")

        # 10. build_stock_history_row persists sizing_score & build_markdown renders hysteresis banner
        hrow = ms.build_stock_history_row(
            market_date=today,
            ticker="BE",
            quote={"price": 100.0},
            positioning={"Price": "100.00"},
            options_flow={},
            exec_m={"price": 100.0},
            tauric_analyst=None,
            setup_trend="UPTREND (>50D & >200D)",
            sizing_directive="STANDARD WEIGHT (0.75x–1.0x)",
            sizing_score=2,
        )
        self.assertEqual(hrow["sizing_score"], 2)
        self.assertIn("sizing_score", ms.STOCK_HISTORY_COLUMNS)

        md_hy = ms.build_markdown(
            {"price": 100.0, "change_pct": 1.0},
            {"Price": "100.00", "SMA50": "5.0%", "SMA200": "10.0%"},
            {},
            {},
            [],
            [],
            dt.datetime(2026, 12, 28, 22, 0, tzinfo=dt.timezone.utc),
            config=ms.StockConfig(ticker="BE", sec_cik="0001664703"),
            prior_snapshot={
                "recent_rows": [
                    {"date": "2026-12-26", "sizing_directive": "HALF WEIGHT / TACTICAL ONLY (0.5x)", "sizing_score": "-2"},
                    {"date": "2026-12-27", "sizing_directive": "HALF WEIGHT / TACTICAL ONLY (0.5x)", "sizing_score": "-1"},
                ]
            },
        )
        self.assertIn("> **Hysteresis / Confirmation:**", md_hy)
        self.assertIn("PENDING UPGRADE", md_hy)
        self.assertIn("> **Vol-Budget Weight Guide (pre-L1/L2):**", md_hy)

    def test_p2_pm_weight_guidance_and_banner(self) -> None:
        # Missing vol -> fail-safe guidance
        miss = ms.compute_pm_weight_guidance({"sizing_directive": "FULL WEIGHT", "setup_trend": "UPTREND"}, {})
        self.assertFalse(miss["available"])
        self.assertIn("Vol data unavailable", miss["summary_line"])

        # Low vol hits 10.0% cap
        low_vol = ms.compute_pm_weight_guidance(
            {"sizing_directive": "FULL WEIGHT (1.0x)", "setup_trend": "UPTREND (>50D & >200D)"},
            {"wk_move_pct": 4.0},
        )
        self.assertEqual(low_vol["w_vol_pct"], 10.0)
        self.assertEqual(low_vol["w_target_pct"], 10.0)
        self.assertEqual(low_vol["w_starter_pct"], 5.0)
        self.assertEqual(low_vol["drift_deadband_pct"], 2.0)

        # Higher vol (12.5% 1σ 1W -> W_vol = 8.0%) across all 5 directives
        g_no = ms.compute_pm_weight_guidance(
            {"sizing_directive": "NO NEW ADDS / MACRO & EVENT VETO", "setup_trend": "DOWNTREND"},
            {"wk_move_pct": 12.5},
        )
        self.assertEqual(g_no["w_target_pct"], 0.0)
        self.assertEqual(g_no["core_hold_cap_pct"], 2.0)
        self.assertEqual(g_no["drift_deadband_pct"], 1.0)

        g_qtr = ms.compute_pm_weight_guidance(
            {"sizing_directive": "QUARTER WEIGHT (0.25x)", "setup_trend": "DOWNTREND"},
            {"wk_move_pct": 12.5},
        )
        self.assertEqual(g_qtr["w_target_pct"], 2.0)

        g_half = ms.compute_pm_weight_guidance(
            {"sizing_directive": "HALF WEIGHT / TACTICAL ONLY (0.5x)", "setup_trend": "UPTREND"},
            {"wk_move_pct": 12.5},
        )
        self.assertEqual(g_half["w_target_pct"], 4.0)

        g_std_up = ms.compute_pm_weight_guidance(
            {"sizing_directive": "STANDARD WEIGHT (0.75x–1.0x)", "setup_trend": "UPTREND (>50D & >200D)"},
            {"wk_move_pct": 12.5},
        )
        self.assertEqual(g_std_up["w_target_pct"], 6.8)

        g_std_pb = ms.compute_pm_weight_guidance(
            {"sizing_directive": "STANDARD WEIGHT (0.75x–1.0x)", "setup_trend": "PULLBACK (<50D, >200D)"},
            {"wk_move_pct": 12.5},
        )
        self.assertEqual(g_std_pb["w_target_pct"], 6.0)

        # Fallback from iv_30d/rv_1m when wk_move_pct absent
        g_iv = ms.compute_pm_weight_guidance(
            {"sizing_directive": "FULL WEIGHT (1.0x)", "setup_trend": "UPTREND"},
            {"iv_30d": 72.1},
        )
        self.assertTrue(g_iv["available"])
        self.assertEqual(g_iv["w_vol_pct"], 10.0)

        # Webhook preserves Vol-Budget Weight Guide line
        md_wh = ms.format_webhook_summary("## BE\n> **Vol-Budget Weight Guide (pre-L1/L2):** W_vol **8.0%**\n")
        self.assertIn("Vol-Budget Weight Guide", md_wh)

    def test_audit_fixes_8k_item_204_rkt_cap_half_and_credit_scope(self) -> None:
        today = dt.date(2026, 12, 28)

        # 1. 4+-item HTML 8-K preserves Item 2.04 in meta["items"], summary, and triggers debt_default_8k_30d + NO NEW ADDS veto
        html_8k = b"""<html><body>
          <p>Item 1.01 Entry into a Material Definitive Agreement.</p>
          <p>Item 2.02 Results of Operations and Financial Condition.</p>
          <p>Item 5.02 Departure of Directors or Certain Officers.</p>
          <p>Item 2.04 Triggering Events That Accelerate or Increase a Direct Financial Obligation.</p>
          <p>Company received an acceleration notice under its senior credit facility exceeding $150 million.</p>
        </body></html>"""
        with mock.patch.object(ms, "http_get", return_value=html_8k):
            summary, meta = ms.summarize_sec_filing_detailed(
                "8-K",
                "https://www.sec.gov/Archives/edgar/data/1664703/0001/d8k.htm",
                items=["1.01", "2.02", "5.02", "2.04"],
            )
        self.assertIn("2.04", meta.get("items", []))
        self.assertIn("1.01", meta.get("items", []))
        self.assertIn("5.02", meta.get("items", []))
        self.assertIn("Item 2.04", summary)

        # Also works when Item 2.04 only appears in HTML body (not in items metadata)
        with mock.patch.object(ms, "http_get", return_value=html_8k):
            summary_body, meta_body = ms.summarize_sec_filing_detailed(
                "8-K",
                "https://www.sec.gov/Archives/edgar/data/1664703/0001/d8k.htm",
                items=None,
            )
        self.assertIn("2.04", meta_body.get("items", []))
        self.assertIn("Item 2.04", summary_body)

        filing_rec = [{"form": "8-K", "date": "2026-12-20", "description": summary_body, "meta": meta_body}]
        ins = ms.extract_insider_signals(filing_rec, today)
        self.assertTrue(ins["debt_default_8k_30d"])
        sc_8k = ms.evaluate_stock_scorecard("BE", {"SMA50": "5.0%", "SMA200": "10.0%"}, {}, filing_rec, {}, today)
        self.assertTrue(sc_8k["cap_veto"])
        self.assertEqual(sc_8k["sizing_directive"], "NO NEW ADDS / MACRO & EVENT VETO")

        # Empty report_url preserves 8-K items metadata (no truncation)
        sum_empty, meta_empty = ms.summarize_sec_filing_detailed("8-K", "", items=["1.01", "2.02", "5.02", "2.04"])
        self.assertIn("2.04", meta_empty.get("items", []))
        self.assertIn("Item 2.04", sum_empty)

        # 2. RKT (nominal_10y_mortgage) enforces hard cap_half under 10Y >= 4.75% even with strong bullish stack (+7)
        bull_filings = [{"form": "4", "date": today.isoformat(), "description": "CEO bought 10,000 shares"}]
        sc_rkt_10y = ms.evaluate_stock_scorecard(
            "RKT",
            {"SMA50": "5.0%", "SMA200": "10.0%"},
            {},
            bull_filings,
            {"fedwatch": {"us10y": "5.04"}, "positioning": {"regime": "ASYMMETRIC LONG"}},
            today,
            exec_m={"vrp": -8.0, "iv_30d": 45.0},
            sec_xbrl={"fpi_annual_lag": False, "rpo_yoy_pct": 50.0, "gm_yoy_bps": 400, "rev_yoy_pct": 30.0},
            consensus={"revisions": {"1m": {"tgt_pct": 12.0, "fwd_eps_pct": 8.0}}},
        )
        self.assertEqual(sc_rkt_10y["sizing_directive"], "HALF WEIGHT / TACTICAL ONLY (0.5x)")
        self.assertTrue(any("REFI FREEZE HEADWIND" in fl and "half-weight cap" in fl for fl in sc_rkt_10y["risk_flags"]))

        sc_rkt_reg = ms.evaluate_stock_scorecard(
            "RKT",
            {"SMA50": "5.0%", "SMA200": "10.0%"},
            {},
            bull_filings,
            {"fedwatch": {"regime": "INFLATION UNANCHORING"}, "positioning": {"regime": "ASYMMETRIC LONG"}},
            today,
        )
        self.assertEqual(sc_rkt_reg["sizing_directive"], "HALF WEIGHT / TACTICAL ONLY (0.5x)")
        self.assertTrue(any("INFLATION UNANCHORING" in fl for fl in sc_rkt_reg["risk_flags"]))

        # 3. Non-AI ticker (credit_exp == "none", e.g., RKT) is immune to AI-credit DEFENSIVE / CUT cap_quarter
        sc_rkt_cred = ms.evaluate_stock_scorecard(
            "RKT",
            {"SMA50": "5.0%", "SMA200": "10.0%"},
            {},
            [],
            {"credit": {"hyperscaler_bond_5y_bp": "95.0", "transmission_stage": "SYSTEMIC HYPERSCALER CONTAGION", "desk_directive": "DEFENSIVE / CUT LEVERAGED AI BETA"}},
            today,
        )
        self.assertEqual(sc_rkt_cred["sizing_score"], 2)
        self.assertEqual(sc_rkt_cred["sizing_directive"], "STANDARD WEIGHT (0.75x–1.0x)")
        self.assertFalse(any("CONTAGION" in fl for fl in sc_rkt_cred["risk_flags"]))

    def test_nvda_and_avgo_ai_semis_profiles_peers_boundary_and_credit(self) -> None:
        today = dt.date(2026, 12, 29)
        for tk in ("NVDA", "AVGO"):
            prof = ms.resolve_ticker_profile(tk)
            self.assertEqual(prof["theme"], "ai_semis")
            self.assertEqual(prof["credit_exposure"], "ai_hyperscaler")
            self.assertEqual(prof["factor_benchmark"], "SMH")
            self.assertEqual(prof["macro_links"], ("gpu", "credit", "fedwatch", "positioning"))

        self.assertEqual([t for t, _ in ms.PEER_GROUPS["NVDA"]], ["AVGO", "AMD", "TSM", "MRVL"])
        self.assertEqual([t for t, _ in ms.PEER_GROUPS["AVGO"]], ["NVDA", "MRVL", "AMD", "ANET"])

        nvda_boundary = "\n".join(ms.build_coverage_boundary(ms.resolve_ticker_profile("NVDA")))
        self.assertIn("CoWoS", nvda_boundary)
        self.assertIn("XPU", nvda_boundary)

        # Elevated single-name CRWV/ORCL CDS with calm hyperscaler bonds must NOT trigger neocloud/offtaker flags
        sc_calm = ms.evaluate_stock_scorecard(
            "NVDA",
            {"SMA50": "5.0%", "SMA200": "10.0%"},
            {},
            [],
            {"credit": {"crwv_5y_bp": "1200.0", "orcl_5y_bp": "350.0", "hyperscaler_bond_5y_bp": "55.0"}},
            today,
        )
        self.assertFalse(any("NEOCLOUD CREDIT" in fl for fl in sc_calm["risk_flags"]))
        self.assertFalse(any("OFFTAKER CREDIT" in fl for fl in sc_calm["risk_flags"]))
        self.assertFalse(any("CONTAGION" in fl for fl in sc_calm["risk_flags"]))

        # Systemic hyperscaler contagion MUST engage the quarter-weight cap
        sc_contagion = ms.evaluate_stock_scorecard(
            "NVDA",
            {"SMA50": "5.0%", "SMA200": "10.0%"},
            {},
            [],
            {"credit": {"hyperscaler_bond_5y_bp": "95.0"}},
            today,
        )
        self.assertTrue(any("SYSTEMIC AI CREDIT CONTAGION" in fl for fl in sc_contagion["risk_flags"]))
        self.assertIn("QUARTER", sc_contagion["sizing_directive"])

    def test_nvda_c1_xbrl_debt_securities_current_and_8k_boilerplate(self) -> None:
        # DebtSecuritiesCurrent adds short-term marketable debt to cash & flips net_debt -> Net Cash
        payload = {
            "facts": {
                "us-gaap": {
                    "CashAndCashEquivalentsAtCarryingValue": {
                        "units": {"USD": [{"end": "2026-10-25", "val": 29.09e9, "filed": "2026-11-20", "form": "10-Q"}]}
                    },
                    "DebtSecuritiesCurrent": {
                        "units": {"USD": [{"end": "2026-10-25", "val": 24.42e9, "filed": "2026-11-20", "form": "10-Q"}]}
                    },
                    "LongTermDebt": {
                        "units": {"USD": [{"end": "2026-10-25", "val": 32.37e9, "filed": "2026-11-20", "form": "10-Q"}]}
                    },
                }
            }
        }
        xbrl = ms.parse_sec_xbrl_fundamentals(payload, ref_date=dt.date(2026, 12, 29))
        self.assertIsNotNone(xbrl)
        assert xbrl is not None
        self.assertAlmostEqual(xbrl["cash"], 53.51e9, delta=1e6)
        self.assertAlmostEqual(xbrl["net_debt"], -21.14e9, delta=1e6)

        html_doc = (
            "<html><body>"
            "<p>If an emerging growth company, indicate by check mark if the registrant has elected not to use the extended transition period for complying with any new or revised financial accounting standards.</p>"
            "<p>Indicate by check mark whether the registrant is a large accelerated filer or non-accelerated filer.</p>"
            "<p>On December 22, 2026, the Board of Directors appointed Jane Doe as Chief Accounting Officer effective January 1, 2027.</p>"
            "</body></html>"
        ).encode("utf-8")
        snip = ms.summarize_html_filing(html_doc, form="8-K", items=["5.02"]) or ""
        self.assertNotIn("emerging growth company", snip.lower())
        self.assertNotIn("indicate by check mark", snip.lower())
        self.assertIn("appointed Jane Doe as Chief Accounting Officer", snip)

    def test_nvda_c2_regulatory_export_noise_filter_and_megacap_prioritization(self) -> None:
        reg_pat = dict(ms.CATALYST_RULES)["REGULATORY / EXPORT"]
        self.assertIsNotNone(reg_pat.search("Commerce Department tightens export controls on AI chips"))
        self.assertIsNotNone(reg_pat.search("DOJ probes Megaspeed chip diversion and smuggling"))
        self.assertIsNotNone(reg_pat.search("BIS adds new firms to entity list under China curb"))

        self.assertIsNotNone(ms.NOISE_PATTERN.search("INVESTIGATION ALERT: NVIDIA Corporation - Portnoy - GlobeNewswire"))
        self.assertIsNotNone(ms.NOISE_PATTERN.search("Shareholder Alert: Rosen Law Firm reminds investors of class action deadline"))
        self.assertIsNone(ms.NOISE_PATTERN.search("NVIDIA ramps Blackwell Ultra GB300 shipments to hyperscalers"))

        now = dt.datetime(2026, 12, 29, 10, 0, tzinfo=dt.timezone.utc)
        # <= 50 items: order preserved verbatim
        small = [
            {"title": "Digi Power X expands AI cluster", "tags": ["CAPACITY / DC"], "published": now},
            {"title": "NVIDIA launches Blackwell Ultra", "tags": ["CAPACITY / DC"], "published": now - dt.timedelta(minutes=5)},
        ]
        cats_sm, _ = ms.prioritize_catalyst_headlines(small, "NVDA", "NVIDIA Corporation")
        self.assertEqual([x["title"] for x in cats_sm], [x["title"] for x in small])

        # > 50 items: primary NVDA items float to top; tier-0 noise dropped when >=3 primary hits exist
        flood: list[dict[str, object]] = [
            {"title": "Digi Power X secures 40MW AI capacity", "tags": ["CAPACITY / DC"], "published": now},
            {"title": "Invesco Global Fund quarterly commentary on revenue", "tags": ["EARNINGS"], "published": now - dt.timedelta(minutes=1)},
            {"title": "Magnificent Seven: NVIDIA earnings outlook", "tags": ["EARNINGS"], "published": now - dt.timedelta(minutes=2)},
            {"title": "NVIDIA Blackwell shipment beat estimates", "tags": ["EARNINGS", "CAPACITY / DC"], "published": now - dt.timedelta(minutes=3)},
            {"title": "Megaspeed faces DOJ export control probe", "tags": ["REGULATORY / EXPORT"], "published": now - dt.timedelta(minutes=4)},
            {"title": "NVDA target raised by analyst after guidance", "tags": ["ANALYST", "EARNINGS"], "published": now - dt.timedelta(minutes=5)},
        ]
        for i in range(50):
            flood.append({"title": f"Generic market wrap #{i}", "tags": [], "published": now - dt.timedelta(minutes=10 + i)})
        cats_lg, _ = ms.prioritize_catalyst_headlines(flood, "NVDA", "NVIDIA Corporation")
        titles_lg = [x["title"] for x in cats_lg]
        self.assertNotIn("Digi Power X secures 40MW AI capacity", titles_lg)
        self.assertNotIn("Invesco Global Fund quarterly commentary on revenue", titles_lg)
        self.assertEqual(titles_lg[-1], "Magnificent Seven: NVIDIA earnings outlook")
        self.assertIn("Megaspeed faces DOJ export control probe", titles_lg[:3])

    def test_nvda_c3_dollar_volume_guard_on_thin_tape(self) -> None:
        today = dt.date(2026, 12, 29)
        # Mega-cap: ~$18.8B/d -> light_session_megacap, thin_tape=False, NO THIN TAPE warning
        pos_mega = {"Price": "141.85", "Avg Volume": "232.67M", "Rel Volume": "0.57", "SMA50": "5.0%", "SMA200": "10.0%"}
        em_mega = ms.compute_execution_metrics(141.85, pos_mega, {})
        self.assertEqual(em_mega["tape_regime"], "light_session_megacap")
        self.assertFalse(em_mega["thin_tape"])
        self.assertGreater(em_mega["est_dollar_vol"], 1e9)
        sc_mega = ms.evaluate_stock_scorecard("NVDA", pos_mega, {}, [], {}, today, exec_m=em_mega)
        self.assertTrue(any("LIGHT SESSION VOLUME" in f for f in sc_mega["execution_flags"]))
        self.assertFalse(any("THIN TAPE" in f for f in sc_mega["execution_flags"]))

        # Mid-cap: ~$399M/d -> light_tape, thin_tape=False
        pos_mid = {"Price": "40.00", "Avg Volume": "17.5M", "Rel Volume": "0.57", "SMA50": "5.0%", "SMA200": "10.0%"}
        em_mid = ms.compute_execution_metrics(40.0, pos_mid, {})
        self.assertEqual(em_mid["tape_regime"], "light_tape")
        self.assertFalse(em_mid["thin_tape"])
        sc_mid = ms.evaluate_stock_scorecard("ACME", pos_mid, {}, [], {}, today, exec_m=em_mid)
        self.assertTrue(any("LIGHT TAPE" in f for f in sc_mid["execution_flags"]))

        # Small-cap: ~$5M/d -> thin_tape=True
        pos_sm = {"Price": "10.00", "Avg Volume": "1.0M", "Rel Volume": "0.50", "SMA50": "5.0%", "SMA200": "10.0%"}
        em_sm = ms.compute_execution_metrics(10.0, pos_sm, {})
        self.assertEqual(em_sm["tape_regime"], "thin_tape")
        self.assertTrue(em_sm["thin_tape"])
        sc_sm = ms.evaluate_stock_scorecard("ACME", pos_sm, {}, [], {}, today, exec_m=em_sm)
        self.assertTrue(any("THIN TAPE" in f for f in sc_sm["execution_flags"]))

        # Absent Avg Volume -> preserves legacy THIN TAPE behavior
        pos_noav = {"Price": "100.00", "Rel Volume": "0.52", "SMA50": "5.0%", "SMA200": "10.0%"}
        em_noav = ms.compute_execution_metrics(100.0, pos_noav, {})
        self.assertTrue(em_noav["thin_tape"])
        sc_noav = ms.evaluate_stock_scorecard("ACME", pos_noav, {}, [], {}, today, exec_m=em_noav)
        self.assertTrue(any("THIN TAPE" in f for f in sc_noav["execution_flags"]))

    def test_nvda_c4_c5_c6_inventory_ornn_credit_spread_and_smh_overlap(self) -> None:
        now_utc = dt.datetime(2026, 12, 29, 10, 0, tzinfo=dt.timezone.utc)
        # C4: XBRL inventory extraction (Raw, WIP, FG%, QoQ, YoY)
        inv_payload = {
            "facts": {
                "us-gaap": {
                    "CashAndCashEquivalentsAtCarryingValue": {
                        "units": {"USD": [{"end": "2026-10-25", "val": 29.09e9, "filed": "2026-11-20", "form": "10-Q"}]}
                    },
                    "InventoryNet": {
                        "units": {
                            "USD": [
                                {"end": "2025-10-26", "val": 24.07e9, "filed": "2025-11-20", "form": "10-Q"},
                                {"end": "2026-07-26", "val": 35.46e9, "filed": "2026-08-20", "form": "10-Q"},
                                {"end": "2026-10-25", "val": 39.72e9, "filed": "2026-11-20", "form": "10-Q"},
                            ]
                        }
                    },
                    "InventoryRawMaterialsNetOfReserves": {
                        "units": {"USD": [{"end": "2026-10-25", "val": 15.80e9, "filed": "2026-11-20", "form": "10-Q"}]}
                    },
                    "InventoryWorkInProcessNetOfReserves": {
                        "units": {"USD": [{"end": "2026-10-25", "val": 17.77e9, "filed": "2026-11-20", "form": "10-Q"}]}
                    },
                    "InventoryFinishedGoodsNetOfReserves": {
                        "units": {"USD": [{"end": "2026-10-25", "val": 6.16e9, "filed": "2026-11-20", "form": "10-Q"}]}
                    },
                }
            }
        }
        xbrl = ms.parse_sec_xbrl_fundamentals(inv_payload, ref_date=dt.date(2026, 12, 29))
        assert xbrl is not None
        self.assertAlmostEqual(xbrl["inv_fg_pct"], 15.5, places=1)
        self.assertAlmostEqual(xbrl["inv_qoq_pct"], 12.0, places=1)
        self.assertAlmostEqual(xbrl["inv_yoy_pct"], 65.0, places=1)
        xbrl["rev_yoy_pct"] = 35.0  # inv_yoy > rev_yoy + 20, but FG% 15.5% < 35% -> NO glut warning

        cfg_nvda = ms.config_from_env(ticker="NVDA", company_name="NVIDIA Corporation", sec_cik="0001045810")
        peers = [
            {"ticker": "AVGO", "pos": {"Price": "230.00", "Perf Week": "2.0%", "Perf Month": "10.0%", "Perf YTD": "50.0%"}},
            {"ticker": "AMD", "pos": {"Price": "120.00", "Perf Week": "1.0%", "Perf Month": "-2.0%", "Perf YTD": "-5.0%"}},
        ]
        ctx_ornn = {
            "gpu": {
                "date": "2026-12-29",
                "settle_b300": "8.06",
                "settle_h100": "3.20",
                "ornn_b300": "9.75",
                "ornn_h100": "2.62",
                "otpi_closed": "0.6169",
                "otpi_open": "0.0429",
                "_meta": {"date": "2026-12-29", "stale": False, "col_dates": {}, "wow_deltas": {}},
            },
            "credit": {
                "date": "2026-12-29",
                "crwv_5y_bp": "1155.4",
                "hyperscaler_bond_5y_bp": "55.0",
                "_meta": {"date": "2026-12-29", "stale": False, "col_dates": {}, "wow_deltas": {}},
            },
        }
        fb = {"primary_etf": "SMH", "primary": {"beta": 1.13, "r2_pct": 72.0, "hedge_per_100": 113}}
        md_nvda = ms.build_markdown(
            None,
            {"Price": "141.85", "Avg Volume": "232.67M", "Rel Volume": "0.57", "Perf Week": "-1.0%", "Perf Month": "-5.0%", "Perf YTD": "10.0%", "SMA50": "5.0%", "SMA200": "10.0%"},
            {"iv_30d": "45.0%"},
            {},
            [],
            [],
            now_utc,
            peers,
            ctx_ornn,
            config=cfg_nvda,
            sec_xbrl=xbrl,
            factor_beta=fb,
        )
        # C3 report line
        self.assertIn("_(light session vol, ~$18.8B/d)_", md_nvda)
        # C4 Raw+WIP build -> no warning
        self.assertIn("Inventory **$39.72B** (FG 15.5% · Raw+WIP 84.5%)", md_nvda)
        self.assertIn("Inv YoY **+65.0%** (QoQ +12.0%)", md_nvda)
        self.assertNotIn("Inv YoY **+65.0%** ⚠️", md_nvda)
        # C4 Finished-goods glut -> warning engaged
        xbrl_glut = dict(xbrl, inv_fg_pct=42.0)
        md_glut = ms.build_markdown(None, {"Price": "141.85"}, {}, {}, [], [], now_utc, [], {}, config=cfg_nvda, sec_xbrl=xbrl_glut)
        self.assertIn("Inv YoY **+65.0%** ⚠️", md_glut)
        # C5 Ornn OCPI, B300/H100 multiple, OTPI frontier moat
        self.assertIn("**B300** Ornn **$9.75/hr** (Gloom $8.06)", md_nvda)
        self.assertIn("B300/H100 **3.72x**", md_nvda)
        self.assertIn("AI Inference Token Economics (Ornn OTPI, 2026-12-29):", md_nvda)
        self.assertIn("**14.4x** frontier moat", md_nvda)
        # C6 CRWV info-only + NVDA vs AVGO spread + SMH self-weight note
        self.assertIn("Neocloud Counterparty CRWV 5Y CDS **1,155.4 bp** [ELEVATED (1,000–1,300 bp)] _(info only)_", md_nvda)
        self.assertNotIn("NEOCLOUD CREDIT", md_nvda)
        self.assertIn("Merchant GPU vs. Custom ASIC (`NVDA` vs. `AVGO`):", md_nvda)
        self.assertIn("1W **-3.0%** · 1M **-15.0%** · YTD **-40.0%**", md_nvda)
        self.assertIn("~20% self-weight", md_nvda)

        # C5 fallback to Gloom when Ornn columns are empty
        ctx_gloom = {
            "gpu": {
                "date": "2026-12-28",
                "settle_b300": "8.08",
                "settle_h100": "3.21",
                "_meta": {"date": "2026-12-28", "stale": False, "col_dates": {}, "wow_deltas": {}},
            }
        }
        md_fb = ms.build_markdown(None, {"Price": "141.85"}, {}, {}, [], [], now_utc, [], ctx_gloom, config=cfg_nvda)
        self.assertIn("**B300** Settle **$8.08/hr**", md_fb)
        self.assertIn("B300/H100 **2.52x**", md_fb)
        self.assertNotIn("Ornn OTPI", md_fb)

        # C6 trade expression without ticker omits self-weight annotation
        ex_no_tk = ms.recommend_stock_trade_expression(
            {"sizing_directive": "STANDARD WEIGHT (0.75x–1.0x)", "setup_trend": "UPTREND (>50D & >200D)"},
            {"iv_30d": 45.0, "vrp": 2.0},
            {},
            factor_beta=fb,
        )
        self.assertNotIn("self-weight", ex_no_tk)

    def test_tauric_httpx_status_error_envelope_and_ohlcv_fallback_provenance(self) -> None:
        def _hx_err(code: int, body: dict) -> httpx.HTTPStatusError:
            req = httpx.Request("GET", "https://api.tauric.ai/v1/securities/EROC/test")
            resp = httpx.Response(code, content=json.dumps(body).encode("utf-8"), request=req)
            return httpx.HTTPStatusError(f"HTTP {code}", request=req, response=resp)

        err_not_supported = _hx_err(404, {"error": {"code": "not_supported", "retry": "never"}})
        err_not_published = _hx_err(404, {"error": {"code": "not_published", "retry": "never"}})
        err_429 = _hx_err(429, {"error": {"code": "rate_limited", "retry": "later"}})

        st_opt: dict[str, dict] = {}
        with mock.patch.object(ms, "tauric_http_get", side_effect=err_not_supported):
            self.assertIsNone(ms.fetch_tauric_options("NBIS", "dummy-key", feed_states=st_opt))
        self.assertEqual(st_opt["tauric_options"]["reason"], "not_supported")
        self.assertFalse(st_opt["tauric_options"]["retryable"])

        for fn, state_key in (
            (ms.fetch_tauric_digest, "tauric_digest"),
            (ms.fetch_tauric_thesis, "tauric_thesis"),
            (ms.fetch_tauric_analyst, "tauric_analyst"),
            (ms.fetch_tauric_calendar, "tauric_calendar"),
            (ms.fetch_tauric_research, "tauric_research"),
        ):
            st: dict[str, dict] = {}
            with mock.patch.object(ms, "tauric_http_get", side_effect=err_not_published):
                self.assertIsNone(fn("EROC", "dummy-key", feed_states=st))
            self.assertEqual(st[state_key]["reason"], "not_published")
            self.assertFalse(st[state_key]["retryable"])

        st_ohlcv: dict[str, dict] = {}
        yahoo_stub = {"as_of": "2026-12-29", "bars": 251, "rv_21d": 66.2, "source": "YahooChart"}
        with (
            mock.patch.object(ms, "tauric_http_get", side_effect=err_429),
            mock.patch.object(ms, "fetch_yahoo_chart_ohlcv", return_value=yahoo_stub),
        ):
            res = ms.fetch_tauric_ohlcv("NVDA", "dummy-key", feed_states=st_ohlcv)
        self.assertEqual(res, yahoo_stub)
        self.assertEqual(st_ohlcv["tauric_ohlcv"]["status"], "ok")
        self.assertIn("fallback after Tauric rate_limited (HTTP 429)", st_ohlcv["tauric_ohlcv"]["detail"])

    def test_tauric_options_expiry_totals_and_parallel_fanout(self) -> None:
        seen: list[str] = []

        def _make_fake(next_cursor: str | None):
            def _fake_get(path: str, api_key: str, **kwargs) -> bytes:
                seen.append(path)
                if path.endswith("/options/breakdown"):
                    return json.dumps(
                        {
                            "session_date": "2026-12-29",
                            "data": [{"volume": {"call": 9000, "put": 1000}, "open_interest": {"call": 50000, "put": 25000}}],
                        }
                    ).encode("utf-8")
                if "by=expiry" in path:
                    return json.dumps(
                        {
                            "session_date": "2026-12-29",
                            "underlying": {"close": 140.0},
                            "next_cursor": next_cursor,
                            "data": [
                                {"expiry": "2027-01-02", "volume": {"call": 600, "put": 400}, "open_interest": {"call": 2000, "put": 1000}, "max_pain": 139.0},
                                {"expiry": "2027-01-09", "volume": {"call": 500, "put": 500}, "open_interest": {"call": 3000, "put": 1500}, "max_pain": 140.0},
                            ],
                        }
                    ).encode("utf-8")
                if "by=strike" in path:
                    return json.dumps(
                        {
                            "session_date": "2026-12-29",
                            "data": [
                                {"strike": 150.0, "open_interest": {"call": 4000, "put": 100}},
                                {"strike": 130.0, "open_interest": {"call": 100, "put": 3500}},
                            ],
                        }
                    ).encode("utf-8")
                return json.dumps({"data": []}).encode("utf-8")

            return _fake_get

        # 1. Unpaginated by=expiry -> 4 calls total (no ungrouped /options/breakdown), totals summed from expiries
        st_unpag: dict[str, dict] = {}
        with mock.patch.object(ms, "tauric_http_get", side_effect=_make_fake(None)):
            res = ms.fetch_tauric_options("NVDA", "dummy-key", feed_states=st_unpag)
        self.assertIsNotNone(res)
        assert res is not None
        self.assertEqual(len(seen), 4)
        self.assertFalse(any(p.endswith("/options/breakdown") for p in seen))
        self.assertEqual(res["total_vol"], 2000)
        self.assertEqual(res["total_oi"], 7500)
        self.assertAlmostEqual(res["pc_oi_ratio"], 0.5, places=2)
        self.assertAlmostEqual(res["nearest_vol_share_pct"], 50.0, places=1)
        self.assertEqual(res["call_wall"], 150.0)
        self.assertEqual(res["put_wall"], 130.0)

        # 2. Paginated by=expiry (next_cursor set) -> fetches ungrouped /options/breakdown fallback (5 calls)
        seen.clear()
        with mock.patch.object(ms, "tauric_http_get", side_effect=_make_fake("cursor-2")):
            res_pag = ms.fetch_tauric_options("NVDA", "dummy-key")
        self.assertIsNotNone(res_pag)
        assert res_pag is not None
        self.assertEqual(len(seen), 5)
        self.assertTrue(any(p.endswith("/options/breakdown") for p in seen))
        self.assertEqual(res_pag["total_vol"], 10000)
        self.assertEqual(res_pag["total_oi"], 75000)

    def test_phase4_earnings_straddle_persistence_and_63d_quadrant(self) -> None:
        import csv
        import tempfile

        self.assertEqual(len(ms.STOCK_HISTORY_COLUMNS), 40)
        for col in ("front_straddle_pct", "front_dte", "earnings_implied_pct", "eps_pe_quadrant"):
            self.assertIn(col, ms.STOCK_HISTORY_COLUMNS)

        # Build 65 sessions of EARNINGS-LED COMPRESSION + pre-event straddle on T-1
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "stocks-history.csv"
            start_d = dt.date(2026, 9, 25)
            d = start_d
            dates: list[dt.date] = []
            while len(dates) < 65:
                if d.weekday() < 5:
                    dates.append(d)
                d += dt.timedelta(days=1)
            # Final date is post-earnings session; prior 64 dates go into CSV
            cur_date = dates[-1]
            prior_dates = dates[:-1]
            with csv_path.open("w", encoding="utf-8", newline="") as f:
                w = csv.DictWriter(f, fieldnames=ms.STOCK_HISTORY_COLUMNS)
                w.writeheader()
                for i, pd in enumerate(prior_dates):
                    frac = i / max(1, len(prior_dates) - 1)
                    px = round(100.0 + 4.0 * frac, 2)
                    eps = round(5.0 + 0.60 * frac, 4)
                    fpe = round(px / eps, 2)
                    row = {c: "" for c in ms.STOCK_HISTORY_COLUMNS}
                    row.update(
                        {
                            "date": pd.isoformat(),
                            "ticker": "NVDA",
                            "price": str(px),
                            "fwd_eps": str(eps),
                            "fwd_pe": str(fpe),
                            "rv_1m_pct": "50.0",
                            "front_straddle_pct": "9.0" if i == len(prior_dates) - 1 else "",
                            "front_dte": "5" if i == len(prior_dates) - 1 else "",
                        }
                    )
                    w.writerow(row)

            prior = ms.load_prior_stock_snapshot(csv_path, "NVDA", cur_date.isoformat())
            self.assertEqual(len(prior["history_stats"]["valuation_rows"]), 64)

            now_utc = dt.datetime.combine(cur_date, dt.time(21, 0), tzinfo=dt.timezone.utc)
            cfg = ms.StockConfig(ticker="NVDA", company_name="NVIDIA", sec_cik="0001045810")
            pos = {
                "Price": "105.00",
                "Change": "+13.50%",
                "Market Cap": "2500.00B",
                "Forward P/E": "18.58",
                "EPS next Y": "5.65",
                "Short Float": "1.20%",
                "SMA50": "5.0%",
                "SMA200": "15.0%",
                "Volatility": "3.0% 3.15%",
            }
            # 1. Post-earnings day (reported yesterday) -> UPSIDE BREAKOUT + EARNINGS-LED COMPRESSION
            cal_post = {"earnings_date": (cur_date - dt.timedelta(days=1)).isoformat()}
            md_post = ms.build_markdown(
                quote={"price": 105.0, "change_pct": 13.5},
                positioning=pos,
                options_flow={"opt_volume": "50000", "iv_30d": "45.0%"},
                sentiment={},
                filings=[],
                news_items=[],
                now_utc=now_utc,
                config=cfg,
                tauric_calendar=cal_post,
                tauric_options={
                    "front_straddle_pct": 4.2,
                    "front_dte": 4,
                    "nearest_expiry": (cur_date + dt.timedelta(days=4)).isoformat(),
                },
                prior_snapshot=prior,
            )
            self.assertIn("63D EPS/PE: **`EARNINGS-LED COMPRESSION`**", md_post)
            self.assertIn("Post-Earnings Realized/Implied: **+13.5%**", md_post)
            self.assertIn("UPSIDE BREAKOUT (>1.5x implied)", md_post)
            self.assertIn("(4DTE)", md_post)

            # 2. Pre-earnings day (earnings in 2d, front_dte=5) -> Var-Stripped Earnings move
            cal_pre = {"earnings_date": (cur_date + dt.timedelta(days=2)).isoformat()}
            md_pre = ms.build_markdown(
                quote={"price": 105.0, "change_pct": 0.8},
                positioning=pos,
                options_flow={"opt_volume": "50000", "iv_30d": "65.0%"},
                sentiment={},
                filings=[],
                news_items=[],
                now_utc=now_utc,
                config=cfg,
                tauric_calendar=cal_pre,
                tauric_options={
                    "front_straddle_pct": 9.0,
                    "front_dte": 5,
                    "nearest_expiry": (cur_date + dt.timedelta(days=5)).isoformat(),
                },
                prior_snapshot=prior,
            )
            self.assertIn("Front Straddle **±9.0%** (5DTE)", md_pre)
            self.assertIn("→ Var-Stripped Earnings **±", md_pre)

            # 3. History row persistence writes all 4 Phase 4 columns cleanly
            row_out = ms.build_stock_history_row(
                market_date=cur_date,
                ticker="NVDA",
                quote={"price": 105.0, "change_pct": 0.8},
                positioning=pos,
                options_flow={},
                exec_m={"price": 105.0, "rv_1m": 50.0},
                tauric_analyst=None,
                setup_trend="UPTREND",
                tauric_options={"front_straddle_pct": 9.0, "front_dte": 5},
                eps_pe_quadrant={"status": "OK", "quadrant": "EARNINGS-LED COMPRESSION"},
            )
            self.assertEqual(row_out["front_straddle_pct"], 9.0)
            self.assertEqual(row_out["front_dte"], 5)
            self.assertAlmostEqual(row_out["earnings_implied_pct"], 8.09, places=1)
            self.assertEqual(row_out["eps_pe_quadrant"], "EARNINGS-LED COMPRESSION")


if __name__ == "__main__":
    unittest.main()
