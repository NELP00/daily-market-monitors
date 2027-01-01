"""Unit tests for Layer 0 provider-neutral core_analysis.move and core_analysis.timeseries."""

from __future__ import annotations

import unittest

from scripts.common.core_analysis.move import (
    MOVE_ACUTE_CUTOFF,
    MOVE_ELEVATED_CUTOFF,
    MOVE_MODERATE_CUTOFF,
    MOVE_REGIME_CUTOFFS,
    MOVE_SERIES_ID,
    MoveObservation,
    MoveRegime,
    classify_move_regime,
    summarize_move,
)
from scripts.common.core_analysis.timeseries import calendar_delta, compute_percentile, rms_annualized_vol
from scripts.common.tauric.feeds import tauric_move_observations


class TestCoreAnalysisMove(unittest.TestCase):
    """Verify canonical MOVE series metadata, regime cutoffs, and dual 1W change fields (D3)."""

    def test_series_id_and_cutoffs(self) -> None:
        self.assertEqual(MOVE_SERIES_ID, "ice_bofa_move")
        self.assertEqual((MOVE_MODERATE_CUTOFF, MOVE_ELEVATED_CUTOFF, MOVE_ACUTE_CUTOFF), (85.0, 100.0, 120.0))
        self.assertEqual(
            MOVE_REGIME_CUTOFFS,
            ((120.0, "ACUTE"), (100.0, "ELEVATED"), (85.0, "MODERATE")),
        )

    def test_classify_move_regime_boundaries(self) -> None:
        cases = [
            (0.0, MoveRegime.CONTAINED),
            (84.99, MoveRegime.CONTAINED),
            (85.0, MoveRegime.MODERATE),
            (99.99, MoveRegime.MODERATE),
            (100.0, MoveRegime.ELEVATED),
            (119.99, MoveRegime.ELEVATED),
            (120.0, MoveRegime.ACUTE),
            (165.5, MoveRegime.ACUTE),
        ]
        for level, expected in cases:
            with self.subTest(level=level):
                self.assertEqual(classify_move_regime(level), expected)

    def test_summarize_move_dual_1w_definitions_and_sorting(self) -> None:
        # Unsorted input; 5-bar delta differs from 7-day calendar window.
        obs = [
            MoveObservation(date="2026-12-25T16:00:00Z", level=100.00),
            MoveObservation(date="2026-12-18", level=91.00),  # 7 calendar days prior
            MoveObservation(date="2026-12-24", level=96.00),
            MoveObservation(date="2026-12-23", level=95.00),
            MoveObservation(date="2026-12-22", level=94.00),
            MoveObservation(date="2026-12-21", level=93.00),
            MoveObservation(date="2026-12-19", level=92.00),
            MoveObservation(date="2026-12-17", level=90.00),
        ]
        summary = summarize_move(obs)
        self.assertEqual(summary.date, "2026-12-25T16:00:00Z")
        self.assertEqual(summary.spot, 100.0)
        self.assertEqual(summary.bars, 8)
        self.assertEqual(summary.chg_1w_bars, 8.0)  # 100 - 92 (vals[-6])
        self.assertEqual(summary.chg_1w_calendar, 9.0)  # 100 - 91 (7d calendar)
        self.assertEqual(summary.chg_1m_bars, 10.0)  # fallback vals[0] when <22 bars
        self.assertEqual(summary.pct_60d, 100.0)
        self.assertEqual(summary.regime, MoveRegime.ELEVATED)

    def test_summarize_move_empty_raises(self) -> None:
        with self.assertRaises(ValueError):
            summarize_move([])

    def test_tauric_move_observations_validation(self) -> None:
        with self.assertRaisesRegex(ValueError, "missing data list"):
            tauric_move_observations({})
        with self.assertRaisesRegex(ValueError, "0 valid bars"):
            tauric_move_observations({"data": [{"date": "2026-12-25", "close": -1.0}]})

    def test_stats_helpers(self) -> None:
        self.assertEqual(compute_percentile(20.0, [10.0, 20.0, 30.0, 40.0]), 50.0)
        self.assertIsNone(compute_percentile(10.0, []))
        self.assertIsNone(rms_annualized_vol([]))
        self.assertEqual(
            calendar_delta({"2026-12-18": 90.0, "2026-12-25": 97.25}, "2026-12-25", 5, 10, 7, decimals=2),
            7.25,
        )
        self.assertIsNone(calendar_delta({"2026-12-25": 97.25}, "2026-12-25", 5, 10, 7))


if __name__ == "__main__":
    unittest.main()
