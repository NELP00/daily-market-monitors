"""Layer 0 pure quantitative, OHLCV, and Tauric bar/ladder analytics (stdlib only)."""

from __future__ import annotations

import math
from collections.abc import Callable, Collection, Mapping, Sequence
from typing import Any

from scripts.common.parsing import clean_text, parse_float
from scripts.common.protocols import HysteresisPolicy


def compute_percentile(value: float, series: Sequence[float]) -> float | None:
    """Return empirical percentile in [0.0, 100.0], or None if series is empty."""
    if not series:
        return None
    below = sum(1 for x in series if x <= value)
    return round((below / len(series)) * 100.0, 1)


def rms_annualized_vol(window_lrs: Sequence[float], *, decimals: int = 2) -> float | None:
    """Compute annualized RMS volatility (%) from daily log returns."""
    if not window_lrs:
        return None
    return round(
        math.sqrt(sum(r * r for r in window_lrs) / len(window_lrs)) * math.sqrt(252.0) * 100.0,
        decimals,
    )


def compute_ohlcv_core(
    bars: Sequence[dict[str, Any]],
    *,
    rv_decimals: int = 2,
) -> dict[str, Any]:
    """Normalize OHLCV bars and compute log returns, RMS realized vols, and overnight gap share."""
    cleaned: list[tuple[str, float, float | None, float | None, float | None, int]] = []
    seen: set[str] = set()
    valid_raw = [b for b in bars if isinstance(b, dict) and str(b.get("date") or "").strip()]
    valid_raw.sort(key=lambda b: str(b.get("date") or "")[:10])
    for b in valid_raw:
        d = str(b.get("date") or "")[:10]
        c = parse_float(b.get("close"), strip_tokens=(",", "$", "%"))
        if not d or d in seen or c is None or c <= 0:
            continue
        seen.add(d)
        o = parse_float(b.get("open"), strip_tokens=(",", "$", "%"))
        h = parse_float(b.get("high"), strip_tokens=(",", "$", "%"))
        lo = parse_float(b.get("low"), strip_tokens=(",", "$", "%"))
        vol = int(parse_float(b.get("volume"), strip_tokens=(",", "$", "%")) or 0)
        cleaned.append((d, c, o, h, lo, vol))

    if len(cleaned) < 2:
        return {}

    closes = [x[1] for x in cleaned]
    log_rets: list[tuple[str, float, float]] = []  # (date, pct_ret, log_ret)
    gap_lrs: list[float] = []
    for i in range(1, len(cleaned)):
        d, c1, o1, _, _, _ = cleaned[i]
        c0 = cleaned[i - 1][1]
        lr = math.log(c1 / c0)
        pct = ((c1 / c0) - 1.0) * 100.0
        log_rets.append((d, pct, lr))
        if o1 is not None and o1 > 0:
            gap_lrs.append(math.log(o1 / c0))

    def _rms_ann(window_lrs: Sequence[float]) -> float | None:
        return rms_annualized_vol(window_lrs, decimals=rv_decimals)

    all_lrs = [x[2] for x in log_rets]
    rv_5d = _rms_ann(all_lrs[-5:]) if len(all_lrs) >= 5 else None
    rv_10d = _rms_ann(all_lrs[-10:]) if len(all_lrs) >= 10 else None
    rv_21d = _rms_ann(all_lrs[-21:]) if len(all_lrs) >= 21 else None
    rv_63d = _rms_ann(all_lrs[-63:]) if len(all_lrs) >= 63 else None

    gap_vol_ratio: float | None = None
    if len(gap_lrs) >= 21 and rv_21d and rv_21d > 0:
        gap_rv_21d = _rms_ann(gap_lrs[-21:])
        if gap_rv_21d is not None:
            gap_vol_ratio = round(gap_rv_21d / rv_21d, 2)

    return {
        "cleaned": cleaned,
        "closes": closes,
        "log_rets": log_rets,
        "all_lrs": all_lrs,
        "gap_lrs": gap_lrs,
        "rv_5d": rv_5d,
        "rv_10d": rv_10d,
        "rv_21d": rv_21d,
        "rv_63d": rv_63d,
        "gap_vol_ratio": gap_vol_ratio,
        "rms_ann": _rms_ann,
    }


