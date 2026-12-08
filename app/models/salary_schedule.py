"""Persistent recurring salary-cycle schedule and execution-attempt records."""

import uuid
from datetime import date, datetime

from sqlalchemy import (
    Boolean, CheckConstraint, Date, DateTime, ForeignKey, Integer, String, Uuid, UniqueConstraint, func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class SalarySchedule(Base):
    __tablename__ = "salary_schedules"
    __table_args__ = (
        UniqueConstraint("user_id", name="uq_salary_schedule_user"),
        CheckConstraint(
            "(frequency = 'monthly' AND day_of_month BETWEEN 1 AND 31 AND day_of_week IS NULL) "
            "OR (frequency IN ('weekly', 'biweekly') AND day_of_month IS NULL AND day_of_week BETWEEN 0 AND 6)",
            name="ck_salary_schedule_frequency_fields",
        ),
        CheckConstraint("frequency IN ('monthly', 'weekly', 'biweekly')", name="ck_salary_schedule_frequency"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    frequency: Mapped[str] = mapped_column(String(12), nullable=False)
    day_of_month: Mapped[int | None] = mapped_column(Integer, nullable=True)
    day_of_week: Mapped[int | None] = mapped_column(Integer, nullable=True)
    anchor_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    local_time: Mapped[str] = mapped_column(String(5), nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    next_run_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class ScheduleExecution(Base):
    __tablename__ = "schedule_executions"
    __table_args__ = (
        UniqueConstraint("schedule_id", "period_key", name="uq_schedule_execution_period"),
        UniqueConstraint("user_id", "idempotency_key", name="uq_schedule_execution_idempotency"),
        UniqueConstraint("allocation_cycle_id", name="uq_schedule_executions_allocation_cycle_id"),
        CheckConstraint(
            "status IN ('processing', 'succeeded', 'partially_failed', 'failed', 'blocked')",
            name="ck_schedule_execution_status",
        ),
        CheckConstraint("attempt_count >= 0", name="ck_schedule_execution_attempt_count"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    schedule_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("salary_schedules.id", ondelete="RESTRICT"), index=True, nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), index=True, nullable=False
    )
    period_key: Mapped[str] = mapped_column(String(80), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(120), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="processing")
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    allocation_cycle_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("allocation_cycles.id", ondelete="RESTRICT"), nullable=True
    )
    last_error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    attempts: Mapped[list["ScheduleExecutionAttempt"]] = relationship(
        back_populates="execution", order_by="ScheduleExecutionAttempt.attempt_number"
    )


class ScheduleExecutionAttempt(Base):
    __tablename__ = "schedule_execution_attempts"
    __table_args__ = (
        UniqueConstraint("execution_id", "attempt_number", name="uq_schedule_execution_attempt_number"),
        CheckConstraint("attempt_number > 0", name="ck_schedule_execution_attempt_positive"),
        CheckConstraint(
            "status IN ('running', 'succeeded', 'partially_failed', 'failed', 'blocked', 'duplicate')",
            name="ck_schedule_attempt_status",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    execution_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("schedule_executions.id", ondelete="RESTRICT"), index=True, nullable=False
    )
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    trigger_source: Mapped[str] = mapped_column(String(12), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="running")
    failure_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    execution: Mapped[ScheduleExecution] = relationship(back_populates="attempts")
