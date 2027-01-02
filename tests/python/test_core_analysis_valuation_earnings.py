"""Unit tests for Layer 0 valuation-vs-revision quadrant and variance-stripped earnings move."""

from __future__ import annotations

import datetime as dt
import math
import unittest

from scripts.common.core_analysis.valuation_earnings import (
    classify_eps_pe_quadrant,
    compute_post_earnings_asymmetry,
    detect_fy_rollover_step,
    strip_baseline_straddle_variance,
)


def _make_series(
    n: int,
    *,
    start_price: float,
    end_price: float,
    start_eps: float,
    end_eps: float,
    start_date: dt.date = dt.date(2026, 9, 1),
    rollover_at: int | None = None,
    rollover_mult: float = 1.25,
) -> list[tuple[str, float, float, float]]:
    """Generate a monotonic weekday `(date, price, fwd_eps, fwd_pe)` test series."""
    rows: list[tuple[str, float, float, float]] = []
    d = start_date
    for i in range(n):
        while d.weekday() >= 5:
            d += dt.timedelta(days=1)
        frac = i / max(1, n - 1)
        px = start_price + (end_price - start_price) * frac
        eps = start_eps + (end_eps - start_eps) * frac
        if rollover_at is not None and i >= rollover_at:
            eps *= rollover_mult
        fpe = px / eps
        rows.append((d.isoformat(), round(px, 2), round(eps, 4), round(fpe, 2)))
        d += dt.timedelta(days=1)
    return rows


