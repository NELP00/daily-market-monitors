"""SEC EDGAR / XBRL / Form 4 / 13D/G / 144 / 8-K parsers, insider analytics & fetchers.

Extracted from ``scripts/monitors/monitor_stock.py`` for Single Responsibility (SRP) and
Dependency Inversion (DIP): HTTP transport, CIK normalization, error classification, and
formatting helpers are injected via ``StockSecFetchDeps`` so this module has zero circular
imports back into the monitor script and test patches on ``monitor_stock.http_get`` continue
to intercept calls cleanly.
"""

from __future__ import annotations

import datetime as dt
import html as html_lib
import json
import re
import sys
import time
import urllib.parse
import xml.etree.ElementTree as ET
from collections.abc import Callable, Collection
from dataclasses import dataclass
from typing import Any

from scripts.common.core_analysis.parsing import parse_float as _common_parse_float
from scripts.common.core_analysis.time_utils import us_market_date
from scripts.common.transport.feed_state import make_feed_state


def _parse_float(val: Any) -> float | None:
    return _common_parse_float(val, strip_tokens=(",", "$", "%"))


@dataclass(frozen=True)
class StockSecFetchDeps:
    """Injected transport and monitor helpers keeping SEC fetching acyclic and testable."""

    http_get: Callable[..., bytes]
    sec_user_agent: str
    normalize_sec_cik: Callable[[str | None], str]
    classify_fetch_error: Callable[[Exception], tuple[str, bool]]
    fmt_usd_short: Callable[[float | None], str]
    material_corp_forms: Collection[str]
    sleep_fn: Callable[[float], None] = time.sleep


FORM_DESCRIPTIONS: dict[str, str] = {
    "8-K": "Current Report / Material Event (8-K)",
    "8-K/A": "Current Report Amendment (8-K/A)",
    "10-Q": "Quarterly Report (10-Q)",
    "10-Q/A": "Quarterly Report Amendment (10-Q/A)",
    "10-K": "Annual Report (10-K)",
    "10-K/A": "Annual Report Amendment (10-K/A)",
    "6-K": "Current Report / Material Event (6-K)",
    "20-F": "Annual Report (20-F)",
    "20-F/A": "Annual Report Amendment (20-F/A)",
    "4": "Insider Transaction (Form 4)",
    "4/A": "Insider Transaction Amendment (Form 4/A)",
    "3": "Initial Insider Ownership (Form 3)",
    "144": "Notice of Proposed Insider Sale (Form 144)",
    "144/A": "Proposed Insider Sale Amendment (Form 144/A)",
    "SC 13G": "Passive >=5% Shareholder Filing (13G)",
    "SC 13G/A": "Passive >=5% Shareholder Update (13G/A)",
    "SCHEDULE 13G": "Passive >=5% Shareholder Filing (13G)",
    "SCHEDULE 13G/A": "Passive >=5% Shareholder Update (13G/A)",
    "SC 13D": "Activist >=5% Shareholder Filing (13D)",
    "SC 13D/A": "Activist >=5% Shareholder Update (13D/A)",
    "SCHEDULE 13D": "Activist >=5% Shareholder Filing (13D)",
    "SCHEDULE 13D/A": "Activist >=5% Shareholder Update (13D/A)",
    "S-1": "Registration Statement (S-1)",
    "S-1/A": "Registration Statement Amendment (S-1/A)",
    "F-3": "Shelf Registration Statement (F-3)",
    "F-3ASR": "Automatic Shelf Registration (F-3ASR)",
    "424B4": "Final Prospectus (424B4)",
    "424B5": "Prospectus / Offering Supplement (424B5)",
    "S-8": "Employee Equity Plan Registration (S-8)",
}

FORM4_TX_VERBS: dict[str, str] = {
    "P": "bought",
    "S": "sold",
    "A": "acquired/granted",
    "D": "disposed to issuer",
    "F": "withheld for tax",
    "M": "exercised",
    "G": "gifted",
    "C": "converted",
    "J": "other transfer (J)",
    "K": "equity swap (K)",
    "W": "by will/descent (W)",
    "X": "exercised ITM (X)",
    "I": "discretionary plan (I)",
    "L": "small acquisition (L)",
}

SEC_8K_ITEMS: dict[str, str] = {
    "1.01": "Material Agreement",
    "1.02": "Termination of Material Agreement",
    "1.03": "Bankruptcy/Receivership",
    "1.05": "Cybersecurity Incident",
    "2.01": "Acquisition/Disposition of Assets",
    "2.02": "Results of Operations",
    "2.03": "Direct Financial Obligation",
    "2.04": "Triggering Debt Acceleration",
    "2.05": "Exit/Disposal Costs",
    "2.06": "Material Impairment",
    "3.01": "Delisting/Listing Notice",
    "3.02": "Unregistered Equity Sales",
    "3.03": "Material Security Rights Mod",
    "4.01": "Auditor Change",
    "4.02": "Non-Reliance on Financials",
    "5.01": "Change in Control",
    "5.02": "Officer/Director Change",
    "5.03": "Bylaws/Charter Amendment",
    "5.07": "Shareholder Vote Results",
    "7.01": "Reg FD Disclosure",
    "8.01": "Other Events",
    "9.01": "Financial Statements & Exhibits",
}

MATERIAL_DILUTION_FORMS: set[str] = {
    "S-3", "S-3ASR", "F-3", "F-3ASR", "424B4", "424B5", "S-1", "S-1/A", "F-1", "F-1/A",
}
ROUTINE_EQUITY_FORMS: set[str] = {"S-8", "S-8 POS"}


def describe_sec_form(form: str, fallback_desc: str = "") -> str:
    key = form.strip().upper()
    if key in FORM_DESCRIPTIONS:
        return FORM_DESCRIPTIONS[key]
    return fallback_desc.strip() or f"SEC Form {form}"


def _strip_sec_xsl_prefix(url: str) -> str:
    """Normalize SEC XSL-wrapped XML URLs (e.g. .../xslF345X05/form4.xml -> .../form4.xml)."""
    if not url:
        return url
    return re.sub(r"/xsl[^/]+/([^/]+\.xml)$", r"/\1", url, flags=re.IGNORECASE)


def pick_readable_sec_url(report_url: str, filing_url: str) -> str:
    """Prefer human-readable HTML pages over raw .xml files."""
    if report_url and not report_url.lower().endswith(".xml"):
        return report_url
    if filing_url:
        return filing_url
    return report_url


def _xml_find_text(root: ET.Element, local_name: str) -> str:
    for elem in root.iter():
        if elem.tag.split("}")[-1] == local_name and elem.text and elem.text.strip():
            return elem.text.strip()
    return ""


def _xml_find_first_text(root: ET.Element, local_names: tuple[str, ...]) -> str:
    for name in local_names:
        val = _xml_find_text(root, name)
        if val:
            return val
    return ""


def _xml_find_direct_text(parent: ET.Element, path_tags: list[str]) -> str:
    cur: ET.Element | None = parent
    for tag in path_tags:
        if cur is None:
            return ""
        nxt = None
        for child in cur:
            if child.tag.split("}")[-1] == tag:
                nxt = child
                break
        cur = nxt
    return (cur.text or "").strip() if cur is not None else ""




