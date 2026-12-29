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


if __name__ == "__main__":
    unittest.main()
