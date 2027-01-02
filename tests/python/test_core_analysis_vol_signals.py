"""Unit tests for Layer 0 vol_signals, Layer 1 25D skew extraction, and forward-return evaluator."""

from __future__ import annotations

import datetime as dt
import unittest

from scripts.common.core_analysis.vol_signals import (
    DeskAlert,
    compute_spot_vol_euphoria,
    compute_vol_divergence_regime,
    detect_post_crush_vrp_healing,
    resolve_desk_banner_precedence,
)
from scripts.common.tauric.feeds import extract_chain_25d_skew
from scripts.ops.eval_positioning_signals import evaluate_signals, render_evaluation_markdown


class VolSignalsLayer0Test(unittest.TestCase):
    def test_detect_post_crush_vrp_healing_rolloff_linkage(self) -> None:
        # Active when 21D VRP <= -2, 5D VRP > 0, contango < 1.0, and roll-off projects buying
        res = detect_post_crush_vrp_healing(
            vrp_21d=-4.8,
            vrp_5d=2.4,
            delta_5d_pp=2.1,
            delta_21d_pp=16.5,
            vix_ratio=0.87,
            vix_5d_chg=-3.2,
        )
        self.assertTrue(res["active"])
        self.assertTrue(res["vix_crush_confirmed"])
        self.assertTrue(res["rolloff_bid"])
        self.assertIn("Post-Crush VRP Healing", res["note"])
        self.assertIn("+16.5pp", res["note"])

        # Inactive if backwardation (vix_ratio >= 1.0)
        bk = detect_post_crush_vrp_healing(
            vrp_21d=-4.8, vrp_5d=2.4, delta_5d_pp=2.1, delta_21d_pp=16.5, vix_ratio=1.02, vix_5d_chg=-3.2
        )
        self.assertFalse(bk["active"])

        # Inactive if roll-off does NOT project buying (single source of truth with roll-off schedule)
        no_bid = detect_post_crush_vrp_healing(
            vrp_21d=-4.8, vrp_5d=2.4, delta_5d_pp=0.5, delta_21d_pp=4.0, vix_ratio=0.87, vix_5d_chg=-3.2
        )
        self.assertFalse(no_bid["active"])

        # Inactive if 5D VRP still negative (realized vol not yet decayed below implied)
        still_hot = detect_post_crush_vrp_healing(
            vrp_21d=-4.8, vrp_5d=-1.0, delta_5d_pp=2.1, delta_21d_pp=16.5, vix_ratio=0.87, vix_5d_chg=-3.2
        )
        self.assertFalse(still_hot["active"])

    def test_compute_spot_vol_euphoria_42d_percentile_and_burst(self) -> None:
        base = dt.date(2026, 1, 2)
        dates = [(base + dt.timedelta(days=i)).isoformat() for i in range(120)]
        # First 75 sessions: calm normal spot-up/vol-down regime
        spot: list[tuple[str, float]] = []
        vol: list[tuple[str, float]] = []
        px, vx = 500.0, 15.0
        for i, d in enumerate(dates):
            if i < 78:
                if i % 2 == 0:
                    px *= 1.004
                    vx = max(12.0, vx - 0.3)
                else:
                    px *= 0.997
                    vx += 0.25
            else:
                # Final 42 sessions: frequent spot-up + vol-up call chasing
                if i % 2 == 0:
                    px *= 1.006
                    vx += 0.45
                else:
                    px *= 0.998
                    vx = max(13.0, vx - 0.15)
            spot.append((d, round(px, 2)))
            vol.append((d, round(vx, 2)))

        res = compute_spot_vol_euphoria(spot, vol)
        self.assertTrue(res["sufficient_sample"])
        self.assertGreaterEqual(res["up_days"], 15)
        self.assertGreaterEqual(res["rate_pct"], 80.0)
        self.assertIsNotNone(res["pct_1y"])
        self.assertGreaterEqual(res["pct_1y"], 95.0)
        self.assertTrue(res["euphoria_active"])

        # Short sample (<8 up days) without latest burst -> inactive
        short_s = [("2026-12-20", 100.0), ("2026-12-21", 100.3), ("2026-12-22", 100.2)]
        short_v = [("2026-12-20", 15.0), ("2026-12-21", 15.4), ("2026-12-22", 15.1)]
        res_short = compute_spot_vol_euphoria(short_s, short_v)
        self.assertFalse(res_short["sufficient_sample"])
        self.assertFalse(res_short["euphoria_active"])

        # Acute single-session burst (+0.8% spot & +0.7 vol pts) fires latest_burst
        burst_s = [("2026-12-21", 100.0), ("2026-12-22", 100.8)]
        burst_v = [("2026-12-21", 15.0), ("2026-12-22", 15.7)]
        res_burst = compute_spot_vol_euphoria(burst_s, burst_v)
        self.assertTrue(res_burst["latest_burst"])
        self.assertTrue(res_burst["euphoria_active"])

    def test_compute_vol_divergence_regime_and_ovx_alert(self) -> None:
        r_sys = compute_vol_divergence_regime(
            vxn_spread=6.0, vxn_spread_pct=75.0, rvx_spread_pct=70.0, vix_pct=85.0, ovx_pct=92.0,
            spy_skew_25d=5.2, qqq_skew_25d=7.1,
        )
        self.assertEqual(r_sys["regime"], "BROAD SYSTEMIC STRESS")
        self.assertTrue(r_sys["ovx_alert"])
        self.assertAlmostEqual(r_sys["skew_25d_diff"], 1.9, places=1)

        r_idio = compute_vol_divergence_regime(
            vxn_spread=6.5, vxn_spread_pct=88.0, rvx_spread_pct=40.0, vix_pct=45.0, ovx_pct=50.0
        )
        self.assertEqual(r_idio["regime"], "IDIOSYNCRATIC TECH/SEMI STRESS")
        self.assertFalse(r_idio["ovx_alert"])

        r_macro = compute_vol_divergence_regime(
            vxn_spread=2.0, vxn_spread_pct=20.0, rvx_spread_pct=30.0, vix_pct=75.0, ovx_pct=60.0
        )
        self.assertEqual(r_macro["regime"], "MACRO INDEX HEDGE BID")

        r_norm = compute_vol_divergence_regime(
            vxn_spread=3.0, vxn_spread_pct=50.0, rvx_spread_pct=50.0, vix_pct=40.0, ovx_pct=40.0
        )
        self.assertEqual(r_norm["regime"], "NORMAL")

    def test_resolve_desk_banner_precedence_rules(self) -> None:
        # Tier 1 suppresses Tier 3 constructive banners (no contradictory buy-the-dip under forced unwind)
        res_t1 = resolve_desk_banner_precedence([
            DeskAlert(3, "post_crush_vrp", "Post-Crush VRP Healing", "constructive"),
            DeskAlert(1, "forced_unwind", "Forced unwind active", "defensive"),
            DeskAlert(2, "ovx_shock", "OVX shock", "defensive"),
            DeskAlert(4, "exec_0", "Thin tape", "neutral"),
        ])
        self.assertEqual([a["code"] for a in res_t1["active"]], ["forced_unwind", "ovx_shock", "exec_0"])
        self.assertEqual(res_t1["suppressed_codes"], ["post_crush_vrp"])
        self.assertEqual(res_t1["highest_tier"], 1)

        # Tier 2 without Tier 1 preserves Tier 3 constructive alert with macro/energy veto caveat
        res_t2 = resolve_desk_banner_precedence([
            DeskAlert(3, "post_crush_vrp", "Post-Crush VRP Healing", "constructive"),
            DeskAlert(2, "ovx_shock", "OVX >= 90th", "defensive"),
        ])
        self.assertEqual(res_t2["suppressed_codes"], [])
        self.assertEqual(len(res_t2["active"]), 2)
        self.assertIn("capped by Tier 2 macro/energy veto", res_t2["active"][1]["text"])

    def test_extract_chain_25d_skew_helper(self) -> None:
        payload = {
            "underlying": {"close": 600.0},
            "data": [
                {"contract": {"right": "call", "strike": 600.0, "expiry": "2027-02-19"}, "implied_volatility": 0.16, "delta": 0.50},
                {"contract": {"right": "put", "strike": 600.0, "expiry": "2027-02-19"}, "implied_volatility": 0.18, "delta": -0.50},
                {"contract": {"right": "call", "strike": 620.0, "expiry": "2027-02-19"}, "implied_volatility": 0.145, "delta": 0.24},
                {"contract": {"right": "put", "strike": 575.0, "expiry": "2027-02-19"}, "implied_volatility": 0.205, "delta": -0.26},
            ],
        }
        sk = extract_chain_25d_skew(payload)
        self.assertAlmostEqual(sk["atm_iv_pct"], 17.0, places=1)
        self.assertAlmostEqual(sk["skew_25d_pts"], 6.0, places=1)
        self.assertEqual(sk["expiry"], "2027-02-19")

        # Out-of-tolerance deltas (>0.15 away from ±0.25) return None skew
        bad_delta = {
            "underlying": {"close": 600.0},
            "data": [
                {"contract": {"right": "call", "strike": 600.0}, "implied_volatility": 0.16, "delta": 0.55},
                {"contract": {"right": "put", "strike": 600.0}, "implied_volatility": 0.18, "delta": -0.55},
            ],
        }
        self.assertIsNone(extract_chain_25d_skew(bad_delta)["skew_25d_pts"])

    def test_eval_positioning_signals_forward_returns_no_lookahead(self) -> None:
        base = dt.date(2026, 9, 1)
        rows = []
        for i in range(30):
            d = (base + dt.timedelta(days=i)).isoformat()
            rows.append({
                "date": d,
                "spy_price": f"{100.0 + i:.2f}",
                "qqq_price": f"{200.0 + 2 * i:.2f}",
                "smh_price": f"{300.0 + 3 * i:.2f}",
                # Trigger on index 0 (has T+5 and T+21) and index 28 (too close to tail: neither T+5 nor T+21)
                "post_crush_vrp_healing": "1" if i in (0, 28) else "0",
            })
        rep = evaluate_signals(rows, min_sessions=60)
        self.assertEqual(rep["total_sessions"], 30)
        pc = next(s for s in rep["signals"] if s["signal"] == "post_crush_vrp_healing")
        self.assertEqual(pc["triggered"], 2)
        self.assertIn("COLLECTING (30/60d)", pc["status"])
        # Only index 0 has valid T+5 (105/100 - 1 = +5.00%) and T+21 (121/100 - 1 = +21.00%)
        self.assertEqual(pc["assets"]["SPY"][5]["n"], 1)
        self.assertAlmostEqual(pc["assets"]["SPY"][5]["mean_pct"], 5.0, places=2)
        self.assertAlmostEqual(pc["assets"]["SPY"][21]["mean_pct"], 21.0, places=2)
        self.assertAlmostEqual(pc["assets"]["SMH"][5]["mean_pct"], 5.0, places=2)
        md = render_evaluation_markdown(rep)
        self.assertIn("Positioning Signal Forward-Return Calibration Audit", md)
        self.assertIn("`post_crush_vrp_healing`", md)


if __name__ == "__main__":
    unittest.main()
