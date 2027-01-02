"""Layer 1 shared Tauric dataset fetchers and canonical normalization helpers.

Preserves ADR-03 thin monitor-level bindings: every transport function accepts
an injectable ``tauric_get`` callable defaulting to ``tauric_http_get`` so
monitor unit tests can continue patching ``mock.patch.object(mod, "tauric_http_get", ...)``.
"""

from __future__ import annotations

import datetime as dt
import json
import math
import sys
import urllib.parse
from collections.abc import Callable, Collection, Mapping, Sequence
from typing import Any

from scripts.common.adapters.ohlcv import coerce_ohlcv_bars, ohlcv_snapshot_to_quote_fields
from scripts.common.core_analysis.credit_oas import CreditLadder
from scripts.common.core_analysis.move import MoveObservation, summarize_move
from scripts.common.core_analysis.ohlcv import compute_ohlcv_snapshot
from scripts.common.core_analysis.parsing import clean_text, parse_float
from scripts.common.core_analysis.timeseries import calendar_delta, history_has_recent_values
from scripts.common.tauric.client import parse_tauric_http_error, tauric_http_get
from scripts.common.transport.concurrency import run_parallel
from scripts.common.transport.feed_state import make_feed_state

TAURIC_DEFAULT_OHLCV_LIMIT = 260

TAURIC_OAS_HISTORY_COLS: tuple[tuple[str, str], ...] = (
    ("AA", "tauric_aa_oas_bp"),
    ("BBB", "tauric_bbb_oas_bp"),
    ("B", "tauric_b_oas_bp"),
    ("CCC", "tauric_ccc_oas_bp"),
)

TAURIC_SECURITY_ENRICHMENT_ENDPOINTS: dict[str, str] = {
    "digest": "/v1/securities/{symbol}/digest",
    "thesis": "/v1/securities/{symbol}/thesis",
    "analyst": "/v1/securities/{symbol}/analyst",
    "calendar": "/v1/securities/{symbol}/calendar",
    "research": "/v1/securities/{symbol}/research",
}


def _sum_breakdown_row(row: Mapping[str, Any]) -> tuple[int, int, int]:
    raw_v = row.get("volume")
    raw_o = row.get("open_interest")
    vobj: Mapping[str, Any] = raw_v if isinstance(raw_v, Mapping) else {}
    oobj: Mapping[str, Any] = raw_o if isinstance(raw_o, Mapping) else {}
    vol = int(parse_float(vobj.get("call")) or 0) + int(parse_float(vobj.get("put")) or 0)
    call_oi = int(parse_float(oobj.get("call")) or 0)
    put_oi = int(parse_float(oobj.get("put")) or 0)
    return vol, call_oi, put_oi


def extract_options_breakdown_totals(
    total_payload: Any,
    exp_rows: Sequence[Mapping[str, Any]],
) -> tuple[int, int, int]:
    """Return (total_vol, total_call_oi, total_put_oi) across all expiries.

    Prefers an explicit ungrouped ``total_payload`` when supplied (used as the
    pagination fallback when ``by=expiry`` returns ``next_cursor``); otherwise
    sums the unpaginated ``by=expiry`` rows exactly.
    """
    if isinstance(total_payload, dict) and isinstance(total_payload.get("data"), list) and total_payload["data"]:
        trow = total_payload["data"][0]
        if isinstance(trow, Mapping):
            return _sum_breakdown_row(trow)

    tot_vol = 0
    tot_call_oi = 0
    tot_put_oi = 0
    for erow in exp_rows:
        v, c_oi, p_oi = _sum_breakdown_row(erow)
        tot_vol += v
        tot_call_oi += c_oi
        tot_put_oi += p_oi
    return tot_vol, tot_call_oi, tot_put_oi


def parse_tauric_oas_observations(payload: Any) -> dict[str, float]:
    """Parse Tauric ``/v1/series/{slug}/observations`` into ``date -> OAS (bp)``."""
    if not isinstance(payload, dict):
        return {}
    rows = payload.get("data")
    if not isinstance(rows, list):
        return {}
    out: dict[str, float] = {}
    for item in rows:
        if not isinstance(item, dict):
            continue
        period = item.get("period")
        end_s = clean_text(period.get("end")) if isinstance(period, dict) else ""
        val = item.get("value")
        if end_s and isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val):
            out[end_s[:10]] = round(float(val) * 100.0, 1)
    return out


