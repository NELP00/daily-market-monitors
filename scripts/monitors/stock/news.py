"""News fetching, entity disambiguation, Jaccard dedup & catalyst tagging for Stock Monitor.

Extracted from ``scripts/monitors/monitor_stock.py`` for Single Responsibility (SRP) and
Dependency Inversion (DIP): ``http_get``, error classification, and peer-group mappings are
injected via ``StockNewsFetchDeps`` so this module has zero circular imports back into the
monitor script and test patches on ``monitor_stock.http_get`` continue to intercept calls.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import sys
import urllib.parse
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from scripts.common.adapters.rss import parse_rss_feed
from scripts.common.transport.feed_state import make_feed_state


@dataclass(frozen=True)
class StockNewsFetchDeps:
    """Injected transport, error classification, and peer-group metadata keeping news acyclic."""

    http_get: Callable[..., bytes]
    classify_fetch_error: Callable[[Exception], tuple[str, bool]]
    peer_groups: Mapping[str, Sequence[tuple[str, str]]]


CATALYST_RULES: list[tuple[str, re.Pattern[str]]] = [
    (
        "EARNINGS",
        re.compile(
            r"\b(earnings|eps|revenue|guidance|quarter|q[1-4]|fy\d{2,4}|results|beat|miss|arr|run-rate)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "CAPACITY / DC",
        re.compile(
            r"\b(data\s*center|capacity|megawatt|gigawatt|\d+\s*(?:mw|gw)\b|\bmw\b|\bgw\b|vineland|missouri|alabama|finland|pennsylvania|west\s*texas|delay|buildout|capex|cluster|gpu|blackwell|rubin|gb200|gb300|b200|b300|h200|supercomput|microgrid|bridge\s*power|onsite\s*power|behind[\s-]the[\s-]meter|modular\s*power|natural\s*gas|generator|turbine|ercot|pjm|ferc|interconnection|substation|utility\s*tariff|air[\s-]quality|permit|grid|fuel\s*cell|solid\s*oxide|nuclear|smr|cowos|hbm\d?|asic|xpu|nvlink|tomahawk|tape[\s-]?out)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "CONTRACTS",
        re.compile(
            r"\b(contract|agreement|deal|partnership|backlog|rpo|sovereign|supply\s*agreement|offtake|ppa|power\s*purchase|hyperscaler|customer\s+win|purchase\s+order)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "SOTP / ASSETS",
        re.compile(
            r"\b(clickhouse|avride|toloka|tripleten|non-core|subsidiary|spin-?off|monetiz|stake\s+sale|autonomous\s+vehicle|robotaxi)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "ANALYST",
        re.compile(
            r"\b(upgrade|downgrade|price\s*target|rating|analyst|cantor|goldman|morgan|jpmorgan|jefferies|mizuho|outperform|overweight|underweight|neutral|buy\s*rating|sell\s*rating|top\s+(?:\d{4}\s+)?(?:long|short)\s+idea)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "FINANCING",
        re.compile(
            r"\b(financing|debt|bond|convertible|capped\s*call|prepayment|offering|dilution|credit\s*facility|asset-backed|abs|warehouse\s*facility|loan|doe\s*loan|48e|45y|tax\s*credit|capital\s*raise|ipo|shelf|atm|lock[\s-]?up)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "REGULATORY / EXPORT",
        re.compile(
            r"\b(export\s+control|export\s+ban|export\s+curb|export\s+restriction|commerce\s+department|\bbis\b|tariff|sanction|smuggl|diversion|\bdoj\b|antitrust|subpoena|megaspeed|location\s+verification|china\s+(?:ban|curb|restriction)|rare\s+earth|chip\s+(?:curb|ban|restriction)|blacklist|entity\s+list)\b",
            re.IGNORECASE,
        ),
    ),
]

NOISE_PATTERN = re.compile(
    r"([A-Z]{2,5}\d{6}[CP]\d{8}"
    r"|interactive\s+stock\s+chart"
    r"|stock\s+price,\s*news,\s*quote\s*(?:&|and)\s*history"
    r"|tokenized\s+stock\b|live\s+price,\s*market\s+cap\s*(?:&|and)\s*chart"
    r"|2x\s+(?:long|short)\s+[a-z0-9]+\s+daily\s+etf"
    r"|options\s+chain"
    r"|seasonal\s+returns\s+chart"
    r"|top\s+[a-z\s]+\s+competitors\s+\d{4}"
    r"|stock\s+analysis\s*-\s*simply\s+wall\s+st"
    r"|what\s+is\s+driving\s+fresh\s+attention\s+now\??\s*-\s*simply\s+wall\s+st"
    r"|stocks\s+to\s+(?:add\s+to\s+your\s+watchlist|research)\b.*-\s*marketbeat"
    r"|breaks?\s+below\s+\$[\d.]+\s+support\s*-\s*stock\s+traders\s+daily"
    r"|investigation\s+alert\b"
    r"|shareholder\s+(?:alert|notice|investigation|class\s+action)\b"
    r"|class\s+action\s+(?:lawsuit|alert|reminder|deadline)\b"
    r"|reminds\s+investors\s+of\s+(?:class\s+action|deadline|securities\s+fraud)\b"
    r"|encourages\s+investors\s+with\s+losses\b"
    r"|investors\s+who\s+lost\s+money\b"
    r"|loss\s+recovery\s+deadline\b"
    r"|\b(?:portnoy\s+law|pomerantz\s+law|rosen\s+law|glancy\s+prongay|schall\s+law|bronstein,\s+gewirtz|kahn\s+swick|levi\s*&\s*korsinsky|hagens\s+berman|robbins\s+geller|faruqi\s*&\s*faruqi)\b"
    r"|portnoy\s*-\s*(?:globenewswire|accesswire|pr\s+newswire|business\s+wire)\b)",
    re.IGNORECASE,
)

TICKER_EXCLUDE_PATTERNS: dict[str, re.Pattern[str]] = {
    "RKT": re.compile(
        r"\b(reckitt|benckiser|lse:\s*rkt|dettol|durex|lysol|enfamil|spacex|starship|blue\s+origin|nasa|amazon\s+leo|launch\s+vehicle|orbital|reusability|artemis|missile)\b",
        re.IGNORECASE,
    ),
    "EROC": re.compile(
        r"\b(race\s+of\s+champions|formula\s*1|\bf1\b|vettel|loeb|motorsport|esports|sim\s+racing)\b",
        re.IGNORECASE,
    ),
    "BE": re.compile(r"\b(be\.ne|belgium)\b", re.IGNORECASE),
}

TICKER_ENTITY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "NVDA": ("nvidia", "jensen huang", "blackwell", "rubin", "cuda", "hopper", "gb200", "gb300", "b200", "b300", "h200", "h100", "nvlink", "megaspeed"),
    "AVGO": ("broadcom", "hock tan", "vmware", "tomahawk", "jericho", "xpu"),
    "NBIS": ("nebius", "arkady volozh", "avride", "clickhouse", "toloka"),
    "BE": ("bloom energy", "kr sridhar", "solid oxide"),
    "EROC": ("enerock", "erock"),
    "RKT": ("rocket companies", "rocket mortgage", "redfin", "mr. cooper"),
}

ROUNDUP_HEADLINE_RE = re.compile(
    r"\b(magnificent\s+seven|mag\s*7|names?\s+\d+\s+(?:stock|ai|tech)\s+(?:trades?|picks?|stocks?)|top\s+\d+\s+(?:ai|tech|semiconductor|chip)?\s*stocks?|best\s+\d+\s+stocks?|\d+\s+stocks?\s+to\s+(?:buy|watch|avoid)|which\s+corners\s+of\s+tech|invesco\s+.*fund|fidelity\s+.*fund|mutual\s+fund\s+commentary|quarterly\s+commentary|portfolio\s+commentary|etf\s+spotlight)\b",
    re.IGNORECASE,
)


def fetch_finnhub_news(
    ticker: str,
    api_key: str,
    now_utc: dt.datetime,
    *,
    deps: StockNewsFetchDeps,
    errors: list[tuple[str, bool]] | None = None,
) -> list[dict[str, Any]]:
    """Fetch structured company news from Finnhub free API."""
    if not api_key:
        return []
    to_date = now_utc.date().isoformat()
    from_date = (now_utc.date() - dt.timedelta(days=3)).isoformat()
    url = (
        f"https://finnhub.io/api/v1/company-news?symbol={urllib.parse.quote(ticker)}"
        f"&from={from_date}&to={to_date}&token={urllib.parse.quote(api_key)}"
    )
    items: list[dict[str, Any]] = []
    try:
        data = json.loads(deps.http_get(url).decode("utf-8"))
        if not isinstance(data, list):
            return []
        for entry in data:
            title = (entry.get("headline") or "").strip()
            link = (entry.get("url") or "").strip()
            source = (entry.get("source") or "Finnhub").strip()
            ts = entry.get("datetime")
            pub_dt = dt.datetime.fromtimestamp(int(ts), tz=dt.timezone.utc) if ts else None
            if title and link and not NOISE_PATTERN.search(title):
                items.append(
                    {
                        "title": title,
                        "link": link,
                        "source": source,
                        "published": pub_dt,
                    }
                )
    except Exception as exc:
        if errors is not None:
            reason, retryable = deps.classify_fetch_error(exc)
            errors.append((f"finnhub: {reason}", retryable))
        print(f"[warn] Finnhub company news unavailable: {exc}", file=sys.stderr)
    return items


def parse_rss_items(xml_bytes: bytes, source_fallback: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for entry in parse_rss_feed(xml_bytes, default_source=source_fallback):
        if entry.title and entry.link and not NOISE_PATTERN.search(entry.title):
            items.append(
                {
                    "title": entry.title,
                    "link": entry.link,
                    "source": entry.source,
                    "published": entry.published,
                }
            )
    return items


FINANCE_CONTEXT_RE = re.compile(
    r"\b(stock|shares|nyse|nasdaq|earnings|quarter|q[1-4]|guidance|analyst|price\s+target|target|ipo|sec|short|puts|calls|rally|selloff|sell-off|inc\.?|corp\.?|group|holdings|ceo|cfo|revenue|eps|dividend|downgrade|upgrade|wall\s+street|investors?|market\s+cap|valuation|filing|10-[kq]|8-k|6-k)\b",
    re.IGNORECASE,
)


def build_google_news_query(ticker: str, company_name: str = "", custom_query: str = "") -> str:
    """Build a strict entity-disambiguated Google News RSS query (never bare short tickers <=4 chars)."""
    q_override = (custom_query or "").strip()
    if q_override:
        return f"{q_override} when:3d"
    tk = ticker.strip().upper()
    comp = (company_name or "").strip()
    if comp:
        return f'"{comp}" OR "{tk} stock" OR "NYSE:{tk}" OR "NASDAQ:{tk}" when:3d'
    return f'"{tk} stock" OR "NYSE:{tk}" OR "NASDAQ:{tk}" when:3d'


def _company_core_phrases(company_name: str) -> list[str]:
    """Derive distinctive lowercase entity phrases from company_name (stripping legal suffixes)."""
    comp = (company_name or "").strip()
    if not comp:
        return []
    cleaned = re.sub(
        r",?\s*\b(inc\.?|corp\.?|corporation|ltd\.?|limited|plc|llc|n\.v\.|s\.a\.|co\.?)\b\.?",
        "",
        comp,
        flags=re.IGNORECASE,
    ).strip()
    phrases: list[str] = []
    if cleaned and len(cleaned) >= 4:
        phrases.append(cleaned.lower())
    # Drop trailing "Group" / "Holdings" if multi-word (e.g. "Nebius Group" -> "nebius")
    stripped_gh = re.sub(r"\s+\b(group|holdings)\b$", "", cleaned, flags=re.IGNORECASE).strip()
    if stripped_gh and len(stripped_gh) >= 5 and stripped_gh.lower() not in phrases:
        phrases.append(stripped_gh.lower())
    return phrases


def is_headline_relevant(
    title: str,
    ticker: str,
    company_name: str = "",
    *,
    is_finnhub: bool = False,
) -> bool:
    """Verify headline entity relevance and reject noise / cross-domain collisions (spec: docs/specs/stock/news-catalyst.md §3)."""
    if not title or NOISE_PATTERN.search(title):
        return False
    tk = ticker.strip().upper()
    exclude_pat = TICKER_EXCLUDE_PATTERNS.get(tk)
    if exclude_pat and exclude_pat.search(title):
        return False
    if is_finnhub:
        return True

    title_lo = title.lower()
    # 1. Explicit company phrase hit (e.g. "nebius", "rocket companies", "bloom energy", "erock")
    for phrase in _company_core_phrases(company_name):
        if re.search(rf"\b{re.escape(phrase)}\b", title_lo):
            return True

    # 2. Explicit parenthetical or exchange-qualified ticker: (EROC), NYSE:RKT, NASDAQ:NBIS
    if re.search(rf"(\({re.escape(tk)}\)|\b(?:NYSE|NASDAQ|AMEX):\s*{re.escape(tk)}\b|\${re.escape(tk)}\b)", title):
        return True

    # 3. Standalone ticker token accompanied by finance context
    if re.search(rf"\b{re.escape(tk)}\b", title) and FINANCE_CONTEXT_RE.search(title):
        return True

    return False


def normalize_headline_key(title: str) -> str:
    """Strip trailing ' - Publisher' / ' | Publisher' suffix and normalize to a deduplication stem."""
    s = (title or "").strip()
    # Strip trailing Google News / aggregator publisher suffix (" - The Motley Fool", " | Reuters")
    m = re.match(r"^(.{18,}?)\s+(?:-|—|\|)\s+([A-Za-z0-9&.,'’\s]{2,45})$", s)
    if m:
        s = m.group(1).strip()
    s = re.sub(r"['’]s\b", "", s)
    norm = re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()
    return norm


HEADLINE_STOPWORDS = frozenset({
    "the", "a", "an", "and", "or", "for", "to", "of", "in", "on", "at", "by", "as", "is", "are",
    "was", "were", "be", "its", "it", "this", "that", "with", "from", "stock", "shares", "inc",
    "corp", "group", "energy", "company", "why", "how", "what", "here", "heres", "after", "amid",
})


def _significant_tokens(stem: str) -> set[str]:
    return {t for t in stem.split() if len(t) >= 2 and t not in HEADLINE_STOPWORDS}


def _token_jaccard(a: str, b: str) -> float:
    ta = _significant_tokens(a) or set(a.split())
    tb = _significant_tokens(b) or set(b.split())
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def _has_non_latin_script(text: str) -> bool:
    """Return True if text contains CJK/Hangul/Cyrillic characters (e.g. Korean aggregator reprints in US RSS)."""
    return bool(re.search(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af\u0400-\u04ff]", text or ""))


def _is_peer_readthrough_headline(
    title: str,
    ticker: str,
    company_name: str,
    peers: list[tuple[str, str]],
) -> bool:
    """Return True when a headline focuses on a peer ticker/name without mentioning the subject entity."""
    if not peers:
        return False
    tk = ticker.strip().upper()
    title_lo = title.lower()
    if re.search(rf"\b{re.escape(tk)}\b", title):
        return False
    for phrase in _company_core_phrases(company_name):
        if re.search(rf"\b{re.escape(phrase)}\b", title_lo):
            return False
    for p_tk, p_name in peers:
        if re.search(rf"\b{re.escape(p_tk)}\b", title):
            return True
        for p_phrase in _company_core_phrases(p_name):
            if re.search(rf"\b{re.escape(p_phrase)}\b", title_lo):
                return True
    return False


def is_primary_entity_headline(title: str, ticker: str, company_name: str = "") -> bool:
    """Return True if headline explicitly names the ticker, company base name, or ticker core product/entity keywords."""
    if not title:
        return False
    tk = (ticker or "").strip().upper()
    if tk and re.search(rf"\b{re.escape(tk)}\b", title):
        return True
    title_lo = title.lower()
    for phrase in _company_core_phrases(company_name):
        if re.search(rf"\b{re.escape(phrase)}\b", title_lo):
            return True
    for kw in TICKER_ENTITY_KEYWORDS.get(tk, ()):
        if re.search(rf"\b{re.escape(kw)}\b", title_lo):
            return True
    return False


def prioritize_catalyst_headlines(
    recent: list[dict[str, Any]],
    ticker: str,
    company_name: str = "",
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Split recent news into (catalyst_hits, other_items), prioritizing primary-entity headlines on mega-cap news floods (>50 items)."""
    catalyst_hits = [n for n in recent if n.get("tags")]
    other_items = [n for n in recent if not n.get("tags")]
    if len(recent) <= 50:
        return catalyst_hits, other_items

    epoch = dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc)

    def _tier(item: dict[str, Any]) -> int:
        is_prim = (
            bool(item["is_primary_entity"])
            if "is_primary_entity" in item
            else is_primary_entity_headline(item.get("title") or "", ticker, company_name)
        )
        is_roundup = bool(ROUNDUP_HEADLINE_RE.search(item.get("title") or ""))
        is_peer = bool(item.get("is_peer_readthrough"))
        if is_prim and not is_roundup and not is_peer:
            return 3
        if is_prim and is_roundup:
            return 2
        if is_peer and not is_roundup:
            return 1
        return 0

    def _rank_bucket(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        scored = [(_tier(it), it.get("published") or epoch, it) for it in items]
        scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
        if sum(1 for t, _, _ in scored if t >= 2) >= 3:
            return [it for t, _, it in scored if t > 0]
        return [it for _, _, it in scored]

    return _rank_bucket(catalyst_hits), _rank_bucket(other_items)


def fetch_news(
    ticker: str,
    now_utc: dt.datetime,
    *,
    deps: StockNewsFetchDeps,
    company_name: str = "",
    api_key: str = "",
    custom_query: str | None = None,
    lookback_hours: int = 48,
    feed_states: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Fetch, disambiguate, deduplicate & classify stock news from Finnhub + Google News RSS (zero Yahoo RSS)."""
    all_items: list[dict[str, Any]] = []
    errors: list[tuple[str, bool]] = []
    fh_key = api_key
    comp = company_name
    lb_hours = lookback_hours
    sources_attempted = 0
    sources_succeeded = 0

    # 1. Finnhub structured company news (when API key is configured)
    if fh_key:
        sources_attempted += 1
        err_before = len(errors)
        fh_items = fetch_finnhub_news(ticker, fh_key, now_utc, deps=deps, errors=errors)
        for it in fh_items:
            it["_is_finnhub"] = True
        all_items.extend(fh_items)
        if len(errors) == err_before:
            sources_succeeded += 1

    # 2. Verified Free RSS: Google News only (Yahoo Finance RSS removed due to cloud-IP 429 blocks)
    q_override = (custom_query or "").strip()
    query = build_google_news_query(ticker, comp, q_override)
    gnews_url = f"https://news.google.com/rss/search?q={urllib.parse.quote(query)}&hl=en-US&gl=US&ceid=US:en"
    sources_attempted += 1
    try:
        raw = deps.http_get(gnews_url)
        rss_items = parse_rss_items(raw, "Google News")
        for it in rss_items:
            it["_is_finnhub"] = False
        all_items.extend(rss_items)
        sources_succeeded += 1
    except Exception as exc:
        reason, retryable = deps.classify_fetch_error(exc)
        errors.append((f"Google News: {reason}", retryable))
        print(f"[warn] Failed to fetch RSS (Google News): {exc}", file=sys.stderr)

    peers = deps.peer_groups.get(ticker.upper(), [])
    # Publisher-suffix-invariant & semantic token-Jaccard deduplication (prefer English Latin publishers)
    kept_stems: list[str] = []
    seen_prefix: set[str] = set()
    deduped: list[dict[str, Any]] = []
    # Prefer Finnhub over Google News, and English Latin publishers over non-Latin reprints when timestamps tie
    for item in sorted(
        all_items,
        key=lambda x: (
            0 if _has_non_latin_script(x.get("source") or "") else 1,
            x["published"] or dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc),
            1 if x.get("_is_finnhub") else 0,
        ),
        reverse=True,
    ):
        is_fh = bool(item.pop("_is_finnhub", False))
        if not is_headline_relevant(item["title"], ticker, comp, is_finnhub=is_fh):
            continue
        if _has_non_latin_script(item.get("source") or "") or _has_non_latin_script(item["title"]):
            # Suppress foreign-script aggregator reprints whenever at least 1 clean English headline exists
            if deduped:
                continue
        stem = normalize_headline_key(item["title"])
        prefix = stem[:70]
        if not stem or prefix in seen_prefix:
            continue
        if len(stem.split()) >= 4 and any(_token_jaccard(stem, prev) >= 0.55 for prev in kept_stems):
            continue
        seen_prefix.add(prefix)
        kept_stems.append(stem)
        tags = [label for label, pattern in CATALYST_RULES if pattern.search(item["title"])]
        item["tags"] = tags
        item["is_peer_readthrough"] = _is_peer_readthrough_headline(item["title"], ticker, comp, peers)
        item["is_primary_entity"] = is_primary_entity_headline(item["title"], ticker, comp)
        deduped.append(item)
    deduped.sort(
        key=lambda x: x["published"] or dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc),
        reverse=True,
    )

    if feed_states is not None:
        if deduped:
            feed_states["news_feed"] = make_feed_state(
                "News (`Finnhub / Google RSS`)",
                "ok",
                as_of=f"{lb_hours}h window",
                detail=f"{len(deduped)} headlines ({sources_succeeded}/{sources_attempted} feeds)",
            )
        elif sources_succeeded == 0 and errors:
            feed_states["news_feed"] = make_feed_state(
                "News (`Finnhub / Google RSS`)",
                "unavailable",
                as_of=f"{lb_hours}h window",
                reason="; ".join(r for r, _ in errors[:2]),
                retryable=any(rt for _, rt in errors),
            )
        else:
            feed_states["news_feed"] = make_feed_state(
                "News (`Finnhub / Google RSS`)",
                "degraded",
                as_of=f"{lb_hours}h window",
                reason="no_matching_headlines",
                retryable=False,
                detail=f"0 headlines ({sources_succeeded}/{sources_attempted} feeds)",
            )
    return deduped

