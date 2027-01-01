"""Layer 1 Kalshi public prediction-market transport and macro-event parsers.

Fetches zero-key public markets from ``api.elections.kalshi.com/trade-api/v2``
and normalizes binary recession odds (``KXRECSSNBER``) plus threshold ladders
(``KXCPIYOY``, ``KXCPI``, ``KXPAYROLLS``, ``KXU3``) into provider-neutral
Layer 0 ``core_analysis.event_odds`` summaries.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import sys
import time
import urllib.parse
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from scripts.common.core_analysis.event_odds import (
    BinaryEventQuote,
    SurvivalCurveSummary,
    ThresholdQuote,
    format_book_liquidity_tag,
    summarize_survival_curve,
)
from scripts.common.core_analysis.parsing import parse_float as _common_parse_float
from scripts.common.core_analysis.time_utils import us_market_date
from scripts.common.transport.errors import is_http_auth_or_blocked
from scripts.common.transport.feed_state import make_feed_state

KALSHI_API_BASE = "https://api.elections.kalshi.com/trade-api/v2"
KALSHI_MAX_BYTES = 2_000_000

_MONTH_ABBR = {
    "JAN": "Jan",
    "FEB": "Feb",
    "MAR": "Mar",
    "APR": "Apr",
    "MAY": "May",
    "JUN": "Jun",
    "JUL": "Jul",
    "AUG": "Aug",
    "SEP": "Sep",
    "OCT": "Oct",
    "NOV": "Nov",
    "DEC": "Dec",
}


def _parse_float(val: Any) -> float | None:
    return _common_parse_float(val, strip_tokens=(",", "$", "%"))


def _parse_iso_utc(raw: Any) -> dt.datetime | None:
    if not raw or not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = dt.datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(dt.timezone.utc)


def kalshi_mid_prob(market: Mapping[str, Any]) -> float | None:
    """Return implied YES probability in ``[0.0, 1.0]`` from Kalshi bid/ask midpoint (fallback: last price)."""
    b = _parse_float(market.get("yes_bid_dollars"))
    a = _parse_float(market.get("yes_ask_dollars"))
    if b is not None and a is not None and (a > 0.0 or b > 0.0) and a >= b:
        return max(0.0, min(1.0, (b + a) / 2.0))
    last = _parse_float(market.get("last_price_dollars"))
    if last is not None and 0.0 <= last <= 1.0:
        return last
    return None


def kalshi_spread_cents(market: Mapping[str, Any]) -> float | None:
    """Return Kalshi YES bid-ask spread in cents, or None when unavailable."""
    b = _parse_float(market.get("yes_bid_dollars"))
    a = _parse_float(market.get("yes_ask_dollars"))
    if b is not None and a is not None and a >= b:
        return round((a - b) * 100.0, 1)
    return None


def _market_oi(market: Mapping[str, Any]) -> float:
    return _parse_float(market.get("open_interest_fp") or market.get("open_interest")) or 0.0


def _market_vol24(market: Mapping[str, Any]) -> float:
    return _parse_float(market.get("volume_24h_fp") or market.get("volume_24h")) or 0.0


def fetch_kalshi_open_markets(
    series_ticker: str,
    *,
    http_get: Callable[..., bytes],
    limit: int = 200,
    max_pages: int = 3,
    timeout: int = 16,
) -> list[dict[str, Any]]:
    """Fetch open markets for one Kalshi series with bounded cursor pagination."""
    markets: list[dict[str, Any]] = []
    cursor = ""
    for _ in range(max(1, max_pages)):
        params = {"series_ticker": series_ticker, "status": "open", "limit": str(limit)}
        if cursor:
            params["cursor"] = cursor
        url = f"{KALSHI_API_BASE}/markets?{urllib.parse.urlencode(params)}"
        payload = json.loads(http_get(url, timeout=timeout, max_bytes=KALSHI_MAX_BYTES).decode("utf-8"))
        if not isinstance(payload, dict) or not isinstance(payload.get("markets"), list):
            raise ValueError(f"Kalshi {series_ticker} payload missing markets list")
        page_markets = [m for m in payload["markets"] if isinstance(m, dict)]
        markets.extend(page_markets)
        next_cursor = str(payload.get("cursor") or "").strip()
        if not next_cursor or len(page_markets) < limit:
            break
        cursor = next_cursor
    return markets


def _format_event_period(event_ticker: str, close_dt: dt.datetime | None) -> str:
    """Format event tickers like KXCPIYOY-26DEC -> 'Dec 2026' or KXRECSSNBER-27 -> '2027'."""
    m = re.search(r"-(\d{2})([A-Z]{3})$", event_ticker.upper())
    if m:
        year = 2000 + int(m.group(1))
        mon = _MONTH_ABBR.get(m.group(2), m.group(2).title())
        return f"{mon} {year}"
    m_yr = re.search(r"-(\d{2})$", event_ticker.upper())
    if m_yr:
        return str(2000 + int(m_yr.group(1)))
    if close_dt is not None:
        return close_dt.strftime("%b %Y")
    return event_ticker


def parse_recession_odds(
    markets: Sequence[Mapping[str, Any]],
    *,
    now_utc: dt.datetime,
    min_days_to_close: int = 60,
) -> BinaryEventQuote | None:
    """Parse active current/forward-year NBER US recession probability from ``KXRECSSNBER`` markets.

    Filters out stale prior-year contracts still awaiting final GDP/NBER settlement
    (e.g. ``KXRECSSNBER-26`` expiring within 30 days at 0–1¢ when ``KXRECSSNBER-27`` is live).
    """
    ref_year = us_market_date(now_utc).year
    candidates: list[tuple[int, dt.datetime, float, Mapping[str, Any], int | None, dt.datetime | None]] = []

    for m in markets:
        mid = kalshi_mid_prob(m)
        if mid is None:
            continue
        ev = str(m.get("event_ticker") or m.get("ticker") or "").strip()
        if not ev:
            continue
        m_yr = re.search(r"-(\d{2})(?:$|[^0-9])", ev.upper())
        ev_year = (2000 + int(m_yr.group(1))) if m_yr else None
        close_dt = _parse_iso_utc(m.get("expected_expiration_time")) or _parse_iso_utc(m.get("close_time"))
        if close_dt is not None and close_dt <= now_utc:
            continue
        if close_dt is not None and (close_dt - now_utc).days < min_days_to_close:
            continue
        if ev_year is not None and ev_year < ref_year:
            continue
        oi = _market_oi(m)
        sort_year = ev_year if ev_year is not None else (close_dt.year if close_dt is not None else 9999)
        sort_dt = close_dt or dt.datetime(9999, 12, 31, tzinfo=dt.timezone.utc)
        candidates.append((sort_year, sort_dt, -oi, m, ev_year, close_dt))

    if not candidates:
        return None
    candidates.sort(key=lambda item: (item[0], item[1], item[2]))
    _, _, _, chosen, ev_year, close_dt = candidates[0]
    mid = kalshi_mid_prob(chosen)
    if mid is None:
        return None
    ev = str(chosen.get("event_ticker") or chosen.get("ticker") or "").strip()
    sp = kalshi_spread_cents(chosen)
    oi = _market_oi(chosen)
    vol24 = _market_vol24(chosen)
    year_lbl = str(ev_year) if ev_year is not None else _format_event_period(ev, close_dt)
    return BinaryEventQuote(
        label=f"{year_lbl} US Recession (NBER)",
        event_id=ev,
        prob_pct=round(mid * 100.0, 1),
        spread_cents=sp,
        open_interest=oi,
        volume_24h=vol24,
        close_date=close_dt.date().isoformat() if close_dt is not None else "",
        liquidity_tag=format_book_liquidity_tag(oi, sp),
    )


@dataclass(frozen=True, slots=True)
class MacroDistributionSnapshot:
    """Nearest upcoming macro release implied distribution parsed from a Kalshi threshold series."""

    series_ticker: str
    event_ticker: str
    period_label: str
    release_date: str
    summary: SurvivalCurveSummary


def parse_macro_distribution(
    markets: Sequence[Mapping[str, Any]],
    *,
    series_ticker: str,
    now_utc: dt.datetime,
    above_thresholds: Sequence[float] = (),
    below_thresholds: Sequence[float] = (),
) -> MacroDistributionSnapshot | None:
    """Parse the nearest upcoming open release from a ``strike_type='greater'`` Kalshi series."""
    grouped: dict[str, list[Mapping[str, Any]]] = {}
    for m in markets:
        ev = str(m.get("event_ticker") or "").strip()
        if not ev:
            continue
        if str(m.get("strike_type") or "").strip().lower() != "greater":
            continue
        if _parse_float(m.get("floor_strike")) is None:
            continue
        grouped.setdefault(ev, []).append(m)

    candidates: list[tuple[dt.datetime, str, list[Mapping[str, Any]]]] = []
    for ev, ems in grouped.items():
        close_dts = [
            d
            for m in ems
            if (d := (_parse_iso_utc(m.get("expected_expiration_time")) or _parse_iso_utc(m.get("close_time"))))
            is not None
        ]
        ev_close = min(close_dts) if close_dts else None
        if ev_close is not None and ev_close <= now_utc:
            continue
        sort_dt = ev_close or dt.datetime(9999, 12, 31, tzinfo=dt.timezone.utc)
        candidates.append((sort_dt, ev, ems))

    candidates.sort(key=lambda item: (item[0], item[1]))
    for sort_dt, ev, ems in candidates:
        quotes: list[ThresholdQuote] = []
        for m in ems:
            floor = _parse_float(m.get("floor_strike"))
            mid = kalshi_mid_prob(m)
            if floor is None or mid is None:
                continue
            quotes.append(
                ThresholdQuote(
                    threshold=floor,
                    prob_above=mid,
                    spread_cents=kalshi_spread_cents(m),
                    open_interest=_market_oi(m),
                    volume_24h=_market_vol24(m),
                )
            )
        if len(quotes) < 2:
            continue
        summary = summarize_survival_curve(
            quotes,
            above_thresholds=above_thresholds,
            below_thresholds=below_thresholds,
        )
        if summary.implied_median is None:
            continue
        close_dt = sort_dt if sort_dt.year < 9999 else None
        return MacroDistributionSnapshot(
            series_ticker=series_ticker,
            event_ticker=ev,
            period_label=_format_event_period(ev, close_dt),
            release_date=close_dt.date().isoformat() if close_dt is not None else "",
            summary=summary,
        )
    return None


KALSHI_MACRO_SERIES_SPECS: tuple[tuple[str, str, tuple[float, ...], tuple[float, ...]], ...] = (
    ("cpi_yoy", "KXCPIYOY", (3.0,), ()),
    ("cpi_mom", "KXCPI", (0.3,), ()),
    ("payrolls", "KXPAYROLLS", (), (0.0,)),
    ("u3", "KXU3", (4.5,), ()),
)


def fetch_kalshi_macro_expectations(
    *,
    now_utc: dt.datetime,
    http_get: Callable[..., bytes],
    classify_fetch_error: Callable[[Exception], tuple[str, bool]],
    feed_states: dict[str, dict[str, Any]] | None = None,
    delay_sec: float = 0.12,
) -> dict[str, Any]:
    """Fetch the 5 liquid Kalshi macro series (recession, CPI YoY/MoM, NFP, U-3) with fault isolation."""
    result: dict[str, Any] = {
        "recession": None,
        "cpi_yoy": None,
        "cpi_mom": None,
        "payrolls": None,
        "u3": None,
    }
    errors: list[tuple[str, str, bool]] = []
    auth_blocked = False

    try:
        rec_markets = fetch_kalshi_open_markets("KXRECSSNBER", http_get=http_get, limit=50, max_pages=1)
        result["recession"] = parse_recession_odds(rec_markets, now_utc=now_utc)
        if result["recession"] is None:
            errors.append(("KXRECSSNBER", "no_active_contract", False))
    except Exception as exc:
        print(f"[warn] Kalshi KXRECSSNBER unavailable: {exc}", file=sys.stderr)
        reason, retryable = classify_fetch_error(exc)
        errors.append(("KXRECSSNBER", reason, retryable))
        if is_http_auth_or_blocked(exc):
            auth_blocked = True

    if not auth_blocked:
        for key, series_ticker, above_th, below_th in KALSHI_MACRO_SERIES_SPECS:
            if delay_sec > 0:
                time.sleep(delay_sec)
            try:
                mkts = fetch_kalshi_open_markets(series_ticker, http_get=http_get, limit=200, max_pages=2)
                snap = parse_macro_distribution(
                    mkts,
                    series_ticker=series_ticker,
                    now_utc=now_utc,
                    above_thresholds=above_th,
                    below_thresholds=below_th,
                )
                result[key] = snap
                if snap is None:
                    errors.append((series_ticker, "no_bracketed_median", False))
            except Exception as exc:
                print(f"[warn] Kalshi {series_ticker} unavailable: {exc}", file=sys.stderr)
                reason, retryable = classify_fetch_error(exc)
                errors.append((series_ticker, reason, retryable))
                if is_http_auth_or_blocked(exc):
                    break

    loaded = sum(1 for v in result.values() if v is not None)
    total = len(result)
    if feed_states is not None:
        label = "Kalshi Macro (`RECSS/CPI/NFP/U3`)"
        if loaded == total and not errors:
            feed_states["kalshi_macro"] = make_feed_state(
                label,
                "ok",
                as_of="live",
                detail=f"{loaded}/{total} macro series",
            )
        elif loaded > 0:
            err_s = "; ".join(f"{t}: {r}" for t, r, _ in errors) if errors else f"{total - loaded} missing"
            feed_states["kalshi_macro"] = make_feed_state(
                label,
                "degraded",
                as_of="live",
                reason=err_s,
                retryable=any(ret for _, _, ret in errors),
                detail=f"{loaded}/{total} macro series",
            )
        else:
            err_s = "; ".join(f"{t}: {r}" for t, r, _ in errors) if errors else "empty_response"
            feed_states["kalshi_macro"] = make_feed_state(
                label,
                "unavailable",
                reason=err_s,
                retryable=any(ret for _, _, ret in errors) if errors else True,
            )
    return result
