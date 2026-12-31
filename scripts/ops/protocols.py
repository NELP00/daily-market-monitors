"""Layer 3 ops orchestration protocols (stdlib only)."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

if TYPE_CHECKING:
    from scripts.ops.run_daily_dag import DagExecutionContext, MonitorRunResult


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

    def run(self, wave: int, ctx: DagExecutionContext) -> list[MonitorRunResult]: ...
