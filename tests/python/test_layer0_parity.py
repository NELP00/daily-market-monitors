"""Characterization baseline tests locking exact Layer 0 / adapter / monitor outputs.

Created in Phase 0 of the provider-neutral Layer 0 refactor (Option A).
Do NOT weaken or update expected literals during Phases 2–5: any drift fails here.
"""

from __future__ import annotations

import datetime as dt
import json
import unittest
from typing import Any
from unittest import mock

from pydantic import ValidationError

from scripts.common.adapters.gloom import GloomCdsSnapshot
from scripts.common.adapters.ohlcv import coerce_ohlcv_bars
from scripts.common.core_analysis.ohlcv import compute_ohlcv_core
from scripts.monitors import monitor_ai_credit, monitor_fedwatch, monitor_positioning


def _move_payload(spot: float) -> dict[str, Any]:
    """Build a deterministic 25-bar MOVE history ending on ``spot`` (date 2026-12-25).

    Values step cleanly by +1.0 per bar so 5-bar 1W delta is 5.0 and 21-bar 1M delta is 21.0,
    and spot is always the 100.0 percentile.
    """
    return {
        "data": [
            {"date": f"2026-12-{day:02d}", "close": round(spot - (25 - day), 4)}
            for day in range(1, 26)
        ]
    }


def _ohlcv_fixture_bars() -> list[dict[str, Any]]:
    """Build 25 deterministic OHLCV bars with mixed string formatting, a duplicate, and unsorted order."""
    base = dt.date(2026, 11, 1)
    bars: list[dict[str, Any]] = []
    px = 100.0
    for i in range(25):
        factor = 1.015 if i % 2 == 0 else 0.988
        px = round(px * factor, 4)
        o = round(px * (1.003 if i % 3 == 0 else 0.996), 4)
        h = round(max(px, o) * 1.01, 4)
        lo = round(min(px, o) * 0.99, 4)
        vol = 100_000 + i * 2_500
        if i in (0, 5, 12, 24):
            bars.append(
                {
                    "date": (base + dt.timedelta(days=i)).isoformat(),
                    "open": f"${o:,.4f}",
                    "high": f"${h:,.4f}",
                    "low": f"${lo:,.4f}",
                    "close": f"${px:,.4f}%",
                    "volume": f"{vol:,}",
                }
            )
        else:
            bars.append(
                {
                    "date": (base + dt.timedelta(days=i)).isoformat(),
                    "open": o,
                    "high": h,
                    "low": lo,
                    "close": px,
                    "volume": vol,
                }
            )
    bars.reverse()
    # Duplicate last date appended after original so first-seen wins during stable sort
    bars.append(
        {
            "date": bars[0]["date"],
            "open": "$999.00",
            "high": "$999.00",
            "low": "$999.00",
            "close": "$999.00",
            "volume": "1",
        }
    )
    return bars


