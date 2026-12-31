"""Layer 1 Gloom Data CDS ingestion schema and adapter."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from scripts.common.core_analysis.cds import CdsObservation


class GloomCdsSnapshot(BaseModel):
    """Validated single-day 5Y CDS print parsed from Gloom Data HTML or JSON-LD."""

    model_config = ConfigDict(extra="forbid")

    date: str
    spread_bp: float
    change_bp: float | None = None
    trades: int | None = None

    def to_observation(self) -> CdsObservation:
        """Convert this vendor-validated snapshot into a provider-neutral CdsObservation."""
        return CdsObservation(
            date=self.date,
            spread_bp=self.spread_bp,
            change_bp=self.change_bp,
            trades=self.trades,
        )
