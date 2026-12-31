"""Layer 0 provider-neutral single-name CDS observation model (stdlib only)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class CdsObservation:
    """Canonical single-session 5Y CDS observation independent of data vendor."""

    date: str
    spread_bp: float
    change_bp: float | None = None
    trades: int | None = None
