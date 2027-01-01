"""Shared HTML, JSON-LD, and Finviz scraping helpers backed by BeautifulSoup4."""

from __future__ import annotations

import json
import re
from typing import Any

from bs4 import BeautifulSoup, NavigableString

_BLOCK_TAGS = ("p", "div", "li", "tr", "h1", "h2", "h3", "h4")


def extract_html_tables(html: str) -> list[list[list[str]]]:
    """Return all HTML tables as nested [table][row][cell] stripped strings."""
    soup = BeautifulSoup(html, "html.parser")
    tables: list[list[list[str]]] = []
    for table in soup.find_all("table"):
        rows: list[list[str]] = []
        for tr in table.find_all("tr"):
            cells = [" ".join(cell.get_text().split()) for cell in tr.find_all(["td", "th"])]
            if cells:
                rows.append(cells)
        if rows:
            tables.append(rows)
    return tables


def extract_visible_text(html: str) -> str:
    """Return block-separated visible text excluding <script>, <style>, and <svg>."""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup.find_all(["script", "style", "svg"]):
        tag.decompose()
    for tag in soup.find_all(_BLOCK_TAGS):
        tag.append(NavigableString("\n"))
    return "\n".join(line.strip() for line in soup.get_text("").splitlines() if line.strip())


def parse_finviz_screener_html(
    html: str,
    tickers: list[str],
    *,
    strip_dashes: bool = False,
) -> dict[str, dict[str, str]]:
    """Parse Finviz screener.ashx HTML rows keyed by data-column-id for a homogeneous ticker list."""
    wanted = {t.upper() for t in tickers}
    soup = BeautifulSoup(html, "html.parser")
    out: dict[str, dict[str, str]] = {}

    for row in soup.select('[role="row"]'):
        cell_nodes = row.select("[data-column-id]")
        if not cell_nodes:
            continue
        raw_nodes = {str(el.get("data-column-id")): el for el in cell_nodes if el.get("data-column-id")}
        tk_el = raw_nodes.get("ticker")
        tk: str | None = None
        if tk_el is not None:
            spans = [sp.get_text(strip=True).upper() for sp in tk_el.find_all("span")]
            tk = next((s for s in reversed(spans) if s in wanted), None)
            if not tk:
                plain = tk_el.get_text(strip=True).upper()
                for cand in wanted:
                    if plain == cand or (len(plain) == len(cand) + 1 and plain.endswith(cand)):
                        tk = cand
                        break
        if not tk:
            continue
        cleaned = {cid: " ".join(el.get_text().split()) for cid, el in raw_nodes.items()}
        if strip_dashes:
            cleaned = {k: v for k, v in cleaned.items() if v and v != "-"}
        cleaned["ticker"] = tk
        out[tk] = cleaned
    return out


def extract_finviz_snapshot_cells(
    html: str,
    *,
    table_class: str = "snapshot-table2",
) -> list[str]:
    """Extract stripped text cells from Finviz snapshot-table2 tables (or all <td> cells)."""
    soup = BeautifulSoup(html, "html.parser")
    cells = soup.select(f"table.{table_class} td") if table_class else []
    if not cells:
        cells = soup.find_all("td")
    return [" ".join(td.get_text().split()) for td in cells]


def extract_jsonld_scripts(html: str) -> list[Any]:
    """Extract and JSON-parse all <script type='application/ld+json'> blocks."""
    soup = BeautifulSoup(html, "html.parser")
    parsed: list[Any] = []
    for script in soup.find_all("script", attrs={"type": re.compile(r"application/ld\+json", re.I)}):
        raw = script.string if script.string is not None else script.get_text()
        try:
            parsed.append(json.loads(raw))
        except Exception:
            continue
    return parsed
