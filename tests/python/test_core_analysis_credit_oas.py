"""Unit tests for Layer 0 provider-neutral core_analysis.credit_oas and generic history guard."""

from __future__ import annotations

import unittest

from scripts.common.core_analysis.credit_oas import (
    CREDIT_BB_WIDE_BP,
    CREDIT_CCC_BB_TAIL_BP,
    CREDIT_CCC_TAIL_BP,
    CREDIT_OAS_SERIES_PREFIX,
    CreditLadder,
    CreditRegime,
    classify_credit_regime,
    compute_ladder_spreads,
)
from scripts.common.core_analysis.timeseries import history_has_recent_values
from scripts.common.tauric.feeds import tauric_credit_ladder


class TestCoreAnalysisCreditOas(unittest.TestCase):
    """Verify canonical CreditLadder spreads, regime thresholds, and adapter validation."""

    def test_constants(self) -> None:
        self.assertEqual(CREDIT_OAS_SERIES_PREFIX, "ice_bofa_oas")
        self.assertEqual((CREDIT_CCC_TAIL_BP, CREDIT_CCC_BB_TAIL_BP, CREDIT_BB_WIDE_BP), (1000.0, 700.0, 350.0))

    def test_compute_ladder_spreads_decimals_and_missing(self) -> None:
        ladder = CreditLadder(tiers_bp={"BBB": 112.4, "BB": 205.6, "CCC": 875.4}, as_of="2026-12-25")
        s1 = compute_ladder_spreads(ladder, decimals=1)
        self.assertEqual(s1.ccc_bb_bp, 669.8)
        self.assertEqual(s1.hy_ig_bp, 93.2)

        missing = compute_ladder_spreads(CreditLadder(tiers_bp={"BBB": 110.0}))
        self.assertIsNone(missing.ccc_bb_bp)
        self.assertIsNone(missing.hy_ig_bp)

    def test_classify_credit_regime_boundaries(self) -> None:
        self.assertEqual(
            classify_credit_regime(CreditLadder(tiers_bp={"BB": 349.9, "CCC": 999.9})),
            CreditRegime.ORDERLY,
        )
        self.assertEqual(
            classify_credit_regime(CreditLadder(tiers_bp={"BB": 350.0, "CCC": 999.9})),
            CreditRegime.BROAD_HY_WIDENING,
        )
        self.assertEqual(
            classify_credit_regime(CreditLadder(tiers_bp={"BB": 300.0, "CCC": 1000.0})),
            CreditRegime.TAIL_DECOMPRESSION,
        )
        self.assertEqual(
            classify_credit_regime(CreditLadder(tiers_bp={"BB": 200.0, "CCC": 900.0})),
            CreditRegime.TAIL_DECOMPRESSION,
        )

    def test_tauric_credit_ladder_validation_and_prefix_strip(self) -> None:
        ladder, keys = tauric_credit_ladder(
            {
                "data": [
                    {
                        "label": "bbb",
                        "series": {"key": "series:us.credit.oas.bbb"},
                        "latest": {"value": 1.25, "period": {"end": "2026-12-25"}},
                    }
                ]
            },
            allowed_ratings={"BBB"},
            decimals=1,
        )
        self.assertEqual(ladder.tiers_bp, {"BBB": 125.0})
        self.assertEqual(ladder.as_of, "2026-12-25")
        self.assertEqual(keys, {"BBB": "us.credit.oas.bbb"})

        with self.assertRaisesRegex(ValueError, "not a dict"):
            tauric_credit_ladder([])
        with self.assertRaisesRegex(ValueError, "missing data list"):
            tauric_credit_ladder({"data": []})
        with self.assertRaisesRegex(ValueError, "0 valid spreads"):
            tauric_credit_ladder({"data": [{"label": "BBB", "latest": {"value": True}}]})

    def test_history_has_recent_values(self) -> None:
        cols = (("BBB", "bbb_bp"),)
        fresh = {
            "2026-12-22": {"bbb_bp": "110"},
            "2026-12-28": {"bbb_bp": "112"},
        }
        self.assertTrue(history_has_recent_values(fresh, "2026-12-29", cols=cols))
        self.assertFalse(history_has_recent_values({"2026-12-22": {"bbb_bp": "110"}}, "2026-12-29", cols=cols))


if __name__ == "__main__":
    unittest.main()
