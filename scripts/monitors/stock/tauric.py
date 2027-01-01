"""Tauric API options positioning & security enrichment parsers and fetchers.

Extracted from ``scripts/monitors/monitor_stock.py`` for Single Responsibility (SRP) and
Dependency Inversion (DIP): ``tauric_http_get`` and error classification are injected via
``StockTauricFetchDeps`` so this module has zero circular imports back into the monitor script
and test patches on ``monitor_stock.tauric_http_get`` continue to intercept calls cleanly.
"""

from __future__ import annotations

import datetime as dt
import sys
import urllib.error
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx

from scripts.common.core_analysis.parsing import clean_text as _common_clean_text
from scripts.common.core_analysis.parsing import parse_float as _common_parse_float
from scripts.common.core_analysis.time_utils import iso_date_age_days
from scripts.common.tauric.client import parse_tauric_http_error as _common_parse_tauric_http_error
from scripts.common.tauric.feeds import (
    extract_options_breakdown_totals,
    fetch_tauric_options_bundle,
    fetch_tauric_security_enrichment,
)
from scripts.common.transport.feed_state import make_feed_state


def _parse_float(val: Any) -> float | None:
    return _common_parse_float(val, strip_tokens=(",", "$", "%"))


def _is_iso_date_stale(date_str: str, ref_date: dt.date | None, max_days: int) -> tuple[bool, int | None]:
    if not date_str or ref_date is None:
        return False, None
    age = iso_date_age_days(date_str, ref_date, clamp_non_negative=True)
    if age is None:
        return False, None
    return age > max_days, age


@dataclass(frozen=True)
class StockTauricFetchDeps:
    """Injected transport and error-classification helpers keeping Tauric adapters acyclic."""

    tauric_http_get: Callable[..., bytes]
    classify_fetch_error: Callable[[Exception], tuple[str, bool]]


def _clean_text(val: Any) -> str:
    if not isinstance(val, str):
        return ""
    return _common_clean_text(val)


def _extract_tauric_text_list(items: Any, limit: int = 6) -> list[str]:
    out: list[str] = []
    if not isinstance(items, list):
        return out
    for item in items:
        txt = _clean_text(item.get("text") if isinstance(item, dict) else item)
        if txt:
            out.append(txt)
        if len(out) >= limit:
            break
    return out


def _parse_tauric_http_error(exc: Exception) -> tuple[str, bool]:
    """Parse Tauric JSON error envelope ({error: {code, retry}}) into (reason, retryable)."""
    return _common_parse_tauric_http_error(exc, style="standard")



