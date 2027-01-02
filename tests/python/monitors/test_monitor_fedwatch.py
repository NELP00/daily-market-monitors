import datetime as dt
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from scripts.monitors import monitor_fedwatch as mf


class TestMonitorFedwatch(unittest.TestCase):
    def test_curve_move_and_rates_regime_classification(self):
        self.assertIn("Bear Steepener", mf.classify_curve_move(10.0, 22.0))
        self.assertIn("Bear Flattener", mf.classify_curve_move(25.0, 12.0))
        self.assertIn("Bull Steepener", mf.classify_curve_move(-24.0, -10.0))

        r1, _ = mf.classify_rates_regime(5.04, 2.87, 2.17, 2.18, 46.0, 20.0)
        self.assertEqual(r1, "REAL-RATE SHOCK (5%+ UST)")

        r2, _ = mf.classify_rates_regime(4.80, 2.10, 2.70, 2.72, 25.0, 15.0)
        self.assertEqual(r2, "INFLATION UNANCHORING")

        r3, _ = mf.classify_rates_regime(4.20, 1.85, 2.35, 2.35, -75.0, -18.0)
        self.assertEqual(r3, "EASING / CUT CYCLE")

        r4, _ = mf.classify_rates_regime(4.10, 1.80, 2.30, 2.28, -10.0, 2.0)
        self.assertEqual(r4, "GOLDILOCKS / CONSTRUCTIVE")

        r_unavail, _ = mf.classify_rates_regime(None, None, None, None, None, None)
        self.assertEqual(r_unavail, "DATA UNAVAILABLE")

        r_no_real, _ = mf.classify_rates_regime(4.10, None, None, None, -10.0, 2.0)
        self.assertNotEqual(r_no_real, "GOLDILOCKS / CONSTRUCTIVE")

        r_rec_move, _ = mf.classify_rates_regime(3.90, 1.70, 2.10, 2.10, -75.0, -25.0, move_spot=120.0)
        self.assertEqual(r_rec_move, "EASING / RECESSIONARY FLIGHT-TO-SAFETY")

        r_rec_be, _ = mf.classify_rates_regime(3.75, 1.85, 1.90, 1.95, -75.0, -45.0)
        self.assertEqual(r_rec_be, "EASING / RECESSIONARY FLIGHT-TO-SAFETY")

        r_rec_cred, _ = mf.classify_rates_regime(4.00, 1.80, 2.20, 2.20, -60.0, -10.0, credit_stress=True)
        self.assertEqual(r_rec_cred, "EASING / RECESSIONARY FLIGHT-TO-SAFETY")

    def test_parse_polymarket_fomc_payload_and_divergence(self):
        sample_payload = {
            "events": [
                {
                    "slug": "fed-decision-in-january-20260729233815502",
                    "title": "Fed Decision in January?",
                    "closed": False,
                    "active": True,
                    "volume": 27261046.0,
                    "endDate": "2027-01-28T04:59:00Z",
                    "markets": [
                        {
                            "question": "Will the Fed decrease interest rates by 50+ bps after the January 2027 meeting?",
                            "groupItemTitle": "50+ bps decrease",
                            "outcomes": '["Yes", "No"]',
                            "outcomePrices": '["0.0055", "0.9945"]',
                            "volumeNum": 4450380.0,
                            "closed": False,
                        },
                        {
                            "question": "Will the Fed decrease interest rates by 25 bps after the January 2027 meeting?",
                            "groupItemTitle": "25 bps decrease",
                            "outcomes": '["Yes", "No"]',
                            "outcomePrices": '["0.0035", "0.9965"]',
                            "volumeNum": 4982819.0,
                            "closed": False,
                        },
                        {
                            "question": "Will there be no change in Fed interest rates after the January 2027 meeting?",
                            "groupItemTitle": "No change",
                            "outcomes": '["Yes", "No"]',
                            "outcomePrices": '["0.105", "0.895"]',
                            "volumeNum": 6093309.0,
                            "closed": False,
                        },
                        {
                            "question": "Will the Fed increase interest rates by 25 bps after the January 2027 meeting?",
                            "groupItemTitle": "25 bps increase",
                            "outcomes": '["Yes", "No"]',
                            "outcomePrices": '["0.885", "0.115"]',
                            "volumeNum": 7649798.0,
                            "closed": False,
                        },
                        {
                            "question": "Will the Fed increase interest rates by 50+ bps after the January 2027 meeting?",
                            "groupItemTitle": "50+ bps increase",
                            "outcomes": '["Yes", "No"]',
                            "outcomePrices": '["0.0065", "0.9935"]',
                            "volumeNum": 4084738.0,
                            "closed": False,
                        },
                    ],
                },
                {
                    # Closed historical event should be ignored cleanly
                    "slug": "fed-decision-in-january",
                    "title": "Fed decision in January?",
                    "closed": True,
                    "active": True,
                    "markets": [],
                },
                {
                    # Open event with one malformed market should count skipped_markets, not guess
                    "slug": "fed-decision-in-march-2027",
                    "title": "Fed Decision in March?",
                    "closed": False,
                    "active": True,
                    "endDate": "2027-03-18T03:59:00Z",
                    "markets": [
                        {
                            "question": "Will the Fed decrease interest rates by 25 bps after the March 2027 meeting?",
                            "groupItemTitle": "25 bps decrease",
                            "outcomes": '["Yes", "No"]',
                            "outcomePrices": '["0.10", "0.90"]',
                            "volumeNum": 100000.0,
                            "closed": False,
                        },
                        {
                            "question": "Will there be no change in Fed interest rates after the March 2027 meeting?",
                            "groupItemTitle": "No change",
                            "outcomes": '["Yes", "No"]',
                            "outcomePrices": '["0.45", "0.55"]',
                            "volumeNum": 200000.0,
                            "closed": False,
                        },
                        {
                            "question": "Will the Fed increase interest rates by 25 bps after the March 2027 meeting?",
                            "groupItemTitle": "25 bps increase",
                            "outcomes": '["Yes", "No"]',
                            "outcomePrices": '["0.45", "0.55"]',
                            "volumeNum": 250000.0,
                            "closed": False,
                        },
                        {
                            "question": "Malformed row",
                            "groupItemTitle": "50+ bps increase",
                            "outcomes": "not-json",
                            "outcomePrices": '["0.01", "0.99"]',
                            "closed": False,
                        },
                    ],
                },
            ]
        }

        poly_meetings, stats = mf.parse_polymarket_fomc_payload(sample_payload)
        self.assertEqual(len(poly_meetings), 2)
        self.assertEqual(stats["skipped_markets"], 1)
        self.assertEqual(poly_meetings[0]["label"], "Jan 2027")
        self.assertEqual(poly_meetings[0]["top_code"], "H25")
        self.assertIn("$27.3M vol", poly_meetings[0]["volume_tag"])
        self.assertEqual(poly_meetings[1]["label"], "Mar 2027")

        kalshi_meetings = [
            {
                "label": "Jan 2027",
                "probs": {"C26": 0.5, "C25": 0.5, "H0": 11.2, "H25": 86.3, "H26": 1.5},
                "top_code": "H25",
                "base_case": "Hike 25bp (86%)",
                "expected_bps": 22.0,
                "liquidity_tag": "Liquid (168k OI)",
            },
            {
                "label": "Mar 2027",
                "probs": {"C26": 1.5, "C25": 3.0, "H0": 34.2, "H25": 60.9, "H26": 0.4},
                "top_code": "H25",
                "base_case": "Hike 25bp (61%)",
                "expected_bps": 14.0,
                "liquidity_tag": "Mod (45k OI)",
            },
        ]
        cmp = mf.compare_venue_odds(kalshi_meetings, poly_meetings)
        self.assertFalse(cmp["Jan 2027"]["divergent"])
        self.assertTrue(cmp["Mar 2027"]["divergent"])
        self.assertIn("⚠️", cmp["Mar 2027"]["cell"])

    def test_polymarket_malformed_and_http_error_provenance(self):
        with self.assertRaises(ValueError):
            mf.parse_polymarket_fomc_payload({"not_events": []})

        # HTTP 429 -> unavailable, retryable=True
        states: dict[str, dict] = {}
        err_429 = urllib.error.HTTPError("https://gamma-api.polymarket.com", 429, "Too Many Requests", {}, None)
        with mock.patch.object(mf, "http_get", side_effect=err_429):
            res = mf.fetch_polymarket_fomc_odds(feed_states=states)
        self.assertEqual(res, [])
        self.assertEqual(states["polymarket_fomc"]["status"], "unavailable")
        self.assertIn("rate_limited", states["polymarket_fomc"]["reason"])
        self.assertTrue(states["polymarket_fomc"]["retryable"])

        # Timeout -> unavailable, retryable=True
        states_to: dict[str, dict] = {}
        with mock.patch.object(mf, "http_get", side_effect=TimeoutError("timed out")):
            res_to = mf.fetch_polymarket_fomc_odds(feed_states=states_to)
        self.assertEqual(res_to, [])
        self.assertEqual(states_to["polymarket_fomc"]["reason"], "timeout")
        self.assertTrue(states_to["polymarket_fomc"]["retryable"])

        # Malformed JSON -> unavailable, retryable=True
        states_bad: dict[str, dict] = {}
        with mock.patch.object(mf, "http_get", return_value=b"{bad json"):
            res_bad = mf.fetch_polymarket_fomc_odds(feed_states=states_bad)
        self.assertEqual(res_bad, [])
        self.assertEqual(states_bad["polymarket_fomc"]["status"], "unavailable")
        self.assertIn("malformed_payload", states_bad["polymarket_fomc"]["reason"])
        self.assertTrue(states_bad["polymarket_fomc"]["retryable"])

        # HTTP 404 -> unavailable, retryable=False
        states_404: dict[str, dict] = {}
        err_404 = urllib.error.HTTPError("https://gamma-api.polymarket.com", 404, "Not Found", {}, None)
        with mock.patch.object(mf, "http_get", side_effect=err_404):
            mf.fetch_polymarket_fomc_odds(feed_states=states_404)
        self.assertFalse(states_404["polymarket_fomc"]["retryable"])

        # Valid JSON via mock http_get -> ok
        states_ok: dict[str, dict] = {}
        ok_body = json.dumps(
            {
                "events": [
                    {
                        "slug": "fed-decision-in-january-2027",
                        "title": "Fed Decision in January?",
                        "closed": False,
                        "active": True,
                        "volume": 1200000.0,
                        "markets": [
                            {
                                "question": "Will the Fed decrease interest rates by 25 bps after the January 2027 meeting?",
                                "groupItemTitle": "25 bps decrease",
                                "outcomes": '["Yes", "No"]',
                                "outcomePrices": '["0.10", "0.90"]',
                                "volumeNum": 400000.0,
                                "closed": False,
                            },
                            {
                                "question": "Will there be no change in Fed interest rates after the January 2027 meeting?",
                                "groupItemTitle": "No change",
                                "outcomes": '["Yes", "No"]',
                                "outcomePrices": '["0.20", "0.80"]',
                                "volumeNum": 400000.0,
                                "closed": False,
                            },
                            {
                                "question": "Will the Fed increase interest rates by 25 bps after the January 2027 meeting?",
                                "groupItemTitle": "25 bps increase",
                                "outcomes": '["Yes", "No"]',
                                "outcomePrices": '["0.70", "0.30"]',
                                "volumeNum": 400000.0,
                                "closed": False,
                            },
                        ],
                    }
                ]
            }
        ).encode("utf-8")
        with mock.patch.object(mf, "http_get", return_value=ok_body):
            res_ok = mf.fetch_polymarket_fomc_odds(feed_states=states_ok)
        self.assertEqual(len(res_ok), 1)
        self.assertEqual(states_ok["polymarket_fomc"]["status"], "ok")

    def test_build_markdown_v2_polymarket_provenance_and_svg(self):
        meetings = [
            {
                "label": "Jan 2027",
                "probs": {"C26": 0.5, "C25": 0.5, "H0": 11.2, "H25": 86.3, "H26": 1.5},
                "top_code": "H25",
                "base_case": "Hike 25bp (86%)",
                "expected_bps": 22.0,
                "liquidity_tag": "Liquid (168k OI)",
            },
            {
                "label": "Mar 2027",
                "probs": {"C26": 1.5, "C25": 3.0, "H0": 34.2, "H25": 60.9, "H26": 0.5},
                "top_code": "H25",
                "base_case": "Hike 25bp (61%)",
                "expected_bps": 14.0,
                "liquidity_tag": "Mod (45k OI)",
            },
        ]
        polymarket = [
            {
                "label": "Jan 2027",
                "probs": {"C26": 0.5, "C25": 0.4, "H0": 10.5, "H25": 88.0, "H26": 0.6},
                "top_code": "H25",
                "base_case": "Hike 25bp (88%)",
                "expected_bps": 22.0,
                "volume_usd": 27_300_000.0,
                "volume_tag": "$27.3M vol",
            },
            {
                "label": "Mar 2027",
                "probs": {"C26": 1.0, "C25": 8.0, "H0": 48.0, "H25": 42.0, "H26": 1.0},
                "top_code": "H0",
                "base_case": "Hold (48%)",
                "expected_bps": 8.5,
                "volume_usd": 1_600_000.0,
                "volume_tag": "$1.6M vol",
            },
        ]
        series_60d = [
            {"date": "2026-12-22", "us2y": 4.80, "us5y": 4.82, "us10y": 4.99, "us30y": 5.38, "spread_2s10s_bp": 19.0, "real_5y": 2.65, "real_10y": 2.82, "real_30y": 3.22, "be_5y": 2.17, "be_10y": 2.17, "fwd_5y5y": 2.17},
            {"date": "2026-12-23", "us2y": 4.83, "us5y": 4.84, "us10y": 5.02, "us30y": 5.41, "spread_2s10s_bp": 19.0, "real_5y": 2.68, "real_10y": 2.85, "real_30y": 3.25, "be_5y": 2.16, "be_10y": 2.17, "fwd_5y5y": 2.18},
            {"date": "2026-12-24", "us2y": 4.85, "us5y": 4.86, "us10y": 5.04, "us30y": 5.43, "spread_2s10s_bp": 19.0, "real_5y": 2.70, "real_10y": 2.87, "real_30y": 3.27, "be_5y": 2.16, "be_10y": 2.17, "fwd_5y5y": 2.18},
        ]
        treasury = {
            "date": "12/24/2026",
            "iso_date": "2026-12-24",
            "yields": {
                "1 Mo": {"cur": 4.35, "wow_bps": 4.0, "mom_bps": 10.0},
                "3 Mo": {"cur": 4.46, "wow_bps": 6.0, "mom_bps": 12.0},
                "1 Yr": {"cur": 4.70, "wow_bps": 5.0, "mom_bps": 18.0},
                "2 Yr": {"cur": 4.85, "wow_bps": 4.0, "mom_bps": 20.0},
                "5 Yr": {"cur": 4.86, "wow_bps": 4.0, "mom_bps": 24.0, "real_cur": 2.70, "real_mom_bps": 20.0, "be_cur": 2.16, "be_mom_bps": 4.0},
                "10 Yr": {"cur": 5.04, "wow_bps": 5.0, "mom_bps": 30.0, "real_cur": 2.87, "real_mom_bps": 28.0, "be_cur": 2.17, "be_mom_bps": 2.0},
                "30 Yr": {"cur": 5.43, "wow_bps": 5.0, "mom_bps": 32.0, "real_cur": 3.27, "real_mom_bps": 30.0, "be_cur": 2.16, "be_mom_bps": 2.0},
            },
            "spread_2s10s": 19.0,
            "spread_3m10y": 58.0,
            "spread_5s30s": 57.0,
            "fwd_5y5y": 2.18,
            "curve_move_1w": "Parallel Bear Selloff",
            "curve_move_1m": "Bear Steepener (Term-Premium / Fiscal Selloff)",
            "series_60d": series_60d,
        }
        plumbing = {
            "effr": 4.14, "target_low": 4.00, "target_high": 4.25,
            "sofr": 4.19, "sofr_p99": 4.27, "sofr_effr_spread_bp": 5.0, "rrp_bn": 0.85,
        }
        tape = {
            "MBB": {"price": "91.00", "perf1w": "-0.3%", "perf4w": "-1.5%", "perfYtd": "-5.0%", "sma200": "-2.5%", "volatility4w": "0.50%"},
            "TLT": {"price": "79.67", "perf1w": "-1.1%", "perf4w": "-2.2%", "perfYtd": "-8.6%", "sma200": "-4.2%", "volatility4w": "0.64%"},
            "RKT": {"price": "12.50", "perf1w": "-2.0%", "perf4w": "-8.0%", "perfYtd": "-15.0%", "sma200": "-12.0%", "volatility4w": "3.20%"},
        }
        feed_states = {
            "kalshi_fomc": mf.make_feed_state("Kalshi (`KXFEDDECISION`)", "ok", as_of="live", detail="2 open meetings"),
            "polymarket_fomc": mf.make_feed_state("Polymarket (`gamma-api`)", "ok", as_of="live", detail="2 open meetings (live-only)"),
            "fed_news": mf.make_feed_state("Google News RSS (`Fed/FOMC`)", "unavailable", reason="rate_limited (HTTP 429)", retryable=True),
        }
        move_data = {
            "date": "2026-12-24", "spot": 82.73, "chg_1w": -4.86, "chg_1m": -15.40,
            "pct_60d": 15.0, "bars": 60,
            "read": "Contained rates volatility (`MOVE < 85`) — constructive for MBS spreads once 10Y eases",
        }
        md, overlay = mf.build_markdown(
            meetings, treasury, [], dt.datetime(2026, 12, 26, 12, 0, tzinfo=dt.timezone.utc),
            plumbing=plumbing, tape=tape, chart_url="https://example.com/fedwatch-trend.svg",
            polymarket=polymarket, move_data=move_data, feed_states=feed_states,
        )
        self.assertIn("**Rates Regime: `REAL-RATE SHOCK (5%+ UST)`**", md)
        self.assertIn("Nominal **5.04%** = Real **2.87%** + BE **2.17%**", md)
        self.assertIn("ON RRP **$0.85B**", md)
        self.assertIn("RRP buffer drained", md)
        self.assertIn("Rates Volatility (`ICE BofA MOVE`)", md)
        self.assertIn("MOVE **82.73**", md)
        self.assertIn("Polymarket Cross-Check", md)
        self.assertIn("Cross-Venue Divergence (Kalshi vs. Polymarket)", md)
        self.assertIn("Portfolio Rates-Transmission Tape", md)
        self.assertIn("### 5. Feed Provenance & Health", md)
        self.assertIn("rate_limited (HTTP 429)", md)
        self.assertIn("| `UNAVAILABLE` | — | rate_limited (HTTP 429) | yes |", md)
        self.assertIn("### 6. Coverage Boundary — What Free Public Data Cannot Observe", md)
        self.assertEqual(overlay["regime"], "REAL-RATE SHOCK (5%+ UST)")

        # Parse MOVE history & unset key provenance check
        parsed_move = mf.parse_tauric_move_history(
            {"data": [{"date": "2026-12-18", "close": 90.0}, {"date": "2026-12-24", "close": 105.5}]}
        )
        self.assertEqual(parsed_move["spot"], 105.5)
        self.assertIn("ELEVATED RATES VOL", parsed_move["read"])
        st_move: dict = {}
        self.assertIsNone(mf.fetch_tauric_move("", feed_states=st_move))
        self.assertFalse(st_move["tauric_move"]["retryable"])

        # Kalshi empty + Polymarket present -> graceful Polymarket fallback table
        md_fallback, _ = mf.build_markdown(
            [], None, [], dt.datetime(2026, 12, 26, 12, 0, tzinfo=dt.timezone.utc),
            polymarket=polymarket,
        )
        self.assertIn("Polymarket live cross-check fallback", md_fallback)
        self.assertIn("**Jan 2027**", md_fallback)
        self.assertIn("### 5. Feed Provenance & Health", md_fallback)
        self.assertIn("Coverage Boundary — What Free Public Data Cannot Observe", md_fallback)

        # Total graceful degradation with all empty inputs
        md_empty, _ = mf.build_markdown([], None, [], dt.datetime(2026, 12, 26, 12, 0, tzinfo=dt.timezone.utc))
        self.assertIn("_FOMC rate probabilities temporarily unavailable._", md_empty)
        self.assertIn("`UNAVAILABLE`", md_empty)
        self.assertIn("Coverage Boundary — What Free Public Data Cannot Observe", md_empty)

        with tempfile.TemporaryDirectory() as tmp:
            svg_p = Path(tmp) / "fedwatch.svg"
            mf.render_rates_svg(series_60d, svg_p)
            svg_txt = svg_p.read_text(encoding="utf-8")
            self.assertIn("<svg", svg_txt)
            self.assertIn("10Y Real (2.87%)", svg_txt)
            self.assertIn("10Y BE (2.17%)", svg_txt)

    def test_p2_credit_stress_venue_alert_and_market_date(self):
        ref = dt.date(2026, 12, 28)
        with tempfile.TemporaryDirectory() as tmp:
            p_missing = Path(tmp) / "missing.csv"
            self.assertFalse(mf.read_prior_credit_stress(p_missing, ref_date=ref))

            p_stress = Path(tmp) / "stress.csv"
            p_stress.write_text(
                "date,stress_regime,transmission_stage,orcl_5y_bp,crwv_5y_bp,hyperscaler_bond_5y_bp,tauric_ccc_oas_bp\n"
                "2026-12-26,ACUTE STRESS,SYSTEMIC HYPERSCALER CONTAGION,420.0,1000.0,60.0,800.0\n",
                encoding="utf-8",
            )
            self.assertTrue(mf.read_prior_credit_stress(p_stress, ref_date=ref))

            # Stale (>7d) stress row returns False
            self.assertFalse(mf.read_prior_credit_stress(p_stress, ref_date=dt.date(2027, 1, 10)))

            p_calm = Path(tmp) / "calm.csv"
            p_calm.write_text(
                "date,stress_regime,transmission_stage,orcl_5y_bp,crwv_5y_bp,hyperscaler_bond_5y_bp,tauric_ccc_oas_bp\n"
                "2026-12-26,CALM,CONTAINED,120.0,600.0,40.0,650.0\n",
                encoding="utf-8",
            )
            self.assertFalse(mf.read_prior_credit_stress(p_calm, ref_date=ref))

        # Threshold-based stress detection (crwv >= 1300 / hyperscaler >= 85 / ccc >= 1000)
        with tempfile.TemporaryDirectory() as tmp:
            p_thresh = Path(tmp) / "thresh.csv"
            p_thresh.write_text(
                "date,stress_regime,orcl_5y_bp,crwv_5y_bp,hyperscaler_bond_5y_bp,tauric_ccc_oas_bp\n"
                "2026-12-27,ELEVATED,200.0,1350.0,50.0,700.0\n",
                encoding="utf-8",
            )
            self.assertTrue(mf.read_prior_credit_stress(p_thresh, ref_date=ref))

        # credit_stress=True flips -60bp cut pricing to EASING / RECESSIONARY FLIGHT-TO-SAFETY
        meetings = [
            {
                "label": "Mar 2027",
                "probs": {"C26": 5.0, "C25": 80.0, "H0": 15.0, "H25": 0.0, "H26": 0.0},
                "top_code": "C25",
                "base_case": "Cut 25bp (80%)",
                "expected_bps": -60.0,
                "liquidity_tag": "Liquid",
            }
        ]
        polymarket = [
            {
                "label": "Mar 2027",
                "probs": {"C26": 2.0, "C25": 28.0, "H0": 70.0, "H25": 0.0, "H26": 0.0},
                "top_code": "H0",
                "base_case": "Hold (70%)",
                "expected_bps": -8.0,
                "volume_usd": 2_000_000.0,
                "volume_tag": "$2.0M vol",
            }
        ]
        # 2026-12-28 22:30 UTC == 2026-12-29 06:30 HKT, US Eastern date is 2026-12-28
        md, overlay = mf.build_markdown(
            meetings,
            None,
            [],
            dt.datetime(2026, 12, 28, 22, 30, tzinfo=dt.timezone.utc),
            polymarket=polymarket,
            credit_stress=True,
        )
        self.assertIn("**Rates Regime: `EASING / RECESSIONARY FLIGHT-TO-SAFETY`**", md)
        self.assertIn("> **Venue Divergence Alert:** Kalshi vs. Polymarket diverge on Mar 2027", md)
        self.assertEqual(overlay["date"], "2026-12-28")

    def test_kalshi_macro_odds_regime_gate_markdown_and_csv(self):
        from scripts.common.adapters.kalshi import MacroDistributionSnapshot
        from scripts.common.core_analysis.event_odds import BinaryEventQuote, SurvivalCurveSummary

        # 1. Recession probability >= 45% flips -60bp cut cycle to recessionary
        r_rec, _ = mf.classify_rates_regime(4.10, 1.85, 2.25, 2.25, -60.0, -10.0, recession_prob=48.0)
        self.assertEqual(r_rec, "EASING / RECESSIONARY FLIGHT-TO-SAFETY")

        # 2. Recession probability >= 35% blocks GOLDILOCKS
        r_block, _ = mf.classify_rates_regime(4.10, 1.80, 2.30, 2.28, -10.0, 2.0, recession_prob=38.0)
        self.assertEqual(r_block, "RESTRICTIVE / HIGHER-FOR-LONGER")

        # 3. Thin recession quote (<50k OI) must NOT fire the regime gate in build_markdown
        thin_rec = BinaryEventQuote("2027 US Recession (NBER)", "KXRECSSNBER-27", 60.0, spread_cents=8.0, open_interest=5_000.0, close_date="2028-01-31", liquidity_tag="Thin (5k OI) · 8¢ spd")
        treasury_goldilocks = {
            "date": "12/31/2026",
            "iso_date": "2026-12-31",
            "yields": {
                "2 Yr": {"cur": 3.90, "wow_bps": 0.0, "mom_bps": 2.0},
                "10 Yr": {"cur": 4.10, "wow_bps": 0.0, "mom_bps": 0.0, "real_cur": 1.80, "be_cur": 2.30},
            },
            "spread_2s10s": 20.0,
            "curve_move_1w": "Range-Bound",
            "curve_move_1m": "Range-Bound",
            "series_60d": [
                {"date": "2026-12-31", "us2y": 3.90, "us10y": 4.10, "real_10y": 1.80, "be_10y": 2.30},
            ],
        }
        md_thin, ov_thin = mf.build_markdown(
            [], treasury_goldilocks, [], dt.datetime(2027, 1, 1, 7, 0, tzinfo=dt.timezone.utc),
            macro_odds={"recession": thin_rec, "cpi_yoy": None, "cpi_mom": None, "payrolls": None, "u3": None},
        )
        self.assertIn("**Rates Regime: `GOLDILOCKS / CONSTRUCTIVE`**", md_thin)
        self.assertIn("Informational only (below liquidity gate)", md_thin)
        self.assertEqual(ov_thin["recession_prob_pct"], "")

        # 4. Liquid recession + full macro distribution renders & persists 21-col CSV
        liq_rec = BinaryEventQuote("2027 US Recession (NBER)", "KXRECSSNBER-27", 37.5, spread_cents=1.0, open_interest=544_000.0, close_date="2028-01-31", liquidity_tag="Liquid (544k OI)")
        cpi_snap = MacroDistributionSnapshot(
            "KXCPIYOY", "KXCPIYOY-26DEC", "Dec 2026", "2027-01-13",
            SurvivalCurveSummary(3.27, 3.21, 3.32, {3.0: 99.5}, {}, 10, 696_000.0, 15_000.0, 1.0, "Liquid (696k OI)"),
        )
        nfp_snap = MacroDistributionSnapshot(
            "KXPAYROLLS", "KXPAYROLLS-26DEC", "Dec 2026", "2027-01-08",
            SurvivalCurveSummary(83_700.0, 24_000.0, 132_000.0, {}, {0.0: 14.5}, 8, 29_700.0, 8_200.0, 2.5, "Mod (30k OI)"),
        )
        u3_snap = MacroDistributionSnapshot(
            "KXU3", "KXU3-26DEC", "Dec 2026", "2027-01-08",
            SurvivalCurveSummary(3.99, 3.92, 4.05, {4.5: 1.5}, {}, 8, 26_700.0, 2_600.0, 3.5, "Mod (27k OI)"),
        )
        md_liq, ov_liq = mf.build_markdown(
            [], treasury_goldilocks, [], dt.datetime(2027, 1, 1, 7, 0, tzinfo=dt.timezone.utc),
            macro_odds={"recession": liq_rec, "cpi_yoy": cpi_snap, "cpi_mom": None, "payrolls": nfp_snap, "u3": u3_snap},
        )
        self.assertIn("**Rates Regime: `RESTRICTIVE / HIGHER-FOR-LONGER`**", md_liq)
        self.assertIn("Macro Event Odds (`Kalshi`)", md_liq)
        self.assertIn("#### Macro Event & Recession Expectations", md_liq)
        self.assertIn("CPI YoY (`KXCPIYOY`)", md_liq)
        self.assertIn("Nonfarm Payrolls (`KXPAYROLLS`)", md_liq)
        self.assertIn("Kalshi Macro (`RECSS/CPI/NFP/U3`)", md_liq)
        self.assertEqual(ov_liq["recession_prob_pct"], "37.5")
        self.assertEqual(ov_liq["cpi_yoy_implied"], "3.27")
        self.assertEqual(ov_liq["nfp_implied_k"], "83.7")
        self.assertEqual(ov_liq["u3_implied"], "3.99")

        with tempfile.TemporaryDirectory() as tmp:
            csv_p = Path(tmp) / "fedwatch-history.csv"
            rows = mf.update_history_csv(csv_p, treasury_goldilocks["series_60d"], ov_liq)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["recession_prob_pct"], "37.5")
            self.assertEqual(rows[0]["nfp_implied_k"], "83.7")
            self.assertEqual(len(mf.HISTORY_COLUMNS), 25)

            # Verify Positioning & AI Credit read-across picks up new columns cleanly
            from scripts.monitors import monitor_ai_credit as mac
            from scripts.monitors import monitor_positioning as mp

            pos_ctx = mp.read_cross_monitor_context(csv_p, None, ref_date=dt.date(2027, 1, 1))
            self.assertEqual(pos_ctx["recession_prob_pct"], 37.5)
            self.assertEqual(pos_ctx["cpi_yoy_implied"], 3.27)
            self.assertEqual(pos_ctx["nfp_implied_k"], 83.7)

            ac_ctx = mac.load_upstream_macro_context(csv_p, None, ref_date=dt.date(2027, 1, 1))
            self.assertEqual(ac_ctx["fedwatch"]["recession_prob_pct"], 37.5)
            self.assertEqual(ac_ctx["fedwatch"]["nfp_implied_k"], 83.7)

    def test_phase5_sofr_iorb_calendar_filter_30y_and_fci(self) -> None:
        now_utc = dt.datetime(2026, 12, 31, 0, 0, tzinfo=dt.timezone.utc)
        treasury = {
            "date": "12/30/2026",
            "iso_date": "2026-12-30",
            "prev_1w_date": "12/23/2026",
            "prev_1m_date": "11/30/2026",
            "yields": {
                "1 Mo": {"cur": 4.20, "wow_bps": 0.0, "mom_bps": 0.0, "real_cur": None, "real_wow_bps": None, "real_mom_bps": None, "be_cur": None, "be_mom_bps": None},
                "3 Mo": {"cur": 4.18, "wow_bps": 0.0, "mom_bps": 0.0, "real_cur": None, "real_wow_bps": None, "real_mom_bps": None, "be_cur": None, "be_mom_bps": None},
                "1 Yr": {"cur": 4.10, "wow_bps": 0.0, "mom_bps": 0.0, "real_cur": None, "real_wow_bps": None, "real_mom_bps": None, "be_cur": None, "be_mom_bps": None},
                "2 Yr": {"cur": 4.15, "wow_bps": 2.0, "mom_bps": 5.0, "real_cur": None, "real_wow_bps": None, "real_mom_bps": None, "be_cur": None, "be_mom_bps": None},
                "5 Yr": {"cur": 4.35, "wow_bps": 3.0, "mom_bps": 8.0, "real_cur": 2.05, "real_wow_bps": 1.0, "real_mom_bps": 4.0, "be_cur": 2.30, "be_mom_bps": 4.0},
                "10 Yr": {"cur": 4.65, "wow_bps": 4.0, "mom_bps": 10.0, "real_cur": 2.25, "real_wow_bps": 2.0, "real_mom_bps": 6.0, "be_cur": 2.40, "be_mom_bps": 4.0},
                "30 Yr": {"cur": 5.06, "wow_bps": 6.0, "mom_bps": 14.0, "real_cur": 2.64, "real_wow_bps": 3.0, "real_mom_bps": 9.0, "be_cur": 2.42, "be_mom_bps": 5.0},
            },
            "spread_2s10s": 50.0,
            "spread_3m10y": 47.0,
            "spread_5s30s": 71.0,
            "fwd_5y5y": 2.50,
            "curve_move_1w": "Range-Bound",
            "curve_move_1m": "Bear Steepener (Term-Premium / Fiscal Selloff)",
            "real10_chg_63d_bp": -28.0,
            "real10_chg_126d_bp": -42.0,
            "us10y_chg_63d_bp": -20.0,
            "series_60d": [{"date": "2026-12-30", "us2y": 4.15, "us5y": 4.35, "us10y": 4.65, "us30y": 5.06, "spread_2s10s_bp": 50.0, "real_5y": 2.05, "real_10y": 2.25, "real_30y": 2.64, "be_5y": 2.30, "be_10y": 2.40, "fwd_5y5y": 2.50}],
        }
        # Year-end 1-day SOFR spike (filtered) + FRED IORB/NFCI easing
        plumbing_turn = {
            "effr": 4.16,
            "effr_date": "2026-12-30",
            "target_low": 4.00,
            "target_high": 4.25,
            "sofr": 4.28,
            "sofr_date": "2026-12-30",
            "sofr_p99": 4.38,
            "sofr_effr_spread_bp": 12.0,
            "sofr_history": [
                ("2026-12-30", 4.28, 4.38),
                ("2026-12-29", 4.19, 4.24),
                ("2026-12-28", 4.18, 4.23),
            ],
            "rrp_bn": 32.5,
        }
        base_d = dt.date(2026, 6, 1)
        fred_data = {
            "iorb": 4.15,
            "iorb_date": "2026-12-30",
            "nfci": -0.46,
            "nfci_date": "2026-12-25",
            "nfci_series": [
                ((base_d + dt.timedelta(days=7 * i)).isoformat(), round(-0.20 - 0.01 * i, 3))
                for i in range(28)
            ],
        }
        md, overlay = mf.build_markdown(
            [], treasury, [], now_utc, plumbing=plumbing_turn, fred_data=fred_data
        )
        self.assertIn("Long-End & FCI Impulse", md)
        self.assertIn("EQUITY COMPETITION ACTIVE", md)
        self.assertIn("EASING IMPULSE (TAILWIND)", md)
        self.assertIn("+13.0 bps vs IORB 4.15%", md)
        self.assertIn("MONTH/QUARTER-END TURN (FILTERED)", md)
        self.assertEqual(overlay["iorb"], "4.15")
        self.assertEqual(overlay["sofr_iorb_bp"], "13.0")
        self.assertEqual(overlay["nfci"], "-0.470")
        self.assertEqual(overlay["nfci_13w_chg"], "-0.130")

        # 3-day persistent SOFR >= +10bp vs IORB overrides calendar filter
        plumbing_3d = {
            **plumbing_turn,
            "sofr_history": [
                ("2026-12-30", 4.28, 4.38),
                ("2026-12-29", 4.27, 4.37),
                ("2026-12-28", 4.26, 4.36),
            ],
        }
        md_3d, _ = mf.build_markdown(
            [], treasury, [], now_utc, plumbing=plumbing_3d, fred_data=fred_data
        )
        self.assertIn("REPO FUNDING TIGHTENING", md_3d)


if __name__ == "__main__":
    unittest.main()
