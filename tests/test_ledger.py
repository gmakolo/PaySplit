"""Financial ledger, payout outcomes, idempotency, concurrency, and reconciliation tests."""

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import tempfile
import threading
import unittest
from uuid import uuid4

from sqlalchemy import create_engine, func, select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models.allocation_rule import AllocationRule
from app.models.disbursement import Disbursement
from app.models.ledger import LedgerEntry, LedgerTransaction
from app.models.payment import Payment
from app.models.user import User
from app.models.wallet import Wallet
from app.services.allocation_engine import AllocationError
from app.services.ledger import (
    LedgerError,
    create_wallet_correction,
    post_transaction,
    reconcile_wallet,
    settle_disbursement,
)
from app.services.salary_cycles import create_wallet_allocation_cycle


class LedgerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False})
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine, expire_on_commit=False)
        self.user = User(email="ledger@example.com", password_hash="unused")
        with self.Session() as session:
            session.add(self.user)
            session.flush()
            session.add(Wallet(user_id=self.user.id, balance_kobo=0))
            session.commit()
            session.refresh(self.user)

    def tearDown(self) -> None:
        Base.metadata.drop_all(self.engine)
        self.engine.dispose()

    def _create_rule(self, session, amount: int = 300):
        rule = AllocationRule(
            user_id=self.user.id,
            name="Family allocation",
            destination_name="Family",
            rule_type="fixed",
            fixed_amount_kobo=amount,
            percentage_bps=None,
            priority=0,
            is_enabled=True,
        )
        session.add(rule)
        session.flush()
        return rule

    def _record_verified_funding_fixture(self, session, amount: int):
        """Seed a pre-verified funding posting for ledger-only tests."""
        payment = Payment(
            user_id=self.user.id,
            provider_reference=f"verified-salary-fixture-{uuid4().hex}",
            amount_kobo=amount,
            payment_type="dedicated_account",
            status="success",
            salary_allocation_available=True,
        )
        session.add(payment)
        session.flush()
        transaction, created = post_transaction(
            session,
            user_id=self.user.id,
            idempotency_key=f"verified-fixture:{amount}",
            transaction_type="salary_funding",
            amount_kobo=amount,
            debit_account="paystack_clearing",
            credit_account="user_wallet",
            description="Test fixture: verified funding already posted",
            reference=f"verified-fixture-{amount}",
        )
        self.assertTrue(created)
        wallet = session.get(Wallet, self.user.id)
        wallet.balance_kobo += amount
        return payment.id

    def test_posted_transactions_are_double_entry_and_idempotent(self) -> None:
        with self.Session() as session:
            transaction, created = post_transaction(
                session,
                user_id=self.user.id,
                idempotency_key="paystack:test-reference",
                transaction_type="payment_funding",
                amount_kobo=2500,
                debit_account="paystack_clearing",
                credit_account="user_wallet",
                description="Verified sandbox payment",
                reference="test-reference",
            )
            session.commit()
            same, created_again = post_transaction(
                session,
                user_id=self.user.id,
                idempotency_key="paystack:test-reference",
                transaction_type="payment_funding",
                amount_kobo=2500,
                debit_account="paystack_clearing",
                credit_account="user_wallet",
                description="Verified sandbox payment",
                reference="test-reference",
            )
            self.assertTrue(created)
            self.assertFalse(created_again)
            self.assertEqual(transaction.id, same.id)
            self.assertEqual(len(transaction.entries), 2)
            self.assertEqual(sum(e.amount_kobo for e in transaction.entries if e.side == "debit"), 2500)
            self.assertEqual(sum(e.amount_kobo for e in transaction.entries if e.side == "credit"), 2500)

    def test_wallet_funded_allocations_and_failed_payout_refund_reconcile(self) -> None:
        with self.Session() as session:
            self._create_rule(session, 300)
            funding_id = self._record_verified_funding_fixture(session, 1000)
            cycle, _ = create_wallet_allocation_cycle(
                session, user_id=self.user.id, cycle_reference="payroll-1", funding_payment_id=funding_id,
                idempotency_key="execute-payroll-1"
            )
            disbursement = session.scalar(select(Disbursement).where(Disbursement.user_id == self.user.id))
            session.commit()
            self.assertEqual(session.get(Wallet, self.user.id).balance_kobo, 700)
            result = reconcile_wallet(session, self.user.id)
            self.assertTrue(result.reconciled)
            self.assertEqual(result.ledger_balance_kobo, 700)
            self.assertEqual(session.scalar(select(func.count()).select_from(LedgerTransaction)), 2)

            failed = settle_disbursement(
                session,
                disbursement_id=disbursement.id,
                succeeded=False,
                provider_reference="payout-ref-fail",
                failure_code="recipient_rejected",
            )
            session.commit()
            self.assertEqual(failed.status, "failed")
            self.assertEqual(session.get(Wallet, self.user.id).balance_kobo, 1000)
            self.assertEqual(session.scalar(select(func.count()).select_from(LedgerTransaction)), 4)
            result = reconcile_wallet(session, self.user.id)
            self.assertTrue(result.reconciled)

            # Re-delivery of the same outcome is idempotent and creates no new postings.
            settle_disbursement(session, disbursement_id=disbursement.id, succeeded=False, failure_code="recipient_rejected")
            session.commit()
            self.assertEqual(session.get(Wallet, self.user.id).balance_kobo, 1000)
            self.assertEqual(session.scalar(select(func.count()).select_from(LedgerTransaction)), 4)

    def test_successful_disbursement_is_recorded_without_double_charging_wallet(self) -> None:
        with self.Session() as session:
            self._create_rule(session, 300)
            funding_id = self._record_verified_funding_fixture(session, 1000)
            create_wallet_allocation_cycle(
                session, user_id=self.user.id, cycle_reference="payroll-2", funding_payment_id=funding_id
            )
            disbursement = session.scalar(select(Disbursement).where(Disbursement.user_id == self.user.id))
            session.commit()
            settled = settle_disbursement(
                session, disbursement_id=disbursement.id, succeeded=True, provider_reference="provider-payout-123"
            )
            session.commit()
            self.assertEqual(settled.status, "succeeded")
            self.assertEqual(session.get(Wallet, self.user.id).balance_kobo, 700)
            self.assertTrue(reconcile_wallet(session, self.user.id).reconciled)

    def test_duplicate_salary_execution_does_not_duplicate_ledger_or_credit(self) -> None:
        with self.Session() as session:
            self._create_rule(session, 100)
            funding_id = self._record_verified_funding_fixture(session, 1000)
            create_wallet_allocation_cycle(
                session, user_id=self.user.id, cycle_reference="same-cycle", funding_payment_id=funding_id,
                idempotency_key="execute-same-001"
            )
            session.commit()
            with self.assertRaises(AllocationError):
                create_wallet_allocation_cycle(
                    session, user_id=self.user.id, cycle_reference="different-cycle", funding_payment_id=funding_id,
                    idempotency_key="execute-same-001"
                )
            session.rollback()
            self.assertEqual(session.get(Wallet, self.user.id).balance_kobo, 900)
            self.assertEqual(session.scalar(select(func.count()).select_from(LedgerTransaction)), 2)

    def test_reconciliation_reports_mismatch_without_mutating_history(self) -> None:
        with self.Session() as session:
            post_transaction(
                session, user_id=self.user.id, idempotency_key="opening-one", transaction_type="opening_balance",
                amount_kobo=450, debit_account="opening_equity", credit_account="user_wallet", description="Opening"
            )
            session.get(Wallet, self.user.id).balance_kobo = 450
            session.commit()
            transaction_count = session.scalar(select(func.count()).select_from(LedgerTransaction))
            session.get(Wallet, self.user.id).balance_kobo = 475
            session.commit()
            report = reconcile_wallet(session, self.user.id)
            self.assertFalse(report.reconciled)
            self.assertEqual(report.difference_kobo, 25)
            self.assertEqual(session.scalar(select(func.count()).select_from(LedgerTransaction)), transaction_count)

    def test_corrections_are_new_balanced_entries_and_debit_cannot_overdraw(self) -> None:
        with self.Session() as session:
            create_wallet_correction(
                session, user_id=self.user.id, idempotency_key="correction-1", amount_kobo=200, direction="credit", reason="manual review"
            )
            session.commit()
            correction_count = session.scalar(select(func.count()).select_from(LedgerTransaction))
            self.assertEqual(session.get(Wallet, self.user.id).balance_kobo, 200)
            with self.assertRaises(LedgerError):
                create_wallet_correction(
                    session, user_id=self.user.id, idempotency_key="correction-2", amount_kobo=201, direction="debit", reason="reversal"
                )
            session.rollback()
            self.assertEqual(session.scalar(select(func.count()).select_from(LedgerTransaction)), correction_count)
            self.assertTrue(reconcile_wallet(session, self.user.id).reconciled)


