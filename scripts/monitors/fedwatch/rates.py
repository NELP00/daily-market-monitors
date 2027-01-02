"""U.S. Treasury nominal/real yield curves & NY Fed liquidity plumbing fetchers.

Extracted from ``scripts/monitors/monitor_fedwatch.py`` for Single Responsibility (SRP) and
Dependency Inversion (DIP): ``http_get`` and error classification are injected via
``FedWatchRatesDeps`` so this module has zero circular imports back into the monitor script.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import json
import sys
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from scripts.common.core_analysis.parsing import parse_float as _common_parse_float
from scripts.common.transport.feed_state import make_feed_state


def _parse_float(val: Any) -> float | None:
    return _common_parse_float(val, strip_tokens=(",", "$", "%"))


@dataclass(frozen=True)
class FedWatchRatesDeps:
    """Injected HTTP transport and error classification keeping rates adapters acyclic."""

    http_get: Callable[..., bytes]
    classify_fetch_error: Callable[[Exception], tuple[str, bool]]


NYFED_EFFR_URL = "https://markets.newyorkfed.org/api/rates/unsecured/effr/last/5.json"
NYFED_SOFR_URL = "https://markets.newyorkfed.org/api/rates/secured/sofr/last/5.json"
NYFED_RRP_URL = "https://markets.newyorkfed.org/api/rp/reverserepo/all/results/last/5.json"
FRED_IORB_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=IORB"
FRED_NFCI_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=NFCI"


def _parse_ust_date(raw: str) -> str:
    raw = raw.strip()
    for fmt in ("%m/%d/%Y", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(raw, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return raw



def _fetch_ust_csv_rows(
    curve_type: str,
    now_utc: dt.datetime,
    *,
    deps: FedWatchRatesDeps,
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
            text = deps.http_get(url, timeout=18).decode("utf-8", errors="replace").lstrip("\ufeff").strip()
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
                errors.append(deps.classify_fetch_error(exc))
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
    deps: FedWatchRatesDeps,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Fetch official U.S. Treasury Nominal + Real (TIPS) curves, breakevens, 1W/1M moves & 60D history."""
    nom_errors: list[tuple[str, bool]] = []
    nom_rows = _fetch_ust_csv_rows("daily_treasury_yield_curve", now_utc, deps=deps, errors=nom_errors)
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
    real_rows = _fetch_ust_csv_rows("daily_treasury_real_yield_curve", now_utc, deps=deps, errors=real_errors)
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

    def _tenor_chg_bp(rows_src: list[dict[str, str]], col: str, idx: int) -> float | None:
        if len(rows_src) <= idx:
            return None
        cur_v = _parse_float(rows_src[0].get(col))
        old_v = _parse_float(rows_src[idx].get(col))
        if cur_v is None or old_v is None:
            return None
        return round((cur_v - old_v) * 100.0, 1)

    us10y_chg_63d_bp = _tenor_chg_bp(nom_rows, "10 Yr", 63)
    us10y_chg_126d_bp = _tenor_chg_bp(nom_rows, "10 Yr", 126)
    real10_chg_63d_bp = _tenor_chg_bp(real_rows, "10 YR", 63)
    real10_chg_126d_bp = _tenor_chg_bp(real_rows, "10 YR", 126)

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
        "us10y_chg_63d_bp": us10y_chg_63d_bp,
        "us10y_chg_126d_bp": us10y_chg_126d_bp,
        "real10_chg_63d_bp": real10_chg_63d_bp,
        "real10_chg_126d_bp": real10_chg_126d_bp,
        "series_60d": series_60d[-60:],
    }


