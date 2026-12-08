"""KYC status transitions, ownership lookup, and disbursement gate."""

from datetime import datetime, timezone
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.config import demo_sandbox_payouts_enabled
from app.models.kyc import KYCVerification
from app.models.user import User

ALLOWED_OUTCOMES = {
    "verified": "verified",
    "review": "review",
    "mismatch": "failed",
    "not_found": "failed",
    "underage": "failed",
    "face_mismatch": "failed",
    "liveness_failed": "failed",
    "cancelled": "failed",
    "expired": "failed",
}


def get_owned_verification(
    session: Session, user_id: UUID, verification_id: UUID
) -> KYCVerification | None:
    return session.scalar(
        select(KYCVerification).where(
            KYCVerification.id == verification_id,
            KYCVerification.user_id == user_id,
        )
    )


def apply_provider_result(
    session: Session,
    *,
    verification: KYCVerification,
    provider_reference_id: str,
    event_id: str,
    provider_status: str,
    outcome: str,
    id_type: str | None,
    sandbox: bool,
) -> bool:
    """Apply a verified provider outcome; return False for a duplicate event."""
    if session.scalar(
        select(KYCVerification.id).where(KYCVerification.provider_event_id == event_id)
    ) is not None:
        return False
    if verification.provider_reference_id not in (None, provider_reference_id):
        raise ValueError("provider_reference_mismatch")
    if provider_status != "completed" or outcome not in ALLOWED_OUTCOMES:
        raise ValueError("unsupported_provider_result")
    if id_type is not None and id_type not in {"nin", "bvn"}:
        raise ValueError("unsupported_id_type")

    verification.provider_reference_id = provider_reference_id
    verification.provider_event_id = event_id
    verification.id_type = id_type
    verification.provider_outcome = outcome
    verification.status = ALLOWED_OUTCOMES[outcome]
    verification.sandbox = sandbox
    verification.failure_code = None if verification.status in {"verified", "review"} else outcome
    verification.completed_at = datetime.now(timezone.utc)
    verification.updated_at = datetime.now(timezone.utc)
    return True


def is_eligible_for_disbursement(session: Session, user: User) -> bool:
    """Allow live-verified users or an explicit Test Mode demo verification."""
    query = select(KYCVerification.id).where(
        KYCVerification.user_id == user.id,
        KYCVerification.status == "verified",
    )
    if demo_sandbox_payouts_enabled():
        query = query.where(
            or_(KYCVerification.sandbox.is_(False), KYCVerification.sandbox.is_(True))
        )
    else:
        query = query.where(KYCVerification.sandbox.is_(False))
    return session.scalar(query) is not None


def is_eligible_for_dedicated_account(session: Session, user: User) -> bool:
    """Dedicated virtual accounts require a live verified identity, even in demo mode."""
    return session.scalar(
        select(KYCVerification.id).where(
            KYCVerification.user_id == user.id,
            KYCVerification.status == "verified",
            KYCVerification.sandbox.is_(False),
        )
    ) is not None


def require_verified_for_disbursement(session: Session, user: User) -> None:
    if not is_eligible_for_disbursement(session, user):
        raise HTTPException(
            status_code=403,
            detail="A successful eligible identity verification is required before disbursement.",
        )
