"""Fix the ledger balance trigger so it works for both ledger tables.

PL/pgSQL evaluates both branches of a CASE expression's record references, so
``NEW.transaction_id`` was resolved even when the trigger fired for
``ledger_transactions`` (which has no such column). Every ledger post then
failed at COMMIT on PostgreSQL. SQLite-based unit tests do not run this trigger.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0012_fix_ledger_balance_trigger"
down_revision: Union[str, None] = "0011_salary_funding_sources"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_BODY = """
        CREATE OR REPLACE FUNCTION paysplit_assert_ledger_balance() RETURNS trigger AS $$
        DECLARE
            journal_id uuid;
            journal_status varchar(12);
            expected_debits bigint;
            expected_credits bigint;
            actual_debits bigint;
            actual_credits bigint;
        BEGIN
            {journal_lookup}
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
"""

_FIXED_LOOKUP = """IF TG_TABLE_NAME = 'ledger_transactions' THEN
                journal_id := NEW.id;
            ELSE
                journal_id := NEW.transaction_id;
            END IF;"""

_ORIGINAL_LOOKUP = (
    "journal_id := CASE WHEN TG_TABLE_NAME = 'ledger_transactions' "
    "THEN NEW.id ELSE NEW.transaction_id END;"
)


def upgrade() -> None:
    op.execute(sa.text(_BODY.replace("{journal_lookup}", _FIXED_LOOKUP)))


def downgrade() -> None:
    op.execute(sa.text(_BODY.replace("{journal_lookup}", _ORIGINAL_LOOKUP)))
