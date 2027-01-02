"""Unit tests for Layer 0 market_internals.py (INV-MI-1..2, breadth, Kaufman ER, RSP/QQQ, containment)."""

from __future__ import annotations

import datetime as dt
import unittest

from scripts.common.core_analysis.market_internals import (
    compute_factor_shock_containment,
    compute_kaufman_efficiency_and_calm,
    compute_relative_rotation,
    compute_rotational_breadth,
)


class MarketInternalsLayer0Test(unittest.TestCase):
    def test_rotational_breadth_rejects_defensive_green_trap(self) -> None:
        # INV-MI-1: Red SPY day where utilities/staples/healthcare are green MUST NOT be called healthy rotation
        cyc_red = [
            {"ticker": "XLK", "chg_1d": -1.4, "perf_1m": -2.0, "sma50": -1.0, "sma200": 2.0},
            {"ticker": "XLF", "chg_1d": -0.9, "perf_1m": -1.0, "sma50": 0.5, "sma200": 3.0},
            {"ticker": "XLI", "chg_1d": -0.8, "perf_1m": -0.5, "sma50": 1.0, "sma200": 4.0},
        ]
        def_green = [
            {"ticker": "XLU", "chg_1d": 1.2, "perf_1m": 3.0, "sma50": 2.0, "sma200": 5.0},
            {"ticker": "XLP", "chg_1d": 0.9, "perf_1m": 2.5, "sma50": 1.5, "sma200": 4.0},
            {"ticker": "XLV", "chg_1d": 0.7, "perf_1m": 1.8, "sma50": 1.2, "sma200": 3.0},
        ]
        res_def = compute_rotational_breadth(
            index_chg_1d=-0.80,
            eq_weight_chg_1d=-0.40,  # RSP beats SPY by +0.40%, yet defensives lead cyclicals by +1.97%!
            cyclical_snapshots=cyc_red,
            defensive_snapshots=def_green,
        )
        self.assertEqual(res_def["state"], "DEFENSIVE FLIGHT-TO-SAFETY")
        self.assertLess(res_def["cyc_def_1d"], -1.5)

        # True rotational resilience: SPY red (mega-cap tech hit), RSP beats SPY, cyclicals hold vs defensives
        cyc_firm = [
            {"ticker": "XLF", "chg_1d": 0.4, "perf_1m": 2.0, "sma50": 2.0, "sma200": 5.0},
            {"ticker": "XLI", "chg_1d": 0.5, "perf_1m": 3.0, "sma50": 2.5, "sma200": 6.0},
            {"ticker": "XLB", "chg_1d": 0.3, "perf_1m": 1.5, "sma50": 1.0, "sma200": 3.0},
        ]
        def_flat = [
            {"ticker": "XLU", "chg_1d": 0.1, "perf_1m": 0.5, "sma50": 1.0, "sma200": 2.0},
            {"ticker": "XLP", "chg_1d": 0.0, "perf_1m": 0.2, "sma50": 0.5, "sma200": 1.0},
        ]
        res_rot = compute_rotational_breadth(
            index_chg_1d=-0.65,
            eq_weight_chg_1d=-0.10,
            cyclical_snapshots=cyc_firm,
            defensive_snapshots=def_flat,
        )
        self.assertEqual(res_rot["state"], "ROTATIONAL / NON-SYSTEMIC")
        self.assertAlmostEqual(res_rot["rsp_spy_1d"], 0.55, places=2)

        # Correlated liquidation: both RSP-SPY and Cyc-Def negative on red SPY day
        res_liq = compute_rotational_breadth(
            index_chg_1d=-1.50,
            eq_weight_chg_1d=-1.95,
            cyclical_snapshots=cyc_red,
            defensive_snapshots=def_flat,
        )
        self.assertEqual(res_liq["state"], "CORRELATED LIQUIDATION")

    def test_kaufman_efficiency_bounded_zero_net_and_1y_pct(self) -> None:
        # INV-MI-2: Alternating +1% / -1% yields near-zero net move -> bounded ER near 0.0 (never infinity/blow-up)
        base = dt.date(2026, 1, 2)
        dates = [(base + dt.timedelta(days=i)).isoformat() for i in range(90)]
        series: list[tuple[str, float]] = []
        px = 500.0
        for i, d in enumerate(dates):
            if i < 65:
                # Smooth trend first -> high ER (~0.8..1.0)
                px *= 1.004 if i % 4 != 0 else 0.999
            else:
                # Final 25 sessions: whipsaw alternating +0.8% / -0.8% -> ER near 0.0
                px *= 1.008 if i % 2 == 0 else 1.0 / 1.008
            series.append((d, round(px, 4)))

        res = compute_kaufman_efficiency_and_calm(series, window=21)
        self.assertIsNotNone(res["er_21d"])
        self.assertGreaterEqual(res["er_21d"], 0.0)
        self.assertLessEqual(res["er_21d"], 1.0)
        self.assertLess(res["er_21d"], 0.10)
        self.assertIsNotNone(res["er_21d_pct_1y"])
        self.assertLessEqual(res["er_21d_pct_1y"], 15.0)
        self.assertEqual(res["state"], "PINNED / LOW-EFFICIENCY CHOP")
        self.assertGreaterEqual(res["days_since_1pct_drop"], 20)

    def test_relative_rotation_rsp_qqq_rsi_and_200d(self) -> None:
        base = dt.date(2025, 12, 1)
        dates = [(base + dt.timedelta(days=i)).isoformat() for i in range(220)]
        # RSP steadily outperforms QQQ over the final 30 sessions -> RSI >= 70 & above 200D
        rsp = [(d, 170.0 + (0.5 * (i - 185) if i > 185 else 0.0)) for i, d in enumerate(dates)]
        qqq = [(d, 500.0 - (1.2 * (i - 185) if i > 185 else 0.0)) for i, d in enumerate(dates)]
        rot = compute_relative_rotation(rsp, qqq)
        self.assertEqual(rot["obs"], 220)
        self.assertIsNotNone(rot["rsi_14"])
        self.assertGreaterEqual(rot["rsi_14"], 70.0)
        self.assertGreater(rot["ma200_dist_pct"], 7.0)
        self.assertEqual(rot["state"], "TECH/AI ROTATIONAL WASHOUT")

    def test_factor_shock_containment_isolated_vs_contagion(self) -> None:
        base = dt.date(2026, 10, 1)
        dates = [(base + dt.timedelta(days=i)).isoformat() for i in range(30)]
        # Contained: SMH drops -12% over final 5 days while SPY is flat (-0.3%)
        spy_flat = [(d, 600.0 if i < 25 else 598.2) for i, d in enumerate(dates)]
        smh_drop = [(d, 250.0 if i < 25 else 250.0 * (0.97 ** (i - 24))) for i, d in enumerate(dates)]
        c_iso = compute_factor_shock_containment(spy_flat, {"SMH": smh_drop})
        self.assertEqual(c_iso["state"], "CONTAINED FACTOR SHOCK")
        self.assertGreaterEqual(c_iso["factors"]["SMH"]["shock_days_60d"], 4)

        # Contagion: both SMH and SPY drop sharply
        spy_drop = [(d, 600.0 if i < 25 else 600.0 * (0.99 ** (i - 24))) for i, d in enumerate(dates)]
        c_sys = compute_factor_shock_containment(spy_drop, {"SMH": smh_drop})
        self.assertEqual(c_sys["state"], "SYSTEMIC CONTAGION")


if __name__ == "__main__":
    unittest.main()
