"""FOMC rate-decision probability fetchers & cross-venue basis (Kalshi KXFEDDECISION + Polymarket).

Extracted from ``scripts/monitors/monitor_fedwatch.py`` for Single Responsibility (SRP) and
Dependency Inversion (DIP): ``http_get`` and error classification are injected via
``FedWatchFomcDeps`` so this module has zero circular imports back into the monitor and
test patches on ``monitor_fedwatch.http_get`` continue to intercept calls cleanly.
"""

from __future__ import annotations

import json
import re
import sys
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from scripts.common.feed_state import make_feed_state
from scripts.common.parsing import parse_float as _common_parse_float


def _parse_float(val: Any) -> float | None:
    return _common_parse_float(val, strip_tokens=(",", "$", "%"))


@dataclass(frozen=True)
class FedWatchFomcDeps:
    """Injected HTTP transport and error classification keeping FOMC adapters acyclic."""

    http_get: Callable[..., bytes]
    classify_fetch_error: Callable[[Exception], tuple[str, bool]]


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
    deps: FedWatchFomcDeps,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Fetch upcoming FOMC meeting rate decision probabilities & book liquidity from Kalshi."""
    url = "https://api.elections.kalshi.com/trade-api/v2/markets?series_ticker=KXFEDDECISION&status=open&limit=200"
    meetings: list[dict[str, Any]] = []
    try:
        data = json.loads(deps.http_get(url).decode("utf-8"))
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
            reason, retryable = deps.classify_fetch_error(exc)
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
    deps: FedWatchFomcDeps,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Fetch live open FOMC decision odds from Polymarket's public Gamma API (no key)."""
    url = f"{POLYMARKET_SEARCH_URL}?{urllib.parse.urlencode({'q': 'Fed decision', 'limit_per_type': '25'})}"
    try:
        raw = deps.http_get(url, timeout=16, max_bytes=POLYMARKET_MAX_BYTES)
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
            reason, retryable = deps.classify_fetch_error(exc)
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


