"""Add allocation rules and salary-cycle records.

Revision ID: 0004_salary_allocation
Revises: 0003_wallets_beneficiaries
Create Date: 2026-12-07
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0004_salary_allocation"
down_revision: Union[str, None] = "0003_wallets_beneficiaries"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "allocation_rules",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("beneficiary_id", sa.Uuid(), nullable=True),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("destination_name", sa.String(length=100), nullable=False),
        sa.Column("rule_type", sa.String(length=16), nullable=False),
        sa.Column("fixed_amount_kobo", sa.BigInteger(), nullable=True),
        sa.Column("percentage_bps", sa.Integer(), nullable=True),
        sa.Column("priority", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("is_enabled", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False,
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False,
        ),
        sa.CheckConstraint("priority >= 0", name="ck_allocation_rule_priority_nonnegative"),
        sa.CheckConstraint(
            "(rule_type = 'fixed' AND fixed_amount_kobo > 0 AND percentage_bps IS NULL) "
            "OR (rule_type = 'percentage' AND fixed_amount_kobo IS NULL "
            "AND percentage_bps BETWEEN 1 AND 10000)",
            name="ck_allocation_rule_amount_matches_type",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["beneficiary_id"], ["beneficiaries.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_allocation_rules_user_id", "allocation_rules", ["user_id"])

    op.create_table(
        "allocation_cycles",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("cycle_reference", sa.String(length=80), nullable=False),
        sa.Column("salary_kobo", sa.BigInteger(), nullable=False),
        sa.Column("allocated_kobo", sa.BigInteger(), nullable=False),
        sa.Column("unallocated_kobo", sa.BigInteger(), nullable=False),
        sa.Column("wallet_balance_after_kobo", sa.BigInteger(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False,
        ),
        sa.CheckConstraint("salary_kobo > 0", name="ck_allocation_cycle_salary_positive"),
        sa.CheckConstraint("allocated_kobo >= 0", name="ck_allocation_cycle_allocated_nonnegative"),
        sa.CheckConstraint("unallocated_kobo >= 0", name="ck_allocation_cycle_unallocated_nonnegative"),
        sa.CheckConstraint(
            "salary_kobo = allocated_kobo + unallocated_kobo",
            name="ck_allocation_cycle_totals_balance",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "cycle_reference", name="uq_allocation_cycle_user_reference"),
    )
    op.create_index("ix_allocation_cycles_user_id", "allocation_cycles", ["user_id"])

    op.create_table(
        "allocation_breakdowns",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("salary_cycle_id", sa.Uuid(), nullable=False),
        sa.Column("allocation_rule_id", sa.Uuid(), nullable=True),
        sa.Column("rule_name_snapshot", sa.String(length=80), nullable=False),
        sa.Column("destination_snapshot", sa.String(length=100), nullable=False),
        sa.Column("rule_type", sa.String(length=16), nullable=False),
        sa.Column("amount_kobo", sa.BigInteger(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.CheckConstraint("amount_kobo >= 0", name="ck_allocation_breakdown_amount_nonnegative"),
        sa.CheckConstraint("position >= 0", name="ck_allocation_breakdown_position_nonnegative"),
        sa.ForeignKeyConstraint(["salary_cycle_id"], ["allocation_cycles.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["allocation_rule_id"], ["allocation_rules.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_allocation_breakdowns_salary_cycle_id",
        "allocation_breakdowns",
        ["salary_cycle_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_allocation_breakdowns_salary_cycle_id", table_name="allocation_breakdowns")
    op.drop_table("allocation_breakdowns")
    op.drop_index("ix_allocation_cycles_user_id", table_name="allocation_cycles")
    op.drop_table("allocation_cycles")
    op.drop_index("ix_allocation_rules_user_id", table_name="allocation_rules")
    op.drop_table("allocation_rules")
