"""Presentation renderers (Markdown briefing sections) for Institutional Stock Monitor.

Extracted from ``scripts/monitors/monitor_stock.py`` for Single Responsibility (SRP) and
Dependency Inversion (DIP): all domain helpers, constants, and ``build_coverage_boundary`` are
injected via ``StockRenderDeps`` so this module has zero circular imports back into the
monitor script.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from scripts.common.core_analysis.thresholds import (
    CRWV_CDS_ACUTE_BP,
    CRWV_CDS_ELEVATED_BP,
    ORCL_CDS_ACUTE_BP,
    ORCL_CDS_WATCH_BP,
)
from scripts.common.core_analysis.time_utils import HKT
from scripts.common.transport.feed_state import render_feed_provenance_markdown


@dataclass(frozen=True)
class StockRenderDeps:
    """Injected domain helpers and metadata constants keeping rendering acyclic."""

    fmt_usd_short: Callable[[float | None], str]
    fmt_signed_usd: Callable[[float], str]
    fmt_pctl_ord: Callable[[float], str]
    parse_float: Callable[..., float | None]
    compute_ev_sales: Callable[[dict[str, str]], str | None]
    check_mspr_staleness: Callable[..., tuple[bool, int | None]]
    is_iso_date_stale: Callable[..., tuple[bool, int | None]]
    prioritize_catalyst_headlines: Callable[..., tuple[list[dict[str, Any]], list[dict[str, Any]]]]
    build_coverage_boundary: Callable[..., list[str]]
    cross_context_max_age_days: int
    feed_provenance_order: Sequence[str]


@dataclass(frozen=True)
class StockSnapshotContext:
    """Bundled read-only inputs for rendering the stock snapshot Markdown table."""

    quote: dict[str, Any] | None
    positioning: dict[str, str]
    sentiment: dict[str, Any]
    sec_xbrl: dict[str, Any] | None
    rel_val: dict[str, Any]
    fund_health: dict[str, Any]
    exec_m: dict[str, Any]
    earnings_info: dict[str, Any]
    opt_flow: dict[str, str]
    consensus: dict[str, Any]
    tauric_options: dict[str, Any] | None
    factor_beta: dict[str, Any] | None
    tauric_analyst: dict[str, Any] | None
    tauric_digest: dict[str, Any] | None
    spot_px: float | None
    mkt_date: dt.date
    headline_sent: dict[str, Any]
    own_val: dict[str, Any] | None = None
    insider_signals: dict[str, Any] | None = None
    profile: dict[str, Any] | None = None
    earnings_diag: dict[str, Any] | None = None
    eps_pe_quadrant: dict[str, Any] | None = None


def _build_stock_price_and_fundamental_rows(
    ctx: StockSnapshotContext,
    ov_tag: Any,
    deps: StockRenderDeps,
) -> list[tuple[str, str]]:
    _fmt_usd_short = deps.fmt_usd_short
    _fmt_signed_usd = deps.fmt_signed_usd
    _parse_float = deps.parse_float
    compute_ev_sales = deps.compute_ev_sales

    rows: list[tuple[str, str]] = []
    quote = ctx.quote
    positioning = ctx.positioning
    sec_xbrl = ctx.sec_xbrl
    rel_val = ctx.rel_val
    fund_health = ctx.fund_health

    if quote:
        px_str = f"**${quote['price']:.2f}**"
        if quote.get("change_pct") is not None:
            pct = quote["change_pct"]
            sign = "+" if pct >= 0 else ""
            if quote.get("change") is not None:
                chg = quote["change"]
                chg_sign = "+" if chg >= 0 else ""
                px_str += f" (**{sign}{pct:.2f}%** / {chg_sign}${chg:.2f})"
            else:
                px_str += f" (**{sign}{pct:.2f}%**)"
        if quote.get("day_low") and quote.get("day_high"):
            px_str += f" · Day ${quote['day_low']:.2f} – ${quote['day_high']:.2f}"
        rows.append(("Last Price", px_str))
    elif positioning.get("Price"):
        px_str = f"**${positioning['Price']}**"
        if positioning.get("Change"):
            px_str += f" (**{positioning['Change']}**)"
        rows.append(("Last Price", px_str))

    # Institutional Valuation & EV
    val_parts: list[str] = []
    if positioning.get("Market Cap"):
        val_parts.append(f"Mkt Cap **${positioning['Market Cap']}**")
    if positioning.get("Enterprise Value"):
        val_parts.append(f"EV **${positioning['Enterprise Value']}**")
    if positioning.get("Sales"):
        val_parts.append(f"TTM Sales ${positioning['Sales']}")
    elif isinstance(sec_xbrl, dict) and sec_xbrl.get("revenue_ann") and not sec_xbrl.get("fpi_annual_lag"):
        val_parts.append(f"Ann. Sales ~{_fmt_usd_short(sec_xbrl['revenue_ann'])} _(XBRL)_")
    ev_sales = compute_ev_sales(positioning)
    if ev_sales:
        val_parts.append(f"EV/Sales **{ev_sales}**{ov_tag('ev_sales')}")
    elif rel_val.get("subj_evs") is not None and rel_val.get("subj_evs_basis") != "EV/Sales":
        val_parts.append(f"EV/Ann.Sales **{rel_val['subj_evs']:.1f}x** _(XBRL)_{ov_tag('ev_sales')}")
    if positioning.get("Forward P/E"):
        val_parts.append(f"Fwd P/E **{positioning['Forward P/E']}x**{ov_tag('fwd_pe')}")
    elif rel_val.get("subj_fpe") is not None:
        val_parts.append(f"Fwd P/E **{rel_val['subj_fpe']:.2f}x** _(Tauric EPS)_{ov_tag('fwd_pe')}")
    if positioning.get("P/FCF"):
        val_parts.append(f"P/FCF {positioning['P/FCF']}x")
    if positioning.get("P/S"):
        val_parts.append(f"P/S {positioning['P/S']}x")
    if positioning.get("P/B"):
        val_parts.append(f"P/B {positioning['P/B']}x{ov_tag('pb')}")
    quad = ctx.eps_pe_quadrant or {}
    if quad.get("status") == "OK":
        val_parts.append(
            f"63D EPS/PE: **`{quad['quadrant']}`** "
            f"(EPS {quad['delta_eps_pct']:+.1f}% · P/E {quad['delta_pe_pct']:+.1f}% · Px {quad['delta_price_pct']:+.1f}%)"
        )
    elif quad.get("status") == "FY_ROLLOVER_GUARD":
        val_parts.append(
            f"63D EPS/PE: ⚠️ **`FY ROLLOVER GUARD`** "
            f"(EPS step {quad.get('rollover_eps_step_pct', 0.0):+.1f}% on {quad.get('rollover_date', '')} — suppressed)"
        )
    elif quad.get("status") == "BUILDING_HISTORY" and (quad.get("sessions_available") or 0) > 0:
        val_parts.append(
            f"63D EPS/PE: _building ({quad['sessions_available']}/{quad['sessions_required']}d)_"
        )
    if val_parts:
        rows.append(("Valuation & EV", " · ".join(val_parts)))

    # Growth, Margins & Cash-Burn Health
    gm_parts: list[str] = []
    if positioning.get("Sales Q/Q"):
        gm_parts.append(f"Sales Q/Q **{positioning['Sales Q/Q']}**")
    if positioning.get("EPS next Y"):
        raw_eps = positioning["EPS next Y"]
        eps_num = None if "%" in raw_eps else _parse_float(raw_eps)
        eps_disp = _fmt_signed_usd(eps_num) if eps_num is not None else raw_eps
        eps_yoy = f" (YoY {positioning['EPS next Y %']})" if positioning.get("EPS next Y %") else ""
        gm_parts.append(f"EPS Next Y **{eps_disp}**{eps_yoy}")
    elif positioning.get("EPS next Y %"):
        gm_parts.append(f"EPS Next Y YoY **{positioning['EPS next Y %']}**")
    margin_bits = [
        f"{lbl} **{positioning[k]}**"
        for lbl, k in (("GM", "Gross Margin"), ("OM", "Oper. Margin"), ("PM", "Profit Margin"))
        if positioning.get(k)
    ]
    if margin_bits:
        gm_parts.append(" / ".join(margin_bits))
    if positioning.get("Current Ratio"):
        cr = f"Curr Ratio **{positioning['Current Ratio']}**"
        if positioning.get("Quick Ratio"):
            cr += f" (Quick {positioning['Quick Ratio']})"
        gm_parts.append(cr)
    if gm_parts:
        rows.append(("Growth & Margins", " · ".join(gm_parts)))

    # Balance Sheet, Liquidity & Share Count (with Up-C / multi-class & financials guards)
    bs_parts: list[str] = []
    if fund_health["multi_class_mismatch"] and positioning.get("Cash/sh"):
        imp_mc = _fmt_usd_short(fund_health["implied_mkt_cap"]) if fund_health.get("implied_mkt_cap") else "?"
        bs_parts.append(
            f"Cash/sh **${positioning['Cash/sh']}** _(multi-class/Up-C: Out {positioning.get('Shs Outstand', '?')} implies {imp_mc} vs Mkt Cap ${positioning.get('Market Cap', '?')} — cash/sh not scaled)_"
        )
    elif fund_health["est_cash"] is not None:
        bs_parts.append(f"Est. Cash **~{_fmt_usd_short(fund_health['est_cash'])}** (${positioning['Cash/sh']}/sh)")
    elif positioning.get("Cash/sh"):
        bs_parts.append(f"Cash/sh **${positioning['Cash/sh']}**")
    net_debt = fund_health["net_debt"]
    if net_debt is not None:
        if fund_health["is_financials"]:
            bs_parts.append(
                f"EV − Mkt Cap **~{_fmt_usd_short(abs(net_debt))}** _(financials/warehouse lines — evaluate via P/B & corporate debt)_"
            )
        else:
            label_nd = "Implied Net Debt" if net_debt >= 0 else "Implied Net Cash"
            bs_parts.append(f"{label_nd} **~{_fmt_usd_short(abs(net_debt))}**")
    if positioning.get("Debt/Eq"):
        bs_parts.append(f"Debt/Eq **{positioning['Debt/Eq']}**")
    if positioning.get("Shs Outstand"):
        sh_str = f"Out {positioning['Shs Outstand']}"
        if positioning.get("Shs Float"):
            sh_str += f" (Float {positioning['Shs Float']})"
        bs_parts.append(sh_str)
    if bs_parts:
        rows.append(("Balance Sheet & Dilution", " · ".join(bs_parts)))

    return rows


def _build_stock_xbrl_rows(ctx: StockSnapshotContext, deps: StockRenderDeps) -> list[tuple[str, str]]:
    """Render audited SEC EDGAR XBRL cash quality, backlog/RPO, prepayment & trajectory rows."""
    _fmt_usd_short = deps.fmt_usd_short
    sec_xbrl = ctx.sec_xbrl
    if not (isinstance(sec_xbrl, dict) and sec_xbrl.get("as_of")):
        return []
    profile = ctx.profile or {}
    fund_health = ctx.fund_health
    rows: list[tuple[str, str]] = []

    xb_parts: list[str] = []
    p_lbl = f"{sec_xbrl.get('form', 'XBRL')} {sec_xbrl.get('period_label', '')} {sec_xbrl['as_of']}".strip()
    if sec_xbrl.get("fpi_annual_lag"):
        xb_parts.append(f"_{p_lbl}_ ⚠️ _(FPI annual lag)_")
    else:
        xb_parts.append(f"_{p_lbl}_")
    if sec_xbrl.get("cash") is not None:
        xb_parts.append(f"Cash **{_fmt_usd_short(sec_xbrl['cash'])}**")
    if sec_xbrl.get("total_debt") is not None:
        if fund_health["is_financials"]:
            xb_parts.append(f"Corp LT Debt **{_fmt_usd_short(sec_xbrl['total_debt'])}**")
        else:
            nd_x = sec_xbrl.get("net_debt")
            nd_bit = ""
            if nd_x is not None:
                nd_lbl = "Net Debt" if nd_x >= 0 else "Net Cash"
                nd_bit = f" ({nd_lbl} **{_fmt_usd_short(abs(nd_x))}**)"
            xb_parts.append(f"Debt **{_fmt_usd_short(sec_xbrl['total_debt'])}**{nd_bit}")
    if sec_xbrl.get("rpo") is not None and sec_xbrl["rpo"] > 0:
        xb_parts.append(f"RPO Backlog **{_fmt_usd_short(sec_xbrl['rpo'])}**")
    if sec_xbrl.get("customer_prepay") is not None and sec_xbrl["customer_prepay"] > 0:
        xb_parts.append(f"Cust. Prepay **{_fmt_usd_short(sec_xbrl['customer_prepay'])}**")
    if sec_xbrl.get("lease_liab") is not None and sec_xbrl["lease_liab"] >= 25e6:
        xb_parts.append(f"Lease Oblig {_fmt_usd_short(sec_xbrl['lease_liab'])}")
    if (
        profile.get("theme") == "ai_semis"
        and sec_xbrl.get("inventory") is not None
        and sec_xbrl["inventory"] > 0
    ):
        inv_s = f"Inventory **{_fmt_usd_short(sec_xbrl['inventory'])}**"
        fg_pct = sec_xbrl.get("inv_fg_pct")
        if fg_pct is not None:
            rw_pct = max(0.0, 100.0 - fg_pct)
            inv_s += f" (FG {fg_pct:.1f}% · Raw+WIP {rw_pct:.1f}%)"
        xb_parts.append(inv_s)
    if sec_xbrl.get("ocf") is not None:
        ocf_sign = "+" if sec_xbrl["ocf"] >= 0 else "-"
        ocf_s = f"OCF **{ocf_sign}{_fmt_usd_short(abs(sec_xbrl['ocf']))}**"
        if sec_xbrl.get("cash_conversion_pct") is not None and (sec_xbrl.get("net_income") or 0) >= 10e6:
            cc_w = " ⚠️" if sec_xbrl["cash_conversion_pct"] < 60.0 else ""
            ocf_s += f" (OCF/NI **{sec_xbrl['cash_conversion_pct']:.0f}%**{cc_w})"
        xb_parts.append(ocf_s)
    if sec_xbrl.get("capex") is not None and sec_xbrl["capex"] > 0:
        cx_s = f"CapEx **{_fmt_usd_short(sec_xbrl['capex'])}**"
        if sec_xbrl.get("capex_intensity_pct") is not None:
            cx_s += f" ({sec_xbrl['capex_intensity_pct']:.0f}% rev)"
        xb_parts.append(cx_s)
    if sec_xbrl.get("fcf") is not None:
        f_sign = "+" if sec_xbrl["fcf"] >= 0 else "-"
        fcf_s = f"FCF **{f_sign}{_fmt_usd_short(abs(sec_xbrl['fcf']))}**"
        if sec_xbrl.get("fcf_margin_pct") is not None:
            fcf_s += f" ({sec_xbrl['fcf_margin_pct']:+.1f}% mgn)"
        if sec_xbrl.get("cash_runway_q") is not None and not sec_xbrl.get("fpi_annual_lag"):
            fcf_s += f" · Runway **{sec_xbrl['cash_runway_q']:.1f}Q**"
        xb_parts.append(fcf_s)
    elif sec_xbrl.get("investing_cf") is not None:
        ic_sign = "+" if sec_xbrl["investing_cf"] >= 0 else "-"
        xb_parts.append(f"Inv. CF {ic_sign}{_fmt_usd_short(abs(sec_xbrl['investing_cf']))}")
    if len(xb_parts) >= 2:
        rows.append(("Audited XBRL & Cash Quality", " · ".join(xb_parts)))

    traj_parts: list[str] = []
    if sec_xbrl.get("fpi_annual_lag"):
        traj_parts.append("_(20-F annual)_")
    if sec_xbrl.get("rev_yoy_pct") is not None:
        traj_parts.append(f"Rev YoY **{sec_xbrl['rev_yoy_pct']:+.1f}%**")
    if sec_xbrl.get("rpo_yoy_pct") is not None:
        rpo_s = f"RPO YoY **{sec_xbrl['rpo_yoy_pct']:+.1f}%**"
        if sec_xbrl.get("rpo_qoq_pct") is not None:
            rpo_s += f" (QoQ {sec_xbrl['rpo_qoq_pct']:+.1f}%)"
        traj_parts.append(rpo_s)
    elif sec_xbrl.get("rpo_qoq_pct") is not None:
        traj_parts.append(f"RPO QoQ **{sec_xbrl['rpo_qoq_pct']:+.1f}%**")
    inv_yoy = sec_xbrl.get("inv_yoy_pct")
    inv_qoq = sec_xbrl.get("inv_qoq_pct")
    if profile.get("theme") == "ai_semis" and (inv_yoy is not None or inv_qoq is not None):
        rev_yoy = sec_xbrl.get("rev_yoy_pct")
        fg_pct = sec_xbrl.get("inv_fg_pct")
        inv_warn = (
            " ⚠️"
            if (
                inv_yoy is not None
                and rev_yoy is not None
                and inv_yoy > rev_yoy + 20.0
                and (fg_pct is None or fg_pct >= 35.0)
            )
            else ""
        )
        if inv_yoy is not None:
            inv_t = f"Inv YoY **{inv_yoy:+.1f}%**{inv_warn}"
            if inv_qoq is not None:
                inv_t += f" (QoQ {inv_qoq:+.1f}%)"
            traj_parts.append(inv_t)
        else:
            traj_parts.append(f"Inv QoQ **{inv_qoq:+.1f}%**")
    if sec_xbrl.get("gm_yoy_bps") is not None:
        traj_parts.append(f"GM YoY **{sec_xbrl['gm_yoy_bps']:+d} bp**")
    if sec_xbrl.get("shares_yoy_pct") is not None:
        dil_w = " ⚠️" if sec_xbrl["shares_yoy_pct"] >= 10.0 else ""
        traj_parts.append(f"Shares YoY **{sec_xbrl['shares_yoy_pct']:+.1f}%**{dil_w}")
    if sec_xbrl.get("cash_conversion_yoy_pp") is not None:
        traj_parts.append(f"OCF/NI YoY **{sec_xbrl['cash_conversion_yoy_pp']:+.1f} pp**")
    if sec_xbrl.get("capex_intensity_yoy_pp") is not None:
        traj_parts.append(f"CapEx/Rev YoY **{sec_xbrl['capex_intensity_yoy_pp']:+.1f} pp**")
    has_real_traj = any(
        sec_xbrl.get(k) is not None
        for k in (
            "rev_yoy_pct",
            "rpo_yoy_pct",
            "rpo_qoq_pct",
            "gm_yoy_bps",
            "shares_yoy_pct",
            "cash_conversion_yoy_pp",
            "capex_intensity_yoy_pp",
        )
    ) or (
        profile.get("theme") == "ai_semis"
        and (sec_xbrl.get("inv_yoy_pct") is not None or sec_xbrl.get("inv_qoq_pct") is not None)
    )
    if has_real_traj:
        rows.append(("XBRL Multi-Q Trajectory", " · ".join(traj_parts)))
    return rows


def _build_stock_technicals_and_exec_rows(ctx: StockSnapshotContext) -> list[tuple[str, str]]:
    positioning = ctx.positioning
    fund_health = ctx.fund_health
    exec_m = ctx.exec_m
    earnings_info = ctx.earnings_info
    consensus = ctx.consensus
    rows: list[tuple[str, str]] = []

    # Technicals, Drawdown & Performance
    tech_parts: list[str] = []
    if fund_health["hi_52w_px"] is not None:
        hi_pct = f" ({fund_health['hi_52w_pct']})" if fund_health["hi_52w_pct"] else ""
        tech_parts.append(f"52W High **${fund_health['hi_52w_px']:.2f}**{hi_pct}")
    elif positioning.get("52W High"):
        tech_parts.append(f"52W High **${positioning['52W High']}**")
    if fund_health["lo_52w_px"] is not None:
        lo_pct = f" ({fund_health['lo_52w_pct']})" if fund_health["lo_52w_pct"] else ""
        tech_parts.append(f"52W Low ${fund_health['lo_52w_px']:.2f}{lo_pct}")
    elif positioning.get("52W Low"):
        tech_parts.append(f"52W Low ${positioning['52W Low']}")
    if fund_health["range_52w_pos_pct"] is not None:
        tech_parts.append(f"52W Pos **{fund_health['range_52w_pos_pct']:.0f}%**")
    sma_bits = [f"{k} {positioning[k]}" for k in ("SMA20", "SMA50", "SMA200") if positioning.get(k)]
    if sma_bits:
        tech_parts.append("vs " + " / ".join(sma_bits))
    perf_bits = [
        f"{lbl} **{positioning[k]}**"
        for lbl, k in (("1W", "Perf Week"), ("1M", "Perf Month"), ("YTD", "Perf YTD"))
        if positioning.get(k)
    ]
    if perf_bits:
        tech_parts.append("Perf " + " · ".join(perf_bits))
    if tech_parts:
        rows.append(("Technicals & Perf", " · ".join(tech_parts)))

    # Execution & Risk Sizing (Exact DMA Triggers & Cliffs, 1-Sigma Weekly Move, C2C/Parkinson RV & VRP)
    exec_parts: list[str] = []
    dma_lvls = [
        f"{lbl} **${exec_m[k]:.2f}**"
        for lbl, k in (("20D", "dma20"), ("50D", "dma50"), ("200D", "dma200"))
        if exec_m.get(k) is not None
    ]
    if dma_lvls:
        src_tag = f" _{exec_m['dma_source']}_" if exec_m.get("dma_source") == "OHLCV" else ""
        exec_parts.append(f"Triggers{src_tag}: " + " / ".join(dma_lvls))
    if exec_m.get("cliff_support"):
        exec_parts.append("⚠️ Support Cliff: " + ", ".join(exec_m["cliff_support"]))
    if exec_m.get("cliff_breach"):
        exec_parts.append("⚠️ Fresh Breach: " + ", ".join(exec_m["cliff_breach"]))
    if exec_m.get("wk_move_usd") is not None and exec_m.get("wk_move_pct") is not None:
        basis = exec_m.get("wk_move_basis", "IV")
        ev_note = " ⚠️ _(earnings <14d — event gap risk)_" if exec_m.get("earnings_inside_window") else ""
        exec_parts.append(f"1σ 1W Move **±${exec_m['wk_move_usd']:.2f}** (±{exec_m['wk_move_pct']:.1f}%, {basis}){ev_note}")
    if exec_m.get("atr_14") is not None:
        atr_s = f"ATR(14) ${exec_m['atr_14']:.2f}"
        if exec_m.get("dist_dma50_atr") is not None:
            atr_s += f" ({exec_m['dist_dma50_atr']:+.1f} ATR vs 50D)"
        exec_parts.append(atr_s)
    if exec_m.get("rv_1m") is not None:
        rv_lbl = "C2C 21D RV" if exec_m.get("rv_source") == "C2C 21D" else "Est. 1M RV"
        gap_s = f" (Gap share {exec_m['gap_vol_ratio']:.2f}x)" if exec_m.get("gap_vol_ratio") is not None else ""
        vrp_str = (
            f" · VRP **{exec_m['vrp']:+.1f}%** ({exec_m['iv_read']})"
            if exec_m.get("vrp") is not None
            else ""
        )
        exec_parts.append(f"{rv_lbl} **{exec_m['rv_1m']:.1f}%**{gap_s}{vrp_str}")
    if exec_parts:
        rows.append(("Execution & Risk Sizing", " · ".join(exec_parts)))

    if earnings_info.get("label"):
        rows.append(("Earnings Calendar", earnings_info["label"]))

    if positioning.get("Short Float") or positioning.get("Short Interest"):
        si_parts = []
        if positioning.get("Short Float"):
            si_parts.append(f"**{positioning['Short Float']}** of float")
        if positioning.get("Short Interest"):
            si_parts.append(f"{positioning['Short Interest']} shares")
        if positioning.get("Short Ratio"):
            si_parts.append(f"{positioning['Short Ratio']} days to cover")
        if consensus.get("si_delta_pts") is not None:
            si_parts.append(f"SI {consensus['ref_label']} **{consensus['si_delta_pts']:+.2f} pts**")
        rows.append(("Short Interest", " · ".join(si_parts)))

    if positioning.get("Inst Own") or positioning.get("Insider Own"):
        own_parts = []
        if positioning.get("Inst Own"):
            own_parts.append(f"Institutional **{positioning['Inst Own']}**")
        if positioning.get("Insider Own"):
            own_parts.append(f"Insider **{positioning['Insider Own']}**")
        rows.append(("Ownership", " · ".join(own_parts)))

    return rows


def _build_stock_options_and_tape_rows(
    ctx: StockSnapshotContext,
    deps: StockRenderDeps,
) -> list[tuple[str, str]]:
    _parse_float = deps.parse_float
    opt_flow = ctx.opt_flow
    exec_m = ctx.exec_m
    tauric_options = ctx.tauric_options
    positioning = ctx.positioning
    factor_beta = ctx.factor_beta
    rows: list[tuple[str, str]] = []

    if opt_flow.get("opt_volume"):
        opt_dt_s = opt_flow.get("opt_date_iso") or opt_flow.get("opt_date", "latest")
        stale_s = f" ⚠️ _stale {opt_flow['opt_age_days']}d_" if opt_flow.get("opt_stale") == "true" else ""
        flow_str = f"**{opt_flow['opt_volume']}** contracts ({opt_dt_s}{stale_s})"
        if opt_flow.get("pc_vol_ratio"):
            thin_opt = " ⚠️ _(thin options tape <1k)_" if opt_flow.get("opt_illiquid") == "true" else ""
            flow_str += f" · Put/Call Vol **{opt_flow['pc_vol_ratio']}**{thin_opt}"
        rows.append(("Options Flow", flow_str))

    e_diag = ctx.earnings_diag or {}
    post_asym = e_diag.get("post_asymmetry") if isinstance(e_diag.get("post_asymmetry"), dict) else {}
    if opt_flow.get("total_oi") or opt_flow.get("iv_30d") or tauric_options or post_asym.get("available"):
        oi_parts = []
        if opt_flow.get("total_oi"):
            oi_str = f"OI **{opt_flow['total_oi']}**"
            if opt_flow.get("avg_oi_30d"):
                ratio_s = f", {opt_flow['oi_vs_30d_ratio']}x" if opt_flow.get("oi_vs_30d_ratio") else ""
                oi_str += f" (30d avg {opt_flow['avg_oi_30d']}{ratio_s})"
            oi_parts.append(oi_str)
        if opt_flow.get("pc_oi_ratio"):
            oi_parts.append(f"P/C OI **{opt_flow['pc_oi_ratio']}**")
        if opt_flow.get("iv_30d"):
            iv_str = f"30d IV **{opt_flow['iv_30d']}**"
            if opt_flow.get("iv_rank"):
                iv_r_val = _parse_float(opt_flow["iv_rank"])
                iv_30_val = _parse_float(opt_flow["iv_30d"])
                zero_warn = " _(verify 52W low vs. feed reset)_" if (iv_r_val == 0.0 and iv_30_val is not None and iv_30_val >= 35.0) else ""
                iv_str += f" (IV Rank **{opt_flow['iv_rank']}**){zero_warn}"
            oi_parts.append(iv_str)
        elif exec_m.get("iv_30d") is not None:
            oi_parts.append(f"30d IV **{exec_m['iv_30d']:.1f}%** _(Tauric ATM)_")
        if tauric_options:
            w_bits: list[str] = []
            if tauric_options.get("call_wall") is not None:
                w_bits.append(f"Call Wall **${tauric_options['call_wall']:g}**")
            if tauric_options.get("put_wall") is not None:
                w_bits.append(f"Put Wall **${tauric_options['put_wall']:g}**")
            if tauric_options.get("max_pain") is not None:
                w_bits.append(f"Max Pain **${tauric_options['max_pain']:g}** ({tauric_options.get('nearest_expiry', '')})")
            if w_bits:
                oi_parts.append(" / ".join(w_bits) + " _(Tauric OI)_")
            g_bits: list[str] = []
            if tauric_options.get("skew_25d_pts") is not None:
                sk = tauric_options["skew_25d_pts"]
                sk_lbl = "call-squeeze bid" if sk <= -3.0 else ("crash-put skew" if sk >= 6.0 else "balanced")
                g_bits.append(f"25Δ Skew **{sk:+.1f} pts** ({sk_lbl})")
            if tauric_options.get("oi_gex_m") is not None:
                g_bits.append(f"Unsigned OI-GEX **${tauric_options['oi_gex_m']:.1f}M/1%**")
            if tauric_options.get("iv_term_ratio") is not None:
                tr = tauric_options["iv_term_ratio"]
                tr_lbl = "backwardation" if tr >= 1.10 else ("contango" if tr <= 0.95 else "flat")
                g_bits.append(f"IV Term **{tr:.2f}x** ({tr_lbl})")
            if tauric_options.get("front_straddle_pct") is not None:
                dte_bit = f" ({tauric_options['front_dte']}DTE)" if tauric_options.get("front_dte") is not None else ""
                ba_bit = ""
                if tauric_options.get("front_atm_ba_pct") is not None:
                    ba_w = " ⚠️" if tauric_options["front_atm_ba_pct"] >= 12.0 else ""
                    ba_bit = f", spread {tauric_options['front_atm_ba_pct']:.1f}%{ba_w}"
                s_txt = f"Front Straddle **±{tauric_options['front_straddle_pct']:.1f}%**{dte_bit}{ba_bit}"
                live_st = e_diag.get("live_stripped") if isinstance(e_diag.get("live_stripped"), dict) else {}
                if e_diag.get("pre_earnings_active") and live_st:
                    if live_st.get("baseline_dominates"):
                        s_txt += " → Var-Stripped Earnings: _baseline RV dominates (expiry too wide)_"
                    elif live_st.get("earnings_implied_pct") is not None:
                        sh = live_st.get("event_variance_share_pct")
                        sh_bit = f", {sh:.0f}% event var" if sh is not None else ""
                        s_txt += f" → Var-Stripped Earnings **±{live_st['earnings_implied_pct']:.1f}%**{sh_bit}"
                g_bits.append(s_txt)
            if tauric_options.get("pin_notes"):
                g_bits.append("Pin: " + ", ".join(tauric_options["pin_notes"]))
            if g_bits:
                oi_parts.append(" · ".join(g_bits))
        if post_asym.get("available"):
            basis_lbl = (
                "var-stripped"
                if post_asym.get("basis") in ("variance_stripped", "single_session_straddle")
                else "raw straddle"
            )
            oi_parts.append(
                f"Post-Earnings Realized/Implied: **{post_asym['realized_1d_pct']:+.1f}%** vs "
                f"**±{post_asym['effective_implied_pct']:.1f}%** ({basis_lbl}, "
                f"**{post_asym['realized_to_implied_ratio']:.2f}x** — **`{post_asym['verdict']}`**)"
            )
        rows.append(("Options OI & IV", " · ".join(oi_parts)))

    if positioning.get("RSI (14)") or positioning.get("Rel Volume") or exec_m.get("rel_vol") is not None or factor_beta:
        tape_parts = []
        if positioning.get("RSI (14)"):
            tape_parts.append(f"RSI(14) **{positioning['RSI (14)']}**")
        if positioning.get("Rel Volume") or exec_m.get("rel_vol") is not None:
            rv_raw = positioning.get("Rel Volume") or f"{exec_m['rel_vol']:.2f}"
            rv = f"Rel Vol **{rv_raw}x**"
            if positioning.get("Avg Volume"):
                rv += f" (Avg {positioning['Avg Volume']})"
            if exec_m.get("thin_tape"):
                rv += " ⚠️ _(thin tape <0.65x)_"
            elif exec_m.get("tape_regime") in ("light_session_megacap", "light_tape"):
                dv_est = exec_m.get("est_dollar_vol")
                if dv_est is not None and dv_est >= 1e9:
                    rv += f" _(light session vol, ~${dv_est / 1e9:.1f}B/d)_"
                elif dv_est is not None and dv_est > 0:
                    rv += f" _(light session vol, ~${dv_est / 1e6:.0f}M/d)_"
                else:
                    rv += " _(light session vol)_"
            tape_parts.append(rv)
        if isinstance(factor_beta, dict) and factor_beta.get("primary"):
            fb_bits: list[str] = []
            th_etf = factor_beta.get("theme_etf") or ""
            if factor_beta.get("theme"):
                th = factor_beta["theme"]
                fb_bits.append(f"60D β_{th_etf} **{th['beta']:.2f}** (R² {th['r2_pct']:.0f}%)")
            if factor_beta.get("spy"):
                sp = factor_beta["spy"]
                fb_bits.append(f"β_SPY **{sp['beta']:.2f}** (R² {sp['r2_pct']:.0f}%)")
            p_reg = factor_beta["primary"]
            if p_reg.get("idio_z_1d") is not None:
                p_etf = factor_beta.get("primary_etf") or "SPY"
                i5_bit = f" / 5D {p_reg['idio_5d_pct']:+.1f}%" if p_reg.get("idio_5d_pct") is not None else ""
                fb_bits.append(f"Idio 1D **{p_reg['idio_1d_pct']:+.1f}%** ({p_reg['idio_z_1d']:+.1f}σ vs `{p_etf}`{i5_bit})")
            if fb_bits:
                tape_parts.append(" · ".join(fb_bits))
            if positioning.get("Beta"):
                tape_parts.append(f"Finviz β {positioning['Beta']}")
        elif positioning.get("Beta"):
            tape_parts.append(f"Beta {positioning['Beta']}")
        rows.append(("Tape / Momentum", " · ".join(tape_parts)))

    return rows


def _build_stock_consensus_and_sentiment_rows(
    ctx: StockSnapshotContext,
    deps: StockRenderDeps,
) -> list[tuple[str, str]]:
    _fmt_usd_short = deps.fmt_usd_short
    _fmt_signed_usd = deps.fmt_signed_usd
    check_mspr_staleness = deps.check_mspr_staleness

    exec_m = ctx.exec_m
    consensus = ctx.consensus
    sentiment = ctx.sentiment
    tauric_analyst = ctx.tauric_analyst
    positioning = ctx.positioning
    spot_px = ctx.spot_px
    mkt_date = ctx.mkt_date
    headline_sent = ctx.headline_sent
    tauric_digest = ctx.tauric_digest
    rows: list[tuple[str, str]] = []

    upside_s = (
        f" (**{exec_m['target_upside_pct']:+.1f}%**)"
        if exec_m.get("target_upside_pct") is not None
        else ""
    )
    tgt_drift_s = ""
    if consensus.get("tgt_delta_usd") is not None:
        d_sign = "+" if consensus["tgt_delta_usd"] >= 0 else "-"
        pct_bit = f" ({consensus['tgt_delta_pct']:+.1f}%)" if consensus.get("tgt_delta_pct") is not None else ""
        tgt_drift_s = f"Target {consensus['ref_label']} **{d_sign}${abs(consensus['tgt_delta_usd']):.2f}**{pct_bit}"

    rev_parts: list[str] = []
    revs_map = consensus.get("revisions") or {}
    for h_k, h_lbl in (("1m", "1M"), ("3m", "3M")):
        r_d = revs_map.get(h_k)
        if not isinstance(r_d, dict):
            continue
        rb: list[str] = []
        if r_d.get("tgt_pct") is not None:
            rb.append(f"Tgt **{r_d['tgt_pct']:+.1f}%**")
        if r_d.get("fwd_eps_pct") is not None:
            rb.append(f"Fwd EPS **{r_d['fwd_eps_pct']:+.1f}%**")
        elif r_d.get("eps_turnaround"):
            rb.append("Fwd EPS **turnaround+**")
        if rb:
            rev_parts.append(f"{h_lbl} Rev: {' / '.join(rb)}")
    rev_drift_s = " · ".join(rev_parts)

    analyst = sentiment.get("analyst")
    if tauric_analyst:
        a_parts: list[str] = []
        sb, b, h = tauric_analyst["strong_buy"], tauric_analyst["buy"], tauric_analyst["hold"]
        s, ss = tauric_analyst["sell"], tauric_analyst["strong_sell"]
        buys, sells = sb + b, s + ss
        rec = tauric_analyst.get("recommendation") or ""
        num_a = tauric_analyst.get("num_analysts")
        if (buys + h + sells) > 0:
            meta_bits: list[str] = []
            if num_a:
                meta_bits.append(f"{num_a} analysts")
            if rec:
                meta_bits.append(f"`{rec.upper()}`")
            meta_s = f" ({' · '.join(meta_bits)})" if meta_bits else ""
            a_parts.append(f"**{buys} Buy** ({sb} SB / {b} B) / {h} Hold / {sells} Sell{meta_s}")
        elif rec:
            n_s = f" ({num_a} analysts)" if num_a else ""
            a_parts.append(f"Consensus **`{rec.upper()}`**{n_s}")

        t_mean = tauric_analyst.get("target_mean")
        if t_mean is not None:
            t_up = f" (**{((t_mean / spot_px) - 1.0) * 100.0:+.1f}%**)" if (spot_px and spot_px > 0) else ""
            disp_bits: list[str] = []
            if tauric_analyst.get("target_median") is not None:
                disp_bits.append(f"Med ${tauric_analyst['target_median']:.2f}")
            if tauric_analyst.get("target_low") is not None and tauric_analyst.get("target_high") is not None:
                disp_bits.append(f"Range ${tauric_analyst['target_low']:.2f}–${tauric_analyst['target_high']:.2f}")
            disp_s = f" ({' · '.join(disp_bits)})" if disp_bits else ""
            div_s = (
                f" _(Finviz tgt ${consensus['finviz_target']:.2f}, Δ{consensus['divergence_pct']:+.1f}%)_"
                if (consensus.get("has_divergence") and consensus.get("finviz_target") is not None)
                else ""
            )
            a_parts.append(f"Mean Target **${t_mean:.2f}**{t_up}{disp_s}{div_s}")
        elif positioning.get("Target Price"):
            a_parts.append(f"Mean Target **${positioning['Target Price']}**{upside_s}")

        if tgt_drift_s:
            a_parts.append(tgt_drift_s)
        if rev_drift_s:
            a_parts.append(rev_drift_s)
        f_eps, t_eps = tauric_analyst.get("forward_eps"), tauric_analyst.get("trailing_eps")
        if f_eps is not None:
            eps_s = f"Fwd EPS **{_fmt_signed_usd(f_eps)}**"
            if t_eps is not None:
                eps_s += f" (TTM {_fmt_signed_usd(t_eps)})"
            a_parts.append(eps_s)
        elif t_eps is not None:
            a_parts.append(f"TTM EPS **{_fmt_signed_usd(t_eps)}**")
        if a_parts:
            rows.append(("Analyst Consensus", " · ".join(a_parts) + " _(Tauric)_"))
    elif analyst:
        buys = analyst["strong_buy"] + analyst["buy"]
        sells = analyst["sell"] + analyst["strong_sell"]
        a_str = f"**{buys} Buy** / {analyst['hold']} Hold / {sells} Sell ({analyst['period']})"
        if positioning.get("Target Price"):
            a_str += f" · Mean Target **${positioning['Target Price']}**{upside_s}"
        if tgt_drift_s:
            a_str += f" · {tgt_drift_s}"
        if rev_drift_s:
            a_str += f" · {rev_drift_s}"
        rows.append(("Analyst Consensus", a_str))
    elif positioning.get("Target Price"):
        t_str = f"Mean Target **${positioning['Target Price']}**{upside_s}"
        if tgt_drift_s:
            t_str += f" · {tgt_drift_s}"
        if rev_drift_s:
            t_str += f" · {rev_drift_s}"
        rows.append(("Analyst Target", t_str))

    ins_90 = ctx.insider_signals or {}
    f4_90_sales = int(ins_90.get("sale_filings_90d") or 0)
    f4_90_buys = len(ins_90.get("buy_insiders_90d") or [])
    f4_90_str = ""
    if f4_90_sales > 0 or f4_90_buys > 0:
        d90_cnt = len(ins_90.get("discretionary_sellers_90d") or [])
        s90_bits: list[str] = [f"{d90_cnt} discr"]
        if (ins_90.get("total_sale_usd_90d") or 0) > 0:
            s90_bits.append(f"~{_fmt_usd_short(ins_90['total_sale_usd_90d'])}")
        if ins_90.get("sale_pct_of_float_90d") is not None:
            s90_bits.append(f"{ins_90['sale_pct_of_float_90d']:.2f}% float")
        if ins_90.get("max_seller_pct_sold_90d") is not None:
            s90_bits.append(f"max {ins_90['max_seller_pct_sold_90d']:.0f}% of stake")
        sale_lbl = f"{f4_90_sales} sale{'s' if f4_90_sales != 1 else ''}" + (f" ({', '.join(s90_bits)})" if f4_90_sales > 0 else "")
        buy_lbl = f"{f4_90_buys} buyer{'s' if f4_90_buys != 1 else ''}"
        f4_90_str = f"90D Form 4: {sale_lbl} / {buy_lbl}"

    insider = sentiment.get("insider")
    if insider:
        is_stale = bool(insider.get("stale"))
        if not is_stale and insider.get("period"):
            is_stale, _ = check_mspr_staleness(insider["period"], mkt_date)
        stale_tag = " _(stale >60d)_" if is_stale else ""
        caveat = " _(incl. gifts/exchanges/10b5-1)_" if abs(int(insider.get("change") or 0)) >= 1_000_000 else ""
        ins_val = f"MSPR **{insider['mspr']:+.1f}** · Net {insider['change']:+,} shares ({insider['period']}){stale_tag}{caveat}"
        if f4_90_str:
            ins_val += f" · {f4_90_str}"
        rows.append(("Insider Sentiment", ins_val))
    elif f4_90_str:
        rows.append(("Insider Sentiment", f4_90_str))

    sent_val = f"**{headline_sent['label']}** ({headline_sent['bull']} bullish / {headline_sent['neutral']} neutral / {headline_sent['bear']} bearish)"
    if tauric_digest and tauric_digest.get("bullets"):
        t_buls = tauric_digest["bullets"]
        t_pos = sum(1 for b in t_buls if b.get("polarity") == "positive")
        t_neg = sum(1 for b in t_buls if b.get("polarity") == "negative")
        sent_val += f" · Tauric Digest: {t_pos}+ / {t_neg}−"
    rows.append(("Headline Sentiment", sent_val))

    return rows


def _render_stock_snapshot_table(ctx: StockSnapshotContext, deps: StockRenderDeps) -> list[str]:
    # 1. Price, Valuation, Growth, Positioning, Options Flow & Sentiment
    _fmt_pctl_ord = deps.fmt_pctl_ord
    lines: list[str] = ["### Price, Valuation, Positioning & Sentiment"]
    ov = ctx.own_val or {}

    def _ov_tag(k: str) -> str:
        pctl = ov.get(f"{k}_pctl")
        if pctl is None:
            return ""
        return (
            f" _({_fmt_pctl_ord(pctl)} pctl / {ov[f'{k}_n']}d range "
            f"{ov[f'{k}_min']:.1f}x–{ov[f'{k}_max']:.1f}x)_"
        )

    table_rows: list[tuple[str, str]] = []
    table_rows.extend(_build_stock_price_and_fundamental_rows(ctx, _ov_tag, deps))
    table_rows.extend(_build_stock_xbrl_rows(ctx, deps))
    table_rows.extend(_build_stock_technicals_and_exec_rows(ctx))
    table_rows.extend(_build_stock_options_and_tape_rows(ctx, deps))
    table_rows.extend(_build_stock_consensus_and_sentiment_rows(ctx, deps))

    lines.append("| Metric | Snapshot |")
    lines.append("| :--- | :--- |")
    for k, v in table_rows:
        lines.append(f"| **{k}** | {v} |")
    lines.append("")
    return lines


def _snap_has_data(snap: Any) -> bool:
    return isinstance(snap, dict) and any(k != "_meta" and bool(v) for k, v in snap.items())


def _snap_is_stale(snap: Any) -> bool:
    return isinstance(snap, dict) and bool((snap.get("_meta") or {}).get("stale"))


def _render_stock_peer_table(
    *,
    ticker: str,
    positioning: dict[str, str],
    spot_px: float | None,
    peer_comps: list[dict[str, Any]] | None,
    rel_val: dict[str, Any],
    deps: StockRenderDeps,
) -> list[str]:
    """Render peer comparison table, relative valuation deltas, NVDA/AVGO spread, and benchmark alpha."""
    _parse_float = deps.parse_float
    compute_ev_sales = deps.compute_ev_sales
    lines: list[str] = []
    if peer_comps:
        lines.append("| Ticker | Price | 1W / 1M / YTD | Mkt Cap | EV/Sales | Fwd P/E | P/B | Sales Q/Q | GM | Debt/Eq | Short Flt |")
        lines.append("| :--- | ---: | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")

        def _peer_row(sym: str, pos: dict[str, str], bold: bool = False, evs_override: str = "", fpe_override: str = "") -> str:
            px = f"${pos['Price']}" if pos.get("Price") else "—"
            perf = " / ".join(pos.get(k, "—") for k in ("Perf Week", "Perf Month", "Perf YTD"))
            mc = f"${pos['Market Cap']}" if pos.get("Market Cap") else "—"
            if evs_override:
                evs = evs_override
            elif pos.get("EV/Sales"):
                evs_raw = pos["EV/Sales"].strip()
                evs = evs_raw if evs_raw.endswith("x") else f"{evs_raw}x"
            else:
                evs = compute_ev_sales(pos) or (f"{pos['P/S']}x (P/S)" if pos.get("P/S") else "—")
            fpe = fpe_override if fpe_override else (f"{pos['Forward P/E']}x" if pos.get("Forward P/E") else "—")
            pb = f"{pos['P/B']}x" if pos.get("P/B") else "—"
            tag = f"**{sym}**" if bold else sym
            return f"| {tag} | {px} | {perf} | {mc} | {evs} | {fpe} | {pb} | {pos.get('Sales Q/Q', '—')} | {pos.get('Gross Margin', '—')} | {pos.get('Debt/Eq', '—')} | {pos.get('Short Float', '—')} |"

        subj_pos = dict(positioning)
        if spot_px is not None:
            subj_pos["Price"] = f"{spot_px:.2f}"
        subj_evs_ovr = (
            f"{rel_val['subj_evs']:.1f}x*"
            if (not compute_ev_sales(subj_pos) and not subj_pos.get("EV/Sales") and rel_val.get("subj_evs") is not None)
            else ""
        )
        subj_fpe_ovr = (
            f"{rel_val['subj_fpe']:.2f}x"
            if (not subj_pos.get("Forward P/E") and rel_val.get("subj_fpe") is not None)
            else ""
        )
        lines.append(_peer_row(ticker, subj_pos, bold=True, evs_override=subj_evs_ovr, fpe_override=subj_fpe_ovr))
        for peer in peer_comps:
            lines.append(_peer_row(peer["ticker"], peer["pos"], bold=False))

        if rel_val.get("peer_count", 0) >= 2:
            med = rel_val.get("medians") or {}

            def _fm_pct(v: float | None, signed: bool = True) -> str:
                if v is None:
                    return "—"
                return f"{v:+.1f}%" if signed else f"{v:.1f}%"

            def _fm_x(v: float | None) -> str:
                return f"{v:.1f}x" if v is not None else "—"

            m_perf = " / ".join(_fm_pct(med.get(k)) for k in ("perf_1w", "perf_1m", "perf_ytd"))
            m_de = f"{med['debt_eq']:.2f}" if med.get("debt_eq") is not None else "—"
            lines.append(
                f"| **Peer Median** | — | {m_perf} | — | {_fm_x(med.get('ev_sales'))} | {_fm_x(med.get('fwd_pe'))} | {_fm_x(med.get('pb'))} | {_fm_pct(med.get('sales_qoq'))} | {_fm_pct(med.get('gm'), signed=False)} | {m_de} | {_fm_pct(med.get('short_float'), signed=False)} |"
            )
        lines.append("")

        rv_bits: list[str] = []
        if rel_val.get("evs_prem_pct") is not None:
            basis_lbl = rel_val.get("subj_evs_basis") or "EV/Sales"
            rv_bits.append(f"{basis_lbl} **{rel_val['evs_prem_pct']:+.1f}%** vs peer median")
        if rel_val.get("fpe_prem_pct") is not None:
            rv_bits.append(f"Fwd P/E **{rel_val['fpe_prem_pct']:+.1f}%** vs peer median")
        if rel_val.get("pb_prem_pct") is not None:
            rv_bits.append(f"P/B **{rel_val['pb_prem_pct']:+.1f}%** vs peer median")
        if rv_bits:
            lines.append("- **Relative Valuation vs Peers:** " + " · ".join(rv_bits))

        tk_up = ticker.upper()
        if tk_up in ("NVDA", "AVGO"):
            cpart = "AVGO" if tk_up == "NVDA" else "NVDA"
            c_entry = next((p for p in peer_comps if str(p.get("ticker") or "").upper() == cpart), None)
            if c_entry and isinstance(c_entry.get("pos"), dict):
                c_pos = c_entry["pos"]
                sp_bits: list[str] = []
                for lbl_s, k_s in (("1W", "Perf Week"), ("1M", "Perf Month"), ("YTD", "Perf YTD")):
                    sv = _parse_float(subj_pos.get(k_s, ""))
                    cv = _parse_float(c_pos.get(k_s, ""))
                    if sv is not None and cv is not None:
                        sp_bits.append(f"{lbl_s} **{sv - cv:+.1f}%**")
                if sp_bits:
                    sp_lbl = (
                        "Merchant GPU vs. Custom ASIC (`NVDA` vs. `AVGO`)"
                        if tk_up == "NVDA"
                        else "Custom ASIC vs. Merchant GPU (`AVGO` vs. `NVDA`)"
                    )
                    lines.append(f"- **{sp_lbl}:** " + " · ".join(sp_bits))

    if rel_val.get("benchmark_alpha"):
        alpha_bits: list[str] = []
        for row_a in rel_val["benchmark_alpha"]:
            b_parts: list[str] = []
            if row_a.get("excess_1w") is not None:
                b_parts.append(f"1W **{row_a['excess_1w']:+.1f}%**")
            if row_a.get("excess_1m") is not None:
                b_parts.append(f"1M **{row_a['excess_1m']:+.1f}%**")
            if row_a.get("excess_ytd") is not None:
                b_parts.append(f"YTD **{row_a['excess_ytd']:+.1f}%**")
            if b_parts:
                alpha_bits.append(f"vs `{row_a['etf']}` ({' / '.join(b_parts)})")
        if alpha_bits:
            lines.append("- **Relative Alpha vs Benchmarks:** " + " · ".join(alpha_bits))
    return lines


def _render_stock_cross_monitor_section(
    *,
    ctx: dict[str, Any],
    profile: dict[str, Any],
    energy_fuel: dict[str, Any] | None,
    deps: StockRenderDeps,
) -> list[str]:
    """Render cross-monitor GPU, power fuel, credit, rates, and systematic positioning read-across bullets."""
    _parse_float = deps.parse_float
    max_age = deps.cross_context_max_age_days
    lines: list[str] = []
    gpu = ctx.get("gpu") or {}
    credit = ctx.get("credit") or {}
    fedwatch = ctx.get("fedwatch") or {}
    pos_m = ctx.get("positioning") or {}

    if _snap_is_stale(gpu):
        gm_meta = gpu.get("_meta") or {}
        lines.append(
            f"- **GPU Pricing Power:** _Stale (>{max_age}d, last {gm_meta.get('date', '?')}) — excluded from active vetoes_"
        )
    elif _snap_has_data(gpu):
        gpu_bits: list[str] = []
        is_neocloud = profile.get("theme") == "ai_neocloud"
        is_ai_semis = profile.get("theme") == "ai_semis"
        for label, n_col, s_col, c_col, o_col in (
            ("B300", "nebius_b300", "settle_b300", "coreweave_b300", "ornn_b300"),
            ("B200", "nebius_b200", "settle_b200", "coreweave_b200", "ornn_b200"),
            ("H200", "nebius_h200", "settle_h200", "coreweave_h200", "ornn_h200"),
            ("H100", "nebius_h100", "settle_h100", "coreweave_h100", "ornn_h100"),
        ):
            n_px = _parse_float(gpu.get(n_col, ""))
            s_px = _parse_float(gpu.get(s_col, ""))
            c_px = _parse_float(gpu.get(c_col, ""))
            o_px = _parse_float(gpu.get(o_col, ""))
            if is_neocloud and n_px is not None:
                bit = f"**{label}** Nebius **${n_px:.2f}**"
                if s_px:
                    prem = ((n_px - s_px) / s_px) * 100.0
                    bit += f" vs Settle ${s_px:.2f} ({prem:+.0f}%)"
                if c_px:
                    bit += f" / CRWV ${c_px:.2f}"
                gpu_bits.append(bit)
            elif is_ai_semis and o_px is not None and o_px > 0:
                bit = f"**{label}** Ornn **${o_px:.2f}/hr**"
                if s_px is not None:
                    bit += f" (Gloom ${s_px:.2f})"
                gpu_bits.append(bit)
            elif not is_neocloud and s_px is not None:
                bit = f"**{label}** Settle **${s_px:.2f}/hr**"
                if c_px:
                    bit += f" (CRWV ${c_px:.2f})"
                gpu_bits.append(bit)
        if is_ai_semis or is_neocloud:
            ob300 = _parse_float(gpu.get("ornn_b300", ""))
            oh100 = _parse_float(gpu.get("ornn_h100", ""))
            sb300 = _parse_float(gpu.get("settle_b300", ""))
            sh100 = _parse_float(gpu.get("settle_h100", ""))
            b300_ref, h100_ref = (
                (ob300, oh100)
                if (ob300 is not None and ob300 > 0 and oh100 is not None and oh100 > 0)
                else (sb300, sh100)
            )
            if b300_ref is not None and b300_ref > 0 and h100_ref is not None and h100_ref > 0:
                gpu_bits.append(f"B300/H100 **{b300_ref / h100_ref:.2f}x**")
        if gpu_bits:
            gpu_lbl = "GPU Pricing Power" if is_neocloud else "AI Compute Demand Pulse (GPU Spot Rent)"
            lines.append(f"- **{gpu_lbl} ({gpu.get('date', 'latest')}):** " + " · ".join(gpu_bits))
        otpi_c = _parse_float(gpu.get("otpi_closed", ""))
        otpi_o = _parse_float(gpu.get("otpi_open", ""))
        if otpi_c is not None and otpi_c > 0 and otpi_o is not None and otpi_o > 0:
            lines.append(
                f"- **AI Inference Token Economics (Ornn OTPI, {gpu.get('date', 'latest')}):** Closed **${otpi_c:.4f}** vs Open **${otpi_o:.4f}/Mtok** (**{otpi_c / otpi_o:.1f}x** frontier moat)"
            )

    if energy_fuel:
        ef_bits: list[str] = []
        if energy_fuel.get("ng_price") is not None:
            ng_s = f"Henry Hub NG **${energy_fuel['ng_price']:.2f}/MMBtu**"
            d_bits: list[str] = []
            if energy_fuel.get("ng_chg_1d_pct") is not None:
                d_bits.append(f"{energy_fuel['ng_chg_1d_pct']:+.1f}% 1D")
            if energy_fuel.get("ng_chg_1m_pct") is not None:
                d_bits.append(f"{energy_fuel['ng_chg_1m_pct']:+.1f}% 1M")
            if d_bits:
                ng_s += f" ({' / '.join(d_bits)})"
            ef_bits.append(ng_s)
        if energy_fuel.get("ung_price"):
            ung_s = f"`UNG` ${energy_fuel['ung_price']}"
            if energy_fuel.get("ung_1m"):
                ung_s += f" (1W {energy_fuel.get('ung_1w', '—')} / 1M **{energy_fuel['ung_1m']}**)"
            ef_bits.append(ung_s)
        if ef_bits:
            m1 = energy_fuel.get("ng_chg_1m_pct")
            if m1 is None:
                m1 = _parse_float(energy_fuel.get("ung_1m", ""))
            read = (
                "lower feedstock cost tailwind for behind-the-meter fuel-cell & gas-turbine $/kWh"
                if (m1 is not None and m1 <= -5.0)
                else ("rising gas input cost watch for onsite generation margins" if (m1 is not None and m1 >= 10.0) else "stable natural-gas feedstock backdrop")
            )
            lines.append(f"- **Power Fuel Input ({energy_fuel.get('as_of') or 'session'}):** {' · '.join(ef_bits)} — _{read}_")

    credit_exp = profile.get("credit_exposure", "none")
    lbl_c = (
        "Neocloud Financing / Credit Overhang"
        if credit_exp == "neocloud_crwv"
        else (
            "AI Hyperscaler Credit & CapEx Backdrop"
            if credit_exp == "ai_hyperscaler"
            else "AI Data-Center Offtaker Credit"
        )
    )
    if _snap_is_stale(credit):
        cr_meta = credit.get("_meta") or {}
        lines.append(
            f"- **{lbl_c}:** _Stale (>{max_age}d, last {cr_meta.get('date', '?')}) — excluded from active vetoes_"
        )
    elif _snap_has_data(credit):
        cr_bits: list[str] = []
        cr_date = credit.get("date", "latest")
        cr_meta = credit.get("_meta") or {}
        col_dates = cr_meta.get("col_dates") or {}
        cr_wow = cr_meta.get("wow_deltas") or {}

        def _col_date_tag(col: str) -> str:
            cd = col_dates.get(col)
            return f" [{cd}]" if (cd and cr_date and cd != cr_date) else ""

        def _wow_bp_tag(col: str) -> str:
            dv = cr_wow.get(col)
            return f" ({dv:+.1f} bp WoW)" if (dv is not None and abs(dv) >= 0.2) else ""

        crwv_cds = _parse_float(credit.get("crwv_5y_bp", ""))
        crwv_bond = _parse_float(credit.get("crwv_bond_5y_bp", ""))
        orcl_cds = _parse_float(credit.get("orcl_5y_bp", ""))
        hyp_bond = _parse_float(credit.get("hyperscaler_bond_5y_bp", ""))
        if crwv_cds is not None and credit_exp in ("neocloud_crwv", "ai_hyperscaler"):
            regime = (
                "NORMALIZING (<1,000 bp)"
                if crwv_cds < CRWV_CDS_ELEVATED_BP
                else ("ACUTE STRESS (>1,300 bp)" if crwv_cds > CRWV_CDS_ACUTE_BP else "ELEVATED (1,000–1,300 bp)")
            )
            if credit_exp == "neocloud_crwv":
                bit = f"CRWV 5Y CDS **{crwv_cds:,.1f} bp** [{regime}]{_wow_bp_tag('crwv_5y_bp')}"
                if crwv_bond is not None:
                    bit += f" / 5Y Bond G-Spread {crwv_bond:,.1f} bp{_col_date_tag('crwv_bond_5y_bp')}"
                cr_bits.append(bit)
            else:
                cr_bits.append(f"Neocloud Counterparty CRWV 5Y CDS **{crwv_cds:,.1f} bp** [{regime}]{_wow_bp_tag('crwv_5y_bp')} _(info only)_")
        if orcl_cds is not None:
            o_reg = ""
            if credit_exp == "dc_offtaker":
                o_reg = (
                    " [ACUTE STRESS (>=400 bp)]"
                    if orcl_cds >= ORCL_CDS_ACUTE_BP
                    else (" [ELEVATED (250–400 bp)]" if orcl_cds >= ORCL_CDS_WATCH_BP else " [CONTAINED (<250 bp)]")
                )
            cr_bits.append(f"ORCL 5Y CDS **{orcl_cds:,.1f} bp**{o_reg}{_wow_bp_tag('orcl_5y_bp')}")
        if hyp_bond is not None:
            cr_bits.append(f"Hyperscaler 5Y Bond Avg **{hyp_bond:,.1f} bp**{_col_date_tag('hyperscaler_bond_5y_bp')}")
        ccc_oas = _parse_float(pos_m.get("ccc_oas_bp", "")) if not _snap_is_stale(pos_m) else None
        if ccc_oas is not None and credit_exp in ("neocloud_crwv", "dc_offtaker"):
            ccc_tag = " [DISTRESSED]" if ccc_oas >= 1100 else ""
            cr_bits.append(f"US HY CCC OAS **{ccc_oas:,.0f} bp**{ccc_tag}")
        if cr_bits:
            lines.append(f"- **{lbl_c} ({cr_date}):** " + " · ".join(cr_bits))

    if _snap_is_stale(fedwatch):
        fw_meta = fedwatch.get("_meta") or {}
        lines.append(
            f"- **Rates & Discount-Rate Backdrop:** _Stale (>{max_age}d, last {fw_meta.get('date', '?')}) — excluded from active vetoes_"
        )
    elif _snap_has_data(fedwatch):
        us10y = _parse_float(fedwatch.get("us10y", ""))
        real10 = _parse_float(fedwatch.get("real_10y", ""))
        be10 = _parse_float(fedwatch.get("be_10y", ""))
        fw_wow = (fedwatch.get("_meta") or {}).get("wow_deltas") or {}
        if us10y is not None:
            u_wow = f" ({fw_wow['us10y'] * 100:+.0f} bp WoW)" if fw_wow.get("us10y") is not None else ""
            fw_txt = f"10Y UST **{us10y:.2f}%**{u_wow}"
            if real10 is not None:
                r_wow = f" {fw_wow['real_10y'] * 100:+.0f}bp" if fw_wow.get("real_10y") is not None else ""
                fw_txt += f" (Real **{real10:.2f}%**{r_wow}"
                if be10 is not None:
                    fw_txt += f" / BE {be10:.2f}%"
                fw_txt += ")"
            if profile.get("rate_sensitivity") == "nominal_10y_mortgage":
                fw_txt += f" · Est. 30Y Mortgage **~{us10y + 1.75:.2f}%–{us10y + 2.15:.2f}%** ({'refi freeze — needs 10Y < 4.25%' if us10y >= 4.50 else 'refi window active'})"
            elif fedwatch.get("regime"):
                fw_txt += f" · Regime `{fedwatch['regime']}`"
            lines.append(f"- **Rates & Discount-Rate Backdrop ({fedwatch.get('date', 'latest')}):** {fw_txt}")

    if _snap_is_stale(pos_m):
        pm_meta = pos_m.get("_meta") or {}
        lines.append(
            f"- **Systematic Positioning Gate:** _Stale (>{max_age}d, last {pm_meta.get('date', '?')}) — excluded from active vetoes_"
        )
    elif _snap_has_data(pos_m) and pos_m.get("regime"):
        vix_s = f" · VIX **{pos_m['vix']}**" if pos_m.get("vix") else ""
        skew_s = f" · SKEW **{pos_m['skew']}**" if pos_m.get("skew") else ""
        eff_cta = pos_m.get("cta_score_effective") or pos_m.get("cta_weighted_score") or pos_m.get("cta_score")
        cta_s = f" · CTA **{eff_cta}/100**" if eff_cta else ""
        pm_s = f" · PM **{pos_m['pm_score']}**" if pos_m.get("pm_score") else ""
        call_s = f" (`{pos_m['pm_call']}`)" if pos_m.get("pm_call") else ""
        move_s = f" · MOVE **{pos_m['move']}**" if pos_m.get("move") else ""
        lines.append(
            f"- **Systematic Positioning Gate ({pos_m.get('date', 'latest')}):** Regime **`{pos_m['regime']}`**{vix_s}{skew_s}{cta_s}{pm_s}{call_s}{move_s}"
        )
    return lines


def _render_stock_relval_and_macro(
    *,
    ticker: str,
    positioning: dict[str, str],
    spot_px: float | None,
    peer_comps: list[dict[str, Any]] | None,
    cross_context: dict[str, Any] | None,
    rel_val: dict[str, Any],
    profile: dict[str, Any],
    energy_fuel: dict[str, Any] | None,
    deps: StockRenderDeps,
) -> list[str]:
    # 1B. Institutional Peer Relative Value & Cross-Monitor Macro Read-Across
    ctx = cross_context or {}
    has_macro = any(
        _snap_has_data(ctx.get(k)) or _snap_is_stale(ctx.get(k))
        for k in ("gpu", "credit", "fedwatch", "positioning")
    ) or bool(energy_fuel)
    if not (peer_comps or has_macro or rel_val.get("benchmark_alpha")):
        return []

    lines: list[str] = ["### Institutional Relative Value & Macro Read-Across"]
    lines.extend(
        _render_stock_peer_table(
            ticker=ticker,
            positioning=positioning,
            spot_px=spot_px,
            peer_comps=peer_comps,
            rel_val=rel_val,
            deps=deps,
        )
    )
    lines.extend(
        _render_stock_cross_monitor_section(
            ctx=ctx,
            profile=profile,
            energy_fuel=energy_fuel,
            deps=deps,
        )
    )
    lines.append("")
    return lines


def _render_stock_tauric_section(
    *,
    tauric_digest: dict[str, Any] | None,
    tauric_thesis: dict[str, Any] | None,
    tauric_research: dict[str, Any] | None,
    mkt_date: dt.date,
    deps: StockRenderDeps,
) -> list[str]:
    _is_iso_date_stale = deps.is_iso_date_stale
    if not (tauric_digest or tauric_thesis or tauric_research):
        return []
    lines: list[str] = ["### Tauric AI Daily Digest & Thesis"]
    if tauric_research:
        r_date = tauric_research.get("prepared_for") or tauric_research.get("generated_at", "")[:10] or "latest"
        r_stale = bool(tauric_research.get("stale")) or _is_iso_date_stale(r_date, mkt_date, 30)[0]
        r_stale_tag = " _(stale >30d)_" if r_stale else ""
        stance = tauric_research["stance"].upper()
        stance_icon = (
            "🟢"
            if stance in ("BULLISH", "BUY", "OVERWEIGHT", "LONG")
            else ("🔴" if stance in ("BEARISH", "SELL", "UNDERWEIGHT", "SHORT") else "⚪")
        )
        lines.append(f"> **Tauric Research Stance:** {stance_icon} `{stance}` _(prepared {r_date})_{r_stale_tag}")
        lines.append("")

    if tauric_digest:
        d_date = tauric_digest.get("digest_date") or tauric_digest.get("generated_at", "")[:10] or "latest"
        d_stale = bool(tauric_digest.get("stale")) or _is_iso_date_stale(d_date, mkt_date, 14)[0]
        d_stale_tag = " _(stale >14d)_" if d_stale else ""
        if tauric_digest.get("headline"):
            lines.append(f"> **Daily Digest ({d_date}):**{d_stale_tag} {tauric_digest['headline']}")
        for b in (tauric_digest.get("bullets") or [])[:5]:
            pol = b.get("polarity", "neutral")
            icon = "🟢" if pol == "positive" else ("🔴" if pol == "negative" else "⚪")
            ev = b.get("event_type", "")
            ev_tag = f"`[{ev.replace('_', ' ')}]` " if ev and ev not in ("other", "none") else ""
            lines.append(f"- {icon} {ev_tag}{b['text']}")
        watch_items = tauric_digest.get("watch_items") or []
        if watch_items:
            lines.append("")
            lines.append("**Key Watch Items:**")
            for w in watch_items[:3]:
                lines.append(f"- {w}")
        lines.append("")

    if tauric_thesis:
        t_date = tauric_thesis.get("generated_at", "")[:10] or "latest"
        t_stale = bool(tauric_thesis.get("stale")) or _is_iso_date_stale(t_date, mkt_date, 30)[0]
        t_stale_tag = " _(stale >30d)_" if t_stale else ""
        if tauric_thesis.get("narrative"):
            lines.append(f"**Live Thesis Narrative ({t_date}):**{t_stale_tag} {tauric_thesis['narrative']}")
            lines.append("")
        for heading, key, lim in (
            ("Key Drivers", "drivers", 3),
            ("Key Risks", "risks", 3),
            ("Upcoming Catalysts", "catalysts", 3),
            ("Open Questions", "open_questions", 3),
        ):
            items = tauric_thesis.get(key) or []
            if items:
                lines.append(f"**{heading}:**")
                for txt in items[:lim]:
                    lines.append(f"- {txt}")
                lines.append("")
    return lines


def _render_stock_filings_news_and_tail(
    *,
    ticker: str,
    sec_cik: str,
    lookback_hours: int,
    company_name: str,
    has_finnhub_key: bool,
    filings: list[dict[str, Any]],
    recent: list[dict[str, Any]],
    showing_fallback: bool,
    mkt_date: dt.date,
    resolved_states: dict[str, dict[str, Any]],
    profile: dict[str, Any],
    tauric_ohlcv: dict[str, Any] | None,
    tauric_options: dict[str, Any] | None,
    tauric_analyst: dict[str, Any] | None,
    tauric_calendar: dict[str, Any] | None,
    sec_xbrl: dict[str, Any] | None,
    deps: StockRenderDeps,
) -> list[str]:
    # 2. SEC EDGAR Filings
    lines: list[str] = [f"### SEC EDGAR Filings (CIK {sec_cik})" if sec_cik else "### SEC EDGAR Filings"]
    if filings:
        week_ago = (mkt_date - dt.timedelta(days=7)).isoformat()
        for f in filings:
            badge = " 🆕" if f["date"] >= week_ago else ""
            lines.append(f"- **`{f['form']}`** ({f['date']}){badge} — [{f['description']}]({f['url']})")
    else:
        if not sec_cik and not has_finnhub_key:
            lines.append("_SEC EDGAR filings skipped (no valid CIK configured in `watchlist.json` and `FINNHUB_API_KEY` unset)._")
        else:
            hint = "" if has_finnhub_key else " Add a free `FINNHUB_API_KEY` repo secret to fetch SEC filings reliably from GitHub Actions."
            lines.append(f"_SEC EDGAR filings temporarily unavailable.{hint}_")
    lines.append("")

    # 3. News & Catalysts
    if showing_fallback:
        lines.append(f"### Latest Headlines _(No new items in the last {lookback_hours}h — showing most recent)_")
    else:
        lines.append(f"### News & Catalysts (Last {lookback_hours}h — {len(recent)} items)")

    if not recent:
        lines.append(f"_No {ticker} headlines found._")
    else:
        catalyst_hits, other_items = deps.prioritize_catalyst_headlines(recent, ticker, company_name)
        if catalyst_hits:
            lines.append("")
            lines.append("**Flagged Catalyst Headlines:**")
            for item in catalyst_hits[:10]:
                peer_tag = "`[PEER READ-THROUGH]` " if item.get("is_peer_readthrough") else ""
                tag_str = " ".join(f"`[{t}]`" for t in item["tags"])
                ts = item["published"].astimezone(HKT).strftime("%b %d %H:%M HKT") if item["published"] else ""
                lines.append(f"- {peer_tag}{tag_str} [{item['title']}]({item['link']}) — _{item['source']}_ ({ts})")

        if other_items:
            lines.append("")
            lines.append("**Other Recent Headlines:**")
            for item in other_items[:8]:
                peer_tag = "`[PEER READ-THROUGH]` " if item.get("is_peer_readthrough") else ""
                ts = item["published"].astimezone(HKT).strftime("%b %d %H:%M HKT") if item["published"] else ""
                lines.append(f"- {peer_tag}[{item['title']}]({item['link']}) — _{item['source']}_ ({ts})")

    lines.append("")
    lines.extend(
        render_feed_provenance_markdown(
            resolved_states,
            preferred_order=deps.feed_provenance_order,
            heading="### Feed Provenance & Health",
        )
        .rstrip("\n")
        .splitlines()
    )
    lines.append("")
    lines.extend(
        deps.build_coverage_boundary(
            profile,
            tauric_ohlcv_active=bool(tauric_ohlcv),
            ohlcv_source=(tauric_ohlcv.get("source") or "") if isinstance(tauric_ohlcv, dict) else "",
            tauric_options_active=bool(tauric_options),
            tauric_analyst_active=bool(tauric_analyst or tauric_calendar),
            xbrl_fpi_lag=bool(isinstance(sec_xbrl, dict) and (sec_xbrl.get("fpi_annual_lag") or sec_xbrl.get("is_fpi_20f"))),
        )
    )
    lines.append("")
    lines.append("---")
    lines.append("_Automated daily monitor via GitHub Actions (`scripts/monitors/monitor_stock.py`)._")
    return lines


def render_stock_markdown(
    *,
    ticker: str,
    sec_cik: str,
    lookback_hours: int,
    company_name: str,
    has_finnhub_key: bool,
    now_hkt: dt.datetime,
    scorecard: dict[str, Any],
    trade_expr: str,
    weight_guidance: dict[str, Any] | None,
    hysteresis_note: str,
    snapshot_ctx: StockSnapshotContext,
    peer_comps: list[dict[str, Any]] | None,
    cross_context: dict[str, Any] | None,
    energy_fuel: dict[str, Any] | None,
    tauric_thesis: dict[str, Any] | None,
    tauric_research: dict[str, Any] | None,
    filings: list[dict[str, Any]],
    recent: list[dict[str, Any]],
    showing_fallback: bool,
    resolved_states: dict[str, dict[str, Any]],
    tauric_ohlcv: dict[str, Any] | None,
    tauric_calendar: dict[str, Any] | None,
    deps: StockRenderDeps,
) -> str:
    """Assemble the complete institutional single-stock Markdown briefing from pre-computed analytics."""
    lines: list[str] = [
        f"## {ticker} Daily Briefing — {now_hkt.strftime('%Y-%m-%d %H:%M HKT')}",
        "",
        f"**Setup Trend: `{scorecard['setup_trend']}`**",
        f"**PM Sizing Directive: `{scorecard['sizing_directive']}`** (Score **{scorecard['sizing_score']:+d}**, range -12..+7)",
        f"> **Desk Alerts:** {' · '.join(scorecard['desk_alerts'])}",
        f"> **Trade Expression:** {trade_expr}",
    ]
    wg = weight_guidance or {}
    if wg.get("summary_line"):
        lines.append(f"> **Vol-Budget Weight Guide (pre-L1/L2):** {wg['summary_line']}")
    if hysteresis_note:
        lines.append(f"> **Hysteresis / Confirmation:** {hysteresis_note}")
    if scorecard.get("execution_flags"):
        lines.append(f"> **Execution Timing Flags:** {' · '.join(scorecard['execution_flags'])}")
    lines.append("")
    lines.extend(_render_stock_snapshot_table(snapshot_ctx, deps))
    lines.extend(
        _render_stock_relval_and_macro(
            ticker=ticker,
            positioning=snapshot_ctx.positioning,
            spot_px=snapshot_ctx.spot_px,
            peer_comps=peer_comps,
            cross_context=cross_context,
            rel_val=snapshot_ctx.rel_val,
            profile=snapshot_ctx.profile or {},
            energy_fuel=energy_fuel,
            deps=deps,
        )
    )
    lines.extend(
        _render_stock_tauric_section(
            tauric_digest=snapshot_ctx.tauric_digest,
            tauric_thesis=tauric_thesis,
            tauric_research=tauric_research,
            mkt_date=snapshot_ctx.mkt_date,
            deps=deps,
        )
    )
    lines.extend(
        _render_stock_filings_news_and_tail(
            ticker=ticker,
            sec_cik=sec_cik,
            lookback_hours=lookback_hours,
            company_name=company_name,
            has_finnhub_key=has_finnhub_key,
            filings=filings,
            recent=recent,
            showing_fallback=showing_fallback,
            mkt_date=snapshot_ctx.mkt_date,
            resolved_states=resolved_states,
            profile=snapshot_ctx.profile or {},
            tauric_ohlcv=tauric_ohlcv,
            tauric_options=snapshot_ctx.tauric_options,
            tauric_analyst=snapshot_ctx.tauric_analyst,
            tauric_calendar=tauric_calendar,
            sec_xbrl=snapshot_ctx.sec_xbrl,
            deps=deps,
        )
    )
    return "\n".join(lines) + "\n"
