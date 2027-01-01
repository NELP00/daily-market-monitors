"""Unit tests for Layer 0 core_analysis.cds and Layer 1 gloom adapter."""

from __future__ import annotations

import unittest

from pydantic import ValidationError

from scripts.common.adapters.gloom import GloomCdsSnapshot
from scripts.common.core_analysis.cds import CdsObservation


class TestCoreAnalysisCds(unittest.TestCase):
    """Verify provider-neutral CdsObservation and L1 GloomCdsSnapshot conversion."""

    def test_snapshot_to_observation(self) -> None:
        snap = GloomCdsSnapshot(date="2026-12-28", spread_bp=356.6, change_bp=-2.5, trades=8)
        obs = snap.to_observation()
        self.assertEqual(
            obs,
            CdsObservation(date="2026-12-28", spread_bp=356.6, change_bp=-2.5, trades=8),
        )

    def test_snapshot_forbids_extra_fields(self) -> None:
        with self.assertRaises(ValidationError):
            GloomCdsSnapshot(date="2026-12-28", spread_bp=356.6, vendor_junk=1)  # type: ignore[call-arg]


if __name__ == "__main__":
    unittest.main()