def parse_tauric_move_bars(payload: Any) -> dict[str, Any]:
    """Validate and summarize Tauric /v1/series/us.volatility_index.move/history bars."""
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise ValueError("Tauric MOVE payload missing data list")
    pts: list[tuple[str, float]] = []
    for bar in payload["data"]:
        if not isinstance(bar, dict):
            continue
        d = str(bar.get("date") or "").strip()
        c = parse_float(bar.get("close"), strip_tokens=(",", "$", "%"))
        if d and c is not None and c > 0:
            pts.append((d, c))
    if not pts:
        raise ValueError("Tauric MOVE payload contained 0 valid bars")
    pts.sort(key=lambda x: x[0])
    vals = [v for _, v in pts]
    last_date, spot = pts[-1]
    prev_1w = vals[-6] if len(vals) >= 6 else (vals[0] if len(vals) > 1 else None)
    prev_1m = vals[-22] if len(vals) >= 22 else (vals[0] if len(vals) > 1 else None)
    chg_1w = round(spot - prev_1w, 2) if prev_1w is not None else None
    chg_1m = round(spot - prev_1m, 2) if prev_1m is not None else None
    pct_60d = compute_percentile(spot, vals) if len(vals) >= 5 else None
    return {
        "date": last_date,
        "spot": round(spot, 2),
        "chg_1w": chg_1w,
        "chg_1m": chg_1m,
        "pct_60d": pct_60d,
        "bars": len(pts),
        "pts": pts,
    }


def parse_tauric_credit_ladder(
    payload: Any,
    *,
    allowed_ratings: Collection[str] | None = None,
    decimals: int = 1,
) -> tuple[dict[str, float], dict[str, str], str]:
    """Parse Tauric /v1/markets/credit/spreads OAS rating ladder (% pts -> bps)."""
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
    return tiers_bp, series_keys, latest_date


def evaluate_hysteresis(
    prior_entries: Sequence[tuple[str, int, float | None]],
    current_rank: int,
    current_score: float | None = None,
    *,
    band_cutoff: float | None = None,
    band_cutoffs: Mapping[int, float] | None = None,
    fast_derisk: bool = False,
    confirm_sessions: int = 2,
) -> dict[str, Any]:
    """Evaluate asymmetric hysteresis confirmation & 1-pt score deadband (INV-PM-5).

    `prior_entries` must be chronological `(date_iso, rank_int, score_or_none)` tuples
    where higher `rank_int` denotes a more risk-on directive band. Replays forward from
    the first session to track `confirmed_rank` so unconfirmed spikes never corrupt
    baseline state, upgrades require `confirm_sessions` + deadband buffer, and
    `fast_derisk` only accelerates de-risking (never upgrades).
    """
    if not prior_entries:
        if fast_derisk:
            return {
                "effective_rank": current_rank,
                "raw_rank": current_rank,
                "status": "FAST DE-RISK (T+0)",
                "confirmed": True,
                "freeze_adds": True,
                "streak": 1,
            }
        return {
            "effective_rank": current_rank,
            "raw_rank": current_rank,
            "status": "INITIAL (no prior history)",
            "confirmed": True,
            "freeze_adds": False,
            "streak": 1,
        }

    req = max(1, confirm_sessions)

    def _resolve_cutoff(rk: int) -> float | None:
        if band_cutoffs is not None and rk in band_cutoffs:
            return band_cutoffs[rk]
        if rk == current_rank:
            return band_cutoff
        return None

    def _deadband_ok(rk: int, sc: float | None) -> bool:
        cut = _resolve_cutoff(rk)
        return True if (cut is None or sc is None) else (sc >= cut + 1.0)

    confirmed_rank = prior_entries[0][1]
    confirmed_streak = 1
    pending_down_streak = 0
    pending_up_ranks: list[int] = []

    for _d, rk, sc in prior_entries[1:]:
        if rk == confirmed_rank:
            confirmed_streak = (confirmed_streak + 1) if (pending_down_streak == 0 and not pending_up_ranks) else 1
            pending_down_streak = 0
            pending_up_ranks = []
        elif rk < confirmed_rank:
            pending_up_ranks = []
            pending_down_streak += 1
            if pending_down_streak >= req:
                confirmed_rank = rk
                confirmed_streak = pending_down_streak
                pending_down_streak = 0
        else:
            pending_down_streak = 0
            pending_up_ranks.append(rk)
            up_streak = 0
            for prev_up in reversed(pending_up_ranks):
                if prev_up >= rk:
                    up_streak += 1
                else:
                    break
            if up_streak >= req and _deadband_ok(rk, sc):
                confirmed_rank = rk
                confirmed_streak = up_streak
                pending_up_ranks = []

    if fast_derisk:
        if current_rank <= confirmed_rank:
            return {
                "effective_rank": current_rank,
                "raw_rank": current_rank,
                "status": "FAST DE-RISK (T+0)",
                "confirmed": True,
                "freeze_adds": True,
                "streak": 1,
            }
        return {
            "effective_rank": confirmed_rank,
            "raw_rank": current_rank,
            "status": "PENDING UPGRADE (de-risk blocker active — hold prior cap)",
            "confirmed": False,
            "freeze_adds": True,
            "streak": 1,
        }

    if current_rank < confirmed_rank:
        streak = pending_down_streak + 1
        if streak >= req:
            return {
                "effective_rank": current_rank,
                "raw_rank": current_rank,
                "status": f"CONFIRMED DOWNGRADE ({streak}/{req} sessions)",
                "confirmed": True,
                "freeze_adds": True,
                "streak": streak,
            }
        return {
            "effective_rank": confirmed_rank,
            "raw_rank": current_rank,
            "status": f"PENDING DOWNGRADE ({streak}/{req} — freeze adds T+0)",
            "confirmed": False,
            "freeze_adds": True,
            "streak": streak,
        }

    if current_rank > confirmed_rank:
        up_streak = 1
        for prev_up in reversed(pending_up_ranks):
            if prev_up >= current_rank:
                up_streak += 1
            else:
                break
        deadband_ok = _deadband_ok(current_rank, current_score)
        if up_streak >= req and deadband_ok:
            return {
                "effective_rank": current_rank,
                "raw_rank": current_rank,
                "status": f"CONFIRMED UPGRADE ({up_streak}/{req} sessions)",
                "confirmed": True,
                "freeze_adds": False,
                "streak": up_streak,
            }
        reason = "needs >=1pt buffer" if (up_streak >= req and not deadband_ok) else f"{up_streak}/{req} sessions"
        return {
            "effective_rank": confirmed_rank,
            "raw_rank": current_rank,
            "status": f"PENDING UPGRADE ({reason} — hold prior cap)",
            "confirmed": False,
            "freeze_adds": False,
            "streak": up_streak,
        }

    streak = (confirmed_streak + 1) if (pending_down_streak == 0 and not pending_up_ranks) else 1
    plural = "s" if streak != 1 else ""
    return {
        "effective_rank": current_rank,
        "raw_rank": current_rank,
        "status": f"CONFIRMED ({streak} session{plural})",
        "confirmed": True,
        "freeze_adds": False,
        "streak": streak,
    }