def parse_tauric_options_chain_greeks(
    chain_payload: Any,
    *,
    spot_fallback: float | None = None,
) -> dict[str, Any]:
    """Parse single-expiry Tauric /v1/securities/{symbol}/options chain with Greeks into ATM IV,
    25-delta Put-Call IV skew, unsigned OI-GEX ($M per 1% move), ATM straddle move & bid-ask liquidity.

    Normative spec: docs/specs/stock/execution-vol-options.md §5.3.
    """
    if not isinstance(chain_payload, dict):
        return {}
    rows = [r for r in (chain_payload.get("data") or []) if isinstance(r, dict) and isinstance(r.get("contract"), dict)]
    if not rows:
        return {}
    underlying = chain_payload.get("underlying") if isinstance(chain_payload.get("underlying"), dict) else {}
    spot = _parse_float(underlying.get("close")) or spot_fallback
    if not spot or spot <= 0:
        return {}

    calls = [
        r for r in rows
        if str(r["contract"].get("right") or "").lower() == "call"
        and _parse_float(r.get("implied_volatility")) is not None
        and _parse_float(r.get("implied_volatility")) > 0
        and _parse_float(r["contract"].get("strike")) is not None
    ]
    puts = [
        r for r in rows
        if str(r["contract"].get("right") or "").lower() == "put"
        and _parse_float(r.get("implied_volatility")) is not None
        and _parse_float(r.get("implied_volatility")) > 0
        and _parse_float(r["contract"].get("strike")) is not None
    ]

    atm_iv_pct: float | None = None
    straddle_pct: float | None = None
    atm_ba_pct: float | None = None
    skew_25d_pts: float | None = None

    if calls and puts:
        atm_c = min(calls, key=lambda r: abs(float(r["contract"]["strike"]) - spot))
        atm_p = min(puts, key=lambda r: abs(float(r["contract"]["strike"]) - spot))
        iv_c = float(atm_c["implied_volatility"]) * 100.0
        iv_p = float(atm_p["implied_volatility"]) * 100.0
        atm_iv_pct = round(0.5 * (iv_c + iv_p), 1)

        def _mid_and_ba(r: dict[str, Any]) -> tuple[float | None, float | None]:
            bk = r.get("book") if isinstance(r.get("book"), dict) else {}
            bid = _parse_float(bk.get("bid"))
            ask = _parse_float(bk.get("ask"))
            if bid is not None and bid > 0 and ask is not None and ask > 0 and ask >= bid:
                mid = 0.5 * (bid + ask)
                ba = ((ask - bid) / mid) * 100.0 if mid > 0 else None
                return mid, ba
            lp = _parse_float(r.get("last_price"))
            return (lp if lp and lp > 0 else None), None

        c_mid, c_ba = _mid_and_ba(atm_c)
        p_mid, p_ba = _mid_and_ba(atm_p)
        if c_mid is not None and p_mid is not None:
            straddle_pct = round(((c_mid + p_mid) / spot) * 100.0, 1)
        ba_vals = [x for x in (c_ba, p_ba) if x is not None]
        if ba_vals:
            atm_ba_pct = round(sum(ba_vals) / len(ba_vals), 1)

        # 25-delta Put minus 25-delta Call IV skew (in vol points); guard delta proximity within ±0.15
        c_delta = [r for r in calls if _parse_float(r.get("delta")) is not None]
        p_delta = [r for r in puts if _parse_float(r.get("delta")) is not None]
        if c_delta and p_delta:
            c25 = min(c_delta, key=lambda r: abs(float(r["delta"]) - 0.25))
            p25 = min(p_delta, key=lambda r: abs(float(r["delta"]) + 0.25))
            if abs(float(c25["delta"]) - 0.25) <= 0.15 and abs(float(p25["delta"]) + 0.25) <= 0.15:
                skew_25d_pts = round(
                    (float(p25["implied_volatility"]) - float(c25["implied_volatility"])) * 100.0, 1
                )

    # Unsigned OI-GEX ($M per 1% spot move): sum(gamma * OI * multiplier * spot^2 * 0.01) / 1e6
    gex_usd = 0.0
    for r in rows:
        g = _parse_float(r.get("gamma"))
        oi = _parse_float(r.get("open_interest"))
        mult = _parse_float(r["contract"].get("multiplier")) or 100.0
        if g is not None and g > 0 and oi is not None and oi > 0:
            gex_usd += g * oi * mult * (spot * spot) * 0.01
    oi_gex_m = round(gex_usd / 1e6, 2) if gex_usd > 0 else None

    return {
        "contracts": len(rows),
        "atm_iv_pct": atm_iv_pct,
        "skew_25d_pts": skew_25d_pts,
        "oi_gex_m": oi_gex_m,
        "straddle_pct": straddle_pct,
        "atm_ba_pct": atm_ba_pct,
    }


