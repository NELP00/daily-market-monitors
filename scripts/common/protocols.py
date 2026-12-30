"""Layer 0 segregated protocols and immutable policy objects (stdlib only)."""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class TauricRateLimiter(Protocol):
    """Cross-thread / cross-process sliding-window rate limiter and telemetry sink."""

    def acquire(
        self,
        *,
        max_calls: int,
        window_sec: float,
        now_fn: Callable[[], float],
        sleep_fn: Callable[[float], None],
    ) -> float: ...

    def record_feedback(
        self,
        headers: Mapping[str, str],
        *,
        status_code: int,
        attempt: int,
        max_calls: int,
        window_sec: float,
        now_fn: Callable[[], float],
        record_stats: bool = True,
    ) -> float: ...

    def record_stat(
        self,
        *,
        counter: str = "",
        delta: int = 1,
        add_paced_sec: float = 0.0,
        now_fn: Callable[[], float] = time.time,
        window_sec: float = 62.0,
    ) -> None: ...

    def get_stats(self) -> dict[str, Any]: ...

    def reset_stats(self) -> None: ...

    def reset_all(self) -> None: ...


@runtime_checkable
class TauricResponseCache(Protocol):
    """Positive and terminal-404 negative response cache for Tauric GET requests."""

    def get_positive(
        self,
        path: str,
        *,
        ttl_sec: float,
        max_bytes: int,
        now_fn: Callable[[], float],
    ) -> bytes | None: ...

    def set_positive(
        self,
        path: str,
        data: bytes,
        *,
        ttl_sec: float,
    ) -> None: ...

    def get_negative(
        self,
        path: str,
        *,
        ttl_sec: float,
        now_fn: Callable[[], float],
    ) -> tuple[int, bytes] | None: ...

    def set_negative(
        self,
        path: str,
        status_code: int,
        raw_body: bytes,
        *,
        ttl_sec: float,
    ) -> None: ...


@runtime_checkable
class IssueTracker(Protocol):
    """Rolling GitHub Issue lookup, creation, and comment publisher."""

    def resolve_or_create(self, title: str, body: str, env: dict[str, str]) -> str: ...

    def comment(self, issue_number: str, body_file: Path, env: dict[str, str]) -> None: ...


@runtime_checkable
class ReportPublisher(Protocol):
    """Publish a generated Markdown report artifact and return metadata."""

    def __call__(
        self,
        monitor_id: str,
        input_path: Path,
        *,
        issue_number: int,
        repo: str,
    ) -> Any: ...


@runtime_checkable
class MonitorStage(Protocol):
    """Executable DAG stage contract for polymorphic daily monitor orchestration."""

    @property
    def stage_id(self) -> str: ...

    def run(self, wave: int, ctx: Any) -> list[Any]: ...


@dataclass(frozen=True)
class HysteresisPolicy:
    """Declarative asymmetric hysteresis policy for one monitor directive scale."""

    directive_col: str
    score_col: str
    band_cutoffs: Mapping[int, float]
    date_cols: tuple[str, ...] = ("date",)
    confirm_sessions: int = 2
    freeze_suffix: str = " (no net-new gross adds until confirmed)"
    unavailable_note: str = ""