def series_calendar_delta(
    series_bp: Mapping[str, float],
    ref_iso: str,
    min_days: int,
    max_days: int,
    target_days: int,
) -> float | None:
    """Compute value change relative to the observation closest to ``target_days`` within ``[min_days, max_days]``."""
    return calendar_delta(series_bp, ref_iso, min_days, max_days, target_days, decimals=1)


def tauric_move_observations(payload: Any) -> list[MoveObservation]:
    """Validate and adapt Tauric /v1/series/us.volatility_index.move/history bars into canonical MoveObservations."""
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise ValueError("Tauric MOVE payload missing data list")
    obs: list[MoveObservation] = []
    for bar in payload["data"]:
        if not isinstance(bar, dict):
            continue
        d = str(bar.get("date") or "").strip()
        c = parse_float(bar.get("close"), strip_tokens=(",", "$", "%"))
        if d and c is not None and c > 0:
            obs.append(MoveObservation(date=d, level=c))
    if not obs:
        raise ValueError("Tauric MOVE payload contained 0 valid bars")
    return obs


def parse_tauric_move_bars(payload: Any) -> dict[str, Any]:
    """Validate and summarize Tauric /v1/series/us.volatility_index.move/history bars."""
    summary = summarize_move(tauric_move_observations(payload))
    return {
        "date": summary.date,
        "spot": summary.spot,
        "chg_1w": summary.chg_1w_bars,
        "chg_1m": summary.chg_1m_bars,
        "pct_60d": summary.pct_60d,
        "bars": summary.bars,
        "pts": list(summary.pts),
    }


def tauric_credit_ladder(
    payload: Any,
    *,
    allowed_ratings: Collection[str] | None = None,
    decimals: int = 1,
) -> tuple[CreditLadder, dict[str, str]]:
    """Parse Tauric /v1/markets/credit/spreads into a canonical bps CreditLadder and vendor series keys."""
    if not isinstance(payload, dict):
        raise ValueError("Tauric credit spreads payload not a dict")
    rows = payload.get("data")
    if not isinstance(rows, list) or not rows:
        raise ValueError("Tauric credit spreads payload missing data list")
    allowed = {r.upper() for r in allowed_ratings} if allowed_ratings is not None else None
    tiers_bp: dict[str, float] = {}
    series_keys: dict[str, str] = {}
    latest_date = ""
    for item in rows:
        if not isinstance(item, dict):
            continue
        label = clean_text(item.get("label")).upper()
        if not label or (allowed is not None and label not in allowed):
            continue
        ser = item.get("series")
        if isinstance(ser, dict):
            sk = clean_text(ser.get("key"))
            if sk.startswith("series:"):
                sk = sk[len("series:") :]
            if sk:
                series_keys[label] = sk
        latest = item.get("latest")
        if not isinstance(latest, dict):
            continue
        val = latest.get("value")
        if not isinstance(val, (int, float)) or isinstance(val, bool) or not math.isfinite(val):
            continue
        # Tauric ICE BofA OAS values are reported in percentage points -> convert to bps
        tiers_bp[label] = round(float(val) * 100.0, decimals)
        period = latest.get("period")
        if isinstance(period, dict):
            end_s = clean_text(period.get("end") or period.get("label"))
            if end_s and end_s > latest_date:
                latest_date = end_s
    if not tiers_bp:
        raise ValueError("Tauric credit spreads payload contained 0 valid spreads")
    return CreditLadder(tiers_bp=tiers_bp, as_of=latest_date), series_keys


def parse_tauric_credit_ladder(
    payload: Any,
    *,
    allowed_ratings: Collection[str] | None = None,
    decimals: int = 1,
) -> tuple[dict[str, float], dict[str, str], str]:
    """Parse Tauric /v1/markets/credit/spreads OAS rating ladder (% pts -> bps)."""
    ladder, series_keys = tauric_credit_ladder(
        payload,
        allowed_ratings=allowed_ratings,
        decimals=decimals,
    )
    return dict(ladder.tiers_bp), series_keys, ladder.as_of


def history_has_recent_oas(
    existing_history: Mapping[str, Mapping[str, Any]] | None,
    oas_date: str,
    *,
    max_gap_days: int = 4,
    cols: Sequence[tuple[str, str]] = TAURIC_OAS_HISTORY_COLS,
) -> bool:
    """Return True if local CSV history covers all tracked OAS tiers with a 5-10d 1W anchor and no >``max_gap_days`` gap."""
    return history_has_recent_values(
        existing_history,
        oas_date,
        cols=cols,
        max_gap_days=max_gap_days,
        wow_min_days=5,
        wow_max_days=10,
    )


