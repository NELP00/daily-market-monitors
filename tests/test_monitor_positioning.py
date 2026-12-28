import datetime as dt
import tempfile
import unittest
from pathlib import Path

from scripts import monitor_positioning as mp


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
        self.assertEqual(len(matrix), 4)
        flat = next(r for r in matrix if "Flat" in r["scenario"])
        self.assertEqual(flat["delta_score"], 0)
        self.assertIn("Hold", flat["flow"])
        down_15 = next(r for r in matrix if "-1.5%" in r["scenario"])
        self.assertLess(down_15["weighted_delta"], -15)
        self.assertIn("SPY breaks 50D", down_15["flips"])
        self.assertIn("SPY breaks 200D", down_15["flips"])
        up_2 = next(r for r in matrix if "+2.0%" in r["scenario"])
        self.assertIn("QQQ reclaims 200D", up_2["flips"])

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
                {"name": "SPX + SPXW + SPXO PUT/CALL RATIO", "value": "0.82"},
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
        self.assertIn("Buyback Blackout Window", titles)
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
            "equity_pc": 0.85, "equity_pc_5d": 0.78, "spx_pc": 0.70, "vix_oi_cp": 1.4,
            "weighted_cta": 40, "eq_cta": 35, "shock_down15_delta": -5, "has_cliff": False,
            "vol_ctrl_flow": "MECHANICAL BUYING", "vol_ctrl_alloc": 85.0, "vol_ctrl_delta_5d": 5.5, "vol_ctrl_be": 0.90,
            "smh_sma200": 8.0, "mtum_sma200": 6.0, "sphb_splv_1w": 1.2, "rsp_spy_1m": 0.4,
            "es_cot_pct": 10.0, "rty_cot_pct": 40.0, "vix_cot_pct": 55.0, "jpy_lev_net": -15000,
            "spy_rel_vol": 1.05, "real_10y": 1.80, "orcl_cds": 120.0, "crwv_cds": 450.0,
            "move_spot": 80.0, "ccc_oas_bp": 650.0,
        }
        res_bull = mp.build_pm_positioning_scorecard(max_bull)
        self.assertEqual(res_bull["total"], mp.SCORECARD_MAX_SCORE)
        self.assertEqual(res_bull["max_score"], 12)
        self.assertEqual(res_bull["min_score"], -17)
        self.assertFalse(res_bull["forced_unwind"])
        self.assertEqual(res_bull["missing_signals"], [])
        self.assertIn("EXPAND GROSS", res_bull["call"])

        max_bear = {
            "vix_ratio": 1.05, "vix9d_ratio": 1.12, "vix1d": 32.0,
            "cor1m": 8.5, "disp_spread": 22.0, "vxn_spread": 8.0, "corr_pinch": True,
            "skew": 155.0, "vvix": 118.0,
            "equity_pc": 0.42, "equity_pc_5d": 0.45, "spx_pc": 0.85, "vix_oi_cp": 2.6,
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

        # Empty / all-None input never crashes and scores neutrally with missing-signal audit list
        res_empty = mp.build_pm_positioning_scorecard({})
        self.assertEqual(res_empty["total"], 0)
        self.assertIn("NEUTRAL / SELECTIVE", res_empty["call"])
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
        self.assertIn("DEFENSIVE / HEDGED", mp.build_pm_positioning_scorecard({**base_zero, "corr_pinch": True, "skew": 152.0})["call"])
        bear_minus_9 = {
            **base_zero,
            "vix_ratio": 0.96,           # -1 (no forced_unwind)
            "corr_pinch": True,          # -2
            "skew": 155.0, "vvix": 115.0,  # -2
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

        # No false CROWDED / AIR-POCKET when CFTC COT es_pct is missing
        r_no_cot, _ = mp.classify_positioning_regime(12.0, 0.82, 75, 120.0, None)
        self.assertNotEqual(r_no_cot, "CROWDED / AIR-POCKET")
        self.assertEqual(r_no_cot, "STOCK-PICKER GRIND")

        # Zero-percentile fidelity: es_pct = 0.0 qualifies for ASYMMETRIC LONG
        r_zero_es, _ = mp.classify_positioning_regime(15.0, 0.85, 25, 80.0, 0.0)
        self.assertEqual(r_zero_es, "ASYMMETRIC LONG")

        # All-None safety falls back cleanly
        r_none, _ = mp.classify_positioning_regime(None, None, 0, None, None)
        self.assertEqual(r_none, "STOCK-PICKER GRIND")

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
        s_froth = mp.summarize_cboe_options([{"date": "2026-12-24", "equity_pc": 0.45, "spx_pc": 0.80}])
        self.assertIn("call froth", s_froth["read"])
        s_cap = mp.summarize_cboe_options([{"date": "2026-12-24", "equity_pc": 0.85, "spx_pc": 0.70}])
        self.assertIn("capitulation", s_cap["read"])
        s_inst = mp.summarize_cboe_options([{"date": "2026-12-24", "equity_pc": 0.60, "spx_pc": 1.15}])
        self.assertIn("Heavy institutional", s_inst["read"])
        s_bal = mp.summarize_cboe_options([
            {"date": "2026-12-24", "equity_pc": 0.60, "spx_pc": 0.90},
            {"date": "2026-12-23", "equity_pc": 0.85, "spx_pc": 1.20},
        ])
        self.assertEqual(s_bal["date"], "2026-12-24")
        self.assertIn("Balanced", s_bal["read"])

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


if __name__ == "__main__":
    unittest.main()