class TestMoveParity(unittest.TestCase):
    """Exact dict parity across all 4 MOVE regimes including exact boundary values."""

    FEDWATCH_CASES: tuple[tuple[float, str], ...] = (
        (
            84.99,
            "Contained rates volatility (`MOVE < 85`) — constructive for MBS spreads once 10Y eases",
        ),
        (
            85.0,
            "Moderate rates volatility (`MOVE 85–100`) — manageable MBS spread backdrop",
        ),
        (
            99.99,
            "Moderate rates volatility (`MOVE 85–100`) — manageable MBS spread backdrop",
        ),
        (
            100.0,
            "**ELEVATED RATES VOL (`MOVE 100–120`)** — MBS spread & mortgage-rate headwind",
        ),
        (
            119.99,
            "**ELEVATED RATES VOL (`MOVE 100–120`)** — MBS spread & mortgage-rate headwind",
        ),
        (
            120.0,
            "**ACUTE RATES VOL (`MOVE ≥ 120`)** — widens MBS spreads (`MBB`/`RKT`) & pressures risk-parity duration",
        ),
    )

    POSITIONING_CASES: tuple[tuple[float, str], ...] = (
        (
            84.99,
            "Contained rates volatility (`MOVE < 85`) — supportive for risk-parity carry",
        ),
        (
            85.0,
            "Moderate rates volatility (`MOVE 85–100`)",
        ),
        (
            99.99,
            "Moderate rates volatility (`MOVE 85–100`)",
        ),
        (
            100.0,
            "**ELEVATED BOND VOL (`MOVE 100–120`)** — risk-parity / duration headwind",
        ),
        (
            119.99,
            "**ELEVATED BOND VOL (`MOVE 100–120`)** — risk-parity / duration headwind",
        ),
        (
            120.0,
            "**ACUTE BOND-VOL STRESS (`MOVE ≥ 120`)** — risk-parity de-leveraging & MBS widening active",
        ),
    )

    def test_fedwatch_move_exact_parity(self) -> None:
        for spot, expected_read in self.FEDWATCH_CASES:
            with self.subTest(spot=spot):
                got = monitor_fedwatch.parse_tauric_move_history(_move_payload(spot))
                self.assertEqual(
                    got,
                    {
                        "date": "2026-12-25",
                        "spot": spot,
                        "chg_1w": 5.0,
                        "chg_1m": 21.0,
                        "pct_60d": 100.0,
                        "bars": 25,
                        "read": expected_read,
                    },
                )

    def test_positioning_move_exact_parity(self) -> None:
        for spot, expected_read in self.POSITIONING_CASES:
            with self.subTest(spot=spot):
                got = monitor_positioning.parse_tauric_move_history(_move_payload(spot))
                self.assertEqual(
                    got,
                    {
                        "date": "2026-12-25",
                        "spot": spot,
                        "chg_1w": 5.0,
                        "chg_1m": 21.0,
                        "pct_60d": 100.0,
                        "bars": 25,
                        "read": expected_read,
                    },
                )

    def test_ai_credit_fetch_tauric_move_calendar_window_and_staleness(self) -> None:
        # 2026-12-25 - 7 days = 2026-12-18 (exact calendar 1W target) -> 98.25 - 91.00 = 7.25 -> rounded 1dp = 7.2 (Python banker's rounding)
        # Note: 5-bar delta would be 98.25 - 93.00 = 5.25 (different from calendar 1W window!).
        payload = {
            "data": [
                {"date": "2026-12-17", "close": 90.00},
                {"date": "2026-12-18", "close": 91.00},
                {"date": "2026-12-19", "close": 92.00},
                {"date": "2026-12-21", "close": 93.00},
                {"date": "2026-12-22", "close": 94.00},
                {"date": "2026-12-23", "close": 95.00},
                {"date": "2026-12-24", "close": 96.00},
                {"date": "2026-12-25T16:00:00Z", "close": 98.25},
            ]
        }
        raw = json.dumps(payload).encode("utf-8")

        with mock.patch.object(monitor_ai_credit, "tauric_http_get", return_value=raw):
            fresh = monitor_ai_credit.fetch_tauric_move("tok", ref_date=dt.date(2026, 12, 30))
            stale = monitor_ai_credit.fetch_tauric_move("tok", ref_date=dt.date(2027, 1, 2))
            boundary = monitor_ai_credit.fetch_tauric_move("tok", ref_date=dt.date(2027, 1, 1))

        self.assertEqual(
            fresh,
            {"date": "2026-12-25", "move": 98.25, "chg_1w": 7.2, "stale": False},
        )
        self.assertEqual(
            boundary,
            {"date": "2026-12-25", "move": 98.25, "chg_1w": 7.2, "stale": False},
        )
        self.assertEqual(
            stale,
            {"date": "2026-12-25", "move": 98.25, "chg_1w": 7.2, "stale": True},
        )


