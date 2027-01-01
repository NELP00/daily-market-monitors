"""Unit tests for Layer 0 core_analysis.ohlcv and Layer 1 ohlcv_adapters."""

from __future__ import annotations

import datetime as dt
import json
import math
import unittest

from scripts.common.adapters.ohlcv import coerce_ohlcv_bars, ohlcv_snapshot_to_quote_fields
from scripts.common.core_analysis.ohlcv import OhlcvBar, compute_ohlcv_core, compute_ohlcv_snapshot
from scripts.common.tauric.feeds import fetch_tauric_ohlcv_tape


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

    def test_compute_ohlcv_snapshot_ytd_dma_rsi_and_quote_fields(self) -> None:
        self.assertIsNone(compute_ohlcv_snapshot([]))
        # Seed 2025-12-31 anchor + 205 rising 2026 sessions
        bars = [OhlcvBar(date="2025-12-31", close=100.0, high=101.0, low=99.0, volume=1000)]
        start = dt.date(2026, 1, 2)
        for i in range(205):
            c = 100.0 + (i + 1) * 0.5
            bars.append(
                OhlcvBar(
                    date=(start + dt.timedelta(days=i)).isoformat(),
                    close=c,
                    high=c + 1.0,
                    low=c - 1.0,
                    volume=2000 if i == 204 else 1000,
                )
            )
        snap = compute_ohlcv_snapshot(bars)
        assert snap is not None
        self.assertEqual(snap.price, 202.5)
        self.assertEqual(snap.perf_ytd_pct, 102.5)
        self.assertEqual(snap.rsi_14, 100.0)
        self.assertIsNotNone(snap.sma20_pct)
        self.assertIsNotNone(snap.sma50_pct)
        self.assertIsNotNone(snap.sma200_pct)
        self.assertIsNone(snap.perf_52w_pct)
        self.assertEqual(snap.high_52w_pct, -0.49)  # 202.5 / 203.5 - 1
        self.assertEqual(snap.relative_volume, 2.0)

        qf = ohlcv_snapshot_to_quote_fields(snap)
        self.assertEqual(qf["price"], "202.50")
        self.assertEqual(qf["perfYtd"], "102.50%")
        self.assertEqual(qf["rsi"], "100.00")
        self.assertEqual(qf["relativeVolume"], "2.00")

    def test_fetch_tauric_ohlcv_tape_handles_partial_failure(self) -> None:
        calls: list[str] = []

        def fake_get(path: str, _key: str) -> bytes:
            calls.append(path)
            if "/UUP/" in path:
                raise RuntimeError("not_found")
            rows = [
                {"date": "2025-12-31", "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "volume": 100},
                {"date": "2026-12-30", "open": 110.0, "high": 112.0, "low": 109.0, "close": 110.0, "volume": 150},
            ]
            return json.dumps({"data": rows}).encode("utf-8")

        tape, errs = fetch_tauric_ohlcv_tape(
            ["CIBR", "UUP"],
            "test-key",
            tauric_get=fake_get,
            classify_error=lambda exc: (str(exc), False),
        )
        self.assertEqual(list(tape.keys()), ["CIBR"])
        self.assertEqual(tape["CIBR"]["price"], "110.00")
        self.assertEqual(tape["CIBR"]["perfYtd"], "10.00%")
        self.assertEqual(errs, {"UUP": ("not_found", False)})
        self.assertTrue(all("limit=260" in c for c in calls))

    def test_ewma_annualized_vol_hand_computed_and_edge_cases(self) -> None:
        from scripts.common.core_analysis.ohlcv import ewma_annualized_vol

        self.assertIsNone(ewma_annualized_vol([0.01, -0.01, 0.01]))
        self.assertIsNone(ewma_annualized_vol([0.01] * 10, lam=1.0))
        self.assertIsNone(ewma_annualized_vol([0.01] * 10, lam=0.0))

        # Constant +/-1% daily log returns -> exact annualized vol = 0.01 * sqrt(252) * 100
        const_lrs = [0.01 if i % 2 == 0 else -0.01 for i in range(30)]
        expected = round(0.01 * math.sqrt(252.0) * 100.0, 2)
        self.assertEqual(ewma_annualized_vol(const_lrs, lam=0.94, decimals=2), expected)

        # Recent shock lifts EWMA above constant baseline
        shocked = [0.005] * 25 + [0.03]
        self.assertGreater(ewma_annualized_vol(shocked) or 0.0, ewma_annualized_vol([0.005] * 26) or 0.0)


if __name__ == "__main__":
    unittest.main()