def parse_form4_xml(xml_bytes: bytes) -> dict[str, Any]:
    """Parse SEC Form 4 XML into structured insider metrics + plain-English summary.

    Normative spec: docs/specs/stock/sec-filings.md §2.
    CRITICAL: `post_common_shares` is read EXCLUSIVELY from `<nonDerivativeTransaction>` /
    `<nonDerivativeHolding>` so derivative conversions (`0` remaining units) NEVER overwrite
    common stock holdings.
    """
    root = ET.fromstring(xml_bytes)
    owner = _xml_find_text(root, "rptOwnerName")
    role = _xml_find_text(root, "officerTitle")
    if not role:
        if _xml_find_text(root, "isDirector") in ("1", "true", "True"):
            role = "Director"
        elif _xml_find_text(root, "isTenPercentOwner") in ("1", "true", "True"):
            role = "10% Owner"
    actor = f"{owner} ({role})" if (owner and role) else (owner or "Insider")

    aff_10b5 = _xml_find_text(root, "aff10b5One").strip().lower()
    is_10b5_1 = aff_10b5 in ("1", "true", "yes")

    totals: dict[str, dict[str, float]] = {}
    non_deriv_post_shares: float | None = None
    non_deriv_holding_shares: float | None = None
    deriv_post_shares: float = 0.0
    open_market_sale_shares = 0.0
    open_market_sale_usd = 0.0
    open_market_buy_shares = 0.0
    open_market_buy_usd = 0.0
    tx_codes: list[str] = []

    for elem in root.iter():
        tag = elem.tag.split("}")[-1]
        if tag == "nonDerivativeHolding":
            h_post = _parse_float(
                _xml_find_direct_text(elem, ["postTransactionAmounts", "sharesOwnedFollowingTransaction", "value"])
            )
            if h_post is not None:
                non_deriv_holding_shares = h_post
            continue
        if tag == "derivativeHolding":
            dh_post = _parse_float(
                _xml_find_direct_text(elem, ["postTransactionAmounts", "sharesOwnedFollowingTransaction", "value"])
            )
            if dh_post is not None and dh_post > 0:
                deriv_post_shares += dh_post
            continue
        if tag not in ("nonDerivativeTransaction", "derivativeTransaction"):
            continue
        code = _xml_find_direct_text(elem, ["transactionCoding", "transactionCode"]).upper() or "T"
        ad_code = _xml_find_direct_text(
            elem, ["transactionAmounts", "transactionAcquiredDisposedCode", "value"]
        ).upper()
        shares = _parse_float(_xml_find_direct_text(elem, ["transactionAmounts", "transactionShares", "value"]))
        price = _parse_float(_xml_find_direct_text(elem, ["transactionAmounts", "transactionPricePerShare", "value"]))
        post = _parse_float(
            _xml_find_direct_text(elem, ["postTransactionAmounts", "sharesOwnedFollowingTransaction", "value"])
        )
        # INV-SEC-1: Only nonDerivativeTransaction updates post-transaction common stock holdings
        if tag == "nonDerivativeTransaction" and post is not None:
            non_deriv_post_shares = post
        elif tag == "derivativeTransaction" and post is not None and post > 0:
            deriv_post_shares += post

        if code not in tx_codes:
            tx_codes.append(code)

        if shares:
            bucket = totals.setdefault(code, {"shares": 0.0, "notional": 0.0, "priced_shares": 0.0})
            bucket["shares"] += shares
            notional = shares * price if (price is not None and price > 0) else 0.0
            if price is not None and price > 0:
                bucket["notional"] += notional
                bucket["priced_shares"] += shares
            if code == "S" and (not ad_code or ad_code == "D"):
                open_market_sale_shares += shares
                open_market_sale_usd += notional
            elif code == "P" and (not ad_code or ad_code == "A"):
                open_market_buy_shares += shares
                open_market_buy_usd += notional

    post_common = non_deriv_post_shares if non_deriv_post_shares is not None else non_deriv_holding_shares

    if not totals:
        summary = f"{actor} — ownership/equity report (no open-market share count listed)"
    else:
        parts: list[str] = []
        for code, stats in totals.items():
            verb = FORM4_TX_VERBS.get(code, f"transacted ({code})")
            sh_str = f"{stats['shares']:,.0f} shares"
            if stats["priced_shares"] > 0:
                avg_px = stats["notional"] / stats["priced_shares"]
                parts.append(f"{verb} {sh_str} @ ${avg_px:,.2f} (~${stats['notional']:,.0f})")
            else:
                parts.append(f"{verb} {sh_str}")
        summary = f"{actor} " + "; ".join(parts)
        if post_common is not None:
            if post_common == 0 and deriv_post_shares > 0:
                summary += f" (holds 0 Class A + {deriv_post_shares:,.0f} derivative/Up-C units after)"
            else:
                summary += f" (holds {post_common:,.0f} shares after)"
        if is_10b5_1:
            summary += " [10b5-1]"

    return {
        "owner": owner or "Insider",
        "role": role,
        "is_10b5_1": is_10b5_1,
        "open_market_sale_shares": open_market_sale_shares,
        "open_market_sale_usd": open_market_sale_usd,
        "open_market_buy_shares": open_market_buy_shares,
        "open_market_buy_usd": open_market_buy_usd,
        "post_common_shares": post_common,
        "post_derivative_shares": deriv_post_shares,
        "tx_codes": tx_codes,
        "summary": summary,
    }


def summarize_form4_xml(xml_bytes: bytes) -> str | None:
    return parse_form4_xml(xml_bytes).get("summary")


def summarize_13g_xml(xml_bytes: bytes, form: str = "13G") -> str | None:
    root = ET.fromstring(xml_bytes)
    holder = _xml_find_first_text(
        root, ("reportingPersonName", "filingPersonName", "nameOfReportingPerson")
    )
    if holder:
        holder = " ".join(holder.splitlines()[0].split()).rstrip(";")
    shares = _parse_float(
        _xml_find_first_text(
            root,
            (
                "reportingPersonBeneficiallyOwnedAggregateNumberOfShares",
                "aggregateAmountOwned",
                "amountBeneficiallyOwned",
                "aggregateAmount",
            ),
        )
    )
    pct = _parse_float(
        _xml_find_first_text(
            root,
            (
                "classPercent",
                "percentOfClass",
                "percentageOfClass",
                "percentOfClassRepresented",
            ),
        )
    )
    event_date = _xml_find_first_text(
        root, ("eventDateRequiresFilingThisStatement", "dateOfEvent", "eventDate")
    )

    if not holder and shares is None and pct is None:
        return None
    details: list[str] = []
    if shares is not None:
        details.append(f"{shares:,.0f} shares")
    if pct is not None:
        details.append(f"{pct:.1f}% stake")
    stake_str = " (" + ", ".join(details) + ")" if details else ""
    date_str = f" as of {event_date}" if event_date else ""
    stake_kind = "active/control stake" if "13D" in form.upper() else "passive stake"
    return f"{holder or 'Shareholder'} disclosed {stake_kind}{stake_str}{date_str}"


def summarize_form144_xml(xml_bytes: bytes) -> str | None:
    root = ET.fromstring(xml_bytes)
    seller = _xml_find_text(root, "nameOfPersonForWhoseAccountTheSecuritiesAreToBeSold")
    role = _xml_find_text(root, "relationshipToIssuer")
    units = _parse_float(_xml_find_text(root, "noOfUnitsSold"))
    mkt_val = _parse_float(_xml_find_text(root, "aggregateMarketValue"))
    sale_date = _xml_find_text(root, "approxSaleDate")
    plan_date = _xml_find_text(root, "planAdoptionDate")

    actor = f"{seller} ({role})" if (seller and role) else (seller or "Insider")
    parts: list[str] = []
    if units is not None:
        parts.append(f"{units:,.0f} shares")
    if mkt_val is not None:
        parts.append(f"~${mkt_val:,.0f}")
    amt_str = " (" + ", ".join(parts) + ")" if parts else ""
    date_str = f" around {sale_date}" if sale_date else ""
    plan_str = " [10b5-1 plan]" if plan_date else ""
    return f"{actor} filed notice to sell{amt_str}{date_str}{plan_str}"


def _extract_all_8k_item_codes(items: list[str] | None, text: str = "") -> list[str]:
    """Extract every unique SEC Form 8-K item code from metadata list and filing text (no truncation)."""
    codes: list[str] = []
    if items:
        for it in items:
            for part in str(it).split(","):
                c = part.strip()
                if c and c not in codes:
                    codes.append(c)
    if text:
        for m in re.finditer(r"\bItem\s+(\d\.\d\d)\b", text, re.IGNORECASE):
            c = m.group(1)
            if c not in codes:
                codes.append(c)
    return codes


def _decode_8k_items(items: list[str] | None, text: str = "") -> str:
    codes = _extract_all_8k_item_codes(items, text)
    display_codes = list(codes[:3])
    if "2.04" in codes and "2.04" not in display_codes:
        display_codes = ["2.04"] + [c for c in codes if c != "2.04"][:2]
    labels = [f"Item {c} ({SEC_8K_ITEMS[c]})" if c in SEC_8K_ITEMS else f"Item {c}" for c in display_codes]
    return ", ".join(labels)


