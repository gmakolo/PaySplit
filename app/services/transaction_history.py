"""User-scoped ledger history, receipts, and account statements."""

from datetime import date, datetime, time, timedelta, timezone
from uuid import UUID

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session, selectinload

from app.models.ledger import LedgerEntry, LedgerTransaction


def list_transaction_history(
    session: Session,
    user_id: UUID,
    *,
    limit: int = 50,
    offset: int = 0,
    start_date: date | None = None,
    end_date: date | None = None,
    transaction_type: str | None = None,
    status: str | None = None,
) -> list[LedgerTransaction]:
    query = select(LedgerTransaction).options(selectinload(LedgerTransaction.entries)).where(
        LedgerTransaction.user_id == user_id
    )
    if start_date is not None:
        query = query.where(LedgerTransaction.created_at >= _utc_start(start_date))
    if end_date is not None:
        query = query.where(LedgerTransaction.created_at < _utc_start(end_date + timedelta(days=1)))
    if transaction_type:
        query = query.where(LedgerTransaction.transaction_type == transaction_type)
    if status:
        query = query.where(LedgerTransaction.status == status)
    return list(session.scalars(query.order_by(LedgerTransaction.created_at.desc(), LedgerTransaction.id.desc()).limit(limit).offset(offset)))


def get_owned_transaction(session: Session, user_id: UUID, transaction_id: UUID) -> LedgerTransaction | None:
    return session.scalar(
        select(LedgerTransaction)
        .options(selectinload(LedgerTransaction.entries))
        .where(LedgerTransaction.id == transaction_id, LedgerTransaction.user_id == user_id)
    )


def account_statement(
    session: Session,
    user_id: UUID,
    *,
    start_date: date,
    end_date: date,
    limit: int,
    offset: int,
) -> dict:
    start_at = _utc_start(start_date)
    end_exclusive = _utc_start(end_date + timedelta(days=1))
    wallet_delta = case(
        (LedgerEntry.side == "credit", LedgerEntry.amount_kobo),
        else_=-LedgerEntry.amount_kobo,
    )

    def balance_before(cutoff: datetime) -> int:
        value = session.scalar(select(func.coalesce(func.sum(wallet_delta), 0)).join(
            LedgerTransaction, LedgerEntry.transaction_id == LedgerTransaction.id,
        ).where(
            LedgerEntry.user_id == user_id,
            LedgerEntry.account_code == "user_wallet",
            LedgerTransaction.status == "posted",
            LedgerTransaction.created_at < cutoff,
        ))
        return int(value or 0)

    transactions = list_transaction_history(
        session, user_id, start_date=start_date, end_date=end_date, limit=limit, offset=offset,
    )
    in_range = select(LedgerTransaction.id).where(
        LedgerTransaction.user_id == user_id,
        LedgerTransaction.status == "posted",
        LedgerTransaction.created_at >= start_at,
        LedgerTransaction.created_at < end_exclusive,
    ).subquery()
    credits, debits = session.execute(select(
        func.coalesce(func.sum(case((LedgerEntry.side == "credit", LedgerEntry.amount_kobo), else_=0)), 0),
        func.coalesce(func.sum(case((LedgerEntry.side == "debit", LedgerEntry.amount_kobo), else_=0)), 0),
    ).where(
        LedgerEntry.user_id == user_id,
        LedgerEntry.account_code == "user_wallet",
        LedgerEntry.transaction_id.in_(select(in_range.c.id)),
    )).one()
    return {
        "start_date": start_date,
        "end_date": end_date,
        "opening_balance_kobo": balance_before(start_at),
        "closing_balance_kobo": balance_before(end_exclusive),
        "total_credits_kobo": int(credits or 0),
        "total_debits_kobo": int(debits or 0),
        "transactions": transactions,
        "limit": limit,
        "offset": offset,
    }


def _utc_start(value: date) -> datetime:
    return datetime.combine(value, time.min, tzinfo=timezone.utc)
