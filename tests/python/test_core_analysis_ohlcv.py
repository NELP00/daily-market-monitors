"""Unit tests for Layer 0 core_analysis.ohlcv and Layer 1 ohlcv_adapters."""

from __future__ import annotations

import datetime as dt
import math
import unittest

from scripts.common.core_analysis.ohlcv import OhlcvBar, compute_ohlcv_core
from scripts.common.ohlcv_adapters import coerce_ohlcv_bars


class TestCoreAnalysisOhlcv(unittest.TestCase):
    """Verify typed OhlcvBar core math and L1 dict/string coercion separation."""

    def test_coerce_ohlcv_bars_cleans_strings_sorts_and_dedups_first_seen(self) -> None:
        raw = [
            {"date": "2026-11-02T16:00:00Z", "open": "$101.00", "high": "$103.50", "low": "$100.25", "close": "$102.00%", "volume": "1,250"},
            {"date": "2026-11-01", "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5, "volume": 1000},
            {"date": "2026-11-02", "open": "$999.00", "close": "$999.00", "volume": "1"},  # duplicate after first-seen -> ignored
            {"date": "2026-11-03", "close": 0.0},  # non-positive -> ignored
            {"date": "", "close": 105.0},  # blank date -> ignored
        ]
        bars = coerce_ohlcv_bars(raw)
        self.assertEqual(
            bars,
            [
                OhlcvBar(date="2026-11-01", close=100.5, open=100.0, high=101.0, low=99.0, volume=1000),
                OhlcvBar(date="2026-11-02", close=102.0, open=101.0, high=103.5, low=100.25, volume=1250),
            ],
        )

    def test_compute_ohlcv_core_on_typed_bars_handles_unsorted_and_nonfinite(self) -> None:
        base = dt.date(2026, 10, 1)
        bars: list[OhlcvBar] = []
        px = 100.0
        for i in range(25):
            px *= 1.01 if i % 2 == 0 else 0.992
            bars.append(
                OhlcvBar(
                    date=(base + dt.timedelta(days=i)).isoformat(),
                    close=px,
                    open=px * 0.998,
                    high=px * 1.01,
                    low=px * 0.99,
                    volume=5000,
                )
            )
        bars.append(OhlcvBar(date="2026-10-30", close=math.nan))
        bars.append(OhlcvBar(date="2026-10-31", close=-5.0))
        bars.reverse()

        core = compute_ohlcv_core(bars, rv_decimals=2)
        self.assertEqual(len(core["cleaned"]), 25)
        self.assertEqual(core["cleaned"][0][0], "2026-10-01")
        self.assertEqual(core["cleaned"][-1][0], "2026-10-25")
        self.assertIsNotNone(core["rv_5d"])
        self.assertIsNotNone(core["rv_10d"])
        self.assertIsNotNone(core["rv_21d"])
        self.assertIsNone(core["rv_63d"])
        self.assertIsNotNone(core["gap_vol_ratio"])

    def test_compute_ohlcv_core_fewer_than_two_bars_returns_empty(self) -> None:
        self.assertEqual(compute_ohlcv_core([]), {})
        self.assertEqual(compute_ohlcv_core([OhlcvBar(date="2026-11-01", close=100.0)]), {})


if __name__ == "__main__":
    unittest.main()