SEC_FILING_EVENT_BADGES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("CONVERTIBLE / DEBT", re.compile(r"\b(convertible\s+(?:senior\s+)?notes?|capped\s+call|credit\s+agreement|revolving\s+credit|indenture|term\s+loan|warehouse\s+facility)\b", re.IGNORECASE)),
    ("ATM / OFFERING", re.compile(r"\b(at-the-market|equity\s+distribution\s+agreement|underwriting\s+agreement|sales\s+agreement\s+with|prospectus\s+supplement)\b", re.IGNORECASE)),
    ("PPA / CONTRACT", re.compile(r"\b(power\s+purchase\s+agreement|master\s+services\s+agreement|offtake\s+agreement|data\s+center\s+lease|capacity\s+agreement)\b", re.IGNORECASE)),
)


def summarize_html_filing(
    html_bytes: bytes,
    *,
    form: str = "",
    items: list[str] | None = None,
    codes_out: list[str] | None = None,
) -> str | None:
    """Extract clean non-boilerplate summary from HTML/iXBRL SEC filings (spec: docs/specs/stock/sec-filings.md §4)."""
    text = html_bytes[:250_000].decode("utf-8", errors="replace")
    # Strip iXBRL headers/hidden/resources metadata, scripts, styles, and HTML comments BEFORE tag removal
    text = re.sub(r"<ix:(?:header|hidden|resources)[^>]*>.*?</ix:(?:header|hidden|resources)>", " ", text, flags=re.IGNORECASE | re.DOTALL)
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", text, flags=re.IGNORECASE | re.DOTALL)
    text = re.sub(r"<!--.*?-->", " ", text, flags=re.DOTALL)
    text = re.sub(r"<[^>]+>", "\n", text)
    text = html_lib.unescape(text)
    text = text.replace("\xa0", " ")

    item_prefix = ""
    if form.strip().upper().startswith("8-K") or items:
        if codes_out is not None:
            for c in _extract_all_8k_item_codes(items, text):
                if c not in codes_out:
                    codes_out.append(c)
        decoded = _decode_8k_items(items, text)
        if decoded:
            item_prefix = decoded

    uri_or_xbrl = re.compile(
        r"(https?://|fasb\.org|xbrl\.sec\.gov|iso4217:|us-gaap:|srt:|dei:|\b[a-z][a-z0-9_-]{1,14}:[A-Z][A-Za-z0-9_]{4,}\b)",
        re.IGNORECASE,
    )
    postal_or_addr = re.compile(
        r"(\b\d{4}\s+[A-Z]{2}\s+[A-Za-z]+|\(address of principal executive|\(?former name(?:\s+or|,)\s*former address|zip code|telephone number|area code|exact name of registrant|commission file|irs employer|date of earliest event reported|state or other jurisdiction of incorporation|securities registered pursuant to section\s*12|indicate by check mark)",
        re.IGNORECASE,
    )
    boilerplate = re.compile(
        r"^(\(?exact name of registrant|\(?former name(?:\s+or|,)\s*former address|united states|securities and exchange commission|securities registered pursuant to|washington,\s*d\.?c\.?|form\s+[0-9a-z\-]+|(?:quarterly|annual|transition|current)\s+report\s+pursuant\s+to|report of foreign|pursuant to rule|pursuant to section|for the month of|for the (quarterly|annual|transition) period|commission file|nebius group|rocket companies|bloom energy|erock|burgerweeshuispad|amsterdam|netherlands|indicate by check|table of contents|exhibit\s+\d|signature|as filed with the securities|the securities exchange act|registration statement under|check the appropriate box|\(?address of principal executive|large accelerated filer|if an emerging growth company|emerging growth company|title of each class|trading symbol|name of each exchange|class\s+[a-z0-9]+\s+common\s+stock,\s*par\s+value|common\s+stock,\s*(?:\$[\d.]+\s+)?par\s+value|information contained in this report on form|reports under cover of form|date of report\b|written communications pursuant to rule|soliciting material pursuant to rule|pre-commencement communications pursuant to)",
        re.IGNORECASE,
    )
    snippet: str | None = None
    for raw_line in text.splitlines():
        line = " ".join(raw_line.split())
        if len(line) < 35 or len(line) > 300:
            continue
        if uri_or_xbrl.search(line) or postal_or_addr.search(line) or boilerplate.search(line):
            continue
        # Reject lines with low alphabetic density (pure numbers/codes/tables)
        alpha = sum(c.isalpha() for c in line)
        if alpha < 20 or (alpha / max(1, len(line))) < 0.45:
            continue
        if len(line) > 180:
            cut = line[:180].rsplit(" ", 1)[0].rstrip(" ,;:-(\"“‘")
            snippet = (cut or line[:180]) + "..."
        else:
            snippet = re.sub(r"\s*\((?:the\s*)?[“\"']?\s*$", "", line).rstrip(" ,;:-(\"“‘")
        break

    # Detect high-signal AI DC / capital-structure event badges in filing body
    badges = [lbl for lbl, pat in SEC_FILING_EVENT_BADGES if pat.search(text[:60_000])]
    badge_str = (" " + " ".join(f"[{b}]" for b in badges[:2])) if badges else ""

    if item_prefix and snippet:
        return f"{item_prefix}{badge_str} — {snippet}"
    if item_prefix:
        return f"{item_prefix}{badge_str}"
    if snippet:
        return f"{snippet}{badge_str}"
    return None


XBRL_VALID_FORMS = {"10-Q", "10-K", "20-F", "10-Q/A", "10-K/A", "20-F/A"}


