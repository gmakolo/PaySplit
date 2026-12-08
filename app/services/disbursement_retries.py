"""Safe, ledger-backed retries for confirmed terminal payout failures."""

from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.allocation_cycle import AllocationBreakdown
from app.models.disbursement import Disbursement, DisbursementAttempt
from app.models.salary_schedule import ScheduleExecution
from app.models.user import User
from app.models.wallet import Wallet
from app.services.kyc import is_eligible_for_disbursement
from app.services.ledger import post_transaction


class DisbursementRetryError(ValueError):
    def __init__(self, code: str, message: str, *, http_status: int = 409):
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status


CONFIRMED_FAILURE_CODES = {"provider_failed", "provider_reversed"}


def retry_failed_disbursement(
    session: Session, *, user_id: UUID, disbursement_id: UUID
) -> Disbursement:
    """Re-reserve and create one immutable successor for a verified failure.

    The source disbursement remains terminal and unchanged. Row locks serialize
    retries per source and per wallet; unique child and ledger idempotency keys
    provide database-level protection if concurrent requests race.
    """
    original = session.scalar(
        select(Disbursement)
        .where(Disbursement.id == disbursement_id, Disbursement.user_id == user_id)
        .with_for_update()
    )
    if original is None:
        raise DisbursementRetryError(
            "disbursement_not_found", "Disbursement not found.", http_status=404
        )
    if original.status != "failed" or original.failure_code not in CONFIRMED_FAILURE_CODES:
        raise DisbursementRetryError(
            "disbursement_not_confirmed_failed",
            "Only provider-confirmed failed or reversed disbursements can be retried.",
        )

    latest_attempt = session.scalar(
        select(DisbursementAttempt)
        .where(DisbursementAttempt.disbursement_id == original.id)
        .order_by(DisbursementAttempt.attempt_number.desc())
        .limit(1)
        .with_for_update()
    )
    if latest_attempt is None or latest_attempt.status != "failed":
        raise DisbursementRetryError(
            "disbursement_outcome_uncertain",
            "The latest transfer attempt is not confirmed terminal failure.",
        )

    existing_retry = session.scalar(
        select(Disbursement.id)
        .where(Disbursement.retry_of_disbursement_id == original.id)
        .with_for_update()
    )
    if existing_retry is not None:
        raise DisbursementRetryError(
            "disbursement_already_retried", "This disbursement already has a retry."
        )

    user = session.get(User, user_id)
    if user is None or not is_eligible_for_disbursement(session, user):
        raise DisbursementRetryError(
            "live_kyc_required",
            "A successful eligible identity verification is required before payout retry.",
            http_status=403,
        )

    wallet = session.scalar(
        select(Wallet).where(Wallet.user_id == user_id).with_for_update()
    )
    if wallet is None:
        raise DisbursementRetryError(
            "wallet_not_found", "Wallet not found.", http_status=404
        )
    if wallet.balance_kobo < original.amount_kobo:
        raise DisbursementRetryError(
            "insufficient_wallet_funds",
            "The wallet no longer has enough funds to retry this payout.",
        )

    reservation_key = f"disbursement-retry-reservation:{original.id}"
    retry = Disbursement(
        user_id=original.user_id,
        allocation_breakdown_id=original.allocation_breakdown_id,
        retry_of_disbursement_id=original.id,
        beneficiary_id=original.beneficiary_id,
        idempotency_key=f"disbursement-retry:{original.id}",
        provider_reference=f"psd_{uuid4().hex}",
        recipient_code=original.recipient_code,
        account_name_snapshot=original.account_name_snapshot,
        bank_code_snapshot=original.bank_code_snapshot,
        account_number_ciphertext=original.account_number_ciphertext,
        amount_kobo=original.amount_kobo,
        status="pending",
    )
    try:
        _journal, created = post_transaction(
            session,
            user_id=user_id,
            idempotency_key=reservation_key,
            transaction_type="disbursement_retry_reservation",
            amount_kobo=original.amount_kobo,
            debit_account="user_wallet",
            credit_account="allocation_payable",
            description="Re-reserve refunded allocation for payout retry",
            reference=str(original.id),
        )
        if not created:
            raise DisbursementRetryError(
                "disbursement_already_retried", "This disbursement already has a retry."
            )
        wallet.balance_kobo -= original.amount_kobo
        session.add(retry)
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        raise DisbursementRetryError(
            "disbursement_already_retried", "This disbursement already has a retry."
        ) from exc

    cycle_id = session.scalar(
        select(AllocationBreakdown.salary_cycle_id).where(
            AllocationBreakdown.id == original.allocation_breakdown_id
        )
    )
    execution = session.scalar(
        select(ScheduleExecution)
        .where(ScheduleExecution.allocation_cycle_id == cycle_id)
        .with_for_update()
    ) if cycle_id is not None else None
    if execution is not None:
        execution.status = "processing"
        execution.last_error_code = None
        execution.completed_at = None
        execution.updated_at = datetime.now(timezone.utc)

    session.flush()
    return retry
