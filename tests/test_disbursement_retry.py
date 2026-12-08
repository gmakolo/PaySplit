"""Confirmed payout retry tests; all provider calls are mocked."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import AsyncMock, patch

from cryptography.fernet import Fernet
from sqlalchemy import create_engine, func, select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import (
    AllocationRule,
    Beneficiary,
    Disbursement,
    DisbursementAttempt,
    KYCVerification,
    LedgerEntry,
    LedgerTransaction,
    Payment,
    User,
    Wallet,
)
from app.services.disbursement_retries import (
    DisbursementRetryError,
    retry_failed_disbursement,
)
from app.services.disbursement_worker import process_disbursement
from app.services.ledger import post_transaction, settle_disbursement
from app.services.paystack import PaystackError
from app.services.salary_cycles import create_wallet_allocation_cycle


class DisbursementRetryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.env_before = {
            name: os.environ.get(name)
            for name in (
                "PAYSTACK_SECRET_KEY",
                "BENEFICIARY_ENCRYPTION_KEY",
                "DEMO_ALLOW_SANDBOX_KYC_PAYOUTS",
            )
        }
        os.environ["PAYSTACK_SECRET_KEY"] = "sk_test_retry-unit-test"
        os.environ["BENEFICIARY_ENCRYPTION_KEY"] = Fernet.generate_key().decode()
        os.environ["DEMO_ALLOW_SANDBOX_KYC_PAYOUTS"] = "false"
        self.engine = create_engine(
            "sqlite+pysqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine, expire_on_commit=False)
        cipher = Fernet(os.environ["BENEFICIARY_ENCRYPTION_KEY"].encode())
        with self.Session() as session:
            self.user = User(email="retry@example.com", password_hash="unused")
            session.add(self.user)
            session.flush()
            session.add(Wallet(user_id=self.user.id, balance_kobo=5_000))
            salary_payment = Payment(
                user_id=self.user.id,
                provider_reference="retry-salary-fixture",
                amount_kobo=5_000,
                payment_type="dedicated_account",
                status="success",
                salary_allocation_available=True,
            )
            session.add(salary_payment)
            session.add(KYCVerification(
                user_id=self.user.id,
                provider="approved_live_provider",
                status="verified",
                sandbox=False,
                id_type="nin",
            ))
            post_transaction(
                session,
                user_id=self.user.id,
                idempotency_key="retry-test-funding",
                transaction_type="salary_funding",
                amount_kobo=5_000,
                debit_account="paystack_clearing",
                credit_account="user_wallet",
                description="Verified funding fixture",
            )
            beneficiary = Beneficiary(
                user_id=self.user.id,
                account_name="Test Recipient",
                bank_code="057",
                account_number_ciphertext=cipher.encrypt(b"1000000001"),
            )
            session.add(beneficiary)
            session.flush()
            session.add(AllocationRule(
                user_id=self.user.id,
                beneficiary_id=beneficiary.id,
                name="Test payout",
                destination_name="Test recipient",
                rule_type="fixed",
                fixed_amount_kobo=1_000,
                percentage_bps=None,
                priority=0,
                is_enabled=True,
            ))
            session.commit()
            cycle, _ = create_wallet_allocation_cycle(
                session,
                user_id=self.user.id,
                cycle_reference="retry-test-cycle",
                funding_payment_id=salary_payment.id,
            )
            self.original_id = session.scalar(select(Disbursement.id))
            session.commit()
            original = session.get(Disbursement, self.original_id)
            session.add(DisbursementAttempt(
                disbursement_id=original.id,
                attempt_number=1,
                status="failed",
                failure_code="provider_failed",
                finished_at=datetime.now(timezone.utc),
            ))
            session.flush()
            settle_disbursement(
                session,
                disbursement_id=original.id,
                succeeded=False,
                provider_reference=original.provider_reference,
                failure_code="provider_failed",
            )
            session.commit()
            self.original_reference = original.provider_reference

        self.engine_patch = patch("app.services.disbursement_worker.get_engine", return_value=self.engine)
        self.engine_patch.start()

    async def asyncTearDown(self) -> None:
        self.engine_patch.stop()
        Base.metadata.drop_all(self.engine)
        self.engine.dispose()
        for name, value in self.env_before.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value

    def _retry(self):
        with self.Session() as session:
            retry = retry_failed_disbursement(
                session, user_id=self.user.id, disbursement_id=self.original_id
            )
            session.commit()
            session.refresh(retry)
            return retry

    async def test_confirmed_failure_can_be_re_reserved_and_settled_once(self) -> None:
        retry = self._retry()
        self.assertNotEqual(retry.id, self.original_id)
        self.assertNotEqual(retry.provider_reference, self.original_reference)
        self.assertEqual(retry.retry_of_disbursement_id, self.original_id)
        self.assertEqual(retry.status, "pending")

        with self.Session() as session:
            original = session.get(Disbursement, self.original_id)
            wallet = session.get(Wallet, self.user.id)
            reservation = session.scalar(select(LedgerTransaction).where(
                LedgerTransaction.idempotency_key
                == f"disbursement-retry-reservation:{self.original_id}"
            ))
            self.assertEqual(original.status, "failed")
            self.assertEqual(wallet.balance_kobo, 4_000)
            self.assertEqual(reservation.transaction_type, "disbursement_retry_reservation")
            self.assertEqual(reservation.status, "posted")
            entries = list(session.scalars(select(LedgerEntry).where(
                LedgerEntry.transaction_id == reservation.id
            )))
            self.assertEqual(
                {(entry.account_code, entry.side, entry.amount_kobo) for entry in entries},
                {
                    ("user_wallet", "debit", 1_000),
                    ("allocation_payable", "credit", 1_000),
                },
            )

        client = type("Provider", (), {})()
        client.verify_test_transfer = AsyncMock(side_effect=[
            PaystackError("not found", not_found=True),
            {
                "domain": "test",
                "reference": retry.provider_reference,
                "amount": retry.amount_kobo,
                "currency": "NGN",
                "status": "success",
            },
        ])
        client.create_test_transfer_recipient = AsyncMock(return_value={"recipient_code": "RCP_test"})
        client.initiate_test_transfer = AsyncMock(return_value={"transfer_code": "TRF_test"})
        result = await process_disbursement(retry.id, client=client)
        self.assertEqual(result, "succeeded")
        client.initiate_test_transfer.assert_awaited_once()
        self.assertEqual(client.initiate_test_transfer.await_args.kwargs["reference"], retry.provider_reference)

        with self.Session() as session:
            self.assertEqual(session.get(Disbursement, self.original_id).status, "failed")
            self.assertEqual(session.get(Disbursement, retry.id).status, "succeeded")
            self.assertEqual(session.get(Wallet, self.user.id).balance_kobo, 4_000)
            self.assertIsNotNone(session.scalar(select(LedgerTransaction.id).where(
                LedgerTransaction.idempotency_key == f"disbursement-success:{retry.id}"
            )))

    async def test_insufficient_wallet_balance_rejects_without_reservation(self) -> None:
        with self.Session() as session:
            session.get(Wallet, self.user.id).balance_kobo = 999
            session.commit()
            with self.assertRaises(DisbursementRetryError) as caught:
                retry_failed_disbursement(
                    session, user_id=self.user.id, disbursement_id=self.original_id
                )
            self.assertEqual(caught.exception.code, "insufficient_wallet_funds")
            session.rollback()

        with self.Session() as session:
            self.assertEqual(session.get(Wallet, self.user.id).balance_kobo, 999)
            self.assertIsNone(session.scalar(select(Disbursement.id).where(
                Disbursement.retry_of_disbursement_id == self.original_id
            )))
            self.assertIsNone(session.scalar(select(LedgerTransaction.id).where(
                LedgerTransaction.idempotency_key
                == f"disbursement-retry-reservation:{self.original_id}"
            )))

    async def test_duplicate_retry_is_rejected_without_second_reservation(self) -> None:
        self._retry()
        with self.Session() as session:
            with self.assertRaises(DisbursementRetryError) as caught:
                retry_failed_disbursement(
                    session, user_id=self.user.id, disbursement_id=self.original_id
                )
            self.assertEqual(caught.exception.code, "disbursement_already_retried")
            session.rollback()
            self.assertEqual(session.get(Wallet, self.user.id).balance_kobo, 4_000)
            retry_ids = list(session.scalars(select(Disbursement.id).where(
                Disbursement.retry_of_disbursement_id == self.original_id
            )))
            self.assertEqual(len(retry_ids), 1)

    async def test_database_constraint_rejects_concurrent_duplicate_successor(self) -> None:
        retry = self._retry()
        with self.Session() as session:
            session.add(Disbursement(
                user_id=self.user.id,
                allocation_breakdown_id=retry.allocation_breakdown_id,
                retry_of_disbursement_id=self.original_id,
                idempotency_key="concurrent-duplicate-child",
                provider_reference="psd_concurrent_duplicate",
                amount_kobo=retry.amount_kobo,
                status="pending",
            ))
            with self.assertRaises(IntegrityError):
                session.flush()
            session.rollback()
        with self.Session() as session:
            self.assertEqual(session.get(Wallet, self.user.id).balance_kobo, 4_000)
            self.assertEqual(session.scalar(select(Disbursement.id).where(
                Disbursement.retry_of_disbursement_id == self.original_id
            )), retry.id)

    async def test_concurrent_retry_requests_reserve_funds_only_once(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            engine = create_engine(
                f"sqlite+pysqlite:///{Path(temp_dir) / 'concurrent-retry.sqlite3'}",
                connect_args={"timeout": 5},
            )
            Base.metadata.create_all(engine)
            Session = sessionmaker(bind=engine, expire_on_commit=False)
            cipher = Fernet(os.environ["BENEFICIARY_ENCRYPTION_KEY"].encode())
            with Session() as session:
                user = User(email="concurrent-retry@example.com", password_hash="unused")
                session.add(user)
                session.flush()
                user_id = user.id
                session.add(Wallet(user_id=user_id, balance_kobo=5_000))
                payment = Payment(
                    user_id=user_id, provider_reference="concurrent-retry-funding",
                    amount_kobo=5_000, payment_type="dedicated_account", status="success",
                    salary_allocation_available=True,
                )
                session.add(payment)
                session.add(KYCVerification(
                    user_id=user_id, provider="approved_live_provider", status="verified",
                    sandbox=False, id_type="nin",
                ))
                post_transaction(
                    session, user_id=user_id, idempotency_key="concurrent-retry-funding-ledger",
                    transaction_type="salary_funding", amount_kobo=5_000,
                    debit_account="paystack_clearing", credit_account="user_wallet",
                    description="Concurrent retry funding fixture",
                )
                beneficiary = Beneficiary(
                    user_id=user_id, account_name="Test Recipient", bank_code="057",
                    account_number_ciphertext=cipher.encrypt(b"1000000001"),
                )
                session.add(beneficiary)
                session.flush()
                session.add(AllocationRule(
                    user_id=user_id, beneficiary_id=beneficiary.id, name="Retry payout",
                    destination_name="Test recipient", rule_type="fixed", fixed_amount_kobo=1_000,
                    percentage_bps=None, priority=0, is_enabled=True,
                ))
                session.commit()
                cycle, _ = create_wallet_allocation_cycle(
                    session, user_id=user_id, cycle_reference="concurrent-retry-cycle",
                    funding_payment_id=payment.id,
                )
                original_id = session.scalar(select(Disbursement.id))
                session.add(DisbursementAttempt(
                    disbursement_id=original_id, attempt_number=1, status="failed",
                    failure_code="provider_failed", finished_at=datetime.now(timezone.utc),
                ))
                session.flush()
                original = session.get(Disbursement, original_id)
                settle_disbursement(
                    session, disbursement_id=original_id, succeeded=False,
                    provider_reference=original.provider_reference, failure_code="provider_failed",
                )
                session.commit()

            barrier = threading.Barrier(2)

            def retry_once() -> str:
                with Session() as session:
                    barrier.wait(timeout=5)
                    try:
                        retry_failed_disbursement(
                            session, user_id=user_id, disbursement_id=original_id
                        )
                        session.commit()
                        return "created"
                    except (DisbursementRetryError, IntegrityError, OperationalError):
                        session.rollback()
                        return "rejected"

            try:
                with ThreadPoolExecutor(max_workers=2) as pool:
                    outcomes = list(pool.map(lambda _: retry_once(), range(2)))
                with Session() as session:
                    self.assertEqual(outcomes.count("created"), 1)
                    self.assertEqual(outcomes.count("rejected"), 1)
                    self.assertEqual(session.get(Wallet, user_id).balance_kobo, 4_000)
                    self.assertEqual(session.scalar(select(func.count()).select_from(Disbursement).where(
                        Disbursement.retry_of_disbursement_id == original_id
                    )), 1)
                    self.assertEqual(session.scalar(select(func.count()).select_from(LedgerTransaction).where(
                        LedgerTransaction.idempotency_key
                        == f"disbursement-retry-reservation:{original_id}"
                    )), 1)
            finally:
                Base.metadata.drop_all(engine)
                engine.dispose()

    async def test_pending_uncertain_transfer_cannot_be_retried(self) -> None:
        with self.Session() as session:
            original = session.get(Disbursement, self.original_id)
            original.status = "pending"
            original.failure_code = None
            attempt = session.scalar(select(DisbursementAttempt).where(
                DisbursementAttempt.disbursement_id == self.original_id
            ))
            attempt.status = "pending"
            attempt.failure_code = "provider_timeout"
            session.commit()

            with self.assertRaises(DisbursementRetryError) as caught:
                retry_failed_disbursement(
                    session, user_id=self.user.id, disbursement_id=self.original_id
                )
            self.assertEqual(caught.exception.code, "disbursement_not_confirmed_failed")
            session.rollback()

        with self.Session() as session:
            self.assertEqual(session.get(Wallet, self.user.id).balance_kobo, 5_000)
            self.assertIsNone(session.scalar(select(Disbursement.id).where(
                Disbursement.retry_of_disbursement_id == self.original_id
            )))


if __name__ == "__main__":
    unittest.main()
