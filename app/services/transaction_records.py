"""Unified, user-scoped history over ledger journals, payments, and payouts."""

from datetime import date, datetime, time, timedelta, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models.disbursement import Disbursement
from app.models.ledger import LedgerTransaction
from app.models.payment import Payment


def list_transaction_records(
    session: Session,
    user_id: UUID,
    *,
    limit: int,
    offset: int,
    start_date: date | None = None,
    end_date: date | None = None,
    transaction_type: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    max_rows = offset + limit
    start_at = _start(start_date) if start_date else None
    end_before = _start(end_date + timedelta(days=1)) if end_date else None
    rows: list[dict[str, Any]] = []

    ledger_query = select(LedgerTransaction).options(selectinload(LedgerTransaction.entries)).where(
        LedgerTransaction.user_id == user_id
    )
    matching_provider_payment = select(Payment.id).where(
        Payment.user_id == user_id,
        Payment.provider_reference == LedgerTransaction.reference,
    ).exists()
    ledger_query = ledger_query.where(~(
        LedgerTransaction.transaction_type.in_({"payment_funding", "payment_funding_failed", "salary_funding"})
        & matching_provider_payment
    ))
    if start_at:
        ledger_query = ledger_query.where(LedgerTransaction.created_at >= start_at)
    if end_before:
        ledger_query = ledger_query.where(LedgerTransaction.created_at < end_before)
    if transaction_type:
        ledger_query = ledger_query.where(LedgerTransaction.transaction_type == transaction_type)
    if status in {"posted", "failed"}:
        ledger_query = ledger_query.where(LedgerTransaction.status == status)
    elif status == "success":
        ledger_query = ledger_query.where(LedgerTransaction.status == "posted")
    elif status == "pending":
        ledger_query = ledger_query.where(LedgerTransaction.id.is_(None))
    rows.extend(_ledger_record(item) for item in session.scalars(
        ledger_query.order_by(LedgerTransaction.created_at.desc(), LedgerTransaction.id.desc()).limit(max_rows)
    ))

    payment_query = select(Payment).where(Payment.user_id == user_id)
    if start_at:
        payment_query = payment_query.where(Payment.created_at >= start_at)
    if end_before:
        payment_query = payment_query.where(Payment.created_at < end_before)
    if transaction_type:
        payment_query = payment_query.where(
            (Payment.payment_type == "dedicated_account") if transaction_type == "salary_funding"
            else (Payment.payment_type == "checkout" if transaction_type == "payment_funding" else Payment.id.is_(None))
        )
    if status:
        payment_query = payment_query.where(Payment.status == status)
    rows.extend(_payment_record(item) for item in session.scalars(
        payment_query.order_by(Payment.created_at.desc(), Payment.id.desc()).limit(max_rows)
    ))

    disbursement_query = select(Disbursement).where(Disbursement.user_id == user_id)
    if start_at:
        disbursement_query = disbursement_query.where(Disbursement.created_at >= start_at)
    if end_before:
        disbursement_query = disbursement_query.where(Disbursement.created_at < end_before)
    if transaction_type:
        disbursement_query = disbursement_query.where(
            Disbursement.id.is_not(None) if transaction_type == "allocation_disbursement" else Disbursement.id.is_(None)
        )
    if status:
        status_map = {"success": "succeeded", "posted": "__no_match__", "pending": "pending", "failed": "failed"}
        disbursement_query = disbursement_query.where(Disbursement.status == status_map[status])
    rows.extend(_disbursement_record(item) for item in session.scalars(
        disbursement_query.order_by(Disbursement.created_at.desc(), Disbursement.id.desc()).limit(max_rows)
    ))

    rows.sort(key=lambda item: (item["created_at"], str(item["id"])), reverse=True)
    return rows[offset:offset + limit]


def get_owned_transaction_record(session: Session, user_id: UUID, source_type: str, record_id: UUID) -> dict[str, Any] | None:
    if source_type == "ledger":
        item = session.scalar(select(LedgerTransaction).options(selectinload(LedgerTransaction.entries)).where(
            LedgerTransaction.id == record_id, LedgerTransaction.user_id == user_id,
        ))
        return _ledger_record(item) if item else None
    if source_type == "payment":
        item = session.scalar(select(Payment).where(Payment.id == record_id, Payment.user_id == user_id))
        return _payment_record(item) if item else None
    if source_type == "disbursement":
        item = session.scalar(select(Disbursement).where(Disbursement.id == record_id, Disbursement.user_id == user_id))
        return _disbursement_record(item) if item else None
    return None


def _ledger_record(item: LedgerTransaction) -> dict[str, Any]:
    return {
        "id": item.id,
        "source_type": "ledger",
        "transaction_type": item.transaction_type,
        "status": "posted" if item.status == "posted" else "failed",
        "amount_kobo": item.amount_kobo,
        "currency": "NGN",
        "description": item.description,
        "reference": item.reference,
        "created_at": item.created_at,
        "entries": item.entries,
    }


def _payment_record(item: Payment) -> dict[str, Any]:
    transaction_type = "salary_funding" if item.payment_type == "dedicated_account" else "payment_funding"
    return {
        "id": item.id,
        "source_type": "payment",
        "transaction_type": transaction_type,
        "status": item.status,
        "amount_kobo": item.amount_kobo,
        "currency": item.currency,
        "description": "Salary funding payment" if transaction_type == "salary_funding" else "Wallet funding payment",
        "reference": item.provider_reference,
        "created_at": item.created_at,
        "entries": [],
    }


def _disbursement_record(item: Disbursement) -> dict[str, Any]:
    return {
        "id": item.id,
        "source_type": "disbursement",
        "transaction_type": "allocation_disbursement",
        "status": "success" if item.status == "succeeded" else item.status,
        "amount_kobo": item.amount_kobo,
        "currency": "NGN",
        "description": "Allocation disbursement",
        "reference": item.provider_reference,
        "created_at": item.created_at,
        "entries": [],
    }


def _start(value: date) -> datetime:
    return datetime.combine(value, time.min, tzinfo=timezone.utc)