def fetch_nyfed_plumbing(
    *,
    deps: FedWatchRatesDeps,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Fetch official NY Fed EFFR, Target Range, SOFR (5-session history), and ON RRP balance."""
    out: dict[str, Any] = {}
    missing: list[str] = []
    retryables: list[bool] = []
    try:
        effr_data = json.loads(deps.http_get(NYFED_EFFR_URL).decode("utf-8"))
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
        r, ret = deps.classify_fetch_error(exc)
        missing.append(f"EFFR ({r})")
        retryables.append(ret)

    try:
        sofr_data = json.loads(deps.http_get(NYFED_SOFR_URL).decode("utf-8"))
        rates = sofr_data.get("refRates") or []
        if rates:
            lat = rates[0]
            out["sofr_date"] = lat.get("effectiveDate", "")
            out["sofr"] = _parse_float(lat.get("percentRate"))
            out["sofr_p99"] = _parse_float(lat.get("percentPercentile99"))
            out["sofr_vol_bn"] = _parse_float(lat.get("volumeInBillions"))
            sofr_hist: list[tuple[str, float, float | None]] = []
            for row in rates:
                d_s = str(row.get("effectiveDate") or "")[:10]
                s_v = _parse_float(row.get("percentRate"))
                p99_v = _parse_float(row.get("percentPercentile99"))
                if d_s and s_v is not None:
                    sofr_hist.append((d_s, s_v, p99_v))
            out["sofr_history"] = sofr_hist
        else:
            missing.append("SOFR (empty)")
    except Exception as exc:
        print(f"[warn] NY Fed SOFR unavailable: {exc}", file=sys.stderr)
        r, ret = deps.classify_fetch_error(exc)
        missing.append(f"SOFR ({r})")
        retryables.append(ret)

    try:
        rrp_data = json.loads(deps.http_get(NYFED_RRP_URL).decode("utf-8"))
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
        r, ret = deps.classify_fetch_error(exc)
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


def _parse_fred_csv_series(raw_bytes: bytes, *, tail: int = 40) -> list[tuple[str, float]]:
    """Parse a 2-column FRED CSV (`observation_date,VALUE`) into chronological `(date, float)` pairs."""
    text = raw_bytes.decode("utf-8", errors="replace").lstrip("\ufeff").strip()
    out: list[tuple[str, float]] = []
    for row in csv.reader(io.StringIO(text)):
        if len(row) < 2:
            continue
        d_s = row[0].strip()[:10]
        if not d_s or d_s.lower().startswith("date") or d_s.lower().startswith("observation"):
            continue
        val = _parse_float(row[1])
        if val is not None:
            out.append((d_s, val))
    return out[-tail:] if tail > 0 else out


def fetch_fred_iorb_and_nfci(
    *,
    deps: FedWatchRatesDeps,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Fetch official $0 FRED IORB (reserve-balance rate) and weekly Chicago Fed NFCI."""
    out: dict[str, Any] = {}
    missing: list[str] = []
    retryables: list[bool] = []
    cosd = (dt.date.today() - dt.timedelta(days=540)).isoformat()

    try:
        iorb_series = _parse_fred_csv_series(
            deps.http_get(f"{FRED_IORB_URL}&cosd={cosd}", timeout=14), tail=10
        )
        if iorb_series:
            out["iorb_date"], out["iorb"] = iorb_series[-1]
        else:
            missing.append("IORB (empty)")
    except Exception as exc:
        print(f"[warn] FRED IORB unavailable: {exc}", file=sys.stderr)
        r, ret = deps.classify_fetch_error(exc)
        missing.append(f"IORB ({r})")
        retryables.append(ret)

    try:
        nfci_series = _parse_fred_csv_series(
            deps.http_get(f"{FRED_NFCI_URL}&cosd={cosd}", timeout=14), tail=40
        )
        if nfci_series:
            out["nfci_series"] = nfci_series
            out["nfci_date"], out["nfci"] = nfci_series[-1]
        else:
            missing.append("NFCI (empty)")
    except Exception as exc:
        print(f"[warn] FRED NFCI unavailable: {exc}", file=sys.stderr)
        r, ret = deps.classify_fetch_error(exc)
        missing.append(f"NFCI ({r})")
        retryables.append(ret)

    if feed_states is not None:
        as_of = out.get("iorb_date") or out.get("nfci_date") or ""
        if not missing:
            feed_states["fred_plumbing_fci"] = make_feed_state(
                "FRED (`IORB + Chicago Fed NFCI`)",
                "ok",
                as_of=as_of,
                detail=f"IORB {out['iorb']:.2f}% · NFCI {out['nfci']:+.3f}",
            )
        elif out.get("iorb") is not None or out.get("nfci") is not None:
            feed_states["fred_plumbing_fci"] = make_feed_state(
                "FRED (`IORB + Chicago Fed NFCI`)",
                "degraded",
                as_of=as_of,
                reason="; ".join(missing),
                retryable=any(retryables),
                detail="1/2 sub-feeds ok",
            )
        else:
            feed_states["fred_plumbing_fci"] = make_feed_state(
                "FRED (`IORB + Chicago Fed NFCI`)",
                "unavailable",
                reason="; ".join(missing) or "fred_unavailable",
                retryable=any(retryables) if retryables else True,
            )
    return out