def parse_sec_xbrl_fundamentals(
    payload: Any,
    *,
    ref_date: dt.date | None = None,
) -> dict[str, Any]:
    """Parse official SEC EDGAR XBRL companyfacts JSON into audited balance-sheet, RPO backlog,
    customer prepayments, CapEx intensity, FCF burn/runway & cash-conversion metrics.

    Normative spec: docs/specs/stock/fundamentals-peers.md §2.3 & docs/specs/stock/sec-filings.md §6.
    Enforces strict same-period balance-sheet coherence (never mixes zombie historical tags with current BS)
    and flags Foreign Private Issuer (20-F) annual lag when >180d old.
    """
    if not isinstance(payload, dict):
        return {}
    facts = payload.get("facts")
    if not isinstance(facts, dict):
        return {}
    gaap = facts.get("us-gaap") or facts.get("ifrs-full") or {}
    if not isinstance(gaap, dict) or not gaap:
        return {}

    dei = facts.get("dei") if isinstance(facts.get("dei"), dict) else {}

    def _collect_unit(
        ns_dict: dict[str, Any],
        tag: str,
        unit: str,
        *,
        require_start: bool | None = None,
    ) -> list[dict[str, Any]]:
        node = ns_dict.get(tag)
        if not isinstance(node, dict):
            return []
        raw_vals = (node.get("units") or {}).get(unit) or []
        out_v: list[dict[str, Any]] = []
        for row in raw_vals:
            if not isinstance(row, dict):
                continue
            form = str(row.get("form") or "").strip().upper()
            if form not in XBRL_VALID_FORMS:
                continue
            end_s = str(row.get("end") or "").strip()[:10]
            val = row.get("val")
            if not end_s or not isinstance(val, (int, float)):
                continue
            has_start = bool(str(row.get("start") or "").strip())
            if require_start is True and not has_start:
                continue
            if require_start is False and has_start:
                continue
            out_v.append(row)
        return out_v

    def _collect_usd(tag: str, *, require_start: bool | None = None) -> list[dict[str, Any]]:
        return _collect_unit(gaap, tag, "USD", require_start=require_start)

    def _latest_instant(tags: tuple[str, ...], anchor_end: str = "") -> tuple[float | None, str, str]:
        cands: list[tuple[str, str, int, float, str]] = []
        for idx, tag in enumerate(tags):
            for r in _collect_usd(tag, require_start=False):
                end_s = str(r.get("end") or "")[:10]
                if anchor_end and end_s != anchor_end:
                    continue
                filed_s = str(r.get("filed") or "")[:10]
                cands.append((end_s, filed_s, -idx, float(r["val"]), str(r.get("form") or "")))
        if not cands:
            return None, "", ""
        cands.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
        top = cands[0]
        return top[3], top[0], top[4]

    def _latest_flow(tags: tuple[str, ...], anchor_end: str = "") -> tuple[float | None, str, int, str]:
        cands: list[tuple[str, int, str, int, float, str]] = []
        for idx, tag in enumerate(tags):
            for r in _collect_usd(tag, require_start=True):
                end_s = str(r.get("end") or "")[:10]
                start_s = str(r.get("start") or "")[:10]
                if anchor_end and end_s != anchor_end:
                    continue
                try:
                    dur = (dt.date.fromisoformat(end_s) - dt.date.fromisoformat(start_s)).days
                except ValueError:
                    continue
                if dur < 60 or dur > 380:
                    continue
                filed_s = str(r.get("filed") or "")[:10]
                # Prefer latest end date, then longer YTD/FY duration (9M/FY smoother than 1Q for CapEx/OCF), then latest filed
                cands.append((end_s, dur, filed_s, -idx, float(r["val"]), str(r.get("form") or "")))
        if not cands:
            return None, "", 0, ""
        cands.sort(key=lambda x: (x[0], x[1], x[2], x[3]), reverse=True)
        top = cands[0]
        return top[4], top[0], top[1], top[5]

    def _prior_year_flow(
        tags: tuple[str, ...],
        target_end_date: dt.date | None,
        target_dur: int,
        *,
        ns_dict: dict[str, Any] = gaap,
        unit: str = "USD",
    ) -> float | None:
        if target_end_date is None or target_dur < 60:
            return None
        cands: list[tuple[str, int, int, float]] = []
        for idx, tag in enumerate(tags):
            for r in _collect_unit(ns_dict, tag, unit, require_start=True):
                end_s = str(r.get("end") or "")[:10]
                start_s = str(r.get("start") or "")[:10]
                try:
                    end_d = dt.date.fromisoformat(end_s)
                    dur = (end_d - dt.date.fromisoformat(start_s)).days
                except ValueError:
                    continue
                gap = (target_end_date - end_d).days
                if gap < 330 or gap > 400 or abs(dur - target_dur) > 35:
                    continue
                filed_s = str(r.get("filed") or "")[:10]
                cands.append((filed_s, -abs(dur - target_dur), -idx, float(r["val"])))
        if not cands:
            return None
        cands.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
        return cands[0][3]

    # 1. Establish latest Balance Sheet period anchor from Cash or Equity or Total Assets
    cash_val, bs_end, bs_form = _latest_instant(
        ("CashAndCashEquivalentsAtCarryingValue", "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents", "CashAndCashEquivalents")
    )
    if not bs_end:
        _, bs_end, bs_form = _latest_instant(("Assets", "StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"))
    if not bs_end:
        return {}

    try:
        bs_d: dt.date | None = dt.date.fromisoformat(bs_end)
    except ValueError:
        bs_d = None

    st_inv, _, _ = _latest_instant(
        ("ShortTermInvestments", "MarketableSecuritiesCurrent", "AvailableForSaleSecuritiesDebtSecuritiesCurrent", "DebtSecuritiesCurrent"),
        anchor_end=bs_end,
    )
    total_cash = (cash_val or 0.0) + (st_inv or 0.0) if cash_val is not None else None

    debt_lt, _, _ = _latest_instant(
        ("LongTermDebtNoncurrent", "LongTermDebt", "LongTermDebtAndCapitalLeaseObligations", "ConvertibleLongTermNotesPayable"),
        anchor_end=bs_end,
    )
    debt_st, _, _ = _latest_instant(
        ("LongTermDebtCurrent", "ShortTermBorrowings", "DebtCurrent", "ConvertibleDebtCurrent"),
        anchor_end=bs_end,
    )
    conv_debt, _, _ = _latest_instant(
        ("ConvertibleDebt", "ConvertibleDebtNoncurrent", "ConvertibleNotesPayable", "ConvertibleSeniorNotes"),
        anchor_end=bs_end,
    )
    total_debt: float | None = None
    if debt_lt is not None or debt_st is not None:
        total_debt = (debt_lt or 0.0) + (debt_st or 0.0)
    elif conv_debt is not None:
        total_debt = conv_debt

    net_debt = (total_debt - total_cash) if (total_debt is not None and total_cash is not None) else None

    rpo, _, _ = _latest_instant(("RevenueRemainingPerformanceObligation",), anchor_end=bs_end)
    rpo_qoq_pct: float | None = None
    rpo_yoy_pct: float | None = None
    if rpo is not None and rpo > 0 and bs_d is not None:
        rpo_by_end: dict[str, tuple[str, dt.date, float]] = {}
        for r in _collect_usd("RevenueRemainingPerformanceObligation", require_start=False):
            end_s = str(r.get("end") or "")[:10]
            try:
                end_d = dt.date.fromisoformat(end_s)
            except ValueError:
                continue
            val = float(r["val"])
            if end_d >= bs_d or val <= 0:
                continue
            filed_s = str(r.get("filed") or "")[:10]
            prev_rec = rpo_by_end.get(end_s)
            if prev_rec is None or filed_s >= prev_rec[0]:
                rpo_by_end[end_s] = (filed_s, end_d, val)
        qoq_cands = [(d, v) for _, d, v in rpo_by_end.values() if 60 <= (bs_d - d).days <= 125]
        if qoq_cands:
            qoq_cands.sort(key=lambda x: x[0], reverse=True)
            rpo_qoq_pct = round(((rpo / qoq_cands[0][1]) - 1.0) * 100.0, 1)
        yoy_cands = [(d, v) for _, d, v in rpo_by_end.values() if 330 <= (bs_d - d).days <= 400]
        if yoy_cands:
            yoy_cands.sort(key=lambda x: abs((bs_d - x[0]).days - 365))
            rpo_yoy_pct = round(((rpo / yoy_cands[0][1]) - 1.0) * 100.0, 1)

    # Customer prepayments / deferred revenue (current + noncurrent or total contract liability)
    cl_tot, _, _ = _latest_instant(("ContractWithCustomerLiability",), anchor_end=bs_end)
    cl_cur, _, _ = _latest_instant(("ContractWithCustomerLiabilityCurrent", "DeferredRevenueCurrent"), anchor_end=bs_end)
    cl_non, _, _ = _latest_instant(("ContractWithCustomerLiabilityNoncurrent", "DeferredRevenueNoncurrent"), anchor_end=bs_end)
    customer_prepay = cl_tot if cl_tot is not None else (
        ((cl_cur or 0.0) + (cl_non or 0.0)) if (cl_cur is not None or cl_non is not None) else None
    )
    lease_liab, _, _ = _latest_instant(
        ("LesseeOperatingLeaseLiabilityPaymentsDue", "OperatingLeaseLiability"),
        anchor_end=bs_end,
    )
    ar_val, _, _ = _latest_instant(("AccountsReceivableNetCurrent",), anchor_end=bs_end)
    inv_val, _, _ = _latest_instant(("InventoryNet",), anchor_end=bs_end)
    inv_raw: float | None = None
    inv_wip: float | None = None
    inv_fg: float | None = None
    inv_fg_pct: float | None = None
    inv_qoq_pct: float | None = None
    inv_yoy_pct: float | None = None
    if inv_val is not None and inv_val > 0:
        inv_raw, _, _ = _latest_instant(("InventoryRawMaterialsNetOfReserves", "InventoryRawMaterials"), anchor_end=bs_end)
        inv_wip, _, _ = _latest_instant(("InventoryWorkInProcessNetOfReserves", "InventoryWorkInProcess"), anchor_end=bs_end)
        inv_fg, _, _ = _latest_instant(("InventoryFinishedGoodsNetOfReserves", "InventoryFinishedGoods"), anchor_end=bs_end)
        if inv_fg is not None and 0.0 <= inv_fg <= inv_val * 1.01:
            inv_fg_pct = round(min(100.0, (inv_fg / inv_val) * 100.0), 1)
        if bs_d is not None:
            inv_by_end: dict[str, tuple[str, dt.date, float]] = {}
            for r in _collect_usd("InventoryNet", require_start=False):
                end_s = str(r.get("end") or "")[:10]
                try:
                    end_d = dt.date.fromisoformat(end_s)
                except ValueError:
                    continue
                val = float(r["val"])
                if end_d >= bs_d or val <= 0:
                    continue
                filed_s = str(r.get("filed") or "")[:10]
                prev_rec = inv_by_end.get(end_s)
                if prev_rec is None or filed_s >= prev_rec[0]:
                    inv_by_end[end_s] = (filed_s, end_d, val)
            qoq_cands = [(d, v) for _, d, v in inv_by_end.values() if 60 <= (bs_d - d).days <= 125]
            if qoq_cands:
                qoq_cands.sort(key=lambda x: x[0], reverse=True)
                inv_qoq_pct = round(((inv_val / qoq_cands[0][1]) - 1.0) * 100.0, 1)
            yoy_cands = [(d, v) for _, d, v in inv_by_end.values() if 330 <= (bs_d - d).days <= 400]
            if yoy_cands:
                yoy_cands.sort(key=lambda x: abs((bs_d - x[0]).days - 365))
                inv_yoy_pct = round(((inv_val / yoy_cands[0][1]) - 1.0) * 100.0, 1)

    # 2. Extract Flow statement metrics anchored to latest flow period (prefer matching bs_end)
    rev_tags = ("Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet", "Revenue")
    ocf_tags = ("NetCashProvidedByUsedInOperatingActivities", "CashFlowsFromUsedInOperatingActivities")
    capex_tags = (
        "PaymentsToAcquirePropertyPlantAndEquipment",
        "PaymentsToAcquireProductiveAssets",
        "PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities",
    )
    ni_tags = ("ProfitLoss", "NetIncomeLoss")
    gp_tags = ("GrossProfit",)

    rev, flow_end, flow_days, flow_form = _latest_flow(rev_tags, anchor_end=bs_end)
    if not flow_end:
        rev, flow_end, flow_days, flow_form = _latest_flow(rev_tags)
    flow_anchor = flow_end or bs_end
    ocf, ocf_end, ocf_days, ocf_form = _latest_flow(ocf_tags, anchor_end=flow_anchor)
    capex, _, _, _ = _latest_flow(capex_tags, anchor_end=flow_anchor)
    investing_cf, _, _, _ = _latest_flow(
        ("NetCashProvidedByUsedInInvestingActivities", "CashFlowsFromUsedInInvestingActivities"),
        anchor_end=flow_anchor,
    )
    ni, _, _, _ = _latest_flow(ni_tags, anchor_end=flow_anchor)
    gp, _, _, _ = _latest_flow(gp_tags, anchor_end=flow_anchor)
    opinc, _, _, _ = _latest_flow(("OperatingIncomeLoss",), anchor_end=flow_anchor)

    eff_days = flow_days or ocf_days
    period_label = (
        "FY" if eff_days >= 330 else ("9M" if eff_days >= 240 else ("6M" if eff_days >= 150 else ("Q" if eff_days >= 60 else "")))
    )
    eff_form = flow_form or ocf_form or bs_form

    # Never fabricate FCF = OCF when CapEx tag is undisclosed; compute FCF only when both OCF and CapEx are tagged
    fcf: float | None = (ocf - abs(capex)) if (ocf is not None and capex is not None) else None

    rev_ann = (rev * 365.0 / eff_days) if (rev is not None and rev > 0 and eff_days >= 60) else None
    gm_pct = round((gp / rev) * 100.0, 1) if (gp is not None and rev is not None and rev > 0) else None
    capex_intensity_pct = (
        round((abs(capex) / rev) * 100.0, 1)
        if (capex is not None and rev is not None and rev > 0)
        else None
    )
    cash_conversion_pct = (
        round((ocf / ni) * 100.0, 1)
        if (ocf is not None and ni is not None and ni > 0)
        else None
    )
    fcf_margin_pct = (
        round((fcf / rev) * 100.0, 1)
        if (fcf is not None and rev is not None and rev > 0)
        else None
    )

    # 3. Comparable prior-year flow trajectories (YoY revenue, GM bps, OCF/NI pp, CapEx intensity pp)
    try:
        flow_end_d: dt.date | None = dt.date.fromisoformat(flow_anchor)
    except ValueError:
        flow_end_d = None
    rev_prev = _prior_year_flow(rev_tags, flow_end_d, eff_days)
    gp_prev = _prior_year_flow(gp_tags, flow_end_d, eff_days)
    ocf_prev = _prior_year_flow(ocf_tags, flow_end_d, eff_days)
    ni_prev = _prior_year_flow(ni_tags, flow_end_d, eff_days)
    capex_prev = _prior_year_flow(capex_tags, flow_end_d, eff_days)

    rev_yoy_pct = (
        round(((rev / rev_prev) - 1.0) * 100.0, 1)
        if (rev is not None and rev_prev is not None and rev_prev > 0)
        else None
    )
    gm_prev_pct = (
        round((gp_prev / rev_prev) * 100.0, 1)
        if (gp_prev is not None and rev_prev is not None and rev_prev > 0)
        else None
    )
    gm_yoy_bps = round((gm_pct - gm_prev_pct) * 100.0) if (gm_pct is not None and gm_prev_pct is not None) else None
    prev_cc_pct = (
        round((ocf_prev / ni_prev) * 100.0, 1)
        if (ocf_prev is not None and ni_prev is not None and ni_prev > 0)
        else None
    )
    cash_conversion_yoy_pp = (
        round(cash_conversion_pct - prev_cc_pct, 1)
        if (cash_conversion_pct is not None and prev_cc_pct is not None)
        else None
    )
    prev_cx_pct = (
        round((abs(capex_prev) / rev_prev) * 100.0, 1)
        if (capex_prev is not None and rev_prev is not None and rev_prev > 0)
        else None
    )
    capex_intensity_yoy_pp = (
        round(capex_intensity_pct - prev_cx_pct, 1)
        if (capex_intensity_pct is not None and prev_cx_pct is not None)
        else None
    )

    # 4. Diluted share count & YoY dilution (primary: duration weighted-avg; fallback: instant gaap/dei)
    shares_diluted: float | None = None
    shares_yoy_pct: float | None = None
    sh_flow_tags = ("WeightedAverageNumberOfDilutedSharesOutstanding", "WeightedAverageNumberOfSharesOutstandingBasic")
    if flow_end_d is not None and eff_days >= 60:
        sh_cands: list[tuple[str, int, int, float]] = []
        for idx, tag in enumerate(sh_flow_tags):
            for r in _collect_unit(gaap, tag, "shares", require_start=True):
                end_s = str(r.get("end") or "")[:10]
                start_s = str(r.get("start") or "")[:10]
                if end_s != flow_anchor:
                    continue
                try:
                    dur = (dt.date.fromisoformat(end_s) - dt.date.fromisoformat(start_s)).days
                except ValueError:
                    continue
                if abs(dur - eff_days) > 35:
                    continue
                filed_s = str(r.get("filed") or "")[:10]
                sh_cands.append((filed_s, -abs(dur - eff_days), -idx, float(r["val"])))
        if sh_cands:
            sh_cands.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
            shares_diluted = sh_cands[0][3]
            prev_sh = _prior_year_flow(sh_flow_tags, flow_end_d, eff_days, ns_dict=gaap, unit="shares")
            if shares_diluted and shares_diluted > 0 and prev_sh is not None and prev_sh > 0:
                shares_yoy_pct = round(((shares_diluted / prev_sh) - 1.0) * 100.0, 1)

    if shares_diluted is None and bs_d is not None:
        inst_sources = (
            (gaap, ("CommonStockSharesOutstanding",)),
            (dei, ("EntityCommonStockSharesOutstanding",)),
        )
        for ns_dict, tags_i in inst_sources:
            if not ns_dict:
                continue
            pts_by_end: dict[str, tuple[str, dt.date, float]] = {}
            for tag in tags_i:
                for r in _collect_unit(ns_dict, tag, "shares", require_start=False):
                    end_s = str(r.get("end") or "")[:10]
                    try:
                        end_d = dt.date.fromisoformat(end_s)
                    except ValueError:
                        continue
                    val = float(r["val"])
                    if val <= 0:
                        continue
                    filed_s = str(r.get("filed") or "")[:10]
                    prev_rec = pts_by_end.get(end_s)
                    if prev_rec is None or filed_s >= prev_rec[0]:
                        pts_by_end[end_s] = (filed_s, end_d, val)
            cur_cands = [(d, f_s, v) for f_s, d, v in pts_by_end.values() if abs((bs_d - d).days) <= 45]
            if cur_cands:
                cur_cands.sort(key=lambda x: (x[0], x[1]), reverse=True)
                cur_sh_d, _, cur_sh_v = cur_cands[0]
                shares_diluted = cur_sh_v
                prev_cands = [(d, v) for _, d, v in pts_by_end.values() if 330 <= (cur_sh_d - d).days <= 400]
                if prev_cands:
                    prev_cands.sort(key=lambda x: abs((cur_sh_d - x[0]).days - 365))
                    if prev_cands[0][1] > 0:
                        shares_yoy_pct = round(((cur_sh_v / prev_cands[0][1]) - 1.0) * 100.0, 1)
                break

    cash_runway_q: float | None = None
    burn_basis = fcf if fcf is not None else ocf
    if burn_basis is not None and burn_basis < 0 and total_cash is not None and total_cash > 0 and eff_days >= 60:
        q_burn = abs(burn_basis) * (91.25 / eff_days)
        if q_burn > 0:
            cash_runway_q = round(total_cash / q_burn, 1)

    age_days: int | None = None
    fpi_annual_lag = False
    if ref_date is not None:
        try:
            age_days = max(0, (ref_date - dt.date.fromisoformat(bs_end)).days)
            fpi_annual_lag = age_days > 180
        except ValueError:
            pass

    return {
        "as_of": bs_end,
        "form": eff_form,
        "period_label": period_label,
        "period_days": eff_days,
        "age_days": age_days,
        "fpi_annual_lag": fpi_annual_lag,
        "is_fpi_20f": eff_form.startswith("20-F"),
        "cash": total_cash,
        "total_debt": total_debt,
        "conv_debt": conv_debt,
        "net_debt": net_debt,
        "rpo": rpo,
        "rpo_qoq_pct": rpo_qoq_pct,
        "rpo_yoy_pct": rpo_yoy_pct,
        "customer_prepay": customer_prepay,
        "lease_liab": lease_liab,
        "ar": ar_val,
        "inventory": inv_val,
        "inv_raw": inv_raw,
        "inv_wip": inv_wip,
        "inv_fg": inv_fg,
        "inv_fg_pct": inv_fg_pct,
        "inv_qoq_pct": inv_qoq_pct,
        "inv_yoy_pct": inv_yoy_pct,
        "revenue": rev,
        "revenue_ann": rev_ann,
        "rev_yoy_pct": rev_yoy_pct,
        "gross_profit": gp,
        "gm_pct": gm_pct,
        "gm_yoy_bps": gm_yoy_bps,
        "op_income": opinc,
        "net_income": ni,
        "ocf": ocf,
        "capex": abs(capex) if capex is not None else None,
        "investing_cf": investing_cf,
        "fcf": fcf,
        "capex_intensity_pct": capex_intensity_pct,
        "capex_intensity_yoy_pp": capex_intensity_yoy_pp,
        "cash_conversion_pct": cash_conversion_pct,
        "cash_conversion_yoy_pp": cash_conversion_yoy_pp,
        "fcf_margin_pct": fcf_margin_pct,
        "shares_diluted": shares_diluted,
        "shares_yoy_pct": shares_yoy_pct,
        "cash_runway_q": cash_runway_q,
    }



