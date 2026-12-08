"""Local payout-worker tests; no network requests are made."""

from datetime import datetime, timezone
import os
import unittest
from unittest.mock import AsyncMock, patch

from cryptography.fernet import Fernet
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import AllocationRule, Beneficiary, Disbursement, DisbursementAttempt, KYCVerification, Payment, User, Wallet
from app.services.disbursement_worker import process_disbursement
from app.services.ledger import post_transaction
from app.services.paystack import PaystackError
from app.services.salary_cycles import create_wallet_allocation_cycle


class DisbursementWorkerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.old = {name: os.environ.get(name) for name in ("PAYSTACK_SECRET_KEY", "BENEFICIARY_ENCRYPTION_KEY", "DEMO_ALLOW_SANDBOX_KYC_PAYOUTS")}
        os.environ["PAYSTACK_SECRET_KEY"] = "sk_test_worker-test-secret"
        os.environ["BENEFICIARY_ENCRYPTION_KEY"] = Fernet.generate_key().decode()
        self.engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine, expire_on_commit=False)
        self.user = User(email="payout-worker@example.com", password_hash="unused")
        cipher = Fernet(os.environ["BENEFICIARY_ENCRYPTION_KEY"].encode())
        with self.Session() as session:
            session.add(self.user)
            session.flush()
            session.add(Wallet(user_id=self.user.id, balance_kobo=5000))
            salary_payment = Payment(
                user_id=self.user.id, provider_reference="worker-salary-fixture",
                amount_kobo=5000, payment_type="dedicated_account", status="success",
                salary_allocation_available=True,
            )
            session.add(salary_payment)
            post_transaction(
                session, user_id=self.user.id, idempotency_key="worker-verified-funding-fixture",
                transaction_type="salary_funding", amount_kobo=5000,
                debit_account="paystack_clearing", credit_account="user_wallet",
                description="Test fixture: verified funding already posted",
            )
            beneficiary = Beneficiary(
                user_id=self.user.id, account_name="Test Account", bank_code="057",
                account_number_ciphertext=cipher.encrypt(b"1000000001"),
            )
            session.add(beneficiary)
            session.flush()
            session.add(AllocationRule(
                user_id=self.user.id, beneficiary_id=beneficiary.id, name="Test payout", destination_name="Test account",
                rule_type="fixed", fixed_amount_kobo=1000, percentage_bps=None, priority=0, is_enabled=True,
            ))
            session.commit()
            cycle, _ = create_wallet_allocation_cycle(
                session, user_id=self.user.id, cycle_reference="worker-test-cycle",
                funding_payment_id=salary_payment.id,
            )
            self.disbursement_id = session.scalar(select(Disbursement.id))
            session.commit()
        self.engine_patch = patch("app.services.disbursement_worker.get_engine", return_value=self.engine)
        self.engine_patch.start()

    async def asyncTearDown(self):
        self.engine_patch.stop()
        Base.metadata.drop_all(self.engine)
        self.engine.dispose()
        for name, value in self.old.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value

    async def test_unverified_user_is_blocked_before_any_provider_request(self):
        client = type("Provider", (), {"verify_test_transfer": AsyncMock()})()
        result = await process_disbursement(self.disbursement_id, client=client)
        self.assertEqual(result, "blocked")
        client.verify_test_transfer.assert_not_awaited()
        with self.Session() as session:
            item = session.get(Disbursement, self.disbursement_id)
            attempt = session.scalar(select(DisbursementAttempt).where(DisbursementAttempt.disbursement_id == item.id))
            self.assertEqual(item.status, "pending")
            self.assertEqual(attempt.status, "blocked")

    async def test_provider_verified_test_transfer_is_the_only_path_to_success(self):
        with self.Session() as session:
            session.add(KYCVerification(
                user_id=self.user.id, provider="approved_live_provider", status="verified", sandbox=False,
                id_type="nin",
            ))
            session.commit()
            item = session.get(Disbursement, self.disbursement_id)
            reference = item.provider_reference

        client = type("Provider", (), {})()
        client.verify_test_transfer = AsyncMock(side_effect=[
            PaystackError("not found", not_found=True),
            {"domain": "test", "reference": reference, "amount": 1000, "currency": "NGN", "status": "success"},
        ])
        client.create_test_transfer_recipient = AsyncMock(return_value={"recipient_code": "RCP_test"})
        client.initiate_test_transfer = AsyncMock(return_value={"status": "success", "transfer_code": "TRF_test"})
        result = await process_disbursement(self.disbursement_id, client=client)
        self.assertEqual(result, "succeeded")
        client.initiate_test_transfer.assert_awaited_once()
        self.assertEqual(client.initiate_test_transfer.await_args.kwargs["reference"], reference)
        with self.Session() as session:
            item = session.get(Disbursement, self.disbursement_id)
            self.assertEqual(item.status, "succeeded")
            self.assertEqual(session.get(Wallet, self.user.id).balance_kobo, 4000)
            attempt = session.scalar(select(DisbursementAttempt).where(DisbursementAttempt.disbursement_id == item.id))
            self.assertEqual(attempt.status, "succeeded")

    async def test_explicit_demo_mode_allows_sandbox_kyc_only_for_test_payout(self):
        os.environ["DEMO_ALLOW_SANDBOX_KYC_PAYOUTS"] = "true"
        with self.Session() as session:
            session.add(KYCVerification(
                user_id=self.user.id, provider="ninja", status="verified", sandbox=True,
                id_type="nin",
            ))
            session.commit()
            reference = session.get(Disbursement, self.disbursement_id).provider_reference

        client = type("Provider", (), {})()
        client.verify_test_transfer = AsyncMock(side_effect=[
            PaystackError("not found", not_found=True),
            {"domain": "test", "reference": reference, "amount": 1000, "currency": "NGN", "status": "success"},
        ])
        client.create_test_transfer_recipient = AsyncMock(return_value={"recipient_code": "RCP_test"})
        client.initiate_test_transfer = AsyncMock(return_value={"status": "success", "transfer_code": "TRF_test"})
        result = await process_disbursement(self.disbursement_id, client=client)
        self.assertEqual(result, "succeeded")
        client.create_test_transfer_recipient.assert_awaited_once()
        self.assertEqual(client.create_test_transfer_recipient.await_args.kwargs["account_number"], "1000000001")

    async def test_mismatched_provider_result_keeps_funds_reserved_for_review(self):
        with self.Session() as session:
            session.add(KYCVerification(
                user_id=self.user.id, provider="approved_live_provider", status="verified", sandbox=False,
                id_type="nin",
            ))
            session.commit()
            reference = session.get(Disbursement, self.disbursement_id).provider_reference

        client = type("Provider", (), {})()
        client.verify_test_transfer = AsyncMock(return_value={
            "domain": "test", "reference": reference, "amount": 999, "currency": "NGN", "status": "success",
        })
        client.initiate_test_transfer = AsyncMock()
        result = await process_disbursement(self.disbursement_id, client=client)
        self.assertEqual(result, "blocked")
        client.initiate_test_transfer.assert_not_awaited()
        with self.Session() as session:
            item = session.get(Disbursement, self.disbursement_id)
            attempt = session.scalar(select(DisbursementAttempt).where(DisbursementAttempt.disbursement_id == item.id))
            self.assertEqual(item.status, "pending")
            self.assertEqual(attempt.failure_code, "provider_mismatch")
            self.assertEqual(session.get(Wallet, self.user.id).balance_kobo, 4000)


if __name__ == "__main__":
    unittest.main()
