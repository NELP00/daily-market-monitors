"""Canonical positive and terminal-404 negative disk cache for Tauric GET requests."""

from __future__ import annotations

import hashlib
import json
import os
import threading
import urllib.parse
from collections.abc import Callable
from pathlib import Path

from pydantic import ValidationError

from scripts.common.core_analysis.parsing import clean_text
from scripts.common.tauric.schemas import TauricErrorEnvelope

# 30m outlasts the 20m daily DAG workflow timeout so early wave cache entries never expire mid-run.
TAURIC_DEFAULT_CACHE_TTL_SEC = 1800.0
TAURIC_NEG_CACHE_MAX_BYTES = 4096

_TAURIC_CACHE_LOCK = threading.Lock()


def default_cache_dir() -> Path:
    """Resolve the default Tauric HTTP disk cache directory."""
    return Path(os.getenv("TAURIC_CACHE_DIR", "/tmp/dmm_tauric_http_cache"))


def default_cache_ttl() -> float:
    """Resolve the default Tauric HTTP disk cache TTL in seconds."""
    raw = os.getenv("TAURIC_CACHE_TTL_SEC", "").strip()
    if raw:
        try:
            return max(0.0, float(raw))
        except ValueError:
            pass
    return TAURIC_DEFAULT_CACHE_TTL_SEC


def canonicalize_tauric_cache_key(path: str) -> str:
    """Normalize a Tauric relative path by sorting query parameters for deterministic cache keys."""
    parts = urllib.parse.urlsplit(path)
    if not parts.query:
        return parts.path
    sorted_pairs = sorted(urllib.parse.parse_qsl(parts.query, keep_blank_values=True))
    query = urllib.parse.urlencode(sorted_pairs, doseq=True)
    return f"{parts.path}?{query}" if query else parts.path


def extract_tauric_error_envelope(raw: bytes) -> tuple[str, str] | None:
    """Extract (error_code, retry_hint) from a Tauric JSON error envelope, or None if malformed."""
    try:
        body = json.loads(raw.decode("utf-8", errors="replace"))
        env = TauricErrorEnvelope.model_validate(body)
        err_code = clean_text(env.error.code)
        retry_hint = clean_text(env.error.retry).lower()
        return err_code, retry_hint
    except (UnicodeDecodeError, json.JSONDecodeError, ValidationError, TypeError, ValueError):
        return None


def _cache_digest(path: str) -> str:
    return hashlib.sha256(canonicalize_tauric_cache_key(path).encode("utf-8")).hexdigest()


class FileTauricCache:
    """Atomic file-backed cache implementing the TauricResponseCache protocol."""

    def __init__(self, cache_dir: Path | None = None) -> None:
        self.cache_dir = cache_dir

    def get_positive(
        self,
        path: str,
        *,
        ttl_sec: float,
        max_bytes: int,
        now_fn: Callable[[], float],
    ) -> bytes | None:
        if self.cache_dir is None or ttl_sec <= 0:
            return None
        digest = _cache_digest(path)
        target = self.cache_dir / f"{digest}.bin"
        with _TAURIC_CACHE_LOCK:
            try:
                st = target.stat()
                age = float(now_fn()) - st.st_mtime
                if age < 0 or age > ttl_sec:
                    return None
                data = target.read_bytes()
                return data if len(data) <= max_bytes else None
            except OSError:
                return None

    def set_positive(
        self,
        path: str,
        data: bytes,
        *,
        ttl_sec: float,
    ) -> None:
        if self.cache_dir is None or ttl_sec <= 0:
            return
        digest = _cache_digest(path)
        target = self.cache_dir / f"{digest}.bin"
        tmp_path = self.cache_dir / f".{digest}.{os.getpid()}.{threading.get_ident()}.tmp"
        with _TAURIC_CACHE_LOCK:
            try:
                self.cache_dir.mkdir(parents=True, exist_ok=True)
                tmp_path.write_bytes(data)
                os.replace(tmp_path, target)
            except OSError:
                try:
                    if tmp_path.exists():
                        tmp_path.unlink()
                except OSError:
                    pass

    def get_negative(
        self,
        path: str,
        *,
        ttl_sec: float,
        now_fn: Callable[[], float],
    ) -> tuple[int, bytes] | None:
        if self.cache_dir is None or ttl_sec <= 0:
            return None
        digest = _cache_digest(path)
        target = self.cache_dir / f"{digest}.neg.json"
        with _TAURIC_CACHE_LOCK:
            try:
                st = target.stat()
                age = float(now_fn()) - st.st_mtime
                if age < 0 or age > ttl_sec:
                    return None
                blob = json.loads(target.read_text(encoding="utf-8"))
                if not isinstance(blob, dict):
                    return None
                status = blob.get("status")
                body = blob.get("body")
                if status == 404 and isinstance(body, str):
                    return (404, body.encode("utf-8"))
                return None
            except (OSError, json.JSONDecodeError, ValueError):
                return None

    def set_negative(
        self,
        path: str,
        status_code: int,
        raw_body: bytes,
        *,
        ttl_sec: float,
    ) -> None:
        """Cache terminal 404 responses with retry=='never' (e.g. not_supported/not_published)."""
        if self.cache_dir is None or ttl_sec <= 0 or status_code != 404:
            return
        bounded = raw_body[:TAURIC_NEG_CACHE_MAX_BYTES]
        parsed = extract_tauric_error_envelope(bounded)
        if parsed is None or parsed[1] != "never":
            return
        digest = _cache_digest(path)
        target = self.cache_dir / f"{digest}.neg.json"
        tmp_path = self.cache_dir / f".{digest}.neg.{os.getpid()}.{threading.get_ident()}.tmp"
        payload = json.dumps({"status": 404, "body": bounded.decode("utf-8", errors="replace")})
        with _TAURIC_CACHE_LOCK:
            try:
                self.cache_dir.mkdir(parents=True, exist_ok=True)
                tmp_path.write_text(payload, encoding="utf-8")
                os.replace(tmp_path, target)
            except OSError:
                try:
                    if tmp_path.exists():
                        tmp_path.unlink()
                except OSError:
                    pass
