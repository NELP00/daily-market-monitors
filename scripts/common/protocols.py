"""Layer 0 provider-neutral domain policy objects (stdlib only)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass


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
