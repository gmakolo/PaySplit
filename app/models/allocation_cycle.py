"""Persisted salary-cycle result and immutable allocation breakdown."""

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Uuid,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class AllocationCycle(Base):
    __tablename__ = "allocation_cycles"
    __table_args__ = (
        UniqueConstraint("user_id", "cycle_reference", name="uq_allocation_cycle_user_reference"),
        UniqueConstraint("user_id", "idempotency_key", name="uq_allocation_cycle_user_idempotency"),
        UniqueConstraint("funding_payment_id", name="uq_allocation_cycle_funding_payment"),
        CheckConstraint("salary_kobo > 0", name="ck_allocation_cycle_salary_positive"),
        CheckConstraint("allocated_kobo >= 0", name="ck_allocation_cycle_allocated_nonnegative"),
        CheckConstraint("unallocated_kobo >= 0", name="ck_allocation_cycle_unallocated_nonnegative"),
        CheckConstraint(
            "salary_kobo = allocated_kobo + unallocated_kobo",
            name="ck_allocation_cycle_totals_balance",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    cycle_reference: Mapped[str] = mapped_column(String(80), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(100), nullable=False)
    funding_payment_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("payments.id", ondelete="RESTRICT"), nullable=True
    )
    salary_kobo: Mapped[int] = mapped_column(BigInteger, nullable=False)
    allocated_kobo: Mapped[int] = mapped_column(BigInteger, nullable=False)
    unallocated_kobo: Mapped[int] = mapped_column(BigInteger, nullable=False)
    wallet_balance_after_kobo: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    breakdown: Mapped[list["AllocationBreakdown"]] = relationship(
        back_populates="cycle", cascade="all, delete-orphan", order_by="AllocationBreakdown.position"
    )


class AllocationBreakdown(Base):
    __tablename__ = "allocation_breakdowns"
    __table_args__ = (
        CheckConstraint("amount_kobo >= 0", name="ck_allocation_breakdown_amount_nonnegative"),
        CheckConstraint("position >= 0", name="ck_allocation_breakdown_position_nonnegative"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    salary_cycle_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("allocation_cycles.id", ondelete="CASCADE"), index=True, nullable=False
    )
    allocation_rule_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("allocation_rules.id", ondelete="SET NULL"), nullable=True
    )
    rule_name_snapshot: Mapped[str] = mapped_column(String(80), nullable=False)
    destination_snapshot: Mapped[str] = mapped_column(String(100), nullable=False)
    rule_type: Mapped[str] = mapped_column(String(16), nullable=False)
    amount_kobo: Mapped[int] = mapped_column(BigInteger, nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)

    cycle: Mapped[AllocationCycle] = relationship(back_populates="breakdown")
