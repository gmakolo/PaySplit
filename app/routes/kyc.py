"""Ninja hosted-KYC submission, status, and signed webhook endpoints."""

import hashlib
import hmac
import json
from datetime import datetime, timezone
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import demo_sandbox_payouts_enabled, get_ninja_settings
from app.database import get_db
from app.models.kyc import KYCVerification
from app.models.user import User
from app.routes.dependencies import get_current_user
from app.schemas.kyc import (
    DisbursementEligibilityResponse,
    KYCRequestResponse,
    KYCStatusResponse,
    SimulatedKYCRequest,
    SimulatedKYCResponse,
)
from app.services.kyc import (
    ALLOWED_OUTCOMES,
    apply_provider_result,
    get_owned_verification,
    is_eligible_for_disbursement,
)
from app.services.ninja_kyc import NinjaKycClient, NinjaProviderError

router = APIRouter(prefix="/kyc", tags=["kyc"])


class NinjaWebhookData(BaseModel):
    model_config = ConfigDict(extra="ignore")

    verification_id: str = Field(pattern=r"^vs_[A-Za-z0-9]+$")
    flow_id: str = Field(pattern=r"^vf_[A-Za-z0-9]+$")
    customer_ref: UUID
    status: Literal["completed"]
    outcome: str = Field(min_length=1, max_length=32)
    id_type: str | None = None
    sandbox: bool


class NinjaWebhookPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    event: Literal["verification.completed"]
    event_id: str = Field(min_length=1, max_length=128)
    data: NinjaWebhookData


def _public_status(record: KYCVerification) -> KYCStatusResponse:
    return KYCStatusResponse(
        verification_id=record.id,
        provider_reference_id=record.provider_reference_id,
        id_type=record.id_type,
        status=record.status,
        provider_outcome=record.provider_outcome,
        failure_code=record.failure_code,
        sandbox=record.sandbox,
        created_at=record.created_at,
        updated_at=record.updated_at,
        completed_at=record.completed_at,
    )


@router.post("/requests", response_model=KYCRequestResponse, status_code=status.HTTP_201_CREATED)
def create_kyc_request(
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db)],
) -> KYCRequestResponse:
    """Create a hosted KYC link; the user enters identity data directly at Ninja."""
    record = KYCVerification(user_id=current_user.id, provider="ninja", status="pending", sandbox=True)
    session.add(record)
    session.commit()
    session.refresh(record)

    try:
        provider_link = NinjaKycClient().create_link(str(record.id))
    except NinjaProviderError as exc:
        record.status = "failed"
        record.failure_code = exc.code
        record.updated_at = datetime.now(timezone.utc)
        session.commit()
        if exc.code == "provider_not_configured":
            raise HTTPException(status_code=503, detail="KYC provider is not configured.") from exc
        if exc.timeout:
            raise HTTPException(status_code=504, detail="KYC provider request timed out.") from exc
        raise HTTPException(status_code=502, detail="KYC provider request failed.") from exc

    record.provider_reference_id = provider_link.id
    session.commit()
    return KYCRequestResponse(
        verification_id=record.id,
        status="pending",
        verification_url=provider_link.url,
        expires_at=provider_link.expires_at,
        sandbox=True,
    )


@router.post("/simulate", response_model=SimulatedKYCResponse, status_code=status.HTTP_201_CREATED)
def simulate_kyc(
    payload: SimulatedKYCRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db)],
) -> SimulatedKYCResponse:
    """Record a simulated KYC outcome for the Test Mode demo only.

    Ninja's hosted KYC flows require a registered-business account, so the demo
    deployment cannot obtain a real sandbox result. This endpoint exists only
    when DEMO_ALLOW_SANDBOX_KYC_PAYOUTS=true with a Paystack Test Mode key. The
    record is stored as provider "simulated" with sandbox=true: it can unlock
    the Paystack Test Mode payout gate, never a dedicated virtual account or
    any live money movement. It accepts no identity numbers, names or images.
    """
    if not demo_sandbox_payouts_enabled():
        raise HTTPException(status_code=404, detail="Not found.")
    now = datetime.now(timezone.utc)
    status_value = ALLOWED_OUTCOMES[payload.outcome]
    record = KYCVerification(
        user_id=current_user.id,
        provider="simulated",
        status=status_value,
        id_type=payload.id_type,
        provider_outcome=payload.outcome,
        failure_code=None if status_value == "verified" else payload.outcome,
        sandbox=True,
        completed_at=now,
    )
    session.add(record)
    session.commit()
    session.refresh(record)
    return SimulatedKYCResponse(
        verification_id=record.id,
        provider="simulated",
        id_type=payload.id_type,
        status=record.status,
        outcome=payload.outcome,
        sandbox=True,
        completed_at=now,
        note="Simulated KYC for the Paystack Test Mode demo only; not real identity evidence.",
    )


@router.get("/requests/{verification_id}", response_model=KYCStatusResponse)
def get_kyc_status(
    verification_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db)],
) -> KYCStatusResponse:
    record = get_owned_verification(session, current_user.id, verification_id)
    if record is None:
        raise HTTPException(status_code=404, detail="KYC verification not found.")
    return _public_status(record)


@router.get("/disbursement-eligibility", response_model=DisbursementEligibilityResponse)
def disbursement_eligibility(
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db)],
) -> DisbursementEligibilityResponse:
    eligible = is_eligible_for_disbursement(session, current_user)
    return DisbursementEligibilityResponse(
        eligible=eligible,
        reason=None if eligible else "successful_live_identity_verification_required",
    )


@router.post("/webhooks/ninja", include_in_schema=False)
async def receive_ninja_webhook(request: Request, session: Annotated[Session, Depends(get_db)]):
    """Verify Ninja's HMAC signature and apply only documented completion outcomes."""
    raw_body = await request.body()
    signature = request.headers.get("X-Ninja-Signature", "")
    try:
        _, _, configured_flow_id, webhook_secret = get_ninja_settings()
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail="KYC webhook is not configured.") from exc

    expected = "hmac-sha256=" + hmac.new(
        webhook_secret.encode("utf-8"), raw_body, hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(expected, signature):
        raise HTTPException(status_code=401, detail="Invalid webhook signature.")

    try:
        payload = NinjaWebhookPayload.model_validate_json(raw_body)
    except (ValidationError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Invalid KYC webhook payload.") from exc

    data = payload.data
    if data.flow_id != configured_flow_id or data.sandbox is not True:
        raise HTTPException(status_code=400, detail="Unexpected KYC provider flow or environment.")

    record = session.get(KYCVerification, data.customer_ref)
    if record is None:
        raise HTTPException(status_code=404, detail="KYC verification not found.")
    try:
        applied = apply_provider_result(
            session,
            verification=record,
            provider_reference_id=data.verification_id,
            event_id=payload.event_id,
            provider_status=data.status,
            outcome=data.outcome,
            id_type=data.id_type,
            sandbox=data.sandbox,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Unsupported KYC provider result.") from exc

    if applied:
        session.commit()
    return {"received": True, "duplicate": not applied}