def parse_tauric_options_positioning(
    symbol: str,
    total_payload: Any,
    expiry_payload: Any,
    strike_payload: Any,
    *,
    front_chain_payload: Any = None,
    next_chain_payload: Any = None,
) -> dict[str, Any]:
    """Parse Tauric options breakdown + optional near-expiry chain Greeks into Call/Put OI Walls,
    Max Pain, 25D Put-Call IV Skew, Unsigned OI-GEX, Front/Next IV Term Ratio & ATM Bid-Ask spread.

    Normative spec: docs/specs/stock/execution-vol-options.md §5.2–5.3.
    """
    if not isinstance(expiry_payload, dict) or not isinstance(strike_payload, dict):
        raise ValueError(f"Tauric options payload malformed for {symbol}")
    underlying = expiry_payload.get("underlying") if isinstance(expiry_payload.get("underlying"), dict) else {}
    spot = _parse_float(underlying.get("close"))
    if spot is None or spot <= 0:
        raise ValueError(f"Tauric options payload missing positive spot close for {symbol}")
    session_date = _clean_text(expiry_payload.get("session_date") or strike_payload.get("session_date"))

    exp_rows = [r for r in (expiry_payload.get("data") or []) if isinstance(r, dict) and r.get("expiry")]
    exp_rows.sort(key=lambda r: str(r.get("expiry") or ""))

    tot_vol, tot_call_oi, tot_put_oi = extract_options_breakdown_totals(total_payload, exp_rows)

    nearest = exp_rows[0] if exp_rows else {}
    near_exp = _clean_text(nearest.get("expiry"))
    next_exp = _clean_text(exp_rows[1].get("expiry")) if len(exp_rows) >= 2 else ""
    near_v = nearest.get("volume") if isinstance(nearest.get("volume"), dict) else {}
    near_vol = int(_parse_float(near_v.get("call")) or 0) + int(_parse_float(near_v.get("put")) or 0)
    near_share_pct = round((near_vol / tot_vol) * 100.0, 1) if tot_vol > 0 else None
    max_pain = _parse_float(nearest.get("max_pain"))
    max_pain_dist_pct = round(((max_pain / spot) - 1.0) * 100.0, 2) if max_pain is not None else None

    strike_rows = [
        r for r in (strike_payload.get("data") or [])
        if isinstance(r, dict) and _parse_float(r.get("strike")) is not None
    ]

    def _oi_side(r: dict[str, Any], side: str) -> int:
        o = r.get("open_interest") if isinstance(r.get("open_interest"), dict) else {}
        return int(_parse_float(o.get(side)) or 0)

    call_cands = [r for r in strike_rows if spot * 0.98 <= float(r["strike"]) <= spot * 1.20]
    if not call_cands:
        call_cands = [r for r in strike_rows if float(r["strike"]) >= spot * 0.98]
    cw_row = max(call_cands, key=lambda r: _oi_side(r, "call"), default=None)

    put_cands = [r for r in strike_rows if spot * 0.80 <= float(r["strike"]) <= spot * 1.02]
    if not put_cands:
        put_cands = [r for r in strike_rows if float(r["strike"]) <= spot * 1.02]
    pw_row = max(put_cands, key=lambda r: _oi_side(r, "put"), default=None)

    call_wall = float(cw_row["strike"]) if cw_row and _oi_side(cw_row, "call") > 0 else None
    call_wall_oi = _oi_side(cw_row, "call") if call_wall is not None and cw_row else None
    put_wall = float(pw_row["strike"]) if pw_row and _oi_side(pw_row, "put") > 0 else None
    put_wall_oi = _oi_side(pw_row, "put") if put_wall is not None and pw_row else None

    # Optional near-expiry contract Greeks (25D skew, unsigned OI-GEX, term kink, straddle, ATM spread)
    g_front = parse_tauric_options_chain_greeks(front_chain_payload, spot_fallback=spot) if front_chain_payload else {}
    g_next = parse_tauric_options_chain_greeks(next_chain_payload, spot_fallback=spot) if next_chain_payload else {}
    front_iv = g_front.get("atm_iv_pct")
    next_iv = g_next.get("atm_iv_pct")
    iv_term_ratio = round(front_iv / next_iv, 2) if (front_iv and next_iv and next_iv > 0) else None
    # Prefer 2nd-expiry 25D skew if available (less expiry-pin distortion), else front
    skew_25d = g_next.get("skew_25d_pts") if g_next.get("skew_25d_pts") is not None else g_front.get("skew_25d_pts")
    gex_parts = [x for x in (g_front.get("oi_gex_m"), g_next.get("oi_gex_m")) if x is not None]
    oi_gex_m = round(sum(gex_parts), 2) if gex_parts else None
    next_atm_ba_pct = g_next.get("atm_ba_pct")
    exec_atm_ba_pct = next_atm_ba_pct if next_atm_ba_pct is not None else g_front.get("atm_ba_pct")

    # Wall / Max-Pain pin proximity within 3% of spot
    pin_notes: list[str] = []
    for lbl, lv in (("Call Wall", call_wall), ("Put Wall", put_wall), ("Max Pain", max_pain)):
        if lv is not None and spot > 0 and abs((lv / spot) - 1.0) <= 0.03:
            pin_notes.append(f"near {lbl} ${lv:g} ({((lv / spot) - 1.0) * 100.0:+.1f}%)")

    pc_oi_ratio = round(tot_put_oi / tot_call_oi, 2) if tot_call_oi > 0 else None
    return {
        "symbol": symbol.upper(),
        "session_date": session_date,
        "spot": spot,
        "total_vol": tot_vol,
        "total_oi": tot_call_oi + tot_put_oi,
        "pc_oi_ratio": pc_oi_ratio,
        "nearest_expiry": near_exp,
        "next_expiry": next_exp,
        "nearest_vol_share_pct": near_share_pct,
        "max_pain": max_pain,
        "max_pain_dist_pct": max_pain_dist_pct,
        "call_wall": call_wall,
        "call_wall_oi": call_wall_oi,
        "put_wall": put_wall,
        "put_wall_oi": put_wall_oi,
        "front_atm_iv_pct": front_iv,
        "next_atm_iv_pct": next_iv,
        "iv_term_ratio": iv_term_ratio,
        "skew_25d_pts": skew_25d,
        "oi_gex_m": oi_gex_m,
        "front_straddle_pct": g_front.get("straddle_pct"),
        "front_atm_ba_pct": g_front.get("atm_ba_pct"),
        "next_atm_ba_pct": next_atm_ba_pct,
        "exec_atm_ba_pct": exec_atm_ba_pct,
        "pin_notes": pin_notes,
    }


