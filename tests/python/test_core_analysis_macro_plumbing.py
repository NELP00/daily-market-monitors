"""Unit tests for Layer 0 calendar-filtered SOFR-IORB, 30Y/FCI impulse, and IGV spillover."""

from __future__ import annotations

import datetime as dt
import unittest

from scripts.common.core_analysis.macro_plumbing import (
    evaluate_long_end_and_fci_impulse,
    evaluate_repo_funding_stress,
    evaluate_software_private_credit_spillover,
    is_calendar_turn_date,
)


class MacroPlumbingLayer0Test(unittest.TestCase):
    def test_is_calendar_turn_date_month_and_quarter_ends(self) -> None:
        self.assertTrue(is_calendar_turn_date(dt.date(2026, 12, 31)))
        self.assertTrue(is_calendar_turn_date(dt.date(2026, 12, 30)))
        self.assertTrue(is_calendar_turn_date(dt.date(2026, 1, 1)))
        self.assertTrue(is_calendar_turn_date(dt.date(2026, 9, 30)))
        # Mid-month business day is not a calendar turn
        self.assertFalse(is_calendar_turn_date(dt.date(2026, 11, 12)))

    def test_repo_funding_stress_calendar_filter_vs_3d_persistence(self) -> None:
        # 1. Single-day year-end spike (>= +10bp vs IORB) -> FILTERED (no false alarm)
        turn_spike = [
            ("2026-12-28", 4.18, 4.24),
            ("2026-12-29", 4.19, 4.25),
            ("2026-12-30", 4.28, 4.38),
        ]
        res_turn = evaluate_repo_funding_stress(turn_spike, iorb_rate=4.15, effr_rate=4.16)
        self.assertEqual(res_turn["state"], "MONTH/QUARTER-END TURN (FILTERED)")
        self.assertFalse(res_turn["alert_active"])
        self.assertAlmostEqual(res_turn["sofr_iorb_bp"], 13.0, places=1)
        self.assertEqual(res_turn["persist_days"], 1)

        # 2. Persistent >=3 sessions >= +10bp vs IORB -> fires EVEN across month-end
        persist_3d = [
            ("2026-12-28", 4.26, 4.36),
            ("2026-12-29", 4.27, 4.38),
            ("2026-12-30", 4.29, 4.40),
        ]
        res_3d = evaluate_repo_funding_stress(persist_3d, iorb_rate=4.15, effr_rate=4.16)
        self.assertEqual(res_3d["state"], "REPO FUNDING TIGHTENING")
        self.assertTrue(res_3d["alert_active"])
        self.assertEqual(res_3d["persist_days"], 3)

        # 3. Mid-month non-turn 1d spike with high p99 (>= +20bp vs IORB) -> fires tightening
        mid_acute = [
            ("2026-11-11", 4.18, 4.24),
            ("2026-11-12", 4.27, 4.40),
        ]
        res_mid = evaluate_repo_funding_stress(mid_acute, iorb_rate=4.15)
        self.assertEqual(res_mid["state"], "REPO FUNDING TIGHTENING")
        self.assertTrue(res_mid["alert_active"])

        # 4. Orderly repo (<4bp vs IORB)
        orderly = [("2026-11-12", 4.16, 4.21)]
        res_ok = evaluate_repo_funding_stress(orderly, iorb_rate=4.15)
        self.assertEqual(res_ok["state"], "ORDERLY")
        self.assertFalse(res_ok["alert_active"])

    def test_long_end_equity_competition_and_fci_impulse(self) -> None:
        # 28 weekly NFCI prints easing from -0.20 to -0.45 (-0.25 over 13w)
        base_d = dt.date(2026, 6, 1)
        fci_series = [
            ((base_d + dt.timedelta(days=7 * i)).isoformat(), round(-0.20 - 0.01 * i, 3))
            for i in range(28)
        ]
        res = evaluate_long_end_and_fci_impulse(
            5.05,
            2.65,
            fci_series=fci_series,
            real10_chg_63d_bp=-30.0,
            real10_chg_126d_bp=-45.0,
        )
        self.assertTrue(res["equity_competition_active"])
        self.assertEqual(res["long_end_state"], "EQUITY COMPETITION ACTIVE")
        self.assertEqual(res["fci_impulse_state"], "EASING IMPULSE (TAILWIND)")
        self.assertAlmostEqual(res["fci_13w_chg"], -0.13, places=2)

        # Fallback to 63D 10Y real yield impulse when NFCI unavailable
        res_fb = evaluate_long_end_and_fci_impulse(4.50, 2.15, real10_chg_63d_bp=32.0)
        self.assertFalse(res_fb["equity_competition_active"])
        self.assertEqual(res_fb["long_end_state"], "CONTAINED")
        self.assertEqual(res_fb["fci_impulse_state"], "RATES TIGHTENING IMPULSE")

    def test_software_to_private_credit_spillover_states(self) -> None:
        # 1. Both software and private credit stressed -> SPILLOVER
        sp = evaluate_software_private_credit_spillover(-9.5, -5.2, -10.4, -6.0, igv_sma200=-7.0)
        self.assertTrue(sp["spillover_active"])
        self.assertEqual(sp["state"], "SOFTWARE → PRIVATE-CREDIT SPILLOVER")

        # 2. Software down, private credit firm -> CONTAINED
        ct = evaluate_software_private_credit_spillover(-8.0, 0.5, 1.2, 0.4)
        self.assertFalse(ct["spillover_active"])
        self.assertEqual(ct["state"], "SOFTWARE DRAWDOWN (CREDIT CONTAINED)")

        # 3. Private credit stressed, software firm -> IDIOSYNCRATIC
        id_s = evaluate_software_private_credit_spillover(3.5, -5.5, -9.0, -6.2)
        self.assertFalse(id_s["spillover_active"])
        self.assertEqual(id_s["state"], "PRIVATE-CREDIT IDIOSYNCRATIC STRESS")


if __name__ == "__main__":
    unittest.main()
