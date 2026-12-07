"""Paystack Test Mode disbursement polling with durable leases and attempts."""

from datetime import datetime, timedelta, timezone
import logging
from uuid import UUID

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select, func
from sqlalchemy.orm import Session

from app.config import get_beneficiary_encryption_key
from app.database import SessionLocal, get_engine
from app.models import AllocationCycle, Disbursement, DisbursementAttempt, ScheduleExecution, User
from app.models.allocation_cycle import AllocationBreakdown
from app.services.kyc import is_eligible_for_disbursement
from app.services.ledger import settle_disbursement
from app.services.notifications import create_notification
from app.services.paystack import PaystackClient, PaystackError

LEASE_SECONDS = 45
logger = logging.getLogger("paysplit.disbursement")


async def process_disbursement(disbursement_id: UUID, *, client: PaystackClient | None = None) -> str:
    """Process one pending payout. A stable reference plus provider lookup makes retries safe."""
    session = SessionLocal(bind=get_engine())
    try:
        item = session.scalar(select(Disbursement).where(Disbursement.id == disbursement_id).with_for_update())
        if item is None or item.status != "pending":
            session.rollback()
            return "terminal"
        now = datetime.now(timezone.utc)
        lease = item.processing_until
        if lease is not None and lease > now:
            session.rollback()
            return "leased"
        user = session.get(User, item.user_id)
        number = int(session.scalar(select(func.coalesce(func.max(DisbursementAttempt.attempt_number), 0)).where(
            DisbursementAttempt.disbursement_id == item.id
        )) or 0) + 1
        attempt = DisbursementAttempt(disbursement_id=item.id, attempt_number=number, status="running")
        session.add(attempt)
        item.processing_until = now + timedelta(seconds=LEASE_SECONDS)
        session.commit()  # Persist the claim before any external request.

        if user is None or not is_eligible_for_disbursement(session, user):
            return _finish_attempt(session, item.id, attempt.id, "blocked", "live_kyc_required", release=False)
        if item.bank_code_snapshot != "057" or not item.account_number_ciphertext:
            return _settle_failure(session, item.id, attempt.id, "test_recipient_only")
        try:
            account_number = Fernet(get_beneficiary_encryption_key().encode("ascii")).decrypt(
                item.account_number_ciphertext
            ).decode("ascii")
        except (RuntimeError, ValueError, InvalidToken, UnicodeDecodeError):
            return _settle_failure(session, item.id, attempt.id, "beneficiary_unavailable")
        if account_number != "1000000001":
            return _settle_failure(session, item.id, attempt.id, "test_recipient_only")

        if client is None:
            try:
                client = PaystackClient()
            except RuntimeError:
                return _finish_attempt(session, item.id, attempt.id, "pending", "provider_not_configured", release=False)

        try:
            # Recover a prior timed-out transfer before ever issuing a new request.
            try:
                transfer = await client.verify_test_transfer(item.provider_reference)
            except PaystackError as exc:
                if not exc.not_found:
                    raise
                if not item.recipient_code:
                    recipient = await client.create_test_transfer_recipient(
                        name="PaySplit Test Recipient",
                        account_number=account_number,
                        bank_code=item.bank_code_snapshot,
                    )
                    item.recipient_code = recipient["recipient_code"]
                    session.commit()
                initiated = await client.initiate_test_transfer(
                    amount_kobo=item.amount_kobo,
                    recipient_code=item.recipient_code,
                    reference=item.provider_reference,
                    reason="PaySplit scheduled allocation",
                )
                item.provider_transfer_code = initiated.get("transfer_code")
                session.commit()
                # An initiation response never settles a payout; verify independently.
                transfer = await client.verify_test_transfer(item.provider_reference)
            if (
                transfer.get("domain") != "test"
                or transfer.get("reference") != item.provider_reference
                or transfer.get("currency") != "NGN"
                or transfer.get("amount") != item.amount_kobo
            ):
                # An untrusted or mismatched provider result is ambiguous: do not
                # refund funds until the provider outcome is reconciled.
                return _finish_attempt(session, item.id, attempt.id, "blocked", "provider_mismatch", release=False)
            state = transfer["status"]
            if state == "success":
                fresh = session.scalar(select(Disbursement).where(Disbursement.id == item.id).with_for_update())
                settle_disbursement(session, disbursement_id=item.id, succeeded=True, provider_reference=item.provider_reference)
                _finish_execution(session, fresh, failed=False)
                attempt = session.get(DisbursementAttempt, attempt.id)
                attempt.status, attempt.finished_at = "succeeded", datetime.now(timezone.utc)
                fresh.processing_until = None
                session.commit()
                return "succeeded"
            if state in {"failed", "reversed"}:
                return _settle_failure(session, item.id, attempt.id, f"provider_{state}")
            return _finish_attempt(session, item.id, attempt.id, "pending", "provider_pending", release=False)
        except PaystackError as exc:
            code = "provider_timeout" if exc.retryable else "provider_error"
            # Keep funds reserved and retry by checking this same provider reference.
            return _finish_attempt(session, item.id, attempt.id, "pending", code, release=False)
        except Exception:
            logger.exception("Unexpected payout adapter failure; transfer remains reserved for safe review.")
            session.rollback()
            return _finish_attempt(session, item.id, attempt.id, "blocked", "provider_internal_error", release=False)
    finally:
        session.close()