def fetch_sec_xbrl_fundamentals(
    cik: str,
    *,
    deps: StockSecFetchDeps,
    ref_date: dt.date | None = None,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Fetch $0 audited SEC EDGAR XBRL Company Facts (Cash, Debt, RPO Backlog, Prepayments, CapEx, FCF)."""
    norm_cik = deps.normalize_sec_cik(cik)
    if not norm_cik:
        if feed_states is not None:
            feed_states["sec_xbrl"] = make_feed_state(
                "SEC EDGAR (`XBRL Financials`)",
                "unavailable",
                reason="cik_unconfigured",
                retryable=False,
            )
        return None
    url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{norm_cik}.json"
    try:
        raw = deps.http_get(url, timeout=18, user_agent=deps.sec_user_agent)
        parsed = parse_sec_xbrl_fundamentals(json.loads(raw.decode("utf-8")), ref_date=ref_date)
        if not parsed:
            if feed_states is not None:
                feed_states["sec_xbrl"] = make_feed_state(
                    "SEC EDGAR (`XBRL Financials`)",
                    "unavailable",
                    reason="no_xbrl_facts",
                    retryable=False,
                )
            return None
        if feed_states is not None:
            status = "degraded" if parsed.get("fpi_annual_lag") else "ok"
            bits = [f"{parsed.get('form', '')} {parsed.get('period_label', '')}".strip()]
            if parsed.get("cash") is not None:
                bits.append(f"Cash {deps.fmt_usd_short(parsed['cash'])}")
            if parsed.get("rpo") is not None:
                bits.append(f"RPO {deps.fmt_usd_short(parsed['rpo'])}")
            feed_states["sec_xbrl"] = make_feed_state(
                "SEC EDGAR (`XBRL Financials`)",
                status,
                as_of=parsed.get("as_of") or "",
                reason="fpi_20f_annual_lag (>180d)" if parsed.get("fpi_annual_lag") else "",
                retryable=False,
                detail=" · ".join(b for b in bits if b),
            )
        return parsed
    except Exception as exc:
        reason, retryable = deps.classify_fetch_error(exc)
        print(f"[warn] SEC EDGAR XBRL unavailable for CIK {norm_cik}: {exc}", file=sys.stderr)
        if feed_states is not None:
            feed_states["sec_xbrl"] = make_feed_state(
                "SEC EDGAR (`XBRL Financials`)",
                "unavailable",
                reason=reason,
                retryable=retryable,
            )
        return None


def summarize_sec_filing_detailed(
    form: str,
    report_url: str,
    *,
    deps: StockSecFetchDeps,
    items: list[str] | None = None,
    pace_sec: bool = False,
) -> tuple[str, dict[str, Any]]:
    """Download and extract (plain-English summary, structured metadata) for an SEC filing."""
    fallback = describe_sec_form(form)
    form_up = form.strip().upper()
    all_codes = _extract_all_8k_item_codes(items) if form_up.startswith("8-K") else []
    meta_8k: dict[str, Any] = {"items": all_codes} if all_codes else {}
    if form_up.startswith("8-K") and items:
        item_lbl = _decode_8k_items(items)
        if item_lbl:
            fallback = f"{fallback}: {item_lbl}"
    if not report_url:
        return fallback, meta_8k
    fetch_url = _strip_sec_xsl_prefix(report_url)
    try:
        if pace_sec and "sec.gov" in fetch_url.lower():
            deps.sleep_fn(0.15)
        raw = deps.http_get(fetch_url, timeout=10, user_agent=deps.sec_user_agent)
        if fetch_url.lower().endswith(".xml"):
            if form_up.startswith("4"):
                parsed = parse_form4_xml(raw)
                return (parsed.get("summary") or fallback), parsed
            if "13G" in form_up or "13D" in form_up:
                return (summarize_13g_xml(raw, form=form_up) or fallback), {}
            if form_up.startswith("144"):
                return (summarize_form144_xml(raw) or fallback), {}
        elif fetch_url.lower().endswith((".htm", ".html")):
            html_codes: list[str] = []
            snippet = summarize_html_filing(
                raw,
                form=form_up,
                items=items,
                codes_out=(html_codes if form_up.startswith("8-K") else None),
            )
            html_meta: dict[str, Any] = {"items": html_codes} if html_codes else meta_8k
            if snippet:
                base_lbl = describe_sec_form(form)
                return f"{base_lbl}: {snippet}", html_meta
            if html_meta:
                return fallback, html_meta
    except Exception as exc:
        print(f"[warn] Could not summarize SEC filing ({form}): {exc}", file=sys.stderr)
    return fallback, meta_8k


def fetch_sec_filings_finnhub(
    ticker: str,
    api_key: str,
    limit: int = 5,
    material_extra: int = 3,
    extra_form4: int = 12,
    *,
    deps: StockSecFetchDeps,
    ref_date: dt.date | None = None,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Fetch official SEC filings via Finnhub free API (avoids SEC cloud-IP 403 blocks)."""
    if not api_key:
        return []
    url = (
        f"https://finnhub.io/api/v1/stock/filings?symbol={urllib.parse.quote(ticker)}"
        f"&token={urllib.parse.quote(api_key)}"
    )
    cutoff_90d = ((ref_date or us_market_date(dt.datetime.now(dt.timezone.utc))) - dt.timedelta(days=90)).isoformat()
    try:
        data = json.loads(deps.http_get(url, timeout=15).decode("utf-8"))
        if not isinstance(data, list):
            if feed_states is not None:
                feed_states["sec_filings"] = make_feed_state(
                    "SEC EDGAR / Finnhub (`Filings`)",
                    "unavailable",
                    reason="malformed_payload (Finnhub non-list)",
                    retryable=True,
                )
            return []
        filings: list[dict[str, Any]] = []
        seen_urls: set[str] = set()
        material_added = 0
        form4_added = 0
        sec_fetches = 0

        def _append_entry(entry: dict[str, Any]) -> bool:
            nonlocal sec_fetches
            form = (entry.get("form") or "").strip()
            filed = (entry.get("filedDate") or "").strip()[:10]
            report_url = (entry.get("reportUrl") or "").strip()
            filing_url = (entry.get("filingUrl") or "").strip()
            best_url = pick_readable_sec_url(report_url, filing_url)
            if not (form and best_url) or best_url in seen_urls:
                return False
            seen_urls.add(best_url)
            summary, meta = summarize_sec_filing_detailed(form, report_url, deps=deps, pace_sec=(sec_fetches > 0))
            sec_fetches += 1
            rec: dict[str, Any] = {
                "form": form,
                "date": filed,
                "description": summary,
                "url": best_url,
            }
            if meta:
                rec["meta"] = meta
            filings.append(rec)
            return True

        for entry in data[:limit]:
            _append_entry(entry)

        for entry in data[limit:60]:
            form_up = (entry.get("form") or "").strip().upper()
            filed = (entry.get("filedDate") or "").strip()[:10]
            if form_up.startswith("4") and filed >= cutoff_90d and form4_added < extra_form4:
                if _append_entry(entry):
                    form4_added += 1
            elif form_up in deps.material_corp_forms and material_added < material_extra:
                if _append_entry(entry):
                    material_added += 1

        if filings and feed_states is not None:
            feed_states["sec_filings"] = make_feed_state(
                "SEC EDGAR / Finnhub (`Filings`)",
                "ok",
                as_of=filings[0].get("date", ""),
                detail=f"{len(filings)} filings via Finnhub",
            )
        return filings
    except Exception as exc:
        reason, retryable = deps.classify_fetch_error(exc)
        print(f"[warn] Finnhub SEC filings unavailable: {exc}", file=sys.stderr)
        if feed_states is not None:
            feed_states["sec_filings"] = make_feed_state(
                "SEC EDGAR / Finnhub (`Filings`)",
                "unavailable",
                reason=f"finnhub: {reason}",
                retryable=retryable,
            )
        return []


def fetch_sec_filings_edgar(
    cik: str,
    limit: int = 5,
    material_extra: int = 3,
    extra_form4: int = 12,
    *,
    deps: StockSecFetchDeps,
    ref_date: dt.date | None = None,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Fallback: fetch recent SEC EDGAR filings directly from data.sec.gov."""
    norm_cik = deps.normalize_sec_cik(cik)
    if not norm_cik:
        if feed_states is not None and "sec_filings" not in feed_states:
            feed_states["sec_filings"] = make_feed_state(
                "SEC EDGAR / Finnhub (`Filings`)",
                "unavailable",
                reason="cik_unconfigured",
                retryable=False,
            )
        return []
    url = f"https://data.sec.gov/submissions/CIK{norm_cik}.json"
    cutoff_90d = ((ref_date or us_market_date(dt.datetime.now(dt.timezone.utc))) - dt.timedelta(days=90)).isoformat()
    try:
        data = json.loads(deps.http_get(url, timeout=15, user_agent=deps.sec_user_agent).decode("utf-8"))
        recent = data.get("filings", {}).get("recent", {})
        forms = recent.get("form", [])
        filing_dates = recent.get("filingDate", [])
        accessions = recent.get("accessionNumber", [])
        primary_docs = recent.get("primaryDocument", [])
        descriptions = recent.get("primaryDocDescription", [])
        items_list = recent.get("items", [])

        cik_int = str(int(norm_cik))
        filings: list[dict[str, Any]] = []
        seen_urls: set[str] = set()
        material_added = 0
        form4_added = 0
        sec_fetches = 0

        def _append_idx(idx: int) -> bool:
            nonlocal sec_fetches
            acc = accessions[idx]
            acc_nodash = acc.replace("-", "")
            doc = primary_docs[idx] if idx < len(primary_docs) else ""
            raw_doc = doc.split("/")[-1] if doc else ""
            index_url = f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{acc_nodash}/{acc}-index.htm"
            report_url = f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{acc_nodash}/{raw_doc}" if raw_doc else ""
            best_url = pick_readable_sec_url(report_url, index_url)
            if not best_url or best_url in seen_urls:
                return False
            seen_urls.add(best_url)
            desc = (descriptions[idx] if idx < len(descriptions) else "").strip()
            raw_items = items_list[idx] if idx < len(items_list) else None
            entry_items = raw_items if isinstance(raw_items, list) else ([raw_items] if isinstance(raw_items, str) and raw_items else None)
            if report_url:
                summary, meta = summarize_sec_filing_detailed(
                    forms[idx], report_url, deps=deps, items=entry_items, pace_sec=(sec_fetches > 0)
                )
                sec_fetches += 1
            else:
                summary, meta = summarize_sec_filing_detailed(forms[idx], "", deps=deps, items=entry_items)
                if not meta and desc:
                    summary = describe_sec_form(forms[idx], desc)
            rec: dict[str, Any] = {
                "form": forms[idx],
                "date": filing_dates[idx],
                "description": summary,
                "url": best_url,
            }
            if meta:
                rec["meta"] = meta
            filings.append(rec)
            return True

        for idx in range(min(len(forms), limit)):
            _append_idx(idx)

        for idx in range(limit, min(len(forms), 60)):
            form_up = forms[idx].strip().upper()
            filed = filing_dates[idx] if idx < len(filing_dates) else ""
            if form_up.startswith("4") and filed >= cutoff_90d and form4_added < extra_form4:
                if _append_idx(idx):
                    form4_added += 1
            elif form_up in deps.material_corp_forms and material_added < material_extra:
                if _append_idx(idx):
                    material_added += 1

        if filings and feed_states is not None:
            feed_states["sec_filings"] = make_feed_state(
                "SEC EDGAR / Finnhub (`Filings`)",
                "ok",
                as_of=filings[0].get("date", ""),
                detail=f"{len(filings)} filings via EDGAR",
            )
        return filings
    except Exception as exc:
        reason, retryable = deps.classify_fetch_error(exc)
        print(f"[warn] SEC EDGAR filings unavailable: {exc}", file=sys.stderr)
        if feed_states is not None:
            feed_states["sec_filings"] = make_feed_state(
                "SEC EDGAR / Finnhub (`Filings`)",
                "unavailable",
                reason=f"edgar: {reason}",
                retryable=retryable,
            )
        return []


def fetch_sec_filings(
    ticker: str,
    cik: str,
    limit: int = 5,
    *,
    deps: StockSecFetchDeps,
    api_key: str = "",
    ref_date: dt.date | None = None,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    res = fetch_sec_filings_finnhub(
        ticker, api_key, limit=limit, deps=deps, ref_date=ref_date, feed_states=feed_states
    )
    if res:
        return res
    return fetch_sec_filings_edgar(
        cik, limit=limit, deps=deps, ref_date=ref_date, feed_states=feed_states
    )


def extract_insider_signals(
    filings: list[dict[str, Any]],
    ref_date: dt.date,
    *,
    shs_float: float | None = None,
) -> dict[str, Any]:
    """Extract structured 14d + 90d insider selling (distinct insiders, 10b5-1 vs discretionary,
    notional, % float, max % stake sold) and 30d tiered dilution filings.

    Normative spec: docs/specs/stock/sec-filings.md §5.2.
    """
    cutoff_14d = (ref_date - dt.timedelta(days=14)).isoformat()
    cutoff_30d = (ref_date - dt.timedelta(days=30)).isoformat()
    cutoff_90d = (ref_date - dt.timedelta(days=90)).isoformat()

    discretionary_sellers: set[str] = set()
    plan_10b5_1_sellers: set[str] = set()
    sale_filings_count = 0
    total_sale_usd = 0.0
    buy_insiders: set[str] = set()
    total_buy_usd = 0.0

    # 90-day cumulative Form 4 accumulators (low-frequency pod horizon)
    discretionary_sellers_90d: set[str] = set()
    plan_10b5_1_sellers_90d: set[str] = set()
    sale_filings_90d = 0
    total_sale_usd_90d = 0.0
    total_sale_shares_90d = 0.0
    discretionary_sale_usd_90d = 0.0
    discretionary_sale_shares_90d = 0.0
    buy_insiders_90d: set[str] = set()
    total_buy_usd_90d = 0.0
    total_buy_shares_90d = 0.0
    seller_sold_sh_90d: dict[str, float] = {}
    seller_min_post_90d: dict[str, float] = {}

    material_dilution: list[str] = []
    routine_equity: list[str] = []
    debt_default_filings: list[str] = []

    for idx, f in enumerate(filings):
        form_up = (f.get("form") or "").strip().upper()
        f_date = (f.get("date") or "").strip()[:10]
        desc = f.get("description") or ""
        desc_lo = desc.lower()
        meta = f.get("meta") if isinstance(f.get("meta"), dict) else None

        if form_up.startswith("4") and f_date >= cutoff_90d:
            in_14d = f_date >= cutoff_14d
            if meta:
                actor_key = (meta.get("owner") or f"insider_{idx}").strip().lower()
                is_plan = bool(meta.get("is_10b5_1"))
                sold_sh = float(meta.get("open_market_sale_shares") or 0.0)
                sold_usd = float(meta.get("open_market_sale_usd") or 0.0)
                bought_sh = float(meta.get("open_market_buy_shares") or 0.0)
                bought_usd = float(meta.get("open_market_buy_usd") or 0.0)
                post_common = float(meta.get("post_common_shares") or 0.0)
                post_deriv = float(meta.get("post_derivative_shares") or 0.0)
                post_total = post_common + post_deriv
                if sold_sh > 0:
                    sale_filings_90d += 1
                    total_sale_usd_90d += sold_usd
                    total_sale_shares_90d += sold_sh
                    seller_sold_sh_90d[actor_key] = seller_sold_sh_90d.get(actor_key, 0.0) + sold_sh
                    if actor_key not in seller_min_post_90d or post_total < seller_min_post_90d[actor_key]:
                        seller_min_post_90d[actor_key] = post_total
                    if is_plan:
                        plan_10b5_1_sellers_90d.add(actor_key)
                    else:
                        discretionary_sellers_90d.add(actor_key)
                        discretionary_sale_usd_90d += sold_usd
                        discretionary_sale_shares_90d += sold_sh
                    if in_14d:
                        sale_filings_count += 1
                        total_sale_usd += sold_usd
                        if is_plan:
                            plan_10b5_1_sellers.add(actor_key)
                        else:
                            discretionary_sellers.add(actor_key)
                if bought_sh > 0:
                    buy_insiders_90d.add(actor_key)
                    total_buy_usd_90d += bought_usd
                    total_buy_shares_90d += bought_sh
                    if in_14d:
                        buy_insiders.add(actor_key)
                        total_buy_usd += bought_usd
            else:
                # Backward-compatible fixture/string fallback
                is_plan = "[10b5-1]" in desc_lo or "10b5-1" in desc_lo
                if "sold " in desc_lo or "disposed " in desc_lo:
                    sale_filings_90d += 1
                    actor_m = re.match(r"^([^;()]+)", desc)
                    actor_key = actor_m.group(1).strip().lower() if actor_m else f"insider_{idx}"
                    if is_plan:
                        plan_10b5_1_sellers_90d.add(actor_key)
                    else:
                        discretionary_sellers_90d.add(actor_key)
                    usd_m = re.search(r"~\$([\d,]+)", desc)
                    parsed_usd = 0.0
                    if usd_m:
                        val = _parse_float(usd_m.group(1))
                        if val:
                            parsed_usd = val
                            total_sale_usd_90d += val
                            if not is_plan:
                                discretionary_sale_usd_90d += val
                    if in_14d:
                        sale_filings_count += 1
                        total_sale_usd += parsed_usd
                        if is_plan:
                            plan_10b5_1_sellers.add(actor_key)
                        else:
                            discretionary_sellers.add(actor_key)
                if "bought " in desc_lo:
                    actor_m = re.match(r"^([^;()]+)", desc)
                    actor_key = actor_m.group(1).strip().lower() if actor_m else f"buyer_{idx}"
                    buy_insiders_90d.add(actor_key)
                    if in_14d:
                        buy_insiders.add(actor_key)

        if f_date >= cutoff_30d:
            if form_up in MATERIAL_DILUTION_FORMS:
                material_dilution.append(f.get("form", form_up))
            elif form_up in ROUTINE_EQUITY_FORMS:
                routine_equity.append(f.get("form", form_up))
            if form_up in ("8-K", "8-K/A"):
                raw_items = (meta.get("items") or []) if meta else []
                item_hit = any("2.04" in str(it) for it in raw_items)
                if item_hit or re.search(r"\bItem\s+2\.04\b|Triggering Debt Acceleration", desc, re.I):
                    debt_default_filings.append(f"{f.get('form', form_up)} ({f_date})")

    cluster_discretionary = (len(discretionary_sellers) >= 2) or (
        sale_filings_count >= 3 and len(discretionary_sellers) >= 1
    )
    cluster_10b5_1_only = (sale_filings_count >= 3 and len(discretionary_sellers) == 0)

    net_insider_usd_90d = round(total_buy_usd_90d - total_sale_usd_90d, 2)
    sale_pct_of_float_90d: float | None = (
        round((total_sale_shares_90d / shs_float) * 100.0, 3)
        if (shs_float is not None and shs_float > 0 and total_sale_shares_90d > 0)
        else None
    )
    discretionary_sale_pct_of_float_90d: float | None = (
        round((discretionary_sale_shares_90d / shs_float) * 100.0, 3)
        if (shs_float is not None and shs_float > 0 and discretionary_sale_shares_90d > 0)
        else None
    )
    max_seller_pct = 0.0
    for actor_k, cum_sold in seller_sold_sh_90d.items():
        if cum_sold <= 0:
            continue
        denom = cum_sold + max(0.0, seller_min_post_90d.get(actor_k, 0.0))
        if denom > 0:
            pct = (cum_sold / denom) * 100.0
            if pct > max_seller_pct:
                max_seller_pct = pct
    max_seller_pct_sold_90d: float | None = round(max_seller_pct, 1) if max_seller_pct > 0 else None
    sustained_discretionary_selling_90d = (
        (len(discretionary_sellers_90d) >= 3)
        or (len(discretionary_sellers_90d) >= 2 and discretionary_sale_usd_90d >= 5_000_000.0)
        or (discretionary_sale_pct_of_float_90d is not None and discretionary_sale_pct_of_float_90d >= 0.50)
    )

    return {
        "discretionary_sellers": sorted(discretionary_sellers),
        "plan_10b5_1_sellers": sorted(plan_10b5_1_sellers),
        "sale_filings_count": sale_filings_count,
        "total_sale_usd": total_sale_usd,
        "buy_insiders": sorted(buy_insiders),
        "total_buy_usd": total_buy_usd,
        "cluster_discretionary": cluster_discretionary,
        "cluster_10b5_1_only": cluster_10b5_1_only,
        "material_dilution_forms": sorted(set(material_dilution)),
        "routine_equity_forms": sorted(set(routine_equity)),
        "debt_default_8k_30d": bool(debt_default_filings),
        "debt_default_filings": sorted(set(debt_default_filings)),
        "sale_filings_90d": sale_filings_90d,
        "discretionary_sellers_90d": sorted(discretionary_sellers_90d),
        "plan_10b5_1_sellers_90d": sorted(plan_10b5_1_sellers_90d),
        "total_sale_usd_90d": total_sale_usd_90d,
        "total_sale_shares_90d": total_sale_shares_90d,
        "discretionary_sale_usd_90d": discretionary_sale_usd_90d,
        "discretionary_sale_shares_90d": discretionary_sale_shares_90d,
        "discretionary_sale_pct_of_float_90d": discretionary_sale_pct_of_float_90d,
        "buy_insiders_90d": sorted(buy_insiders_90d),
        "total_buy_usd_90d": total_buy_usd_90d,
        "total_buy_shares_90d": total_buy_shares_90d,
        "net_insider_usd_90d": net_insider_usd_90d,
        "sale_pct_of_float_90d": sale_pct_of_float_90d,
        "max_seller_pct_sold_90d": max_seller_pct_sold_90d,
        "sustained_discretionary_selling_90d": sustained_discretionary_selling_90d,
    }

