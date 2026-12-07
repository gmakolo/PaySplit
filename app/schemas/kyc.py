"""Public KYC request and response schemas."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, HttpUrl


KycStatus = Literal["pending", "verified", "review", "failed"]


class KYCRequestResponse(BaseModel):
    verification_id: UUID
    status: KycStatus
    verification_url: HttpUrl
    expires_at: datetime | None = None
    sandbox: bool


class KYCStatusResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    verification_id: UUID
    provider_reference_id: str | None
    id_type: str | None
    status: KycStatus
    provider_outcome: str | None
    failure_code: str | None
    sandbox: bool
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None


class DisbursementEligibilityResponse(BaseModel):
    eligible: bool
    reason: str | None