def fetch_tauric_options(
    ticker: str,
    api_key: str,
    *,
    deps: StockTauricFetchDeps,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Fetch unsigned options OI walls, Max Pain, 25D Skew & near-expiry unsigned OI-GEX from Tauric API (optional)."""
    if not api_key:
        if feed_states is not None:
            feed_states["tauric_options"] = make_feed_state(
                "Tauric (`Options Breakdown & Walls`)",
                "unavailable",
                reason="not_configured (TAURIC_API_KEY unset)",
                retryable=False,
            )
        return None
    try:
        tot_p, exp_p, stk_p, chains = fetch_tauric_options_bundle(
            ticker,
            api_key,
            chain_mode="two_expiry",
            chain_limit=100,
            tauric_get=deps.tauric_http_get,
        )
        front_ch = chains[0] if len(chains) >= 1 else None
        next_ch = chains[1] if len(chains) >= 2 else None

        res = parse_tauric_options_positioning(
            ticker,
            tot_p,
            exp_p,
            stk_p,
            front_chain_payload=front_ch,
            next_chain_payload=next_ch,
        )
        if feed_states is not None:
            bits = []
            if res.get("call_wall") is not None:
                bits.append(f"CW ${res['call_wall']:g}")
            if res.get("put_wall") is not None:
                bits.append(f"PW ${res['put_wall']:g}")
            if res.get("max_pain") is not None:
                bits.append(f"MP ${res['max_pain']:g}")
            if res.get("skew_25d_pts") is not None:
                bits.append(f"25Δ Skew {res['skew_25d_pts']:+.1f}pts")
            if res.get("oi_gex_m") is not None:
                bits.append(f"OI-GEX ${res['oi_gex_m']:.1f}M/1%")
            feed_states["tauric_options"] = make_feed_state(
                "Tauric (`Options Breakdown & Walls`)",
                "ok",
                as_of=res.get("session_date") or "live",
                detail=" · ".join(bits) if bits else f"expiry {res.get('nearest_expiry', '')}",
            )
        return res
    except (httpx.HTTPStatusError, urllib.error.HTTPError) as exc:
        reason, retryable = _parse_tauric_http_error(exc)
        print(f"[warn] Tauric options breakdown unavailable for {ticker}: {reason}", file=sys.stderr)
        if feed_states is not None:
            feed_states["tauric_options"] = make_feed_state(
                "Tauric (`Options Breakdown & Walls`)",
                "unavailable",
                reason=reason,
                retryable=retryable,
            )
        return None
    except Exception as exc:
        reason, retryable = deps.classify_fetch_error(exc)
        print(f"[warn] Tauric options breakdown unavailable for {ticker}: {exc}", file=sys.stderr)
        if feed_states is not None:
            feed_states["tauric_options"] = make_feed_state(
                "Tauric (`Options Breakdown & Walls`)",
                "unavailable",
                reason=reason,
                retryable=retryable,
            )
        return None


def parse_tauric_digest(payload: Any) -> dict[str, Any]:
    """Validate and normalize a Tauric /v1/securities/{symbol}/digest response."""
    if not isinstance(payload, dict) or not isinstance(payload.get("content"), dict):
        raise ValueError("Tauric digest payload missing content object")
    content = payload["content"]
    headline = _clean_text(content.get("headline"))
    bullets: list[dict[str, str]] = []
    raw_bullets = content.get("bullets")
    if isinstance(raw_bullets, list):
        for b in raw_bullets:
            if not isinstance(b, dict):
                continue
            txt = _clean_text(b.get("text"))
            if not txt:
                continue
            bullets.append(
                {
                    "text": txt,
                    "polarity": _clean_text(b.get("polarity")).lower() or "neutral",
                    "event_type": _clean_text(b.get("event_type")).lower() or "other",
                }
            )
    watch_items = _extract_tauric_text_list(content.get("watch_items"), limit=5)
    if not headline and not bullets:
        raise ValueError("Tauric digest payload empty")
    return {
        "digest_date": _clean_text(payload.get("digest_date")),
        "generated_at": _clean_text(payload.get("generated_at")),
        "headline": headline,
        "bullets": bullets,
        "watch_items": watch_items,
    }


def parse_tauric_thesis(payload: Any) -> dict[str, Any]:
    """Validate and normalize a Tauric /v1/securities/{symbol}/thesis response."""
    if not isinstance(payload, dict) or not isinstance(payload.get("content"), dict):
        raise ValueError("Tauric thesis payload missing content object")
    content = payload["content"]
    narrative = _clean_text(content.get("narrative"))
    drivers = _extract_tauric_text_list(content.get("drivers"), limit=6)
    risks = _extract_tauric_text_list(content.get("risks"), limit=6)
    catalysts = _extract_tauric_text_list(content.get("catalysts"), limit=4)
    open_questions = _extract_tauric_text_list(content.get("open_questions"), limit=4)
    if not narrative and not drivers and not risks:
        raise ValueError("Tauric thesis payload empty")
    return {
        "revision": _clean_text(payload.get("revision")),
        "generated_at": _clean_text(payload.get("generated_at")),
        "narrative": narrative,
        "drivers": drivers,
        "risks": risks,
        "catalysts": catalysts,
        "open_questions": open_questions,
    }


def _fetch_tauric_enrichment_payload(ticker: str, api_key: str, key: str, *, deps: StockTauricFetchDeps) -> Any:
    """Fetch a single Tauric security enrichment payload via the shared registry (ADR-03 mock-compatible)."""
    payload, exc = fetch_tauric_security_enrichment(
        ticker,
        api_key,
        include=(key,),
        tauric_get=deps.tauric_http_get,
    )[key]
    if exc is not None:
        raise exc
    return payload


def fetch_tauric_digest(
    ticker: str,
    api_key: str,
    *,
    deps: StockTauricFetchDeps,
    ref_date: dt.date | None = None,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Fetch daily AI security digest from Tauric API (optional via TAURIC_API_KEY)."""
    if not api_key:
        if feed_states is not None:
            feed_states["tauric_digest"] = make_feed_state(
                "Tauric (`Security Digest`)",
                "unavailable",
                reason="not_configured (TAURIC_API_KEY unset)",
                retryable=False,
            )
        return None
    try:
        payload = _fetch_tauric_enrichment_payload(ticker, api_key, "digest", deps=deps)
        digest = parse_tauric_digest(payload)
        as_of = digest.get("digest_date") or digest.get("generated_at", "")[:10] or "live"
        is_stale, age = _is_iso_date_stale(as_of, ref_date, 14)
        digest["stale"] = is_stale
        if feed_states is not None:
            feed_states["tauric_digest"] = make_feed_state(
                "Tauric (`Security Digest`)",
                "degraded" if is_stale else "ok",
                as_of=as_of,
                reason=f"stale_digest ({age}d >14d)" if is_stale else "",
                retryable=False,
                detail=f"{len(digest['bullets'])} bullets · {len(digest['watch_items'])} watch items",
            )
        return digest
    except (httpx.HTTPStatusError, urllib.error.HTTPError) as exc:
        reason, retryable = _parse_tauric_http_error(exc)
        print(f"[warn] Tauric digest unavailable for {ticker}: {reason}", file=sys.stderr)
        if feed_states is not None:
            feed_states["tauric_digest"] = make_feed_state(
                "Tauric (`Security Digest`)",
                "unavailable",
                reason=reason,
                retryable=retryable,
            )
        return None
    except Exception as exc:
        reason, retryable = deps.classify_fetch_error(exc)
        print(f"[warn] Tauric digest unavailable for {ticker}: {exc}", file=sys.stderr)
        if feed_states is not None:
            feed_states["tauric_digest"] = make_feed_state(
                "Tauric (`Security Digest`)",
                "unavailable",
                reason=reason,
                retryable=retryable,
            )
        return None


def fetch_tauric_thesis(
    ticker: str,
    api_key: str,
    *,
    deps: StockTauricFetchDeps,
    ref_date: dt.date | None = None,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Fetch live institutional security thesis from Tauric API (optional via TAURIC_API_KEY)."""
    if not api_key:
        if feed_states is not None:
            feed_states["tauric_thesis"] = make_feed_state(
                "Tauric (`Live Thesis`)",
                "unavailable",
                reason="not_configured (TAURIC_API_KEY unset)",
                retryable=False,
            )
        return None
    try:
        payload = _fetch_tauric_enrichment_payload(ticker, api_key, "thesis", deps=deps)
        thesis = parse_tauric_thesis(payload)
        as_of = thesis.get("generated_at", "")[:10] or "live"
        is_stale, age = _is_iso_date_stale(as_of, ref_date, 30)
        thesis["stale"] = is_stale
        if feed_states is not None:
            feed_states["tauric_thesis"] = make_feed_state(
                "Tauric (`Live Thesis`)",
                "degraded" if is_stale else "ok",
                as_of=as_of,
                reason=f"stale_thesis ({age}d >30d)" if is_stale else "",
                retryable=False,
                detail=f"{len(thesis['drivers'])} drivers · {len(thesis['risks'])} risks · {len(thesis['catalysts'])} catalysts",
            )
        return thesis
    except (httpx.HTTPStatusError, urllib.error.HTTPError) as exc:
        reason, retryable = _parse_tauric_http_error(exc)
        print(f"[warn] Tauric thesis unavailable for {ticker}: {reason}", file=sys.stderr)
        if feed_states is not None:
            feed_states["tauric_thesis"] = make_feed_state(
                "Tauric (`Live Thesis`)",
                "unavailable",
                reason=reason,
                retryable=retryable,
            )
        return None
    except Exception as exc:
        reason, retryable = deps.classify_fetch_error(exc)
        print(f"[warn] Tauric thesis unavailable for {ticker}: {exc}", file=sys.stderr)
        if feed_states is not None:
            feed_states["tauric_thesis"] = make_feed_state(
                "Tauric (`Live Thesis`)",
                "unavailable",
                reason=reason,
                retryable=retryable,
            )
        return None


def _opt_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val)
    return _parse_float(str(val))


def _opt_int(val: Any) -> int | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        return int(val)
    except (TypeError, ValueError):
        return None


def parse_tauric_analyst(payload: Any) -> dict[str, Any]:
    """Validate and normalize a Tauric /v1/securities/{symbol}/analyst response."""
    if not isinstance(payload, dict):
        raise ValueError("Tauric analyst payload not a dict")
    rec = _clean_text(payload.get("recommendation")).lower()
    t_mean = _opt_float(payload.get("target_mean_price"))
    t_med = _opt_float(payload.get("target_median_price"))
    t_low = _opt_float(payload.get("target_low_price"))
    t_high = _opt_float(payload.get("target_high_price"))
    num = _opt_int(payload.get("number_of_analysts")) or _opt_int(payload.get("ratings_total"))
    sb = _opt_int(payload.get("strong_buy")) or 0
    b = _opt_int(payload.get("buy")) or 0
    h = _opt_int(payload.get("hold")) or 0
    s = _opt_int(payload.get("sell")) or 0
    ss = _opt_int(payload.get("strong_sell")) or 0
    t_eps = _opt_float(payload.get("trailing_eps"))
    f_eps = _opt_float(payload.get("forward_eps"))
    if t_mean is None and (sb + b + h + s + ss) == 0 and not rec:
        raise ValueError("Tauric analyst payload empty")
    return {
        "recommendation": rec,
        "target_mean": t_mean,
        "target_median": t_med,
        "target_low": t_low,
        "target_high": t_high,
        "num_analysts": num,
        "strong_buy": sb,
        "buy": b,
        "hold": h,
        "sell": s,
        "strong_sell": ss,
        "trailing_eps": t_eps,
        "forward_eps": f_eps,
    }


def fetch_tauric_analyst(
    ticker: str,
    api_key: str,
    *,
    deps: StockTauricFetchDeps,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Fetch street analyst consensus & price-target dispersion from Tauric API (optional)."""
    if not api_key:
        if feed_states is not None:
            feed_states["tauric_analyst"] = make_feed_state(
                "Tauric (`Analyst Consensus`)",
                "unavailable",
                reason="not_configured (TAURIC_API_KEY unset)",
                retryable=False,
            )
        return None
    try:
        payload = _fetch_tauric_enrichment_payload(ticker, api_key, "analyst", deps=deps)
        data = parse_tauric_analyst(payload)
        if feed_states is not None:
            n_s = f"{data['num_analysts']} analysts" if data.get("num_analysts") else "consensus"
            t_s = f" · mean ${data['target_mean']:.2f}" if data.get("target_mean") is not None else ""
            feed_states["tauric_analyst"] = make_feed_state(
                "Tauric (`Analyst Consensus`)",
                "ok",
                as_of="live",
                detail=f"{n_s}{t_s}",
            )
        return data
    except (httpx.HTTPStatusError, urllib.error.HTTPError) as exc:
        reason, retryable = _parse_tauric_http_error(exc)
        print(f"[warn] Tauric analyst consensus unavailable for {ticker}: {reason}", file=sys.stderr)
        if feed_states is not None:
            feed_states["tauric_analyst"] = make_feed_state(
                "Tauric (`Analyst Consensus`)",
                "unavailable",
                reason=reason,
                retryable=retryable,
            )
        return None
    except Exception as exc:
        reason, retryable = deps.classify_fetch_error(exc)
        print(f"[warn] Tauric analyst consensus unavailable for {ticker}: {exc}", file=sys.stderr)
        if feed_states is not None:
            feed_states["tauric_analyst"] = make_feed_state(
                "Tauric (`Analyst Consensus`)",
                "unavailable",
                reason=reason,
                retryable=retryable,
            )
        return None


def parse_tauric_calendar(payload: Any) -> dict[str, Any]:
    """Validate and normalize a Tauric /v1/securities/{symbol}/calendar response."""
    if not isinstance(payload, dict):
        raise ValueError("Tauric calendar payload not a dict")
    earnings = payload.get("earnings")
    if not isinstance(earnings, dict):
        raise ValueError("Tauric calendar payload missing earnings object")
    e_date = _clean_text(earnings.get("earnings_date"))
    eps_est = _opt_float(earnings.get("eps_estimate"))
    rev_est = _opt_float(earnings.get("revenue_estimate"))
    currency = _clean_text(earnings.get("currency")) or "USD"
    if not e_date and eps_est is None and rev_est is None:
        raise ValueError("Tauric calendar earnings block empty")
    return {
        "earnings_date": e_date,
        "eps_estimate": eps_est,
        "revenue_estimate": rev_est,
        "currency": currency,
    }


def fetch_tauric_calendar(
    ticker: str,
    api_key: str,
    *,
    deps: StockTauricFetchDeps,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Fetch next earnings date & consensus EPS/revenue bar from Tauric API (optional)."""
    if not api_key:
        if feed_states is not None:
            feed_states["tauric_calendar"] = make_feed_state(
                "Tauric (`Earnings Calendar`)",
                "unavailable",
                reason="not_configured (TAURIC_API_KEY unset)",
                retryable=False,
            )
        return None
    try:
        payload = _fetch_tauric_enrichment_payload(ticker, api_key, "calendar", deps=deps)
        cal = parse_tauric_calendar(payload)
        if feed_states is not None:
            feed_states["tauric_calendar"] = make_feed_state(
                "Tauric (`Earnings Calendar`)",
                "ok",
                as_of="live",
                detail=f"next earnings {cal['earnings_date']}" if cal.get("earnings_date") else "estimates loaded",
            )
        return cal
    except (httpx.HTTPStatusError, urllib.error.HTTPError) as exc:
        reason, retryable = _parse_tauric_http_error(exc)
        print(f"[warn] Tauric earnings calendar unavailable for {ticker}: {reason}", file=sys.stderr)
        if feed_states is not None:
            feed_states["tauric_calendar"] = make_feed_state(
                "Tauric (`Earnings Calendar`)",
                "unavailable",
                reason=reason,
                retryable=retryable,
            )
        return None
    except Exception as exc:
        reason, retryable = deps.classify_fetch_error(exc)
        print(f"[warn] Tauric earnings calendar unavailable for {ticker}: {exc}", file=sys.stderr)
        if feed_states is not None:
            feed_states["tauric_calendar"] = make_feed_state(
                "Tauric (`Earnings Calendar`)",
                "unavailable",
                reason=reason,
                retryable=retryable,
            )
        return None


def parse_tauric_research(payload: Any) -> dict[str, Any]:
    """Validate and normalize a Tauric /v1/securities/{symbol}/research stance metadata response."""
    if not isinstance(payload, dict):
        raise ValueError("Tauric research payload not a dict")
    stance = _clean_text(payload.get("stance")).lower()
    prepared_for = _clean_text(payload.get("prepared_for"))
    generated_at = _clean_text(payload.get("generated_at"))
    if not stance:
        raise ValueError("Tauric research payload missing stance")
    return {
        "stance": stance,
        "prepared_for": prepared_for,
        "generated_at": generated_at,
    }


def fetch_tauric_research(
    ticker: str,
    api_key: str,
    *,
    deps: StockTauricFetchDeps,
    ref_date: dt.date | None = None,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Fetch Tauric shared research stance badge (optional via TAURIC_API_KEY)."""
    if not api_key:
        if feed_states is not None:
            feed_states["tauric_research"] = make_feed_state(
                "Tauric (`Research Stance`)",
                "unavailable",
                reason="not_configured (TAURIC_API_KEY unset)",
                retryable=False,
            )
        return None
    try:
        payload = _fetch_tauric_enrichment_payload(ticker, api_key, "research", deps=deps)
        res = parse_tauric_research(payload)
        as_of = res.get("prepared_for") or res.get("generated_at", "")[:10] or "live"
        is_stale, age = _is_iso_date_stale(as_of, ref_date, 30)
        res["stale"] = is_stale
        if feed_states is not None:
            feed_states["tauric_research"] = make_feed_state(
                "Tauric (`Research Stance`)",
                "degraded" if is_stale else "ok",
                as_of=as_of,
                reason=f"stale_research ({age}d >30d)" if is_stale else "",
                retryable=False,
                detail=f"stance: {res['stance'].upper()}",
            )
        return res
    except (httpx.HTTPStatusError, urllib.error.HTTPError) as exc:
        reason, retryable = _parse_tauric_http_error(exc)
        print(f"[warn] Tauric research stance unavailable for {ticker}: {reason}", file=sys.stderr)
        if feed_states is not None:
            feed_states["tauric_research"] = make_feed_state(
                "Tauric (`Research Stance`)",
                "unavailable",
                reason=reason,
                retryable=retryable,
            )
        return None
    except Exception as exc:
        reason, retryable = deps.classify_fetch_error(exc)
        print(f"[warn] Tauric research stance unavailable for {ticker}: {exc}", file=sys.stderr)
        if feed_states is not None:
            feed_states["tauric_research"] = make_feed_state(
                "Tauric (`Research Stance`)",
                "unavailable",
                reason=reason,
                retryable=retryable,
            )
        return None