def _finish_attempt(session: Session, disbursement_id: UUID, attempt_id: UUID, status: str, code: str, *, release: bool) -> str:
    item = session.scalar(select(Disbursement).where(Disbursement.id == disbursement_id).with_for_update())
    attempt = session.get(DisbursementAttempt, attempt_id)
    if attempt:
        attempt.status, attempt.failure_code, attempt.finished_at = status, code, datetime.now(timezone.utc)
    if item and release:
        item.processing_until = None
    elif item and status == "blocked":
        item.processing_until = datetime.now(timezone.utc) + timedelta(hours=6)
    elif item and status == "pending":
        delay = min(3600, 30 * (2 ** min(max(attempt.attempt_number - 1, 0), 7))) if attempt else 60
        item.processing_until = datetime.now(timezone.utc) + timedelta(seconds=delay)
    _finish_execution(session, item, failed=False)
    session.commit()
    return status


def _settle_failure(session: Session, disbursement_id: UUID, attempt_id: UUID, code: str) -> str:
    item = session.scalar(select(Disbursement).where(Disbursement.id == disbursement_id).with_for_update())
    attempt = session.get(DisbursementAttempt, attempt_id)
    if item is not None and item.status == "pending":
        settle_disbursement(session, disbursement_id=item.id, succeeded=False, provider_reference=item.provider_reference, failure_code=code)
        _finish_execution(session, item, failed=True)
        item.processing_until = None
    if attempt:
        attempt.status, attempt.failure_code, attempt.finished_at = "failed", code, datetime.now(timezone.utc)
    session.commit()
    return "failed"


def _finish_execution(session: Session, disbursement: Disbursement | None, *, failed: bool) -> None:
    if disbursement is None:
        return
    cycle_id = session.scalar(select(AllocationCycle.id).join(
        AllocationBreakdown, AllocationCycle.id == AllocationBreakdown.salary_cycle_id,
    ).where(AllocationBreakdown.id == disbursement.allocation_breakdown_id))
    if cycle_id is None:
        return
    execution = session.scalar(select(ScheduleExecution).where(ScheduleExecution.allocation_cycle_id == cycle_id).with_for_update())
    if execution is None:
        return
    states = list(session.scalars(select(Disbursement.status).join(
        AllocationBreakdown, Disbursement.allocation_breakdown_id == AllocationBreakdown.id,
    ).where(AllocationBreakdown.salary_cycle_id == cycle_id)))
    if any(state == "pending" for state in states):
        latest_attempt = select(
            DisbursementAttempt.disbursement_id.label("disbursement_id"),
            func.max(DisbursementAttempt.attempt_number).label("attempt_number"),
        ).group_by(DisbursementAttempt.disbursement_id).subquery()
        blocked_code = session.scalar(select(DisbursementAttempt.failure_code).join(
            Disbursement, DisbursementAttempt.disbursement_id == Disbursement.id,
        ).join(
            AllocationBreakdown, Disbursement.allocation_breakdown_id == AllocationBreakdown.id,
        ).join(
            latest_attempt,
            (DisbursementAttempt.disbursement_id == latest_attempt.c.disbursement_id)
            & (DisbursementAttempt.attempt_number == latest_attempt.c.attempt_number),
        ).where(
            AllocationBreakdown.salary_cycle_id == cycle_id,
            Disbursement.status == "pending",
            DisbursementAttempt.status == "blocked",
        ).order_by(DisbursementAttempt.started_at.desc()).limit(1))
        if blocked_code:
            execution.status = "blocked"
            execution.last_error_code = blocked_code
            execution.completed_at = None
            return
        execution.status, execution.completed_at = "processing", None
    elif any(state == "failed" for state in states):
        execution.status, execution.completed_at = "partially_failed", datetime.now(timezone.utc)
    else:
        execution.status, execution.completed_at = "succeeded", datetime.now(timezone.utc)
    if execution.status in {"succeeded", "partially_failed"}:
        status = execution.status
        create_notification(
            session,
            user_id=execution.user_id,
            idempotency_key=f"allocation-execution-completed:{execution.id}",
            notification_type="allocation_execution_completed",
            title="Allocation execution completed" if status == "succeeded" else "Allocation execution completed with failures",
            message=(
                "All allocation disbursements were confirmed."
                if status == "succeeded"
                else "The allocation cycle finished; failed disbursements were returned to your wallet."
            ),
            resource_type="schedule_execution",
            resource_id=execution.id,
            details={"status": status, "currency": "NGN"},
        )
