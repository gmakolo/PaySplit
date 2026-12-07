"""User-configured fixed and percentage salary allocation rules."""

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class AllocationRule(Base):
    __tablename__ = "allocation_rules"
    __table_args__ = (
        CheckConstraint("priority >= 0", name="ck_allocation_rule_priority_nonnegative"),
        CheckConstraint(
            "(rule_type = 'fixed' AND fixed_amount_kobo > 0 AND percentage_bps IS NULL) "
            "OR (rule_type = 'percentage' AND fixed_amount_kobo IS NULL "
            "AND percentage_bps BETWEEN 1 AND 10000)",
            name="ck_allocation_rule_amount_matches_type",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    beneficiary_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("beneficiaries.id", ondelete="SET NULL"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    destination_name: Mapped[str] = mapped_column(String(100), nullable=False)
    rule_type: Mapped[str] = mapped_column(String(16), nullable=False)
    fixed_amount_kobo: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    percentage_bps: Mapped[int | None] = mapped_column(Integer, nullable=True)
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
