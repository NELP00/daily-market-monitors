"""Layer 0 provider-neutral asymmetric hysteresis policy and replay logic (stdlib only)."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from scripts.common.core_analysis.parsing import parse_float


@dataclass(frozen=True)
class HysteresisPolicy:
    """Declarative asymmetric hysteresis policy for one monitor directive scale."""

    directive_col: str
    score_col: str
    band_cutoffs: Mapping[int, float]
    date_cols: tuple[str, ...] = ("date",)
    confirm_sessions: int = 2
    freeze_suffix: str = " (no net-new gross adds until confirmed)"
    unavailable_note: str = ""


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


