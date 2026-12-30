"""Shared pooled httpx HTTP client with tenacity retry and streaming byte bounds."""

from __future__ import annotations

import atexit
import json
import sys
import threading
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from typing import Any, TypeVar

import httpx
from tenacity import Retrying, retry_if_exception, stop_after_attempt, wait_exponential_jitter, wait_none

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
RETRYABLE_STATUS_CODES = frozenset({408, 429, 500, 502, 503, 504})

_T = TypeVar("_T")
_CLIENT: httpx.Client | None = None
_CLIENT_LOCK = threading.Lock()


def _is_retryable_httpx_exc(exc: BaseException) -> bool:
    """Retry transient timeouts, transport failures, and 408/429/5xx HTTP statuses only."""
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in RETRYABLE_STATUS_CODES
    return isinstance(exc, (httpx.TimeoutException, httpx.TransportError))


def get_http_client() -> httpx.Client:
    """Return a lazily initialized pooled httpx.Client (HTTP/1.1, redirects enabled)."""
    global _CLIENT
    with _CLIENT_LOCK:
        if _CLIENT is None or _CLIENT.is_closed:
            _CLIENT = httpx.Client(
                follow_redirects=True,
                http2=False,
                limits=httpx.Limits(max_connections=24, max_keepalive_connections=12),
            )
        return _CLIENT


def close_http_client() -> None:
    """Close and reset the module-level pooled httpx.Client."""
    global _CLIENT
    with _CLIENT_LOCK:
        if _CLIENT is not None and not _CLIENT.is_closed:
            _CLIENT.close()
        _CLIENT = None


atexit.register(close_http_client)


def run_parallel(tasks: Mapping[str, Callable[[], Any]], *, max_workers: int = 6) -> dict[str, Any]:
    """Run independent callables concurrently and return results in deterministic input key order."""
    if not tasks:
        return {}
    if len(tasks) == 1 or max_workers <= 1:
        return {k: fn() for k, fn in tasks.items()}
    with ThreadPoolExecutor(max_workers=min(max_workers, len(tasks))) as executor:
        futures = {k: executor.submit(fn) for k, fn in tasks.items()}
        return {k: futures[k].result() for k in tasks}


def _run_with_retry(
    fn: Callable[[], _T],
    *,
    retries: int = 3,
    wait_min: float = 0.5,
    wait_max: float = 4.0,
) -> _T:
    attempts = max(1, retries)
    wait_strategy = wait_exponential_jitter(initial=wait_min, max=wait_max) if wait_max > 0 else wait_none()
    for attempt in Retrying(
        reraise=True,
        stop=stop_after_attempt(attempts),
        wait=wait_strategy,
        retry=retry_if_exception(_is_retryable_httpx_exc),
    ):
        with attempt:
            return fn()
    raise RuntimeError("unreachable retry termination")


def read_bounded(resp: httpx.Response, max_bytes: int | None) -> bytes:
    """Read an httpx streaming response body while enforcing an optional byte limit."""
    if max_bytes is None:
        return resp.read()
    chunks: list[bytes] = []
    total = 0
    for chunk in resp.iter_bytes():
        total += len(chunk)
        if total > max_bytes:
            raise ValueError(f"response exceeded {max_bytes} bytes")
        chunks.append(chunk)
    return b"".join(chunks)


_read_bounded = read_bounded


def http_request(
    url: str,
    *,
    data: bytes | None = None,
    headers: dict[str, str] | None = None,
    timeout: int | float = 18,
    method: str | None = None,
    max_bytes: int | None = None,
    retries: int = 3,
    wait_min: float = 0.5,
    wait_max: float = 4.0,
    client: httpx.Client | None = None,
) -> bytes:
    """Execute an HTTP request via httpx + tenacity and return raw response bytes."""
    hdrs = {"User-Agent": DEFAULT_USER_AGENT}
    if headers:
        hdrs.update(headers)
    req_method = method or ("POST" if data is not None else "GET")
    active_client = client if client is not None else get_http_client()

    def _do() -> bytes:
        with active_client.stream(
            req_method,
            url,
            content=data,
            headers=hdrs,
            timeout=float(timeout),
        ) as resp:
            if resp.is_error:
                resp.read()
                resp.raise_for_status()
            return read_bounded(resp, max_bytes)

    return _run_with_retry(_do, retries=retries, wait_min=wait_min, wait_max=wait_max)


def http_get_bytes(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    timeout: int | float = 18,
    max_bytes: int | None = None,
    user_agent: str | None = None,
    accept: str = "application/json, application/xml, text/xml, text/html, text/csv, */*",
    retries: int = 3,
    wait_min: float = 0.5,
    wait_max: float = 4.0,
    client: httpx.Client | None = None,
) -> bytes:
    """Perform an HTTP GET returning raw response bytes."""
    hdrs = {
        "User-Agent": user_agent or DEFAULT_USER_AGENT,
        "Accept": accept,
    }
    if headers:
        hdrs.update(headers)
    return http_request(
        url,
        headers=hdrs,
        timeout=timeout,
        method="GET",
        max_bytes=max_bytes,
        retries=retries,
        wait_min=wait_min,
        wait_max=wait_max,
        client=client,
    )


def http_get_text(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    timeout: int | float = 20,
    encoding: str = "utf-8",
    errors: str = "ignore",
    user_agent: str | None = None,
    retries: int = 3,
    wait_min: float = 0.5,
    wait_max: float = 4.0,
    client: httpx.Client | None = None,
) -> str:
    """Perform an HTTP GET and decode response body as text."""
    return http_get_bytes(
        url,
        headers=headers,
        timeout=timeout,
        user_agent=user_agent,
        retries=retries,
        wait_min=wait_min,
        wait_max=wait_max,
        client=client,
    ).decode(encoding, errors=errors)


def send_webhook(
    webhook_url: str,
    content: str,
    *,
    user_agent: str = DEFAULT_USER_AGENT,
    timeout: int | float = 15,
    max_chars: int | None = 1900,
    retries: int = 3,
    wait_min: float = 0.5,
    wait_max: float = 4.0,
    client: httpx.Client | None = None,
) -> int:
    """POST a Markdown alert summary to a Discord/Slack-compatible webhook."""
    body = content
    if max_chars is not None and len(body) > max_chars:
        body = body[:max_chars] + "\n...(truncated)"
    payload = json.dumps({"content": body, "text": body}).encode("utf-8")
    active_client = client if client is not None else get_http_client()

    def _do() -> int:
        resp = active_client.post(
            webhook_url,
            content=payload,
            headers={"Content-Type": "application/json", "User-Agent": user_agent},
            timeout=float(timeout),
        )
        resp.raise_for_status()
        status = int(resp.status_code)
        print(f"[info] Webhook status: {status}", file=sys.stderr)
        return status

    return _run_with_retry(_do, retries=retries, wait_min=wait_min, wait_max=wait_max)
