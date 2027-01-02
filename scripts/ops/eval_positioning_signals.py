#!/usr/bin/env python3
"""Read-only forward-return calibration audit for positioning diagnostic signals (stdlib only).

Reads point-in-time rows from ``positioning-history.csv`` (never mutates the CSV) and evaluates
``T+5`` and ``T+21`` forward close-to-close returns for ``SPY``, ``QQQ``, and ``SMH`` across
logged Phase 1 signals so no diagnostic earns scorecard points before clearing a 60-90 session
empirical review gate.

Usage:
    python3 scripts/ops/eval_positioning_signals.py --csv data/positioning-history.csv
"""

from __future__ import annotations

import argparse
import csv
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

MIN_CALIBRATION_SESSIONS = 60
HORIZONS: tuple[int, ...] = (5, 21)
ASSET_COLS: tuple[tuple[str, str], ...] = (
    ("SPY", "spy_price"),
    ("QQQ", "qqq_price"),
    ("SMH", "smh_price"),
)


def _to_float(val: Any) -> float | None:
    if val is None:
        return None
    s = str(val).strip().replace(",", "").replace("$", "").replace("%", "")
    if not s or s in ("-", "—", "N/A"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def load_positioning_history(csv_path: Path) -> list[dict[str, str]]:
    """Load positioning-history.csv rows sorted ascending by ISO date."""
    if not csv_path.exists():
        return []
    with csv_path.open("r", encoding="utf-8", newline="") as fh:
        rows = [dict(r) for r in csv.DictReader(fh) if (r.get("date") or "").strip()]
    rows.sort(key=lambda r: (r.get("date") or "").strip()[:10])
    return rows


def _signal_predicates() -> list[tuple[str, Callable[[dict[str, str]], bool]]]:
    """Return canonical diagnostic signal definitions evaluated strictly on point-in-time row fields."""
    return [
        (
            "post_crush_vrp_healing",
            lambda r: (r.get("post_crush_vrp_healing") or "").strip() in ("1", "true", "True"),
        ),
        (
            "spot_up_vol_up_spy_ge_35",
            lambda r: (v := _to_float(r.get("spot_up_vol_up_spy_pct"))) is not None and v >= 35.0,
        ),
        (
            "spot_up_vol_up_qqq_ge_35",
            lambda r: (v := _to_float(r.get("spot_up_vol_up_qqq_pct"))) is not None and v >= 35.0,
        ),
        (
            "vol_div_idiosyncratic_tech",
            lambda r: (r.get("vol_divergence_regime") or "").strip() == "IDIOSYNCRATIC TECH/SEMI STRESS",
        ),
        (
            "vol_div_macro_hedge_bid",
            lambda r: (r.get("vol_divergence_regime") or "").strip() == "MACRO INDEX HEDGE BID",
        ),
        (
            "vol_div_broad_systemic",
            lambda r: (r.get("vol_divergence_regime") or "").strip() == "BROAD SYSTEMIC STRESS",
        ),
        (
            "vxn_spread_p80_plus",
            lambda r: (v := _to_float(r.get("vxn_spread_pct"))) is not None and v >= 80.0,
        ),
        (
            "vix_backwardation_active",
            lambda r: (v := _to_float(r.get("days_vix_backwardation"))) is not None and v >= 1.0,
        ),
        (
            "breadth_rotational_resilience",
            lambda r: (r.get("breadth_state") or "").strip() == "ROTATIONAL / NON-SYSTEMIC",
        ),
        (
            "breadth_defensive_flight",
            lambda r: (r.get("breadth_state") or "").strip() in ("DEFENSIVE FLIGHT-TO-SAFETY", "CORRELATED LIQUIDATION"),
        ),
        (
            "rsp_qqq_rsi_ge_70",
            lambda r: (v := _to_float(r.get("rsp_qqq_rsi14"))) is not None and v >= 70.0,
        ),
        (
            "spy_er21_low_chop",
            lambda r: (v := _to_float(r.get("spy_er21_pct_1y"))) is not None and v <= 15.0,
        ),
    ]


def evaluate_signals(
    rows: Sequence[dict[str, str]],
    *,
    min_sessions: int = MIN_CALIBRATION_SESSIONS,
) -> dict[str, Any]:
    """Evaluate forward T+5 and T+21 returns strictly from subsequent rows (zero look-ahead)."""
    ordered = sorted(
        (dict(r) for r in rows if (r.get("date") or "").strip()),
        key=lambda r: (r.get("date") or "").strip()[:10],
    )
    total_sessions = len(ordered)
    prices: dict[str, list[float | None]] = {
        sym: [_to_float(r.get(col)) for r in ordered]
        for sym, col in ASSET_COLS
    }

    summaries: list[dict[str, Any]] = []
    for name, pred in _signal_predicates():
        triggered_idx = [i for i, row in enumerate(ordered) if pred(row)]
        asset_stats: dict[str, dict[int, dict[str, float | int | None]]] = {}
        for sym, _ in ASSET_COLS:
            px_list = prices[sym]
            h_map: dict[int, dict[str, float | int | None]] = {}
            for h in HORIZONS:
                rets: list[float] = []
                for idx in triggered_idx:
                    fwd_idx = idx + h
                    if fwd_idx >= total_sessions:
                        continue
                    p0, p1 = px_list[idx], px_list[fwd_idx]
                    if p0 is not None and p0 > 0 and p1 is not None and p1 > 0:
                        rets.append(((p1 / p0) - 1.0) * 100.0)
                if rets:
                    mean_ret = round(sum(rets) / len(rets), 2)
                    hit_pct = round((sum(1 for x in rets if x > 0.0) / len(rets)) * 100.0, 1)
                else:
                    mean_ret, hit_pct = None, None
                h_map[h] = {"n": len(rets), "mean_pct": mean_ret, "hit_pct": hit_pct}
            asset_stats[sym] = h_map

        gate_ready = total_sessions >= min_sessions and len(triggered_idx) >= 5
        summaries.append(
            {
                "signal": name,
                "triggered": len(triggered_idx),
                "status": "READY FOR SCORECARD REVIEW" if gate_ready else f"COLLECTING ({total_sessions}/{min_sessions}d)",
                "assets": asset_stats,
            }
        )

    return {
        "total_sessions": total_sessions,
        "min_sessions": min_sessions,
        "date_start": ordered[0]["date"][:10] if ordered else "",
        "date_end": ordered[-1]["date"][:10] if ordered else "",
        "signals": summaries,
    }


def render_evaluation_markdown(report: dict[str, Any]) -> str:
    """Format forward-return evaluation results as a Markdown audit table."""
    lines = [
        "### Positioning Signal Forward-Return Calibration Audit",
        f"- **History Window:** `{report['date_start'] or '—'}` → `{report['date_end'] or '—'}` (`{report['total_sessions']}` sessions; gate `>= {report['min_sessions']}` sessions)",
        "",
        "| Signal | Triggered | SPY T+5 / T+21 (Mean, Hit%) | QQQ T+5 / T+21 (Mean, Hit%) | SMH T+5 / T+21 (Mean, Hit%) | Calibration Gate |",
        "| :--- | ---: | :--- | :--- | :--- | :--- |",
    ]

    def _fmt_asset(h_map: dict[int, dict[str, float | int | None]]) -> str:
        bits: list[str] = []
        for h in HORIZONS:
            st = h_map.get(h) or {}
            if st.get("mean_pct") is None:
                bits.append("—")
            else:
                bits.append(f"{st['mean_pct']:+.2f}% ({st['hit_pct']:.0f}%, n={st['n']})")
        return " / ".join(bits)

    for rec in report["signals"]:
        assets = rec["assets"]
        lines.append(
            f"| `{rec['signal']}` | {rec['triggered']} | "
            f"{_fmt_asset(assets['SPY'])} | {_fmt_asset(assets['QQQ'])} | {_fmt_asset(assets['SMH'])} | "
            f"`{rec['status']}` |"
        )
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audit positioning diagnostic signals against T+5 / T+21 forward returns.")
    parser.add_argument("--csv", type=Path, default=Path("data/positioning-history.csv"), help="Path to positioning-history.csv")
    parser.add_argument("--min-sessions", type=int, default=MIN_CALIBRATION_SESSIONS, help="Minimum logged sessions before scorecard review")
    args = parser.parse_args(argv)

    rows = load_positioning_history(args.csv)
    if not rows:
        print(f"[info] No history rows found at {args.csv}", file=sys.stderr)
        return 0
    report = evaluate_signals(rows, min_sessions=args.min_sessions)
    print(render_evaluation_markdown(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
