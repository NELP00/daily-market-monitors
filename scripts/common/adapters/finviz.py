"""Shared Finviz multi-view screener URL builder and fetch orchestrator adapter."""

from __future__ import annotations

import time
from collections.abc import Callable, Collection, Sequence

from scripts.common.adapters.html_parsers import parse_finviz_screener_html
from scripts.common.transport.errors import is_http_auth_or_blocked


def build_finviz_screener_url(
    view: str,
    tickers: Sequence[str],
    *,
    columns: str = "",
) -> str:
    """Build a Finviz screener.ashx URL for a homogeneous ticker list (all stocks or all ETFs)."""
    url = f"https://finviz.com/screener.ashx?v={view}&t={','.join(tickers)}"
    if columns:
        url += f"&c={columns}"
    return url


def fetch_finviz_screener_views(
    tickers: Sequence[str],
    views: Sequence[str],
    *,
    fetch_html: Callable[[str], str],
    keep_keys: Collection[str] | None = None,
    columns: str = "",
    delay_sec: float = 0.35,
    sleep_fn: Callable[[float], None] = time.sleep,
    strip_dashes: bool = True,
    stop_on_blocked: bool = True,
    on_error: Callable[[str, Exception], None] | None = None,
) -> dict[str, dict[str, str]]:
    """Fetch and merge one or more Finviz screener views using an injectable HTML fetcher."""
    ticker_list = list(tickers)
    if not ticker_list or not views:
        return {}
    out: dict[str, dict[str, str]] = {}
    for idx, view in enumerate(views):
        if idx > 0 and delay_sec > 0:
            sleep_fn(delay_sec)
        url = build_finviz_screener_url(view, ticker_list, columns=columns)
        try:
            html = fetch_html(url)
            parsed = parse_finviz_screener_html(html, ticker_list, strip_dashes=strip_dashes)
        except Exception as exc:
            if on_error is not None:
                on_error(view, exc)
                if stop_on_blocked and is_http_auth_or_blocked(exc):
                    break
                continue
            raise
        for tk, cleaned in parsed.items():
            rec = out.setdefault(tk, {})
            if keep_keys is not None:
                for key in keep_keys:
                    val = cleaned.get(key)
                    if val and (not strip_dashes or val != "-"):
                        rec[key] = val
            else:
                for key, val in cleaned.items():
                    if val and (not strip_dashes or val != "-"):
                        rec[key] = val
    return out