def fetch_tauric_ohlcv_series(
    symbol: str,
    api_key: str,
    *,
    limit: int = TAURIC_DEFAULT_OHLCV_LIMIT,
    parse_fn: Callable[[Any], dict[str, Any]] | None = None,
    tauric_get: Callable[[str, str], bytes] = tauric_http_get,
) -> dict[str, Any]:
    """Fetch canonical daily OHLCV history for ``symbol`` (default ``limit=260`` for cross-monitor cache reuse).

    Returns ``parse_fn(payload)`` when supplied, otherwise the validated raw JSON dict.
    """
    sym = symbol.strip().upper()
    q_sym = urllib.parse.quote(sym)
    raw = tauric_get(f"/v1/securities/{q_sym}/history?interval=1d&limit={int(limit)}", api_key)
    payload = json.loads(raw.decode("utf-8"))
    if parse_fn is not None:
        return parse_fn(payload)
    if not isinstance(payload, dict):
        raise ValueError(f"Tauric OHLCV payload not a dict for {sym}")
    return payload


def fetch_tauric_ohlcv_tape(
    symbols: Sequence[str],
    api_key: str,
    *,
    limit: int = TAURIC_DEFAULT_OHLCV_LIMIT,
    tauric_get: Callable[[str, str], bytes] = tauric_http_get,
    classify_error: Callable[[Exception], tuple[str, bool]] = parse_tauric_http_error,
    max_workers: int = 4,
) -> tuple[dict[str, dict[str, str]], dict[str, tuple[str, bool]]]:
    """Fetch 260D daily OHLCV via Tauric and adapt each symbol into quote-style fields.

    Returns ``(tape_by_symbol, errors_by_symbol)`` preserving input order. Uses
    ``limit=260`` by default so calls share the cross-monitor Tauric file cache.
    """
    unique_syms = list(dict.fromkeys(s.strip().upper() for s in symbols if s and s.strip()))
    if not unique_syms or not (api_key or "").strip():
        return {}, {}

    def _one(sym: str) -> tuple[dict[str, str] | None, tuple[str, bool] | None]:
        try:
            payload = fetch_tauric_ohlcv_series(sym, api_key, limit=limit, tauric_get=tauric_get)
            raw_rows = payload.get("data")
            if not isinstance(raw_rows, list) or not raw_rows:
                return None, ("empty_ohlcv", False)
            bars = coerce_ohlcv_bars(raw_rows)
            snap = compute_ohlcv_snapshot(bars)
            if snap is None:
                return None, ("invalid_ohlcv", False)
            return ohlcv_snapshot_to_quote_fields(snap), None
        except Exception as exc:
            return None, classify_error(exc)

    results = run_parallel({sym: (lambda s=sym: _one(s)) for sym in unique_syms}, max_workers=max_workers)
    tape: dict[str, dict[str, str]] = {}
    errors: dict[str, tuple[str, bool]] = {}
    for sym in unique_syms:
        row, err = results.get(sym, (None, ("missing", False)))
        if row is not None:
            tape[sym] = row
        elif err is not None:
            errors[sym] = err
    return tape, errors


