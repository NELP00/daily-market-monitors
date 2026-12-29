import datetime as dt
import re
import unittest

from scripts.monitors import monitor_gpu_rent as mg

NOW = dt.datetime(2026, 12, 26, 22, 20, tzinfo=dt.timezone.utc)


def _build(nebius=None):
    return mg.build_markdown(nebius or {}, {}, {}, {}, {}, {}, [], [], [], [], NOW)


class TestMonitorGpuRent(unittest.TestCase):
    def test_degrades_gracefully_with_no_provider_data(self):
        md = _build()
        self.assertIn("Cloud GPU Rental Pricing Briefing — 2026-12-27 06:20 HKT", md)
        self.assertIn("_No recent headlines found._", md)

    def test_coverage_boundary_is_domain_specific_and_last_section(self):
        md = _build()
        self.assertIn("Coverage Boundary — What Free Public Data Cannot Observe", md)
        boundary = md.split("### Coverage Boundary", 1)[1]
        self.assertIn("Take-or-Pay", boundary)
        self.assertIn("Utilization", boundary)
        # Must be the final `###` section (before the footer) per the repo contract.
        self.assertNotIn("\n### ", boundary)

    def test_summary_rows_match_dashboard_regexes(self):
        # web/server.js extractSummaryMetrics parses `| **B200** | **$x**` style rows.
        md = _build({"B200": {"on_demand": 8.5}, "H200 SXM": {"on_demand": 5.4}, "H100 SXM": {"on_demand": 4.5}})
        for gpu, px in (("B200", "8.50"), ("H200 SXM", "5.40"), ("H100 SXM", "4.50")):
            self.assertTrue(
                re.search(rf"\|\s*\*\*{re.escape(gpu)}\*\*\s*\|\s*\*\*\${px}\*\*", md),
                f"{gpu} summary row missing or reformatted",
            )

    def test_collateral_regime_classification_and_provenance_order(self):
        # DATA UNAVAILABLE when no index/settle/history exist
        r_na = mg.evaluate_gpu_collateral_regime({}, [], [])
        self.assertEqual(r_na["regime"], "DATA UNAVAILABLE")
        self.assertFalse(r_na["impaired"])

        # STABLE / FIRM with modest List->Settle discount and flat index
        r_ok = mg.evaluate_gpu_collateral_regime(
            {"B300": {"latest": 10.0, "settle_latest": 8.5}},
            [],
            [{"date": "2026-11-26", "b300_idx": "10.0"}, {"date": "2026-12-26", "b300_idx": "9.9"}],
        )
        self.assertEqual(r_ok["regime"], "STABLE / FIRM")
        self.assertFalse(r_ok["impaired"])

        # SOFTENING — WATCH on -5.5% drift or -22% List->Settle
        r_soft = mg.evaluate_gpu_collateral_regime(
            {"B200": {"latest": 10.0, "settle_latest": 7.8}},
            [],
            [{"date": "2026-11-26", "b200_idx": "10.0"}, {"date": "2026-12-26", "b200_idx": "9.45"}],
        )
        self.assertEqual(r_soft["regime"], "SOFTENING — WATCH")
        self.assertFalse(r_soft["impaired"])

        # IMPAIRED on <= -8% 30D settle drift
        hist = [
            {"date": "2026-11-26", "settle_b300": "10.00"},
            {"date": "2026-12-03", "settle_b300": "9.80"},
            {"date": "2026-12-10", "settle_b300": "9.50"},
            {"date": "2026-12-17", "settle_b300": "9.20"},
            {"date": "2026-12-26", "settle_b300": "9.00"},
        ]
        r_imp_drift = mg.evaluate_gpu_collateral_regime({"B300": {"latest": 10.0, "settle_latest": 9.0}}, hist, [])
        self.assertEqual(r_imp_drift["regime"], "IMPAIRED — 0.75x NEOCLOUD HAIRCUT")
        self.assertTrue(r_imp_drift["impaired"])
        self.assertLessEqual(r_imp_drift["worst_drift_pct"], -8.0)

        # IMPAIRED on <= -30% List->Settle discount even with zero history
        r_imp_lts = mg.evaluate_gpu_collateral_regime({"H100 SXM": {"latest": 5.0, "settle_latest": 3.4}}, [], [])
        self.assertEqual(r_imp_lts["regime"], "IMPAIRED — 0.75x NEOCLOUD HAIRCUT")
        self.assertTrue(r_imp_lts["impaired"])
        self.assertLessEqual(r_imp_lts["worst_lts_pct"], -30.0)

        # Markdown contains Collateral Regime banner and Feed Provenance strictly BEFORE Coverage Boundary
        md = mg.build_markdown(
            {"B200": {"on_demand": 8.5}},
            {},
            {},
            {},
            {},
            {"H100 SXM": {"latest": 5.0, "settle_latest": 3.4}},
            [],
            [],
            [],
            [],
            NOW,
        )
        self.assertIn("> **Collateral Regime: `IMPAIRED — 0.75x NEOCLOUD HAIRCUT`**", md)
        self.assertIn("### Feed Provenance & Health", md)
        self.assertLess(md.index("### Feed Provenance & Health"), md.index("### Coverage Boundary"))


if __name__ == "__main__":
    unittest.main()
