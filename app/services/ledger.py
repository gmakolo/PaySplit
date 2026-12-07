"""Append-only financial postings, account history, and wallet reconciliation."""

from dataclasses import dataclass
from datetime import datetime, timezone
import re
from uuid import UUID

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session, selectinload

from app.models.disbursement import Disbursement
from app.models.ledger import LedgerEntry, LedgerTransaction
from app.models.wallet import Wallet
from app.services.allocation_engine import MAX_MONEY_KOBO
from app.services.notifications import create_notification


class LedgerError(ValueError):
    pass


@dataclass(frozen=True)
class Reconciliation:
    wallet_balance_kobo: int
    ledger_balance_kobo: int
    difference_kobo: int
    unbalanced_transactions: int
    reconciled: bool


def _positive_amount(amount_kobo: int) -> None:
    if type(amount_kobo) is not int or not 0 < amount_kobo <= MAX_MONEY_KOBO:
        raise LedgerError("Ledger amounts must be positive integer kobo within the supported range.")


def post_transaction(
    session: Session,
    *,
    user_id: UUID,
    idempotency_key: str,
    transaction_type: str,
    amount_kobo: int,
    debit_account: str,
    credit_account: str,
    description: str,
    reference: str | None = None,
) -> tuple[LedgerTransaction, bool]:
    """Post one balanced journal exactly once; return (journal, newly_created)."""
    _positive_amount(amount_kobo)
    if debit_account == credit_account:
        raise LedgerError("A balanced transaction must use distinct accounts.")
    if not idempotency_key or len(idempotency_key) > 160:
        raise LedgerError("A valid idempotency key is required for ledger transactions.")
    existing = session.scalar(
        select(LedgerTransaction)
        .options(selectinload(LedgerTransaction.entries))
        .where(LedgerTransaction.user_id == user_id, LedgerTransaction.idempotency_key == idempotency_key)
    )
    if existing is not None:
        existing_sides = {(e.account_code, e.side, e.amount_kobo) for e in existing.entries}
        requested_sides = {
            (debit_account, "debit", amount_kobo),
            (credit_account, "credit", amount_kobo),
        }
        if (
            existing.transaction_type != transaction_type
            or existing.amount_kobo != amount_kobo
            or existing.status != "posted"
            or existing_sides != requested_sides
        ):
            raise LedgerError("Idempotency key was already used for a different ledger transaction.")
        return existing, False

    transaction = LedgerTransaction(
        user_id=user_id,
        idempotency_key=idempotency_key,
        transaction_type=transaction_type,
        status="posted",
        amount_kobo=amount_kobo,
        debit_total_kobo=amount_kobo,
        credit_total_kobo=amount_kobo,
        description=description,
        reference=reference,
    )
    session.add(transaction)
    session.flush()
    session.add_all(
        [
            LedgerEntry(
                transaction_id=transaction.id, user_id=user_id, account_code=debit_account,
                side="debit", amount_kobo=amount_kobo,
            ),
            LedgerEntry(
                transaction_id=transaction.id, user_id=user_id, account_code=credit_account,
                side="credit", amount_kobo=amount_kobo,
            ),
        ]
    )
    session.flush()
    return transaction, True


def record_failed_transaction(
    session: Session,
    *,
    user_id: UUID,
    idempotency_key: str,
    transaction_type: str,
    amount_kobo: int,
    description: str,
    reference: str | None = None,
) -> tuple[LedgerTransaction, bool]:
    """Record a failed attempt as a balanced zero-posting event (no money moved)."""
    _positive_amount(amount_kobo)
    existing = session.scalar(
        select(LedgerTransaction).where(
            LedgerTransaction.user_id == user_id,
            LedgerTransaction.idempotency_key == idempotency_key,
        )
    )
    if existing is not None:
        if (
            existing.status != "failed"
            or existing.amount_kobo != amount_kobo
            or existing.transaction_type != transaction_type
        ):
            raise LedgerError("Idempotency key was already used for a different ledger transaction.")
        return existing, False
    transaction = LedgerTransaction(
        user_id=user_id,
        idempotency_key=idempotency_key,
        transaction_type=transaction_type,
        status="failed",
        amount_kobo=amount_kobo,
        debit_total_kobo=0,
        credit_total_kobo=0,
        description=description,
        reference=reference,
    )
    session.add(transaction)
    session.flush()
    return transaction, True


