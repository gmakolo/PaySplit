"""Paystack-backed wallet funding attempts and verified transactions."""

import uuid
from datetime import datetime

from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, String, Uuid, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class Payment(Base):
    __tablename__ = "payments"
    __table_args__ = (
        UniqueConstraint("user_id", "idempotency_key", name="uq_payment_user_idempotency"),
        UniqueConstraint("provider_reference", name="uq_payment_provider_reference"),
        UniqueConstraint("provider_transaction_id", name="uq_payment_provider_transaction_id"),
        CheckConstraint("amount_kobo > 0", name="ck_payment_amount_positive"),
        CheckConstraint("status IN ('pending', 'success', 'failed')", name="ck_payment_status_valid"),
        CheckConstraint("payment_type IN ('checkout', 'dedicated_account')", name="ck_payment_type_valid"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(100), nullable=True)
    provider_reference: Mapped[str] = mapped_column(String(100), nullable=False)
    # Paystack documents transaction IDs as unsigned 64-bit; store them as text
    # to preserve the full value across PostgreSQL and SQLite.
    provider_transaction_id: Mapped[str | None] = mapped_column(String(20), nullable=True)
    amount_kobo: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="NGN", server_default="NGN")
    payment_type: Mapped[str] = mapped_column(String(24), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending", server_default="pending")
    salary_allocation_available: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    initialization_lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    authorization_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    access_code: Mapped[str | None] = mapped_column(String(100), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
