"""Validated Pydantic v2 schemas for monitor ingestion boundaries and artifacts."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class FeedState(BaseModel):
    """Structured provenance record ({source, status, as_of, reason, retryable, detail})."""

    model_config = ConfigDict(extra="ignore")

    source: str
    status: str
    as_of: str = ""
    reason: str = ""
    retryable: bool = False
    detail: str = ""


class TauricErrorDetail(BaseModel):
    """Inner error payload from api.tauric.ai error envelopes."""

    model_config = ConfigDict(extra="ignore")

    code: str = ""
    retry: str = ""
    message: str = ""


class TauricErrorEnvelope(BaseModel):
    """Top-level JSON error envelope returned by api.tauric.ai."""

    model_config = ConfigDict(extra="ignore")

    error: TauricErrorDetail


class WatchlistItem(BaseModel):
    """Validated entry from data/watchlist.json."""

    model_config = ConfigDict(extra="allow")

    ticker: str
    companyName: str = ""
    cik: str = ""

    @field_validator("ticker", mode="before")
    @classmethod
    def _normalize_ticker(cls, value: object) -> str:
        cleaned = str(value or "").strip().upper()
        if not cleaned:
            raise ValueError("watchlist item ticker cannot be empty")
        return cleaned

    @field_validator("companyName", "cik", mode="before")
    @classmethod
    def _normalize_str(cls, value: object) -> str:
        return str(value or "").strip()


class ReportIndexEntry(BaseModel):
    """Validated metadata entry in data/reports/index.json."""

    model_config = ConfigDict(extra="forbid")

    issueNumber: int = Field(ge=0)
    issueUrl: str
    updatedAt: str


class GloomCdsSnapshot(BaseModel):
    """Validated single-day 5Y CDS print parsed from Gloom Data HTML or JSON-LD."""

    model_config = ConfigDict(extra="forbid")

    date: str
    spread_bp: float
    change_bp: float | None = None
    trades: int | None = None


FeedStatus = Literal["ok", "degraded", "unavailable"]
