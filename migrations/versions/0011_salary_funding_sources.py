"""Associate each executed allocation cycle with one verified salary deposit."""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0011_salary_funding_sources"
down_revision: Union[str, None] = "0010_confirmed_disbursement_retries"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Existing payments stay unavailable: past cycles cannot be safely mapped
    # back to individual deposits, so they must not be allocated a second time.
    op.add_column(
        "payments",
        sa.Column(
            "salary_allocation_available",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
    )
    op.add_column(
        "allocation_cycles",
        sa.Column("funding_payment_id", sa.Uuid(), nullable=True),
    )
    op.create_foreign_key(
        "fk_allocation_cycle_funding_payment",
        "allocation_cycles",
        "payments",
        ["funding_payment_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_unique_constraint(
        "uq_allocation_cycle_funding_payment",
        "allocation_cycles",
        ["funding_payment_id"],
    )
    op.alter_column(
        "schedule_executions",
        "period_key",
        existing_type=sa.String(length=20),
        type_=sa.String(length=80),
        existing_nullable=False,
    )


def downgrade() -> None:
    connection = op.get_bind()
    has_funding_links = connection.scalar(
        sa.text("SELECT EXISTS (SELECT 1 FROM allocation_cycles WHERE funding_payment_id IS NOT NULL)")
    )
    has_available_salary = connection.scalar(
        sa.text("SELECT EXISTS (SELECT 1 FROM payments WHERE salary_allocation_available IS TRUE)")
    )
    has_long_period_key = connection.scalar(
        sa.text("SELECT EXISTS (SELECT 1 FROM schedule_executions WHERE length(period_key) > 20)")
    )
    if has_funding_links or has_available_salary or has_long_period_key:
        raise RuntimeError(
            "Cannot downgrade salary funding sources while source or execution history exists."
        )
    op.alter_column(
        "schedule_executions",
        "period_key",
        existing_type=sa.String(length=80),
        type_=sa.String(length=20),
        existing_nullable=False,
    )
    op.drop_constraint(
        "uq_allocation_cycle_funding_payment", "allocation_cycles", type_="unique"
    )
    op.drop_constraint(
        "fk_allocation_cycle_funding_payment", "allocation_cycles", type_="foreignkey"
    )
    op.drop_column("allocation_cycles", "funding_payment_id")
    op.drop_column("payments", "salary_allocation_available")
