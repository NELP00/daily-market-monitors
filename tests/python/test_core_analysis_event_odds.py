"""Unit tests for Layer 0 provider-neutral core_analysis.event_odds."""

from __future__ import annotations

import math
import unittest

from scripts.common.core_analysis.event_odds import (
    BinaryEventQuote,
    ThresholdQuote,
    enforce_monotone_survival,
    format_book_liquidity_tag,
    interpolate_survival_quantile,
    is_liquid_event_quote,
    summarize_survival_curve,
)


class TestCoreAnalysisEventOdds(unittest.TestCase):
    def test_liquidity_tag_and_gating(self) -> None:
        self.assertEqual(format_book_liquidity_tag(543_837.0, 1.0), "Liquid (544k OI)")
        self.assertEqual(format_book_liquidity_tag(29_665.0, 2.5), "Mod (30k OI)")
        self.assertEqual(format_book_liquidity_tag(26_708.0, 4.5), "Mod (27k OI) · 4¢ spd")
        self.assertEqual(format_book_liquidity_tag(8_400.0, 6.0), "Thin (8k OI) · 6¢ spd")
        self.assertEqual(format_book_liquidity_tag(500.0, 1.0), "Thin (500 OI)")

        self.assertTrue(is_liquid_event_quote(544_000.0, 1.0))
        self.assertFalse(is_liquid_event_quote(20_000.0, 1.0))
        self.assertFalse(is_liquid_event_quote(200_000.0, 5.0))
        self.assertFalse(is_liquid_event_quote(float("nan"), 1.0))

        q_liq = BinaryEventQuote("2027 US Recession", "EV-27", 29.5, spread_cents=1.0, open_interest=544_000.0)
        q_thin = BinaryEventQuote("2027 US Recession", "EV-27", 55.0, spread_cents=8.0, open_interest=10_000.0)
        self.assertTrue(q_liq.is_liquid)
        self.assertFalse(q_thin.is_liquid)

    def test_pava_enforces_non_increasing_survival_and_rejects_nonfinite(self) -> None:
        raw = [
            (3.0, 0.90),
            (3.1, 0.60),
            (3.2, 0.70),  # inversion vs 3.1 -> pooled to 0.65
            (3.3, 0.30),
            (float("nan"), 0.50),
            (3.4, float("inf")),
        ]
        curve = enforce_monotone_survival(raw)
        self.assertEqual([x for x, _ in curve], [3.0, 3.1, 3.2, 3.3])
        self.assertAlmostEqual(curve[1][1], 0.65, places=6)
        self.assertAlmostEqual(curve[2][1], 0.65, places=6)
        for i in range(len(curve) - 1):
            self.assertGreaterEqual(curve[i][1], curve[i + 1][1])

    def test_interpolate_survival_quantile_and_bounds(self) -> None:
        curve = [(3.2, 0.805), (3.3, 0.355)]
        med = interpolate_survival_quantile(curve, 0.50)
        self.assertIsNotNone(med)
        assert med is not None
        self.assertAlmostEqual(med, 3.2 + (0.305 / 0.450) * 0.1, places=5)
        # Never extrapolate outside observed probability span
        self.assertIsNone(interpolate_survival_quantile(curve, 0.95))
        self.assertIsNone(interpolate_survival_quantile(curve, 0.10))
        self.assertIsNone(interpolate_survival_quantile([], 0.50))

    def test_summarize_survival_curve_median_iqr_tails_and_active_body_spread(self) -> None:
        quotes = [
            ThresholdQuote(-50_000.0, 0.935, spread_cents=1.0, open_interest=2_300.0, volume_24h=200.0),
            ThresholdQuote(0.0, 0.855, spread_cents=1.0, open_interest=6_200.0, volume_24h=1_500.0),
            ThresholdQuote(25_000.0, 0.745, spread_cents=1.0, open_interest=1_600.0, volume_24h=800.0),
            ThresholdQuote(50_000.0, 0.660, spread_cents=4.0, open_interest=800.0, volume_24h=400.0),
            ThresholdQuote(75_000.0, 0.575, spread_cents=5.0, open_interest=1_500.0, volume_24h=1_100.0),
            ThresholdQuote(100_000.0, 0.360, spread_cents=4.0, open_interest=1_700.0, volume_24h=1_200.0),
            ThresholdQuote(125_000.0, 0.275, spread_cents=1.0, open_interest=500.0, volume_24h=300.0),
            ThresholdQuote(150_000.0, 0.170, spread_cents=4.0, open_interest=2_000.0, volume_24h=700.0),
            # Dead wide quote should be ignored when tighter quotes exist
            ThresholdQuote(200_000.0, 0.500, spread_cents=80.0, open_interest=0.0, volume_24h=0.0),
            # Non-finite quote should be skipped cleanly
            ThresholdQuote(math.nan, 0.500, spread_cents=1.0, open_interest=100.0),
        ]
        summary = summarize_survival_curve(quotes, above_thresholds=(100_000.0,), below_thresholds=(0.0,))
        self.assertIsNotNone(summary.implied_median)
        assert summary.implied_median is not None
        self.assertAlmostEqual(summary.implied_median, 83_720.9, delta=10.0)
        self.assertIsNotNone(summary.iqr_low)
        self.assertIsNotNone(summary.iqr_high)
        self.assertAlmostEqual(summary.tail_above[100_000.0], 36.0, places=1)
        self.assertAlmostEqual(summary.tail_below[0.0], 14.5, places=1)
        self.assertEqual(summary.quote_count, 8)
        self.assertAlmostEqual(summary.total_open_interest, 16_600.0, places=1)
        self.assertEqual(summary.median_spread_cents, 2.5)


if __name__ == "__main__":
    unittest.main()
