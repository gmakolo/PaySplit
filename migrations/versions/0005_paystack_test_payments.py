"""Add Paystack Test Mode wallet payments and collection accounts.

Revision ID: 0005_paystack_test_payments
Revises: 0004_salary_allocation
Create Date: 2026-12-07
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0005_paystack_test_payments"
down_revision: Union[str, None] = "0004_salary_allocation"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "payments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=100), nullable=True),
        sa.Column("provider_reference", sa.String(length=100), nullable=False),
        sa.Column("provider_transaction_id", sa.String(length=20), nullable=True),
        sa.Column("amount_kobo", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(length=3), server_default="NGN", nullable=False),
        sa.Column("payment_type", sa.String(length=24), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="pending", nullable=False),
        sa.Column("authorization_url", sa.String(length=500), nullable=True),
        sa.Column("access_code", sa.String(length=100), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("amount_kobo > 0", name="ck_payment_amount_positive"),
        sa.CheckConstraint("status IN ('pending', 'success', 'failed')", name="ck_payment_status_valid"),
        sa.CheckConstraint("payment_type IN ('checkout', 'dedicated_account')", name="ck_payment_type_valid"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "idempotency_key", name="uq_payment_user_idempotency"),
        sa.UniqueConstraint("provider_reference", name="uq_payment_provider_reference"),
        sa.UniqueConstraint("provider_transaction_id", name="uq_payment_provider_transaction_id"),
    )
    op.create_index("ix_payments_user_id", "payments", ["user_id"])

    op.create_table(
        "paystack_accounts",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("customer_code", sa.String(length=80), nullable=False),
        sa.Column("dedicated_account_id", sa.BigInteger(), nullable=False),
        sa.Column("account_number_ciphertext", sa.LargeBinary(), nullable=False),
        sa.Column("account_name", sa.String(length=150), nullable=False),
        sa.Column("bank_name", sa.String(length=100), nullable=False),
        sa.Column("bank_slug", sa.String(length=50), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id"),
        sa.UniqueConstraint("customer_code"),
        sa.UniqueConstraint("dedicated_account_id"),
    )


def downgrade() -> None:
    op.drop_table("paystack_accounts")
    op.drop_index("ix_payments_user_id", table_name="payments")
    op.drop_table("payments")
