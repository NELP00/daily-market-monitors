"""Layer 0 provider-neutral ICE BofA corporate credit OAS ladder analysis (stdlib only)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum

CREDIT_OAS_SERIES_PREFIX = "ice_bofa_oas"

# Regime thresholds in basis points (Option A: L0 owns cutoffs, L2 owns narrative).
CREDIT_CCC_TAIL_BP = 1000.0
CREDIT_CCC_BB_TAIL_BP = 700.0
CREDIT_BB_WIDE_BP = 350.0


class CreditRegime(StrEnum):
    """Canonical broad corporate credit OAS regime buckets."""

    ORDERLY = "ORDERLY"
    BROAD_HY_WIDENING = "BROAD_HY_WIDENING"
    TAIL_DECOMPRESSION = "TAIL_DECOMPRESSION"


@dataclass(frozen=True, slots=True)
class CreditLadder:
    """Canonical credit OAS rating ladder with all tier values expressed in basis points."""

    tiers_bp: Mapping[str, float]
    as_of: str = ""


@dataclass(frozen=True, slots=True)
class CreditLadderSpreads:
    """Derived inter-tier credit spreads in basis points."""

    ccc_bb_bp: float | None
    hy_ig_bp: float | None


def compute_ladder_spreads(ladder: CreditLadder, *, decimals: int = 1) -> CreditLadderSpreads:
    """Compute CCC-BB and HY-IG (BB-BBB) spreads from a bps-normalized credit ladder."""
    tiers = ladder.tiers_bp
    bbb = tiers.get("BBB")
    bb = tiers.get("BB")
    ccc = tiers.get("CCC")
    ccc_bb_bp = round(ccc - bb, decimals) if (ccc is not None and bb is not None) else None
    hy_ig_bp = round(bb - bbb, decimals) if (bb is not None and bbb is not None) else None
    return CreditLadderSpreads(ccc_bb_bp=ccc_bb_bp, hy_ig_bp=hy_ig_bp)


def classify_credit_regime(
    ladder: CreditLadder,
    *,
    ccc_bb_bp: float | None = None,
) -> CreditRegime:
    """Classify a bps-normalized credit OAS ladder into its canonical regime."""
    tiers = ladder.tiers_bp
    ccc = tiers.get("CCC")
    bb = tiers.get("BB")
    if ccc_bb_bp is None and ccc is not None and bb is not None:
        ccc_bb_bp = ccc - bb
    if (ccc is not None and ccc >= CREDIT_CCC_TAIL_BP) or (
        ccc_bb_bp is not None and ccc_bb_bp >= CREDIT_CCC_BB_TAIL_BP
    ):
        return CreditRegime.TAIL_DECOMPRESSION
    if bb is not None and bb >= CREDIT_BB_WIDE_BP:
        return CreditRegime.BROAD_HY_WIDENING
    return CreditRegime.ORDERLY
