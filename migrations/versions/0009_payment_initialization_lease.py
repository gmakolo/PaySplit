"""Prevent concurrent provider initialization for one idempotent payment.

Revision ID: 0009_payment_initialization_lease
Revises: 0008_history_receipts_notifications
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0009_payment_initialization_lease"
down_revision: Union[str, None] = "0008_history_receipts_notifications"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("payments", sa.Column("initialization_lease_until", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("payments", "initialization_lease_until")