class TestCreditOasParity(unittest.TestCase):
    """Exact dict parity for credit OAS ladder parsing (1-dp ai-credit & 0-dp 3-band positioning)."""

    @staticmethod
    def _ladder_payload(*, bbb: float, bb: float, b: float, ccc: float) -> dict[str, Any]:
        return {
            "data": [
                {
                    "label": "AAA",
                    "series": {"key": "series:us.credit.oas.aaa"},
                    "latest": {"value": 0.423, "period": {"end": "2026-12-24"}},
                },
                {
                    "label": "BBB",
                    "series": {"key": "series:us.credit.oas.bbb"},
                    "latest": {"value": bbb, "period": {"end": "2026-12-25"}},
                },
                {
                    "label": "BB",
                    "series": {"key": "us.credit.oas.bb"},
                    "latest": {"value": bb, "period": {"end": "2026-12-25"}},
                },
                {
                    "label": "B",
                    "series": {"key": "series:us.credit.oas.b"},
                    "latest": {"value": b, "period": {"end": "2026-12-25"}},
                },
                {
                    "label": "CCC",
                    "series": {"key": "series:us.credit.oas.ccc"},
                    "latest": {"value": ccc, "period": {"end": "2026-12-25"}},
                },
                {
                    "label": "IGNORED_TIER",
                    "series": {"key": "series:us.credit.oas.ignored"},
                    "latest": {"value": 9.99, "period": {"end": "2026-12-26"}},
                },
            ]
        }

    def test_ai_credit_parse_credit_spreads_1dp_parity(self) -> None:
        payload = self._ladder_payload(bbb=1.124, bb=2.056, b=3.149, ccc=8.754)
        got = monitor_ai_credit.parse_tauric_credit_spreads(payload)
        self.assertEqual(
            got,
            {
                "tiers_bp": {
                    "AAA": 42.3,
                    "BBB": 112.4,
                    "BB": 205.6,
                    "B": 314.9,
                    "CCC": 875.4,
                },
                "series_keys": {
                    "AAA": "us.credit.oas.aaa",
                    "BBB": "us.credit.oas.bbb",
                    "BB": "us.credit.oas.bb",
                    "B": "us.credit.oas.b",
                    "CCC": "us.credit.oas.ccc",
                },
                "date": "2026-12-25",
                "ccc_bb_bp": 669.8,
                "hy_ig_bp": 93.2,
            },
        )

    def test_positioning_parse_credit_spreads_0dp_all_three_bands(self) -> None:
        orderly = monitor_positioning.parse_tauric_credit_spreads(
            self._ladder_payload(bbb=1.124, bb=2.056, b=3.149, ccc=8.754)
        )
        self.assertEqual(
            orderly,
            {
                "date": "2026-12-26",
                "ladder_bp": {
                    "AAA": 42.0,
                    "BBB": 112.0,
                    "BB": 206.0,
                    "B": 315.0,
                    "CCC": 875.0,
                    "IGNORED_TIER": 999.0,
                },
                "bbb_bp": 112.0,
                "bb_bp": 206.0,
                "b_bp": 315.0,
                "ccc_bp": 875.0,
                "ccc_bb_bp": 669.0,
                "hy_ig_bp": 94.0,
                "distress": False,
                "read": "Broad IG/BB credit spreads orderly",
            },
        )

        broad_hy = monitor_positioning.parse_tauric_credit_spreads(
            self._ladder_payload(bbb=1.40, bb=3.50, b=4.60, ccc=9.20)
        )
        self.assertEqual(
            broad_hy,
            {
                "date": "2026-12-26",
                "ladder_bp": {
                    "AAA": 42.0,
                    "BBB": 140.0,
                    "BB": 350.0,
                    "B": 460.0,
                    "CCC": 920.0,
                    "IGNORED_TIER": 999.0,
                },
                "bbb_bp": 140.0,
                "bb_bp": 350.0,
                "b_bp": 460.0,
                "ccc_bp": 920.0,
                "ccc_bb_bp": 570.0,
                "hy_ig_bp": 210.0,
                "distress": False,
                "read": "**BROAD HY WIDENING (`BB ≥ 350 bp`)** — systemic credit tightening",
            },
        )

        tail_by_ccc = monitor_positioning.parse_tauric_credit_spreads(
            self._ladder_payload(bbb=1.40, bb=3.40, b=4.80, ccc=10.00)
        )
        self.assertEqual(
            tail_by_ccc,
            {
                "date": "2026-12-26",
                "ladder_bp": {
                    "AAA": 42.0,
                    "BBB": 140.0,
                    "BB": 340.0,
                    "B": 480.0,
                    "CCC": 1000.0,
                    "IGNORED_TIER": 999.0,
                },
                "bbb_bp": 140.0,
                "bb_bp": 340.0,
                "b_bp": 480.0,
                "ccc_bp": 1000.0,
                "ccc_bb_bp": 660.0,
                "hy_ig_bp": 200.0,
                "distress": True,
                "read": "**HY TAIL DECOMPRESSION (`CCC ≥ 1,000 bp`)** — distressed lower-tier credit diverging beneath calm equity vol",
            },
        )

        tail_by_diff = monitor_positioning.parse_tauric_credit_spreads(
            self._ladder_payload(bbb=1.10, bb=2.00, b=4.20, ccc=9.00)
        )
        self.assertEqual(
            tail_by_diff,
            {
                "date": "2026-12-26",
                "ladder_bp": {
                    "AAA": 42.0,
                    "BBB": 110.0,
                    "BB": 200.0,
                    "B": 420.0,
                    "CCC": 900.0,
                    "IGNORED_TIER": 999.0,
                },
                "bbb_bp": 110.0,
                "bb_bp": 200.0,
                "b_bp": 420.0,
                "ccc_bp": 900.0,
                "ccc_bb_bp": 700.0,
                "hy_ig_bp": 90.0,
                "distress": True,
                "read": "**HY TAIL DECOMPRESSION (`CCC ≥ 1,000 bp`)** — distressed lower-tier credit diverging beneath calm equity vol",
            },
        )


