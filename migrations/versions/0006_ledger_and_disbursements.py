"""Create immutable double-entry ledger and allocation disbursement records.

Revision ID: 0006_ledger_and_disbursements
Revises: 0005_paystack_test_payments
Create Date: 2026-12-07
"""

from datetime import datetime, timezone
from typing import Sequence, Union
from uuid import uuid4

from alembic import op
import sqlalchemy as sa

revision: str = "0006_ledger_and_disbursements"
down_revision: Union[str, None] = "0005_paystack_test_payments"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("allocation_cycles", sa.Column("idempotency_key", sa.String(length=100), nullable=True))
    op.execute(sa.text("UPDATE allocation_cycles SET idempotency_key = cycle_reference WHERE idempotency_key IS NULL"))
    op.alter_column("allocation_cycles", "idempotency_key", existing_type=sa.String(length=100), nullable=False)
    op.create_unique_constraint(
        "uq_allocation_cycle_user_idempotency", "allocation_cycles", ["user_id", "idempotency_key"]
    )

    op.create_table(
        "ledger_transactions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=160), nullable=False),
        sa.Column("transaction_type", sa.String(length=40), nullable=False),
        sa.Column("status", sa.String(length=12), nullable=False),
        sa.Column("amount_kobo", sa.BigInteger(), nullable=False),
        sa.Column("debit_total_kobo", sa.BigInteger(), nullable=False),
        sa.Column("credit_total_kobo", sa.BigInteger(), nullable=False),
        sa.Column("description", sa.String(length=200), nullable=False),
        sa.Column("reference", sa.String(length=120), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.CheckConstraint("amount_kobo > 0", name="ck_ledger_txn_amount_positive"),
        sa.CheckConstraint(
            "(status = 'posted' AND debit_total_kobo = amount_kobo AND credit_total_kobo = amount_kobo) "
            "OR (status = 'failed' AND debit_total_kobo = 0 AND credit_total_kobo = 0)",
            name="ck_ledger_txn_balanced_status",
        ),
        sa.CheckConstraint("status IN ('posted', 'failed')", name="ck_ledger_txn_status_valid"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "idempotency_key", name="uq_ledger_user_idempotency"),
    )
    op.create_index("ix_ledger_transactions_user_id", "ledger_transactions", ["user_id"])

    op.create_table(
        "ledger_entries",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("transaction_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("account_code", sa.String(length=40), nullable=False),
        sa.Column("side", sa.String(length=8), nullable=False),
        sa.Column("amount_kobo", sa.BigInteger(), nullable=False),
        sa.CheckConstraint("amount_kobo > 0", name="ck_ledger_entry_amount_positive"),
        sa.CheckConstraint("side IN ('debit', 'credit')", name="ck_ledger_entry_side_valid"),
        sa.ForeignKeyConstraint(["transaction_id"], ["ledger_transactions.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_ledger_entries_transaction_id", "ledger_entries", ["transaction_id"])
    op.create_index("ix_ledger_entries_user_id", "ledger_entries", ["user_id"])

    op.create_table(
        "disbursements",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("allocation_breakdown_id", sa.Uuid(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=160), nullable=False),
        sa.Column("provider_reference", sa.String(length=120), nullable=True),
        sa.Column("amount_kobo", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(length=12), server_default="pending", nullable=False),
        sa.Column("failure_code", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("amount_kobo > 0", name="ck_disbursement_amount_positive"),
        sa.CheckConstraint("status IN ('pending', 'succeeded', 'failed')", name="ck_disbursement_status_valid"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["allocation_breakdown_id"], ["allocation_breakdowns.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("allocation_breakdown_id", name="uq_disbursement_allocation_breakdown"),
        sa.UniqueConstraint("user_id", "idempotency_key", name="uq_disbursement_user_idempotency"),
        sa.UniqueConstraint("provider_reference", name="uq_disbursement_provider_reference"),
    )
    op.create_index("ix_disbursements_user_id", "disbursements", ["user_id"])

    # Seed an opening-balance posting for wallets that predate the ledger.
    bind = op.get_bind()
    wallets = bind.execute(sa.text("SELECT user_id, balance_kobo FROM wallets WHERE balance_kobo > 0")).mappings()
    for wallet in wallets:
        transaction_id = uuid4()
        amount = int(wallet["balance_kobo"])
        now = datetime.now(timezone.utc)
        bind.execute(
            sa.text(
                "INSERT INTO ledger_transactions "
                "(id, user_id, idempotency_key, transaction_type, status, amount_kobo, debit_total_kobo, "
                "credit_total_kobo, description, reference, created_at) "
                "VALUES (:id, :user_id, :key, 'opening_balance', 'posted', :amount, :amount, :amount, "
                "'Opening wallet balance on ledger activation', NULL, :created_at)"
            ),
            {"id": transaction_id, "user_id": wallet["user_id"], "key": f"opening:{wallet['user_id']}", "amount": amount, "created_at": now},
        )
        bind.execute(
            sa.text(
                "INSERT INTO ledger_entries (id, transaction_id, user_id, account_code, side, amount_kobo) "
                "VALUES (:id, :transaction_id, :user_id, :account, :side, :amount)"
            ),
            {"id": uuid4(), "transaction_id": transaction_id, "user_id": wallet["user_id"], "account": "opening_equity", "side": "debit", "amount": amount},
        )
        bind.execute(
            sa.text(
                "INSERT INTO ledger_entries (id, transaction_id, user_id, account_code, side, amount_kobo) "
                "VALUES (:id, :transaction_id, :user_id, :account, :side, :amount)"
            ),
            {"id": uuid4(), "transaction_id": transaction_id, "user_id": wallet["user_id"], "account": "user_wallet", "side": "credit", "amount": amount},
        )

    # Enforce append-only history on PostgreSQL; corrections are new postings.
    op.execute(sa.text("""
        CREATE FUNCTION paysplit_reject_ledger_mutation() RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'ledger history is append-only; create a correcting transaction';
        END;
        $$ LANGUAGE plpgsql
    """))
    for table in ("ledger_transactions", "ledger_entries"):
        op.execute(sa.text(
            f"CREATE TRIGGER {table}_append_only BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION paysplit_reject_ledger_mutation()"
        ))
    op.execute(sa.text("""
        CREATE FUNCTION paysplit_assert_ledger_balance() RETURNS trigger AS $$
        DECLARE
            journal_id uuid;
            journal_status varchar(12);
            expected_debits bigint;
            expected_credits bigint;
            actual_debits bigint;
            actual_credits bigint;
        BEGIN
            journal_id := CASE WHEN TG_TABLE_NAME = 'ledger_transactions' THEN NEW.id ELSE NEW.transaction_id END;
            SELECT status, debit_total_kobo, credit_total_kobo
              INTO journal_status, expected_debits, expected_credits
              FROM ledger_transactions WHERE id = journal_id;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'ledger transaction missing for entry';
            END IF;
            SELECT COALESCE(SUM(amount_kobo) FILTER (WHERE side = 'debit'), 0),
                   COALESCE(SUM(amount_kobo) FILTER (WHERE side = 'credit'), 0)
              INTO actual_debits, actual_credits
              FROM ledger_entries WHERE transaction_id = journal_id;
            IF journal_status = 'posted' AND
               (actual_debits <> expected_debits OR actual_credits <> expected_credits OR actual_debits <> actual_credits) THEN
                RAISE EXCEPTION 'ledger transaction entries do not balance';
            END IF;
            IF journal_status = 'failed' AND (actual_debits <> 0 OR actual_credits <> 0) THEN
                RAISE EXCEPTION 'failed ledger event cannot contain postings';
            END IF;
            RETURN NULL;
        END;
        $$ LANGUAGE plpgsql
    """))
    op.execute(sa.text(
        "CREATE CONSTRAINT TRIGGER ledger_transactions_balance "
        "AFTER INSERT ON ledger_transactions DEFERRABLE INITIALLY DEFERRED "
        "FOR EACH ROW EXECUTE FUNCTION paysplit_assert_ledger_balance()"
    ))
    op.execute(sa.text(
        "CREATE CONSTRAINT TRIGGER ledger_entries_balance "
        "AFTER INSERT ON ledger_entries DEFERRABLE INITIALLY DEFERRED "
        "FOR EACH ROW EXECUTE FUNCTION paysplit_assert_ledger_balance()"
    ))


def downgrade() -> None:
    op.execute(sa.text("DROP TRIGGER IF EXISTS ledger_entries_balance ON ledger_entries"))
    op.execute(sa.text("DROP TRIGGER IF EXISTS ledger_transactions_balance ON ledger_transactions"))
    op.execute(sa.text("DROP FUNCTION IF EXISTS paysplit_assert_ledger_balance()"))
    for table in ("ledger_entries", "ledger_transactions"):
        op.execute(sa.text(f"DROP TRIGGER IF EXISTS {table}_append_only ON {table}"))
    op.execute(sa.text("DROP FUNCTION IF EXISTS paysplit_reject_ledger_mutation()"))
    op.drop_index("ix_disbursements_user_id", table_name="disbursements")
    op.drop_table("disbursements")
    op.drop_index("ix_ledger_entries_user_id", table_name="ledger_entries")
    op.drop_index("ix_ledger_entries_transaction_id", table_name="ledger_entries")
    op.drop_table("ledger_entries")
    op.drop_index("ix_ledger_transactions_user_id", table_name="ledger_transactions")
    op.drop_table("ledger_transactions")
    op.drop_constraint("uq_allocation_cycle_user_idempotency", "allocation_cycles", type_="unique")
    op.drop_column("allocation_cycles", "idempotency_key")
