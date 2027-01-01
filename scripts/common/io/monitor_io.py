"""Shared CLI report output and fault-isolated webhook dispatch helpers."""

from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from scripts.common.transport.http import send_webhook


def emit_report_output(markdown: str, output_path: Path | str | None) -> None:
    """Write Markdown report UTF-8 to output_path when provided, else print to stdout."""
    if output_path:
        Path(output_path).write_text(markdown, encoding="utf-8")
    else:
        print(markdown)


def dispatch_webhook_safe(
    webhook_url: str,
    markdown: str,
    *,
    sender: Callable[[str, str], Any] = send_webhook,
) -> bool:
    """Deliver a webhook summary without failing the monitor run on delivery errors."""
    clean_url = (webhook_url or "").strip()
    if not clean_url:
        return False
    try:
        sender(clean_url, markdown)
        return True
    except Exception as exc:
        print(f"[warn] Webhook delivery failed: {exc}", file=sys.stderr)
        return False