class TestOhlcvParity(unittest.TestCase):
    """Exact output parity for compute_ohlcv_core with string token cleanup and rv_decimals 2 & 1."""

    def test_ohlcv_core_exact_parity_rv_decimals_2_and_1(self) -> None:
        bars = _ohlcv_fixture_bars()
        core2 = compute_ohlcv_core(coerce_ohlcv_bars(bars), rv_decimals=2)
        core1 = compute_ohlcv_core(coerce_ohlcv_bars(bars), rv_decimals=1)

        summary2 = {
            "bars": len(core2["cleaned"]),
            "first_row": core2["cleaned"][0],
            "last_row": core2["cleaned"][-1],
            "rv_5d": core2["rv_5d"],
            "rv_10d": core2["rv_10d"],
            "rv_21d": core2["rv_21d"],
            "rv_63d": core2["rv_63d"],
            "gap_vol_ratio": core2["gap_vol_ratio"],
            "gap_lrs_len": len(core2["gap_lrs"]),
            "last_log_ret": (
                core2["log_rets"][-1][0],
                round(core2["log_rets"][-1][1], 6),
                round(core2["log_rets"][-1][2], 8),
            ),
        }
        summary1 = {
            "bars": len(core1["cleaned"]),
            "first_row": core1["cleaned"][0],
            "last_row": core1["cleaned"][-1],
            "rv_5d": core1["rv_5d"],
            "rv_10d": core1["rv_10d"],
            "rv_21d": core1["rv_21d"],
            "rv_63d": core1["rv_63d"],
            "gap_vol_ratio": core1["gap_vol_ratio"],
            "gap_lrs_len": len(core1["gap_lrs"]),
            "last_log_ret": (
                core1["log_rets"][-1][0],
                round(core1["log_rets"][-1][1], 6),
                round(core1["log_rets"][-1][2], 8),
            ),
        }
        self.assertEqual(
            summary2,
            {
                "bars": 25,
                "first_row": ("2026-11-01", 101.5, 101.8045, 102.8225, 100.485, 100000),
                "last_row": ("2026-11-25", 104.9886, 105.3036, 106.3566, 103.9387, 160000),
                "rv_5d": 21.96,
                "rv_10d": 21.52,
                "rv_21d": 21.62,
                "rv_63d": None,
                "gap_vol_ratio": 1.03,
                "gap_lrs_len": 24,
                "last_log_ret": ("2026-11-25", 1.500044, 0.01488904),
            },
        )
        self.assertEqual(
            summary1,
            {
                "bars": 25,
                "first_row": ("2026-11-01", 101.5, 101.8045, 102.8225, 100.485, 100000),
                "last_row": ("2026-11-25", 104.9886, 105.3036, 106.3566, 103.9387, 160000),
                "rv_5d": 22.0,
                "rv_10d": 21.5,
                "rv_21d": 21.6,
                "rv_63d": None,
                "gap_vol_ratio": 1.04,
                "gap_lrs_len": 24,
                "last_log_ret": ("2026-11-25", 1.500044, 0.01488904),
            },
        )
        self.assertEqual(compute_ohlcv_core(coerce_ohlcv_bars([bars[0]])), {})


class TestGloomCdsSnapshotParity(unittest.TestCase):
    """Exact schema validation parity for GloomCdsSnapshot as used by monitor_ai_credit."""

    def test_valid_minimal_and_full_snapshots(self) -> None:
        minimal = GloomCdsSnapshot(date="2026-12-28", spread_bp=356.6)
        self.assertEqual(
            minimal.model_dump(),
            {
                "date": "2026-12-28",
                "spread_bp": 356.6,
                "change_bp": None,
                "trades": None,
            },
        )

        full = GloomCdsSnapshot(
            date="2026-12-28",
            spread_bp=356.6,
            change_bp=-4.2,
            trades=12,
        )
        self.assertEqual(
            full.model_dump(),
            {
                "date": "2026-12-28",
                "spread_bp": 356.6,
                "change_bp": -4.2,
                "trades": 12,
            },
        )

    def test_extra_field_and_missing_required_rejected(self) -> None:
        with self.assertRaises(ValidationError):
            GloomCdsSnapshot(date="2026-12-28", spread_bp=356.6, unexpected="nope")  # type: ignore[call-arg]
        with self.assertRaises(ValidationError):
            GloomCdsSnapshot(date="2026-12-28")  # type: ignore[call-arg]

    def test_parse_gloom_jsonld_latest_parity(self) -> None:
        html_jsonld = """
        <html><head>
        <script type="application/ld+json">
        {"@type": "Dataset", "dateModified": "2026-12-28", "variableMeasured": {"value": "356.6"}}
        </script>
        </head></html>
        """
        self.assertEqual(
            monitor_ai_credit.parse_gloom_jsonld_latest(html_jsonld),
            {
                "date": "2026-12-28",
                "spread_bp": 356.6,
                "change_bp": None,
                "trades": None,
            },
        )

        html_title = "<html><head><title>Oracle CDS spread: 356.6 bp (28 Dec 2026)</title></head></html>"
        self.assertEqual(
            monitor_ai_credit.parse_gloom_jsonld_latest(html_title),
            {
                "date": "2026-12-28",
                "spread_bp": 356.6,
                "change_bp": None,
                "trades": None,
            },
        )


if __name__ == "__main__":
    unittest.main()
