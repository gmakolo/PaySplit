"""Provider payout intents created by allocation cycles."""

import uuid
from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Index, Integer, LargeBinary, String, Uuid, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class Disbursement(Base):
    __tablename__ = "disbursements"
    __table_args__ = (
        UniqueConstraint("retry_of_disbursement_id", name="uq_disbursement_retry_of"),
        UniqueConstraint("user_id", "idempotency_key", name="uq_disbursement_user_idempotency"),
        UniqueConstraint("provider_reference", name="uq_disbursement_provider_reference"),
        CheckConstraint("amount_kobo > 0", name="ck_disbursement_amount_positive"),
        CheckConstraint("status IN ('pending', 'succeeded', 'failed')", name="ck_disbursement_status_valid"),
        Index(
            "uq_disbursement_root_allocation_breakdown",
            "allocation_breakdown_id",
            unique=True,
            postgresql_where=text("retry_of_disbursement_id IS NULL"),
            sqlite_where=text("retry_of_disbursement_id IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), index=True, nullable=False
    )
    allocation_breakdown_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("allocation_breakdowns.id", ondelete="RESTRICT"), nullable=False
    )
    retry_of_disbursement_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("disbursements.id", ondelete="RESTRICT"), nullable=True
    )
    beneficiary_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("beneficiaries.id", name="fk_disbursement_beneficiary", ondelete="SET NULL"), nullable=True
    )
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    provider_reference: Mapped[str | None] = mapped_column(String(120), nullable=True)
    provider_transfer_code: Mapped[str | None] = mapped_column(String(80), nullable=True)
    recipient_code: Mapped[str | None] = mapped_column(String(80), nullable=True)
    account_name_snapshot: Mapped[str | None] = mapped_column(String(100), nullable=True)
    bank_code_snapshot: Mapped[str | None] = mapped_column(String(5), nullable=True)
    account_number_ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    processing_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    amount_kobo: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="pending", server_default="pending")
    failure_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    attempts: Mapped[list["DisbursementAttempt"]] = relationship(back_populates="disbursement", order_by="DisbursementAttempt.attempt_number")


class DisbursementAttempt(Base):
    __tablename__ = "disbursement_attempts"
    __table_args__ = (
        UniqueConstraint("disbursement_id", "attempt_number", name="uq_disbursement_attempt_number"),
        CheckConstraint("attempt_number > 0", name="ck_disbursement_attempt_positive"),
        CheckConstraint("status IN ('running', 'pending', 'succeeded', 'failed', 'blocked')", name="ck_disbursement_attempt_status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    disbursement_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("disbursements.id", ondelete="RESTRICT"), nullable=False, index=True)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="running")
    failure_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    disbursement: Mapped[Disbursement] = relationship(back_populates="attempts")
