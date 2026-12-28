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
            {"form": "S-8", "date": "2026-12-18", "description": "Employee equity plan"},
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
        self.assertIn("DILUTION / EQUITY FILING", joined)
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
        self.assertIn("**Valuation & EV**", md)
        self.assertIn("**Growth & Margins**", md)
        self.assertIn("**Execution & Risk Sizing**", md)
        self.assertIn("EV/Sales **16.6x**", md)
        self.assertIn("**Balance Sheet & Dilution**", md)
        self.assertIn("Est. Cash **~$6.58B**", md)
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


if __name__ == "__main__":
    unittest.main()
