import datetime as dt
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from scripts.monitors import monitor_positioning as mp


class TestMonitorPositioning(unittest.TestCase):
    def test_cta_metrics_flip_triggers_and_cliff_detection(self):
        pos = {
            "Price": "740.23",
            "SMA20": "2.46%",
            "SMA50": "0.22%",
            "SMA200": "0.43%",
            "Volatility": "0.98% 1.45%",
            "Rel Volume": "0.29",
            "Perf Week": "2.93%",
            "Perf Month": "2.98%",
            "Perf YTD": "8.55%",
        }
        m = mp.compute_cta_metrics(pos)
        self.assertAlmostEqual(m["triggers"]["dma20"], 740.23 / 1.0246, places=2)
        self.assertAlmostEqual(m["triggers"]["dma50"], 740.23 / 1.0022, places=2)
        self.assertAlmostEqual(m["triggers"]["dma200"], 740.23 / 1.0043, places=2)
        self.assertGreater(m["cta_score"], 0)
        self.assertLess(m["rv_1w_est"], m["rv_1m_est"])
        self.assertEqual(len(m["cliff_flags"]), 2)
        self.assertAlmostEqual(m["rel_vol"], 0.29, places=2)

    def test_vol_control_flow_details_and_shock_matrix(self):
        flow, _ = mp.compute_vol_control_flow(9.3, 13.8, 0.792)
        self.assertEqual(flow, "MECHANICAL BUYING")
        flow_sell, _ = mp.compute_vol_control_flow(18.0, 12.0, 0.90)
        self.assertEqual(flow_sell, "FORCED SELLING")

        vc = mp.compute_vol_control_details(14.82, 9.3, 13.8, target_vol=10.0)
        self.assertGreater(vc["projected_alloc"], vc["blended_alloc"])
        self.assertGreater(vc["delta_5d_pp"], 0.0)
        self.assertAlmostEqual(vc["breakeven_daily_pct"], 0.87, places=2)

        cta_rows = [
            {
                "ticker": "SPY",
                "label": "S&P 500",
                "pos": {"Price": "740.23", "SMA20": "2.46%", "SMA50": "0.22%", "SMA200": "0.43%"},
                "metrics": mp.compute_cta_metrics({"Price": "740.23", "SMA20": "2.46%", "SMA50": "0.22%", "SMA200": "0.43%"}),
            },
            {
                "ticker": "QQQ",
                "label": "Nasdaq-100",
                "pos": {"Price": "680.84", "SMA20": "3.62%", "SMA50": "1.19%", "SMA200": "-1.12%"},
                "metrics": mp.compute_cta_metrics({"Price": "680.84", "SMA20": "3.62%", "SMA50": "1.19%", "SMA200": "-1.12%"}),
            },
            {
                "ticker": "IWM",
                "label": "Russell 2000",
                "pos": {"Price": "268.07", "SMA20": "-0.16%", "SMA50": "-1.57%", "SMA200": "-4.39%"},
                "metrics": mp.compute_cta_metrics({"Price": "268.07", "SMA20": "-0.16%", "SMA50": "-1.57%", "SMA200": "-4.39%"}),
            },
        ]
        eq_cta, w_cta = mp.compute_weighted_cta_score(cta_rows)
        self.assertGreater(w_cta, eq_cta)  # 50% SPY + 35% QQQ outweighs 15% IWM

        matrix = mp.compute_cta_shock_matrix(cta_rows)
        self.assertEqual(len(matrix), 5)
        flat = next(r for r in matrix if "Flat" in r["scenario"])
        self.assertEqual(flat["delta_score"], 0)
        self.assertIn("Hold", flat["flow"])
        down_15 = next(r for r in matrix if "-1.5%" in r["scenario"])
        self.assertLess(down_15["weighted_delta"], -15)
        self.assertIn("SPY breaks 50D", down_15["flips"])
        self.assertIn("SPY breaks 200D", down_15["flips"])
        up_2 = next(r for r in matrix if "+2.0%" in r["scenario"])
        self.assertIn("QQQ reclaims 200D", up_2["flips"])
        tail_5 = next(r for r in matrix if "-5.0%" in r["scenario"])
        self.assertLessEqual(tail_5["weighted_score"], down_15["weighted_score"])

    def test_dispersion_correlation_and_cboe_options_parsing(self):
        vix = [("2026-12-23", 15.68), ("2026-12-24", 14.82)]
        cor1m = [("2026-12-23", 10.99), ("2026-12-24", 9.70)]
        cor3m = [("2026-12-23", 11.93), ("2026-12-24", 11.51)]
        dspx = [("2026-12-23", 34.31), ("2026-12-24", 33.99)]
        vxn = [("2026-12-24", 20.14)]
        rvx = [("2026-12-24", 16.62)]
        d = mp.analyze_dispersion_correlation(vix, cor1m, cor3m, dspx, vxn, rvx)
        self.assertTrue(d["pinch"])
        self.assertAlmostEqual(d["disp_spread"], 19.2, places=1)
        self.assertAlmostEqual(d["vxn_spread"], 5.32, places=2)

        payload = {
            "ratios": [
                {"name": "TOTAL PUT/CALL RATIO", "value": "0.61"},
                {"name": "EQUITY PUT/CALL RATIO", "value": "0.44"},
                {"name": "INDEX PUT/CALL RATIO", "value": "0.74"},
                {"name": "SPX + SPXW + SPXO PUT/CALL RATIO", "value": "0.95"},
                {"name": "CBOE VOLATILITY INDEX (VIX) PUT/CALL RATIO", "value": "0.38"},
            ],
            "SUM OF ALL PRODUCTS": [
                {"name": "VOLUME", "call": 5585591, "put": 3412085, "total": 8997676},
                {"name": "OPEN INTEREST", "call": 372595522, "put": 271918257, "total": 644513779},
            ],
            "EQUITY OPTIONS": [
                {"name": "VOLUME", "call": 1741844, "put": 774601, "total": 2516445},
                {"name": "OPEN INTEREST", "call": 265346010, "put": 164021664, "total": 429367674},
            ],
            "SPX + SPXW + SPXO": [
                {"name": "VOLUME", "call": 1872598, "put": 1531629, "total": 3404227},
                {"name": "OPEN INTEREST", "call": 9408253, "put": 12900502, "total": 22308755},
            ],
            "CBOE VOLATILITY INDEX (VIX)": [
                {"name": "VOLUME", "call": 402110, "put": 151187, "total": 553297},
                {"name": "OPEN INTEREST", "call": 6695929, "put": 2719233, "total": 9415162},
            ],
        }
        snap = mp.parse_cboe_daily_options_payload("2026-12-24", payload)
        summary = mp.summarize_cboe_options([snap])
        self.assertAlmostEqual(summary["equity_pc"], 0.44, places=2)
        self.assertAlmostEqual(summary["spx_oi_pc"], 1.37, places=2)
        self.assertAlmostEqual(summary["vix_oi_cp"], 2.46, places=2)
        self.assertIn("call froth", summary["read"])

    def test_regime_classification_calendar_and_pm_scorecard(self):
        r1, _ = mp.classify_positioning_regime(27.0, 1.05, -45, 50.0, 30.0)
        self.assertEqual(r1, "MECHANICAL FLUSH")
        r2, _ = mp.classify_positioning_regime(12.0, 0.82, 75, 120.0, 88.0)
        self.assertEqual(r2, "CROWDED / AIR-POCKET")
        r3, _ = mp.classify_positioning_regime(
            14.8, 0.79, -4, 71.0, 44.0, skew=132.0, has_trigger_cliff=True, factor_stress=False, correlation_pinch=True
        )
        self.assertEqual(r3, "FRAGILE / TRIGGER CLIFF")
        r4, _ = mp.classify_positioning_regime(15.0, 0.85, 35, 85.0, 22.0, skew=132.0, has_trigger_cliff=False, factor_stress=False)
        self.assertEqual(r4, "ASYMMETRIC LONG")

        self.assertTrue(mp.is_quarterly_roll_date("2026-12-21"))
        self.assertFalse(mp.is_quarterly_roll_date("2026-11-10"))
        cal = mp.compute_mechanical_calendar(dt.date(2026, 12, 26), spy_rel_vol=0.29)
        titles = [t for t, _ in cal]
        self.assertIn("Quarter/Year-End Rebalance", titles)
        self.assertNotIn("Buyback Blackout Window", titles)
        self.assertIn("Thin Liquidity Tape", titles)

        sc = mp.build_pm_positioning_scorecard(
            {
                "vix_ratio": 0.792, "vix9d_ratio": 0.79, "vix1d": 11.19,
                "cor1m": 9.7, "disp_spread": 19.2, "vxn_spread": 5.3, "corr_pinch": True,
                "skew": 152.4, "vvix": 79.1,
                "equity_pc": 0.44, "equity_pc_5d": 0.53, "spx_pc": 0.82, "vix_oi_cp": 2.46,
                "weighted_cta": 6, "eq_cta": -4, "shock_down15_delta": -29, "has_cliff": True,
                "vol_ctrl_flow": "MECHANICAL BUYING", "vol_ctrl_alloc": 71.0, "vol_ctrl_delta_5d": 6.1, "vol_ctrl_be": 0.87,
                "smh_sma200": -15.2, "mtum_sma200": -7.5, "sphb_splv_1w": -2.81, "rsp_spy_1m": -1.16,
                "es_cot_pct": 44.0, "rty_cot_pct": 88.0, "vix_cot_pct": 42.0, "jpy_lev_net": -18220,
                "spy_rel_vol": 0.29, "real_10y": 2.87, "orcl_cds": 356.5, "crwv_cds": 1154.4,
            }
        )
        self.assertLessEqual(sc["total"], -3)
        self.assertIn("DEFENSIVE", sc["call"])

    def test_build_markdown_v3_dashboard_contract_and_svg(self):
        vix = [("2026-12-22", 18.0), ("2026-12-23", 16.0), ("2026-12-24", 14.82)]
        vix3m = [("2026-12-22", 19.5), ("2026-12-23", 19.0), ("2026-12-24", 18.71)]
        vix9d = [("2026-12-22", 16.0), ("2026-12-23", 13.5), ("2026-12-24", 11.71)]
        vix1d = [("2026-12-24", 11.19)]
        cor1m = [("2026-12-22", 13.1), ("2026-12-23", 11.0), ("2026-12-24", 9.70)]
        cor3m = [("2026-12-24", 11.51)]
        dspx = [("2026-12-22", 35.4), ("2026-12-23", 34.3), ("2026-12-24", 33.99)]
        vvix = [("2026-12-24", 79.12)]
        skew = [("2026-12-24", 152.37)]
        spy_pos = {
            "Price": "740.23", "SMA20": "2.46%", "SMA50": "0.22%", "SMA200": "0.43%",
            "Volatility": "0.98% 1.45%", "Rel Volume": "0.29",
            "Perf Week": "2.93%", "Perf Month": "2.98%", "Perf YTD": "8.55%",
        }
        smh_pos = {
            "Price": "448.65", "SMA20": "1.39%", "SMA50": "-5.94%", "SMA200": "-15.24%",
            "Volatility": "2.79% 3.71%", "Perf Week": "-4.19%", "Perf Month": "5.13%", "Perf YTD": "20.0%",
        }
        cta_rows = [{"ticker": "SPY", "label": "S&P 500", "pos": spy_pos, "metrics": mp.compute_cta_metrics(spy_pos)}]
        factor_rows = [{"ticker": "SMH", "label": "Semiconductors", "role": "AI Beta", "pos": smh_pos, "metrics": mp.compute_cta_metrics(smh_pos)}]
        cot_rows = [
            {
                "symbol": "ES", "name": "S&P 500 E-Mini", "date": "2026-12-21",
                "lev_net": -376183, "lev_wow": -199899, "lev_4w": -120000,
                "lev_pct_oi": -20.1, "lev_52w_pct": 44.0, "am_net": 899685, "am_52w_pct": 72.0, "dealer_net": -410000,
                "caveat": "Index hedge/arb vs Asset Mgr long; Roll-week WoW noise",
            },
            {
                "symbol": "VIX", "name": "CBOE VIX Futures", "date": "2026-12-21",
                "lev_net": -15240, "lev_wow": 2662, "lev_4w": -4100,
                "lev_pct_oi": -5.2, "lev_52w_pct": 38.0, "am_net": 19143, "am_52w_pct": 64.0, "dealer_net": 1839,
                "caveat": "Vol carry / tail hedge",
            },
        ]
        options_stats = {
            "total_pc": 0.61, "total_pc_5d": 0.74, "equity_pc": 0.44, "equity_pc_5d": 0.53,
            "spx_pc": 0.82, "spx_pc_5d": 0.92, "vix_pc": 0.38, "vix_pc_5d": 0.49,
            "inst_retail_gap": 0.38, "inst_retail_gap_5d": 0.39,
            "spx_oi_pc": 1.37, "eq_oi_pc": 0.62, "vix_oi_cp": 2.46,
            "spx_oi_m": 22.3, "vix_oi_m": 9.4,
            "read": "**Retail single-stock call froth vs. institutional SPX/VIX hedging**",
        }
        tauric_move = {
            "date": "2026-12-24", "spot": 82.73, "chg_1w": -4.86, "chg_1m": -15.40,
            "pct_60d": 15.0, "bars": 60, "read": "Contained rates volatility (`MOVE < 85`) — supportive for risk-parity carry",
        }
        tauric_credit = {
            "date": "2026-12-23",
            "ladder_bp": {"AAA": 47.0, "AA": 68.0, "A": 80.0, "BBB": 121.0, "BB": 208.0, "B": 396.0, "CCC": 1332.0},
            "bbb_bp": 121.0, "bb_bp": 208.0, "b_bp": 396.0, "ccc_bp": 1332.0,
            "ccc_bb_bp": 1124.0, "hy_ig_bp": 87.0, "distress": True,
            "read": "**HY TAIL DECOMPRESSION (`CCC ≥ 1,000 bp`)** — distressed lower-tier credit diverging beneath calm equity vol",
        }
        tauric_vts = {
            "vix_live": 17.14, "vix_live_chg": 2.32, "vix_live_date": "2026-12-28",
            "vix_live_time": "2026-12-28T11:28:01Z", "vix_1y": 22.61, "vix_1y_date": "2026-12-24",
            "structure": "contango", "slope": 3.89,
        }
        md, hist = mp.build_markdown(
            vix, vix3m, cta_rows, cot_rows,
            dt.datetime(2026, 12, 26, 11, 0, tzinfo=dt.timezone.utc),
            chart_url="https://example.com/positioning-trend.svg",
            vix1d_series=vix1d, vix9d_series=vix9d, vvix_series=vvix, skew_series=skew,
            cor1m_series=cor1m, cor3m_series=cor3m, dspx_series=dspx,
            options_stats=options_stats, factor_rows=factor_rows,
            cross_context={"us10y": 5.04, "real_10y": 2.87, "orcl_cds": 356.5, "crwv_cds": 1154.4, "ford_cds": 173.8},
            tauric_move=tauric_move, tauric_credit=tauric_credit, tauric_vts=tauric_vts,
        )
        # web/server.js extractSummaryMetrics regex contract
        self.assertRegex(md, r"\*\*Positioning Regime:\s*`([^`]+)`\*\*")
        self.assertRegex(md, r"VIX\s+\*\*([\d.]+)\*\*")
        self.assertRegex(md, r"Ratio\s+\*\*([\d.]+)\*\*")
        self.assertRegex(md, r"SKEW\s+\*\*([\d.]+)\*\*")
        self.assertRegex(md, r"Composite Score\s+\*\*([+-]?\d+)\s*/\s*100\*\*")
        self.assertIn("PM Gross / Net Exposure Scorecard", md)
        self.assertIn("EXTREME CORRELATION PINCH", md)
        self.assertIn("VIX1Y **22.61**", md)
        self.assertIn("Rates Vol (`MOVE`) & Credit OAS", md)
        self.assertIn("MOVE **82.73**", md)
        self.assertIn("`CCC` **1,332 bp**", md)
        self.assertIn("Corporate Credit OAS Ladder", md)
        self.assertIn("### 6. Feed Provenance & Health", md)
        self.assertIn("### 7. Coverage Boundary — What Free Public Data Cannot Observe", md)
        self.assertEqual(hist["regime"], "FRAGILE / TRIGGER CLIFF")
        self.assertEqual(hist["vol_ctrl_flow"], "MECHANICAL BUYING")
        self.assertEqual(hist["cor1m"], "9.70")
        self.assertEqual(hist["pc_equity"], "0.44")

        with tempfile.TemporaryDirectory() as tmp:
            svg_path = Path(tmp) / "trend.svg"
            mp.render_vix_term_svg(vix, vix3m, svg_path, vix9d_series=vix9d, cor1m_series=cor1m, dspx_series=dspx)
            svg_txt = svg_path.read_text(encoding="utf-8")
            self.assertIn("<svg", svg_txt)
            self.assertIn("VIX9D (11.71)", svg_txt)
            self.assertIn("COR1M (9.7%)", svg_txt)

    def test_tauric_move_credit_vts_parsers_and_provenance(self):
        move = mp.parse_tauric_move_history(
            {
                "data": [
                    {"date": f"2026-11-{d:02d}", "close": 100.0 + d * 0.5}
                    for d in range(1, 25)
                ]
                + [{"date": "2026-12-24", "close": 122.5}]
            }
        )
        self.assertEqual(move["date"], "2026-12-24")
        self.assertAlmostEqual(move["spot"], 122.5)
        self.assertIn("ACUTE BOND-VOL STRESS", move["read"])

        cs = mp.parse_tauric_credit_spreads(
            {
                "data": [
                    {"label": "BBB", "latest": {"value": 1.21, "period": {"end": "2026-12-23"}}},
                    {"label": "BB", "latest": {"value": 2.08, "period": {"end": "2026-12-23"}}},
                    {"label": "CCC", "latest": {"value": 13.32, "period": {"end": "2026-12-23"}}},
                ]
            }
        )
        self.assertEqual(cs["bbb_bp"], 121.0)
        self.assertEqual(cs["ccc_bp"], 1332.0)
        self.assertEqual(cs["ccc_bb_bp"], 1124.0)
        self.assertTrue(cs["distress"])

        vts = mp.parse_tauric_vts(
            {
                "spot": {"price": 17.14, "session_date": "2026-12-28", "change": {"absolute": 2.32}},
                "vix_1y": {"price": 22.61, "session_date": "2026-12-24"},
                "structure": "contango",
                "slope": 3.89,
            }
        )
        self.assertEqual(vts["vix_live"], 17.14)
        self.assertEqual(vts["vix_1y"], 22.61)

        # Unset key degrades cleanly with retryable=False
        st: dict = {}
        self.assertIsNone(mp.fetch_tauric_move("", feed_states=st))
        self.assertIsNone(mp.fetch_tauric_credit_spreads("", feed_states=st))
        self.assertIsNone(mp.fetch_tauric_vts("", feed_states=st))
        self.assertFalse(st["tauric_move"]["retryable"])
        self.assertFalse(st["tauric_credit_oas"]["retryable"])
        self.assertFalse(st["tauric_vts"]["retryable"])

    def test_pm_scorecard_spec_bounds_edge_cases_and_monotonicity(self):
        max_bull = {
            "vix_ratio": 0.80, "vix9d_ratio": 0.85, "vix1d": 10.5,
            "cor1m": 22.0, "disp_spread": 10.0, "vxn_spread": 2.0, "corr_pinch": False,
            "skew": 128.0, "vvix": 82.0,
            "equity_pc": 0.85, "equity_pc_5d": 0.82, "spx_pc": 0.70, "vix_oi_cp": 1.4,
            "weighted_cta": 40, "eq_cta": 35, "shock_down15_delta": -5, "shock_up20_delta": 18, "has_cliff": False,
            "vol_ctrl_flow": "MECHANICAL BUYING", "vol_ctrl_alloc": 85.0, "vol_ctrl_delta_5d": 5.5, "vol_ctrl_be": 0.90,
            "smh_sma200": 8.0, "mtum_sma200": 6.0, "sphb_splv_1w": 1.2, "rsp_spy_1m": 0.4,
            "es_cot_pct": 10.0, "rty_cot_pct": 40.0, "vix_cot_pct": 55.0, "jpy_lev_net": -15000,
            "spy_rel_vol": 1.05, "real_10y": 1.80, "orcl_cds": 120.0, "crwv_cds": 450.0,
            "move_spot": 80.0, "ccc_oas_bp": 650.0,
        }
        res_bull = mp.build_pm_positioning_scorecard(max_bull)
        self.assertEqual(res_bull["total"], mp.SCORECARD_MAX_SCORE)
        self.assertEqual(res_bull["max_score"], 11)
        self.assertEqual(res_bull["min_score"], -14)
        self.assertFalse(res_bull["forced_unwind"])
        self.assertEqual(res_bull["missing_signals"], [])
        self.assertIn("EXPAND GROSS", res_bull["call"])

        max_bear = {
            "vix_ratio": 1.05, "vix9d_ratio": 1.12, "vix1d": 32.0,
            "cor1m": 8.5, "disp_spread": 22.0, "vxn_spread": 8.0, "corr_pinch": True,
            "skew": 155.0, "vvix": 118.0,
            "equity_pc": 0.42, "equity_pc_5d": 0.45, "spx_pc": 0.95, "vix_oi_cp": 2.6,
            "weighted_cta": -45, "eq_cta": -50, "shock_down15_delta": -25, "has_cliff": True,
            "vol_ctrl_flow": "FORCED SELLING", "vol_ctrl_alloc": 40.0, "vol_ctrl_delta_5d": -8.0, "vol_ctrl_be": 0.45,
            "smh_sma200": -14.0, "mtum_sma200": -8.0, "sphb_splv_1w": -2.5, "rsp_spy_1m": -2.0,
            "es_cot_pct": 60.0, "rty_cot_pct": 92.0, "vix_cot_pct": 12.0, "jpy_lev_net": 50000,
            "spy_rel_vol": 0.40, "real_10y": 2.75, "orcl_cds": 350.0, "crwv_cds": 1150.0,
            "move_spot": 115.0, "ccc_oas_bp": 1350.0,
        }
        res_bear = mp.build_pm_positioning_scorecard(max_bear)
        self.assertEqual(res_bear["total"], mp.SCORECARD_MIN_SCORE)
        self.assertTrue(res_bear["forced_unwind"])
        self.assertEqual(len(res_bear["forced_unwind_reasons"]), 2)
        self.assertIn("MAX DEFENSIVE", res_bear["call"])

        # Empty / all-None input never crashes, fails closed to HOLD / VERIFY, and tracks missing signals
        res_empty = mp.build_pm_positioning_scorecard({})
        self.assertEqual(res_empty["total"], 0)
        self.assertTrue(res_empty["data_unavailable"])
        self.assertIn("HOLD / VERIFY", res_empty["call"])
        self.assertGreaterEqual(len(res_empty["missing_signals"]), 7)

        # Falsy-zero & missing-data fidelity checks (spec Section 2)
        cot_zero = mp.build_pm_positioning_scorecard({"es_cot_pct": 0.0, "rty_cot_pct": 50.0, "vix_cot_pct": 50.0})
        cot_row = dict((r[0], r[2]) for r in cot_zero["rows"])
        self.assertEqual(cot_row["CFTC Fast-Money & Carry COT"], 1)

        # jpy_lev_net is context-only and must not alter score
        cot_jpy = mp.build_pm_positioning_scorecard({"es_cot_pct": 0.0, "rty_cot_pct": 50.0, "vix_cot_pct": 50.0, "jpy_lev_net": -120000})
        self.assertEqual(cot_jpy["total"], cot_zero["total"])

        # Missing rsp_spy_1m cannot falsely award +2 in Signal 7
        s7_missing = mp.build_pm_positioning_scorecard({"smh_sma200": 8.0, "mtum_sma200": 6.0, "rsp_spy_1m": None})
        s7_scores = dict((r[0], r[2]) for r in s7_missing["rows"])
        self.assertEqual(s7_scores["Factor, Breadth & Pod Tape"], 0)

        # Missing cor1m still respects vxn_spread >= 6.0 in Signal 2
        s2_vxn = mp.build_pm_positioning_scorecard({"cor1m": None, "vxn_spread": 6.5})
        s2_scores = dict((r[0], r[2]) for r in s2_vxn["rows"])
        self.assertEqual(s2_scores["Dispersion / Correlation Pinch"], -1)

        # Circuit breaker overrides even a max-bullish setup
        cb_vix = mp.build_pm_positioning_scorecard({**max_bull, "vix_ratio": 1.00})
        self.assertTrue(cb_vix["forced_unwind"])
        self.assertIn("MAX DEFENSIVE", cb_vix["call"])
        cb_vc = mp.build_pm_positioning_scorecard({**max_bull, "vol_ctrl_flow": "FORCED SELLING"})
        self.assertTrue(cb_vc["forced_unwind"])
        self.assertIn("MAX DEFENSIVE", cb_vc["call"])

        # All 5 directive bands at exact boundary scores (+5, +4, +2, +1, -2, -3, -9, -10)
        # Construct exact totals by toggling clean orthogonal signals
        base_zero = {
            "vix_ratio": 0.92, "cor1m": 17.0, "skew": 140.0, "vvix": 95.0,
            "equity_pc": 0.52, "weighted_cta": 0, "vol_ctrl_flow": "NEUTRAL",
            "smh_sma200": -2.0, "mtum_sma200": -1.0, "es_cot_pct": 50.0,
            "spy_rel_vol": 1.0, "real_10y": 1.5, "orcl_cds": 100.0,
        }
        self.assertEqual(mp.build_pm_positioning_scorecard(base_zero)["total"], 0)
        self.assertIn("NEUTRAL", mp.build_pm_positioning_scorecard(base_zero)["call"])
        # +1 -> NEUTRAL; +2 -> CONSTRUCTIVE; +4 -> CONSTRUCTIVE; +5 -> EXPAND
        self.assertIn("NEUTRAL", mp.build_pm_positioning_scorecard({**base_zero, "vix_ratio": 0.88})["call"])
        self.assertIn("CONSTRUCTIVE", mp.build_pm_positioning_scorecard({**base_zero, "vix_ratio": 0.80})["call"])
        self.assertIn("CONSTRUCTIVE", mp.build_pm_positioning_scorecard({**base_zero, "vix_ratio": 0.80, "equity_pc": 0.85})["call"])
        self.assertIn("EXPAND", mp.build_pm_positioning_scorecard({**base_zero, "vix_ratio": 0.80, "equity_pc": 0.85, "cor1m": 22.0})["call"])
        # -2 -> NEUTRAL; -3 -> DEFENSIVE; -9 -> DEFENSIVE; -10 -> MAX DEFENSIVE (even without forced_unwind)
        self.assertIn("NEUTRAL", mp.build_pm_positioning_scorecard({**base_zero, "corr_pinch": True})["call"])
        self.assertIn("DEFENSIVE / HEDGED", mp.build_pm_positioning_scorecard({**base_zero, "corr_pinch": True, "vvix": 112.0})["call"])
        bear_minus_9 = {
            **base_zero,
            "vix_ratio": 0.96,           # -1 (no forced_unwind)
            "corr_pinch": True,          # -2
            "vvix": 130.0,               # -2 (vol cluster = -1 + -2 + 0 = -3, within cap)
            "has_cliff": True, "shock_down15_delta": -25,  # -2
            "real_10y": 2.70, "orcl_cds": 300.0,  # -2
        }
        r_m9 = mp.build_pm_positioning_scorecard(bear_minus_9)
        self.assertEqual(r_m9["total"], -9)
        self.assertFalse(r_m9["forced_unwind"])
        self.assertIn("DEFENSIVE / HEDGED", r_m9["call"])
        r_m10 = mp.build_pm_positioning_scorecard({**bear_minus_9, "vix_cot_pct": 15.0})
        self.assertEqual(r_m10["total"], -10)
        self.assertFalse(r_m10["forced_unwind"])
        self.assertIn("MAX DEFENSIVE", r_m10["call"])

        # Monotonicity audit: worsening bearish inputs must never increase total score
        for key, sequence in (
            ("vix_ratio", [0.78, 0.85, 0.92, 0.97, 1.05]),
            ("skew", [125.0, 140.0, 155.0]),
            ("vvix", [80.0, 100.0, 115.0]),
            ("smh_sma200", [10.0, -2.0, -12.0]),
            ("real_10y", [1.50, 2.20, 2.75]),
            ("move_spot", [75.0, 95.0, 115.0]),
            ("orcl_cds", [100.0, 200.0, 320.0]),
            ("crwv_cds", [400.0, 700.0, 1100.0]),
            ("ccc_oas_bp", [600.0, 900.0, 1300.0]),
        ):
            scores = [mp.build_pm_positioning_scorecard({**max_bull, key: v})["total"] for v in sequence]
            self.assertEqual(scores, sorted(scores, reverse=True), f"Non-monotonic total for {key}: {scores}")

    def test_regime_spec_precedence_parity_and_missing_data(self):
        # Term structure & factor stress parity with Scorecard Signals 1 and 7
        self.assertEqual(mp.classify_term_structure(None), "Unavailable")
        self.assertEqual(mp.classify_term_structure(0.94), "Contango (Calm)")
        self.assertEqual(mp.classify_term_structure(0.95), "Flat / Watch")
        self.assertEqual(mp.classify_term_structure(1.00), "Backwardation (Stress)")

        self.assertFalse(mp.compute_factor_stress(-7.0, 0.0))
        self.assertTrue(mp.compute_factor_stress(-10.0, 0.0))
        self.assertTrue(mp.compute_factor_stress(0.0, -5.0))
        self.assertFalse(mp.compute_factor_stress(None, None))

        # Circuit-breaker alignment: vix_ratio >= 1.00 or FORCED SELLING overrides bullish/crowded regimes
        r_vr, _ = mp.classify_positioning_regime(12.0, 1.00, 75, 120.0, 88.0)
        self.assertEqual(r_vr, "MECHANICAL FLUSH")
        r_vc, _ = mp.classify_positioning_regime(14.0, 0.85, 40, 90.0, 20.0, vol_ctrl_flow="FORCED SELLING")
        self.assertEqual(r_vc, "MECHANICAL FLUSH")

        # 3-of-4 crowding gauges fire CROWDED / AIR-POCKET even when ES COT is missing; 2-of-4 stays GRIND
        r_3of4, _ = mp.classify_positioning_regime(12.0, 0.82, 75, 120.0, None)
        self.assertEqual(r_3of4, "CROWDED / AIR-POCKET")
        r_2of4, _ = mp.classify_positioning_regime(16.0, 0.82, 75, 120.0, None)
        self.assertEqual(r_2of4, "STOCK-PICKER GRIND")

        # Zero-percentile fidelity: es_pct = 0.0 qualifies for ASYMMETRIC LONG
        r_zero_es, _ = mp.classify_positioning_regime(15.0, 0.85, 25, 80.0, 0.0)
        self.assertEqual(r_zero_es, "ASYMMETRIC LONG")

        # All-None safety fails closed to DATA UNAVAILABLE
        r_none, _ = mp.classify_positioning_regime(None, None, 0, None, None)
        self.assertEqual(r_none, "DATA UNAVAILABLE")

    def test_cta_shock_spec_directional_cliffs_zero_drift_and_monotonicity(self):
        # Directional cliffs: +0.50% = downside sell cliff; -0.50% = upside reclaim cliff only
        above = mp.compute_cta_metrics({"Price": "100.0", "SMA20": "2.0%", "SMA50": "0.50%", "SMA200": "4.0%"})
        self.assertEqual(above["sell_cliff_flags"], ["50D (+0.50%)"])
        self.assertEqual(above["cliff_flags"], ["50D (+0.50%)"])
        self.assertEqual(above["reclaim_cliff_flags"], [])

        below = mp.compute_cta_metrics({"Price": "100.0", "SMA20": "-2.0%", "SMA50": "-0.50%", "SMA200": "-1.20%"})
        self.assertEqual(below["sell_cliff_flags"], [])
        self.assertEqual(below["cliff_flags"], [])
        self.assertEqual(below["reclaim_cliff_flags"], ["50D (-0.50%)", "200D (-1.20%)"])

        # Saturation and empty/invalid input safety
        sat_hi = mp.compute_cta_metrics({"Price": "100.0", "SMA20": "50%", "SMA50": "50%", "SMA200": "50%"})
        self.assertEqual(sat_hi["cta_score"], 100)
        sat_lo = mp.compute_cta_metrics({"Price": "100.0", "SMA20": "-50%", "SMA50": "-50%", "SMA200": "-50%"})
        self.assertEqual(sat_lo["cta_score"], -100)
        empty = mp.compute_cta_metrics({})
        self.assertEqual(empty["cta_score"], 0)
        self.assertIsNone(empty["rv_1w_est"])
        self.assertIsNone(empty["rv_1m_est"])

        # Zero-drift Flat (0.0%) invariant on fractional scores + IWM flip visibility + non-equity exclusion
        rows = [
            {
                "ticker": "SPY", "label": "S&P 500",
                "pos": {"Price": "600.00", "SMA20": "1.11%", "SMA50": "1.11%", "SMA200": "3.33%"},
                "metrics": mp.compute_cta_metrics({"Price": "600.00", "SMA20": "1.11%", "SMA50": "1.11%", "SMA200": "3.33%"}),
            },
            {
                "ticker": "QQQ", "label": "Nasdaq-100",
                "pos": {"Price": "500.00", "SMA20": "1.11%", "SMA50": "1.11%", "SMA200": "3.33%"},
                "metrics": mp.compute_cta_metrics({"Price": "500.00", "SMA20": "1.11%", "SMA50": "1.11%", "SMA200": "3.33%"}),
            },
            {
                "ticker": "IWM", "label": "Russell 2000",
                "pos": {"Price": "200.00", "SMA20": "1.11%", "SMA50": "0.80%", "SMA200": "3.33%"},
                "metrics": mp.compute_cta_metrics({"Price": "200.00", "SMA20": "1.11%", "SMA50": "0.80%", "SMA200": "3.33%"}),
            },
            {
                "ticker": "TLT", "label": "20Y Treasury",
                "pos": {"Price": "90.00", "SMA20": "-10%", "SMA50": "-10%", "SMA200": "-10%"},
                "metrics": mp.compute_cta_metrics({"Price": "90.00", "SMA20": "-10%", "SMA50": "-10%", "SMA200": "-10%"}),
            },
        ]
        # Non-equity TLT row must not alter equity composite scores
        self.assertEqual(mp.compute_weighted_cta_score(rows), mp.compute_weighted_cta_score(rows[:3]))

        matrix = mp.compute_cta_shock_matrix(rows)
        flat = next(r for r in matrix if "Flat" in r["scenario"])
        self.assertEqual(flat["delta_score"], 0)
        self.assertEqual(flat["weighted_delta"], 0)
        self.assertEqual(flat["flow"], "Minimal Marginal CTA Turnover (Hold)")

        # Monotonicity across +2% >= Flat >= -1.5% >= -3.0%
        w_scores = [r["weighted_score"] for r in matrix]
        self.assertEqual(w_scores, sorted(w_scores, reverse=True))

        # IWM 50D break is surfaced in flips
        down15 = next(r for r in matrix if "-1.5%" in r["scenario"])
        self.assertIn("IWM breaks 50D", down15["flips"])

    def test_vol_control_spec_variance_projection_fallbacks_and_monotonicity(self):
        # Cap at 150% and non-positive / None safety
        self.assertEqual(mp.compute_vol_control_allocation(2.0, 2.0), 150.0)
        self.assertIsNone(mp.compute_vol_control_allocation(0.0, 0.0))
        self.assertIsNone(mp.compute_vol_control_allocation(-5.0, None))
        self.assertIsNone(mp.compute_vol_control_allocation(15.0, 14.0, target_vol=0.0))

        # Variance-weighted 5D delta avoids 1/sigma linear convexity overstatement
        vc = mp.compute_vol_control_details(14.82, 9.3, 13.8, target_vol=10.0)
        self.assertEqual(vc["vol_source"], "blended_rv_vix")
        naive_linear = round((vc["projected_alloc"] - vc["blended_alloc"]) * (5.0 / 21.0), 1)
        self.assertGreater(vc["delta_5d_pp"], 0.0)
        self.assertLess(vc["delta_5d_pp"], naive_linear)
        self.assertAlmostEqual(vc["delta_5d_pp"], round(vc["alloc_5d"] - vc["blended_alloc"], 1))

        # Explicit fallback provenance when rv_1m is missing
        fb = mp.compute_vol_control_details(16.0, None, None)
        self.assertEqual(fb["vol_source"], "vix_fallback")
        self.assertIsNotNone(fb["blended_alloc"])
        self.assertIsNone(fb["fast_alloc"])
        self.assertIsNone(fb["alloc_5d"])
        self.assertIsNone(fb["delta_5d_pp"])
        self.assertIsNone(fb["breakeven_daily_pct"])

        rv_only = mp.compute_vol_control_details(None, 10.0, 12.0)
        self.assertEqual(rv_only["vol_source"], "rv_only")
        unavail = mp.compute_vol_control_details(None, None, None)
        self.assertEqual(unavail["vol_source"], "unavailable")
        self.assertIsNone(unavail["blended_alloc"])

        # Backwardation dominance overrides rv_1w / rv_1m <= 0.85 buying signal
        flow_bw, _ = mp.compute_vol_control_flow(8.0, 14.0, 1.00)
        self.assertEqual(flow_bw, "FORCED SELLING")
        # Non-positive rv_1w degrades cleanly to NEUTRAL
        flow_zero, _ = mp.compute_vol_control_flow(0.0, 14.0, 0.85)
        self.assertEqual(flow_zero, "NEUTRAL")

        # Monotonicity: higher rv_1m -> lower/equal blended_alloc; higher rv_1w -> lower/equal delta_5d_pp
        allocs = [mp.compute_vol_control_allocation(15.0, rv) for rv in (8.0, 12.0, 18.0, 28.0)]
        self.assertEqual(allocs, sorted(allocs, reverse=True))
        deltas = [mp.compute_vol_control_details(15.0, rv1w, 16.0)["delta_5d_pp"] for rv1w in (8.0, 12.0, 16.0, 24.0)]
        self.assertEqual(deltas, sorted(deltas, reverse=True))

    def test_vol_options_spec_date_alignment_pinch_and_cboe_reads(self):
        # Empty percentile must return None, never fabricated 50.0
        self.assertIsNone(mp.compute_percentile(15.0, []))
        self.assertEqual(mp.compute_percentile(15.0, [10.0, 20.0]), 50.0)

        # Date-aligned spreads: VIX has newer T date while DSPX/COR1M lag at T-1
        vix_newer = [("2026-12-23", 15.68), ("2026-12-24", 14.82), ("2026-12-28", 25.00)]
        cor1m_lag = [("2026-12-23", 10.99), ("2026-12-24", 9.70)]
        cor3m_lag = [("2026-12-24", 11.51)]
        dspx_lag = [("2026-12-23", 34.31), ("2026-12-24", 33.99)]
        d_aligned = mp.analyze_dispersion_correlation(vix_newer, cor1m_lag, cor3m_lag, dspx_lag)
        self.assertTrue(d_aligned["stale_mismatch"])
        self.assertEqual(d_aligned["aligned_dates"]["disp_spread"], "2026-12-24")
        # Must use aligned 2026-12-24 pair (33.99 - 14.82 = 19.2), NOT 33.99 - 25.00 = 9.0
        self.assertAlmostEqual(d_aligned["disp_spread"], 19.2, places=1)
        self.assertTrue(d_aligned["pinch"])

        # Disjoint dates -> spread is None; moderate COR1M (13%) without DSPX does NOT fire false pinch
        d_disjoint = mp.analyze_dispersion_correlation(
            [("2026-12-28", 15.0)],
            [("2026-12-24", 13.0)],
            [("2026-12-24", 15.0)],
            [("2026-12-24", 35.0)],
        )
        self.assertIsNone(d_disjoint["disp_spread"])
        self.assertFalse(d_disjoint["pinch"])
        # Extreme single-digit COR1M (<= 10.0%) still fires pinch even if DSPX is missing
        d_extreme_no_dspx = mp.analyze_dispersion_correlation(
            [("2026-12-28", 15.0)],
            [("2026-12-28", 9.5)],
            [],
            [],
        )
        self.assertTrue(d_extreme_no_dspx["pinch"])

        # Zero-OI safety in CBOE options parser
        zero_oi_snap = mp.parse_cboe_daily_options_payload(
            "2026-12-24",
            {
                "ratios": [{"name": "EQUITY PUT/CALL RATIO", "value": "0.60"}],
                "SPX + SPXW + SPXO": [{"name": "OPEN INTEREST", "call": 0, "put": 0, "total": 0}],
            },
        )
        self.assertIsNone(zero_oi_snap["spx_book"]["oi_pc"])
        self.assertIsNone(zero_oi_snap["spx_book"]["oi_cp"])

        # All 4 summarize_cboe_options read states + empty safety + chronological sorting
        self.assertEqual(mp.summarize_cboe_options([]), {})
        s_froth = mp.summarize_cboe_options([{"date": "2026-12-24", "equity_pc": 0.45, "spx_pc": 0.95}])
        self.assertIn("call froth", s_froth["read"])
        s_cap = mp.summarize_cboe_options([{"date": "2026-12-24", "equity_pc": 0.85, "spx_pc": 0.70}])
        self.assertIn("capitulation", s_cap["read"])
        s_inst = mp.summarize_cboe_options([{"date": "2026-12-24", "equity_pc": 0.60, "spx_pc": 1.40}])
        self.assertIn("Heavy institutional index hedging (hedged book, not panic)", s_inst["read"])
        s_bal = mp.summarize_cboe_options([
            {"date": "2026-12-24", "equity_pc": 0.60, "spx_pc": 0.90},
            {"date": "2026-12-23", "equity_pc": 0.85, "spx_pc": 1.20},
        ])
        self.assertEqual(s_bal["date"], "2026-12-24")
        self.assertIn("Balanced", s_bal["read"])

        # Regression: former 0.78/1.10 dead-zone contradiction cases now stay Balanced
        self.assertIn(
            "Balanced",
            mp.summarize_cboe_options([{"date": "2026-12-24", "equity_pc": 0.45, "spx_pc": 0.85}])["read"],
        )
        self.assertIn(
            "Balanced",
            mp.summarize_cboe_options([{"date": "2026-12-24", "equity_pc": 0.60, "spx_pc": 1.20}])["read"],
        )

        # Parity between summarize_cboe_options read states and Scorecard Signal 4
        for eq_v in (0.45, 0.48, 0.52, 0.60, 0.80, 0.85):
            for spx_v in (0.70, 0.85, 0.90, 1.20, 1.35, 1.45):
                read_txt = mp.summarize_cboe_options(
                    [{"date": "2026-12-24", "equity_pc": eq_v, "spx_pc": spx_v}]
                )["read"]
                sc_res = mp.build_pm_positioning_scorecard({"equity_pc": eq_v, "spx_pc": spx_v})
                sig4 = dict((r[0], r[2]) for r in sc_res["rows"])["Options Sentiment Split"]
                self.assertEqual("call froth" in read_txt, sig4 == -1, (eq_v, spx_v, read_txt, sig4))
                self.assertEqual("capitulation" in read_txt, sig4 == 2, (eq_v, spx_v, read_txt, sig4))
                is_heavy_hedged = (
                    spx_v >= mp.THRESHOLDS.spx_pc_hedged_abs
                    and not (eq_v <= mp.THRESHOLDS.eq_pc_froth_max and spx_v >= mp.THRESHOLDS.spx_pc_froth_min)
                    and eq_v < mp.THRESHOLDS.eq_pc_capitulation_min
                )
                self.assertEqual("Heavy institutional" in read_txt, is_heavy_hedged, (eq_v, spx_v, read_txt))
                if is_heavy_hedged:
                    self.assertEqual(sig4, 0, (eq_v, spx_v, sig4))

    def test_cot_calendar_and_cross_csv_staleness_spec(self):
        # 1. Pure COT parser: out-of-order rows, duplicate date dedup, WoW/4W math, and caveat rules
        def _cot_row(code: str, date_s: str, lev_l: int, lev_s: int, am_l: int, am_s: int, oi: int):
            return {
                "cftc_contract_market_code": code,
                "report_date_as_yyyy_mm_dd": f"{date_s}T00:00:00.000",
                "lev_money_positions_long": str(lev_l),
                "lev_money_positions_short": str(lev_s),
                "asset_mgr_positions_long": str(am_l),
                "asset_mgr_positions_short": str(am_s),
                "dealer_positions_long_all": "1000",
                "dealer_positions_short_all": "2000",
                "open_interest_all": str(oi),
            }

        # ES rows intentionally out-of-order + duplicate latest date on Dec 15 (within +/-7d of Dec 18 Quad Witching)
        raw_rows = [
            _cot_row("13874A", "2026-11-17", 100000, 120000, 500000, 100000, 1000000),
            _cot_row("13874A", "2026-12-08", 100000, 140000, 500000, 100000, 1000000),
            _cot_row("13874A", "2026-12-01", 100000, 130000, 500000, 100000, 1000000),
            _cot_row("13874A", "2026-11-24", 100000, 125000, 500000, 100000, 1000000),
            _cot_row("13874A", "2026-12-15", 100000, 150000, 500000, 100000, 1000000),
            _cot_row("13874A", "2026-12-15", 999999, 150000, 500000, 100000, 1000000),  # duplicate date ignored
            # ZN basis trade: lev_net = -300k, oi = 1M -> -30% OI >= 20%
            _cot_row("043602", "2026-12-01", 100000, 400000, 600000, 100000, 1000000),
            # VIX crowded short (lowest of 5 weeks -> 20th pct <= 20)
            _cot_row("1170E1", "2026-12-15", 10000, 90000, 50000, 10000, 200000),
            _cot_row("1170E1", "2026-12-08", 20000, 70000, 50000, 10000, 200000),
            _cot_row("1170E1", "2026-12-01", 30000, 60000, 50000, 10000, 200000),
            _cot_row("1170E1", "2026-11-24", 40000, 50000, 50000, 10000, 200000),
            _cot_row("1170E1", "2026-11-17", 50000, 40000, 50000, 10000, 200000),
            # JPY carry funding short (both lev_net < 0 and am_net < 0) + zero OI safety on NQ
            _cot_row("097741", "2026-12-08", 10000, 50000, 10000, 40000, 200000),
            _cot_row("209742", "2026-11-10", 50000, 20000, 30000, 20000, 0),
        ]
        parsed = {r["symbol"]: r for r in mp.parse_cftc_cot_rows(raw_rows)}
        self.assertEqual(parsed["ES"]["date"], "2026-12-15")
        self.assertEqual(parsed["ES"]["lev_net"], -50000)
        self.assertEqual(parsed["ES"]["lev_wow"], -10000)
        self.assertEqual(parsed["ES"]["lev_4w"], -30000)
        self.assertIn("Index hedge/arb", parsed["ES"]["caveat"])
        self.assertIn("Roll-week WoW noise", parsed["ES"]["caveat"])

        self.assertIn("Basis trade", parsed["ZN"]["caveat"])
        self.assertIn("Short-vol squeeze fuel", parsed["VIX"]["caveat"])
        self.assertIn("Yen carry funding short", parsed["JPY"]["caveat"])
        self.assertEqual(parsed["NQ"]["lev_pct_oi"], 0.0)
        self.assertEqual(parsed["NQ"]["caveat"], "Directional fast-money read")

        # 2. US-market date vs HKT off-by-one + calendar boundaries
        # 2026-12-28 22:35 UTC is 2026-12-29 06:35 HKT, but still 2026-12-28 17:35 EST in New York
        self.assertEqual(
            mp.us_market_date(dt.datetime(2026, 12, 28, 22, 35, tzinfo=dt.timezone.utc)),
            dt.date(2026, 12, 28),
        )
        self.assertFalse(mp.is_quarterly_roll_date("not-a-date"))
        clean_cal = mp.compute_mechanical_calendar(dt.date(2026, 5, 6), spy_rel_vol=1.0)
        self.assertEqual([t for t, _ in clean_cal], ["Clean Flow Window"])
        opex_cal = mp.compute_mechanical_calendar(dt.date(2026, 5, 13), spy_rel_vol=0.55)
        opex_titles = [t for t, _ in opex_cal]
        self.assertIn("Monthly OpEx", opex_titles)
        self.assertIn("Thin Liquidity Tape", opex_titles)

        # 3. Cross-monitor CSV staleness rejection
        with tempfile.TemporaryDirectory() as tmp:
            fw_path = Path(tmp) / "fedwatch.csv"
            ac_path = Path(tmp) / "ai_credit.csv"
            fw_path.write_text("date,us10y,real_10y,regime\n2026-12-24,4.80,2.60,HIGHER FOR LONGER\n", encoding="utf-8")
            ac_path.write_text("date,orcl_5y_bp,crwv_5y_bp,ford_5y_bp\n2026-12-10,360.0,1150.0,175.0\n", encoding="utf-8")

            ctx = mp.read_cross_monitor_context(fw_path, ac_path, ref_date=dt.date(2026, 12, 28), max_age_days=7)
            # FedWatch is 4d old (<= 7d) -> accepted
            self.assertFalse(ctx["rates_stale"])
            self.assertAlmostEqual(ctx["real_10y"], 2.60)
            # AI Credit is 18d old (> 7d) -> marked stale and numeric CDS fields omitted
            self.assertTrue(ctx["credit_stale"])
            self.assertEqual(ctx["credit_age_days"], 18)
            self.assertNotIn("orcl_cds", ctx)
            self.assertNotIn("crwv_cds", ctx)

    def test_v4_vol_term_structure_alignment_live_guard_and_hedge_recommender(self):
        # _fmt_pct_rank avoids misleading "0th" for small positive percentiles
        self.assertEqual(mp._fmt_pct_rank(None), "—")
        self.assertEqual(mp._fmt_pct_rank(0.0), "0th")
        self.assertEqual(mp._fmt_pct_rank(0.4), "<1st")
        self.assertEqual(mp._fmt_pct_rank(1.0), "1st")
        self.assertEqual(mp._fmt_pct_rank(15.4), "15th")

        # Strict date-aligned term structure ratios + asymmetric live-VIX staleness guard
        vix = [("2026-12-23", 15.0), ("2026-12-24", 14.82)]
        vix3m = [("2026-12-23", 19.0), ("2026-12-24", 18.71)]
        vix9d = [("2026-12-23", 13.5)]  # lagged by 1 day vs VIX
        vix1d = [("2026-12-24", 11.19)]
        vix6m = [("2026-12-24", 20.50)]
        vix1y = [("2026-12-24", 22.61)]

        # Live VIX spiking on newer session -> effective_vix_ratio lifts & flags vix_live_spike
        vts_spike = mp.analyze_vol_term_structure(
            vix, vix3m,
            vix1d_series=vix1d, vix9d_series=vix9d, vix6m_series=vix6m, vix1y_series=vix1y,
            tauric_vts={"vix_live": 17.28, "vix_live_date": "2026-12-28"},
        )
        self.assertAlmostEqual(vts_spike["vix_ratio"], 14.82 / 18.71, places=3)
        self.assertAlmostEqual(vts_spike["vix9d_ratio"], 13.5 / 15.0, places=3)  # aligned on 12-23
        self.assertEqual(vts_spike["aligned_dates"]["vix9d_ratio"], "2026-12-23")
        self.assertTrue(vts_spike["stale_mismatch"])
        self.assertIn("VIX9D:2026-12-23", vts_spike["lagged_series"])
        self.assertTrue(vts_spike["vix_live_is_newer"])
        self.assertTrue(vts_spike["vix_live_spike"])
        self.assertAlmostEqual(vts_spike["effective_vix_ratio"], 17.28 / 18.71, places=3)
        self.assertGreater(vts_spike["effective_vix_ratio"], vts_spike["vix_ratio"])
        self.assertAlmostEqual(vts_spike["vix1y"], 22.61, places=2)

        # Asymmetric guard: newer live VIX *dip* must NEVER inflate bullishness below EOD ratio
        vts_dip = mp.analyze_vol_term_structure(
            vix, vix3m, tauric_vts={"vix_live": 13.00, "vix_live_date": "2026-12-28"},
        )
        self.assertTrue(vts_dip["vix_live_is_newer"])
        self.assertFalse(vts_dip["vix_live_spike"])
        self.assertEqual(vts_dip["effective_vix_ratio"], vts_dip["vix_ratio"])

        # Same-session live VIX is not treated as newer divergence
        vts_same = mp.analyze_vol_term_structure(
            vix, vix3m, tauric_vts={"vix_live": 17.28, "vix_live_date": "2026-12-24"},
        )
        self.assertFalse(vts_same["vix_live_is_newer"])
        self.assertEqual(vts_same["effective_vix_ratio"], vts_same["vix_ratio"])

        # Extended CBOE dispersion & cross-asset vol series (COR6M, COR1Y, VIXEQ, VXTLT, GVZ, OVX)
        disp = mp.analyze_dispersion_correlation(
            vix,
            [("2026-12-24", 9.7)],
            [("2026-12-24", 11.5)],
            [("2026-12-24", 34.0)],
            cor6m_series=[("2026-12-24", 14.2)],
            cor1y_series=[("2026-12-24", 17.0)],
            vixeq_series=[("2026-12-24", 42.0)],
            vxtlt_series=[("2026-12-24", 16.2)],
            gvz_series=[("2026-12-24", 19.5)],
            ovx_series=[("2026-12-24", 35.0)],
        )
        self.assertAlmostEqual(disp["cor_1y_1m_slope"], 7.3, places=1)
        self.assertAlmostEqual(disp["vix_vixeq_ratio"], 14.82 / 42.0, places=3)
        self.assertAlmostEqual(disp["vxtlt"], 16.2, places=1)
        self.assertIn("1Y−1M corr slope +7.3 pts", disp["read"])

        # All 6 priority branches of recommend_hedge_structure
        h1 = mp.recommend_hedge_structure(vix=26.0, vix_ratio=1.05, vvix=120.0, skew=125.0, vrp=-4.0)
        self.assertIn("Monetize / roll", h1)
        h2_hi_skew = mp.recommend_hedge_structure(vix=15.0, vix_ratio=0.82, vvix=80.0, skew=152.0, vrp=-5.5)
        self.assertIn("Negative VRP", h2_hi_skew)
        self.assertIn("put spreads", h2_hi_skew)
        h2_lo_skew = mp.recommend_hedge_structure(vix=15.0, vix_ratio=0.82, vvix=80.0, skew=130.0, vrp=-3.0)
        self.assertIn("outright ATM/25Δ", h2_lo_skew)
        h3 = mp.recommend_hedge_structure(vix=15.0, vix_ratio=0.82, vvix=82.0, skew=152.0, vrp=1.0)
        self.assertIn("25Δ/10Δ put spreads", h3)
        self.assertIn("VIX` call spreads", h3)
        h4 = mp.recommend_hedge_structure(vix=14.0, vix_ratio=0.85, vvix=85.0, skew=130.0, vrp=2.0)
        self.assertIn("outright OTM", h4)
        h5 = mp.recommend_hedge_structure(vix=18.0, vix_ratio=0.90, vvix=95.0, skew=138.0, cor1m=11.0, vrp=2.0)
        self.assertIn("correlation-snapback convexity", h5)
        h6 = mp.recommend_hedge_structure(vix=18.0, vix_ratio=0.90, vvix=95.0, skew=138.0, cor1m=20.0, vrp=2.0)
        self.assertIn("Standard 1–2M", h6)

    def test_v4_ohlcv_c2c_rolloff_trapped_shocks_and_risk_parity(self):
        def _make_bars(daily_pcts: list[float], *, gap_frac: float = 0.0, start_px: float = 500.0) -> list[dict]:
            bars = []
            px = start_px
            base = dt.date(2026, 9, 1)
            bars.append({"date": base.isoformat(), "open": px, "high": px * 1.003, "low": px * 0.997, "close": px, "volume": 10_000_000})
            for i, pct in enumerate(daily_pcts, 1):
                nxt = px * (1.0 + pct / 100.0)
                op = px * (1.0 + (pct * gap_frac) / 100.0)
                hi = max(op, nxt) * 1.001
                lo = min(op, nxt) * 0.999
                bars.append({
                    "date": (base + dt.timedelta(days=i)).isoformat(),
                    "open": round(op, 4), "high": round(hi, 4), "low": round(lo, 4), "close": round(nxt, 4),
                    "volume": 10_000_000,
                })
                px = nxt
            return bars

        # Scenario A (Trapped-shock anti-hallucination): calm T+1..T+5 roll-offs (+/-0.4%),
        # large +/-3.0% shocks trapped at T+10..T+13, calm recent 5 days (+/-0.4%)
        rets_trapped = ([0.3, -0.3] * 25) + [0.4, -0.4, 0.4, -0.4, 0.4] + [0.2] * 4 + [-3.0, 3.0, -3.0, 3.0] + [0.2] * 3 + [0.4, -0.4, 0.4, -0.4, 0.4]
        oh_trapped = mp.compute_ohlcv_analytics(_make_bars(rets_trapped, gap_frac=0.80))
        self.assertEqual(len(oh_trapped["rolloff_5d"]), 5)
        self.assertLess(oh_trapped["rv_5d"] / oh_trapped["rv_21d"], 0.50)  # naive 1W/1M ratio would scream BUYING
        self.assertGreater(oh_trapped["gap_vol_ratio"], 0.65)
        self.assertTrue(any(s["t_plus"] > 5 for s in oh_trapped["locked_shocks"]))
        self.assertGreaterEqual(oh_trapped["tsmom_score"], -100)
        self.assertLessEqual(oh_trapped["tsmom_score"], 100)

        vc_trapped = mp.compute_vol_control_details(15.0, 9.0, 14.0, target_vol=10.0, ohlcv_rolloff=oh_trapped)
        self.assertEqual(vc_trapped["vol_source"], "c2c_blended_rv_vix")
        self.assertAlmostEqual(vc_trapped["delta_5d_pp"], 0.0, places=1)
        next_unlock = next(s["t_plus"] for s in oh_trapped["locked_shocks"] if s["t_plus"] > 5)
        flow_trapped, note_trapped = mp.compute_vol_control_flow(
            oh_trapped["rv_5d"], oh_trapped["rv_21d"], 0.85,
            delta_5d_pp=vc_trapped["delta_5d_pp"],
            rolloff_5d_rms=oh_trapped["rolloff_5d_rms"],
            next_shock_t_plus=next_unlock,
        )
        self.assertEqual(flow_trapped, "NEUTRAL")
        self.assertIn(f"unlocks at T+{next_unlock}", note_trapped)

        # Scenario B (True mechanical buying): large +/-3.0% shocks dropping out in T+1..T+5
        rets_unlocking = ([0.3, -0.3] * 25) + [-3.0, 3.0, -3.0, 3.0, -3.0] + [0.3, -0.3] * 8
        oh_unlock = mp.compute_ohlcv_analytics(_make_bars(rets_unlocking))
        vc_unlock = mp.compute_vol_control_details(15.0, 9.0, 14.0, target_vol=10.0, ohlcv_rolloff=oh_unlock)
        self.assertGreaterEqual(vc_unlock["delta_5d_pp"], 5.0)
        flow_unlock, _ = mp.compute_vol_control_flow(
            oh_unlock["rv_5d"], oh_unlock["rv_21d"], 0.85,
            delta_5d_pp=vc_unlock["delta_5d_pp"],
            rolloff_5d_rms=oh_unlock["rolloff_5d_rms"],
        )
        self.assertEqual(flow_unlock, "MECHANICAL BUYING")

        # etf_pos_from_ohlcv produces Finviz-compatible fallback fields
        fb_pos = mp.etf_pos_from_ohlcv(_make_bars([0.2] * 60))
        for k in ("Price", "SMA20", "SMA50", "Perf Week", "Perf Month", "Rel Volume", "Volatility"):
            self.assertIn(k, fb_pos)

        # Risk-Parity physics: positive SPY-TLT corr raises portfolio vol, cuts leverage, triggers stress w/ bond vol
        spy_seq = [1.0 if i % 2 == 0 else -0.8 for i in range(70)]
        tlt_pos = [0.6 if i % 2 == 0 else -0.5 for i in range(70)]   # positively correlated with SPY
        tlt_neg = [(-0.6 if i % 2 == 0 else 0.5) + (0.2 if i % 5 == 0 else 0.0) for i in range(70)]  # hedging bonds
        oh_spy = mp.compute_ohlcv_analytics(_make_bars(spy_seq))
        oh_tlt_pos = mp.compute_ohlcv_analytics(_make_bars(tlt_pos, start_px=100.0))
        oh_tlt_neg = mp.compute_ohlcv_analytics(_make_bars(tlt_neg, start_px=100.0))

        rp_pos = mp.compute_risk_parity_metrics(oh_spy, oh_tlt_pos, vxtlt=16.0)
        rp_neg = mp.compute_risk_parity_metrics(oh_spy, oh_tlt_neg, vxtlt=12.0)
        self.assertGreater(rp_pos["corr_63d"], 0.90)
        self.assertLess(rp_neg["corr_63d"], -0.70)
        self.assertTrue(rp_pos["corr_hostile"])
        self.assertTrue(rp_pos["stress"])
        self.assertFalse(rp_neg["stress"])
        self.assertGreater(rp_pos["rp_port_vol"], rp_neg["rp_port_vol"])
        self.assertLess(rp_pos["rp_implied_lev"], rp_neg["rp_implied_lev"])

    def test_v4_cta_major_break_non_masking_and_combined_vol_control_shock(self):
        # Priority-1 regression: SPY deeply saturated (+12%), IWM deeply saturated (-12%),
        # QQQ at +0.40% above 50D only. On -1.5% shock, |w_delta| <= 4 yet QQQ breaks 50D -> MUST NOT be masked as Hold.
        rows = [
            {
                "ticker": "SPY", "label": "S&P 500",
                "pos": {"Price": "700.0", "SMA20": "12.0%", "SMA50": "12.0%", "SMA200": "12.0%", "Volatility": "1.0% 1.5%"},
                "metrics": mp.compute_cta_metrics({"Price": "700.0", "SMA20": "12.0%", "SMA50": "12.0%", "SMA200": "12.0%", "Volatility": "1.0% 1.5%"}),
            },
            {
                "ticker": "QQQ", "label": "Nasdaq-100",
                "pos": {"Price": "600.0", "SMA20": "12.0%", "SMA50": "0.40%", "SMA200": "12.0%"},
                "metrics": mp.compute_cta_metrics({"Price": "600.0", "SMA20": "12.0%", "SMA50": "0.40%", "SMA200": "12.0%"}),
            },
            {
                "ticker": "IWM", "label": "Russell 2000",
                "pos": {"Price": "250.0", "SMA20": "-12.0%", "SMA50": "-12.0%", "SMA200": "-12.0%"},
                "metrics": mp.compute_cta_metrics({"Price": "250.0", "SMA20": "-12.0%", "SMA50": "-12.0%", "SMA200": "-12.0%"}),
            },
        ]
        matrix = mp.compute_cta_shock_matrix(rows, spy_rv_1m=16.0, vix=15.0)
        self.assertEqual(len(matrix), 5)
        down15 = next(r for r in matrix if "-1.5%" in r["scenario"])
        self.assertLessEqual(abs(down15["weighted_delta"]), 4)
        self.assertIn("QQQ breaks 50D", down15["flips"])
        self.assertEqual(down15["flow"], "Moderate CTA Supply (50D/200D break)")

        # Combined Vol-Control vc_delta_pp: populated everywhere, positive on +2%/Flat calm tape,
        # and strictly monotonically worsening across downside shocks (Flat >= -1.5% >= -3.0% >= -5.0%)
        vc_deltas = [r["vc_delta_pp"] for r in matrix]
        self.assertTrue(all(v is not None for v in vc_deltas))
        self.assertGreater(vc_deltas[0], 0.0)
        downside_vc = vc_deltas[1:]  # Flat, -1.5%, -3.0%, -5.0%
        self.assertEqual(downside_vc, sorted(downside_vc, reverse=True))
        # -5.0% Tail Shock has negative sigma_mult and sharpest Vol-Control cut
        tail5 = next(r for r in matrix if "-5.0%" in r["scenario"])
        self.assertLess(tail5["sigma_mult"], -1.5)
        self.assertLess(tail5["vc_delta_pp"], -15.0)

    def test_v4_scorecard_and_regime_audit_fixes(self):
        def _sig_scores(ctx: dict) -> tuple[dict[str, int], dict]:
            res = mp.build_pm_positioning_scorecard(ctx)
            return {r[0]: r[2] for r in res["rows"]}, res

        # Signal 1: asymmetric live-VIX guard downgrades stale EOD contango and fires circuit breaker at >= 1.00
        s1_eod, _ = _sig_scores({"vix_ratio": 0.792, "vix9d_ratio": 0.80})
        self.assertEqual(s1_eod["Vol Term Structure"], 2)
        s1_live, _ = _sig_scores({
            "vix_ratio": 0.792, "effective_vix_ratio": 0.916, "vix9d_ratio": 0.80,
            "vix_live": 17.14, "vix_live_is_newer": True,
        })
        self.assertEqual(s1_live["Vol Term Structure"], 0)
        s1_cb_map, s1_cb_res = _sig_scores({
            "vix_ratio": 0.80, "effective_vix_ratio": 1.03,
            "vix_live": 19.30, "vix_live_is_newer": True,
        })
        self.assertEqual(s1_cb_map["Vol Term Structure"], -2)
        self.assertTrue(s1_cb_res["forced_unwind"])
        self.assertTrue(any("Live VIX/VIX3M" in r for r in s1_cb_res["forced_unwind_reasons"]))

        # Signal 2: U-shaped COR1M stress (>=32 -> -1, >=45 -> -2)
        self.assertEqual(_sig_scores({"cor1m": 22.0})[0]["Dispersion / Correlation Pinch"], 1)
        self.assertEqual(_sig_scores({"cor1m": 35.0})[0]["Dispersion / Correlation Pinch"], -1)
        self.assertEqual(_sig_scores({"cor1m": 48.0})[0]["Dispersion / Correlation Pinch"], -2)

        # Signal 3: VVIX >= 125 direct -2 even when SKEW compresses; SKEW decoupled from score
        self.assertEqual(_sig_scores({"vvix": 130.0, "skew": 122.0})[0]["Dealer Vol-of-Vol (SKEW = Cost)"], -2)
        self.assertEqual(_sig_scores({"vvix": 88.0, "skew": 155.0})[0]["Dealer Vol-of-Vol (SKEW = Cost)"], 1)

        # Signal 4: SPX P/C >= 1.35 treated as hedged/neutral (0), not panic (-1)
        self.assertEqual(_sig_scores({"equity_pc": 0.60, "spx_pc": 1.40})[0]["Options Sentiment Split"], 0)

        # Signal 5: Monotonicity across sell cliff -> fresh breach -> deep downtrend (no upward jump on DMA break!)
        sc_cliff = _sig_scores({"weighted_cta": 6, "has_cliff": True, "has_fresh_breach": False, "shock_down15_delta": -25})[0]["CTA Trend & Convexity"]
        sc_breach_hi = _sig_scores({"weighted_cta": -5, "has_cliff": False, "has_fresh_breach": True, "shock_down15_delta": -25})[0]["CTA Trend & Convexity"]
        sc_breach_lo = _sig_scores({"weighted_cta": -5, "has_cliff": False, "has_fresh_breach": True, "shock_down15_delta": -10})[0]["CTA Trend & Convexity"]
        sc_mid_short = _sig_scores({"weighted_cta": -20, "has_cliff": False, "has_fresh_breach": False})[0]["CTA Trend & Convexity"]
        sc_deep_short = _sig_scores({"weighted_cta": -42, "has_cliff": False, "has_fresh_breach": False})[0]["CTA Trend & Convexity"]
        self.assertEqual((sc_cliff, sc_breach_hi, sc_breach_lo, sc_mid_short, sc_deep_short), (-2, -2, -1, -1, -2))

        # Signal 6: Allocation saturation cap (>= 125% caps MECHANICAL BUYING at +1)
        self.assertEqual(_sig_scores({"vol_ctrl_flow": "MECHANICAL BUYING", "vol_ctrl_delta_5d": 5.0, "vol_ctrl_alloc": 80.0})[0]["Vol-Control Marginal Flow"], 2)
        self.assertEqual(_sig_scores({"vol_ctrl_flow": "MECHANICAL BUYING", "vol_ctrl_delta_5d": 5.0, "vol_ctrl_alloc": 130.0})[0]["Vol-Control Marginal Flow"], 1)

        # Signal 7: v4.2 1M-confirmed high-beta pod liquidation (1W wobble w/ positive 1M stays +2 + execution flag)
        s7_wobble, s7_wobble_res = _sig_scores(
            {"smh_sma200": 5.0, "mtum_sma200": 4.0, "rsp_spy_1m": 0.5, "sphb_splv_1w": -4.0, "sphb_splv_1m": 6.0}
        )
        self.assertEqual(s7_wobble["Factor, Breadth & Pod Tape"], 2)
        self.assertTrue(any("high-beta wobble" in f for f in s7_wobble_res["execution_flags"]))
        self.assertEqual(
            _sig_scores(
                {"smh_sma200": 5.0, "mtum_sma200": 4.0, "rsp_spy_1m": 0.5, "sphb_splv_1w": -4.0, "sphb_splv_1m": -6.0}
            )[0]["Factor, Breadth & Pod Tape"],
            -1,
        )

        # Signal 8: COT staleness omission, RTY vs IWM 200D interaction, and JPY carry squeeze
        s8_stale, s8_stale_res = _sig_scores({"cot_stale": True, "es_cot_pct": 10.0, "vix_cot_pct": 10.0})
        self.assertEqual(s8_stale["CFTC Fast-Money & Carry COT"], 0)
        self.assertIn("CFTC Fast-Money & Carry COT", s8_stale_res["missing_signals"])
        self.assertEqual(_sig_scores({"es_cot_pct": 50.0, "rty_cot_pct": 87.0, "iwm_sma200": 3.0})[0]["CFTC Fast-Money & Carry COT"], 0)
        self.assertEqual(_sig_scores({"es_cot_pct": 50.0, "rty_cot_pct": 87.0, "iwm_sma200": -2.0})[0]["CFTC Fast-Money & Carry COT"], -1)
        self.assertEqual(_sig_scores({"es_cot_pct": 50.0, "rty_cot_pct": 91.0, "iwm_sma200": 3.0})[0]["CFTC Fast-Money & Carry COT"], -1)
        self.assertEqual(_sig_scores({"es_cot_pct": 50.0, "jpy_cot_pct": 10.0, "fxy_1w": 2.0})[0]["CFTC Fast-Money & Carry COT"], -1)

        # Signal 9: Free VXTLT fallback (>= 15.5) and Risk-Parity stress flag
        self.assertEqual(_sig_scores({"vxtlt": 16.0})[0]["Liquidity, Real-Rate & Credit Veto"], -1)
        self.assertEqual(_sig_scores({"move_spot": 80.0, "vxtlt": 16.5})[0]["Liquidity, Real-Rate & Credit Veto"], 0)  # MOVE takes precedence when present
        self.assertEqual(_sig_scores({"move_spot": 80.0, "rp_stress": True})[0]["Liquidity, Real-Rate & Credit Veto"], -1)

        # Regime classifier fixes: live VIX flush, fresh-breach fragile + dynamic drivers, pinch+skew fragile
        r_live, _ = mp.classify_positioning_regime(14.8, 0.79, 20, 70.0, 40.0, vix_live=19.2, vix_live_ratio=1.02)
        self.assertEqual(r_live, "MECHANICAL FLUSH")
        r_breach, stance_breach = mp.classify_positioning_regime(
            14.8, 0.85, 5, 70.0, 40.0, skew=152.0, has_fresh_breach=True, factor_stress=False, correlation_pinch=False
        )
        self.assertEqual(r_breach, "FRAGILE / TRIGGER CLIFF")
        self.assertIn("fresh 50D/200D breach", stance_breach)
        self.assertNotIn("SMH", stance_breach)  # dynamic driver fidelity: inactive drivers omitted
        r_ps, _ = mp.classify_positioning_regime(14.8, 0.85, 25, 70.0, 40.0, skew=150.0, correlation_pinch=True)
        self.assertEqual(r_ps, "FRAGILE / TRIGGER CLIFF")
        r_no_asym, _ = mp.classify_positioning_regime(14.8, 0.85, 25, 70.0, 20.0, has_fresh_breach=True)
        self.assertNotEqual(r_no_asym, "ASYMMETRIC LONG")

        # build_markdown parity: orcl_cds >= 250 fires Executive Snapshot veto, fresh breach alert surfaces, live divergence banner renders
        spy_breach = {"Price": "680.00", "SMA20": "0.50%", "SMA50": "-0.28%", "SMA200": "-0.22%", "Volatility": "1.0% 1.5%"}
        md, _ = mp.build_markdown(
            [("2026-12-24", 14.82)], [("2026-12-24", 18.71)],
            [{"ticker": "SPY", "label": "S&P 500", "pos": spy_breach, "metrics": mp.compute_cta_metrics(spy_breach)}],
            [],
            dt.datetime(2026, 12, 28, 12, 0, tzinfo=dt.timezone.utc),
            cross_context={"real_10y": 1.80, "orcl_cds": 265.0, "crwv_cds": 500.0},
            tauric_vts={"vix_live": 17.28, "vix_live_date": "2026-12-28", "vix_1y": 22.61},
        )
        self.assertIn("Macro real-rate & AI-credit veto active", md)
        self.assertIn("FRESH BREACH / RECLAIM", md)
        self.assertIn("Live Vol Divergence Alert", md)
        # Live Vol Divergence Alert above table must NOT hijack web/server.js `VIX **14.82**` extraction
        m_vix = re.search(r"VIX\s+\*\*([\d.]+)\*\*", md)
        self.assertIsNotNone(m_vix)
        self.assertEqual(m_vix.group(1), "14.82")

    def test_v4_tauric_options_walls_vixpiration_cot_staleness_and_provenance(self):
        # 1. Tauric options parser: Call/Put Walls, Max Pain, Nearest Share, Unsigned OI-GEX math
        tot_p = {"data": [{"volume": {"call": 600_000, "put": 400_000}, "open_interest": {"call": 4_000_000, "put": 5_000_000}}]}
        exp_p = {
            "session_date": "2026-12-24",
            "underlying": {"close": 700.0},
            "data": [
                {"expiry": "2026-12-29", "volume": {"call": 300_000, "put": 200_000}, "max_pain": 698.0},
                {"expiry": "2027-01-15", "volume": {"call": 100_000, "put": 100_000}, "max_pain": 690.0},
            ],
        }
        stk_p = {
            "session_date": "2026-12-24",
            "data": [
                {"strike": 710.0, "open_interest": {"call": 80_000, "put": 5_000}},
                {"strike": 850.0, "open_interest": {"call": 200_000, "put": 1_000}},  # outside 1.15*spot tactical band
                {"strike": 680.0, "open_interest": {"call": 3_000, "put": 95_000}},
                {"strike": 500.0, "open_interest": {"call": 1_000, "put": 300_000}},  # outside 0.85*spot tactical band
            ],
        }
        near_p = {
            "data": [
                {"contract": {"right": "call", "multiplier": 100}, "gamma": 0.02, "open_interest": 10_000},
                {"contract": {"right": "put", "multiplier": 100}, "gamma": 0.01, "open_interest": 5_000},
            ]
        }
        op = mp.parse_tauric_options_positioning("SPY", tot_p, exp_p, stk_p, near_p)
        self.assertEqual(op["call_wall"], 710.0)
        self.assertEqual(op["put_wall"], 680.0)
        self.assertEqual(op["max_pain"], 698.0)
        self.assertAlmostEqual(op["nearest_vol_share_pct"], 50.0, places=1)
        # Expected GEX: (+0.02*10000 - 0.01*5000) * 100 * 700^2 * 0.01 / 1e6 = 150 * 490_000 / 1e6 = +73.5
        self.assertAlmostEqual(op["near_gex_m"], 73.5, places=1)

        # Unset TAURIC_API_KEY degrades cleanly with retryable=False
        st: dict = {}
        self.assertEqual(mp.fetch_tauric_etf_history("", feed_states=st), ({}, {}))
        self.assertEqual(mp.fetch_tauric_options_positioning("", feed_states=st), {})
        self.assertFalse(st["tauric_ohlcv"]["retryable"])
        self.assertFalse(st["tauric_options"]["retryable"])

        # 2. VIXpiration calendar rule (30 days before *following* month's 3rd Friday)
        self.assertEqual(mp._vix_expiration(2026, 5), dt.date(2026, 5, 20))   # June 19 - 30d
        self.assertEqual(mp._vix_expiration(2026, 12), dt.date(2026, 12, 16))  # Jan 15, 2027 - 30d
        vixp_cal = mp.compute_mechanical_calendar(dt.date(2026, 5, 18), spy_rel_vol=1.0)
        self.assertIn("VIXpiration Window", [t for t, _ in vixp_cal])

        # 3. CFTC COT staleness guard (>14d), lev_zscore, and lev_4w_pct_oi
        cot_raw = [
            {
                "cftc_contract_market_code": "13874A",
                "report_date_as_yyyy_mm_dd": f"2026-11-{d:02d}T00:00:00.000",
                "lev_money_positions_long": str(100000 + i * 5000),
                "lev_money_positions_short": "150000",
                "asset_mgr_positions_long": "500000",
                "asset_mgr_positions_short": "100000",
                "dealer_positions_long_all": "1000",
                "dealer_positions_short_all": "2000",
                "open_interest_all": "1000000",
            }
            for i, d in enumerate((3, 10, 17, 24, 30))
        ]
        parsed_stale = mp.parse_cftc_cot_rows(cot_raw, ref_date=dt.date(2026, 12, 20), max_age_days=14)
        self.assertTrue(parsed_stale[0]["stale"])
        self.assertEqual(parsed_stale[0]["age_days"], 20)
        self.assertIn("STALE", parsed_stale[0]["caveat"])
        self.assertIsNotNone(parsed_stale[0]["lev_zscore"])
        self.assertAlmostEqual(parsed_stale[0]["lev_4w_pct_oi"], 2.0, places=1)

        # 4. Feed provenance DEGRADED checks (partial/lagged CBOE, partial/stale COT, stale cross-CSVs)
        fstates = mp._build_positioning_feed_states(
            [("2026-12-24", 14.82)], {}, [], [], parsed_stale, None, None, None,
            cboe_loaded=18, cboe_expected=19, cboe_lagged=["VIX9D:2026-12-23"],
            cross_context={"rates_stale": True, "rates_date": "2026-12-10", "rates_age_days": 18, "credit_stale": True, "credit_date": "2026-12-10", "credit_age_days": 18},
        )
        self.assertEqual(fstates["cboe_indices"]["status"], "degraded")
        self.assertEqual(fstates["cftc_cot"]["status"], "degraded")
        self.assertEqual(fstates["cross_rates_csv"]["status"], "degraded")
        self.assertEqual(fstates["cross_credit_csv"]["status"], "degraded")

        # 5. SVG rendering: backwardation ticks, COR1M 14% pinch line, and lagged DSPX (never fabricated +0.0 pts)
        with tempfile.TemporaryDirectory() as tmp:
            svg_path = Path(tmp) / "v4.svg"
            mp.render_vix_term_svg(
                [("2026-12-22", 22.0), ("2026-12-23", 16.0), ("2026-12-24", 15.0)],
                [("2026-12-22", 20.0), ("2026-12-23", 19.0), ("2026-12-24", 18.5)],
                svg_path,
                cor1m_series=[("2026-12-22", 12.0), ("2026-12-23", 10.5)],  # lagged 1d
                dspx_series=[("2026-12-22", 34.0), ("2026-12-23", 33.5)],   # lagged 1d -> spread must be 33.5 - 16.0 = +17.5 pts
            )
            svg_txt = svg_path.read_text(encoding="utf-8")
            self.assertIn("COR1M 14% Pinch", svg_txt)
            self.assertIn('stroke-opacity="0.18"', svg_txt)  # backwardation stress tick on 12-22
            self.assertIn("DSPX−VIX +17.5 pts", svg_txt)
            self.assertNotIn("+0.0 pts", svg_txt)

    def test_v42_low_frequency_pod_alignment(self):
        # 1. Regime classifier: standalone vix9d_ratio >= 1.08 in calm contango does NOT force MECHANICAL FLUSH
        r_calm, _ = mp.classify_positioning_regime(14.8, 0.80, 15, 70.0, 40.0, vix9d_ratio=1.12)
        self.assertNotEqual(r_calm, "MECHANICAL FLUSH")
        r_vix_hi, _ = mp.classify_positioning_regime(21.0, 0.80, 15, 70.0, 40.0, vix9d_ratio=1.12)
        self.assertEqual(r_vix_hi, "MECHANICAL FLUSH")
        r_vr_hi, _ = mp.classify_positioning_regime(14.8, 0.96, 15, 70.0, 40.0, vix9d_ratio=1.12)
        self.assertEqual(r_vr_hi, "MECHANICAL FLUSH")

        # 2. summarize_cboe_options: >=3 sessions uses 5D smoothed eq_5d/spx_5d for `read`
        snaps = [
            {"date": "2026-12-22", "equity_pc": 0.65, "spx_pc": 0.72},
            {"date": "2026-12-23", "equity_pc": 0.66, "spx_pc": 0.70},
            {"date": "2026-12-24", "equity_pc": 0.42, "spx_pc": 1.15},  # noisy single-day spike
        ]
        summ = mp.summarize_cboe_options(snaps)
        self.assertAlmostEqual(summ["equity_pc_5d"], 0.58, places=2)
        self.assertAlmostEqual(summ["spx_pc_5d"], 0.86, places=2)
        self.assertEqual(summ["read"], "Balanced options put/call flow")

        def _sig(ctx: dict) -> tuple[dict[str, int], dict]:
            res = mp.build_pm_positioning_scorecard(ctx)
            return {r[0]: r[2] for r in res["rows"]}, res

        # 3. Signal 1: vix9d_ratio >= 1.08 in calm contango does NOT score -2 and emits execution flag
        s1_calm, s1_calm_res = _sig({"vix_ratio": 0.85, "vix9d_ratio": 1.10})
        self.assertNotEqual(s1_calm["Vol Term Structure"], -2)
        self.assertEqual(s1_calm["Vol Term Structure"], 1)
        self.assertTrue(any("VIX9D/VIX" in f for f in s1_calm_res["execution_flags"]))
        s1_elev, _ = _sig({"vix_ratio": 0.91, "vix9d_ratio": 1.14})
        self.assertEqual(s1_elev["Vol Term Structure"], -1)

        # 4. Signal 4: 5D smoothed equity_pc_5d/spx_pc_5d takes precedence over noisy spot
        s4, _ = _sig({"equity_pc": 0.40, "equity_pc_5d": 0.62, "spx_pc": 0.90, "spx_pc_5d": 0.70})
        self.assertEqual(s4["Options Sentiment Split"], 1)

        # 5. Signal 7: 1W wobble w/ intact 1M+200D stays >= 0 & emits flag; 1M <= -5 scores -1; -2 breakdown omits wobble
        s7_wobble, s7_wobble_res = _sig({"smh_sma200": 5.0, "mtum_sma200": 4.0, "rsp_spy_1m": 0.5, "sphb_splv_1w": -4.0, "sphb_splv_1m": 3.0})
        self.assertGreaterEqual(s7_wobble["Factor, Breadth & Pod Tape"], 0)
        self.assertTrue(any("high-beta wobble" in f for f in s7_wobble_res["execution_flags"]))
        s7_1m, _ = _sig({"sphb_splv_1w": -4.0, "sphb_splv_1m": -6.0})
        self.assertEqual(s7_1m["Factor, Breadth & Pod Tape"], -1)
        s7_brk, s7_brk_res = _sig({"smh_sma200": -12.0, "sphb_splv_1w": -4.0})
        self.assertEqual(s7_brk["Factor, Breadth & Pod Tape"], -2)
        self.assertFalse(any("high-beta wobble" in f for f in s7_brk_res["execution_flags"]))

        # 6. Signal 9: thin SPY tape (<0.65x) scores 0 and appends execution flag
        s9, s9_res = _sig({"spy_rel_vol": 0.45})
        self.assertEqual(s9["Liquidity, Real-Rate & Credit Veto"], 0)
        self.assertTrue(any("Thin SPY tape" in f for f in s9_res["execution_flags"]))

        # 7. build_markdown emits Tactical Execution Timing banner without hijacking web/server.js regexes
        spy_thin = {"Price": "680.00", "SMA20": "1.0%", "SMA50": "2.0%", "SMA200": "5.0%", "Rel Volume": "0.45", "Volatility": "1.0% 1.5%"}
        md, _ = mp.build_markdown(
            [("2026-12-24", 14.82)],
            [("2026-12-24", 18.71)],
            [{"ticker": "SPY", "label": "S&P 500", "pos": spy_thin, "metrics": mp.compute_cta_metrics(spy_thin)}],
            [],
            dt.datetime(2026, 12, 28, 12, 0, tzinfo=dt.timezone.utc),
            vix9d_series=[("2026-12-24", 16.30)],  # VIX9D/VIX = 1.10x
            skew_series=[("2026-12-24", 152.4)],
            cor1m_series=[("2026-12-24", 21.5)],
        )
        self.assertIn("> **Tactical Execution Timing:**", md)
        self.assertIn("VIX9D/VIX", md)
        self.assertIn("Thin SPY tape", md)
        # Ensure web/server.js regex extractions match identically with or without the Tactical Execution Timing line
        md_no_exec = "\n".join(ln for ln in md.splitlines() if not ln.startswith("> **Tactical Execution Timing:**"))
        for pat in (
            r"VIX\s+\*\*([\d.]+)\*\*",
            r"Ratio\s+\*\*([\d.]+)\*\*",
            r"SKEW\s+\*\*([\d.]+)\*\*",
            r"COR1M\s+\*\*([\d.]+%)\*\*",
            r"Scorecard\s+\*\*([+-]?\d+)\*\*",
        ):
            m_with = re.search(pat, md)
            m_without = re.search(pat, md_no_exec)
            self.assertIsNotNone(m_with, f"Missing match for {pat}")
            self.assertEqual(m_with.group(1), m_without.group(1), f"Hijacked match for {pat}")
        self.assertEqual(re.search(r"VIX\s+\*\*([\d.]+)\*\*", md).group(1), "14.82")
        self.assertEqual(re.search(r"SKEW\s+\*\*([\d.]+)\*\*", md).group(1), "152.4")
        self.assertEqual(re.search(r"COR1M\s+\*\*([\d.]+%)\*\*", md).group(1), "21.5%")

    def test_p0_vol_floor_session_date_hysteresis_and_eroc_copy(self):
        # 1. Low-vol roll-off / ratio hair-trigger yields MILD TRIMMING (-1, no forced_unwind)
        fl_low, _ = mp.compute_vol_control_flow(10.0, 8.0, 0.85, delta_5d_pp=-2.5, rolloff_5d_rms=7.0, vix=14.8)
        self.assertEqual(fl_low, "MILD TRIMMING")
        fl_low_ratio, _ = mp.compute_vol_control_flow(10.0, 8.0, 0.85, vix=14.8)
        self.assertEqual(fl_low_ratio, "MILD TRIMMING")
        sc_mild = mp.build_pm_positioning_scorecard({
            "vix_ratio": 0.85, "cor1m": 22.0, "skew": 130.0, "vvix": 88.0,
            "equity_pc": 0.60, "weighted_cta": 25, "vol_ctrl_flow": "MILD TRIMMING",
            "smh_sma200": 5.0, "mtum_sma200": 4.0, "rsp_spy_1m": 0.5, "es_cot_pct": 40.0,
        })
        self.assertFalse(sc_mild["forced_unwind"])
        s6_score = dict((r[0], r[2]) for r in sc_mild["rows"])["Vol-Control Marginal Flow"]
        self.assertEqual(s6_score, -1)

        # 2. High-vol stress still triggers FORCED SELLING
        fl_hi, _ = mp.compute_vol_control_flow(20.0, 14.0, 0.90, delta_5d_pp=-6.0, rolloff_5d_rms=11.0, vix=19.5)
        self.assertEqual(fl_hi, "FORCED SELLING")
        fl_hi_ratio, _ = mp.compute_vol_control_flow(20.0, 14.0, 0.90, vix=17.0)
        self.assertEqual(fl_hi_ratio, "FORCED SELLING")

        # 3. session_date prefers newer spy_ohlcv/vix_live_date over lagged CBOE vix_date; hysteresis banner renders cleanly; EROC copy updated
        spy_pos = {"Price": "680.00", "SMA20": "1.0%", "SMA50": "2.0%", "SMA200": "5.0%", "Rel Volume": "1.0", "Volatility": "1.0% 1.2%"}
        md, hrow = mp.build_markdown(
            [("2026-12-24", 14.82)],
            [("2026-12-24", 18.71)],
            [{"ticker": "SPY", "label": "S&P 500", "pos": spy_pos, "metrics": mp.compute_cta_metrics(spy_pos)}],
            [],
            dt.datetime(2026, 12, 28, 22, 20, tzinfo=dt.timezone.utc),
            tauric_ohlcv={"SPY": {"as_of": "2026-12-28", "close": 680.0, "rv_5d": 10.0, "rv_21d": 8.0}},
            prior_history_rows=[{"date": "2026-12-24", "pm_score": "0", "pm_call": "NEUTRAL / SELECTIVE — CAP GROSS, TIGHT NET, OWN INDEX HEDGES"}],
        )
        self.assertEqual(hrow["date"], "2026-12-28")
        self.assertIn("> **Hysteresis / Confirmation:**", md)
        self.assertNotIn("lower-beta cash-flow shelter", md)
        self.assertIn("high-beta AI power/grid equipment (`BE`, `EROC`)", md)

    def test_p2_hedge_structure_fail_closed_and_vvix_guard(self):
        # 1. All 6 inputs None -> fail-closed hold existing hedges
        s_none = mp.recommend_hedge_structure(
            vix=None, vix_ratio=None, vvix=None, skew=None, cor1m=None, vrp=None
        )
        self.assertIn("Hold existing hedges", s_none)
        self.assertIn("vol-surface feeds unavailable", s_none)

        # 2. Negative VRP with elevated VVIX (>=110) omits VIX call spreads
        s_neg_vrp_hi_vvix = mp.recommend_hedge_structure(
            vrp=-3.0, vix=18.0, vix_ratio=None, skew=150.0, cor1m=None, vvix=120.0
        )
        self.assertNotIn("+ `VIX` call spreads", s_neg_vrp_hi_vvix)
        self.assertIn("skip `VIX` calls", s_neg_vrp_hi_vvix)

        # 3. Standalone VVIX >= 115 warns against expensive VIX calls
        s_vvix = mp.recommend_hedge_structure(
            vix=None, vix_ratio=None, skew=None, cor1m=None, vrp=None, vvix=120.0
        )
        self.assertIn("Elevated vol-of-vol (`VVIX` 120.0)", s_vvix)
        self.assertIn("avoid buying expensive `VIX` calls", s_vvix)

    def test_tauric_options_expiry_totals_and_parallel_fanout(self):
        seen: list[str] = []

        def _make_fake(next_cursor: str | None):
            def _fake_get(path: str, api_key: str, **kwargs) -> bytes:
                seen.append(path)
                if path.endswith("/options/breakdown"):
                    return json.dumps(
                        {
                            "session_date": "2026-12-29",
                            "data": [{"volume": {"call": 8000, "put": 2000}, "open_interest": {"call": 60000, "put": 30000}}],
                        }
                    ).encode("utf-8")
                if "by=expiry" in path:
                    return json.dumps(
                        {
                            "session_date": "2026-12-29",
                            "underlying": {"close": 700.0},
                            "next_cursor": next_cursor,
                            "data": [
                                {"expiry": "2026-12-30", "volume": {"call": 600, "put": 400}, "open_interest": {"call": 2000, "put": 1000}, "max_pain": 698.0},
                                {"expiry": "2027-01-15", "volume": {"call": 500, "put": 500}, "open_interest": {"call": 3000, "put": 1500}, "max_pain": 695.0},
                            ],
                        }
                    ).encode("utf-8")
                if "by=strike" in path:
                    return json.dumps(
                        {
                            "session_date": "2026-12-29",
                            "data": [
                                {"strike": 720.0, "open_interest": {"call": 5000, "put": 100}},
                                {"strike": 680.0, "open_interest": {"call": 100, "put": 4500}},
                            ],
                        }
                    ).encode("utf-8")
                if "/options?" in path and "2027-01-15" in path:
                    return json.dumps(
                        {
                            "underlying": {"close": 700.0},
                            "data": [
                                {"contract": {"right": "call", "strike": 720.0, "expiry": "2027-01-15"}, "implied_volatility": 0.14, "delta": 0.25},
                                {"contract": {"right": "put", "strike": 675.0, "expiry": "2027-01-15"}, "implied_volatility": 0.195, "delta": -0.25},
                            ],
                        }
                    ).encode("utf-8")
                return json.dumps({"data": []}).encode("utf-8")

            return _fake_get

        # 1. Unpaginated two_expiry -> 4 calls per ticker (8 total for SPY + QQQ), exact totals summed from expiries + 25D skew
        st: dict = {}
        with mock.patch.object(mp, "tauric_http_get", side_effect=_make_fake(None)):
            res = mp.fetch_tauric_options_positioning("dummy-key", ("SPY", "QQQ"), feed_states=st)
        self.assertEqual(list(res.keys()), ["SPY", "QQQ"])
        self.assertEqual(len(seen), 8)
        self.assertFalse(any(p.endswith("/options/breakdown") for p in seen))
        self.assertTrue(any("sort=moneyness" in p and "2027-01-15" in p for p in seen))
        self.assertEqual(res["SPY"]["total_vol"], 2000)
        self.assertAlmostEqual(res["SPY"]["oi_pc"], 0.5, places=2)
        self.assertAlmostEqual(res["SPY"]["nearest_vol_share_pct"], 50.0, places=1)
        self.assertAlmostEqual(res["SPY"]["skew_25d_pts"], 5.5, places=1)
        self.assertEqual(res["SPY"]["skew_25d_expiry"], "2027-01-15")
        self.assertEqual(st["tauric_options"]["status"], "ok")

        # 2. Paginated two_expiry -> includes ungrouped /options/breakdown fallback (5 calls for 1 ticker)
        seen.clear()
        with mock.patch.object(mp, "tauric_http_get", side_effect=_make_fake("page-2")):
            res_pag = mp.fetch_tauric_options_positioning("dummy-key", ("SPY",))
        self.assertEqual(len(seen), 5)
        self.assertTrue(any(p.endswith("/options/breakdown") for p in seen))
        self.assertEqual(res_pag["SPY"]["total_vol"], 10000)

    def test_v2_regime_level_vs_flow_and_rerisking(self):
        # Today-like calm contango with short CTA level (-38) MUST NOT call MECHANICAL FLUSH
        r_calm, _ = mp.classify_positioning_regime(
            17.69, 0.893, -10, 52.3, 17.0,
            vix9d_ratio=0.86, vvix=88.2, skew=148.2, vol_ctrl_flow="NEUTRAL",
            vol_ctrl_delta_21d=25.3, tsmom_5d_chg=-9, rv_5d=10.8, rv_21d=19.8,
        )
        self.assertEqual(r_calm, "SYSTEMATIC RE-RISKING")

        # Active flow-based flush (TSMOM 5D plunge <= -30 while RV expanding) DOES call MECHANICAL FLUSH
        r_flow, _ = mp.classify_positioning_regime(
            19.0, 0.92, -10, 60.0, 30.0,
            vol_ctrl_flow="NEUTRAL", tsmom_5d_chg=-32, rv_5d=22.0, rv_21d=16.0,
        )
        self.assertEqual(r_flow, "MECHANICAL FLUSH")

        # Flush exhaustion (prior 10D backwardation >=1.00, now 0.96 <0.98) triggers SYSTEMATIC RE-RISKING even above 0.95
        r_exh, _ = mp.classify_positioning_regime(
            18.5, 0.96, 10, 80.0, 50.0, prior_10d_max_vr=1.04,
        )
        self.assertEqual(r_exh, "SYSTEMATIC RE-RISKING")

        # Signal 6: conditional 21D pipeline with NEUTRAL 5D flow caps at +1; confirmed MECHANICAL BUYING gets +2
        s6_neut = {r[0]: r[2] for r in mp.build_pm_positioning_scorecard(
            {"vol_ctrl_flow": "NEUTRAL", "vol_ctrl_delta_5d": 0.7, "vol_ctrl_delta_21d": 25.4, "vol_ctrl_alloc": 52.0}
        )["rows"]}["Vol-Control Marginal Flow"]
        s6_conf = {r[0]: r[2] for r in mp.build_pm_positioning_scorecard(
            {"vol_ctrl_flow": "MECHANICAL BUYING", "vol_ctrl_delta_5d": 2.0, "vol_ctrl_delta_21d": 25.4, "vol_ctrl_alloc": 52.0}
        )["rows"]}["Vol-Control Marginal Flow"]
        self.assertEqual((s6_neut, s6_conf), (1, 2))

        # FRAGILE outranks SYSTEMATIC RE-RISKING and appends Flow tailwind note
        r_frag, stance_frag = mp.classify_positioning_regime(
            17.69, 0.893, -10, 52.3, 17.0,
            has_fresh_breach=True, factor_stress=True, vol_ctrl_flow="NEUTRAL",
            vol_ctrl_delta_21d=25.3, prior_10d_max_vr=0.97,
        )
        self.assertEqual(r_frag, "FRAGILE / TRIGGER CLIFF")
        self.assertIn("Flow tailwind:", stance_frag)

    def test_v2_vol_control_21d_pipeline_and_forward_vrp(self):
        import math

        # Synthetic 22-bar series with quiet first 5d, shocks at T+7 and T+12, quiet last 5d
        rets = [0.002, -0.002, 0.001, -0.001, 0.002]  # T+1..T+5 roll-off
        rets += [0.002, -0.030, 0.003, -0.002, 0.001]  # T+7 shock
        rets += [0.002, 0.032, -0.002, 0.001, -0.002]  # T+12 shock
        rets += [0.001, 0.003, -0.003, 0.002, -0.002, 0.002]  # calm recent 5d
        px = 500.0
        start = dt.date(2026, 11, 2)
        bars = [{"date": start.isoformat(), "open": px, "high": px * 1.005, "low": px * 0.995, "close": px, "volume": 1000}]
        for i, r in enumerate(rets, 1):
            px *= math.exp(r)
            bars.append({"date": (start + dt.timedelta(days=i)).isoformat(), "open": px, "high": px * 1.005, "low": px * 0.995, "close": px, "volume": 1000})
        oh = mp.compute_ohlcv_analytics(bars)
        self.assertIsNotNone(oh["rv_ewma"])
        vc = mp.compute_vol_control_details(17.5, None, None, ohlcv_rolloff=oh)
        self.assertLess(abs(vc["delta_5d_pp"]), 2.0)
        self.assertGreaterEqual(vc["delta_21d_pp"], 10.0)
        self.assertEqual(vc["pipeline_flow"], "RE-LEVERAGING PIPELINE")
        self.assertIsNotNone(vc["flow_b_range_21d"])

        # Forward VRP hedge gate: decaying RV (vrp_c2c=-2.1, vrp_fwd=-3.7, vrp_5d=+6.9) MUST NOT buy outright gamma
        h_trans = mp.recommend_hedge_structure(
            vix=17.7, vix_ratio=0.893, vvix=88.2, skew=148.2, vrp=-2.1, vrp_fwd=-3.7, vrp_5d=6.9,
        )
        self.assertIn("Transitioning VRP", h_trans)
        self.assertNotIn("Negative VRP", h_trans)

        # Rich forward VRP recommends financed spreads / collars
        h_rich = mp.recommend_hedge_structure(
            vix=18.0, vix_ratio=0.88, vvix=90.0, skew=140.0, vrp=4.5, vrp_fwd=5.2, vrp_5d=6.0,
        )
        self.assertIn("Rich forward VRP", h_rich)

    def test_v2_percentile_cor1m_and_vol_cluster_cap(self):
        # 150-day series where 10.2 is ~50th pct -> NOT a pinch despite <= 14%
        vix_s = [(f"2026-{(i // 28) + 1:02d}-{(i % 28) + 1:02d}", 17.0) for i in range(150)]
        dspx_s = [(d, 38.0) for d, _ in vix_s]
        cor_mid = [(d, 5.0 + (i / 149.0) * 10.0) for i, (d, _) in enumerate(vix_s)]
        cor_mid[-1] = (vix_s[-1][0], 10.2)
        d_mid = mp.analyze_dispersion_correlation(vix_s, cor_mid, [], dspx_s)
        self.assertFalse(d_mid["pinch"])

        # Same history but last observation at 5.2 (~1st pct) -> IS a pinch
        cor_low = list(cor_mid)
        cor_low[-1] = (vix_s[-1][0], 5.2)
        d_low = mp.analyze_dispersion_correlation(vix_s, cor_low, [], dspx_s)
        self.assertTrue(d_low["pinch"])

        # Vol-cluster cap clamps Signals 1+3+6 from +5 -> +3 and from -6 -> -3
        bull_vc = mp.build_pm_positioning_scorecard({
            "vix_ratio": 0.80, "vix9d_ratio": 0.85,
            "vvix": 82.0,
            "vol_ctrl_flow": "MECHANICAL BUYING", "vol_ctrl_delta_5d": 5.0, "vol_ctrl_alloc": 70.0,
        })
        self.assertEqual(bull_vc["vol_cluster_raw"], 5)
        self.assertEqual(bull_vc["vol_cluster_capped"], 3)
        self.assertEqual(bull_vc["vol_cluster_adj"], -2)

        bear_vc = mp.build_pm_positioning_scorecard({
            "vix_ratio": 1.05, "vvix": 130.0, "vol_ctrl_flow": "FORCED SELLING",
        })
        self.assertEqual(bear_vc["vol_cluster_raw"], -6)
        self.assertEqual(bear_vc["vol_cluster_capped"], -3)
        self.assertEqual(bear_vc["vol_cluster_adj"], 3)

        # Symmetric CTA Signal 5: short CTA with asymmetric upside short-covering scores +1
        sym_cta = mp.build_pm_positioning_scorecard({
            "cta_tsmom_weighted": -10, "weighted_cta": -30, "eq_cta": -40,
            "shock_down15_delta": -10, "shock_up20_delta": 35,
            "has_cliff": False, "has_fresh_breach": False,
        })
        cta_row = next(r for r in sym_cta["rows"] if r[0] == "CTA Trend & Convexity")
        self.assertEqual(cta_row[2], 1)

    def test_v2_calendar_holidays_blackout_and_qtd_rebalance(self):
        # 2025-04-18 was Good Friday -> OpEx shifts to Thursday 2025-04-17
        flags_gf = mp.compute_mechanical_calendar(dt.date(2025, 4, 16))
        titles_gf = dict(flags_gf)
        self.assertIn("Monthly OpEx", titles_gf)
        self.assertIn("2025-04-17", titles_gf["Monthly OpEx"])
        self.assertIn("holiday-adjusted", titles_gf["Monthly OpEx"])

        # Tightened buyback blackout: December & Jan 1 stay open; Jan 20 & Apr 28 are inside core blackout
        for open_d in (dt.date(2026, 12, 14), dt.date(2026, 12, 28), dt.date(2027, 1, 1), dt.date(2026, 3, 20)):
            self.assertNotIn("Buyback Blackout Window", dict(mp.compute_mechanical_calendar(open_d)))
        for closed_d in (dt.date(2027, 1, 20), dt.date(2027, 2, 5), dt.date(2026, 4, 28), dt.date(2026, 10, 20)):
            self.assertIn("Buyback Blackout Window", dict(mp.compute_mechanical_calendar(closed_d)))

        # QTD SPY vs TLT rebalance direction
        flags_qe_sell = mp.compute_mechanical_calendar(dt.date(2026, 12, 29), spy_qtd_pct=6.0, tlt_qtd_pct=-2.0)
        self.assertIn("equity selling / bond buying", dict(flags_qe_sell)["Quarter/Year-End Rebalance"])
        flags_qe_buy = mp.compute_mechanical_calendar(dt.date(2026, 12, 29), spy_qtd_pct=-5.0, tlt_qtd_pct=3.0)
        self.assertIn("equity buying / bond selling", dict(flags_qe_buy)["Quarter/Year-End Rebalance"])

    def test_phase1_vol_signals_precedence_csv_and_regex_contract(self):
        # 1. analyze_vol_term_structure: vix_5d_chg and trailing backwardation streak
        vix_bk = [
            ("2026-12-18", 16.0), ("2026-12-21", 17.0), ("2026-12-22", 18.0),
            ("2026-12-23", 19.0), ("2026-12-24", 22.0), ("2026-12-28", 24.5),
        ]
        vix3m_bk = [
            ("2026-12-18", 19.0), ("2026-12-21", 19.5), ("2026-12-22", 20.0),
            ("2026-12-23", 20.5), ("2026-12-24", 21.0), ("2026-12-28", 22.0),
        ]
        vts_bk = mp.analyze_vol_term_structure(vix_bk, vix3m_bk)
        self.assertAlmostEqual(vts_bk["vix_5d_chg"], 8.5, places=2)
        self.assertEqual(vts_bk["days_vix_backwardation"], 2)

        # 2. analyze_dispersion_correlation: VXN-VIX 1Y pct, idiosyncratic tech regime, and OVX >= 90th alert
        base = dt.date(2026, 1, 2)
        dates = [(base + dt.timedelta(days=i)).isoformat() for i in range(60)]
        # Final VIX sits at 15.5 (~33rd pct of 14.5..19.5 range) while VXN-VIX spikes to 100th pct
        vix_s = [(d, 15.5 if i == 59 else 14.5 + (i % 6) * 1.0) for i, d in enumerate(dates)]
        vxn_s = [(d, (15.5 if i == 59 else 14.5 + (i % 6) * 1.0) + (8.5 if i == 59 else 3.0)) for i, d in enumerate(dates)]
        rvx_s = [(d, (15.5 if i == 59 else 14.5 + (i % 6) * 1.0) + 5.0) for i, d in enumerate(dates)]
        ovx_s = [(d, 30.0 + (i % 5) + (28.0 if i == 59 else 0.0)) for i, d in enumerate(dates)]
        d_res = mp.analyze_dispersion_correlation(
            vix_s, [(d, 20.0) for d in dates], [(d, 22.0) for d in dates], [(d, 30.0) for d in dates],
            vxn_s, rvx_s, ovx_series=ovx_s,
        )
        self.assertGreaterEqual(d_res["vxn_spread_pct"], 95.0)
        self.assertEqual(d_res["vol_divergence_regime"], "IDIOSYNCRATIC TECH/SEMI STRESS")
        self.assertTrue(d_res["ovx_alert"])

        # 3. recommend_hedge_structure: Post-Crush VRP Healing tag & Spot-Up/Vol-Up branch (preserving INV-VO-5)
        h_heal = mp.recommend_hedge_structure(
            vix=15.0, vix_ratio=0.85, vvix=90.0, skew=140.0, vrp=-4.0, vrp_fwd=1.0, vrp_5d=3.0,
            post_crush_healing=True, vix_5d_chg=-3.5,
        )
        self.assertIn("Transitioning VRP", h_heal)
        self.assertIn("Post-Crush VRP Healing", h_heal)
        self.assertIn("-3.5 pts", h_heal)

        h_suvu = mp.recommend_hedge_structure(
            vix=15.5, vix_ratio=0.84, vvix=90.0, skew=138.0, vrp=2.0,
            spot_up_vol_up=True, skew_25d_flat=True, skew_source_note="`SPY` 25Δ +1.5pts",
        )
        self.assertIn("Spot-Up / Vol-Up call chase", h_suvu)
        self.assertIn("zero-cost collars", h_suvu)

        # 4. End-to-end build_markdown: 65 CSV columns, smh_price, Tier 2/3 banners, Coverage Boundary & web regex non-hijack
        vix3m_s = [(d, 19.5 + (i % 4) * 0.3) for i, d in enumerate(dates)]
        skew_s = [(d, 138.0) for d in dates]
        vvix_s = [(d, 88.0) for d in dates]
        cta_rows = [
            {"ticker": "SPY", "label": "S&P 500", "pos": {"Price": "600.00", "SMA20": "+1.0%", "SMA50": "+2.0%", "SMA200": "+5.0%", "Volatility": "0.8% 1.1%", "Rel Volume": "1.00"}, "metrics": mp.compute_cta_metrics({"Price": "600.00", "SMA20": "+1.0%", "SMA50": "+2.0%", "SMA200": "+5.0%", "Volatility": "0.8% 1.1%", "Rel Volume": "1.00"})},
            {"ticker": "QQQ", "label": "Nasdaq-100", "pos": {"Price": "520.00", "SMA20": "+1.2%", "SMA50": "+2.5%", "SMA200": "+6.0%"}, "metrics": mp.compute_cta_metrics({"Price": "520.00", "SMA20": "+1.2%", "SMA50": "+2.5%", "SMA200": "+6.0%"})},
        ]
        factor_rows = [
            {"ticker": "SMH", "label": "Semis", "role": "AI Beta", "pos": {"Price": "255.50", "SMA50": "+1.0%", "SMA200": "+4.0%"}, "metrics": mp.compute_cta_metrics({"Price": "255.50", "SMA50": "+1.0%", "SMA200": "+4.0%"})},
        ]
        t_opt = {
            "SPY": {"symbol": "SPY", "date": dates[-1], "spot": 600.0, "call_wall": 615.0, "call_wall_dist_pct": 2.5, "put_wall": 585.0, "put_wall_dist_pct": -2.5, "max_pain": 600.0, "max_pain_dist_pct": 0.0, "nearest_vol_share_pct": 38.0, "near_gex_m": 450.0, "skew_25d_pts": 4.2, "skew_25d_expiry": "2026-03-20"},
            "QQQ": {"symbol": "QQQ", "date": dates[-1], "spot": 520.0, "call_wall": 535.0, "call_wall_dist_pct": 2.9, "put_wall": 505.0, "put_wall_dist_pct": -2.9, "max_pain": 520.0, "max_pain_dist_pct": 0.0, "nearest_vol_share_pct": 41.0, "near_gex_m": 210.0, "skew_25d_pts": 5.8, "skew_25d_expiry": "2026-03-20"},
        }
        md, hist = mp.build_markdown(
            vix_s, vix3m_s, cta_rows, [], dt.datetime(2026, 3, 2, 22, 30, tzinfo=dt.timezone.utc),
            vvix_series=vvix_s, skew_series=skew_s, cor1m_series=[(d, 20.0) for d in dates],
            cor3m_series=[(d, 22.0) for d in dates], dspx_series=[(d, 30.0) for d in dates],
            vxn_series=vxn_s, rvx_series=rvx_s, ovx_series=ovx_s,
            factor_rows=factor_rows, tauric_options=t_opt,
        )
        self.assertEqual(len(mp.HISTORY_COLUMNS), 78)
        self.assertEqual(set(hist.keys()), set(mp.HISTORY_COLUMNS))
        self.assertEqual(hist["smh_price"], "255.50")
        self.assertEqual(hist["vol_divergence_regime"], "IDIOSYNCRATIC TECH/SEMI STRESS")
        self.assertEqual(hist["spy_skew_25d"], "4.2")
        self.assertEqual(hist["qqq_skew_25d"], "5.8")
        self.assertIn("Desk Signal Alerts (Precedence)", md)
        self.assertIn("capped by Tier 2 macro/energy veto", md)
        self.assertIn("Spot-Up / Vol-Up (`42D`) & `25Δ` Skew", md)
        self.assertIn("unsigned EOD `25Δ` Put−Call IV skew snapshot", md)
        # Verify web/server.js regexes extract the exact Snapshot VIX/SKEW/COR1M without banner hijacking
        self.assertEqual(re.search(r"VIX\s+\*\*([\d.]+)\*\*", md).group(1), f"{vix_s[-1][1]:.2f}")
        self.assertEqual(re.search(r"SKEW\s+\*\*([\d.]+)\*\*", md).group(1), "138.0")
        self.assertEqual(re.search(r"COR1M\s+\*\*([\d.]+%)\*\*", md).group(1), "20.0%")

        # 5. Tier 1 forced unwind (VIX/VIX3M >= 1.0) suppresses Tier 3 constructive idiosyncratic alert
        vix3m_inv = list(vix3m_s)
        vix3m_inv[-1] = (dates[-1], 14.0)
        md_t1, _ = mp.build_markdown(
            vix_s, vix3m_inv, cta_rows, [], dt.datetime(2026, 3, 2, 22, 30, tzinfo=dt.timezone.utc),
            vvix_series=vvix_s, skew_series=skew_s, cor1m_series=[(d, 20.0) for d in dates],
            cor3m_series=[(d, 22.0) for d in dates], dspx_series=[(d, 30.0) for d in dates],
            vxn_series=vxn_s, rvx_series=rvx_s, ovx_series=ovx_s,
            factor_rows=factor_rows, tauric_options=t_opt,
        )
        self.assertIn("Tier 1 suppressed: idiosyncratic_tech_vol", md_t1)

    def test_phase2_mece_pillars_5d_delta_and_healing_checklist(self):
        vix_s = [("2026-12-23", 17.0), ("2026-12-24", 16.5), ("2026-12-28", 16.0), ("2026-12-29", 15.8), ("2026-12-30", 15.5), ("2026-12-31", 15.0)]
        vix3m_s = [(d, 19.0) for d, _ in vix_s]
        cta_rows = [
            {"ticker": "SPY", "label": "S&P 500", "pos": {"Price": "600.00", "SMA20": "+0.5%", "SMA50": "-0.5%", "SMA200": "-1.0%", "Volatility": "0.8% 1.1%", "Rel Volume": "1.00"}, "metrics": mp.compute_cta_metrics({"Price": "600.00", "SMA20": "+0.5%", "SMA50": "-0.5%", "SMA200": "-1.0%", "Volatility": "0.8% 1.1%", "Rel Volume": "1.00"})},
        ]
        factor_rows = [
            {"ticker": "SMH", "label": "Semis", "role": "AI Beta", "pos": {"Price": "250.00", "SMA50": "-5.0%", "SMA200": "-12.0%"}, "metrics": mp.compute_cta_metrics({"Price": "250.00", "SMA50": "-5.0%", "SMA200": "-12.0%"})},
        ]
        prior_rows = [
            {
                "date": "2026-12-24",
                "pm_score": "-2",
                "pm_call": "NEUTRAL / SELECTIVE — CAP GROSS, TIGHT NET, OWN INDEX HEDGES",
                "pillar_vol_carry": "0",
                "pillar_dispersion_options": "0",
                "pillar_systematic_flows": "-1",
                "pillar_factor_futures": "-1",
                "pillar_macro_credit": "0",
            }
        ]
        md, hist = mp.build_markdown(
            vix_s, vix3m_s, cta_rows, [], dt.datetime(2026, 12, 31, 22, 30, tzinfo=dt.timezone.utc),
            vvix_series=[(d, 85.0) for d, _ in vix_s],
            skew_series=[(d, 138.0) for d, _ in vix_s],
            cor1m_series=[(d, 22.0) for d, _ in vix_s],
            cor3m_series=[(d, 24.0) for d, _ in vix_s],
            dspx_series=[(d, 30.0) for d, _ in vix_s],
            factor_rows=factor_rows,
            prior_history_rows=prior_rows,
        )
        # All 5 pillar CSV columns populated and reconcile with pm_score (when vol_cluster_adj == 0 here)
        pillar_cols = (
            "pillar_vol_carry",
            "pillar_dispersion_options",
            "pillar_systematic_flows",
            "pillar_factor_futures",
            "pillar_macro_credit",
        )
        for col in pillar_cols:
            self.assertNotEqual(hist[col], "")
        self.assertIn("#### 5-Pillar Scorecard Breakdown (MECE Subtotals)", md)
        self.assertIn("Exact reconciliation: 5-pillar sum", md)
        # 5D delta from 2026-12-24 (vol_carry jumped from 0 to +3 -> **+3**)
        self.assertIn("| **Vol & Carry** |", md)
        self.assertIn("| **+3** |", md)
        # Stress/fragile tape renders the 7-item Healing Checklist with Factor & Pod Tape FAIL
        self.assertIn("#### Technical Healing & Reset Checklist", md)
        self.assertIn("| **Factor & Pod Tape** | ❌ `FAIL` |", md)
        # Verify web/server.js Scorecard regex still hits exact header pm_score
        self.assertEqual(re.search(r"Scorecard\s+\*\*([+-]?\d+)\*\*", md).group(1), f"{int(hist['pm_score']):+d}")

    def test_phase3_chunked_finviz_internals_breadth_kaufman_and_csv(self):
        # 1. INV-MI-3: fetch_finviz_etf_batch chunks 29 tickers into 20 + 9 screener calls (4 view calls, 0 quote fallbacks)
        tickers_29 = [f"T{i:02d}" for i in range(29)]
        calls: list[tuple[str, int]] = []

        def _fake_view(view: str, tks: list[str]) -> dict[str, dict[str, str]]:
            calls.append((view, len(tks)))
            return {tk: {"price": "100.00", "change": "+0.50%", "sma50": "+1.0%", "sma200": "+2.0%", "perf4w": "+2.0%"} for tk in tks}

        with (
            mock.patch.object(mp, "_parse_finviz_screener_view", side_effect=_fake_view),
            mock.patch.object(mp, "fetch_finviz_etf") as mock_single,
            mock.patch.object(mp.time, "sleep"),
        ):
            res_batch = mp.fetch_finviz_etf_batch(tickers_29, chunk_size=20)
        self.assertEqual(len(res_batch), 29)
        self.assertEqual(calls, [("171", 20), ("141", 20), ("171", 9), ("141", 9)])
        mock_single.assert_not_called()

        # 2. End-to-end build_markdown (zero-key $0 fallback + 11-sector breadth + IGV + 78-col CSV)
        vix_s = [("2026-12-28", 16.0), ("2026-12-29", 15.8), ("2026-12-30", 15.5), ("2026-12-31", 15.2)]
        vix3m_s = [(d, 19.0) for d, _ in vix_s]
        cta_rows = [
            {"ticker": "SPY", "label": "S&P 500", "pos": {"Price": "600.00", "Change": "-0.80%", "SMA20": "+0.5%", "SMA50": "+1.0%", "SMA200": "+4.0%", "Perf Month": "+1.0%"}, "metrics": mp.compute_cta_metrics({"Price": "600.00", "Change": "-0.80%", "SMA20": "+0.5%", "SMA50": "+1.0%", "SMA200": "+4.0%", "Perf Month": "+1.0%"})},
            {"ticker": "QQQ", "label": "Nasdaq-100", "pos": {"Price": "520.00", "Change": "-1.20%", "SMA20": "+0.2%", "SMA50": "+0.5%", "SMA200": "+3.0%", "Perf Week": "-1.5%", "Perf Month": "-0.5%"}, "metrics": mp.compute_cta_metrics({"Price": "520.00", "Change": "-1.20%", "SMA20": "+0.2%", "SMA50": "+0.5%", "SMA200": "+3.0%", "Perf Week": "-1.5%", "Perf Month": "-0.5%"})},
        ]
        factor_rows = [
            {"ticker": "RSP", "label": "Equal-Weight S&P", "role": "Breadth", "pos": {"Price": "180.00", "Change": "-0.20%", "SMA50": "+1.5%", "SMA200": "+4.0%", "Perf Week": "+0.5%", "Perf Month": "+1.8%"}, "metrics": mp.compute_cta_metrics({"Price": "180.00", "Change": "-0.20%", "SMA50": "+1.5%", "SMA200": "+4.0%", "Perf Week": "+0.5%", "Perf Month": "+1.8%"})},
        ]
        sector_rows = [
            {"ticker": sym, "label": lbl, "group": grp, "pos": {"Price": "100.00", "Change": "+0.40%" if grp == "cyclical" else "+0.10%", "SMA50": "+1.5%", "SMA200": "+4.0%", "Perf Month": "+2.0%"}, "metrics": mp.compute_cta_metrics({"Price": "100.00", "Change": "+0.40%" if grp == "cyclical" else "+0.10%", "SMA50": "+1.5%", "SMA200": "+4.0%", "Perf Month": "+2.0%"})}
            for sym, lbl, grp in mp.SECTOR_ETFS
        ]
        igv_row = {"ticker": "IGV", "label": "Software (IGV)", "role": "AI Software", "pos": {"Price": "95.00", "Change": "-1.10%", "SMA50": "-2.0%", "SMA200": "-3.5%", "Perf Month": "-4.2%"}, "metrics": mp.compute_cta_metrics({"Price": "95.00", "Change": "-1.10%", "SMA50": "-2.0%", "SMA200": "-3.5%", "Perf Month": "-4.2%"})}
        md_free, hist_free = mp.build_markdown(
            vix_s, vix3m_s, cta_rows, [], dt.datetime(2026, 12, 31, 22, 30, tzinfo=dt.timezone.utc),
            vvix_series=[(d, 86.0) for d, _ in vix_s],
            skew_series=[(d, 138.0) for d, _ in vix_s],
            cor1m_series=[(d, 22.0) for d, _ in vix_s],
            cor3m_series=[(d, 24.0) for d, _ in vix_s],
            dspx_series=[(d, 30.0) for d, _ in vix_s],
            factor_rows=factor_rows,
            sector_rows=sector_rows,
            igv_row=igv_row,
        )
        self.assertEqual(len(hist_free), 78)
        self.assertEqual(hist_free["breadth_state"], "ROTATIONAL / NON-SYSTEMIC")
        self.assertEqual(hist_free["rsp_spy_1d"], "0.60")
        self.assertEqual(hist_free["cyc_def_1d"], "0.30")
        self.assertIn("#### 3.1 Market Internals: Rotational vs. Systemic Breadth, Kaufman Efficiency & Factor Containment", md_free)
        self.assertIn("Finviz spread fallback (Tauric OHLCV unset)", md_free)
        self.assertIn("Software Factor Proxy (`IGV`)", md_free)
        self.assertIn("Finviz (`11 SPDR Sectors & IGV`)", md_free)
        self.assertIn("Constituent-Level `-3σ` Tail Breadth", md_free)

        # 3. INV-MI-4: Under Tier 1 backwardation, Tier 4 constructive rotational_resilience is suppressed
        vix3m_inv = list(vix3m_s)
        vix3m_inv[-1] = ("2026-12-31", 14.0)
        md_t1, _ = mp.build_markdown(
            vix_s, vix3m_inv, cta_rows, [], dt.datetime(2026, 12, 31, 22, 30, tzinfo=dt.timezone.utc),
            vvix_series=[(d, 86.0) for d, _ in vix_s],
            skew_series=[(d, 138.0) for d, _ in vix_s],
            cor1m_series=[(d, 22.0) for d, _ in vix_s],
            cor3m_series=[(d, 24.0) for d, _ in vix_s],
            dspx_series=[(d, 30.0) for d, _ in vix_s],
            factor_rows=factor_rows,
            sector_rows=sector_rows,
            igv_row=igv_row,
        )
        self.assertIn("rotational_resilience", md_t1)
        self.assertIn("Tier 1 suppressed:", md_t1)


if __name__ == "__main__":
    unittest.main()