def extract_chain_25d_skew(
    chain_payload: Any,
    *,
    spot_fallback: float | None = None,
    delta_tol: float = 0.15,
) -> dict[str, Any]:
    """Extract ATM IV (%) and 25-delta Put-minus-Call IV skew (vol pts) from a single-expiry Tauric chain.

    Guards delta proximity within ``±delta_tol`` around ``±0.25`` and requires positive implied volatility.
    """
    if not isinstance(chain_payload, dict):
        return {"atm_iv_pct": None, "skew_25d_pts": None, "expiry": ""}
    rows = [
        r
        for r in (chain_payload.get("data") or [])
        if isinstance(r, dict) and isinstance(r.get("contract"), dict)
    ]
    if not rows:
        return {"atm_iv_pct": None, "skew_25d_pts": None, "expiry": ""}
    raw_u = chain_payload.get("underlying")
    underlying: dict[str, Any] = raw_u if isinstance(raw_u, dict) else {}
    spot = parse_float(underlying.get("close")) or spot_fallback
    expiry = ""
    for r in rows:
        exp_v = str(r["contract"].get("expiry") or r["contract"].get("expiration") or "").strip()[:10]
        if exp_v:
            expiry = exp_v
            break
    if not spot or spot <= 0:
        return {"atm_iv_pct": None, "skew_25d_pts": None, "expiry": expiry}

    calls: list[tuple[dict[str, Any], float, float]] = []
    puts: list[tuple[dict[str, Any], float, float]] = []
    for r in rows:
        right = str(r["contract"].get("right") or "").lower()
        iv = parse_float(r.get("implied_volatility"))
        strike = parse_float(r["contract"].get("strike"))
        if iv is None or iv <= 0 or strike is None:
            continue
        if right == "call":
            calls.append((r, strike, iv))
        elif right == "put":
            puts.append((r, strike, iv))

    atm_iv_pct: float | None = None
    skew_25d_pts: float | None = None
    if calls and puts:
        _, _, iv_c = min(calls, key=lambda t: abs(t[1] - spot))
        _, _, iv_p = min(puts, key=lambda t: abs(t[1] - spot))
        atm_iv_pct = round(0.5 * (iv_c + iv_p) * 100.0, 1)

        c_delta: list[tuple[float, float]] = []
        for r, _, iv in calls:
            d_val = parse_float(r.get("delta"))
            if d_val is not None:
                c_delta.append((d_val, iv))
        p_delta: list[tuple[float, float]] = []
        for r, _, iv in puts:
            d_val = parse_float(r.get("delta"))
            if d_val is not None:
                p_delta.append((d_val, iv))
        if c_delta and p_delta:
            c25_d, c25_iv = min(c_delta, key=lambda t: abs(t[0] - 0.25))
            p25_d, p25_iv = min(p_delta, key=lambda t: abs(t[0] + 0.25))
            if abs(c25_d - 0.25) <= delta_tol and abs(p25_d + 0.25) <= delta_tol:
                skew_25d_pts = round((p25_iv - c25_iv) * 100.0, 1)

    return {"atm_iv_pct": atm_iv_pct, "skew_25d_pts": skew_25d_pts, "expiry": expiry}


def _select_second_expiry(
    exp_dates: Sequence[str],
    *,
    session_date: str,
    min_dte: int,
    target_dte: int = 30,
) -> str | None:
    """Pick second expiry date: immediate next expiry when min_dte<=0, else nearest >=min_dte to target_dte."""
    if len(exp_dates) < 2:
        return None
    if min_dte <= 0:
        return exp_dates[1]
    ref_iso = session_date[:10] if len(session_date) >= 10 else exp_dates[0][:10]
    try:
        ref_d = dt.date.fromisoformat(ref_iso)
    except ValueError:
        return exp_dates[1]
    eligible: list[tuple[int, str]] = []
    for ed in exp_dates[1:]:
        try:
            dte = (dt.date.fromisoformat(ed[:10]) - ref_d).days
        except ValueError:
            continue
        if dte >= min_dte:
            eligible.append((abs(dte - target_dte), ed))
    if eligible:
        eligible.sort(key=lambda pair: (pair[0], pair[1]))
        return eligible[0][1]
    return exp_dates[-1]


