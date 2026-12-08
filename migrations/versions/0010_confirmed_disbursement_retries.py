"""Allow immutable disbursement retry records for one allocation."""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0010_confirmed_disbursement_retries"
down_revision: Union[str, None] = "0009_payment_initialization_lease"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_constraint(
        "uq_disbursement_allocation_breakdown", "disbursements", type_="unique"
    )
    op.add_column(
        "disbursements",
        sa.Column("retry_of_disbursement_id", sa.Uuid(), nullable=True),
    )
    op.create_foreign_key(
        "fk_disbursement_retry_of",
        "disbursements",
        "disbursements",
        ["retry_of_disbursement_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_unique_constraint(
        "uq_disbursement_retry_of", "disbursements", ["retry_of_disbursement_id"]
    )
    op.create_index(
        "uq_disbursement_root_allocation_breakdown",
        "disbursements",
        ["allocation_breakdown_id"],
        unique=True,
        postgresql_where=sa.text("retry_of_disbursement_id IS NULL"),
        sqlite_where=sa.text("retry_of_disbursement_id IS NULL"),
    )


def downgrade() -> None:
    connection = op.get_bind()
    has_retries = connection.scalar(
        sa.text(
            "SELECT EXISTS (SELECT 1 FROM disbursements "
            "WHERE retry_of_disbursement_id IS NOT NULL)"
        )
    )
    if has_retries:
        raise RuntimeError(
            "Cannot downgrade disbursement retries while retry history exists."
        )
    op.drop_constraint("uq_disbursement_retry_of", "disbursements", type_="unique")
    op.drop_constraint("fk_disbursement_retry_of", "disbursements", type_="foreignkey")
    op.drop_index("uq_disbursement_root_allocation_breakdown", table_name="disbursements")
    op.drop_column("disbursements", "retry_of_disbursement_id")
    op.create_unique_constraint(
        "uq_disbursement_allocation_breakdown",
        "disbursements",
        ["allocation_breakdown_id"],
    )
