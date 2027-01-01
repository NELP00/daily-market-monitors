"""Unit tests for Layer 1 Kalshi public-API transport and macro-event parsers."""

from __future__ import annotations

import datetime as dt
import json
import unittest
import urllib.error

from scripts.common.adapters.kalshi import (
    fetch_kalshi_macro_expectations,
    fetch_kalshi_open_markets,
    kalshi_mid_prob,
    kalshi_spread_cents,
    parse_macro_distribution,
    parse_recession_odds,
)
from scripts.common.transport.errors import classify_fetch_error


class TestKalshiAdapter(unittest.TestCase):
    def test_mid_prob_and_spread(self) -> None:
        self.assertAlmostEqual(kalshi_mid_prob({"yes_bid_dollars": "0.2900", "yes_ask_dollars": "0.3000"}) or 0.0, 0.295)
        self.assertEqual(kalshi_spread_cents({"yes_bid_dollars": "0.2900", "yes_ask_dollars": "0.3000"}), 1.0)
        self.assertAlmostEqual(kalshi_mid_prob({"last_price_dollars": "0.42"}) or 0.0, 0.42)
        self.assertIsNone(kalshi_mid_prob({"yes_bid_dollars": "0.00", "yes_ask_dollars": "0.00"}))

    def test_parse_recession_odds_skips_expiring_prior_year_contract(self) -> None:
        now = dt.datetime(2027, 1, 1, 7, 0, tzinfo=dt.timezone.utc)
        markets = [
            {
                "ticker": "KXRECSSNBER-26",
                "event_ticker": "KXRECSSNBER-26",
                "yes_bid_dollars": "0.0000",
                "yes_ask_dollars": "0.0100",
                "open_interest_fp": "900745.09",
                "volume_24h_fp": "1218.00",
                "close_time": "2027-01-31T15:00:00Z",
            },
            {
                "ticker": "KXRECSSNBER-27",
                "event_ticker": "KXRECSSNBER-27",
                "yes_bid_dollars": "0.2900",
                "yes_ask_dollars": "0.3000",
                "open_interest_fp": "543836.62",
                "volume_24h_fp": "4813.00",
                "close_time": "2028-01-31T15:00:00Z",
            },
        ]
        quote = parse_recession_odds(markets, now_utc=now)
        self.assertIsNotNone(quote)
        assert quote is not None
        self.assertEqual(quote.event_id, "KXRECSSNBER-27")
        self.assertEqual(quote.label, "2027 US Recession (NBER)")
        self.assertEqual(quote.prob_pct, 29.5)
        self.assertTrue(quote.is_liquid)
        self.assertEqual(quote.close_date, "2028-01-31")
        self.assertIn("Liquid (544k OI)", quote.liquidity_tag)

    def test_parse_macro_distribution_picks_nearest_future_release(self) -> None:
        now = dt.datetime(2027, 1, 1, 7, 0, tzinfo=dt.timezone.utc)
        markets = [
            # Expired event -> ignored
            {
                "event_ticker": "KXCPIYOY-26NOV",
                "strike_type": "greater",
                "floor_strike": 3.0,
                "yes_bid_dollars": "0.50",
                "yes_ask_dollars": "0.51",
                "open_interest_fp": "100000",
                "close_time": "2026-12-10T13:30:00Z",
            },
            # Farther event (Feb)
            {
                "event_ticker": "KXCPIYOY-27JAN",
                "strike_type": "greater",
                "floor_strike": 3.1,
                "yes_bid_dollars": "0.70",
                "yes_ask_dollars": "0.71",
                "open_interest_fp": "5000",
                "close_time": "2027-02-11T13:30:00Z",
            },
            {
                "event_ticker": "KXCPIYOY-27JAN",
                "strike_type": "greater",
                "floor_strike": 3.4,
                "yes_bid_dollars": "0.40",
                "yes_ask_dollars": "0.41",
                "open_interest_fp": "5000",
                "close_time": "2027-02-11T13:30:00Z",
            },
            # Nearest open release (Dec 2026, released Jan 13, 2027)
            {
                "event_ticker": "KXCPIYOY-26DEC",
                "strike_type": "greater",
                "floor_strike": 3.0,
                "yes_bid_dollars": "0.99",
                "yes_ask_dollars": "1.00",
                "open_interest_fp": "150000",
                "close_time": "2027-01-13T13:30:00Z",
            },
            {
                "event_ticker": "KXCPIYOY-26DEC",
                "strike_type": "greater",
                "floor_strike": 3.2,
                "yes_bid_dollars": "0.80",
                "yes_ask_dollars": "0.81",
                "open_interest_fp": "200000",
                "close_time": "2027-01-13T13:30:00Z",
            },
            {
                "event_ticker": "KXCPIYOY-26DEC",
                "strike_type": "greater",
                "floor_strike": 3.3,
                "yes_bid_dollars": "0.35",
                "yes_ask_dollars": "0.36",
                "open_interest_fp": "250000",
                "close_time": "2027-01-13T13:30:00Z",
            },
        ]
        snap = parse_macro_distribution(markets, series_ticker="KXCPIYOY", now_utc=now, above_thresholds=(3.0,))
        self.assertIsNotNone(snap)
        assert snap is not None
        self.assertEqual(snap.event_ticker, "KXCPIYOY-26DEC")
        self.assertEqual(snap.period_label, "Dec 2026")
        self.assertEqual(snap.release_date, "2027-01-13")
        assert snap.summary.implied_median is not None
        self.assertAlmostEqual(snap.summary.implied_median, 3.268, places=2)
        self.assertEqual(snap.summary.tail_above[3.0], 99.5)

    def test_fetch_open_markets_pagination_and_malformed_payload(self) -> None:
        calls: list[str] = []

        def fake_get(url: str, **_kwargs: object) -> bytes:
            calls.append(url)
            if "cursor=p2" not in url:
                return json.dumps({"markets": [{"ticker": "A"}, {"ticker": "B"}], "cursor": "p2"}).encode()
            return json.dumps({"markets": [{"ticker": "C"}], "cursor": ""}).encode()

        mkts = fetch_kalshi_open_markets("KXCPI", http_get=fake_get, limit=2, max_pages=3)
        self.assertEqual([m["ticker"] for m in mkts], ["A", "B", "C"])
        self.assertEqual(len(calls), 2)

        with self.assertRaises(ValueError):
            fetch_kalshi_open_markets("KXCPI", http_get=lambda _u, **_k: b'{"bad": 1}')

    def test_fetch_macro_expectations_ok_degraded_and_auth_short_circuit(self) -> None:
        now = dt.datetime(2027, 1, 1, 7, 0, tzinfo=dt.timezone.utc)
        payloads = {
            "KXRECSSNBER": {
                "markets": [
                    {
                        "event_ticker": "KXRECSSNBER-27",
                        "yes_bid_dollars": "0.29",
                        "yes_ask_dollars": "0.30",
                        "open_interest_fp": "500000",
                        "close_time": "2028-01-31T15:00:00Z",
                    }
                ]
            },
            "KXCPIYOY": {
                "markets": [
                    {"event_ticker": "KXCPIYOY-26DEC", "strike_type": "greater", "floor_strike": 3.0, "yes_bid_dollars": "0.80", "yes_ask_dollars": "0.81", "open_interest_fp": "120000", "close_time": "2027-01-13T13:30:00Z"},
                    {"event_ticker": "KXCPIYOY-26DEC", "strike_type": "greater", "floor_strike": 3.5, "yes_bid_dollars": "0.20", "yes_ask_dollars": "0.21", "open_interest_fp": "120000", "close_time": "2027-01-13T13:30:00Z"},
                ]
            },
            "KXCPI": {
                "markets": [
                    {"event_ticker": "KXCPI-26DEC", "strike_type": "greater", "floor_strike": 0.1, "yes_bid_dollars": "0.80", "yes_ask_dollars": "0.81", "open_interest_fp": "120000", "close_time": "2027-01-13T13:30:00Z"},
                    {"event_ticker": "KXCPI-26DEC", "strike_type": "greater", "floor_strike": 0.3, "yes_bid_dollars": "0.20", "yes_ask_dollars": "0.21", "open_interest_fp": "120000", "close_time": "2027-01-13T13:30:00Z"},
                ]
            },
            "KXPAYROLLS": {
                "markets": [
                    {"event_ticker": "KXPAYROLLS-26DEC", "strike_type": "greater", "floor_strike": 0.0, "yes_bid_dollars": "0.85", "yes_ask_dollars": "0.86", "open_interest_fp": "30000", "close_time": "2027-01-08T13:30:00Z"},
                    {"event_ticker": "KXPAYROLLS-26DEC", "strike_type": "greater", "floor_strike": 100000.0, "yes_bid_dollars": "0.35", "yes_ask_dollars": "0.37", "open_interest_fp": "30000", "close_time": "2027-01-08T13:30:00Z"},
                ]
            },
            "KXU3": {
                "markets": [
                    {"event_ticker": "KXU3-26DEC", "strike_type": "greater", "floor_strike": 3.9, "yes_bid_dollars": "0.80", "yes_ask_dollars": "0.82", "open_interest_fp": "30000", "close_time": "2027-01-08T13:30:00Z"},
                    {"event_ticker": "KXU3-26DEC", "strike_type": "greater", "floor_strike": 4.5, "yes_bid_dollars": "0.10", "yes_ask_dollars": "0.12", "open_interest_fp": "30000", "close_time": "2027-01-08T13:30:00Z"},
                ]
            },
        }

        def fake_get_all(url: str, **_k: object) -> bytes:
            for key, body in payloads.items():
                if f"series_ticker={key}&" in url:
                    return json.dumps(body).encode()
            raise AssertionError(f"Unexpected URL: {url}")

        fs_ok: dict = {}
        out_ok = fetch_kalshi_macro_expectations(
            now_utc=now, http_get=fake_get_all, classify_fetch_error=classify_fetch_error, feed_states=fs_ok, delay_sec=0.0
        )
        self.assertEqual(fs_ok["kalshi_macro"]["status"], "ok")
        self.assertEqual(out_ok["recession"].prob_pct, 29.5)
        self.assertAlmostEqual(out_ok["cpi_yoy"].summary.implied_median, 3.25, places=2)
        self.assertAlmostEqual(out_ok["payrolls"].summary.tail_below[0.0], 14.5, places=1)

        # Partial failure -> degraded
        def fake_get_partial(url: str, **_k: object) -> bytes:
            if "series_ticker=KXU3&" in url:
                raise TimeoutError("timed out")
            return fake_get_all(url)

        fs_deg: dict = {}
        out_deg = fetch_kalshi_macro_expectations(
            now_utc=now, http_get=fake_get_partial, classify_fetch_error=classify_fetch_error, feed_states=fs_deg, delay_sec=0.0
        )
        self.assertEqual(fs_deg["kalshi_macro"]["status"], "degraded")
        self.assertIsNone(out_deg["u3"])
        self.assertIn("KXU3: timeout", fs_deg["kalshi_macro"]["reason"])

        # HTTP 403 -> short-circuits after first call
        seen_urls: list[str] = []

        def fake_get_403(url: str, **_k: object) -> bytes:
            seen_urls.append(url)
            raise urllib.error.HTTPError(url, 403, "Forbidden", {}, None)

        fs_403: dict = {}
        fetch_kalshi_macro_expectations(
            now_utc=now, http_get=fake_get_403, classify_fetch_error=classify_fetch_error, feed_states=fs_403, delay_sec=0.0
        )
        self.assertEqual(len(seen_urls), 1)
        self.assertEqual(fs_403["kalshi_macro"]["status"], "unavailable")
        self.assertFalse(fs_403["kalshi_macro"]["retryable"])


if __name__ == "__main__":
    unittest.main()
