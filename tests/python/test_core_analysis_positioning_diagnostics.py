"""Unit tests for Layer 0 positioning_diagnostics (MECE 5-pillar breakdown & 7-item healing checklist)."""

from __future__ import annotations

import unittest

from scripts.common.core_analysis.positioning_diagnostics import (
    PILLAR_SPECS,
    build_healing_checklist,
    decompose_scorecard_pillars,
)


class PositioningDiagnosticsLayer0Test(unittest.TestCase):
    def test_decompose_scorecard_pillars_mece_identity_and_5d_deltas(self) -> None:
        # 9 canonical rows with vol cluster (#1=+2, #3=+1, #6=+2 -> raw +5, capped +3 -> adj=-2)
        rows = [
            ("Vol Term Structure", "live", 2, "why"),
            ("Dispersion / Correlation Pinch", "live", 1, "why"),
            ("Dealer Vol-of-Vol", "live", 1, "why"),
            ("Options Sentiment Split", "live", 0, "why"),
            ("CTA Trend & Convexity", "live", -1, "why"),
            ("Vol-Control Marginal Flow", "live", 2, "why"),
            ("Factor, Breadth & Pod Tape", "live", -2, "why"),
            ("CFTC Fast-Money & Carry COT", "live", 1, "why"),
            ("Liquidity, Real-Rate & Credit Veto", "live", -1, "why"),
        ]
        # Verify MECE partition covers indices 0..8 exactly once
        covered = [idx for _, _, _, idxs, _, _ in PILLAR_SPECS for idx in idxs]
        self.assertEqual(sorted(covered), list(range(9)))

        res = decompose_scorecard_pillars(
            rows,
            vol_cluster_adj=-2,
            prior_pillar_scores={"vol_carry": 0, "factor_futures": -2, "macro_credit": -2},
        )
        self.assertEqual(len(res["pillars"]), 5)
        self.assertEqual(res["by_id"]["vol_carry"]["score"], 3)
        self.assertEqual(res["by_id"]["vol_carry"]["delta_5d"], 3)
        self.assertEqual(res["by_id"]["vol_carry"]["status"], "TAILWIND")
        self.assertEqual(res["by_id"]["dispersion_options"]["score"], 1)
        self.assertIsNone(res["by_id"]["dispersion_options"]["delta_5d"])
        self.assertEqual(res["by_id"]["systematic_flows"]["score"], 1)
        self.assertEqual(res["by_id"]["factor_futures"]["score"], -1)
        self.assertEqual(res["by_id"]["factor_futures"]["delta_5d"], 1)
        self.assertEqual(res["by_id"]["factor_futures"]["status"], "DRAG")
        self.assertEqual(res["by_id"]["macro_credit"]["score"], -1)
        self.assertEqual(res["by_id"]["macro_credit"]["status"], "WATCH")
        # Exact identity: sum(5 pillars) + vol_cluster_adj == sum(9 rows) + vol_cluster_adj
        expected_total = sum(r[2] for r in rows) - 2
        self.assertEqual(sum(p["score"] for p in res["pillars"]) + res["vol_cluster_adj"], expected_total)
        self.assertEqual(res["total"], expected_total)
        self.assertIn("Tailwinds:", res["divergence_note"])
        self.assertIn("Drags/Vetoes:", res["divergence_note"])

    def test_build_healing_checklist_gates_and_visibility(self) -> None:
        # Stress/healing tape -> show=True, flags exact blockers
        chk_stress = build_healing_checklist(
            regime="FRAGILE / TRIGGER CLIFF",
            pm_total=3,
            forced_unwind=False,
            eff_vix_ratio=0.89,
            vix_live_spike=False,
            vvix=88.2,
            vvix_pct_1y=20.0,
            post_crush_healing=True,
            vol_ctrl_flow="NEUTRAL",
            vol_ctrl_delta_21d=25.4,
            primary_cta=-10,
            has_cliff=False,
            has_fresh_breach=True,
            tsmom_5d_chg=-5,
            factor_stress=True,
            sphb_splv_1w=-2.3,
            in_buyback_blackout=False,
            macro_veto_score=-1,
            ovx_alert=False,
        )
        self.assertTrue(chk_stress["show"])
        self.assertEqual(chk_stress["evaluable"], 7)
        by_gate = {it["gate"]: it["status"] for it in chk_stress["items"]}
        self.assertEqual(by_gate["Vol Term Structure"], "PASS")
        self.assertEqual(by_gate["Dealer Vol-of-Vol"], "PASS")
        self.assertEqual(by_gate["Vol-Control Roll-Off"], "PASS")
        self.assertEqual(by_gate["CTA Trend & Cliffs"], "WARN")
        self.assertEqual(by_gate["Factor & Pod Tape"], "FAIL")
        self.assertEqual(by_gate["Corporate Buyback Window"], "PASS")
        self.assertEqual(by_gate["Macro & Credit Veto"], "WARN")
        self.assertEqual(chk_stress["passed"], 4)
        self.assertEqual(chk_stress["failed_gates"], ["Factor & Pod Tape"])
        self.assertIn("blockers: Factor & Pod Tape", chk_stress["verdict"])

        # Clean GOLDILOCKS tape with pm_total >= 2 -> show=False
        chk_calm = build_healing_checklist(
            regime="GOLDILOCKS / GRIND",
            pm_total=6,
            forced_unwind=False,
            eff_vix_ratio=0.82,
            vvix=84.0,
            vol_ctrl_flow="MECHANICAL BUYING",
            primary_cta=40,
            macro_veto_score=0,
        )
        self.assertFalse(chk_calm["show"])
        self.assertEqual(chk_calm["passed"], 7)
        self.assertEqual(chk_calm["failed_gates"], [])


if __name__ == "__main__":
    unittest.main()
