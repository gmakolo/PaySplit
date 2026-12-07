"""Create minimal KYC verification records.

Revision ID: 0002_add_kyc_verifications
Revises: 0001_create_users
Create Date: 2026-12-07
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0002_add_kyc_verifications"
down_revision: Union[str, None] = "0001_create_users"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "kyc_verifications",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("provider_reference_id", sa.String(length=128), nullable=True),
        sa.Column("provider_event_id", sa.String(length=128), nullable=True),
        sa.Column("id_type", sa.String(length=16), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("provider_outcome", sa.String(length=32), nullable=True),
        sa.Column("failure_code", sa.String(length=64), nullable=True),
        sa.Column("sandbox", sa.Boolean(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False,
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False,
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("provider_event_id"),
    )
    op.create_index("ix_kyc_verifications_user_id", "kyc_verifications", ["user_id"])
    op.create_index("ix_kyc_verifications_provider_reference_id", "kyc_verifications", ["provider_reference_id"], unique=True)
    op.create_index("ix_kyc_verifications_status", "kyc_verifications", ["status"])


def downgrade() -> None:
    op.drop_index("ix_kyc_verifications_status", table_name="kyc_verifications")
    op.drop_index("ix_kyc_verifications_provider_reference_id", table_name="kyc_verifications")
    op.drop_index("ix_kyc_verifications_user_id", table_name="kyc_verifications")
    op.drop_table("kyc_verifications")
