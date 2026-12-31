"""Layer 1 Pydantic v2 schemas for api.tauric.ai error envelopes."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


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
