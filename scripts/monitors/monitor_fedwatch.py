#!/usr/bin/env python3
"""Daily Institutional FedWatch, US Rates, Real Yields & Liquidity Plumbing Monitor.

Uses locked Python 3.12 runtime dependencies via `scripts/common/` (`httpx`, `tenacity`, `pydantic`, `beautifulsoup4`, `jinja2`).
Free official public data sources:
  1. Kalshi CFTC-regulated FOMC markets (KXFEDDECISION) — meeting odds, implied path & book liquidity
  2. Polymarket Gamma API (public-search, no key) — live cross-venue FOMC probability & volume check
  3. U.S. Treasury Nominal Yield Curve CSV (home.treasury.gov) — 1M to 30Y nominal yields, 1W/1M moves & curve shape
  4. U.S. Treasury Real Yield Curve (TIPS) CSV (home.treasury.gov) — 5Y/10Y/30Y real yields, breakevens & 5Y5Y fwd
  5. Federal Reserve Bank of New York Markets API (markets.newyorkfed.org) — EFFR, Target Range, SOFR & ON RRP
  6. Finviz Batch Screener — Portfolio rates-transmission tape (MBB, TLT, TIP, ITB, UUP, RKT, NBIS, BE)
  7. Google News RSS — Filtered Federal Reserve / FOMC / Treasury rates headlines
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import io
import json
import math
import os
import re
import sys
import urllib.error
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts.common.analytics import parse_tauric_move_bars
from scripts.common.concurrency import collect_feeds_parallel
from scripts.common.csv_history import load_csv_by_date, write_csv_rows
from scripts.common.errors import is_http_auth_or_blocked
from scripts.common.feed_state import classify_fetch_error as _common_classify_fetch_error
from scripts.common.feed_state import make_feed_state, render_feed_provenance_markdown
from scripts.common.finviz import fetch_finviz_screener_views
from scripts.common.http import http_get_bytes as _common_http_get_bytes
from scripts.common.http import send_webhook as _common_send_webhook
from scripts.common.monitor_io import dispatch_webhook_safe, emit_report_output
from scripts.common.parsing import parse_float as _common_parse_float
from scripts.common.rss import build_google_news_rss_url, parse_rss_feed
from scripts.common.svg import render_svg_document
from scripts.common.tauric import TAURIC_MAX_BYTES, fetch_tauric_move_series, parse_tauric_http_error
from scripts.common.tauric import tauric_http_get as _common_tauric_http_get
from scripts.common.time_utils import HKT, iso_date_age_days, us_market_date

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

MONTH_MAP = {
    "JAN": 1,
    "FEB": 2,
    "MAR": 3,
    "APR": 4,
    "MAY": 5,
    "JUN": 6,
    "JUL": 7,
    "AUG": 8,
    "SEP": 9,
    "OCT": 10,
    "NOV": 11,
    "DEC": 12,
}

FULL_MONTH_MAP = {
    "january": (1, "Jan"),
    "february": (2, "Feb"),
    "march": (3, "Mar"),
    "april": (4, "Apr"),
    "may": (5, "May"),
    "june": (6, "Jun"),
    "july": (7, "Jul"),
    "august": (8, "Aug"),
    "september": (9, "Sep"),
    "october": (10, "Oct"),
    "november": (11, "Nov"),
    "december": (12, "Dec"),
}
MONTH_NUM_TO_ABBR = {num: abbr for num, abbr in FULL_MONTH_MAP.values()}

OUTCOME_ORDER = ["C26", "C25", "H0", "H25", "H26"]
OUTCOME_LABELS = {
    "C26": "Cut >25bp",
    "C25": "Cut 25bp",
    "H0": "Hold",
    "H25": "Hike 25bp",
    "H26": "Hike >25bp",
}
OUTCOME_BPS = {
    "C26": -50.0,
    "C25": -25.0,
    "H0": 0.0,
    "H25": 25.0,
    "H26": 50.0,
}

POLYMARKET_SEARCH_URL = "https://gamma-api.polymarket.com/public-search"
POLYMARKET_MAX_BYTES = 2_000_000
TAURIC_API_KEY = os.getenv("TAURIC_API_KEY", "").strip()

NYFED_EFFR_URL = "https://markets.newyorkfed.org/api/rates/unsecured/effr/last/5.json"
NYFED_SOFR_URL = "https://markets.newyorkfed.org/api/rates/secured/sofr/last/5.json"
NYFED_RRP_URL = "https://markets.newyorkfed.org/api/rp/reverserepo/all/results/last/5.json"

RATES_ETFS: list[tuple[str, str, str]] = [
    ("MBB", "Agency MBS ETF", "Mortgage Spread / RKT Refi Channel"),
    ("TLT", "20Y+ Treasury ETF", "Long Duration & Bond Vol (MOVE Proxy)"),
    ("TIP", "TIPS Bond ETF", "Real-Yield / Inflation Demand"),
    ("ITB", "US Homebuilders", "Housing Rate-Sensitivity Beta"),
    ("UUP", "US Dollar Index", "FX / Global Financial Conditions"),
]

RATES_STOCKS: list[tuple[str, str, str]] = [
    ("RKT", "Rocket Companies", "Direct Mortgage / Refi Watchlist Beta"),
    ("NBIS", "Nebius Group", "Long-Duration AI Equity Watchlist"),
    ("BE", "Bloom Energy", "CapEx / Rate-Sensitive AI Power Beta"),
]

HISTORY_COLUMNS = [
    "date",
    "us2y",
    "us5y",
    "us10y",
    "us30y",
    "spread_2s10s_bp",
    "real_5y",
    "real_10y",
    "real_30y",
    "be_5y",
    "be_10y",
    "fwd_5y5y",
    "effr",
    "sofr",
    "rrp_bn",
    "implied_terminal",
    "regime",
]

NOISE_HEADLINE_SUBSTRINGS = (
    "no precious metals",
    "market report on friday",
    "market report on monday",
    "bitcoin",
    "dogecoin",
    "shiba",
    "meme coin",
)

FEED_PROVENANCE_ORDER = (
    "kalshi_fomc",
    "polymarket_fomc",
    "treasury_curves",
    "nyfed_plumbing",
    "tauric_move",
    "finviz_tape",
    "fed_news",
)


def _classify_fetch_error(exc: Exception) -> tuple[str, bool]:
    """Classify an upstream fetch/parse exception into (reason, retryable)."""
    return _common_classify_fetch_error(exc, style="standard")


def http_get(url: str, timeout: int = 16, max_bytes: int | None = None) -> bytes:
    return _common_http_get_bytes(
        url,
        timeout=timeout,
        max_bytes=max_bytes,
        user_agent=USER_AGENT,
        accept="application/json, application/xml, text/xml, text/csv, */*",
    )


def _parse_float(val: Any) -> float | None:
    return _common_parse_float(val, strip_tokens=(",", "$", "%"))


def _parse_ust_date(raw: str) -> str:
    raw = raw.strip()
    for fmt in ("%m/%d/%Y", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(raw, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return raw


def _prob_pct(market: dict[str, Any]) -> float:
    """Compute implied probability (%) from Kalshi yes_bid/yes_ask midpoint."""
    bid = market.get("yes_bid_dollars")
    ask = market.get("yes_ask_dollars")
    last = market.get("last_price_dollars")
    try:
        if bid is not None and ask is not None:
            b, a = float(bid), float(ask)
            if a > 0 or b > 0:
                return ((b + a) / 2.0) * 100.0
        if last is not None:
            return float(last) * 100.0
    except Exception:
        pass
    return 0.0


def _bid_ask_spread_cents(market: dict[str, Any]) -> float | None:
    b = _parse_float(market.get("yes_bid_dollars"))
    a = _parse_float(market.get("yes_ask_dollars"))
    if b is not None and a is not None and a >= b:
        return round((a - b) * 100.0, 1)
    return None


def _parse_event_sort_key(event_ticker: str) -> tuple[int, int, str]:
    """Parse KXFEDDECISION-27JAN into (2027, 1, 'Jan 2027')."""
    m = re.search(r"-(\d{2})([A-Z]{3})$", event_ticker.upper())
    if not m:
        return (9999, 12, event_ticker)
    year = 2000 + int(m.group(1))
    mon_str = m.group(2)
    month = MONTH_MAP.get(mon_str, 12)
    label = f"{mon_str.title()} {year}"
    return (year, month, label)


def fetch_fomc_probabilities(
    max_meetings: int = 8,
    *,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Fetch upcoming FOMC meeting rate decision probabilities & book liquidity from Kalshi."""
    url = "https://api.elections.kalshi.com/trade-api/v2/markets?series_ticker=KXFEDDECISION&status=open&limit=200"
    meetings: list[dict[str, Any]] = []
    try:
        data = json.loads(http_get(url).decode("utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("markets"), list):
            raise ValueError("Kalshi payload missing markets list")
        grouped: dict[str, dict[str, Any]] = {}
        for m in data.get("markets", []):
            ev = (m.get("event_ticker") or "").strip()
            ticker = (m.get("ticker") or "").strip()
            if not ev or "-" not in ticker:
                continue
            code = ticker.rsplit("-", 1)[-1].upper()
            if code in OUTCOME_LABELS:
                rec = grouped.setdefault(ev, {"probs": {}, "oi": 0.0, "vol24": 0.0, "spreads": []})
                rec["probs"][code] = _prob_pct(m)
                oi = _parse_float(m.get("open_interest_fp") or m.get("open_interest")) or 0.0
                v24 = _parse_float(m.get("volume_24h_fp") or m.get("volume_24h")) or 0.0
                rec["oi"] += oi
                rec["vol24"] += v24
                sp = _bid_ask_spread_cents(m)
                if sp is not None:
                    rec["spreads"].append(sp)

        for ev, rec in grouped.items():
            probs = rec["probs"]
            year, month, label = _parse_event_sort_key(ev)
            raw_sum = sum(probs.values())
            norm_probs = {
                k: (probs.get(k, 0.0) / raw_sum * 100.0 if raw_sum > 0 else 0.0)
                for k in OUTCOME_ORDER
            }
            top_code = max(OUTCOME_ORDER, key=lambda k: norm_probs[k])
            exp_bps = sum((norm_probs[k] / 100.0) * OUTCOME_BPS[k] for k in OUTCOME_ORDER)
            avg_spread_c = (
                round(sum(rec["spreads"]) / len(rec["spreads"]), 1)
                if rec["spreads"]
                else None
            )
            oi_total = rec["oi"]
            if oi_total >= 100_000 and (avg_spread_c is None or avg_spread_c <= 2.5):
                liq_tag = f"Liquid ({oi_total / 1000:.0f}k OI)"
            elif oi_total >= 25_000:
                liq_tag = f"Mod ({oi_total / 1000:.0f}k OI)"
            else:
                liq_tag = f"Thin ({oi_total / 1000:.0f}k OI)"
            if avg_spread_c is not None and avg_spread_c >= 4.0:
                liq_tag += f" · {avg_spread_c:.0f}¢ spd"

            meetings.append(
                {
                    "sort_key": (year, month),
                    "label": label,
                    "event": ev,
                    "probs": norm_probs,
                    "top_code": top_code,
                    "base_case": f"{OUTCOME_LABELS[top_code]} ({norm_probs[top_code]:.0f}%)",
                    "expected_bps": exp_bps,
                    "open_interest": oi_total,
                    "avg_spread_cents": avg_spread_c,
                    "liquidity_tag": liq_tag,
                }
            )
        meetings.sort(key=lambda x: x["sort_key"])
        result = meetings[:max_meetings]
        if feed_states is not None:
            if result:
                feed_states["kalshi_fomc"] = make_feed_state(
                    "Kalshi (`KXFEDDECISION`)",
                    "ok",
                    as_of="live",
                    detail=f"{len(result)} open meetings",
                )
            else:
                feed_states["kalshi_fomc"] = make_feed_state(
                    "Kalshi (`KXFEDDECISION`)",
                    "degraded",
                    as_of="live",
                    reason="no_open_meetings",
                    retryable=False,
                    detail="0 open KXFEDDECISION markets returned",
                )
        return result
    except Exception as exc:
        print(f"[warn] Kalshi FOMC probabilities unavailable: {exc}", file=sys.stderr)
        if feed_states is not None:
            reason, retryable = _classify_fetch_error(exc)
            feed_states["kalshi_fomc"] = make_feed_state(
                "Kalshi (`KXFEDDECISION`)",
                "unavailable",
                reason=reason,
                retryable=retryable,
            )
        return []


def _parse_json_string_list(raw: Any) -> list[str] | None:
    """Decode Polymarket's JSON-encoded string list (or accept a validated list of strings)."""
    val = raw
    if isinstance(raw, str):
        try:
            val = json.loads(raw)
        except json.JSONDecodeError:
            return None
    if isinstance(val, list) and val and all(isinstance(x, str) and x.strip() for x in val):
        return [x.strip() for x in val]
    return None


def _map_polymarket_outcome_code(label_text: str) -> str | None:
    """Map Polymarket Fed decision bucket text to Kalshi OUTCOME_ORDER codes."""
    low = label_text.lower()
    if "no change" in low or "unchanged" in low:
        return "H0"
    if "decrease" in low or "cut" in low:
        if re.search(r"\b50\+?\s*bp", low):
            return "C26"
        if re.search(r"\b25\s*bp", low):
            return "C25"
    if "increase" in low or "hike" in low:
        if re.search(r"\b50\+?\s*bp", low):
            return "H26"
        if re.search(r"\b25\+?\s*bp", low):
            return "H25"
    return None


def _extract_polymarket_meeting_key(question: str, end_date: str) -> tuple[int, int, str] | None:
    """Extract (year, month, 'Jan 2027') from Polymarket question text or ISO endDate."""
    m = re.search(
        r"\b(january|february|march|april|may|june|july|august|september|october|november|december)\s+(20\d{2})\b",
        question.lower(),
    )
    if m:
        month, abbr = FULL_MONTH_MAP[m.group(1)]
        year = int(m.group(2))
        return (year, month, f"{abbr} {year}")
    if end_date:
        m_iso = re.match(r"^(20\d{2})-(\d{2})-", end_date.strip())
        if m_iso:
            year = int(m_iso.group(1))
            month = int(m_iso.group(2))
            abbr = MONTH_NUM_TO_ABBR.get(month)
            if abbr:
                return (year, month, f"{abbr} {year}")
    return None


def _format_usd_volume(vol: float) -> str:
    if vol >= 1_000_000:
        return f"${vol / 1_000_000:.1f}M vol"
    if vol >= 1_000:
        return f"${vol / 1_000:.0f}k vol"
    return f"${vol:.0f} vol"


def parse_polymarket_fomc_payload(
    payload: Any,
    *,
    max_meetings: int = 8,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Validate and normalize Polymarket Gamma public-search FOMC events.

    Treats a malformed top-level payload as an error (raises ValueError) and counts
    incomplete/malformed individual markets rather than guessing missing probabilities.
    """
    if not isinstance(payload, dict) or not isinstance(payload.get("events"), list):
        raise ValueError("Polymarket payload missing events list")

    stats = {"events_matched": 0, "skipped_markets": 0}
    best_by_meeting: dict[tuple[int, int], dict[str, Any]] = {}

    for ev in payload["events"]:
        if not isinstance(ev, dict):
            stats["skipped_markets"] += 1
            continue
        if ev.get("closed") is True or ev.get("archived") is True or ev.get("active") is False:
            continue
        slug = str(ev.get("slug") or "").lower()
        title = str(ev.get("title") or "").lower()
        if "fed-decision" not in slug and "fed decision" not in title:
            continue
        markets = ev.get("markets")
        if not isinstance(markets, list):
            stats["skipped_markets"] += 1
            continue

        probs_raw: dict[str, float] = {}
        vol_sum = 0.0
        meeting_key: tuple[int, int, str] | None = None

        for m in markets:
            if not isinstance(m, dict):
                stats["skipped_markets"] += 1
                continue
            if m.get("closed") is True or m.get("archived") is True or m.get("active") is False:
                continue
            outcomes = _parse_json_string_list(m.get("outcomes"))
            prices = _parse_json_string_list(m.get("outcomePrices"))
            if not outcomes or not prices or len(outcomes) != len(prices):
                stats["skipped_markets"] += 1
                continue
            yes_idx = next((i for i, o in enumerate(outcomes) if o.lower() == "yes"), None)
            if yes_idx is None:
                stats["skipped_markets"] += 1
                continue
            yes_prob = _parse_float(prices[yes_idx])
            if yes_prob is None or not (0.0 <= yes_prob <= 1.0):
                stats["skipped_markets"] += 1
                continue

            question = str(m.get("question") or "")
            bucket_text = str(m.get("groupItemTitle") or "") or question
            code = _map_polymarket_outcome_code(bucket_text) or _map_polymarket_outcome_code(question)
            if code is None:
                stats["skipped_markets"] += 1
                continue

            if meeting_key is None:
                meeting_key = _extract_polymarket_meeting_key(
                    question, str(m.get("endDate") or ev.get("endDate") or "")
                )

            probs_raw[code] = yes_prob * 100.0
            vol_num = _parse_float(m.get("volumeNum"))
            if vol_num is not None and vol_num >= 0:
                vol_sum += vol_num

        if meeting_key is None or len(probs_raw) < 3:
            continue
        raw_sum = sum(probs_raw.values())
        if raw_sum <= 0:
            continue

        year, month, label = meeting_key
        norm_probs = {k: (probs_raw.get(k, 0.0) / raw_sum) * 100.0 for k in OUTCOME_ORDER}
        top_code = max(OUTCOME_ORDER, key=lambda k: norm_probs[k])
        exp_bps = sum((norm_probs[k] / 100.0) * OUTCOME_BPS[k] for k in OUTCOME_ORDER)
        ev_vol = _parse_float(ev.get("volume"))
        total_vol = max(vol_sum, ev_vol or 0.0)

        rec = {
            "sort_key": (year, month),
            "label": label,
            "slug": str(ev.get("slug") or ""),
            "probs": norm_probs,
            "top_code": top_code,
            "base_case": f"{OUTCOME_LABELS[top_code]} ({norm_probs[top_code]:.0f}%)",
            "expected_bps": exp_bps,
            "volume_usd": total_vol,
            "volume_tag": _format_usd_volume(total_vol),
        }
        stats["events_matched"] += 1
        prev = best_by_meeting.get((year, month))
        if prev is None or total_vol > prev["volume_usd"]:
            best_by_meeting[(year, month)] = rec

    ordered = sorted(best_by_meeting.values(), key=lambda x: x["sort_key"])
    return ordered[:max_meetings], stats


def fetch_polymarket_fomc_odds(
    max_meetings: int = 8,
    *,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Fetch live open FOMC decision odds from Polymarket's public Gamma API (no key)."""
    url = f"{POLYMARKET_SEARCH_URL}?{urllib.parse.urlencode({'q': 'Fed decision', 'limit_per_type': '25'})}"
    try:
        raw = http_get(url, timeout=16, max_bytes=POLYMARKET_MAX_BYTES)
        payload = json.loads(raw.decode("utf-8"))
        meetings, stats = parse_polymarket_fomc_payload(payload, max_meetings=max_meetings)
        if feed_states is not None:
            skipped = stats["skipped_markets"]
            if meetings and skipped == 0:
                feed_states["polymarket_fomc"] = make_feed_state(
                    "Polymarket (`gamma-api`)",
                    "ok",
                    as_of="live",
                    detail=f"{len(meetings)} open meetings (live-only)",
                )
            elif meetings:
                feed_states["polymarket_fomc"] = make_feed_state(
                    "Polymarket (`gamma-api`)",
                    "degraded",
                    as_of="live",
                    reason=f"partial_schema ({skipped} incomplete market(s) skipped)",
                    retryable=False,
                    detail=f"{len(meetings)} open meetings",
                )
            else:
                feed_states["polymarket_fomc"] = make_feed_state(
                    "Polymarket (`gamma-api`)",
                    "degraded",
                    as_of="live",
                    reason="no_open_fed_markets",
                    retryable=False,
                    detail="0 open Fed decision events matched",
                )
        return meetings
    except Exception as exc:
        print(f"[warn] Polymarket FOMC cross-check unavailable: {exc}", file=sys.stderr)
        if feed_states is not None:
            reason, retryable = _classify_fetch_error(exc)
            feed_states["polymarket_fomc"] = make_feed_state(
                "Polymarket (`gamma-api`)",
                "unavailable",
                reason=reason,
                retryable=retryable,
            )
        return []


def compare_venue_odds(
    kalshi_meetings: list[dict[str, Any]],
    poly_meetings: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Compare overlapping Kalshi and Polymarket FOMC meetings by label."""
    poly_by_label = {m["label"]: m for m in poly_meetings}
    comparisons: dict[str, dict[str, Any]] = {}
    for km in kalshi_meetings:
        pm = poly_by_label.get(km["label"])
        if not pm:
            continue
        k_probs = km.get("probs") or {}
        p_probs = pm.get("probs") or {}
        k_top = km.get("top_code") or max(OUTCOME_ORDER, key=lambda c: k_probs.get(c, 0.0))
        p_top = pm.get("top_code") or max(OUTCOME_ORDER, key=lambda c: p_probs.get(c, 0.0))
        prob_delta_pp = round(p_probs.get(k_top, 0.0) - k_probs.get(k_top, 0.0), 1)
        exp_bps_delta = round(pm.get("expected_bps", 0.0) - km.get("expected_bps", 0.0), 1)
        divergent = (k_top != p_top) or abs(prob_delta_pp) >= 5.0 or abs(exp_bps_delta) >= 3.0
        cell = f"{pm['base_case']} · {pm.get('volume_tag', '')} ({prob_delta_pp:+.1f}pp)"
        if divergent:
            cell = f"⚠️ {cell}"
        comparisons[km["label"]] = {
            "label": km["label"],
            "kalshi_base": km.get("base_case", ""),
            "poly_base": pm.get("base_case", ""),
            "kalshi_top_code": k_top,
            "poly_top_code": p_top,
            "base_prob_delta_pp": prob_delta_pp,
            "exp_bps_delta": exp_bps_delta,
            "volume_tag": pm.get("volume_tag", ""),
            "divergent": divergent,
            "cell": cell,
        }
    return comparisons


def _fetch_ust_csv_rows(
    curve_type: str,
    now_utc: dt.datetime,
    errors: list[tuple[str, bool]] | None = None,
) -> list[dict[str, str]]:
    """Fetch current & prior year official U.S. Treasury daily curve CSV rows (newest-first, deduplicated)."""
    rows_by_iso: dict[str, dict[str, str]] = {}
    for yr in (now_utc.year, now_utc.year - 1):
        url = (
            f"https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"
            f"daily-treasury-rates.csv/{yr}/all?type={curve_type}"
            f"&field_tdr_date_value={yr}&page&_format=csv"
        )
        try:
            text = http_get(url, timeout=18).decode("utf-8", errors="replace").lstrip("\ufeff").strip()
            for row in csv.DictReader(io.StringIO(text)):
                d_raw = (row.get("Date") or "").strip()
                if not d_raw:
                    continue
                iso = _parse_ust_date(d_raw)
                row["_iso"] = iso
                rows_by_iso[iso] = row
        except Exception as exc:
            print(f"[warn] US Treasury {curve_type} ({yr}) unavailable: {exc}", file=sys.stderr)
            if errors is not None:
                errors.append(_classify_fetch_error(exc))
    return [rows_by_iso[d] for d in sorted(rows_by_iso.keys(), reverse=True)]


def classify_curve_move(y2_chg_bp: float | None, y10_chg_bp: float | None) -> str:
    """Classify the curve move direction (Bear/Bull Steepener/Flattener)."""
    if y2_chg_bp is None or y10_chg_bp is None:
        return "Mixed / Flat"
    slope_chg = y10_chg_bp - y2_chg_bp
    if abs(y2_chg_bp) < 4.0 and abs(y10_chg_bp) < 4.0:
        return "Range-Bound"
    if y10_chg_bp >= 4.0 and y2_chg_bp >= 4.0:
        if slope_chg >= 4.0:
            return "Bear Steepener (Term-Premium / Fiscal Selloff)"
        if slope_chg <= -4.0:
            return "Bear Flattener (Hawkish Fed Pricing)"
        return "Parallel Bear Selloff"
    if y10_chg_bp <= -4.0 and y2_chg_bp <= -4.0:
        if slope_chg >= 4.0:
            return "Bull Steepener (Growth Scare / Cut Pricing)"
        if slope_chg <= -4.0:
            return "Bull Flattener (Duration Rally)"
        return "Parallel Bull Rally"
    return "Twist Steepener" if slope_chg > 0 else "Twist Flattener"


def fetch_treasury_curves(
    now_utc: dt.datetime,
    *,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Fetch official U.S. Treasury Nominal + Real (TIPS) curves, breakevens, 1W/1M moves & 60D history."""
    nom_errors: list[tuple[str, bool]] = []
    nom_rows = _fetch_ust_csv_rows("daily_treasury_yield_curve", now_utc, errors=nom_errors)
    if not nom_rows:
        if feed_states is not None:
            reason = nom_errors[0][0] if nom_errors else "empty_csv"
            retryable = any(r for _, r in nom_errors) if nom_errors else True
            feed_states["treasury_curves"] = make_feed_state(
                "U.S. Treasury (`Nominal + TIPS`)",
                "unavailable",
                reason=reason,
                retryable=retryable,
            )
        return None
    real_errors: list[tuple[str, bool]] = []
    real_rows = _fetch_ust_csv_rows("daily_treasury_real_yield_curve", now_utc, errors=real_errors)
    real_by_iso = {r["_iso"]: r for r in real_rows}

    latest = nom_rows[0]
    prev_1w = nom_rows[5] if len(nom_rows) > 5 else (nom_rows[-1] if len(nom_rows) > 1 else None)
    prev_1m = nom_rows[21] if len(nom_rows) > 21 else (nom_rows[-1] if len(nom_rows) > 1 else None)

    latest_iso = latest["_iso"]
    real_latest = real_by_iso.get(latest_iso) or (real_rows[0] if real_rows else None)
    real_1w = real_by_iso.get(prev_1w["_iso"]) if prev_1w else (real_rows[5] if len(real_rows) > 5 else None)
    real_1m = real_by_iso.get(prev_1m["_iso"]) if prev_1m else (real_rows[21] if len(real_rows) > 21 else None)

    tenors = ["1 Mo", "3 Mo", "1 Yr", "2 Yr", "5 Yr", "10 Yr", "30 Yr"]
    real_col_map = {"5 Yr": "5 YR", "10 Yr": "10 YR", "30 Yr": "30 YR"}

    yields: dict[str, dict[str, float | None]] = {}
    for t in tenors:
        cur = _parse_float(latest.get(t))
        p1w = _parse_float(prev_1w.get(t)) if prev_1w else None
        p1m = _parse_float(prev_1m.get(t)) if prev_1m else None
        wow_bps = (cur - p1w) * 100.0 if (cur is not None and p1w is not None) else None
        mom_bps = (cur - p1m) * 100.0 if (cur is not None and p1m is not None) else None

        real_cur = real_wow = real_mom = be_cur = be_mom = None
        if t in real_col_map and real_latest:
            rc = real_col_map[t]
            real_cur = _parse_float(real_latest.get(rc))
            r1w = _parse_float(real_1w.get(rc)) if real_1w else None
            r1m = _parse_float(real_1m.get(rc)) if real_1m else None
            if real_cur is not None and r1w is not None:
                real_wow = (real_cur - r1w) * 100.0
            if real_cur is not None and r1m is not None:
                real_mom = (real_cur - r1m) * 100.0
            if cur is not None and real_cur is not None:
                be_cur = round(cur - real_cur, 2)
                if p1m is not None and r1m is not None:
                    be_mom = (be_cur - (p1m - r1m)) * 100.0

        yields[t] = {
            "cur": cur,
            "wow_bps": wow_bps,
            "mom_bps": mom_bps,
            "real_cur": real_cur,
            "real_wow_bps": real_wow,
            "real_mom_bps": real_mom,
            "be_cur": be_cur,
            "be_mom_bps": be_mom,
        }

    def _sp(hi: str, lo: str) -> float | None:
        a, b = yields[hi]["cur"], yields[lo]["cur"]
        return (a - b) * 100.0 if (a is not None and b is not None) else None

    spread_2s10s = _sp("10 Yr", "2 Yr")
    spread_3m10y = _sp("10 Yr", "3 Mo")
    spread_5s30s = _sp("30 Yr", "5 Yr")

    be5 = yields["5 Yr"]["be_cur"]
    be10 = yields["10 Yr"]["be_cur"]
    fwd_5y5y = round(2.0 * be10 - be5, 2) if (be10 is not None and be5 is not None) else None

    curve_move_1m = classify_curve_move(yields["2 Yr"]["mom_bps"], yields["10 Yr"]["mom_bps"])
    curve_move_1w = classify_curve_move(yields["2 Yr"]["wow_bps"], yields["10 Yr"]["wow_bps"])

    # Build chronological 60-session history for CSV & SVG trend chart
    series_60d: list[dict[str, Any]] = []
    for row in reversed(nom_rows[:65]):
        iso = row["_iso"]
        y2 = _parse_float(row.get("2 Yr"))
        y5 = _parse_float(row.get("5 Yr"))
        y10 = _parse_float(row.get("10 Yr"))
        y30 = _parse_float(row.get("30 Yr"))
        rrow = real_by_iso.get(iso)
        r5 = _parse_float(rrow.get("5 YR")) if rrow else None
        r10 = _parse_float(rrow.get("10 YR")) if rrow else None
        r30 = _parse_float(rrow.get("30 YR")) if rrow else None
        b5 = round(y5 - r5, 2) if (y5 is not None and r5 is not None) else None
        b10 = round(y10 - r10, 2) if (y10 is not None and r10 is not None) else None
        f55 = round(2.0 * b10 - b5, 2) if (b10 is not None and b5 is not None) else None
        series_60d.append(
            {
                "date": iso,
                "us2y": y2,
                "us5y": y5,
                "us10y": y10,
                "us30y": y30,
                "spread_2s10s_bp": round((y10 - y2) * 100.0, 1) if (y10 is not None and y2 is not None) else None,
                "real_5y": r5,
                "real_10y": r10,
                "real_30y": r30,
                "be_5y": b5,
                "be_10y": b10,
                "fwd_5y5y": f55,
            }
        )

    if feed_states is not None:
        if real_rows:
            feed_states["treasury_curves"] = make_feed_state(
                "U.S. Treasury (`Nominal + TIPS`)",
                "ok",
                as_of=latest_iso,
                detail=f"nominal + TIPS ({len(series_60d[-60:])}d series)",
            )
        else:
            reason = real_errors[0][0] if real_errors else "tips_csv_empty"
            retryable = any(r for _, r in real_errors) if real_errors else True
            feed_states["treasury_curves"] = make_feed_state(
                "U.S. Treasury (`Nominal + TIPS`)",
                "degraded",
                as_of=latest_iso,
                reason=f"tips_missing ({reason})",
                retryable=retryable,
                detail="nominal ok; real yields & breakevens unavailable",
            )

    return {
        "date": latest.get("Date", latest_iso),
        "iso_date": latest_iso,
        "prev_1w_date": prev_1w.get("Date", "") if prev_1w else "",
        "prev_1m_date": prev_1m.get("Date", "") if prev_1m else "",
        "yields": yields,
        "spread_2s10s": spread_2s10s,
        "spread_3m10y": spread_3m10y,
        "spread_5s30s": spread_5s30s,
        "fwd_5y5y": fwd_5y5y,
        "curve_move_1w": curve_move_1w,
        "curve_move_1m": curve_move_1m,
        "series_60d": series_60d[-60:],
    }


def fetch_nyfed_plumbing(
    *,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Fetch official NY Fed EFFR, Target Range, SOFR, and ON RRP balance."""
    out: dict[str, Any] = {}
    missing: list[str] = []
    retryables: list[bool] = []
    try:
        effr_data = json.loads(http_get(NYFED_EFFR_URL).decode("utf-8"))
        rates = effr_data.get("refRates") or []
        if rates:
            lat = rates[0]
            out["effr_date"] = lat.get("effectiveDate", "")
            out["effr"] = _parse_float(lat.get("percentRate"))
            out["target_low"] = _parse_float(lat.get("targetRateFrom"))
            out["target_high"] = _parse_float(lat.get("targetRateTo"))
            out["effr_vol_bn"] = _parse_float(lat.get("volumeInBillions"))
        else:
            missing.append("EFFR (empty)")
    except Exception as exc:
        print(f"[warn] NY Fed EFFR unavailable: {exc}", file=sys.stderr)
        r, ret = _classify_fetch_error(exc)
        missing.append(f"EFFR ({r})")
        retryables.append(ret)

    try:
        sofr_data = json.loads(http_get(NYFED_SOFR_URL).decode("utf-8"))
        rates = sofr_data.get("refRates") or []
        if rates:
            lat = rates[0]
            out["sofr_date"] = lat.get("effectiveDate", "")
            out["sofr"] = _parse_float(lat.get("percentRate"))
            out["sofr_p99"] = _parse_float(lat.get("percentPercentile99"))
            out["sofr_vol_bn"] = _parse_float(lat.get("volumeInBillions"))
        else:
            missing.append("SOFR (empty)")
    except Exception as exc:
        print(f"[warn] NY Fed SOFR unavailable: {exc}", file=sys.stderr)
        r, ret = _classify_fetch_error(exc)
        missing.append(f"SOFR ({r})")
        retryables.append(ret)

    try:
        rrp_data = json.loads(http_get(NYFED_RRP_URL).decode("utf-8"))
        ops = (rrp_data.get("repo") or {}).get("operations") or []
        if ops:
            lat = ops[0]
            amt = _parse_float(lat.get("totalAmtAccepted"))
            out["rrp_date"] = lat.get("operationDate", "")
            out["rrp_bn"] = round(amt / 1e9, 2) if amt is not None else None
        else:
            missing.append("ON RRP (empty)")
    except Exception as exc:
        print(f"[warn] NY Fed ON RRP unavailable: {exc}", file=sys.stderr)
        r, ret = _classify_fetch_error(exc)
        missing.append(f"ON RRP ({r})")
        retryables.append(ret)

    if out.get("sofr") is not None and out.get("effr") is not None:
        out["sofr_effr_spread_bp"] = round((out["sofr"] - out["effr"]) * 100.0, 1)

    if feed_states is not None:
        as_of = out.get("effr_date") or out.get("sofr_date") or out.get("rrp_date") or ""
        if not missing:
            feed_states["nyfed_plumbing"] = make_feed_state(
                "NY Fed (`EFFR/SOFR/RRP`)",
                "ok",
                as_of=as_of,
                detail="3/3 sub-feeds ok",
            )
        elif any(out.get(k) is not None for k in ("effr", "sofr", "rrp_bn")):
            feed_states["nyfed_plumbing"] = make_feed_state(
                "NY Fed (`EFFR/SOFR/RRP`)",
                "degraded",
                as_of=as_of,
                reason="; ".join(missing),
                retryable=any(retryables),
                detail=f"{3 - len(missing)}/3 sub-feeds ok",
            )
        else:
            feed_states["nyfed_plumbing"] = make_feed_state(
                "NY Fed (`EFFR/SOFR/RRP`)",
                "unavailable",
                reason="; ".join(missing) or "all_subfeeds_failed",
                retryable=any(retryables) if retryables else True,
            )
    return out


def _fetch_finviz_batch(tickers: list[str]) -> dict[str, dict[str, str]]:
    """Fetch performance, SMA200, and volatility from Finviz (keep ETFs and stocks separated)."""
    return fetch_finviz_screener_views(
        tickers,
        ("141", "171"),
        fetch_html=lambda url: http_get(url, timeout=16).decode("utf-8", errors="replace"),
        keep_keys=("price", "change", "perf1w", "perf4w", "perfYtd", "sma200", "volatility1w", "volatility4w"),
        delay_sec=0.35,
    )


def fetch_rates_transmission_tape(
    *,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, dict[str, str]]:
    """Fetch rates-sensitive ETFs & watchlist stocks via 2 separated Finviz batch calls."""
    merged: dict[str, dict[str, str]] = {}
    errors: list[tuple[str, str, bool]] = []
    expected_total = len(RATES_ETFS) + len(RATES_STOCKS)
    for grp, tks in (
        ("etfs", [t for t, _, _ in RATES_ETFS]),
        ("stocks", [t for t, _, _ in RATES_STOCKS]),
    ):
        try:
            merged.update(_fetch_finviz_batch(tks))
        except Exception as exc:
            print(f"[warn] Finviz {grp} rates tape unavailable: {exc}", file=sys.stderr)
            r, ret = _classify_fetch_error(exc)
            errors.append((grp, r, ret))
            if is_http_auth_or_blocked(exc):
                break
    if feed_states is not None:
        if len(merged) == expected_total and not errors:
            feed_states["finviz_tape"] = make_feed_state(
                "Finviz (`Rates ETF + Stock Batch`)",
                "ok",
                as_of="live",
                detail=f"{len(merged)}/{expected_total} tickers",
            )
        elif merged:
            err_s = "; ".join(f"{g}: {r}" for g, r, _ in errors) if errors else f"{expected_total - len(merged)} missing"
            feed_states["finviz_tape"] = make_feed_state(
                "Finviz (`Rates ETF + Stock Batch`)",
                "degraded",
                as_of="live",
                reason=err_s,
                retryable=any(ret for _, _, ret in errors),
                detail=f"{len(merged)}/{expected_total} tickers",
            )
        else:
            err_s = "; ".join(f"{g}: {r}" for g, r, _ in errors) if errors else "empty_response"
            feed_states["finviz_tape"] = make_feed_state(
                "Finviz (`Rates ETF + Stock Batch`)",
                "unavailable",
                reason=err_s,
                retryable=any(ret for _, _, ret in errors) if errors else True,
            )
    return merged


def classify_rates_regime(
    us10y: float | None,
    real10y: float | None,
    be10y: float | None,
    fwd5y5y: float | None,
    peak_cum_bps: float | None,
    y2_mom_bp: float | None,
    *,
    move_spot: float | None = None,
    credit_stress: bool = False,
) -> tuple[str, str]:
    """Classify the institutional US rates regime and equity/mortgage stance."""
    if all(v is None for v in (us10y, real10y, be10y, fwd5y5y, peak_cum_bps, y2_mom_bp)):
        return (
            "DATA UNAVAILABLE",
            "Primary Treasury curve and Fed-path feeds were unavailable — hold duration/rate-sensitive adds until feeds recover.",
        )
    if (be10y is not None and be10y >= 2.60) or (fwd5y5y is not None and fwd5y5y >= 2.65):
        return (
            "INFLATION UNANCHORING",
            "Long-term inflation breakevens broke above 2.60% — Fed trapped hawkish; avoid adding duration (`RKT`, long-duration multiples) until inflation cools.",
        )
    if (us10y is not None and us10y >= 5.00) or (real10y is not None and real10y >= 2.50):
        return (
            "REAL-RATE SHOCK (5%+ UST)",
            "10Y nominal >= 5.0% and/or 10Y real yield >= 2.50% creates acute discount-rate compression on long-duration AI (`NBIS`, `BE`) and freezes `RKT` mortgage refis; wait for real yields to roll over before pressing duration.",
        )
    if (peak_cum_bps is not None and peak_cum_bps >= 20.0) or (y2_mom_bp is not None and y2_mom_bp >= 25.0):
        return (
            "HAWKISH REPRICING",
            "Front-end pricing active Fed hikes — headwind for housing/rate-sensitive equities (`RKT`) and multiple expansion.",
        )
    if peak_cum_bps is not None and peak_cum_bps <= -50.0:
        recession_cut = (
            credit_stress
            or (move_spot is not None and move_spot >= 115.0)
            or (y2_mom_bp is not None and y2_mom_bp <= -40.0 and be10y is not None and be10y < 2.00)
        )
        if recession_cut:
            return (
                "EASING / RECESSIONARY FLIGHT-TO-SAFETY",
                "Market pricing >= 50 bps of cuts alongside falling breakevens or bond/credit stress — mortgage rates may fall, but credit spreads and growth risk weigh on cyclical/high-beta equity (`RKT`, `NBIS`, `BE`).",
            )
        return (
            "EASING / CUT CYCLE",
            "Market pricing >= 50 bps of Fed cuts — major tailwind for `RKT` mortgage refi volumes if driven by disinflation rather than credit recession.",
        )
    if (
        (us10y is not None and us10y < 4.40)
        and (real10y is not None and real10y < 2.00)
        and not credit_stress
        and (move_spot is None or move_spot < 110.0)
    ):
        return (
            "GOLDILOCKS / CONSTRUCTIVE",
            "Contained real yields (< 2.0%) and anchored breakevens — supportive discount-rate backdrop for `NBIS`, `BE`, and `RKT`.",
        )
    return (
        "RESTRICTIVE / HIGHER-FOR-LONGER",
        "Policy remains restrictive without acute 5% real-rate breakout; watch 10Y real yield and FOMC path for directional break.",
    )


def read_prior_credit_stress(
    csv_path: Path,
    *,
    ref_date: dt.date | None = None,
    max_age_days: int = 7,
) -> bool:
    """Return True if the latest fresh row of ai-credit-history.csv flags credit stress."""
    if not csv_path.exists():
        return False
    try:
        with csv_path.open("r", encoding="utf-8", newline="") as f:
            rows = [r for r in csv.DictReader(f) if (r.get("date") or "").strip()]
    except (OSError, csv.Error, ValueError):
        return False
    if not rows:
        return False
    latest = max(rows, key=lambda r: (r.get("date") or "").strip()[:10])
    d_str = (latest.get("date") or "").strip()[:10]
    if ref_date is not None:
        age = iso_date_age_days(d_str, ref_date, clamp_non_negative=True)
        if age is None or age > max_age_days:
            return False
    regime = (latest.get("stress_regime") or "").strip().upper()
    stage = (latest.get("transmission_stage") or "").strip().upper()
    if regime in ("ACUTE STRESS", "HYPERSCALER CONTAGION"):
        return True
    if stage == "SYSTEMIC HYPERSCALER CONTAGION":
        return True
    orcl = _common_parse_float(latest.get("orcl_5y_bp") or "")
    crwv = _common_parse_float(latest.get("crwv_5y_bp") or "")
    hyp = _common_parse_float(latest.get("hyperscaler_bond_5y_bp") or "")
    ccc = _common_parse_float(latest.get("tauric_ccc_oas_bp") or "")
    return (
        (orcl is not None and orcl >= 400.0)
        or (crwv is not None and crwv >= 1300.0)
        or (hyp is not None and hyp >= 85.0)
        or (ccc is not None and ccc >= 1000.0)
    )


def fetch_fed_news(
    limit: int = 6,
    *,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Fetch filtered Federal Reserve / FOMC / Treasury rates headlines."""
    query = '("Federal Reserve" OR "FOMC" OR "Treasury yield" OR "Fed rate") when:7d'
    url = build_google_news_rss_url(query)
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    try:
        entries = parse_rss_feed(http_get(url), default_source="Google News")
        for entry in entries:
            title, link, source, pub_dt = entry.title, entry.link, entry.source, entry.published
            low = title.lower()
            if any(noise in low for noise in NOISE_HEADLINE_SUBSTRINGS):
                continue
            norm = re.sub(r"[^a-z0-9]+", " ", low).strip()[:55]
            if title and link and norm not in seen:
                seen.add(norm)
                items.append({"title": title, "link": link, "source": source, "published": pub_dt})
        items.sort(key=lambda x: x["published"] or dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc), reverse=True)
        result = items[:limit]
        if feed_states is not None:
            if result:
                feed_states["fed_news"] = make_feed_state(
                    "Google News RSS (`Fed/FOMC`)",
                    "ok",
                    as_of="7d rolling",
                    detail=f"{len(result)} filtered headlines",
                )
            else:
                feed_states["fed_news"] = make_feed_state(
                    "Google News RSS (`Fed/FOMC`)",
                    "degraded",
                    as_of="7d rolling",
                    reason="no_matching_headlines",
                    retryable=False,
                    detail="0 filtered headlines in 7d window",
                )
        return result
    except Exception as exc:
        print(f"[warn] Fed news RSS unavailable: {exc}", file=sys.stderr)
        if feed_states is not None:
            reason, retryable = _classify_fetch_error(exc)
            feed_states["fed_news"] = make_feed_state(
                "Google News RSS (`Fed/FOMC`)",
                "unavailable",
                reason=reason,
                retryable=retryable,
            )
        return []


def update_history_csv(
    history_path: Path,
    series_60d: list[dict[str, Any]],
    latest_overlay: dict[str, Any],
) -> list[dict[str, str]]:
    """Upsert 60D UST nominal/real/breakeven history and today's NY Fed/Kalshi snapshot."""
    rows_by_date = load_csv_by_date(history_path, columns=HISTORY_COLUMNS)

    for pt in series_60d:
        d = pt["date"]
        rec = rows_by_date.get(d, {col: "" for col in HISTORY_COLUMNS})
        rec["date"] = d
        for k in ("us2y", "us5y", "us10y", "us30y", "real_5y", "real_10y", "real_30y", "be_5y", "be_10y", "fwd_5y5y"):
            if pt.get(k) is not None:
                rec[k] = f"{pt[k]:.2f}"
        if pt.get("spread_2s10s_bp") is not None:
            rec["spread_2s10s_bp"] = f"{pt['spread_2s10s_bp']:.1f}"
        rows_by_date[d] = rec

    if latest_overlay.get("date"):
        d = str(latest_overlay["date"])
        rec = rows_by_date.get(d, {col: "" for col in HISTORY_COLUMNS})
        rec["date"] = d
        for k, v in latest_overlay.items():
            if k in HISTORY_COLUMNS and v not in (None, ""):
                rec[k] = str(v)
        rows_by_date[d] = rec

    ordered = [rows_by_date[d] for d in sorted(rows_by_date.keys())]
    return write_csv_rows(history_path, HISTORY_COLUMNS, ordered)


def render_rates_svg(series_60d: list[dict[str, Any]], out_path: Path) -> None:
    """Render a clean dual-panel dark-theme SVG: Top = 2Y vs 10Y Nominal, Bottom = 10Y Real vs 10Y Breakeven."""
    pts = [p for p in series_60d if p.get("us10y") is not None][-60:]
    if len(pts) < 2:
        return

    w, h = 840, 440
    pad_l, pad_r = 56, 28
    pw = w - pad_l - pad_r

    def _panel(
        y_top: int,
        ph: int,
        title: str,
        s1_key: str,
        s1_lbl: str,
        s1_col: str,
        s2_key: str,
        s2_lbl: str,
        s2_col: str,
        s2_dash: str = "",
    ) -> list[str]:
        vals = [p[k] for p in pts for k in (s1_key, s2_key) if p.get(k) is not None]
        if not vals:
            return []
        lo = math.floor((min(vals) - 0.15) * 4.0) / 4.0
        hi = math.ceil((max(vals) + 0.15) * 4.0) / 4.0
        if hi <= lo:
            hi = lo + 0.5

        def sx(i: int) -> float:
            return pad_l + (i / (len(pts) - 1)) * pw

        def sy(v: float) -> float:
            return y_top + ph - ((v - lo) / (hi - lo)) * ph

        p1 = " ".join(f"{sx(i):.1f},{sy(p[s1_key]):.1f}" for i, p in enumerate(pts) if p.get(s1_key) is not None)
        p2 = " ".join(f"{sx(i):.1f},{sy(p[s2_key]):.1f}" for i, p in enumerate(pts) if p.get(s2_key) is not None)
        l1 = next((p[s1_key] for p in reversed(pts) if p.get(s1_key) is not None), None)
        l2 = next((p[s2_key] for p in reversed(pts) if p.get(s2_key) is not None), None)

        els: list[str] = [
            f'<text x="{pad_l}" y="{y_top - 12}" fill="#f8fafc" font-family="system-ui, sans-serif" font-size="13" font-weight="700">{title}</text>',
            f'<circle cx="{w - 245}" cy="{y_top - 16}" r="4" fill="{s1_col}" />',
            f'<text x="{w - 235}" y="{y_top - 12}" fill="#cbd5e1" font-family="system-ui, sans-serif" font-size="11.5">{s1_lbl} ({l1:.2f}%)</text>' if l1 is not None else "",
            f'<circle cx="{w - 122}" cy="{y_top - 16}" r="4" fill="{s2_col}" />',
            f'<text x="{w - 112}" y="{y_top - 12}" fill="#cbd5e1" font-family="system-ui, sans-serif" font-size="11.5">{s2_lbl} ({l2:.2f}%)</text>' if l2 is not None else "",
        ]
        for step in range(4):
            val = lo + (hi - lo) * (step / 3.0)
            yy = sy(val)
            els.append(f'<line x1="{pad_l}" y1="{yy:.1f}" x2="{w - pad_r}" y2="{yy:.1f}" stroke="#1e293b" stroke-width="1" />')
            els.append(f'<text x="{pad_l - 8}" y="{yy + 4:.1f}" fill="#94a3b8" font-size="10.5" text-anchor="end">{val:.2f}%</text>')
        dash_attr = f' stroke-dasharray="{s2_dash}"' if s2_dash else ""
        if p2:
            els.append(f'<polyline fill="none" stroke="{s2_col}" stroke-width="2.1"{dash_attr} points="{p2}" />')
        if p1:
            els.append(f'<polyline fill="none" stroke="{s1_col}" stroke-width="2.5" points="{p1}" />')
        return els

    top_els = _panel(44, 150, f"US Treasury Nominal Curve (60D): 10Y vs. 2Y ({pts[-1]['date']})", "us10y", "10Y UST", "#38bdf8", "us2y", "2Y UST", "#a78bfa", "5,4")
    bot_els = _panel(248, 150, "10Y Yield Decomposition: Real Yield (TIPS) vs. Breakeven Inflation", "real_10y", "10Y Real", "#f97316", "be_10y", "10Y BE", "#34d399", "")

    x_ticks: list[str] = []
    for idx in sorted({0, len(pts) // 3, (2 * len(pts)) // 3, len(pts) - 1}):
        xx = pad_l + (idx / (len(pts) - 1)) * pw
        x_ticks.append(f'<text x="{xx:.1f}" y="{h - 14}" fill="#94a3b8" font-size="10.5" text-anchor="middle">{pts[idx]["date"][5:]}</text>')

    els = [f'<line x1="{pad_l}" y1="212" x2="{w - pad_r}" y2="212" stroke="#1e293b" stroke-width="1" />', "".join(top_els), "".join(bot_els), "".join(x_ticks)]
    svg = render_svg_document(w, h, els, background="#0f172a", radius=12)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(svg, encoding="utf-8")


def tauric_http_get(path: str, api_key: str, timeout: int = 18) -> bytes:
    """Fetch JSON bytes from api.tauric.ai using Bearer auth with a strict byte bound."""
    return _common_tauric_http_get(path, api_key, timeout=timeout, max_bytes=TAURIC_MAX_BYTES)


def parse_tauric_move_history(payload: Any) -> dict[str, Any]:
    """Parse Tauric /v1/series/us.volatility_index.move/history into MOVE rates-vol metrics."""
    parsed = parse_tauric_move_bars(payload)
    spot = parsed["spot"]
    if spot >= 120.0:
        read = "**ACUTE RATES VOL (`MOVE ≥ 120`)** — widens MBS spreads (`MBB`/`RKT`) & pressures risk-parity duration"
    elif spot >= 100.0:
        read = "**ELEVATED RATES VOL (`MOVE 100–120`)** — MBS spread & mortgage-rate headwind"
    elif spot >= 85.0:
        read = "Moderate rates volatility (`MOVE 85–100`) — manageable MBS spread backdrop"
    else:
        read = "Contained rates volatility (`MOVE < 85`) — constructive for MBS spreads once 10Y eases"
    return {
        "date": parsed["date"],
        "spot": spot,
        "chg_1w": parsed["chg_1w"],
        "chg_1m": parsed["chg_1m"],
        "pct_60d": parsed["pct_60d"],
        "bars": parsed["bars"],
        "read": read,
    }


def fetch_tauric_move(
    api_key: str,
    *,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Fetch ICE BofA MOVE Index + 60D history from Tauric API (optional via TAURIC_API_KEY)."""
    return fetch_tauric_move_series(
        api_key,
        parse_fn=parse_tauric_move_history,
        tauric_get=tauric_http_get,
        classify_error=parse_tauric_http_error,
        feed_states=feed_states,
    )


def _derive_default_feed_states(
    meetings: list[dict[str, Any]],
    polymarket: list[dict[str, Any]],
    treasury: dict[str, Any] | None,
    plumbing: dict[str, Any],
    tape: dict[str, dict[str, str]],
    news: list[dict[str, Any]],
    move_data: dict[str, Any] | None = None,
) -> dict[str, dict[str, Any]]:
    """Build baseline provenance records when build_markdown is called without explicit feed_states."""
    states: dict[str, dict[str, Any]] = {}
    states["kalshi_fomc"] = make_feed_state(
        "Kalshi (`KXFEDDECISION`)",
        "ok" if meetings else "unavailable",
        as_of="live" if meetings else "",
        reason="" if meetings else "not_provided",
        retryable=not bool(meetings),
        detail=f"{len(meetings)} open meetings" if meetings else "",
    )
    states["polymarket_fomc"] = make_feed_state(
        "Polymarket (`gamma-api`)",
        "ok" if polymarket else "unavailable",
        as_of="live" if polymarket else "",
        reason="" if polymarket else "not_provided",
        retryable=not bool(polymarket),
        detail=f"{len(polymarket)} open meetings (live-only)" if polymarket else "",
    )
    if treasury:
        has_real = treasury.get("yields", {}).get("10 Yr", {}).get("real_cur") is not None
        states["treasury_curves"] = make_feed_state(
            "U.S. Treasury (`Nominal + TIPS`)",
            "ok" if has_real else "degraded",
            as_of=treasury.get("iso_date", ""),
            reason="" if has_real else "tips_missing",
            retryable=not has_real,
            detail="nominal + TIPS" if has_real else "nominal ok; TIPS missing",
        )
    else:
        states["treasury_curves"] = make_feed_state(
            "U.S. Treasury (`Nominal + TIPS`)",
            "unavailable",
            reason="not_provided",
            retryable=True,
        )
    has_plumb = any(plumbing.get(k) is not None for k in ("effr", "sofr", "rrp_bn"))
    states["nyfed_plumbing"] = make_feed_state(
        "NY Fed (`EFFR/SOFR/RRP`)",
        "ok" if has_plumb else "unavailable",
        as_of=plumbing.get("effr_date") or plumbing.get("sofr_date") or "",
        reason="" if has_plumb else "not_provided",
        retryable=not has_plumb,
        detail="plumbing loaded" if has_plumb else "",
    )
    states["tauric_move"] = make_feed_state(
        "Tauric (`ICE BofA MOVE`)",
        "ok" if move_data else "unavailable",
        as_of=move_data["date"] if move_data else "",
        reason="" if move_data else ("not_configured (TAURIC_API_KEY unset)" if not TAURIC_API_KEY else "unavailable"),
        retryable=bool(TAURIC_API_KEY) and not bool(move_data),
        detail=f"MOVE {move_data['spot']:.2f}" if move_data else "",
    )
    states["finviz_tape"] = make_feed_state(
        "Finviz (`Rates ETF + Stock Batch`)",
        "ok" if tape else "unavailable",
        as_of="live" if tape else "",
        reason="" if tape else "not_provided",
        retryable=not bool(tape),
        detail=f"{len(tape)} tickers" if tape else "",
    )
    states["fed_news"] = make_feed_state(
        "Google News RSS (`Fed/FOMC`)",
        "ok" if news else "degraded",
        as_of="7d rolling",
        reason="" if news else "no_matching_headlines",
        retryable=False,
        detail=f"{len(news)} filtered headlines" if news else "0 headlines",
    )
    return states


@dataclass(frozen=True)
class FedWatchReportContext:
    """Bundled snapshot inputs for rendering the FedWatch executive briefing table."""

    now_hkt: dt.datetime
    regime: str
    stance: str
    effr: float | None
    t_low: float | None
    t_high: float | None
    sofr: float | None
    sofr_p99: float | None
    sofr_spr: float | None
    rrp_bn: float | None
    implied_terminal: float | None
    peak_cum_bps: float | None
    peak_label: str
    y2: float | None
    y10: float | None
    real10: float | None
    be10: float | None
    fwd5y5y: float | None
    treasury: dict[str, Any] | None
    move_data: dict[str, Any] | None
    chart_url: str
    venue_cmp: dict[str, dict[str, Any]] | None = None


def _render_executive_snapshot(ctx: FedWatchReportContext) -> list[str]:
    now_hkt, regime, stance = ctx.now_hkt, ctx.regime, ctx.stance
    effr, t_low, t_high = ctx.effr, ctx.t_low, ctx.t_high
    sofr, sofr_p99, sofr_spr, rrp_bn = ctx.sofr, ctx.sofr_p99, ctx.sofr_spr, ctx.rrp_bn
    implied_terminal, peak_cum_bps, peak_label = ctx.implied_terminal, ctx.peak_cum_bps, ctx.peak_label
    y2, y10, real10, be10, fwd5y5y = ctx.y2, ctx.y10, ctx.real10, ctx.be10, ctx.fwd5y5y
    treasury, move_data, chart_url, venue_cmp = ctx.treasury, ctx.move_data, ctx.chart_url, ctx.venue_cmp
    lines: list[str] = [
        f"## FedWatch & US Rates Daily Briefing — {now_hkt.strftime('%Y-%m-%d %H:%M HKT')}",
        "",
        f"**Rates Regime: `{regime}`**",
        f"> **Desk Stance:** {stance}",
    ]
    if venue_cmp:
        div_labels = [c["label"] for c in venue_cmp.values() if c.get("divergent")]
        if div_labels:
            labels_str = ", ".join(div_labels[:4])
            if len(div_labels) > 4:
                labels_str += f" (+{len(div_labels) - 4} more)"
            lines.append(
                f"> **Venue Divergence Alert:** Kalshi vs. Polymarket diverge on {labels_str} — verify against SOFR/OIS curve before sizing rate bets."
            )
    lines.extend([
        "",
        "### Executive Rates & Liquidity Snapshot",
        "| Pillar | Live Signal | Institutional Read |",
        "| :--- | :--- | :--- |",
    ])
    if effr is not None:
        tgt_s = f"Target **{t_low:.2f}%–{t_high:.2f}%**" if (t_low is not None and t_high is not None) else ""
        term_s = (
            f" · Kalshi Peak **{implied_terminal:.2f}%** ({peak_cum_bps:+.0f} bps by {peak_label})"
            if (implied_terminal is not None and peak_cum_bps is not None)
            else ""
        )
        bond_vs_kalshi = ""
        if y2 is not None and implied_terminal is not None:
            diff_bp = (y2 - implied_terminal) * 100.0
            bond_vs_kalshi = (
                f"2Y UST ({y2:.2f}%) prices **{diff_bp:+.0f} bps** vs. Kalshi peak ({'bond market more hawkish / term premium' if diff_bp > 10 else ('bonds more dovish' if diff_bp < -10 else 'aligned')})"
            )
        lines.append(
            f"| **Policy & Terminal Path** | EFFR **{effr:.2f}%** ({tgt_s}){term_s} | {bond_vs_kalshi or 'NY Fed official effective rate'} |"
        )
    if y10 is not None and real10 is not None and be10 is not None:
        f55_s = f" · 5Y5Y Fwd **{fwd5y5y:.2f}%**" if fwd5y5y is not None else ""
        driver = (
            "**Real-yield / term-premium driven** (inflation anchored)"
            if (real10 >= 2.30 and be10 <= 2.40)
            else ("**Inflation-expectations driven**" if be10 >= 2.50 else "Balanced real/inflation mix")
        )
        lines.append(
            f"| **10Y Decomposition** | Nominal **{y10:.2f}%** = Real **{real10:.2f}%** + BE **{be10:.2f}%**{f55_s} | {driver} |"
        )
    if treasury:
        s210 = treasury.get("spread_2s10s")
        s3m10 = treasury.get("spread_3m10y")
        s530 = treasury.get("spread_5s30s")
        parts = []
        if s210 is not None:
            parts.append(f"2s10s **{s210:+.0f} bps**")
        if s3m10 is not None:
            parts.append(f"3M10Y **{s3m10:+.0f} bps**")
        if s530 is not None:
            parts.append(f"5s30s **{s530:+.0f} bps**")
        lines.append(
            f"| **Curve Shape & Regime** | {' · '.join(parts)} | 1M: **{treasury['curve_move_1m']}** (1W: {treasury['curve_move_1w']}) |"
        )
    if sofr is not None or rrp_bn is not None:
        p_parts = []
        p_reads = []
        if sofr is not None:
            spr_s = f" ({sofr_spr:+.0f} bps vs EFFR)" if sofr_spr is not None else ""
            p99_s = f", p99 {sofr_p99:.2f}%" if sofr_p99 is not None else ""
            p_parts.append(f"SOFR **{sofr:.2f}%**{spr_s}{p99_s}")
            if sofr_spr is not None and sofr_spr >= 10:
                p_reads.append("**Elevated repo funding stress**")
            elif sofr_spr is not None and sofr_spr >= 4:
                p_reads.append("Mild quarter/year-end repo pressure")
            else:
                p_reads.append("Orderly repo funding")
        if rrp_bn is not None:
            p_parts.append(f"ON RRP **${rrp_bn:.2f}B**")
            if rrp_bn < 50.0:
                p_reads.append("**RRP buffer drained (<$50B)** — issuance drains bank reserves directly")
            else:
                p_reads.append("Active RRP liquidity cushion")
        lines.append(
            f"| **NY Fed Funding Plumbing** | {' · '.join(p_parts)} | {' · '.join(p_reads)} |"
        )
    if move_data:
        m_deltas = []
        if move_data.get("chg_1w") is not None:
            m_deltas.append(f"{move_data['chg_1w']:+.1f} 1W")
        if move_data.get("chg_1m") is not None:
            m_deltas.append(f"{move_data['chg_1m']:+.1f} 1M")
        if move_data.get("pct_60d") is not None:
            m_deltas.append(f"P{move_data['pct_60d']:.0f} 60D")
        m_suffix = f" ({', '.join(m_deltas)})" if m_deltas else ""
        lines.append(
            f"| **Rates Volatility (`ICE BofA MOVE`)** | MOVE **{move_data['spot']:.2f}**{m_suffix} _(as of {move_data['date']})_ | {move_data['read']} |"
        )
    lines.append("")
    if chart_url:
        lines.append(f"![US Treasury Nominal, Real Yield & Breakeven Trend]({chart_url})")
        lines.append("")
    return lines


def _render_fomc_section(
    meetings: list[dict[str, Any]],
    polymarket: list[dict[str, Any]],
    venue_cmp: dict[str, dict[str, Any]],
    effr: float | None,
) -> list[str]:
    # Preserve first 7 columns for dashboard regex compatibility.
    lines: list[str] = [
        "### 1. FOMC Meeting Rate Probabilities _(Kalshi CFTC-Regulated Exchange + Polymarket Cross-Check)_"
    ]
    if meetings:
        cum_bps = 0.0
        has_poly_col = bool(venue_cmp)
        if has_poly_col:
            lines.append(
                "| Meeting | Cut >25bp | Cut 25bp | Hold | Hike 25bp | Hike >25bp | Base Case | Cum. Move (Implied) | Book Liquidity | Polymarket Cross-Check |"
            )
            lines.append("| :--- | ---: | ---: | ---: | ---: | ---: | :--- | ---: | :--- | :--- |")
        else:
            lines.append("| Meeting | Cut >25bp | Cut 25bp | Hold | Hike 25bp | Hike >25bp | Base Case | Cum. Move (Implied) | Book Liquidity |")
            lines.append("| :--- | ---: | ---: | ---: | ---: | ---: | :--- | ---: | :--- |")
        for m in meetings:
            p = m["probs"]
            cum_bps += m["expected_bps"]
            imp_s = f" ({effr + cum_bps / 100.0:.2f}%)" if effr is not None else ""
            row = (
                f"| **{m['label']}** | {p['C26']:.1f}% | {p['C25']:.1f}% | {p['H0']:.1f}% | "
                f"{p['H25']:.1f}% | {p['H26']:.1f}% | **{m['base_case']}** | {cum_bps:+.0f} bps{imp_s} | {m.get('liquidity_tag', '—')} |"
            )
            if has_poly_col:
                cmp = venue_cmp.get(m["label"])
                row += f" {cmp['cell'] if cmp else '—'} |"
            lines.append(row)
        if venue_cmp:
            div_items = [c for c in venue_cmp.values() if c["divergent"]]
            if div_items:
                div_desc = "; ".join(
                    f"**{c['label']}**: Kalshi {c['kalshi_base']} vs. Polymarket {c['poly_base']} ({c['base_prob_delta_pp']:+.1f}pp, {c['exp_bps_delta']:+.1f} bps exp, {c['volume_tag']})"
                    for c in div_items
                )
                lines.append(f"> ⚠️ **Cross-Venue Divergence (Kalshi vs. Polymarket):** {div_desc}")
            else:
                first_cmp = next(iter(venue_cmp.values()))
                lines.append(
                    f"> **Cross-Venue Check (Kalshi vs. Polymarket):** Aligned across {len(venue_cmp)} overlapping meeting(s) — next meeting **{first_cmp['label']}** delta {first_cmp['base_prob_delta_pp']:+.1f}pp ({first_cmp['exp_bps_delta']:+.1f} bps exp, Polymarket {first_cmp['volume_tag']})."
                )
    elif polymarket:
        lines.append("_Kalshi FOMC probabilities temporarily unavailable — showing Polymarket live cross-check fallback:_")
        lines.append("| Meeting | Cut >25bp | Cut 25bp | Hold | Hike 25bp | Hike >25bp | Base Case | Exp. Move | Polymarket Volume |")
        lines.append("| :--- | ---: | ---: | ---: | ---: | ---: | :--- | ---: | :--- |")
        for pm in polymarket:
            p = pm["probs"]
            lines.append(
                f"| **{pm['label']}** | {p['C26']:.1f}% | {p['C25']:.1f}% | {p['H0']:.1f}% | "
                f"{p['H25']:.1f}% | {p['H26']:.1f}% | **{pm['base_case']}** | {pm['expected_bps']:+.0f} bps | {pm.get('volume_tag', '—')} |"
            )
    else:
        lines.append("_FOMC rate probabilities temporarily unavailable._")
    lines.append("")
    return lines


def _render_treasury_curve_section(
    treasury: dict[str, Any] | None,
    fwd5y5y: float | None,
) -> list[str]:
    # Preserve 10 Yr row first 3 cols for server.js regex.
    lines: list[str] = []
    if treasury:
        lines.append(f"### 2. US Treasury Nominal, Real (TIPS) & Breakeven Curve _(as of {treasury['date']})_")
        lines.append("| Tenor | Yield | 1-Week Change | 1-Month Change | Real Yield (TIPS) | Breakeven Inflation |")
        lines.append("| :--- | ---: | ---: | ---: | ---: | ---: |")
        for tenor in ["1 Mo", "3 Mo", "1 Yr", "2 Yr", "5 Yr", "10 Yr", "30 Yr"]:
            val = treasury["yields"].get(tenor, {})
            cur = val.get("cur")
            if cur is None:
                continue
            wow_s = f"{val['wow_bps']:+.0f} bps" if val.get("wow_bps") is not None else "—"
            mom_s = f"{val['mom_bps']:+.0f} bps" if val.get("mom_bps") is not None else "—"
            real_s = (
                f"**{val['real_cur']:.2f}%** ({val['real_mom_bps']:+.0f} bp 1M)"
                if (val.get("real_cur") is not None and val.get("real_mom_bps") is not None)
                else (f"**{val['real_cur']:.2f}%**" if val.get("real_cur") is not None else "—")
            )
            be_s = (
                f"**{val['be_cur']:.2f}%** ({val['be_mom_bps']:+.0f} bp 1M)"
                if (val.get("be_cur") is not None and val.get("be_mom_bps") is not None)
                else (f"**{val['be_cur']:.2f}%**" if val.get("be_cur") is not None else "—")
            )
            lines.append(f"| **{tenor}** | **{cur:.2f}%** | {wow_s} | {mom_s} | {real_s} | {be_s} |")
        if treasury.get("spread_2s10s") is not None:
            lines.append(
                f"| **2s10s / 3M10Y / 5s30s** | **{treasury['spread_2s10s']:+.0f} bps** | 3M10Y: {treasury['spread_3m10y']:+.0f} bps | 5s30s: {treasury['spread_5s30s']:+.0f} bps | 5Y5Y Fwd BE: **{fwd5y5y:.2f}%** | {treasury['curve_move_1m']} |"
                if (treasury.get("spread_3m10y") is not None and treasury.get("spread_5s30s") is not None and fwd5y5y is not None)
                else f"| **2s10s Spread** | **{treasury['spread_2s10s']:+.0f} bps** | _(10Y − 2Y)_ | — | — | — |"
            )
    else:
        lines.append("### 2. US Treasury Yield Curve")
        lines.append("_US Treasury yields temporarily unavailable._")
    lines.append("")
    return lines


def _render_transmission_and_news_sections(
    tape: dict[str, dict[str, str]],
    news: list[dict[str, Any]],
    y10: float | None,
    real10: float | None,
) -> list[str]:
    lines: list[str] = []
    if tape:
        lines.append("### 3. Portfolio Rates-Transmission Tape (`RKT`, Mortgage Spreads, Bond Vol & AI Duration)")
        lines.append("| Ticker | Instrument | Price | 1W | 1M | YTD | vs 200-DMA | Est. 1M RV | Desk Signal |")
        lines.append("| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | :--- |")
        for tk, name, role in RATES_ETFS + RATES_STOCKS:
            m = tape.get(tk)
            if not m:
                continue
            v4 = _parse_float(m.get("volatility4w"))
            rv_1m = round(v4 * 0.60 * math.sqrt(252), 1) if v4 is not None else None
            rv_s = f"{rv_1m:.1f}%" if rv_1m is not None else "—"
            sma200 = _parse_float(m.get("sma200"))
            sig = role
            if tk == "TLT" and rv_1m is not None:
                sig = (
                    f"Bond vol **ELEVATED ({rv_1m:.1f}% RV)** — widens MBS spreads"
                    if rv_1m >= 14.0
                    else f"Bond vol contained ({rv_1m:.1f}% RV) · duration trend {m.get('sma200', '—')} vs 200D"
                )
            elif tk == "MBB" and y10 is not None:
                est_mtg_lo, est_mtg_hi = y10 + 1.75, y10 + 2.15
                sig = (
                    f"Est. 30Y Mortgage ~**{est_mtg_lo:.2f}%–{est_mtg_hi:.2f}%** — **refi freeze zone** (`10Y > 4.75%`)"
                    if y10 >= 4.75
                    else f"Est. 30Y Mortgage ~**{est_mtg_lo:.2f}%–{est_mtg_hi:.2f}%** — refi window opening"
                )
            elif tk == "RKT" and y10 is not None:
                sig = (
                    f"Refi engine gated while 10Y = {y10:.2f}% (needs 10Y < 4.25% for refi surge)"
                    if y10 >= 4.50
                    else "Constructive rate backdrop for refi origination volume"
                )
            elif tk in ("NBIS", "BE") and real10 is not None and real10 >= 2.40:
                sig = f"High-duration multiple headwind (`10Y Real {real10:.2f}%`)"
            elif tk == "ITB" and sma200 is not None:
                sig = "Housing under rate pressure (<200D)" if sma200 < 0 else "Homebuilders resilient (>200D)"
            lines.append(
                f"| **`{tk}`** | {name} | ${m.get('price', '—')} | {m.get('perf1w', '—')} | **{m.get('perf4w', '—')}** | {m.get('perfYtd', '—')} | {m.get('sma200', '—')} | {rv_s} | {sig} |"
            )
        lines.append("")

    lines.append("### 4. Top Fed & Rates Headlines (Last 7 Days)")
    if news:
        for item in news:
            ts = item["published"].astimezone(HKT).strftime("%b %d %H:%M HKT") if item["published"] else ""
            lines.append(f"- [{item['title']}]({item['link']}) — _{item['source']}_ ({ts})")
    else:
        lines.append("_No recent headlines found._")
    return lines


def build_markdown(
    meetings: list[dict[str, Any]],
    treasury: dict[str, Any] | None,
    news: list[dict[str, Any]],
    now_utc: dt.datetime,
    *,
    plumbing: dict[str, Any] | None = None,
    tape: dict[str, dict[str, str]] | None = None,
    chart_url: str = "",
    polymarket: list[dict[str, Any]] | None = None,
    move_data: dict[str, Any] | None = None,
    feed_states: dict[str, dict[str, Any]] | None = None,
    credit_stress: bool = False,
) -> tuple[str, dict[str, Any]]:
    now_hkt = now_utc.astimezone(HKT)
    plumbing = plumbing or {}
    tape = tape or {}
    polymarket = polymarket or []
    resolved_states = (
        feed_states
        if feed_states is not None
        else _derive_default_feed_states(meetings, polymarket, treasury, plumbing, tape, news, move_data=move_data)
    )
    venue_cmp = compare_venue_odds(meetings, polymarket)

    effr = plumbing.get("effr")
    sofr = plumbing.get("sofr")
    rrp_bn = plumbing.get("rrp_bn")

    cum_path: list[float] = []
    running = 0.0
    for m in meetings:
        running += m["expected_bps"]
        cum_path.append(running)
    peak_cum_bps = max(cum_path, key=abs) if cum_path else None
    peak_idx = cum_path.index(peak_cum_bps) if peak_cum_bps is not None else None
    peak_label = meetings[peak_idx]["label"] if peak_idx is not None else ""
    implied_terminal = round(effr + (peak_cum_bps / 100.0), 2) if (effr is not None and peak_cum_bps is not None) else None

    y10 = treasury["yields"]["10 Yr"]["cur"] if treasury else None
    y2 = treasury["yields"]["2 Yr"]["cur"] if treasury else None
    real10 = treasury["yields"]["10 Yr"]["real_cur"] if treasury else None
    be10 = treasury["yields"]["10 Yr"]["be_cur"] if treasury else None
    fwd5y5y = treasury.get("fwd_5y5y") if treasury else None
    y2_mom = treasury["yields"]["2 Yr"]["mom_bps"] if treasury else None

    regime, stance = classify_rates_regime(
        y10, real10, be10, fwd5y5y, peak_cum_bps, y2_mom,
        move_spot=(move_data or {}).get("spot"),
        credit_stress=credit_stress,
    )

    lines: list[str] = []
    lines.extend(
        _render_executive_snapshot(
            FedWatchReportContext(
                now_hkt=now_hkt, regime=regime, stance=stance, effr=effr,
                t_low=plumbing.get("target_low"), t_high=plumbing.get("target_high"),
                sofr=sofr, sofr_p99=plumbing.get("sofr_p99"), sofr_spr=plumbing.get("sofr_effr_spread_bp"),
                rrp_bn=rrp_bn, implied_terminal=implied_terminal, peak_cum_bps=peak_cum_bps,
                peak_label=peak_label, y2=y2, y10=y10, real10=real10, be10=be10,
                fwd5y5y=fwd5y5y, treasury=treasury, move_data=move_data, chart_url=chart_url,
                venue_cmp=venue_cmp,
            )
        )
    )
    lines.extend(_render_fomc_section(meetings, polymarket, venue_cmp, effr))
    lines.extend(_render_treasury_curve_section(treasury, fwd5y5y))
    lines.extend(_render_transmission_and_news_sections(tape, news, y10, real10))

    lines.append("")
    lines.extend(
        render_feed_provenance_markdown(
            resolved_states,
            preferred_order=FEED_PROVENANCE_ORDER,
            heading="### 5. Feed Provenance & Health",
        )
        .rstrip("\n")
        .splitlines()
    )

    lines.append("")
    lines.append("### 6. Coverage Boundary — What Free Public Data Cannot Observe")
    lines.append("- **Institutional SOFR Futures / OIS Curve & Swap Spreads (Proxied):** Kalshi (`KXFEDDECISION`) and Polymarket (`gamma-api`, live snapshot only with no historical odds archive) are retail/crypto event-contract venues whose far-dated meetings can exhibit wide spreads or venue basis; institutional desks price exact cuts/hikes via CME Fed Funds / SOFR futures (`ZQ`, `SR3`) and OIS swaps.")
    lines.append("- **Live MBS Primary-Secondary Spread & Mortgage Lock Volume (Invisible):** `MBB`/`RKT` market proxies do not show live UMBS 30Y current-coupon OAS, dealer MSR convexity hedging flows, or weekly MBA refi-application/lock volumes on release.")
    lines.append("- **Intraday Treasury Auction Tails, Dealer Inventory & Repo Fails (Invisible):** EOD U.S. Treasury par yields and NY Fed `EFFR`/`SOFR`/`ON RRP` miss intraday 2Y/10Y/30Y auction tails, primary-dealer net Treasury inventory (FR 2004), and specials repo / settlement-fail stress.")
    lines.append("- **OTC Swaption Skew & Rates Vol Surface (Partially Proxied):** Optional Tauric API provides daily ICE BofA `MOVE` index history when `TAURIC_API_KEY` is configured (falling back to `TLT` RV when unset), but OTC 1m10y/3m10y swaption implied vol and payer/receiver skew remain invisible in public feeds.")
    lines.append("")
    lines.append("---")
    lines.append("_Automated daily monitor via GitHub Actions (`scripts/monitors/monitor_fedwatch.py`). Sources: Kalshi (`KXFEDDECISION`), Polymarket (`gamma-api`), U.S. Treasury Nominal & Real (TIPS) curves, NY Fed Markets API (EFFR/SOFR/ON RRP), optional Tauric API (`MOVE`), Finviz, Google News RSS._")

    overlay = {
        "date": treasury["iso_date"] if treasury else us_market_date(now_utc).isoformat(),
        "effr": f"{effr:.2f}" if effr is not None else "",
        "sofr": f"{sofr:.2f}" if sofr is not None else "",
        "rrp_bn": f"{rrp_bn:.2f}" if rrp_bn is not None else "",
        "implied_terminal": f"{implied_terminal:.2f}" if implied_terminal is not None else "",
        "regime": regime,
    }
    return "\n".join(lines) + "\n", overlay


def send_webhook(webhook_url: str, markdown: str) -> None:
    _common_send_webhook(webhook_url, markdown, user_agent=USER_AGENT, timeout=15, max_chars=1900)


@dataclass(frozen=True)
class FedWatchConfig:
    """Runtime configuration for one FedWatch & US Rates monitor execution."""

    output_path: str | None = None
    history_path: str = ""
    chart_path: str = ""
    chart_url: str = ""
    ai_credit_csv_path: str = "data/ai-credit-history.csv"
    tauric_api_key: str = ""
    webhook_url: str = ""


def config_from_env(
    *,
    output_path: str | None = None,
    history_path: str = "",
    chart_path: str = "",
    chart_url: str = "",
    ai_credit_csv_path: str = "data/ai-credit-history.csv",
    tauric_api_key: str | None = None,
    webhook_url: str | None = None,
) -> FedWatchConfig:
    """Build FedWatchConfig from CLI flags and runtime environment variables."""
    t_key = (
        tauric_api_key.strip()
        if tauric_api_key is not None
        else os.getenv("TAURIC_API_KEY", TAURIC_API_KEY).strip()
    )
    hook = (
        webhook_url.strip()
        if webhook_url is not None
        else os.getenv("ALERT_WEBHOOK_URL", "").strip()
    )
    return FedWatchConfig(
        output_path=output_path,
        history_path=history_path,
        chart_path=chart_path,
        chart_url=chart_url,
        ai_credit_csv_path=ai_credit_csv_path,
        tauric_api_key=t_key,
        webhook_url=hook,
    )


def _collect_fedwatch_feeds(
    cfg: FedWatchConfig,
    now_utc: dt.datetime,
    feed_states: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Fetch all independent FedWatch, Treasury, NY Fed, Tauric, Finviz, and news feeds concurrently."""
    fetched, merged_states = collect_feeds_parallel(
        {
            "meetings": lambda fs: fetch_fomc_probabilities(max_meetings=8, feed_states=fs),
            "polymarket": lambda fs: fetch_polymarket_fomc_odds(max_meetings=8, feed_states=fs),
            "treasury": lambda fs: fetch_treasury_curves(now_utc, feed_states=fs),
            "plumbing": lambda fs: fetch_nyfed_plumbing(feed_states=fs),
            "move_data": lambda fs: fetch_tauric_move(cfg.tauric_api_key, feed_states=fs),
            "tape": lambda fs: fetch_rates_transmission_tape(feed_states=fs),
            "news": lambda fs: fetch_fed_news(limit=6, feed_states=fs),
        },
        max_workers=7,
    )
    feed_states.update(merged_states)
    return fetched


def main() -> int:
    parser = argparse.ArgumentParser(description="Daily Institutional FedWatch, US Rates & Liquidity Monitor")
    parser.add_argument("--output", "-o", help="Write markdown report to file")
    parser.add_argument("--history", default="", help="Optional CSV history path (e.g. data/fedwatch-history.csv)")
    parser.add_argument("--chart", default="", help="Optional SVG trend chart path (e.g. data/fedwatch-trend.svg)")
    parser.add_argument("--chart-url", default="", help="Public SVG URL to embed in Markdown")
    parser.add_argument("--ai-credit-csv", default="data/ai-credit-history.csv", help="Optional prior AI credit history CSV path")
    args = parser.parse_args()

    cfg = config_from_env(
        output_path=args.output,
        history_path=args.history,
        chart_path=args.chart,
        chart_url=args.chart_url,
        ai_credit_csv_path=args.ai_credit_csv,
    )
    now_utc = dt.datetime.now(dt.timezone.utc)
    credit_stress = (
        read_prior_credit_stress(Path(cfg.ai_credit_csv_path), ref_date=us_market_date(now_utc))
        if cfg.ai_credit_csv_path
        else False
    )
    feed_states: dict[str, dict[str, Any]] = {}
    fetched = _collect_fedwatch_feeds(cfg, now_utc, feed_states)
    meetings = fetched["meetings"]
    polymarket = fetched["polymarket"]
    treasury = fetched["treasury"]
    plumbing = fetched["plumbing"]
    move_data = fetched["move_data"]
    tape = fetched["tape"]
    news = fetched["news"]

    if cfg.chart_path and treasury and treasury.get("series_60d"):
        render_rates_svg(treasury["series_60d"], Path(cfg.chart_path))

    md, overlay = build_markdown(
        meetings,
        treasury,
        news,
        now_utc,
        plumbing=plumbing,
        tape=tape,
        chart_url=cfg.chart_url,
        polymarket=polymarket,
        move_data=move_data,
        feed_states=feed_states,
        credit_stress=credit_stress,
    )

    if cfg.history_path and treasury:
        update_history_csv(Path(cfg.history_path), treasury.get("series_60d", []), overlay)

    emit_report_output(md, cfg.output_path)
    dispatch_webhook_safe(cfg.webhook_url, md, sender=send_webhook)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