def replay_hysteresis_note(
    prior_rows: Sequence[Mapping[str, Any]] | None,
    *,
    session_date: str,
    current_directive: str,
    current_score: float | None,
    rank_fn: Callable[[str], int | None],
    policy: HysteresisPolicy,
    fast_derisk: bool = False,
    suppress_freeze_suffix: bool = False,
    unavailable: bool = False,
) -> str:
    """Replay prior CSV rows against a HysteresisPolicy and return a formatted banner note."""
    if not prior_rows:
        return ""
    cutoff_date = session_date.strip()[:10]
    entries: list[tuple[str, int, float | None]] = []
    for row in prior_rows:
        if not isinstance(row, Mapping):
            continue
        raw_date = ""
        for col in policy.date_cols:
            cand = str(row.get(col) or "").strip()[:10]
            if cand:
                raw_date = cand
                break
        if not raw_date or (cutoff_date and raw_date >= cutoff_date):
            continue
        rk = rank_fn(str(row.get(policy.directive_col) or ""))
        if rk is None:
            continue
        entries.append((raw_date, rk, parse_float(row.get(policy.score_col))))
    entries.sort(key=lambda x: x[0])

    cur_rk = rank_fn(current_directive)
    if cur_rk is not None:
        hy = evaluate_hysteresis(
            entries,
            cur_rk,
            current_score,
            band_cutoff=policy.band_cutoffs.get(cur_rk),
            band_cutoffs=policy.band_cutoffs,
            fast_derisk=fast_derisk,
            confirm_sessions=policy.confirm_sessions,
        )
        note = f"`{hy['status']}`"
        if hy.get("freeze_adds") and not suppress_freeze_suffix:
            note += policy.freeze_suffix
        return note
    if unavailable and policy.unavailable_note:
        return policy.unavailable_note
    return ""


