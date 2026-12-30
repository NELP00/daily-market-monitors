"""Shared bounded thread-pool execution and isolated feed-state fan-out helpers."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from typing import Any, TypeVar

_T = TypeVar("_T")


def run_parallel(tasks: Mapping[str, Callable[[], _T]], *, max_workers: int = 6) -> dict[str, _T]:
    """Run independent callables concurrently and return results in deterministic input key order."""
    if not tasks:
        return {}
    if len(tasks) == 1 or max_workers <= 1:
        return {k: fn() for k, fn in tasks.items()}
    with ThreadPoolExecutor(max_workers=min(max_workers, len(tasks))) as executor:
        futures = {k: executor.submit(fn) for k, fn in tasks.items()}
        return {k: futures[k].result() for k in tasks}


def collect_feeds_parallel(
    tasks: Mapping[str, Callable[[dict[str, dict[str, Any]]], Any]],
    *,
    max_workers: int = 6,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """Run feed collectors with per-worker isolated feed_states dicts and merge deterministically."""

    def _run_one(fn: Callable[[dict[str, dict[str, Any]]], Any]) -> Callable[[], tuple[Any, dict[str, dict[str, Any]]]]:
        def _call() -> tuple[Any, dict[str, dict[str, Any]]]:
            local_fs: dict[str, dict[str, Any]] = {}
            return fn(local_fs), local_fs

        return _call

    raw_results = run_parallel({k: _run_one(fn) for k, fn in tasks.items()}, max_workers=max_workers)
    values: dict[str, Any] = {}
    merged_states: dict[str, dict[str, Any]] = {}
    for k in tasks:
        val, local_fs = raw_results[k]
        values[k] = val
        merged_states.update(local_fs)
    return values, merged_states
