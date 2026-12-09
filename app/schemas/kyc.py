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


class SimulatedKYCRequest(BaseModel):
    """Demo-only KYC outcome. No identity numbers, names or images are accepted."""

    model_config = ConfigDict(extra="forbid")

    id_type: Literal["nin", "bvn"] = "nin"
    outcome: Literal["verified", "mismatch", "liveness_failed"] = "verified"


class SimulatedKYCResponse(BaseModel):
    verification_id: UUID
    provider: Literal["simulated"]
    id_type: Literal["nin", "bvn"]
    status: KycStatus
    outcome: str
    sandbox: bool
    completed_at: datetime
    note: str


class DisbursementEligibilityResponse(BaseModel):
    eligible: bool
    reason: str | None