def reconcile_wallet(session: Session, user_id: UUID) -> Reconciliation:
    wallet = session.get(Wallet, user_id)
    if wallet is None:
        raise LedgerError("Wallet not found.")
    ledger_balance = session.scalar(
        select(
            func.coalesce(
                func.sum(
                    case(
                        (LedgerEntry.side == "credit", LedgerEntry.amount_kobo),
                        else_=-LedgerEntry.amount_kobo,
                    )
                ),
                0,
            )
        ).where(LedgerEntry.user_id == user_id, LedgerEntry.account_code == "user_wallet")
    )
    ledger_balance = int(ledger_balance)
    difference = wallet.balance_kobo - ledger_balance
    posted_entries = (
        select(
            LedgerEntry.transaction_id.label("transaction_id"),
            func.sum(case((LedgerEntry.side == "debit", LedgerEntry.amount_kobo), else_=0)).label("debits"),
            func.sum(case((LedgerEntry.side == "credit", LedgerEntry.amount_kobo), else_=0)).label("credits"),
        )
        .where(LedgerEntry.user_id == user_id)
        .group_by(LedgerEntry.transaction_id)
        .subquery()
    )
    mismatches = session.scalar(
        select(func.count())
        .select_from(LedgerTransaction)
        .outerjoin(posted_entries, posted_entries.c.transaction_id == LedgerTransaction.id)
        .where(
            LedgerTransaction.user_id == user_id,
            (
                (LedgerTransaction.status == "posted")
                & (
                    (func.coalesce(posted_entries.c.debits, 0) != LedgerTransaction.debit_total_kobo)
                    | (func.coalesce(posted_entries.c.credits, 0) != LedgerTransaction.credit_total_kobo)
                    | (func.coalesce(posted_entries.c.debits, 0) != func.coalesce(posted_entries.c.credits, 0))
                )
            )
            | (
                (LedgerTransaction.status == "failed")
                & (posted_entries.c.transaction_id.is_not(None))
            ),
        )
    )
    unbalanced = int(mismatches or 0)
    return Reconciliation(wallet.balance_kobo, ledger_balance, difference, unbalanced, difference == 0 and unbalanced == 0)


def list_transactions(session: Session, user_id: UUID, *, limit: int = 100, offset: int = 0) -> list[LedgerTransaction]:
    return list(
        session.scalars(
            select(LedgerTransaction)
            .options(selectinload(LedgerTransaction.entries))
            .where(LedgerTransaction.user_id == user_id)
            .order_by(LedgerTransaction.created_at.desc(), LedgerTransaction.id.desc())
            .limit(limit)
            .offset(offset)
        )
    )


