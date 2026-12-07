"""Append-only double-entry financial journal."""

import uuid
from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, String, Uuid, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class LedgerTransaction(Base):
    __tablename__ = "ledger_transactions"
    __table_args__ = (
        UniqueConstraint("user_id", "idempotency_key", name="uq_ledger_user_idempotency"),
        CheckConstraint("amount_kobo > 0", name="ck_ledger_txn_amount_positive"),
        CheckConstraint(
            "(status = 'posted' AND debit_total_kobo = amount_kobo AND credit_total_kobo = amount_kobo) "
            "OR (status = 'failed' AND debit_total_kobo = 0 AND credit_total_kobo = 0)",
            name="ck_ledger_txn_balanced_status",
        ),
        CheckConstraint("status IN ('posted', 'failed')", name="ck_ledger_txn_status_valid"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), index=True, nullable=False
    )
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    transaction_type: Mapped[str] = mapped_column(String(40), nullable=False)
    status: Mapped[str] = mapped_column(String(12), nullable=False)
    amount_kobo: Mapped[int] = mapped_column(BigInteger, nullable=False)
    debit_total_kobo: Mapped[int] = mapped_column(BigInteger, nullable=False)
    credit_total_kobo: Mapped[int] = mapped_column(BigInteger, nullable=False)
    description: Mapped[str] = mapped_column(String(200), nullable=False)
    reference: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    entries: Mapped[list["LedgerEntry"]] = relationship(back_populates="transaction", order_by="LedgerEntry.id")


class LedgerEntry(Base):
    __tablename__ = "ledger_entries"
    __table_args__ = (
        CheckConstraint("amount_kobo > 0", name="ck_ledger_entry_amount_positive"),
        CheckConstraint("side IN ('debit', 'credit')", name="ck_ledger_entry_side_valid"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    transaction_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("ledger_transactions.id", ondelete="RESTRICT"), index=True, nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), index=True, nullable=False
    )
    account_code: Mapped[str] = mapped_column(String(40), nullable=False)
    side: Mapped[str] = mapped_column(String(8), nullable=False)
    amount_kobo: Mapped[int] = mapped_column(BigInteger, nullable=False)
    transaction: Mapped[LedgerTransaction] = relationship(back_populates="entries")
