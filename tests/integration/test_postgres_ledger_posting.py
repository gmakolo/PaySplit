"""Opt-in PostgreSQL regression test: ledger posts must commit through the triggers."""

import os
import unittest

from app.database import SessionLocal, get_engine
from app.models import Payment, User, Wallet
from app.services.payment_processing import apply_verified_transaction

ENABLED = os.getenv("RUN_POSTGRES_MIGRATION_INTEGRATION") == "1"


@unittest.skipUnless(
    ENABLED,
    "Set RUN_POSTGRES_MIGRATION_INTEGRATION=1 with a migrated PostgreSQL DATABASE_URL.",
)
class PostgresLedgerPostingTests(unittest.TestCase):
    def test_verified_payment_credit_commits_with_balance_triggers(self) -> None:
        session = SessionLocal(bind=get_engine())
        try:
            user = User(email=f"ledger-trigger-{os.getpid()}@example.com", password_hash="unused")
            session.add(user)
            session.flush()
            session.add(Wallet(user_id=user.id, balance_kobo=0))
            payment = Payment(
                user_id=user.id, provider_reference=f"ps_trigger_{user.id.hex}",
                amount_kobo=60_000_000, payment_type="checkout", status="pending",
            )
            session.add(payment)
            session.commit()

            apply_verified_transaction(session, payment, {
                "domain": "test", "reference": payment.provider_reference, "currency": "NGN",
                "amount": 60_000_000, "status": "success", "id": user.id.int % 2_000_000_000,
            })
            session.commit()  # The deferred balance triggers run here.

            self.assertEqual(session.get(Wallet, user.id).balance_kobo, 60_000_000)
            self.assertEqual(session.get(Payment, payment.id).status, "success")
        finally:
            session.close()


if __name__ == "__main__":
    unittest.main()
