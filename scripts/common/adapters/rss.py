"""Shared RSS XML parsing and Google News RSS URL builder adapter."""

from __future__ import annotations

import datetime as dt
import email.utils
import html as html_lib
import urllib.parse
import xml.etree.ElementTree as ET
from dataclasses import dataclass


@dataclass(frozen=True)
class RssEntry:
    """Normalized RSS <item> record."""

    title: str
    link: str
    source: str
    published: dt.datetime | None
    raw_pub_date: str


def build_google_news_rss_url(
    query: str,
    *,
    hl: str = "en-US",
    gl: str = "US",
    ceid: str = "US:en",
) -> str:
    """Build a properly encoded Google News RSS search URL."""
    params = urllib.parse.urlencode({"q": query, "hl": hl, "gl": gl, "ceid": ceid})
    return f"https://news.google.com/rss/search?{params}"


def parse_rss_feed(
    xml_payload: bytes | str,
    *,
    default_source: str = "News",
    strip_source_suffix: bool = False,
    unescape_html: bool = False,
) -> list[RssEntry]:
    """Parse RSS XML items into normalized RssEntry values with UTC publication timestamps."""
    root = ET.fromstring(xml_payload)
    entries: list[RssEntry] = []
    for item in root.findall(".//item"):
        raw_title = (item.findtext("title") or "").strip()
        title = html_lib.unescape(raw_title) if unescape_html else raw_title
        link = (item.findtext("link") or "").strip()
        pub_raw = (item.findtext("pubDate") or "").strip()
        source_el = item.find("source")
        raw_src = source_el.text.strip() if source_el is not None and source_el.text else ""
        if unescape_html and raw_src:
            raw_src = html_lib.unescape(raw_src)
        source = raw_src or default_source
        if strip_source_suffix and raw_src and title.endswith(f" - {raw_src}"):
            title = title[: -(len(raw_src) + 3)].strip()

        pub_dt: dt.datetime | None = None
        if pub_raw:
            try:
                parsed = email.utils.parsedate_to_datetime(pub_raw)
                pub_dt = (
                    parsed.astimezone(dt.timezone.utc)
                    if parsed.tzinfo is not None
                    else parsed.replace(tzinfo=dt.timezone.utc)
                )
            except Exception:
                pub_dt = None

        entries.append(
            RssEntry(
                title=title,
                link=link,
                source=source,
                published=pub_dt,
                raw_pub_date=pub_raw,
            )
        )
    return entries