def settle_disbursement(
    session: Session,
    *,
    disbursement_id: UUID,
    succeeded: bool,
    provider_reference: str | None = None,
    failure_code: str | None = None,
) -> Disbursement:
    """Apply a trusted payout-adapter result; this function sends no transfer."""
    disbursement = session.scalar(
        select(Disbursement).where(Disbursement.id == disbursement_id).with_for_update()
    )
    if disbursement is None:
        raise LedgerError("Disbursement not found.")
    if disbursement.status != "pending":
        if disbursement.status == ("succeeded" if succeeded else "failed"):
            return disbursement
        raise LedgerError("A terminal disbursement cannot be changed.")
    if succeeded and not provider_reference:
        raise LedgerError("Successful disbursements require a provider reference.")
    if failure_code and re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", failure_code) is None:
        raise LedgerError("Failure code must be a sanitized provider code.")

    now = datetime.now(timezone.utc)
    if succeeded:
        post_transaction(
            session,
            user_id=disbursement.user_id,
            idempotency_key=f"disbursement-success:{disbursement.id}",
            transaction_type="disbursement_success",
            amount_kobo=disbursement.amount_kobo,
            debit_account="allocation_payable",
            credit_account="payout_settlement",
            description="Allocation disbursement confirmed by provider",
            reference=provider_reference,
        )
        disbursement.status = "succeeded"
        disbursement.provider_reference = provider_reference
        disbursement.failure_code = None
        create_notification(
            session,
            user_id=disbursement.user_id,
            idempotency_key=f"disbursement-success:{disbursement.id}",
            notification_type="transaction_succeeded",
            title="Allocation payment successful",
            message="An allocation payment was confirmed by the provider.",
            resource_type="disbursement",
            resource_id=disbursement.id,
            details={"amount_kobo": disbursement.amount_kobo, "currency": "NGN"},
        )
    else:
        record_failed_transaction(
            session,
            user_id=disbursement.user_id,
            idempotency_key=f"disbursement-failed:{disbursement.id}",
            transaction_type="disbursement_failed",
            amount_kobo=disbursement.amount_kobo,
            description="Allocation disbursement attempt failed; no payout posted",
            reference=provider_reference,
        )
        wallet = session.scalar(
            select(Wallet).where(Wallet.user_id == disbursement.user_id).with_for_update()
        )
        if wallet is None:
            raise LedgerError("Wallet not found.")
        if wallet.balance_kobo + disbursement.amount_kobo > MAX_MONEY_KOBO:
            raise LedgerError("Failed disbursement refund would exceed the wallet's supported range.")
        wallet.balance_kobo += disbursement.amount_kobo
        post_transaction(
            session,
            user_id=disbursement.user_id,
            idempotency_key=f"disbursement-refund:{disbursement.id}",
            transaction_type="disbursement_refund",
            amount_kobo=disbursement.amount_kobo,
            debit_account="allocation_payable",
            credit_account="user_wallet",
            description="Return allocation funds after failed disbursement",
            reference=provider_reference,
        )
        disbursement.status = "failed"
        disbursement.provider_reference = provider_reference
        disbursement.failure_code = failure_code or "provider_failed"
        create_notification(
            session,
            user_id=disbursement.user_id,
            idempotency_key=f"disbursement-failed:{disbursement.id}",
            notification_type="transaction_failed",
            title="Allocation payment failed",
            message="An allocation payment failed; the reserved amount was returned to your wallet.",
            resource_type="disbursement",
            resource_id=disbursement.id,
            details={"amount_kobo": disbursement.amount_kobo, "currency": "NGN"},
        )
    disbursement.completed_at = now
    session.flush()
    return disbursement


def create_wallet_correction(
    session: Session,
    *,
    user_id: UUID,
    idempotency_key: str,
    amount_kobo: int,
    direction: str,
    reason: str,
) -> LedgerTransaction:
    """Correct a balance with a new balanced posting; never edits old entries."""
    _positive_amount(amount_kobo)
    reason = reason.strip()
    if not reason or len(reason) > 200 or direction not in {"credit", "debit"}:
        raise LedgerError("A correction needs a direction and a short reason.")
    wallet = session.scalar(select(Wallet).where(Wallet.user_id == user_id).with_for_update())
    if wallet is None:
        raise LedgerError("Wallet not found.")
    if direction == "debit":
        if wallet.balance_kobo < amount_kobo:
            raise LedgerError("Correction would make wallet balance negative.")
        debit, credit = "user_wallet", "wallet_correction_suspense"
    else:
        debit, credit = "wallet_correction_suspense", "user_wallet"
        if wallet.balance_kobo + amount_kobo > MAX_MONEY_KOBO:
            raise LedgerError("Correction would exceed the wallet's supported range.")
    transaction, created = post_transaction(
        session,
        user_id=user_id,
        idempotency_key=idempotency_key,
        transaction_type="wallet_correction",
        amount_kobo=amount_kobo,
        debit_account=debit,
        credit_account=credit,
        description=f"Balance correction: {reason}",
    )
    if created:
        wallet.balance_kobo += amount_kobo if direction == "credit" else -amount_kobo
    return transaction
