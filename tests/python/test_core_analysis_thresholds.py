"""Unit tests for Layer 0 cross-monitor threshold & TTL SSoT (`core_analysis/thresholds.py`)."""

from __future__ import annotations

import ast
import unittest
from pathlib import Path

from scripts.common.core_analysis import thresholds as th
from scripts.common.core_analysis.credit_oas import CREDIT_CCC_TAIL_BP


class TestCoreAnalysisThresholds(unittest.TestCase):
    def test_monotonic_credit_and_rates_ladders(self) -> None:
        self.assertEqual(th.CROSS_CONTEXT_MAX_AGE_DAYS, 7)
        self.assertLess(th.REAL_10Y_STRESS_PCT, th.US10Y_SQUEEZE_PCT)
        self.assertLess(th.US10Y_SQUEEZE_PCT, th.US10Y_SHOCK_PCT)
        self.assertLess(th.ORCL_CDS_WATCH_BP, th.ORCL_CDS_ELEVATED_BP)
        self.assertLess(th.ORCL_CDS_ELEVATED_BP, th.ORCL_CDS_ACUTE_BP)
        self.assertLess(th.CRWV_CDS_WATCH_BP, th.CRWV_CDS_ELEVATED_BP)
        self.assertLess(th.CRWV_CDS_ELEVATED_BP, th.CRWV_CDS_ACUTE_BP)
        self.assertEqual(th.CCC_OAS_DISTRESSED_BP, CREDIT_CCC_TAIL_BP)
        self.assertEqual(th.HYPERSCALER_BOND_CONTAGION_BP, 85.0)

    def test_monitors_import_shared_cross_context_ttl_instead_of_redeclaring(self) -> None:
        monitors_dir = Path(__file__).resolve().parents[2] / "scripts" / "monitors"
        for name in (
            "monitor_ai_credit.py",
            "monitor_cybersecurity.py",
            "monitor_fedwatch.py",
            "monitor_positioning.py",
            "monitor_stock.py",
        ):
            path = monitors_dir / name
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            imported_from_thresholds = False
            for node in tree.body:
                if isinstance(node, ast.ImportFrom) and node.module == "scripts.common.core_analysis.thresholds":
                    if any(alias.name == "CROSS_CONTEXT_MAX_AGE_DAYS" for alias in node.names):
                        imported_from_thresholds = True
                if isinstance(node, ast.Assign):
                    for target in node.targets:
                        if isinstance(target, ast.Name) and target.id == "CROSS_CONTEXT_MAX_AGE_DAYS":
                            self.fail(f"{name}: locally re-declares CROSS_CONTEXT_MAX_AGE_DAYS instead of importing SSoT")
                if (
                    isinstance(node, ast.AnnAssign)
                    and isinstance(node.target, ast.Name)
                    and node.target.id == "CROSS_CONTEXT_MAX_AGE_DAYS"
                ):
                    self.fail(f"{name}: locally re-declares CROSS_CONTEXT_MAX_AGE_DAYS instead of importing SSoT")
            self.assertTrue(
                imported_from_thresholds,
                f"{name}: must import CROSS_CONTEXT_MAX_AGE_DAYS from scripts.common.core_analysis.thresholds",
            )


if __name__ == "__main__":
    unittest.main()
