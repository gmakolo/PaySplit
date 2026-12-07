"""Transaction history, receipt, statement, and inbox ownership tests."""

from datetime import date, datetime, timezone
import unittest

from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import Notification, Payment, User, Wallet
from app.routes.ledger import (
    read_account_statement, read_ledger_transaction, read_ledger_transactions, read_transaction_history,
    read_transaction_receipt, read_unified_transaction_receipt,
)
from app.routes.notifications import mark_read, read_notifications
from app.services.ledger import post_transaction, record_failed_transaction
from app.services.notifications import create_notification


class TransactionHistoryTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine, expire_on_commit=False)
        self.owner = User(email="statement-owner@example.com", password_hash="unused")
        self.other = User(email="statement-other@example.com", password_hash="unused")
        self.transactions = {}
        with self.Session() as session:
            session.add_all([self.owner, self.other])
            session.flush()
            session.add_all([Wallet(user_id=self.owner.id, balance_kobo=1200), Wallet(user_id=self.other.id, balance_kobo=900)])
            session.flush()
            self.transactions["opening"], _ = post_transaction(
                session, user_id=self.owner.id, idempotency_key="statement-opening", transaction_type="opening_balance",
                amount_kobo=500, debit_account="opening_equity", credit_account="user_wallet", description="Opening balance",
            )
            self.transactions["credit"], _ = post_transaction(
                session, user_id=self.owner.id, idempotency_key="statement-credit", transaction_type="payment_funding",
                amount_kobo=1000, debit_account="paystack_clearing", credit_account="user_wallet", description="Wallet funding", reference="pay-ref-1",
            )
            self.transactions["debit"], _ = post_transaction(
                session, user_id=self.owner.id, idempotency_key="statement-debit", transaction_type="allocation",
                amount_kobo=300, debit_account="user_wallet", credit_account="allocation_payable", description="Allocation",
            )
            self.transactions["failed"], _ = record_failed_transaction(
                session, user_id=self.owner.id, idempotency_key="statement-failed", transaction_type="payment_funding_failed",
                amount_kobo=200, description="Funding did not complete",
            )
            self.transactions["other"], _ = post_transaction(
                session, user_id=self.other.id, idempotency_key="other-credit", transaction_type="payment_funding",
                amount_kobo=900, debit_account="paystack_clearing", credit_account="user_wallet", description="Other funding",
            )
            self.pending_payment = Payment(
                user_id=self.owner.id, provider_reference="pending-payment-ref", amount_kobo=700,
                payment_type="checkout", status="pending",
            )
            session.add(self.pending_payment)
            session.flush()
            for key, txn in self.transactions.items():
                if key == "opening":
                    dt = datetime(2025, 4, 30, 10, tzinfo=timezone.utc)
                elif key == "credit":
                    dt = datetime(2025, 5, 1, 11, tzinfo=timezone.utc)
                elif key == "debit":
                    dt = datetime(2025, 5, 10, 12, tzinfo=timezone.utc)
                elif key == "failed":
                    dt = datetime(2025, 6, 3, 13, tzinfo=timezone.utc)
                else:
                    dt = datetime(2025, 5, 4, 10, tzinfo=timezone.utc)
                txn.created_at = dt
            self.pending_payment.created_at = datetime(2025, 5, 20, 9, tzinfo=timezone.utc)
            session.commit()

    def tearDown(self):
        Base.metadata.drop_all(self.engine)
        self.engine.dispose()

    def test_history_filters_and_pagination_are_scoped_to_user(self):
        with self.Session() as session:
            results = read_ledger_transactions(
                self.owner, session, limit=10, offset=0,
                start_date=date(2025, 5, 1), end_date=date(2025, 5, 31),
                transaction_type="payment_funding", status="posted",
            )
            self.assertEqual([item.id for item in results], [self.transactions["credit"].id])
            page = read_ledger_transactions(self.owner, session, limit=1, offset=0, start_date=None, end_date=None, transaction_type=None, status=None)
            self.assertEqual(len(page), 1)
            self.assertNotIn(self.transactions["other"].id, {item.id for item in page})
            other_results = read_ledger_transactions(self.other, session, limit=50, offset=0, start_date=None, end_date=None, transaction_type=None, status=None)
            self.assertEqual(other_results[0].user_id, self.other.id)

    def test_transaction_details_and_receipt_are_private_and_include_public_summary(self):
        with self.Session() as session:
            transaction_id = self.transactions["credit"].id
            detail = read_ledger_transaction(transaction_id, self.owner, session)
            receipt = read_transaction_receipt(transaction_id, self.owner, session)
            self.assertEqual(detail.amount_kobo, 1000)
            self.assertEqual(receipt.status, "posted")
            self.assertEqual(receipt.reference, "pay-ref-1")
            self.assertEqual(receipt.currency, "NGN")
            self.assertEqual(len(receipt.entries), 2)
            with self.assertRaises(HTTPException) as caught:
                read_transaction_receipt(transaction_id, self.other, session)
            self.assertEqual(caught.exception.status_code, 404)

    def test_unified_history_includes_pending_payment_and_pending_receipt(self):
        with self.Session() as session:
            pending = read_transaction_history(
                self.owner, session, limit=10, offset=0, start_date=None, end_date=None,
                transaction_type="payment_funding", status="pending",
            )
            self.assertEqual(len(pending), 1)
            self.assertEqual(pending[0]["source_type"], "payment")
            self.assertEqual(pending[0]["status"], "pending")
            receipt = read_unified_transaction_receipt(
                "payment", self.pending_payment.id, self.owner, session,
            )
            self.assertEqual(receipt.status, "pending")
            self.assertEqual(receipt.amount_kobo, 700)
            with self.assertRaises(HTTPException) as caught:
                read_unified_transaction_receipt("payment", self.pending_payment.id, self.other, session)
            self.assertEqual(caught.exception.status_code, 404)

    def test_statement_balances_and_failed_history_are_separate(self):
        with self.Session() as session:
            statement = read_account_statement(
                self.owner, session, start_date=date(2025, 5, 1), end_date=date(2025, 5, 31), limit=1, offset=0,
            )
            self.assertEqual(statement.opening_balance_kobo, 500)
            self.assertEqual(statement.closing_balance_kobo, 1200)
            self.assertEqual(statement.total_credits_kobo, 1000)
            self.assertEqual(statement.total_debits_kobo, 300)
            self.assertEqual(len(statement.transactions), 1)
            failed = read_ledger_transactions(self.owner, session, limit=10, offset=0, start_date=None, end_date=None, transaction_type=None, status="failed")
            self.assertEqual([item.id for item in failed], [self.transactions["failed"].id])


class NotificationAccessTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite+pysqlite:///:memory:", poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine, expire_on_commit=False)
        self.owner = User(email="notification-owner@example.com", password_hash="unused")
        self.other = User(email="notification-other@example.com", password_hash="unused")
        with self.Session() as session:
            session.add_all([self.owner, self.other])
            session.flush()
            self.owned, _ = create_notification(
                session, user_id=self.owner.id, idempotency_key="success-1", notification_type="transaction_succeeded",
                title="Transaction successful", message="Payment confirmed.", details={"amount_kobo": 123},
            )
            self.foreign, _ = create_notification(
                session, user_id=self.other.id, idempotency_key="success-2", notification_type="transaction_succeeded",
                title="Transaction successful", message="Other user's payment confirmed.",
            )
            session.commit()

    def tearDown(self):
        Base.metadata.drop_all(self.engine)
        self.engine.dispose()

    def test_notification_list_and_read_mutation_enforce_ownership(self):
        with self.Session() as session:
            notifications = read_notifications(self.owner, session, limit=10, offset=0, unread_only=True)
            self.assertEqual([item.id for item in notifications], [self.owned.id])
            marked = mark_read(self.owned.id, self.owner, session)
            self.assertTrue(marked.is_read)
            with self.assertRaises(HTTPException) as caught:
                mark_read(self.foreign.id, self.owner, session)
            self.assertEqual(caught.exception.status_code, 404)

    def test_notification_creation_is_idempotent(self):
        with self.Session() as session:
            existing, created = create_notification(
                session, user_id=self.owner.id, idempotency_key="success-1", notification_type="transaction_succeeded",
                title="Duplicate", message="Must not duplicate.",
            )
            session.commit()
            self.assertFalse(created)
            self.assertEqual(existing.id, self.owned.id)
            self.assertEqual(session.scalar(select(Notification.id).where(Notification.user_id == self.owner.id)), self.owned.id)


if __name__ == "__main__":
    unittest.main()