class ValuationEarningsLayer0Test(unittest.TestCase):
    def test_strip_baseline_straddle_variance_math_and_edge_cases(self) -> None:
        # 1DTE single-session straddle leaves 0 non-earnings days -> unchanged
        s1 = strip_baseline_straddle_variance(8.5, 1, 50.0)
        self.assertEqual(s1["earnings_implied_pct"], 8.5)
        self.assertEqual(s1["event_variance_share_pct"], 100.0)
        self.assertFalse(s1["baseline_dominates"])

        # 5DTE (3.45 trading days -> 2.45 non-earnings days), RV=50%, Straddle=9.0%
        s5 = strip_baseline_straddle_variance(9.0, 5, 50.0)
        self.assertEqual(s5["basis"], "variance_stripped")
        self.assertFalse(s5["baseline_dominates"])
        td = 5.0 * (252.0 / 365.0)
        expected = math.sqrt(9.0**2 - (td - 1.0) * (2.0 / math.pi) * (50.0**2 / 252.0))
        self.assertAlmostEqual(s5["earnings_implied_pct"], round(expected, 2), places=2)
        self.assertGreater(s5["event_variance_share_pct"], 75.0)
        self.assertLess(s5["earnings_implied_pct"], 9.0)

        # Far-dated expiry where diffusive RV variance exceeds total straddle variance
        s25 = strip_baseline_straddle_variance(10.0, 25, 60.0)
        self.assertTrue(s25["baseline_dominates"])
        self.assertEqual(s25["earnings_implied_pct"], 0.0)
        self.assertEqual(s25["event_variance_share_pct"], 0.0)

        # Missing baseline RV on multi-day straddle refuses to fabricate stripped move
        s_no_rv = strip_baseline_straddle_variance(9.0, 5, None)
        self.assertIsNone(s_no_rv["earnings_implied_pct"])
        self.assertEqual(s_no_rv["basis"], "missing_baseline_rv")

    def test_compute_post_earnings_asymmetry_verdicts(self) -> None:
        # Upside breakout (>1.5x variance-stripped ~8.09%)
        up = compute_post_earnings_asymmetry(14.0, 9.0, pre_event_dte=5, baseline_rv_ann_pct=50.0, pre_event_date="2026-12-30")
        self.assertTrue(up["available"])
        self.assertEqual(up["basis"], "variance_stripped")
        self.assertEqual(up["direction"], "UP")
        self.assertGreaterEqual(up["realized_to_implied_ratio"], 1.50)
        self.assertEqual(up["verdict"], "UPSIDE BREAKOUT (>1.5x implied)")

        # Downside gap shock (>1.5x)
        dn = compute_post_earnings_asymmetry(-13.5, 9.0, pre_event_dte=5, baseline_rv_ann_pct=50.0)
        self.assertEqual(dn["direction"], "DOWN")
        self.assertEqual(dn["verdict"], "DOWNSIDE GAP SHOCK (>1.5x implied)")

        # Contained / vol crush (<=0.65x)
        crush = compute_post_earnings_asymmetry(3.0, 9.0, pre_event_dte=5, baseline_rv_ann_pct=50.0)
        self.assertEqual(crush["verdict"], "CONTAINED / VOL CRUSH (<0.65x implied)")

        # Fallback to raw straddle when baseline dominates on wide expiry
        fb = compute_post_earnings_asymmetry(8.0, 10.0, pre_event_dte=25, baseline_rv_ann_pct=60.0)
        self.assertEqual(fb["basis"], "raw_straddle_fallback")
        self.assertEqual(fb["effective_implied_pct"], 10.0)
        self.assertEqual(fb["verdict"], "IN-LINE WITH PRICING")

    def test_classify_eps_pe_quadrant_guards_and_regimes(self) -> None:
        # 1. Minimum 63-session gate
        short = _make_series(40, start_price=100.0, end_price=105.0, start_eps=5.0, end_eps=5.6)
        q_short = classify_eps_pe_quadrant(short)
        self.assertEqual(q_short["status"], "BUILDING_HISTORY")
        self.assertEqual(q_short["sessions_available"], 40)

        # 2. Falling stock + flat EPS MUST classify as DRAWDOWN DE-RATING (never EARNINGS-LED COMPRESSION)
        drawdown = _make_series(65, start_price=100.0, end_price=82.0, start_eps=5.0, end_eps=5.05)
        q_dd = classify_eps_pe_quadrant(drawdown)
        self.assertEqual(q_dd["status"], "OK")
        self.assertEqual(q_dd["quadrant"], "DRAWDOWN DE-RATING")

        # 3. True EARNINGS-LED COMPRESSION (EPS +12%, price +5%, P/E -6%)
        comp = _make_series(65, start_price=100.0, end_price=105.0, start_eps=5.0, end_eps=5.60)
        q_comp = classify_eps_pe_quadrant(comp)
        self.assertEqual(q_comp["status"], "OK")
        self.assertEqual(q_comp["quadrant"], "EARNINGS-LED COMPRESSION")

        # 4. Mechanical FY roll-over (+25% single-day EPS step on quiet price day) -> FY ROLLOVER GUARD
        fy_roll = _make_series(65, start_price=100.0, end_price=104.0, start_eps=5.0, end_eps=5.1, rollover_at=35, rollover_mult=1.25)
        step = detect_fy_rollover_step([(d, p, e) for d, p, e, _ in fy_roll])
        self.assertTrue(step["detected"])
        q_fy = classify_eps_pe_quadrant(fy_roll)
        self.assertEqual(q_fy["status"], "FY_ROLLOVER_GUARD")
        self.assertTrue(q_fy["fy_rollover_detected"])
        self.assertEqual(q_fy["quadrant"], "FY ROLLOVER GUARD")

        # 5. MULTIPLE-ONLY EXPANSION (EPS flat, price +18%, P/E +17%)
        mult_only = _make_series(65, start_price=100.0, end_price=118.0, start_eps=5.0, end_eps=5.03)
        q_mo = classify_eps_pe_quadrant(mult_only)
        self.assertEqual(q_mo["quadrant"], "MULTIPLE-ONLY EXPANSION")

        # 6. EARNINGS-LED EXPANSION (EPS +10%, price +20%, P/E +9%)
        exp = _make_series(65, start_price=100.0, end_price=120.0, start_eps=5.0, end_eps=5.50)
        q_exp = classify_eps_pe_quadrant(exp)
        self.assertEqual(q_exp["quadrant"], "EARNINGS-LED EXPANSION")

        # 7. FUNDAMENTAL DETERIORATION (EPS -12%, price -15%)
        det = _make_series(65, start_price=100.0, end_price=85.0, start_eps=5.0, end_eps=4.40)
        q_det = classify_eps_pe_quadrant(det)
        self.assertEqual(q_det["quadrant"], "FUNDAMENTAL DETERIORATION")


if __name__ == "__main__":
    unittest.main()