class ConcurrentExecutionTests(unittest.TestCase):
    def test_same_execution_idempotency_key_wins_only_once_under_concurrency(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "concurrent.sqlite"
            engine = create_engine(f"sqlite+pysqlite:///{db_path}", connect_args={"timeout": 10})
            Base.metadata.create_all(engine)
            Session = sessionmaker(bind=engine, expire_on_commit=False)
            user = User(email="parallel-ledger@example.com", password_hash="unused")
            with Session() as session:
                session.add(user)
                session.flush()
                session.add(Wallet(user_id=user.id, balance_kobo=0))
                post_transaction(
                    session, user_id=user.id, idempotency_key="concurrent-verified-funding",
                    transaction_type="payment_funding", amount_kobo=1000,
                    debit_account="paystack_clearing", credit_account="user_wallet",
                    description="Test fixture: verified funding already posted",
                )
                session.get(Wallet, user.id).balance_kobo = 1000
                salary_payment = Payment(
                    user_id=user.id, provider_reference="concurrent-salary-fixture",
                    amount_kobo=1000, payment_type="dedicated_account", status="success",
                    salary_allocation_available=True,
                )
                session.add(salary_payment)
                session.flush()
                session.add(AllocationRule(
                    user_id=user.id, name="Fixed", destination_name="Savings", rule_type="fixed",
                    fixed_amount_kobo=100, priority=0, is_enabled=True,
                ))
                session.commit()
                session.refresh(user)

            barrier = threading.Barrier(2)

            def execute(reference: str) -> str:
                with Session() as session:
                    barrier.wait(timeout=5)
                    try:
                        create_wallet_allocation_cycle(
                            session, user_id=user.id, cycle_reference=reference,
                            funding_payment_id=salary_payment.id,
                            idempotency_key="concurrent-execution-001",
                        )
                        session.commit()
                        return "created"
                    except (AllocationError, IntegrityError, OperationalError):
                        session.rollback()
                        return "rejected"

            with ThreadPoolExecutor(max_workers=2) as pool:
                outcomes = list(pool.map(execute, ("concurrent-a", "concurrent-b")))
            with Session() as session:
                self.assertEqual(outcomes.count("created"), 1)
                self.assertEqual(session.scalar(select(func.count()).select_from(LedgerTransaction)), 2)
                self.assertEqual(session.get(Wallet, user.id).balance_kobo, 900)
                self.assertTrue(reconcile_wallet(session, user.id).reconciled)
            engine.dispose()


if __name__ == "__main__":
    unittest.main()