def fetch_tauric_options_bundle(
    symbol: str,
    api_key: str,
    *,
    chain_mode: str = "two_expiry",
    chain_limit: int = 100,
    chain_sort: str = "",
    second_expiry_min_dte: int = 0,
    expiry_limit: int = 50,
    strike_limit: int = 30,
    tauric_get: Callable[[str, str], bytes] = tauric_http_get,
    on_chain_error: Callable[[Exception, str], None] | None = None,
) -> tuple[Any, dict[str, Any], Any, list[Any]]:
    """Fetch Tauric options breakdown + near-expiry chain(s) in 2 round-trips.

    RTT 1 queries ``by=expiry`` to fail fast on unsupported symbols and yield exact totals
    when unpaginated. RTT 2 fans out ``by=strike``, the requested chain(s), and an
    ungrouped ``/options/breakdown`` fallback only when ``next_cursor`` is set.

    Returns ``(total_payload, expiry_payload, strike_payload, chain_payloads)``.
    """
    if chain_mode not in ("two_expiry", "nearest"):
        raise ValueError(f"Unsupported chain_mode: {chain_mode!r}")

    sym = symbol.strip().upper()
    q_sym = urllib.parse.quote(sym)

    exp_p = json.loads(
        tauric_get(f"/v1/securities/{q_sym}/options/breakdown?by=expiry&limit={int(expiry_limit)}", api_key).decode(
            "utf-8"
        )
    )
    if not isinstance(exp_p, dict):
        raise ValueError(f"Tauric options expiry payload malformed for {sym}")

    def _fetch_total() -> Any:
        try:
            return json.loads(tauric_get(f"/v1/securities/{q_sym}/options/breakdown", api_key).decode("utf-8"))
        except Exception:
            return None

    def _fetch_chain(path: str, label: str) -> Any:
        try:
            return json.loads(tauric_get(path, api_key).decode("utf-8"))
        except Exception as exc:
            if on_chain_error is not None:
                on_chain_error(exc, label)
            return None

    sub_tasks: dict[str, Callable[[], Any]] = {
        "strike": lambda: json.loads(
            tauric_get(
                f"/v1/securities/{q_sym}/options/breakdown?by=strike&sort=open_interest&limit={int(strike_limit)}",
                api_key,
            ).decode("utf-8")
        ),
    }
    if exp_p.get("next_cursor"):
        sub_tasks["total"] = _fetch_total

    def _make_chain_task(path: str, label: str) -> Callable[[], Any]:
        return lambda: _fetch_chain(path, label)

    sort_q = f"&sort={urllib.parse.quote(chain_sort)}" if chain_sort else ""
    if chain_mode == "nearest":
        near_path = f"/v1/securities/{q_sym}/options?expiry=nearest&sort=moneyness&limit={int(chain_limit)}"
        sub_tasks["near"] = _make_chain_task(near_path, "nearest")
    else:
        exp_dates = sorted(
            str(r.get("expiry") or "") for r in (exp_p.get("data") or []) if isinstance(r, dict) and r.get("expiry")
        )
        if exp_dates:
            d0 = exp_dates[0]
            p0 = f"/v1/securities/{q_sym}/options?expiry={urllib.parse.quote(d0)}{sort_q}&limit={int(chain_limit)}"
            sub_tasks["front"] = _make_chain_task(p0, d0)
        d1 = _select_second_expiry(
            exp_dates,
            session_date=str(exp_p.get("session_date") or ""),
            min_dte=int(second_expiry_min_dte),
        )
        if d1:
            p1 = f"/v1/securities/{q_sym}/options?expiry={urllib.parse.quote(d1)}{sort_q}&limit={int(chain_limit)}"
            sub_tasks["next"] = _make_chain_task(p1, d1)

    sub_res = run_parallel(sub_tasks, max_workers=len(sub_tasks))
    chains = [sub_res.get("near")] if chain_mode == "nearest" else [sub_res.get("front"), sub_res.get("next")]
    return sub_res.get("total"), exp_p, sub_res["strike"], chains


def fetch_tauric_credit_ladder(
    api_key: str,
    *,
    parse_fn: Callable[[Any], dict[str, Any]],
    fetch_history: bool = True,
    existing_history: Mapping[str, Mapping[str, Any]] | None = None,
    history_limit: int = 35,
    history_cols: Sequence[tuple[str, str]] = TAURIC_OAS_HISTORY_COLS,
    obs_timeout: int | float | None = 10,
    tauric_get: Callable[..., bytes] = tauric_http_get,
    on_obs_error: Callable[[str, str, Exception], None] | None = None,
) -> dict[str, Any]:
    """Fetch corporate OAS rating ladder and optional backfill-only observation history (never ``BB`` by default)."""
    payload = json.loads(tauric_get("/v1/markets/credit/spreads", api_key).decode("utf-8"))
    parsed = parse_fn(payload)
    if not fetch_history:
        return parsed

    history_bp: dict[str, dict[str, float]] = {}
    chg_1w_bp: dict[str, float | None] = {}
    chg_1m_bp: dict[str, float | None] = {}
    oas_d = str(parsed.get("date") or "")
    csv_covered = history_has_recent_oas(existing_history, oas_d, cols=history_cols)
    if not csv_covered:
        s_keys = parsed.get("series_keys") or {}

        def _fetch_one_obs(lbl: str, slug: str) -> dict[str, float] | None:
            path = f"/v1/series/{urllib.parse.quote(slug)}/observations?limit={int(history_limit)}"
            try:
                obs_raw = (
                    tauric_get(path, api_key, timeout=obs_timeout)
                    if obs_timeout is not None
                    else tauric_get(path, api_key)
                )
                return parse_tauric_oas_observations(json.loads(obs_raw.decode("utf-8")))
            except Exception as exc:
                if on_obs_error is not None:
                    on_obs_error(lbl, slug, exc)
                return None

        def _make_obs_task(lbl: str, slug: str) -> Callable[[], dict[str, float] | None]:
            return lambda: _fetch_one_obs(lbl, slug)

        obs_tasks: dict[str, Callable[[], dict[str, float] | None]] = {
            lbl: _make_obs_task(lbl, s_keys[lbl])
            for lbl, _ in history_cols
            if s_keys.get(lbl)
        }
        if obs_tasks:
            obs_results = run_parallel(obs_tasks, max_workers=min(4, len(obs_tasks)))
            for lbl, obs_map in obs_results.items():
                if obs_map:
                    history_bp[lbl] = obs_map
                    latest_obs_d = max(obs_map.keys())
                    ref_obs_d = oas_d if oas_d in obs_map else latest_obs_d
                    chg_1w_bp[lbl] = series_calendar_delta(obs_map, ref_obs_d, 5, 10, 7)
                    chg_1m_bp[lbl] = series_calendar_delta(obs_map, ref_obs_d, 22, 36, 30)

    parsed["history_bp"] = history_bp
    parsed["chg_1w_bp"] = chg_1w_bp
    parsed["chg_1m_bp"] = chg_1m_bp
    parsed["csv_covered"] = csv_covered
    return parsed


