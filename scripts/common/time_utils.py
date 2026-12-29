"""Layer 0 pure clock, timezone, and ISO date-age helpers (stdlib only)."""

from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

HKT = dt.timezone(dt.timedelta(hours=8))
US_EASTERN_TZ_NAME = "America/New_York"


def us_market_date(now_utc: dt.datetime) -> dt.date:
    """Convert a UTC timestamp to the US Eastern (America/New_York) calendar date."""
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=dt.timezone.utc)
    try:
        return now_utc.astimezone(ZoneInfo(US_EASTERN_TZ_NAME)).date()
    except Exception:
        return now_utc.astimezone(dt.timezone(dt.timedelta(hours=-5))).date()


def format_hkt_timestamp(
    now_utc: dt.datetime | None = None,
    fmt: str = "%Y-%m-%d %H:%M HKT",
) -> str:
    """Format a UTC timestamp (or current UTC time) in Hong Kong Time (UTC+8)."""
    ts = now_utc if now_utc is not None else dt.datetime.now(dt.timezone.utc)
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=dt.timezone.utc)
    return ts.astimezone(HKT).strftime(fmt)


def iso_date_age_days(
    date_str: str,
    ref_date: dt.date | None,
    *,
    clamp_non_negative: bool = True,
) -> int | None:
    """Return calendar-day age of an ISO date string relative to ref_date."""
    if not date_str or ref_date is None:
        return None
    try:
        d_obj = dt.date.fromisoformat(date_str.strip()[:10])
    except ValueError:
        return None
    delta = (ref_date - d_obj).days
    return max(0, delta) if clamp_non_negative else delta
