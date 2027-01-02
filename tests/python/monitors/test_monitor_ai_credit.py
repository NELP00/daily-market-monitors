import csv
import datetime as dt
import json
import os
import tempfile
import unittest
import urllib.error
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

import httpx

from scripts.monitors import monitor_ai_credit as mac


class TestMonitorAiCredit(unittest.TestCase):
    def test_classify_regime_trend_and_contagion(self):
        r1, _ = mac.classify_regime(356.5, 1154.4, orcl_1w=-7.0, crwv_1w=-39.8, hyp_5y_bp=54.4, orcl_5s10s=37.4)
        self.assertEqual(r1, "ELEVATED (TIGHTENING)")

        r2, _ = mac.classify_regime(360.0, 1180.0, orcl_1w=12.0, crwv_1w=40.0, hyp_5y_bp=58.0, orcl_5s10s=30.0)
        self.assertEqual(r2, "ELEVATED (WIDENING)")

        r3, _ = mac.classify_regime(340.0, 1100.0, hyp_5y_bp=92.0)
        self.assertEqual(r3, "HYPERSCALER CONTAGION")

        r4, _ = mac.classify_regime(350.0, 1100.0, orcl_5s10s=-5.0)
        self.assertEqual(r4, "ACUTE STRESS")

        r5, _ = mac.classify_regime(260.0, 880.0, hyp_5y_bp=48.0, orcl_5s10s=40.0)
        self.assertEqual(r5, "NORMALIZING")

    def test_trace_odd_lot_quality_detector(self):
        calm = {
            "2026-12-21": {"g_spread_bp": 60.0},
            "2026-12-22": {"g_spread_bp": 62.0},
            "2026-12-23": {"g_spread_bp": 59.0},
        }
        med, spike = mac.compute_trace_quality(calm, is_hy=False)
        self.assertAlmostEqual(med, 60.0)
        self.assertFalse(spike)

        noisy_ig = {
            "2026-12-21": {"g_spread_bp": 60.0},
            "2026-12-22": {"g_spread_bp": 61.0},
            "2026-12-23": {"g_spread_bp": 28.0},
        }
        _, spike_ig = mac.compute_trace_quality(noisy_ig, is_hy=False)
        self.assertTrue(spike_ig)

    def test_credit_equity_divergence_and_markdown_v2(self):
        div = mac.evaluate_credit_equity_divergence("CRWV", 33.9, 1154.4, 81.0, -39.8)
        self.assertIn("DIVERGENCE", div)

        def _mk_cds(spread: float, trades: int = 0):
            return {
                "daily": {"2026-12-23": {"date": "2026-12-23", "spread_bp": spread, "change_bp": 0.0, "trades": trades}},
                "sorted_dates": ["2026-12-23"],
                "latest": {"date": "2026-12-23", "spread_bp": spread, "change_bp": 0.0, "trades": trades},
            }

        series_map = {
            "ORCL": _mk_cds(356.5, 0),
            "CRWV": _mk_cds(1154.4, 1),
            "META": _mk_cds(106.0, 2),
            "GOOG": _mk_cds(84.0, 1),
            "AMZN": _mk_cds(83.0, 1),
            "MSFT": _mk_cds(43.5, 1),
            "F": _mk_cds(173.8, 0),
        }
        peers = [
            {"ticker": "CRWV", "name": "CoreWeave", "sector": "Neocloud", "spread_bp": 1154.4, "chg_1w": -39.8, "chg_1m": -178.0},
            {"ticker": "ORCL", "name": "Oracle", "sector": "AI Cloud / DB", "spread_bp": 356.5, "chg_1w": -7.0, "chg_1m": -4.7},
        ]
        bond_data = {
            "latest_date": "2026-12-23",
            "ust_latest_date": "2026-12-24",
            "all_dates": ["2026-12-23"],
            "bonds_5y": {
                "CRWV": {"name": "CoreWeave", "rating": "B1 / B", "label": "9.75% Oct '31", "note": "144A", "latest": {"date": "2026-12-23", "price": 81.0, "ytm_pct": 15.52, "g_spread_bp": 1065.1}, "chg_1w": -87.2, "med_3d_bp": 1065.1, "odd_lot_flag": False, "daily": {"2026-12-23": {"g_spread_bp": 1065.1}}},
                "ORCL": {"name": "Oracle", "rating": "Baa2 / BBB-", "label": "7.45% Nov '31", "note": "Sr Unsec", "latest": {"date": "2026-12-23", "price": 97.75, "ytm_pct": 8.01, "g_spread_bp": 314.1}, "chg_1w": -27.1, "med_3d_bp": 308.1, "odd_lot_flag": False, "daily": {"2026-12-23": {"g_spread_bp": 314.1}}},
                "META": {"name": "Meta", "rating": "Aa3 / AA-", "label": "5.85% Nov '31", "note": "", "latest": {"date": "2026-12-23", "price": 100.73, "ytm_pct": 5.67, "g_spread_bp": 80.1}, "chg_1w": -14.1, "med_3d_bp": 75.1, "odd_lot_flag": False, "daily": {"2026-12-23": {"g_spread_bp": 80.1}}},
                "AMZN": {"name": "Amazon", "rating": "A1 / AA", "label": "4.80% Jul '31", "note": "", "latest": {"date": "2026-12-23", "price": 97.37, "ytm_pct": 5.46, "g_spread_bp": 59.2}, "chg_1w": 8.6, "med_3d_bp": 60.2, "odd_lot_flag": False, "daily": {"2026-12-23": {"g_spread_bp": 59.2}}},
                "GOOG": {"name": "Alphabet", "rating": "Aa2 / AA+", "label": "4.875% Aug '31", "note": "", "latest": {"date": "2026-12-23", "price": 98.1, "ytm_pct": 5.34, "g_spread_bp": 47.2}, "chg_1w": -2.3, "med_3d_bp": 49.2, "odd_lot_flag": False, "daily": {"2026-12-23": {"g_spread_bp": 47.2}}},
                "MSFT": {"name": "Microsoft", "rating": "Aaa / AAA", "label": "5.20% Nov '31", "note": "", "latest": {"date": "2026-12-23", "price": 100.05, "ytm_pct": 5.18, "g_spread_bp": 31.1}, "chg_1w": -3.1, "med_3d_bp": 32.1, "odd_lot_flag": False, "daily": {"2026-12-23": {"g_spread_bp": 31.1}}},
            },
            "bonds_10y": {
                "ORCL": {"latest": {"date": "2026-12-23", "g_spread_bp": 351.5}},
            },
            "bonds_front": {
                "ORCL": {"label": "4.80% Aug '28", "note": "~2Y", "latest": {"date": "2026-12-23", "price": 96.98, "ytm_pct": 6.81, "g_spread_bp": 215.0}},
                "CRWV": {"label": "9.25% Jun '30", "note": "144A ~3.5Y", "latest": {"date": "2026-12-23", "price": 87.02, "ytm_pct": 14.14, "g_spread_bp": 940.0}},
            },
            "bonds_convert": {
                "CRWV_CV": {"label": "1.75% Dec '31 Conv", "latest": {"date": "2026-12-23", "price": 76.55, "ytm_pct": 7.52, "g_spread_bp": 270.0}},
            },
            "hyp_5y_daily": {"2026-12-23": {"g_spread_bp": 54.4}},
            "hyp_5y_latest": {"date": "2026-12-23", "g_spread_bp": 54.4, "ytm_pct": 5.41},
            "hyp_10y_latest": {"date": "2026-12-23", "g_spread_bp": 87.4},
            "hyp_5y_chg_1w": -2.7,
        }
        proxies = {
            "CRWV": {"price": "57.05", "perf1w": "10.54%", "perf4w": "33.90%", "perfYtd": "-20.33%", "sma200": "-10.0%"},
            "OWL": {"price": "9.60", "perf1w": "7.14%", "perf4w": "5.26%", "perfYtd": "-35.74%", "sma200": "-25.0%"},
            "BIZD": {"price": "12.24", "perf1w": "4.17%", "perf4w": "0.25%", "perfYtd": "-13.68%", "sma200": "-8.0%"},
        }
        md = mac.build_markdown(series_map, peers, bond_data, [], "https://example.com/chart.svg", market_proxies=proxies)
        self.assertIn("**Stress Regime: `ELEVATED (TIGHTENING)`**", md)
        self.assertIn("Ford (`F` — Non-AI BBB-/BB+)", md)
        self.assertIn("Front-End Maturity Wall", md)
        self.assertIn("CRWV` Convertible", md)
        self.assertIn("Credit-vs-Equity Divergence", md)
        self.assertIn("DIVERGENCE", md)
        self.assertIn("### Feed Provenance & Health", md)
        self.assertIn("Coverage Boundary — What Free Public Data Cannot Observe", md)

    def test_tauric_credit_oas_ladder_and_issuer_theses(self):
        oas_payload = {
            "data": [
                {"label": "AAA", "latest": {"value": 0.47, "period": {"end": "2026-12-23"}}},
                {"label": "AA", "latest": {"value": 0.68, "period": {"end": "2026-12-23"}}},
                {"label": "A", "latest": {"value": 0.80, "period": {"end": "2026-12-23"}}},
                {"label": "BBB", "latest": {"value": 1.21, "period": {"end": "2026-12-23"}}},
                {"label": "BB", "latest": {"value": 2.08, "period": {"end": "2026-12-23"}}},
                {"label": "B", "latest": {"value": 3.96, "period": {"end": "2026-12-23"}}},
                {"label": "CCC", "latest": {"value": 13.32, "period": {"end": "2026-12-23"}}},
            ]
        }
        parsed_oas = mac.parse_tauric_credit_spreads(oas_payload)
        self.assertEqual(parsed_oas["date"], "2026-12-23")
        self.assertAlmostEqual(parsed_oas["tiers_bp"]["BBB"], 121.0)
        self.assertAlmostEqual(parsed_oas["tiers_bp"]["B"], 396.0)
        self.assertAlmostEqual(parsed_oas["tiers_bp"]["CCC"], 1332.0)
        self.assertAlmostEqual(parsed_oas["ccc_bb_bp"], 1124.0)

        thesis_payload = {
            "generated_at": "2026-12-28T06:00:00Z",
            "content": {
                "narrative": "CoreWeave remains levered to GPU-backed project debt and high-coupon HoldCo notes.",
                "risks": ["Refinancing wall on high-coupon notes if AI GPU utilization softens."],
                "catalysts": ["Next quarterly backlog & CapEx funding update."],
                "drivers": ["Hyperscaler compute commitments."],
            },
        }
        parsed_th = mac.parse_tauric_credit_thesis(thesis_payload)
        self.assertIn("GPU-backed project debt", parsed_th["narrative"])
        self.assertEqual(len(parsed_th["risks"]), 1)
        self.assertEqual(len(parsed_th["catalysts"]), 1)

        with self.assertRaises(ValueError):
            mac.parse_tauric_credit_spreads({"data": []})
        with self.assertRaises(ValueError):
            mac.parse_tauric_credit_thesis({"content": {}})

        # Unset key degrades cleanly with non-retryable provenance
        states = {}
        self.assertIsNone(mac.fetch_tauric_credit_spreads("", feed_states=states))
        self.assertIsNone(mac.fetch_tauric_credit_thesis("CRWV", "", feed_states=states))
        self.assertIsNone(mac.fetch_tauric_credit_thesis("ORCL", "", feed_states=states))
        for k in ("tauric_credit_oas", "tauric_thesis_crwv", "tauric_thesis_orcl"):
            self.assertEqual(states[k]["status"], "unavailable")
            self.assertFalse(states[k]["retryable"])

        def _mk_cds(spread: float):
            return {
                "daily": {"2026-12-23": {"date": "2026-12-23", "spread_bp": spread, "change_bp": 0.0, "trades": 1}},
                "sorted_dates": ["2026-12-23"],
                "latest": {"date": "2026-12-23", "spread_bp": spread, "change_bp": 0.0, "trades": 1},
            }

        series_map = {
            "ORCL": _mk_cds(356.5),
            "CRWV": _mk_cds(1154.4),
            "META": _mk_cds(106.0),
            "GOOG": _mk_cds(84.0),
            "AMZN": _mk_cds(83.0),
            "MSFT": _mk_cds(43.5),
            "F": _mk_cds(173.8),
        }
        md = mac.build_markdown(
            series_map,
            [],
            None,
            [],
            "",
            tauric_credit=parsed_oas,
            tauric_theses={"CRWV": parsed_th},
        )
        self.assertIn("### Broad Corporate OAS Ladder & AI Credit Premium (Tauric)", md)
        self.assertIn("US Corp OAS (`2026-12-23`)", md)
        self.assertIn("+235.5 bp", md)  # ORCL 356.5 - BBB 121.0
        self.assertIn("+758.4 bp", md)  # CRWV 1154.4 - B 396.0
        self.assertIn("-177.6 bp", md)  # CRWV 1154.4 - CCC 1332.0
        self.assertIn("### Tauric Credit & Financing Risk Radar (`CRWV` & `ORCL`)", md)
        self.assertIn("Refinancing wall on high-coupon notes", md)
        self.assertIn("Tauric (`Corporate OAS Ladder`) | `OK` | 2026-12-23", md)
        self.assertIn("Tauric (`CRWV Thesis`) | `OK` | 2026-12-28", md)

    def test_wave1_config_resilient_fetch_provenance_csv_and_svg(self):
        # 1. Dynamic env config & deterministic US market date (06:30 HKT = 22:30 UTC -> same US session date)
        with mock.patch.dict(os.environ, {"TAURIC_API_KEY": "live-key-test", "SEC_USER_AGENT": "TestDesk/2.0 (a@b.com)"}, clear=False):
            cfg = mac.config_from_env()
            self.assertEqual(cfg.tauric_api_key, "live-key-test")
            self.assertEqual(cfg.sec_user_agent, "TestDesk/2.0 (a@b.com)")
        cfg_override = mac.config_from_env(tauric_api_key="")
        self.assertEqual(cfg_override.tauric_api_key, "")
        self.assertEqual(mac.us_market_date(dt.datetime(2026, 12, 28, 22, 30, tzinfo=dt.timezone.utc)), dt.date(2026, 12, 28))
        self.assertEqual(mac.us_market_date(dt.datetime(2026, 12, 29, 2, 0, tzinfo=dt.timezone.utc)), dt.date(2026, 12, 28))

        # 2. Resilient per-issuer Gloom CDS fetch (no single-issuer crash; records HTTP reason + 0-trade degradation)
        def _fake_fetch(tkr: str):
            if tkr == "ORCL":
                raise urllib.error.HTTPError("https://gloom.sh/credit/oracle-cds", 503, "Service Unavailable", {}, None)
            if tkr == "CRWV":
                return {
                    "ticker": "CRWV",
                    "url": mac.GLOOM_URLS["CRWV"],
                    "daily": {"2026-12-28": {"date": "2026-12-28", "spread_bp": 1150.0, "change_bp": -5.0, "trades": 0}},
                    "sorted_dates": ["2026-12-28"],
                    "latest": {"date": "2026-12-28", "spread_bp": 1150.0, "change_bp": -5.0, "trades": 0},
                    "peers": [],
                }
            return {
                "ticker": tkr,
                "url": mac.GLOOM_URLS[tkr],
                "daily": {"2026-12-28": {"date": "2026-12-28", "spread_bp": 90.0, "change_bp": 0.0, "trades": 2}},
                "sorted_dates": ["2026-12-28"],
                "latest": {"date": "2026-12-28", "spread_bp": 90.0, "change_bp": 0.0, "trades": 2},
                "peers": [],
            }

        states = {}
        with mock.patch.object(mac, "fetch_gloom_cds", side_effect=_fake_fetch):
            smap = mac.fetch_all_gloom_cds(("ORCL", "CRWV", "F"), feed_states=states, pace_sec=0.0)
        self.assertIsNone(smap["ORCL"]["latest"])
        self.assertEqual(smap["ORCL"]["error"], "http_503")
        self.assertAlmostEqual(smap["CRWV"]["latest"]["spread_bp"], 1150.0)
        self.assertEqual(states["gloom_cds"]["status"], "degraded")
        self.assertTrue(states["gloom_cds"]["retryable"])
        self.assertIn("http_503", states["gloom_cds"]["reason"])
        self.assertIn("0-trade dealer mark (CRWV)", states["gloom_cds"]["reason"])

        # 3. Backward-compatible 38-col CSV (legacy 26 columns preserved in exact positions)
        legacy_26 = [
            "date", "orcl_5y_bp", "crwv_5y_bp", "sftby_5y_bp", "nvda_5y_bp", "avgo_5y_bp",
            "meta_5y_bp", "goog_5y_bp", "msft_5y_bp", "amzn_5y_bp",
            "crwv_bond_5y_bp", "orcl_bond_5y_bp", "meta_bond_5y_bp", "amzn_bond_5y_bp",
            "goog_bond_5y_bp", "msft_bond_5y_bp", "hyperscaler_bond_5y_bp",
            "orcl_bond_10y_bp", "meta_bond_10y_bp", "amzn_bond_10y_bp",
            "goog_bond_10y_bp", "msft_bond_10y_bp", "hyperscaler_bond_10y_bp",
            "ford_5y_bp", "orcl_bond_2y_bp", "crwv_bond_3y_bp",
        ]
        self.assertEqual(mac.HISTORY_FIELDS[:26], legacy_26)
        v3_cols_27_38 = [
            "crwv_bond_5y_px", "orcl_bond_5y_px", "crwv_conv_px",
            "orcl_5s10s_bp", "crwv_excess_basis_bp", "orcl_ford_prem_bp",
            "tauric_bbb_oas_bp", "tauric_b_oas_bp", "tauric_ccc_oas_bp",
            "stress_regime", "credit_stress_score", "desk_directive",
        ]
        self.assertEqual(mac.HISTORY_FIELDS[:38], legacy_26 + v3_cols_27_38)
        self.assertEqual(len(mac.HISTORY_FIELDS), 47)
        self.assertEqual(mac.HISTORY_FIELDS[-1], "transmission_stage")

        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "hist.csv"
            with csv_path.open("w", encoding="utf-8", newline="") as f:
                w = csv.DictWriter(f, fieldnames=legacy_26)
                w.writeheader()
                w.writerow({"date": "2026-12-23", "orcl_5y_bp": "356.5", "crwv_5y_bp": "1154.4", "ford_5y_bp": "173.8"})
            loaded = mac.load_history(csv_path)
            self.assertEqual(loaded["2026-12-23"]["orcl_5y_bp"], "356.5")
            self.assertEqual(loaded["2026-12-23"]["credit_stress_score"], "")
            loaded["2026-12-23"]["orcl_ford_prem_bp"] = "182.7"
            ordered = mac.save_history(csv_path, loaded)
            self.assertEqual(len(ordered), 1)
            reloaded = mac.load_history(csv_path)
            self.assertEqual(reloaded["2026-12-23"]["orcl_ford_prem_bp"], "182.7")

            # 4. SVG chart: Ford benchmark + 300/400 guides + valid XML, and bond-only compact mode
            svg_dual = Path(tmpdir) / "dual.svg"
            dual_rows = [
                {"date": "2026-12-22", "orcl_5y_bp": "350.0", "crwv_5y_bp": "1160.0", "ford_5y_bp": "172.0", "orcl_bond_5y_bp": "310.0", "crwv_bond_5y_bp": "1070.0", "hyperscaler_bond_5y_bp": "55.0"},
                {"date": "2026-12-23", "orcl_5y_bp": "356.5", "crwv_5y_bp": "1154.4", "ford_5y_bp": "173.8", "orcl_bond_5y_bp": "314.1", "crwv_bond_5y_bp": "1065.1", "hyperscaler_bond_5y_bp": "54.4"},
            ]
            mac.generate_svg_chart(dual_rows, svg_dual)
            dual_txt = svg_dual.read_text(encoding="utf-8")
            ET.fromstring(dual_txt)
            self.assertIn("FORD", dual_txt)
            self.assertIn("ORCL 300bp Elevated", dual_txt)
            self.assertIn("ORCL 400bp Stress", dual_txt)
            self.assertIn('height="770"', dual_txt)

            svg_bond_only = Path(tmpdir) / "bond_only.svg"
            bond_only_rows = [
                {"date": "2026-12-22", "orcl_bond_5y_bp": "310.0", "crwv_bond_5y_bp": "1070.0", "hyperscaler_bond_5y_bp": "55.0"},
                {"date": "2026-12-23", "orcl_bond_5y_bp": "314.1", "crwv_bond_5y_bp": "1065.1", "hyperscaler_bond_5y_bp": "54.4"},
            ]
            mac.generate_svg_chart(bond_only_rows, svg_bond_only)
            bond_txt = svg_bond_only.read_text(encoding="utf-8")
            ET.fromstring(bond_txt)
            self.assertIn('height="405"', bond_txt)
            self.assertIn("5-Year Cash Corporate Bond G-Spread", bond_txt)

        # 5. Deterministic HKT heading from now_utc
        fixed_utc = dt.datetime(2026, 12, 28, 22, 30, tzinfo=dt.timezone.utc)
        md = mac.build_markdown({}, [], None, [], "", now_utc=fixed_utc, config=cfg_override)
        self.assertIn("## AI Credit Stress Daily Monitor — 2026-12-29 06:30 HKT", md)
        self.assertIn("Generated at 2026-12-28 22:30 UTC", md)

    def test_wave1_cross_monitor_fedwatch_gpu_coherence_and_ttl(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            fw_path = Path(tmpdir) / "fedwatch-history.csv"
            gpu_path = Path(tmpdir) / "gpu-rent-history.csv"

            # Fresh rows (<= 7d): 1W UST jump + real_10y >= 2.50% -> real_rate_squeeze; GPU H100 drop <= -8% -> collateral_impairment
            fw_path.write_text(
                "date,effr,sofr,us2y,us5y,us10y,real_10y,be_10y,regime\n"
                "2026-12-21,3.64,3.65,3.70,3.95,4.35,2.20,2.15,HIGHER_FOR_LONGER\n"
                "2026-12-28,3.64,3.66,3.85,4.15,4.60,2.55,2.05,REFLATION_PRESSURE\n",
                encoding="utf-8",
            )
            gpu_path.write_text(
                "date,settle_h100,settle_b200,settle_b300,coreweave_h100,coreweave_b200,nebius_h100,nebius_b200\n"
                "2026-12-01,2.20,3.10,4.50,4.25,8.60,2.95,5.50\n"
                "2026-12-28,1.98,2.95,4.40,4.25,8.60,2.95,5.50\n",
                encoding="utf-8",
            )
            states = {}
            ctx = mac.load_upstream_macro_context(
                fw_path,
                gpu_path,
                ref_date=dt.date(2026, 12, 28),
                feed_states=states,
            )
            self.assertFalse(ctx["fedwatch"]["_meta"]["stale"])
            self.assertAlmostEqual(ctx["fedwatch"]["us5y_1w_bp"], 20.0)
            self.assertAlmostEqual(ctx["fedwatch"]["us10y_1w_bp"], 25.0)
            self.assertTrue(ctx["fedwatch"]["real_rate_squeeze"])
            self.assertEqual(states["fedwatch_csv"]["status"], "ok")

            self.assertFalse(ctx["gpu"]["_meta"]["stale"])
            self.assertAlmostEqual(ctx["gpu"]["settle_h100_drift_pct"], -10.0)
            self.assertTrue(ctx["gpu"]["collateral_impairment"])
            self.assertGreater(ctx["gpu"]["crwv_h100_prem_pct"], 100.0)
            self.assertEqual(states["gpu_rent_csv"]["status"], "ok")

            md_fresh = mac.build_markdown({}, [], None, [], "", upstream_context=ctx, feed_states=states)
            self.assertIn("### Cross-Monitor Macro & Collateral Backdrop", md_fresh)
            self.assertIn("REAL-RATE REFI SQUEEZE", md_fresh)
            self.assertIn("COLLATERAL IMPAIRMENT RISK", md_fresh)

            # Stale rows (> 7d): excluded from active values & degraded in provenance
            stale_states = {}
            ctx_stale = mac.load_upstream_macro_context(
                fw_path,
                gpu_path,
                ref_date=dt.date(2027, 1, 12),
                feed_states=stale_states,
            )
            self.assertTrue(ctx_stale["fedwatch"]["_meta"]["stale"])
            self.assertNotIn("us10y", ctx_stale["fedwatch"])
            self.assertTrue(ctx_stale["gpu"]["_meta"]["stale"])
            self.assertNotIn("settle_h100", ctx_stale["gpu"])
            self.assertEqual(stale_states["fedwatch_csv"]["status"], "degraded")
            self.assertEqual(stale_states["gpu_rent_csv"]["status"], "degraded")
            md_stale = mac.build_markdown({}, [], None, [], "", upstream_context=ctx_stale, feed_states=stale_states)
            self.assertIn("Stale (>7d, last 2026-12-28) — excluded from active score", md_stale)

    def test_wave2_cds_series_math_upfront_and_liquidity_gating(self):
        # 1. Deterministic 1D/1W/1M/60D percentile from daily + historical CSV (even with empty peers list)
        base = dt.date(2026, 11, 20)
        hist_series = {}
        for i in range(35):
            d = (base + dt.timedelta(days=i)).isoformat()
            hist_series[d] = 150.0 + i * 1.0  # 150 .. 184
        # Live Gloom has latest 3 sessions pushing to 190.0 (100th percentile!)
        daily_f = {
            "2026-12-26": {"date": "2026-12-26", "spread_bp": 185.0, "change_bp": 1.0, "trades": 0},
            "2026-12-27": {"date": "2026-12-27", "spread_bp": 187.0, "change_bp": 2.0, "trades": 0},
            "2026-12-28": {"date": "2026-12-28", "spread_bp": 190.0, "change_bp": 3.0, "trades": 0},
        }
        ds_f = {"daily": daily_f, "sorted_dates": sorted(daily_f.keys()), "latest": daily_f["2026-12-28"]}
        m_f = mac.compute_cds_series_metrics(ds_f, history_series=hist_series, peer_fallback={})
        self.assertAlmostEqual(m_f["chg_1d"], 3.0)
        self.assertAlmostEqual(m_f["chg_1w"], 9.0)  # 2026-12-21 was day 31 -> 181.0 -> +9.0
        self.assertAlmostEqual(m_f["chg_1m"], 32.0)  # 2026-11-28 was day 8 -> 158.0 -> +32.0
        self.assertAlmostEqual(m_f["pct_60d"], 100.0)
        self.assertEqual(m_f["liquidity_tier"], "ILLIQUID")
        self.assertTrue(m_f["is_dealer_mark"])
        self.assertIsNone(m_f["upfront_500c_pts"])

        # 2. Liquidity tiers (LIQUID vs THIN) and ISDA 500c HY upfront points
        ds_liquid = {
            "daily": {
                "2026-12-24": {"date": "2026-12-24", "spread_bp": 1180.0, "change_bp": 0.0, "trades": 6},
                "2026-12-28": {"date": "2026-12-28", "spread_bp": 1154.4, "change_bp": -25.6, "trades": 5},
            },
            "sorted_dates": ["2026-12-24", "2026-12-28"],
            "latest": {"date": "2026-12-28", "spread_bp": 1154.4, "change_bp": -25.6, "trades": 5},
        }
        m_c = mac.compute_cds_series_metrics(ds_liquid)
        self.assertEqual(m_c["liquidity_tier"], "LIQUID")
        self.assertFalse(m_c["is_dealer_mark"])
        self.assertIsNotNone(m_c["upfront_500c_pts"])
        self.assertGreater(m_c["upfront_500c_pts"], 15.0)
        self.assertLess(m_c["upfront_500c_pts"], 30.0)
        self.assertIsNone(mac.implied_hy_upfront_points(450.0))
        self.assertGreater(mac.implied_hy_upfront_points(1500.0), mac.implied_hy_upfront_points(900.0))

        # 3. Markdown renders upfront points, 60D pctl, ORCL-Ford & CRWV-ORCL decomposition, and preserves web regex columns
        series_map = {
            "ORCL": {
                "daily": {
                    "2026-12-21": {"date": "2026-12-21", "spread_bp": 363.5, "change_bp": 0.0, "trades": 2},
                    "2026-12-28": {"date": "2026-12-28", "spread_bp": 356.5, "change_bp": -2.0, "trades": 2},
                },
                "sorted_dates": ["2026-12-21", "2026-12-28"],
                "latest": {"date": "2026-12-28", "spread_bp": 356.5, "change_bp": -2.0, "trades": 2},
            },
            "CRWV": ds_liquid,
            "F": ds_f,
        }
        md = mac.build_markdown(series_map, [], None, [], "", history_rows=[{"date": d, "ford_5y_bp": str(v)} for d, v in hist_series.items()])
        self.assertIn("`ORCL − Ford` **+166.5 bp**", md)
        self.assertIn("`CRWV − ORCL` **+797.9 bp**", md)
        self.assertIn("pts upf)", md)
        self.assertIn("(100%ile)", md)
        self.assertIn("LIQUID", md)
        self.assertIn("ILLIQUID", md)
        # Verify web/server.js regex still parses Oracle and CoreWeave from updated barometer table
        self.assertRegex(md, r"\|\s*\*\*Oracle\s*\(`ORCL`\)\*\*\s*\|\s*\*\*356\.5 bp\*\*\|?[^|]*\|[^|]*\|\s*\*\*-7\.0 bp\*\*")
        self.assertRegex(md, r"\|\s*\*\*CoreWeave\s*\(`CRWV`\)\*\*\s*\|\s*\*\*1,154\.4 bp\*\*\|?[^|]*\|[^|]*\|\s*\*\*([+-]?[\d.,]+\s*bp|—)\*\*")

    def test_wave2_trace_all_tenor_winsorize_basis_date_align_and_convert(self):
        # 1. All-tenor odd-lot spike on ORCL 10Y (plummets from 350 -> 280 -> raw 5s10s would falsely invert -34bp!)
        # Winsorized effective spread restores 350 bp -> 5s10s stays +36 bp -> regime stays ELEVATED, NOT ACUTE STRESS
        orcl_5y = mac.annotate_bond_hygiene(
            {
                "ticker": "ORCL", "name": "Oracle", "rating": "Baa2 / BBB-", "label": "7.45% Nov '31", "note": "Sr Unsec",
                "maturity": "2031-11-04",
                "daily": {
                    "2026-12-21": {"date": "2026-12-21", "price": 97.5, "ytm_pct": 8.0, "g_spread_bp": 312.0},
                    "2026-12-22": {"date": "2026-12-22", "price": 97.6, "ytm_pct": 8.0, "g_spread_bp": 315.0},
                    "2026-12-23": {"date": "2026-12-23", "price": 97.75, "ytm_pct": 8.01, "g_spread_bp": 314.0},
                },
                "latest": {"date": "2026-12-23", "price": 97.75, "ytm_pct": 8.01, "g_spread_bp": 314.0},
                "chg_1w": -10.0,
            },
            ref_date=dt.date(2026, 12, 23),
            is_hy=False,
        )
        orcl_10y = mac.annotate_bond_hygiene(
            {
                "ticker": "ORCL", "name": "Oracle", "label": "8.00% Feb '37", "maturity": "2037-02-04",
                "daily": {
                    "2026-12-21": {"date": "2026-12-21", "price": 99.0, "ytm_pct": 8.1, "g_spread_bp": 350.0},
                    "2026-12-22": {"date": "2026-12-22", "price": 99.1, "ytm_pct": 8.1, "g_spread_bp": 352.0},
                    "2026-12-23": {"date": "2026-12-23", "price": 103.5, "ytm_pct": 7.4, "g_spread_bp": 280.0},  # retail odd-lot!
                },
                "latest": {"date": "2026-12-23", "price": 103.5, "ytm_pct": 7.4, "g_spread_bp": 280.0},
            },
            ref_date=dt.date(2026, 12, 23),
            is_hy=False,
        )
        self.assertTrue(orcl_10y["odd_lot_flag"])
        self.assertAlmostEqual(orcl_10y["med_3d_bp"], 350.0)
        self.assertAlmostEqual(mac.bond_effective_spread(orcl_10y), 350.0)

        # 2. Stale (>5d) and short-tenor (<1.5Y) guards
        stale_short = mac.annotate_bond_hygiene(
            {
                "ticker": "ORCL", "name": "Oracle", "label": "4.80% Aug '28", "note": "~2Y", "maturity": "2028-02-01",
                "daily": {"2026-12-10": {"date": "2026-12-10", "price": 97.0, "ytm_pct": 6.8, "g_spread_bp": 215.0}},
                "latest": {"date": "2026-12-10", "price": 97.0, "ytm_pct": 6.8, "g_spread_bp": 215.0},
            },
            ref_date=dt.date(2026, 12, 23),
            is_hy=False,
        )
        self.assertTrue(stale_short["stale_bond"])
        self.assertTrue(stale_short["short_tenor_flag"])

        # 3. Strict CDS-bond date alignment: <= 2d allowed, > 2d suppressed (returns None)
        smap = {
            "ORCL": {
                "daily": {"2026-12-23": {"date": "2026-12-23", "spread_bp": 356.5, "change_bp": 0.0, "trades": 2}},
                "sorted_dates": ["2026-12-23"],
                "latest": {"date": "2026-12-23", "spread_bp": 356.5, "change_bp": 0.0, "trades": 2},
            },
            "CRWV": {
                "daily": {"2026-12-15": {"date": "2026-12-15", "spread_bp": 1154.4, "change_bp": 0.0, "trades": 2}},
                "sorted_dates": ["2026-12-15"],
                "latest": {"date": "2026-12-15", "spread_bp": 1154.4, "change_bp": 0.0, "trades": 2},
            },
        }
        sp_ok, d_ok, lag_ok = mac._lookup_cds_for_date_strict(smap, "ORCL", "2026-12-24", max_lag_days=2)
        self.assertAlmostEqual(sp_ok, 356.5)
        self.assertEqual(d_ok, "2026-12-23")
        self.assertEqual(lag_ok, 1)
        sp_miss, _dm, lag_miss = mac._lookup_cds_for_date_strict(smap, "CRWV", "2026-12-23", max_lag_days=2)
        self.assertIsNone(sp_miss)
        self.assertEqual(lag_miss, 8)

        # 4. Full markdown check: Winsorized 5s10s prevents false ACUTE STRESS, mismatched CRWV basis suppressed, convert shows Option-adj*
        crwv_5y = mac.annotate_bond_hygiene(
            {
                "ticker": "CRWV", "name": "CoreWeave", "rating": "B1 / B", "label": "9.75% Oct '31", "note": "144A",
                "maturity": "2031-10-01",
                "daily": {"2026-12-23": {"date": "2026-12-23", "price": 81.0, "ytm_pct": 15.52, "g_spread_bp": 1065.1}},
                "latest": {"date": "2026-12-23", "price": 81.0, "ytm_pct": 15.52, "g_spread_bp": 1065.1},
            },
            ref_date=dt.date(2026, 12, 23),
            is_hy=True,
        )
        bond_data = {
            "latest_date": "2026-12-23",
            "ust_latest_date": "2026-12-23",
            "all_dates": ["2026-12-23"],
            "bonds_5y": {"ORCL": orcl_5y, "CRWV": crwv_5y},
            "bonds_10y": {"ORCL": orcl_10y},
            "bonds_front": {"ORCL": stale_short},
            "bonds_convert": {
                "CRWV_CV": {
                    "label": "1.75% Dec '31 Conv",
                    "latest": {"date": "2026-12-23", "price": 76.55, "ytm_pct": 7.52, "g_spread_bp": 270.0},
                }
            },
            "hyp_5y_latest": {"date": "2026-12-23", "g_spread_bp": 54.4, "ytm_pct": 5.41},
            "hyp_10y_latest": {"date": "2026-12-23", "g_spread_bp": 87.4},
            "hyp_5y_daily": {"2026-12-23": {"g_spread_bp": 54.4}},
        }
        md = mac.build_markdown(smap, [], bond_data, [], "")
        self.assertNotIn("ACUTE STRESS", md)
        self.assertIn("**Stress Regime: `ELEVATED`**", md)
        self.assertIn("+36.0 bp", md)  # Winsorized ORCL 5s10s = 350.0 - 314.0
        self.assertIn("280.0 bp (350) ⚠️", md)
        self.assertIn("[STALE 13d]", md)
        self.assertIn("[ROLL <1.5Y]", md)
        self.assertIn("CRWV(8d)", md)
        self.assertIn("Option-adj*", md)
        self.assertIn("-4.45 pts vs 9.75% straight", md)

    def test_wave3_equity_spv_sec_debt_tauric_staleness_and_news(self):
        # 1. CRWV short-squeeze verification vs plain divergence
        sq = mac.evaluate_credit_equity_divergence("CRWV", 33.9, 1154.4, 81.0, -39.8, short_float=28.4, rel_vol=2.1)
        self.assertIn("SHORT-SQUEEZE DIVERGENCE", sq)
        self.assertIn("SI `28.4%`", sq)
        self.assertIn("RV 2.1x", sq)
        no_sq = mac.evaluate_credit_equity_divergence("CRWV", 33.9, 1154.4, 81.0, -39.8, short_float=6.2)
        self.assertNotIn("SHORT-SQUEEZE", no_sq)
        self.assertIn("**DIVERGENCE:**", no_sq)

        # 2. SEC EDGAR debt/financing parser (filters 8-K 2.03/2.04/1.01 and 424B5 within 30d; drops stale & non-debt forms)
        sec_payload = {
            "filings": {
                "recent": {
                    "form": ["8-K", "424B5", "8-K", "4", "424B2"],
                    "filingDate": ["2026-12-20", "2026-12-15", "2026-12-18", "2026-12-22", "2026-10-01"],
                    "accessionNumber": [
                        "0001193125-26-000101",
                        "0001193125-26-000102",
                        "0001193125-26-000103",
                        "0001193125-26-000104",
                        "0001193125-26-000105",
                    ],
                    "items": [["2.03", "9.01"], [], ["5.02"], [], []],
                    "primaryDocDescription": ["8-K", "Senior Notes Supplement", "Director Change", "Form 4", "Old Notes"],
                }
            }
        }
        filings = mac.parse_sec_debt_filings(
            "ORCL", "Oracle", "0001341439", sec_payload, ref_date=dt.date(2026, 12, 28), window_days=30
        )
        self.assertEqual(len(filings), 2)
        self.assertEqual(filings[0]["form"], "8-K")
        self.assertEqual(filings[0]["severity"], "HIGH")
        self.assertTrue(filings[0]["is_supply_or_distress"])
        self.assertEqual(filings[1]["form"], "424B5")
        self.assertIn("sec.gov/Archives/edgar/data/1341439/", filings[0]["url"])

        # 3. Tauric OAS (>7d) and Thesis (>30d) staleness guards
        old_oas = {"data": [{"label": "BBB", "latest": {"value": 1.25, "period": {"end": "2026-12-10"}}}]}
        old_th = {"generated_at": "2026-11-01T00:00:00Z", "content": {"narrative": "Old thesis", "risks": ["Refi risk"]}}
        states = {}
        with mock.patch.object(mac, "tauric_http_get", return_value=json.dumps(old_oas).encode("utf-8")):
            res_oas = mac.fetch_tauric_credit_spreads("k", ref_date=dt.date(2026, 12, 28), feed_states=states)
        self.assertTrue(res_oas["stale"])
        self.assertEqual(states["tauric_credit_oas"]["status"], "degraded")
        with mock.patch.object(mac, "tauric_http_get", return_value=json.dumps(old_th).encode("utf-8")):
            res_th = mac.fetch_tauric_credit_thesis("CRWV", "k", ref_date=dt.date(2026, 12, 28), feed_states=states)
        self.assertTrue(res_th["stale"])
        self.assertEqual(states["tauric_thesis_crwv"]["status"], "degraded")

        # 4. Credit news noise rejection, Jaccard deduplication & catalyst tags
        self.assertTrue(mac.is_credit_news_noise("Larry Ellison Net Worth Hits Record High", "Forbes"))
        self.assertFalse(mac.is_credit_news_noise("Moody's warns on Oracle AI data-center debt load", "Reuters"))
        self.assertEqual(mac.classify_credit_news_tag("Fitch reviews CoreWeave credit rating outlook"), "[RATING]")
        self.assertEqual(mac.classify_credit_news_tag("Blue Owl private credit AI SPV loan facility expands"), "[SPV / PRIVATE CREDIT]")
        self.assertEqual(mac.classify_credit_news_tag("Oracle prices $15 billion senior bond offering"), "[ISSUANCE]")

        rss_xml = """<rss><channel>
          <item><title>Larry Ellison Net Worth Surges - Forbes</title><link>https://x/1</link><source>Forbes</source></item>
          <item><title>Moody's warns on Oracle AI debt issuance - Reuters</title><link>https://x/2</link><source>Reuters</source></item>
          <item><title>Moody's warns on Oracle AI debt issuance today - Yahoo</title><link>https://x/3</link><source>Yahoo</source></item>
          <item><title>Blue Owl private credit SPV pauses data center loan - Bloomberg</title><link>https://x/4</link><source>Bloomberg</source></item>
        </channel></rss>"""
        news_states = {}
        with mock.patch.object(mac, "http_get", return_value=rss_xml):
            news_items = mac.fetch_credit_news(limit=6, feed_states=news_states)
        self.assertEqual(len(news_items), 2)
        self.assertEqual(news_items[0]["tag"], "[RATING]")
        self.assertEqual(news_items[1]["tag"], "[SPV / PRIVATE CREDIT]")

        # 5. Dual YTD+200D guard on BIZD (-13.7% YTD even when sma200 is -1.5%) + dynamic NBIS/EQIX + SEC table + OAS WoW
        proxies = {
            "CRWV": {"price": "57.05", "perf1w": "10.5%", "perf4w": "33.9%", "perfYtd": "-20.3%", "sma200": "-10.0%", "shortInterestShare": "24.5%", "relativeVolume": "1.8"},
            "NBIS": {"price": "95.00", "perf1w": "5.0%", "perf4w": "22.0%", "perfYtd": "15.0%", "sma200": "12.0%", "shortInterestShare": "23.6%", "relativeVolume": "1.2"},
            "EQIX": {"price": "800.00", "perf1w": "-1.0%", "perf4w": "-4.0%", "perfYtd": "-11.5%", "sma200": "-6.0%"},
            "BIZD": {"price": "12.24", "perf1w": "1.0%", "perf4w": "0.2%", "perfYtd": "-13.68%", "sma200": "-1.5%"},
        }
        hist_rows = [{"date": "2026-12-03", "tauric_bbb_oas_bp": "115.0"}]
        md = mac.build_markdown(
            {}, [], None, news_items, "",
            market_proxies=proxies,
            history_rows=hist_rows,
            sec_filings=filings,
            tauric_credit=res_oas,
            tauric_theses={"CRWV": res_th},
        )
        self.assertIn("SPV/Direct-Lending Stress (YTD -13.7%)", md)
        self.assertIn("IG DC-REIT rate/funding drag", md)
        self.assertIn("### Recent SEC Debt & Financing Filings (ORCL / CRWV — 30d)", md)
        self.assertIn("Item 2.03", md)
        self.assertIn("`[STALE 18d]`", md)
        self.assertIn("(1W: +10.0 bp)", md)
        self.assertIn("`[RATING]`", md)

    def test_wave3_regime_safety_scorecard_directives_and_web_contract(self):
        # 1. Fail-closed classify_regime: missing ORCL & CRWV MUST return DATA UNAVAILABLE, never NORMALIZING
        r_missing, _ = mac.classify_regime(None, None)
        self.assertEqual(r_missing, "DATA UNAVAILABLE")

        # Conflicting 1W moves break by normalized velocity (ORCL +30bp vs CRWV -25bp -> +3.0 - 0.5 = +2.5 -> WIDENING)
        r_wide, _ = mac.classify_regime(350.0, 1100.0, orcl_1w=30.0, crwv_1w=-25.0)
        self.assertEqual(r_wide, "ELEVATED (WIDENING)")
        # Conflicting 1W moves (ORCL +6bp vs CRWV -100bp -> +0.6 - 2.0 = -1.4 -> TIGHTENING)
        r_tight, _ = mac.classify_regime(350.0, 1100.0, orcl_1w=6.0, crwv_1w=-100.0)
        self.assertEqual(r_tight, "ELEVATED (TIGHTENING)")

        # 2. Bounded 8-signal scorecard across extreme stress, constructive, stale upstream, and data-unavailable states
        sc_unavail = mac.evaluate_credit_scorecard(regime="DATA UNAVAILABLE")
        self.assertEqual(sc_unavail["directive"], "HOLD / VERIFY CREDIT FEEDS")

        sc_crisis = mac.evaluate_credit_scorecard(
            regime="ACUTE STRESS",
            orcl_bp=430.0,
            crwv_bp=1450.0,
            hyp_5y_bp=92.0,
            orcl_ford_prem=250.0,
            orcl_5s10s=-12.0,
            crwv_excess_basis=140.0,
            crwv_eq_1m=25.0,
            crwv_bond_px=78.0,
            owl_ytd=-35.0,
            bizd_stressed=True,
            upstream_context={
                "fedwatch": {"us10y": 5.0, "real_10y": 2.7, "real_rate_squeeze": True, "_meta": {"stale": False}},
                "gpu": {"settle_h100": 1.8, "collateral_impairment": True, "_meta": {"stale": False}},
            },
            sec_filings=[{"ticker": "ORCL", "form": "424B5", "date": "2026-12-20", "signal": "Debt", "is_supply_or_distress": True}],
        )
        self.assertGreaterEqual(sc_crisis["score"], -10)
        self.assertLessEqual(sc_crisis["score"], 5)
        self.assertEqual(sc_crisis["score"], -10)
        self.assertEqual(sc_crisis["active_signals"], 8)
        self.assertEqual(sc_crisis["directive"], "DEFENSIVE / CUT LEVERAGED AI BETA")
        self.assertGreaterEqual(len(sc_crisis["alerts"]), 4)

        sc_calm = mac.evaluate_credit_scorecard(
            regime="NORMALIZING",
            orcl_bp=210.0,
            crwv_bp=750.0,
            hyp_5y_bp=48.0,
            orcl_ford_prem=50.0,
            orcl_5s10s=35.0,
            orcl_front_slope=55.0,
            crwv_excess_basis=10.0,
            owl_ytd=5.0,
            upstream_context={
                "fedwatch": {"us10y": 4.1, "real_10y": 1.8, "real_rate_squeeze": False, "_meta": {"stale": False}},
                "gpu": {"settle_h100": 2.3, "collateral_impairment": False, "_meta": {"stale": False}},
            },
            sec_filings=[],
        )
        self.assertGreaterEqual(sc_calm["score"], 3)
        self.assertLessEqual(sc_calm["score"], 5)
        self.assertEqual(sc_calm["directive"], "RISK-ON / FUNDING NORMALIZING")

        # Stale upstream (>7d) MUST contribute 0 active signals to scorecard
        sc_stale = mac.evaluate_credit_scorecard(
            regime="ELEVATED",
            orcl_bp=340.0,
            crwv_bp=1100.0,
            upstream_context={
                "fedwatch": {"_meta": {"stale": True}},
                "gpu": {"_meta": {"stale": True}},
            },
        )
        self.assertEqual(sc_stale["active_signals"], 1)

        # 3. Verify web/server.js regexes parse all required + v3 optional keys from generated Markdown
        smap = {
            "ORCL": {"daily": {"2026-12-23": {"date": "2026-12-23", "spread_bp": 356.5, "change_bp": -1.5, "trades": 4}}, "sorted_dates": ["2026-12-23"], "latest": {"date": "2026-12-23", "spread_bp": 356.5, "change_bp": -1.5, "trades": 4}},
            "CRWV": {"daily": {"2026-12-23": {"date": "2026-12-23", "spread_bp": 1154.4, "change_bp": -10.0, "trades": 3}}, "sorted_dates": ["2026-12-23"], "latest": {"date": "2026-12-23", "spread_bp": 1154.4, "change_bp": -10.0, "trades": 3}},
            "F": {"daily": {"2026-12-23": {"date": "2026-12-23", "spread_bp": 173.8, "change_bp": 0.0, "trades": 1}}, "sorted_dates": ["2026-12-23"], "latest": {"date": "2026-12-23", "spread_bp": 173.8, "change_bp": 0.0, "trades": 1}},
        }
        peers = [
            {"ticker": "ORCL", "name": "Oracle", "sector": "AI Cloud", "spread_bp": 356.5, "chg_1w": -7.0, "chg_1m": -4.7},
            {"ticker": "CRWV", "name": "CoreWeave", "sector": "Neocloud", "spread_bp": 1154.4, "chg_1w": -39.8, "chg_1m": -178.0},
        ]
        bond_data = {
            "latest_date": "2026-12-23",
            "ust_latest_date": "2026-12-23",
            "all_dates": ["2026-12-23"],
            "bonds_5y": {
                "CRWV": {"name": "CoreWeave", "rating": "B1 / B", "label": "9.75% Oct '31", "note": "144A", "latest": {"date": "2026-12-23", "price": 81.0, "ytm_pct": 15.52, "g_spread_bp": 1065.1}, "daily": {"2026-12-23": {"g_spread_bp": 1065.1}}},
                "ORCL": {"name": "Oracle", "rating": "Baa2 / BBB-", "label": "7.45% Nov '31", "note": "Sr Unsec", "latest": {"date": "2026-12-23", "price": 97.75, "ytm_pct": 8.01, "g_spread_bp": 314.1}, "daily": {"2026-12-23": {"g_spread_bp": 314.1}}},
            },
            "bonds_10y": {"ORCL": {"latest": {"date": "2026-12-23", "g_spread_bp": 351.5}}},
            "hyp_5y_latest": {"date": "2026-12-23", "g_spread_bp": 54.4, "ytm_pct": 5.41},
            "hyp_5y_daily": {"2026-12-23": {"g_spread_bp": 54.4}},
        }
        summary_out = {}
        md = mac.build_markdown(smap, peers, bond_data, [], "", summary_out=summary_out)
        self.assertIn("**Credit Scorecard:", md)
        self.assertIn("PM Directive: `", md)
        self.assertEqual(summary_out["regime"], "ELEVATED (TIGHTENING)")
        # Verify v3 regexes matching web/server.js
        self.assertRegex(md, r"\*\*Credit Scorecard:\s*`([+-]?\d+)`")
        self.assertRegex(md, r"PM Directive:\s*`([^`]+)`")
        self.assertRegex(md, r"`ORCL\s*[−-]\s*Ford`\s*\*\*([+-]?[\d.,]+\s*bp)\*\*")
        self.assertRegex(md, r"\|\s*\*\*CoreWeave\*\*\s*\(`CRWV`\)\s*\|[^|]+\|[^|]+\|\s*81\.00\s*\|")

    def test_wave4_coverage_boundary_modes(self):
        free_lines = "\n".join(
            mac.build_coverage_boundary(tauric_oas_active=False, tauric_thesis_active=False, sec_debt_active=False)
        )
        self.assertIn("### Coverage Boundary — What Free Public Data Cannot Observe", free_lines)
        self.assertIn("Optional Feed Unconfigured", free_lines)
        self.assertIn("T+0 SEC EDGAR debt scan unavailable", free_lines)
        self.assertIn("Bilateral Private-Credit / GPU-Backed SPV Debt", free_lines)

        active_lines = "\n".join(
            mac.build_coverage_boundary(tauric_oas_active=True, tauric_thesis_active=True, sec_debt_active=True)
        )
        self.assertIn("### Coverage Boundary — What Free Public Data Cannot Observe", active_lines)
        self.assertIn("T+0 SEC EDGAR `8-K`", active_lines)
        self.assertIn("Active Optional Enrichment (`TAURIC_API_KEY`)", active_lines)
        self.assertIn("broad US Corporate OAS (`AAA`–`CCC`) & `CRWV`/`ORCL` issuer risk radars", active_lines)
        self.assertNotIn("Optional Feed Unconfigured", active_lines)

        # Gloom Schema.org JSON-LD single-day snapshot parsing + unreported trades vs live outage refusal
        jsonld_html = (
            '<html><head><script type="application/ld+json">'
            '{"@graph":[{"@type":"Dataset","dateModified":"2026-12-28","variableMeasured":{"value":356.6}}]}'
            '</script></head><body></body></html>'
        )
        snap = mac.parse_gloom_jsonld_latest(jsonld_html)
        self.assertEqual(snap["date"], "2026-12-28")
        self.assertAlmostEqual(snap["spread_bp"], 356.6)
        self.assertIsNone(snap["trades"])
        ds_jld = {"daily": {"2026-12-28": snap}, "sorted_dates": ["2026-12-28"], "latest": snap}
        m_jld = mac.compute_cds_series_metrics(ds_jld, history_series={"2026-12-21": 363.6, "2026-12-24": 356.5})
        self.assertEqual(m_jld["liquidity_tier"], "UNREPORTED")
        self.assertFalse(m_jld["is_dealer_mark"])
        self.assertAlmostEqual(m_jld["chg_1w"], -7.0)
        # Missing live CDS refuses to emit stale CSV deltas
        m_miss = mac.compute_cds_series_metrics(mac._empty_cds_entry("ORCL"), history_series={"2026-12-24": 356.5})
        self.assertIsNone(m_miss["chg_1d"])
        self.assertIsNone(m_miss["chg_1w"])
        self.assertIsNone(m_miss["pct_60d"])
        # Forbes fortune fluff filtered
        self.assertTrue(mac.is_credit_news_noise("Oracle's Debt-Fueled AI Bets Have Wiped $86 Billion From Larry Ellison's Fortune In 2026", "Forbes"))


    def test_v4_cds_staleness_extended_issuers_and_sample_size_badge(self):
        # 1. Extended issuers registered in GLOOM_URLS and ALL_CDS_ISSUERS
        for tkr in ("SFTBY", "NVDA", "AVGO"):
            self.assertIn(tkr, mac.GLOOM_URLS)
            self.assertIn(tkr, mac.EXTENDED_CDS_ISSUERS)
            self.assertIn(tkr, mac.ALL_CDS_ISSUERS)

        # 2. >5d stale core issuer degrades gloom_cds; stale ext issuer appears in [ext stale: ...]
        def _fake_cds(tkr: str):
            d_map = {
                "ORCL": ("2026-12-28", 356.6, 2),
                "CRWV": ("2026-12-28", 1155.4, 3),
                "F": ("2026-12-28", 173.0, 1),
                "SFTBY": ("2026-12-22", 521.8, None),  # 6d stale on 2026-12-28
            }
            dt_s, sp, trd = d_map[tkr]
            return {
                "ticker": tkr,
                "url": mac.GLOOM_URLS[tkr],
                "daily": {dt_s: {"date": dt_s, "spread_bp": sp, "change_bp": 0.0, "trades": trd}},
                "sorted_dates": [dt_s],
                "latest": {"date": dt_s, "spread_bp": sp, "change_bp": 0.0, "trades": trd},
                "peers": [],
            }

        states = {}
        with mock.patch.object(mac, "fetch_gloom_cds", side_effect=_fake_cds):
            smap = mac.fetch_all_gloom_cds(
                ("ORCL", "CRWV", "F", "SFTBY"),
                ref_date=dt.date(2026, 12, 28),
                feed_states=states,
                pace_sec=0.0,
            )
        self.assertEqual(states["gloom_cds"]["status"], "ok")
        self.assertIn("[ext stale: SFTBY:6d]", states["gloom_cds"]["detail"])

        # Core staleness (>5d) flips gloom_cds to degraded
        states_stale = {}
        def _fake_stale_core(tkr: str):
            dt_s = "2026-12-20" if tkr == "ORCL" else "2026-12-28"
            return {
                "ticker": tkr,
                "url": mac.GLOOM_URLS[tkr],
                "daily": {dt_s: {"date": dt_s, "spread_bp": 350.0, "change_bp": 0.0, "trades": 2}},
                "sorted_dates": [dt_s],
                "latest": {"date": dt_s, "spread_bp": 350.0, "change_bp": 0.0, "trades": 2},
                "peers": [],
            }

        with mock.patch.object(mac, "fetch_gloom_cds", side_effect=_fake_stale_core):
            mac.fetch_all_gloom_cds(("ORCL", "CRWV", "F"), ref_date=dt.date(2026, 12, 28), feed_states=states_stale, pace_sec=0.0)
        self.assertEqual(states_stale["gloom_cds"]["status"], "degraded")
        self.assertIn("stale >5d (ORCL:8d)", states_stale["gloom_cds"]["reason"])

        # 3. compute_cds_series_metrics: [STALE 6d], obs_60d < 50 badge, live 5Y UST disc_rate, 20%r upfront sensitivity
        hist_23 = {(dt.date(2026, 12, 1) + dt.timedelta(days=i)).isoformat(): 340.0 + i for i in range(22)}
        smap_orcl = {
            "daily": {"2026-12-28": {"date": "2026-12-28", "spread_bp": 365.0, "change_bp": 2.0, "trades": 2}},
            "sorted_dates": ["2026-12-28"],
            "latest": {"date": "2026-12-28", "spread_bp": 365.0, "change_bp": 2.0, "trades": 2},
        }
        m_orcl = mac.compute_cds_series_metrics(
            smap_orcl, history_series=hist_23, ref_date=dt.date(2026, 12, 28)
        )
        self.assertEqual(m_orcl["obs_60d"], 23)
        self.assertFalse(m_orcl["stale_cds"])

        m_sftby = mac.compute_cds_series_metrics(
            smap["SFTBY"],
            history_series={"2026-12-24": 521.8},
            ref_date=dt.date(2026, 12, 28),
            disc_rate=0.041,
        )
        self.assertEqual(m_sftby["latest_date"], "2026-12-22")
        self.assertTrue(m_sftby["stale_cds"])
        self.assertEqual(m_sftby["cds_age_days"], 6)
        self.assertIsNotNone(m_sftby["upfront_500c_pts"])
        self.assertIsNotNone(m_sftby["upfront_500c_20r_pts"])

        # Higher spread (1155.4 bp) produces larger 40%r vs 20%r upfront points & responds to live UST disc_rate
        u_low_disc = mac.implied_hy_upfront_points(1155.4, recovery=0.40, disc_rate=0.035)
        u_high_disc = mac.implied_hy_upfront_points(1155.4, recovery=0.40, disc_rate=0.055)
        u_20r = mac.implied_hy_upfront_points(1155.4, recovery=0.20, disc_rate=0.041)
        self.assertGreater(u_low_disc, u_high_disc)
        self.assertGreater(u_20r, 15.0)

        # Markdown shows [STALE 6d] on SoftBank peer row (even with newer forward-stamped CSV row) and [23d] sample-size disclosure
        hrows = [{"date": d, "orcl_5y_bp": str(v)} for d, v in hist_23.items()]
        hrows.append({"date": "2026-12-24", "sftby_5y_bp": "521.8"})
        md = mac.build_markdown(
            {"ORCL": smap_orcl, "CRWV": smap["CRWV"], "F": smap["F"], "SFTBY": smap["SFTBY"]},
            [],
            None,
            [],
            "",
            now_utc=dt.datetime(2026, 12, 28, 22, 30, tzinfo=dt.timezone.utc),
            history_rows=hrows,
        )
        self.assertIn("[23d]", md)
        self.assertIn("**SoftBank** (`SFTBY`) `[STALE 6d]`", md)
        self.assertIn("live 5Y UST disc", md)

    def test_v4_trace_ecosystem_bonds_winsorized_1w_matched_basis_and_conv_floor(self):
        # 1. Winsorized calendar-bounded _compute_spread_changes (ignores 30d gap as 1W Chg & uses effective_g_spread_bp)
        gap_daily = {
            "2026-11-20": {"g_spread_bp": 50.0, "effective_g_spread_bp": 50.0},
            "2026-12-28": {"g_spread_bp": 80.0, "effective_g_spread_bp": 60.0},
        }
        c1d, c1w = mac._compute_spread_changes(gap_daily)
        self.assertAlmostEqual(c1d, 10.0)  # uses effective 60.0 - 50.0, NOT raw 80 - 50
        self.assertIsNone(c1w)  # 38d gap MUST NOT be reported as 1W Chg

        win_daily = {
            "2026-12-21": {"g_spread_bp": 58.0, "effective_g_spread_bp": 58.0},
            "2026-12-22": {"g_spread_bp": 59.0, "effective_g_spread_bp": 59.0},
            "2026-12-28": {"g_spread_bp": 95.0, "effective_g_spread_bp": 59.0},  # odd-lot Winsorized!
        }
        _, c1w_win = mac._compute_spread_changes(win_daily)
        self.assertAlmostEqual(c1w_win, 1.0)  # 59.0 - 58.0, NOT +37.0!

        # 2. ust_curve >5d staleness degrades feed_states["ust_curve"] in fetch_finra_bond_spreads
        stale_ust = {"2026-12-18": {"Date": "12/18/2026", "5 Yr": "4.10", "10 Yr": "4.45"}}
        states = {}
        with mock.patch.object(mac, "fetch_treasury_curve", return_value=(stale_ust, ["2026-12-18"])), \
             mock.patch.object(mac.httpx, "Client", side_effect=RuntimeError("mock stop")):
            try:
                mac.fetch_finra_bond_spreads(
                    dt.datetime(2026, 12, 28, 22, 30, tzinfo=dt.timezone.utc), feed_states=states
                )
            except RuntimeError:
                pass
        self.assertEqual(states["ust_curve"]["status"], "degraded")
        self.assertIn("stale >5d (10d)", states["ust_curve"]["reason"])

        # 3. Convertible straight-bond floor (~54.5 for CRWV 1.75% Dec '31 at 15.18% YTM over ~4.93y)
        flr = mac.convertible_straight_bond_floor(1.75, 4.93, 15.18)
        self.assertIsNotNone(flr)
        self.assertGreater(flr, 52.0)
        self.assertLess(flr, 57.0)
        self.assertIsNone(mac.convertible_straight_bond_floor(1.75, 0.0, 15.18))

        # 4. 8 ecosystem bonds + OBDC - ARCC spread + ⚠️ markers in 7-session tape + matched-intersection hyp_basis
        self.assertEqual(len(mac.BENCHMARK_BONDS_ECOSYSTEM), 8)
        eco_specs = {
            "GEV": (50.0, 5.36, 95.96, "BBB"),
            "CEG": (84.0, 5.71, 97.43, "Baa1 / BBB+"),
            "VST": (103.0, 5.90, 96.59, "Ba1 / BBB-"),
            "TLN": (155.0, 6.42, 98.88, "B1 / B+"),
            "EQIX": (111.0, 6.00, 90.58, "Baa1 / BBB+"),
            "DLR": (77.0, 5.62, 95.33, "Baa1 / BBB+"),
            "OBDC": (236.0, 7.23, 96.39, "Baa2 / BBB-"),
            "ARCC": (173.0, 6.59, 96.50, "Baa2 / BBB"),
        }
        bonds_eco = {}
        for tkr, (sp, ytm, px, rtg) in eco_specs.items():
            cfg = mac.BENCHMARK_BONDS_ECOSYSTEM[tkr]
            bonds_eco[tkr] = mac.annotate_bond_hygiene(
                {
                    **cfg,
                    "ticker": tkr,
                    "rating": rtg,
                    "daily": {"2026-12-28": {"date": "2026-12-28", "price": px, "ytm_pct": ytm, "g_spread_bp": sp}},
                    "latest": {"date": "2026-12-28", "price": px, "ytm_pct": ytm, "g_spread_bp": sp},
                    "chg_1w": 2.0,
                },
                ref_date=dt.date(2026, 12, 28),
                is_hy=(tkr == "TLN"),
            )

        meta_noisy = mac.annotate_bond_hygiene(
            {
                "name": "Meta", "rating": "Aa3 / AA-", "label": "5.85% Nov '31", "note": "", "maturity": "2031-11-15",
                "daily": {
                    "2026-12-22": {"date": "2026-12-22", "price": 100.5, "ytm_pct": 5.7, "g_spread_bp": 68.0},
                    "2026-12-23": {"date": "2026-12-23", "price": 100.4, "ytm_pct": 5.72, "g_spread_bp": 70.0},
                    "2026-12-28": {"date": "2026-12-28", "price": 98.5, "ytm_pct": 6.1, "g_spread_bp": 115.0},
                },
                "latest": {"date": "2026-12-28", "price": 98.5, "ytm_pct": 6.1, "g_spread_bp": 115.0},
            },
            ref_date=dt.date(2026, 12, 28),
            is_hy=False,
        )
        crwv_5y = mac.annotate_bond_hygiene(
            {
                "name": "CoreWeave", "rating": "B1 / B", "label": "9.75% Oct '31", "note": "144A", "maturity": "2031-10-01",
                "daily": {"2026-12-28": {"date": "2026-12-28", "price": 81.2, "ytm_pct": 15.18, "g_spread_bp": 1065.0}},
                "latest": {"date": "2026-12-28", "price": 81.2, "ytm_pct": 15.18, "g_spread_bp": 1065.0},
            },
            ref_date=dt.date(2026, 12, 28),
            is_hy=True,
        )
        smap = {
            "META": {"daily": {"2026-12-28": {"date": "2026-12-28", "spread_bp": 106.0, "change_bp": 0.0, "trades": 2}}, "sorted_dates": ["2026-12-28"], "latest": {"date": "2026-12-28", "spread_bp": 106.0, "change_bp": 0.0, "trades": 2}},
            "AMZN": {"daily": {"2026-12-28": {"date": "2026-12-28", "spread_bp": 83.0, "change_bp": 0.0, "trades": 1}}, "sorted_dates": ["2026-12-28"], "latest": {"date": "2026-12-28", "spread_bp": 83.0, "change_bp": 0.0, "trades": 1}},
            "ORCL": {"daily": {"2026-12-28": {"date": "2026-12-28", "spread_bp": 356.6, "change_bp": 0.0, "trades": 2}}, "sorted_dates": ["2026-12-28"], "latest": {"date": "2026-12-28", "spread_bp": 356.6, "change_bp": 0.0, "trades": 2}},
            "CRWV": {"daily": {"2026-12-28": {"date": "2026-12-28", "spread_bp": 1155.4, "change_bp": 0.0, "trades": 3}}, "sorted_dates": ["2026-12-28"], "latest": {"date": "2026-12-28", "spread_bp": 1155.4, "change_bp": 0.0, "trades": 3}},
        }
        bond_data = {
            "latest_date": "2026-12-28",
            "ust_latest_date": "2026-12-28",
            "all_dates": ["2026-12-22", "2026-12-23", "2026-12-28"],
            "bonds_5y": {"CRWV": crwv_5y, "META": meta_noisy},
            "bonds_10y": {},
            "bonds_front": {},
            "bonds_convert": {
                "CRWV_CV": {
                    "label": "1.75% Dec '31 Conv",
                    "maturity": "2031-12-01",
                    "coupon_pct": 1.75,
                    "latest": {"date": "2026-12-28", "price": 77.59, "ytm_pct": 7.52, "g_spread_bp": 270.0},
                }
            },
            "bonds_ecosystem": bonds_eco,
            "hyp_5y_latest": {"date": "2026-12-28", "g_spread_bp": 57.8, "ytm_pct": 5.45},
            "hyp_5y_daily": {"2026-12-28": {"g_spread_bp": 57.8}},
        }
        md = mac.build_markdown(
            smap, [], bond_data, [], "",
            now_utc=dt.datetime(2026, 12, 28, 22, 30, tzinfo=dt.timezone.utc),
        )
        self.assertIn("`OBDC − ARCC` **+63.0 bp**", md)
        self.assertIn("GE Vernova", md)
        self.assertIn("Talen Energy", md)
        self.assertIn("straight-bond floor ~", md)
        self.assertIn("pts eq-opt", md)
        # 7-session tape includes ⚠️ odd-lot reconciliation marker on META 2026-12-28
        self.assertIn("115.0 bp ⚠️", md)

    def test_v4_sec_xbrl_fundamentals_and_maturity_wall_override(self):
        # Mock CRWV Q3 2026 XBRL companyfacts including a stale legacy LongTermDebt that MUST be ignored
        def _inst(val: float, end: str, form: str = "10-Q", filed: str = "2026-11-10"):
            return {"units": {"USD": [{"val": val, "end": end, "form": form, "filed": filed}]}}

        def _dur(val: float, start: str, end: str, fp: str = "Q3", form: str = "10-Q"):
            return {"units": {"USD": [{"val": val, "start": start, "end": end, "fp": fp, "form": form, "filed": "2026-11-10"}]}}

        crwv_facts = {
            "facts": {
                "us-gaap": {
                    "CashAndCashEquivalentsAtCarryingValue": _inst(4.12e9, "2026-09-30"),
                    "RestrictedCashAndCashEquivalentsAtCarryingValue": _inst(1.41e9, "2026-09-30"),
                    "RestrictedCashAndCashEquivalentsNoncurrent": _inst(0.88e9, "2026-09-30"),
                    "DebtInstrumentCarryingAmount": _inst(47.51e9, "2026-09-30"),
                    "LongTermDebt": _inst(999.0e9, "2026-03-31"),  # stale legacy tag — MUST ignore
                    "OperatingLeaseLiability": _inst(18.70e9, "2026-09-30"),
                    "FinanceLeaseLiability": _inst(0.65e9, "2026-09-30"),
                    "LongTermDebtMaturitiesRepaymentsOfPrincipalInNextTwelveMonths": _inst(10.97e9, "2026-09-30"),
                    "RevenueRemainingPerformanceObligation": _inst(132.30e9, "2026-09-30"),
                    "NetCashProvidedByUsedInOperatingActivities": _dur(5.64e9, "2026-01-01", "2026-09-30"),
                    "PaymentsToAcquirePropertyPlantAndEquipment": _dur(23.56e9, "2026-01-01", "2026-09-30"),
                    "OperatingIncomeLoss": _dur(0.01e9, "2026-01-01", "2026-09-30"),
                    "DepreciationDepletionAndAmortization": _dur(4.43e9, "2026-01-01", "2026-09-30"),
                    "InterestExpenseDebt": _dur(1.75e9, "2026-01-01", "2026-09-30"),
                }
            }
        }
        xb = mac.parse_sec_xbrl_fundamentals("CRWV", "CoreWeave", "0001769628", crwv_facts)
        self.assertEqual(xb["period_end"], "2026-09-30")
        self.assertAlmostEqual(xb["cash_bn"], 4.12)
        self.assertAlmostEqual(xb["restricted_cash_bn"], 2.29)
        self.assertAlmostEqual(xb["funded_debt_bn"], 47.51)
        self.assertAlmostEqual(xb["leases_bn"], 19.35)
        self.assertAlmostEqual(xb["total_debt_leases_bn"], 66.86)
        self.assertAlmostEqual(xb["debt_due_12m_bn"], 10.97)
        self.assertAlmostEqual(xb["cash_to_12m_wall"], 0.38)
        self.assertTrue(xb["near_term_wall_squeeze"])
        self.assertAlmostEqual(xb["fcf_bn"], -17.92)
        self.assertAlmostEqual(xb["fcf_ann_bn"], -23.89, places=1)
        self.assertAlmostEqual(xb["ebit_interest_cov"], 0.01)
        self.assertAlmostEqual(xb["ebitda_interest_cov"], 2.54)
        self.assertAlmostEqual(xb["rpo_bn"], 132.30)

        # ORCL reports a single footnote instrument ($10B) on DebtInstrumentCarryingAmount alongside full
        # balance-sheet totals on LongTermNotesAndLoans + NotesPayableCurrent ($134.85B + $53.01B leases = $187.86B)
        orcl_facts = {
            "facts": {
                "us-gaap": {
                    "CashAndCashEquivalentsAtCarryingValue": _inst(33.88e9, "2026-11-30"),
                    "DebtInstrumentCarryingAmount": _inst(10.0e9, "2026-11-30"),
                    "LongTermNotesAndLoans": _inst(124.927e9, "2026-11-30"),
                    "NotesPayableCurrent": _inst(9.924e9, "2026-11-30"),
                    "OperatingLeaseLiability": _inst(42.49e9, "2026-11-30"),
                    "FinanceLeaseLiability": _inst(10.52e9, "2026-11-30"),
                    "RevenueRemainingPerformanceObligation": _inst(638.0e9, "2026-11-30"),
                }
            }
        }
        xb_orcl = mac.parse_sec_xbrl_fundamentals("ORCL", "Oracle", "0001341439", orcl_facts)
        self.assertAlmostEqual(xb_orcl["funded_debt_bn"], 134.85)
        self.assertAlmostEqual(xb_orcl["total_debt_leases_bn"], 187.86)

        # Front-end bond row overrides "Steep / No near-term wall" when CRWV near_term_wall_squeeze is True
        bond_data = {
            "latest_date": "2026-12-28",
            "ust_latest_date": "2026-12-28",
            "all_dates": ["2026-12-28"],
            "bonds_5y": {
                "CRWV": {
                    "name": "CoreWeave", "rating": "B1 / B", "label": "9.75% Oct '31", "note": "144A",
                    "latest": {"date": "2026-12-28", "price": 81.2, "ytm_pct": 15.18, "g_spread_bp": 1065.0},
                    "daily": {"2026-12-28": {"g_spread_bp": 1065.0}},
                }
            },
            "bonds_front": {
                "CRWV": {
                    "label": "9.25% Jun '30", "note": "144A ~3.5Y",
                    "latest": {"date": "2026-12-28", "price": 87.0, "ytm_pct": 14.1, "g_spread_bp": 940.0},
                    "daily": {"2026-12-28": {"g_spread_bp": 940.0}},
                }
            },
            "bonds_10y": {},
            "bonds_convert": {},
            "hyp_5y_latest": {"date": "2026-12-28", "g_spread_bp": 57.8, "ytm_pct": 5.45},
            "hyp_5y_daily": {"2026-12-28": {"g_spread_bp": 57.8}},
        }
        md = mac.build_markdown({}, [], bond_data, [], "", xbrl_fundamentals={"CRWV": xb})
        self.assertNotIn("Steep / No near-term wall", md)
        self.assertIn("BUT $10.97B 12M debt wall vs $4.12B cash (XBRL)", md)

        # Coverage boundary mentions XBRL & BDC bonds when active
        cb = "\n".join(mac.build_coverage_boundary(sec_debt_active=True, xbrl_active=True, ecosystem_bonds_active=True))
        self.assertIn("T+0 SEC + XBRL Active", cb)
        self.assertIn("`OBDC`/`ARCC`", cb)

    def test_v4_tauric_oas_history_attribution_jan1_drawdown_gpu_fallback_and_scorecard(self):
        # 1. Tauric OAS observations parsing & day-1 1W attribution
        obs_payload = {
            "data": [
                {"period": {"end": "2026-12-17"}, "value": 1.15},
                {"period": {"end": "2026-12-24"}, "value": 1.21},
            ]
        }
        obs = mac.parse_tauric_oas_observations(obs_payload)
        self.assertAlmostEqual(obs["2026-12-17"], 115.0)
        self.assertAlmostEqual(obs["2026-12-24"], 121.0)
        self.assertAlmostEqual(mac._series_calendar_delta(obs, "2026-12-24", 5, 10, 7), 6.0)

        # Stale OAS MUST be excluded from scorecard signal #3
        sc_stale_oas = mac.evaluate_credit_scorecard(
            regime="ELEVATED", orcl_bbb_prem=240.0, tauric_oas_stale=True
        )
        self.assertEqual(sc_stale_oas["active_signals"], 0)

        # 2. Jan-1 YTD reset immunity: OWL perfYtd == 0.0% but high52w == -40.8% still triggers SPV stress
        sc_jan1 = mac.evaluate_credit_scorecard(
            regime="ELEVATED",
            orcl_bp=356.6,
            crwv_bp=1155.4,
            owl_ytd=0.0,
            owl_dd_52w=-40.8,
            obdc_5y_bp=236.0,
            obdc_arcc_spread=63.0,
            power_ipp_avg_bp=80.0,
            dc_reit_avg_bp=94.0,
        )
        self.assertEqual(sc_jan1["transmission_stage"], "CONTAINED TO NEOCLOUD / SPV")
        spv_comp = [c for c in sc_jan1["components"] if c[0].startswith("6.")][0]
        self.assertEqual(spv_comp[1], -1)
        self.assertIn("OBDC 236bp", spv_comp[2])
        self.assertIn("OWL 52W DD -40.8%", spv_comp[2])

        # Infrastructure contagion watch triggers on wide Power IPP or DC REIT spreads
        sc_infra = mac.evaluate_credit_scorecard(
            regime="ELEVATED", orcl_bp=356.6, crwv_bp=1155.4, power_ipp_avg_bp=185.0
        )
        self.assertEqual(sc_infra["transmission_stage"], "INFRASTRUCTURE CONTAGION WATCH")

        # 3. GPU market index fallback + honest Drift N/A (has_drift=False yields no +1 bonus)
        with tempfile.TemporaryDirectory() as tmpdir:
            fw_path = Path(tmpdir) / "fw.csv"
            gpu_path = Path(tmpdir) / "gpu.csv"
            idx_path = Path(tmpdir) / "gpu_idx.csv"
            fw_path.write_text(
                "date,us5y,us10y,real_10y,be_10y\n"
                "2026-12-28,4.10,4.45,2.05,2.40\n",
                encoding="utf-8",
            )
            gpu_path.write_text(
                "date,settle_h100,settle_b200,settle_b300\n"
                "2026-12-27,2.10,3.20,4.50\n"
                "2026-12-28,2.10,3.20,4.50\n",
                encoding="utf-8",
            )
            idx_path.write_text(
                "date,h100_idx,b200_idx,b300_idx\n"
                "2026-11-28,100.0,100.0,100.0\n"
                "2026-12-28,90.0,98.0,99.0\n",
                encoding="utf-8",
            )
            # Without index CSV: drift_source='none', has_drift=False -> NO +1 bonus in scorecard
            ctx_no_idx = mac.load_upstream_macro_context(fw_path, gpu_path, ref_date=dt.date(2026, 12, 28))
            self.assertEqual(ctx_no_idx["gpu"]["drift_source"], "none")
            self.assertFalse(ctx_no_idx["gpu"]["has_drift"])
            sc_no_bonus = mac.evaluate_credit_scorecard(regime="ELEVATED", upstream_context=ctx_no_idx)
            c7 = [c for c in sc_no_bonus["components"] if c[0].startswith("7.")][0]
            self.assertEqual(c7[1], 0)
            self.assertIn("Drift N/A", c7[2].replace("drift", "Drift"))

            # With index CSV: drift_source='market_index', H100 -10% <= -8% triggers collateral impairment
            ctx_idx = mac.load_upstream_macro_context(
                fw_path, gpu_path, gpu_index_csv=idx_path, ref_date=dt.date(2026, 12, 28)
            )
            self.assertEqual(ctx_idx["gpu"]["drift_source"], "market_index")
            self.assertTrue(ctx_idx["gpu"]["has_drift"])
            self.assertAlmostEqual(ctx_idx["gpu"]["index_h100_drift_pct"], -10.0)
            self.assertTrue(ctx_idx["gpu"]["collateral_impairment"])

        # 4. CRWV 1.01/2.03 DDTL financing is neutral (0), whereas Item 2.04 / 424B5 triggers -1
        sc_ddtl = mac.evaluate_credit_scorecard(
            regime="ELEVATED",
            sec_filings=[{"ticker": "CRWV", "form": "8-K", "date": "2026-12-14", "signal": "Item 2.03", "is_supply_or_distress": True, "is_distress": False}],
        )
        c8_ddtl = [c for c in sc_ddtl["components"] if c[0].startswith("8.")][0]
        self.assertEqual(c8_ddtl[1], 0)
        sc_dist = mac.evaluate_credit_scorecard(
            regime="ELEVATED",
            sec_filings=[{"ticker": "CRWV", "form": "8-K", "date": "2026-12-14", "signal": "Item 2.04", "is_supply_or_distress": True, "is_distress": True}],
        )
        c8_dist = [c for c in sc_dist["components"] if c[0].startswith("8.")][0]
        self.assertEqual(c8_dist[1], -1)

        # 5. BeInCrypto & crypto clickbait rejected; counterparty/RPO headlines tagged
        self.assertTrue(mac.is_credit_news_noise("Oracle AI Debt Bet Could Shake Crypto Markets", "BeInCrypto"))
        self.assertTrue(mac.is_credit_news_noise("CoreWeave Stock Move Explained", "Benzinga"))
        self.assertEqual(
            mac.classify_credit_news_tag("OpenAI backlog and nuclear PPA support hyperscaler capex"),
            "[COUNTERPARTY / RPO]",
        )
        rss_dated = """<rss><channel>
          <item><title>Old Oracle debt headline from October - Reuters</title><link>https://x/old</link><source>Reuters</source><pubDate>Thu, 29 Oct 2026 12:00:00 GMT</pubDate></item>
          <item><title>Oracle AI bond spread widens on capex - Bloomberg</title><link>https://x/mid</link><source>Bloomberg</source><pubDate>Thu, 10 Dec 2026 12:00:00 GMT</pubDate></item>
          <item><title>SoftBank credit default swaps widen on Stargate debt - FT</title><link>https://x/new</link><source>FT</source><pubDate>Mon, 28 Dec 2026 09:00:00 GMT</pubDate></item>
        </channel></rss>"""
        dated_states = {}
        with mock.patch.object(mac, "http_get", return_value=rss_dated):
            dated_news = mac.fetch_credit_news(
                limit=8, ref_date=dt.date(2026, 12, 28), max_age_days=30, feed_states=dated_states
            )
        self.assertEqual(len(dated_news), 2)
        self.assertEqual(dated_news[0]["date"], "Dec 28")
        self.assertEqual(dated_news[1]["date"], "Dec 10")
        self.assertEqual(dated_states["news_rss"]["as_of"], "<=30d window")

    def test_p0_p1_fail_closed_b300_lts_and_transmission_stage(self):
        # 1. Single missing primary CDS fails closed to PARTIAL DATA / VERIFY CDS & HOLD directive
        reg_p, _ = mac.classify_regime(None, 500.0)
        self.assertEqual(reg_p, "PARTIAL DATA / VERIFY CDS")
        sc_p = mac.evaluate_credit_scorecard(regime=reg_p, orcl_bp=None, crwv_bp=500.0, hyp_5y_bp=50.0)
        d1_p = [c for c in sc_p["components"] if c[0].startswith("1.")][0]
        self.assertEqual(d1_p[1], 0)
        self.assertEqual(sc_p["directive"], "HOLD / VERIFY CREDIT FEEDS")

        # 2. HYPERSCALER CONTAGION / curve-inversion ACUTE STRESS never falls through to d1 = +2
        sc_hyp = mac.evaluate_credit_scorecard(
            regime="HYPERSCALER CONTAGION", orcl_bp=250.0, crwv_bp=800.0, hyp_5y_bp=90.0
        )
        d1_hyp = [c for c in sc_hyp["components"] if c[0].startswith("1.")][0]
        self.assertEqual(d1_hyp[1], -3)
        self.assertEqual(sc_hyp["transmission_stage"], "SYSTEMIC HYPERSCALER CONTAGION")

        sc_inv = mac.evaluate_credit_scorecard(
            regime="ACUTE STRESS", orcl_bp=250.0, crwv_bp=800.0, orcl_5s10s=-5.0
        )
        d1_inv = [c for c in sc_inv["components"] if c[0].startswith("1.")][0]
        self.assertEqual(d1_inv[1], -3)

        # 3. B300 drift and List-to-Settle <= -30% trigger collateral impairment even when settle drift exists
        with tempfile.TemporaryDirectory() as tmpdir:
            fw_path = Path(tmpdir) / "fw.csv"
            gpu_path = Path(tmpdir) / "gpu.csv"
            idx_path = Path(tmpdir) / "gpu_idx.csv"
            fw_path.write_text("date,us5y,us10y,real_10y,be_10y\n2026-12-28,4.00,4.20,1.90,2.30\n", encoding="utf-8")
            gpu_path.write_text(
                "date,settle_h100,settle_b200,settle_b300\n"
                "2026-12-01,2.50,3.50,5.00\n"
                "2026-12-28,2.50,3.50,4.50\n",
                encoding="utf-8",
            )
            idx_path.write_text(
                "date,h100_idx,b200_idx,b300_idx\n"
                "2026-12-28,4.00,3.50,5.00\n",
                encoding="utf-8",
            )
            ctx = mac.load_upstream_macro_context(
                fw_path, gpu_path, gpu_index_csv=idx_path, ref_date=dt.date(2026, 12, 28)
            )
            self.assertAlmostEqual(ctx["gpu"]["settle_b300_drift_pct"], -10.0)
            self.assertTrue(ctx["gpu"]["list_to_settle_impairment"])
            self.assertAlmostEqual(ctx["gpu"]["worst_list_to_settle_pct"], -37.5)
            self.assertTrue(ctx["gpu"]["collateral_impairment"])
            sc7 = mac.evaluate_credit_scorecard(regime="ELEVATED", upstream_context=ctx)
            c7 = [c for c in sc7["components"] if c[0].startswith("7.")][0]
            self.assertEqual(c7[1], -1)
            self.assertIn("List→Settle", c7[2])

            # High nominal/real rates (but below squeeze) do not earn +1 bonus
            fw_path.write_text("date,us5y,us10y,real_10y,be_10y\n2026-12-28,4.30,4.65,2.30,2.35\n", encoding="utf-8")
            gpu_path.write_text(
                "date,settle_h100,settle_b200,settle_b300\n"
                "2026-12-01,2.50,3.50,5.00\n"
                "2026-12-28,2.50,3.50,5.00\n",
                encoding="utf-8",
            )
            ctx_hi = mac.load_upstream_macro_context(fw_path, gpu_path, ref_date=dt.date(2026, 12, 28))
            sc7_hi = mac.evaluate_credit_scorecard(regime="ELEVATED", upstream_context=ctx_hi)
            c7_hi = [c for c in sc7_hi["components"] if c[0].startswith("7.")][0]
            self.assertEqual(c7_hi[1], 0)

        # 4. transmission_stage column persisted in HISTORY_FIELDS
        self.assertIn("transmission_stage", mac.HISTORY_FIELDS)

        # 5. fetch_sec_debt_filings returns None when all issuers fail
        fs: dict = {}
        with mock.patch.object(mac, "_common_http_get_bytes", side_effect=RuntimeError("timeout")):
            res_fail = mac.fetch_sec_debt_filings(dt.date(2026, 12, 28), pace_sec=0.0, feed_states=fs)
        self.assertIsNone(res_fail)
        self.assertEqual(fs["sec_edgar_debt"]["status"], "unavailable")

    def test_p2_hysteresis_banner_and_fast_derisk(self):
        now_utc = dt.datetime(2026, 12, 29, 22, 30, tzinfo=dt.timezone.utc)
        series_calm = {
            "ORCL": {"latest": {"date": "2026-12-29", "spread_bp": 120.0, "trades": 5}, "daily": {"2026-12-29": {"spread_bp": 120.0, "trades": 5}}, "sorted_dates": ["2026-12-29"]},
            "CRWV": {"latest": {"date": "2026-12-29", "spread_bp": 400.0, "trades": 5}, "daily": {"2026-12-29": {"spread_bp": 400.0, "trades": 5}}, "sorted_dates": ["2026-12-29"]},
            "F": {"latest": {"date": "2026-12-29", "spread_bp": 100.0, "trades": 5}, "daily": {"2026-12-29": {"spread_bp": 100.0, "trades": 5}}, "sorted_dates": ["2026-12-29"]},
        }
        prior_hist = [
            {"date": "2026-12-26", "desk_directive": "CAUTIOUS / NO NEW NEOCLOUD ADDS", "credit_stress_score": "-4"},
            {"date": "2026-12-27", "desk_directive": "CAUTIOUS / NO NEW NEOCLOUD ADDS", "credit_stress_score": "-3"},
        ]
        md_up = mac.build_markdown(
            series_calm, [], None, [], "", now_utc=now_utc, history_rows=prior_hist
        )
        self.assertIn("> **Hysteresis / Confirmation:** `PENDING UPGRADE", md_up)

        series_acute = {
            "ORCL": {"latest": {"date": "2026-12-29", "spread_bp": 450.0, "trades": 5}, "daily": {"2026-12-29": {"spread_bp": 450.0, "trades": 5}}, "sorted_dates": ["2026-12-29"]},
            "CRWV": {"latest": {"date": "2026-12-29", "spread_bp": 1400.0, "trades": 5}, "daily": {"2026-12-29": {"spread_bp": 1400.0, "trades": 5}}, "sorted_dates": ["2026-12-29"]},
            "F": {"latest": {"date": "2026-12-29", "spread_bp": 100.0, "trades": 5}, "daily": {"2026-12-29": {"spread_bp": 100.0, "trades": 5}}, "sorted_dates": ["2026-12-29"]},
        }
        md_fast = mac.build_markdown(
            series_acute, [], None, [], "", now_utc=now_utc, history_rows=prior_hist
        )
        self.assertIn("> **Hysteresis / Confirmation:** `FAST DE-RISK (T+0)`", md_fast)

    def test_tauric_httpx_error_envelope_and_move_limit(self):
        req = httpx.Request("GET", "https://api.tauric.ai/v1/securities/CRWV/thesis")
        err_404 = httpx.HTTPStatusError(
            "HTTP 404",
            request=req,
            response=httpx.Response(
                404,
                content=json.dumps({"error": {"code": "not_published", "retry": "never"}}).encode("utf-8"),
                request=req,
            ),
        )
        fs: dict = {}
        with mock.patch.object(mac, "tauric_http_get", side_effect=err_404):
            self.assertIsNone(mac.fetch_tauric_credit_thesis("CRWV", "dummy-key", feed_states=fs))
            self.assertIsNone(mac.fetch_tauric_credit_spreads("dummy-key", feed_states=fs))
        self.assertEqual(fs["tauric_thesis_crwv"]["reason"], "http_404 (not_published)")
        self.assertFalse(fs["tauric_thesis_crwv"]["retryable"])
        self.assertEqual(fs["tauric_credit_oas"]["reason"], "http_404 (not_published)")
        self.assertFalse(fs["tauric_credit_oas"]["retryable"])

        seen_paths: list[str] = []

        def _fake_get(path: str, api_key: str, **kwargs):
            seen_paths.append(path)
            return json.dumps(
                {"data": [{"date": "2026-12-22", "close": 90.0}, {"date": "2026-12-29", "close": 88.69}]}
            ).encode("utf-8")

        with mock.patch.object(mac, "tauric_http_get", side_effect=_fake_get):
            mv = mac.fetch_tauric_move("dummy-key", ref_date=dt.date(2026, 12, 29))
        self.assertIsNotNone(mv)
        self.assertEqual(seen_paths, ["/v1/series/us.volatility_index.move/history?interval=1d&limit=60"])

    def test_tauric_oas_backfill_only_and_drop_bb(self):
        spreads_payload = {
            "data": [
                {"label": "AA", "series": {"key": "series:oas.aa"}, "latest": {"value": 0.68, "period": {"end": "2026-12-29"}}},
                {"label": "BBB", "series": {"key": "series:oas.bbb"}, "latest": {"value": 1.21, "period": {"end": "2026-12-29"}}},
                {"label": "BB", "series": {"key": "series:oas.bb"}, "latest": {"value": 2.15, "period": {"end": "2026-12-29"}}},
                {"label": "B", "series": {"key": "series:oas.b"}, "latest": {"value": 3.93, "period": {"end": "2026-12-29"}}},
                {"label": "CCC", "series": {"key": "series:oas.ccc"}, "latest": {"value": 13.39, "period": {"end": "2026-12-29"}}},
            ]
        }
        seen: list[str] = []

        def _fake_get(path: str, api_key: str, **kwargs) -> bytes:
            seen.append(path)
            if path == "/v1/markets/credit/spreads":
                return json.dumps(spreads_payload).encode("utf-8")
            return json.dumps(
                {"data": [{"period": {"end": "2026-12-22"}, "value": 1.15}, {"period": {"end": "2026-12-29"}, "value": 1.21}]}
            ).encode("utf-8")

        # 1. Existing CSV has fresh 5-10d anchor and <=4d latest gap -> skips ALL /observations calls (1 call total)
        fresh_csv = {
            "2026-12-22": {"tauric_aa_oas_bp": "68.0", "tauric_bbb_oas_bp": "122.0", "tauric_b_oas_bp": "399.0", "tauric_ccc_oas_bp": "1341.0"},
            "2026-12-28": {"tauric_aa_oas_bp": "68.0", "tauric_bbb_oas_bp": "121.0", "tauric_b_oas_bp": "393.0", "tauric_ccc_oas_bp": "1339.0"},
        }
        fs_skip: dict = {}
        with mock.patch.object(mac, "tauric_http_get", side_effect=_fake_get):
            res_skip = mac.fetch_tauric_credit_spreads(
                "dummy-key",
                ref_date=dt.date(2026, 12, 29),
                feed_states=fs_skip,
                existing_history=fresh_csv,
            )
        self.assertIsNotNone(res_skip)
        self.assertEqual(seen, ["/v1/markets/credit/spreads"])
        self.assertIn("csv hist", fs_skip["tauric_credit_oas"]["detail"])

        # 2. Gapped CSV (>4d since last OAS print) -> backfills AA/BBB/B/CCC only (never BB)
        seen.clear()
        gapped_csv = {
            "2026-12-22": {"tauric_aa_oas_bp": "68.0", "tauric_bbb_oas_bp": "122.0", "tauric_b_oas_bp": "399.0", "tauric_ccc_oas_bp": "1341.0"},
        }
        fs_bf: dict = {}
        with mock.patch.object(mac, "tauric_http_get", side_effect=_fake_get):
            res_bf = mac.fetch_tauric_credit_spreads(
                "dummy-key",
                ref_date=dt.date(2026, 12, 29),
                feed_states=fs_bf,
                existing_history=gapped_csv,
            )
        self.assertIsNotNone(res_bf)
        self.assertEqual(len(seen), 5)  # 1 spreads + 4 observations (AA, BBB, B, CCC)
        self.assertFalse(any("/oas.bb/" in p for p in seen))
        self.assertIn("4 hist", fs_bf["tauric_credit_oas"]["detail"])

    def test_phase5_igv_private_credit_spillover_watch(self):
        self.assertIn("IGV", [t for t, _, _ in mac.CREDIT_MARKET_ETFS])
        now_utc = dt.datetime(2026, 12, 31, 0, 0, tzinfo=dt.timezone.utc)
        series_calm = {
            "ORCL": {"latest": {"date": "2026-12-30", "spread_bp": 110.0, "trades": 5}, "daily": {"2026-12-30": {"spread_bp": 110.0, "trades": 5}}, "sorted_dates": ["2026-12-30"]},
            "CRWV": {"latest": {"date": "2026-12-30", "spread_bp": 480.0, "trades": 5}, "daily": {"2026-12-30": {"spread_bp": 480.0, "trades": 5}}, "sorted_dates": ["2026-12-30"]},
            "F": {"latest": {"date": "2026-12-30", "spread_bp": 100.0, "trades": 5}, "daily": {"2026-12-30": {"spread_bp": 100.0, "trades": 5}}, "sorted_dates": ["2026-12-30"]},
        }
        proxies_spill = {
            "IGV": {"price": "95.00", "perf1w": "-3.5%", "perf4w": "-9.2%", "perfYtd": "-12.0%", "sma200": "-6.5%"},
            "BIZD": {"price": "15.10", "perf1w": "-2.0%", "perf4w": "-5.4%", "perfYtd": "-8.0%", "sma200": "-4.0%"},
            "OWL": {"price": "18.00", "perf1w": "-4.0%", "perf4w": "-11.2%", "perfYtd": "-15.0%", "sma200": "-8.0%"},
            "OBDC": {"price": "13.50", "perf1w": "-2.5%", "perf4w": "-6.1%", "perfYtd": "-9.0%", "sma200": "-5.0%"},
        }
        md_sp = mac.build_markdown(
            series_calm, [], None, [], "", now_utc=now_utc, market_proxies=proxies_spill
        )
        self.assertIn("Software → Private-Credit Spillover Watch", md_sp)
        self.assertIn("⚠️ **Software → Private-Credit Spillover Watch:** **`SOFTWARE → PRIVATE-CREDIT SPILLOVER`**", md_sp)
        self.assertIn("`IGV`", md_sp)

        proxies_contained = {
            "IGV": {"price": "95.00", "perf1w": "-3.5%", "perf4w": "-8.5%", "perfYtd": "-10.0%", "sma200": "-6.0%"},
            "BIZD": {"price": "16.50", "perf1w": "+0.5%", "perf4w": "+1.0%", "perfYtd": "+2.0%", "sma200": "+1.5%"},
            "OWL": {"price": "22.00", "perf1w": "+1.0%", "perf4w": "+2.0%", "perfYtd": "+5.0%", "sma200": "+3.0%"},
            "OBDC": {"price": "15.00", "perf1w": "+0.2%", "perf4w": "+0.5%", "perfYtd": "+1.0%", "sma200": "+1.0%"},
        }
        md_ct = mac.build_markdown(
            series_calm, [], None, [], "", now_utc=now_utc, market_proxies=proxies_contained
        )
        self.assertIn("**`SOFTWARE DRAWDOWN (CREDIT CONTAINED)`**", md_ct)


if __name__ == "__main__":
    unittest.main()
