"""Persist salary schedules, cycle claims, payout attempts, and leases.

Revision ID: 0007_salary_scheduling
Revises: 0006_ledger_and_disbursements
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0007_salary_scheduling"
down_revision: Union[str, None] = "0006_ledger_and_disbursements"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("disbursements", sa.Column("beneficiary_id", sa.Uuid(), nullable=True))
    op.add_column("disbursements", sa.Column("provider_transfer_code", sa.String(80), nullable=True))
    op.add_column("disbursements", sa.Column("recipient_code", sa.String(80), nullable=True))
    op.add_column("disbursements", sa.Column("account_name_snapshot", sa.String(100), nullable=True))
    op.add_column("disbursements", sa.Column("bank_code_snapshot", sa.String(5), nullable=True))
    op.add_column("disbursements", sa.Column("account_number_ciphertext", sa.LargeBinary(), nullable=True))
    op.add_column("disbursements", sa.Column("processing_until", sa.DateTime(timezone=True), nullable=True))
    op.create_foreign_key("fk_disbursement_beneficiary", "disbursements", "beneficiaries", ["beneficiary_id"], ["id"], ondelete="SET NULL")
    op.create_index("ix_disbursements_processing_until", "disbursements", ["processing_until"])

    op.create_table(
        "salary_schedules",
        sa.Column("id", sa.Uuid(), nullable=False), sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("frequency", sa.String(12), nullable=False), sa.Column("day_of_month", sa.Integer(), nullable=True),
        sa.Column("day_of_week", sa.Integer(), nullable=True), sa.Column("anchor_date", sa.Date(), nullable=True),
        sa.Column("local_time", sa.String(5), nullable=False), sa.Column("timezone", sa.String(64), nullable=False),
        sa.Column("is_enabled", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.CheckConstraint("frequency IN ('monthly', 'weekly', 'biweekly')", name="ck_salary_schedule_frequency"),
        sa.CheckConstraint("(frequency = 'monthly' AND day_of_month BETWEEN 1 AND 31 AND day_of_week IS NULL) OR (frequency IN ('weekly', 'biweekly') AND day_of_month IS NULL AND day_of_week BETWEEN 0 AND 6)", name="ck_salary_schedule_frequency_fields"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"), sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", name="uq_salary_schedule_user"),
    )
    op.create_index("ix_salary_schedules_user_id", "salary_schedules", ["user_id"])
    op.create_index("ix_salary_schedules_next_run_at", "salary_schedules", ["next_run_at"])

    op.create_table(
        "schedule_executions",
        sa.Column("id", sa.Uuid(), nullable=False), sa.Column("schedule_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False), sa.Column("period_key", sa.String(20), nullable=False),
        sa.Column("idempotency_key", sa.String(120), nullable=False), sa.Column("status", sa.String(20), nullable=False),
        sa.Column("attempt_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("allocation_cycle_id", sa.Uuid(), nullable=True), sa.Column("last_error_code", sa.String(64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("status IN ('processing', 'succeeded', 'partially_failed', 'failed', 'blocked')", name="ck_schedule_execution_status"),
        sa.CheckConstraint("attempt_count >= 0", name="ck_schedule_execution_attempt_count"),
        sa.ForeignKeyConstraint(["schedule_id"], ["salary_schedules.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["allocation_cycle_id"], ["allocation_cycles.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"), sa.UniqueConstraint("schedule_id", "period_key", name="uq_schedule_execution_period"),
        sa.UniqueConstraint("user_id", "idempotency_key", name="uq_schedule_execution_idempotency"),
        sa.UniqueConstraint("allocation_cycle_id", name="uq_schedule_executions_allocation_cycle_id"),
    )
    op.create_index("ix_schedule_executions_schedule_id", "schedule_executions", ["schedule_id"])
    op.create_index("ix_schedule_executions_user_id", "schedule_executions", ["user_id"])

    op.create_table(
        "schedule_execution_attempts",
        sa.Column("id", sa.Uuid(), nullable=False), sa.Column("execution_id", sa.Uuid(), nullable=False),
        sa.Column("attempt_number", sa.Integer(), nullable=False), sa.Column("trigger_source", sa.String(12), nullable=False),
        sa.Column("status", sa.String(20), nullable=False), sa.Column("failure_code", sa.String(64), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("attempt_number > 0", name="ck_schedule_execution_attempt_positive"),
        sa.CheckConstraint("status IN ('running', 'succeeded', 'partially_failed', 'failed', 'blocked', 'duplicate')", name="ck_schedule_attempt_status"),
        sa.ForeignKeyConstraint(["execution_id"], ["schedule_executions.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"), sa.UniqueConstraint("execution_id", "attempt_number", name="uq_schedule_execution_attempt_number"),
    )
    op.create_index("ix_schedule_execution_attempts_execution_id", "schedule_execution_attempts", ["execution_id"])

    op.create_table(
        "disbursement_attempts",
        sa.Column("id", sa.Uuid(), nullable=False), sa.Column("disbursement_id", sa.Uuid(), nullable=False),
        sa.Column("attempt_number", sa.Integer(), nullable=False), sa.Column("status", sa.String(12), nullable=False),
        sa.Column("failure_code", sa.String(64), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("attempt_number > 0", name="ck_disbursement_attempt_positive"),
        sa.CheckConstraint("status IN ('running', 'pending', 'succeeded', 'failed', 'blocked')", name="ck_disbursement_attempt_status"),
        sa.ForeignKeyConstraint(["disbursement_id"], ["disbursements.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"), sa.UniqueConstraint("disbursement_id", "attempt_number", name="uq_disbursement_attempt_number"),
    )
    op.create_index("ix_disbursement_attempts_disbursement_id", "disbursement_attempts", ["disbursement_id"])


def downgrade() -> None:
    op.drop_index("ix_disbursement_attempts_disbursement_id", table_name="disbursement_attempts")
    op.drop_table("disbursement_attempts")
    op.drop_index("ix_schedule_execution_attempts_execution_id", table_name="schedule_execution_attempts")
    op.drop_table("schedule_execution_attempts")
    op.drop_index("ix_schedule_executions_user_id", table_name="schedule_executions")
    op.drop_index("ix_schedule_executions_schedule_id", table_name="schedule_executions")
    op.drop_table("schedule_executions")
    op.drop_index("ix_salary_schedules_next_run_at", table_name="salary_schedules")
    op.drop_index("ix_salary_schedules_user_id", table_name="salary_schedules")
    op.drop_table("salary_schedules")
    op.drop_index("ix_disbursements_processing_until", table_name="disbursements")
    op.drop_constraint("fk_disbursement_beneficiary", "disbursements", type_="foreignkey")
    for column in ("processing_until", "account_number_ciphertext", "bank_code_snapshot", "account_name_snapshot", "recipient_code", "provider_transfer_code", "beneficiary_id"):
        op.drop_column("disbursements", column)