def fetch_tauric_security_enrichment(
    symbol: str,
    api_key: str,
    *,
    include: Sequence[str] = ("digest", "thesis", "analyst", "calendar", "research"),
    tauric_get: Callable[[str, str], bytes] = tauric_http_get,
    max_workers: int = 4,
) -> dict[str, tuple[Any | None, Exception | None]]:
    """Fetch any subset of Tauric per-security enrichment endpoints in parallel.

    Returns ``{key: (parsed_json_or_none, exception_or_none)}`` for each requested key.
    """
    keys: list[str] = []
    for key in include:
        if key not in TAURIC_SECURITY_ENRICHMENT_ENDPOINTS:
            raise ValueError(
                f"Unknown Tauric security enrichment key {key!r}; "
                f"expected one of {sorted(TAURIC_SECURITY_ENRICHMENT_ENDPOINTS)}"
            )
        if key not in keys:
            keys.append(key)
    if not keys:
        return {}

    q_sym = urllib.parse.quote(symbol.strip().upper())

    def _fetch_one(key: str) -> tuple[Any | None, Exception | None]:
        path = TAURIC_SECURITY_ENRICHMENT_ENDPOINTS[key].format(symbol=q_sym)
        try:
            return json.loads(tauric_get(path, api_key).decode("utf-8")), None
        except Exception as exc:
            return None, exc

    if len(keys) == 1:
        k = keys[0]
        return {k: _fetch_one(k)}
    return run_parallel({k: (lambda key=k: _fetch_one(key)) for k in keys}, max_workers=max(1, min(max_workers, len(keys))))


def fetch_tauric_move_series(
    api_key: str,
    *,
    parse_fn: Callable[[Any], dict[str, Any]],
    tauric_get: Callable[[str, str], bytes] = tauric_http_get,
    classify_error: Callable[[Exception], tuple[str, bool]] = parse_tauric_http_error,
    feed_states: dict[str, dict[str, Any]] | None = None,
    source_label: str = "Tauric (`ICE BofA MOVE`)",
    limit: int = 60,
) -> dict[str, Any] | None:
    """Fetch and parse ICE BofA MOVE history from Tauric API with injectable transport and provenance."""
    if not api_key:
        if feed_states is not None:
            feed_states["tauric_move"] = make_feed_state(
                source_label,
                "unavailable",
                reason="not_configured (TAURIC_API_KEY unset)",
                retryable=False,
            )
        return None
    try:
        path = f"/v1/series/us.volatility_index.move/history?interval=1d&limit={limit}"
        payload = json.loads(tauric_get(path, api_key).decode("utf-8"))
        move = parse_fn(payload)
        if feed_states is not None:
            feed_states["tauric_move"] = make_feed_state(
                source_label,
                "ok",
                as_of=move["date"],
                detail=f"MOVE {move['spot']:.2f} ({move['bars']}d bars)",
            )
        return move
    except Exception as exc:
        reason, retryable = classify_error(exc)
        print(f"[warn] Tauric MOVE index unavailable: {exc}", file=sys.stderr)
        if feed_states is not None:
            feed_states["tauric_move"] = make_feed_state(
                source_label,
                "unavailable",
                reason=reason,
                retryable=retryable,
            )
        return None

