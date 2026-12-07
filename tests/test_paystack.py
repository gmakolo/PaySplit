"""Local tests for Paystack client validation, payment verification, and webhooks."""

import asyncio
import hashlib
import hmac
import json
import os
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from cryptography.fernet import Fernet
from httpx import ASGITransport, AsyncClient, MockTransport, Request, Response
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.main import app
from app.models.payment import Payment
from app.models.ledger import LedgerTransaction
from app.models.kyc import KYCVerification
from app.models.user import User
from app.models.wallet import Wallet
from app.routes.dependencies import get_current_user
from app.services.paystack import PaystackClient, PaystackError


class PaystackLocalApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.old_env = {key: os.environ.get(key) for key in (
            "PAYSTACK_SECRET_KEY", "PAYSTACK_WEBHOOK_SECRET", "BENEFICIARY_ENCRYPTION_KEY"
        )}
        os.environ["PAYSTACK_SECRET_KEY"] = "sk_test_local-test-secret"
        os.environ["PAYSTACK_WEBHOOK_SECRET"] = "whsec_local-test-signing-secret"
        os.environ["BENEFICIARY_ENCRYPTION_KEY"] = Fernet.generate_key().decode()
        self.engine = create_engine(
            "sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
        )
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine, expire_on_commit=False)
        self.user = User(email="paystack-user@example.com", password_hash="unused")
        self.other = User(email="paystack-other@example.com", password_hash="unused")
        with self.Session() as session:
            session.add_all([self.user, self.other])
            session.flush()
            session.add_all([Wallet(user_id=self.user.id, balance_kobo=0), Wallet(user_id=self.other.id, balance_kobo=0)])
            session.commit()
            session.refresh(self.user)
            session.refresh(self.other)
        self.current_user = self.user

        def override_db():
            session = self.Session()
            try:
                yield session
            finally:
                session.close()

        app.dependency_overrides[get_db] = override_db
        app.dependency_overrides[get_current_user] = lambda: self.current_user
        self.client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")

    async def asyncTearDown(self) -> None:
        await self.client.aclose()
        app.dependency_overrides.clear()
        Base.metadata.drop_all(self.engine)
        self.engine.dispose()
        for key, value in self.old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def provider_stub(self, *, init=None, verify=None, customer=None, dva=None):
        if isinstance(init, dict):
            init_mock = AsyncMock(side_effect=lambda **kwargs: {**init, "reference": kwargs["reference"]})
        else:
            init_mock = AsyncMock(return_value=init) if not isinstance(init, Exception) else AsyncMock(side_effect=init)
        return SimpleNamespace(
            initialize=init_mock,
            verify=AsyncMock(return_value=verify) if not isinstance(verify, Exception) else AsyncMock(side_effect=verify),
            fetch_customer=AsyncMock(side_effect=PaystackError("missing", not_found=True)),
            create_customer=AsyncMock(return_value=customer),
            create_dedicated_account=AsyncMock(return_value=dva),
        )

    async def test_checkout_initialization_is_idempotent_and_uses_kobo(self) -> None:
        provider = self.provider_stub(init={
            "reference": "ps_test_reference", "authorization_url": "https://checkout.paystack.com/test", "access_code": "access"
        })
        with patch("app.routes.payments._new_client", return_value=provider), patch(
            "app.routes.payments.uuid4", return_value=SimpleNamespace(hex="test_reference")
        ):
            body = {"amount_kobo": 12550, "idempotency_key": "salary-funding-001"}
            first = await self.client.post("/payments/initialize", json=body)
            second = await self.client.post("/payments/initialize", json=body)
        self.assertEqual(first.status_code, 201, first.text)
        self.assertEqual(first.json()["status"], "pending")
        self.assertEqual(first.json()["authorization_url"], "https://checkout.paystack.com/test")
        self.assertEqual(second.json()["id"], first.json()["id"])
        provider.initialize.assert_awaited_once()
        with self.Session() as session:
            payment = session.scalar(select(Payment))
            self.assertEqual(payment.amount_kobo, 12550)
            self.assertEqual(payment.status, "pending")

    async def test_concurrent_checkout_initialization_uses_one_provider_request(self) -> None:
        provider = self.provider_stub(init={
            "reference": "ref-concurrent", "authorization_url": "https://checkout.paystack.com/concurrent", "access_code": "access"
        })
        entered = asyncio.Event()
        release = asyncio.Event()

        async def slow_initialize(**kwargs):
            entered.set()
            await release.wait()
            return {
                "reference": kwargs["reference"],
                "authorization_url": "https://checkout.paystack.com/concurrent",
                "access_code": "access",
            }

        provider.initialize = AsyncMock(side_effect=slow_initialize)
        with patch("app.routes.payments._new_client", return_value=provider), patch(
            "app.routes.payments.uuid4", return_value=SimpleNamespace(hex="concurrent_reference")
        ):
            first_task = asyncio.create_task(self.client.post("/payments/initialize", json={
                "amount_kobo": 1200, "idempotency_key": "payment-concurrency-key-01"
            }))
            await entered.wait()
            second = await self.client.post("/payments/initialize", json={
                "amount_kobo": 1200, "idempotency_key": "payment-concurrency-key-01"
            })
            release.set()
            first = await first_task
        self.assertEqual(first.status_code, 201, first.text)
        self.assertEqual(second.status_code, 409, second.text)
        provider.initialize.assert_awaited_once()

    async def test_verified_success_credits_wallet_once_and_pending_then_failed_do_not_credit(self) -> None:
        provider = self.provider_stub(init={
            "reference": "ref-verified", "authorization_url": "https://checkout.paystack.com/ref", "access_code": "access"
        })
        with patch("app.routes.payments._new_client", return_value=provider):
            created = await self.client.post("/payments/initialize", json={
                "amount_kobo": 5000, "idempotency_key": "verify-reference-001"
            })
        self.assertEqual(created.status_code, 201)
        payment_id = created.json()["id"]
        provider.verify.return_value = {
            "id": 123456, "reference": created.json()["provider_reference"], "amount": 5000, "currency": "NGN", "domain": "test", "status": "pending"
        }
        with patch("app.routes.payments._new_client", return_value=provider):
            pending = await self.client.get(f"/payments/{payment_id}")
        self.assertEqual(pending.json()["status"], "pending")
        with self.Session() as session:
            self.assertEqual(session.get(Wallet, self.user.id).balance_kobo, 0)

        provider.verify.return_value = {
            "id": 123456, "reference": created.json()["provider_reference"], "amount": 5000, "currency": "NGN", "domain": "test", "status": "success"
        }
        with patch("app.routes.payments._new_client", return_value=provider):
            success = await self.client.get(f"/payments/{payment_id}")
            again = await self.client.get(f"/payments/{payment_id}")
        self.assertEqual(success.json()["status"], "success")
        self.assertEqual(again.json()["status"], "success")
        with self.Session() as session:
            self.assertEqual(session.get(Wallet, self.user.id).balance_kobo, 5000)

    async def test_failed_provider_verification_never_credits(self) -> None:
        provider = self.provider_stub(init={
            "reference": "ref-failed", "authorization_url": "https://checkout.paystack.com/ref", "access_code": "access"
        })
        with patch("app.routes.payments._new_client", return_value=provider):
            created = await self.client.post("/payments/initialize", json={
                "amount_kobo": 900, "idempotency_key": "failed-reference-01"
            })
        provider.verify.return_value = {
            "id": 55, "reference": created.json()["provider_reference"], "amount": 900, "currency": "NGN", "domain": "test", "status": "failed"
        }
        with patch("app.routes.payments._new_client", return_value=provider):
            failed = await self.client.get(f"/payments/{created.json()['id']}")
        self.assertEqual(failed.json()["status"], "failed")
        with self.Session() as session:
            self.assertEqual(session.get(Wallet, self.user.id).balance_kobo, 0)
            failed_journal = session.scalar(select(LedgerTransaction).where(LedgerTransaction.status == "failed"))
            self.assertIsNotNone(failed_journal)
            self.assertEqual(failed_journal.debit_total_kobo, 0)
            self.assertEqual(failed_journal.credit_total_kobo, 0)

    async def test_signed_webhook_verifies_with_paystack_and_deduplicates_credit(self) -> None:
        provider = self.provider_stub(init={
            "reference": "ref-hook", "authorization_url": "https://checkout.paystack.com/ref", "access_code": "access"
        }, verify={
            "id": 888, "reference": "unused", "amount": 1000, "currency": "NGN", "domain": "test", "status": "success"
        })
        with patch("app.routes.payments._new_client", return_value=provider):
            created = await self.client.post("/payments/initialize", json={
                "amount_kobo": 1000, "idempotency_key": "webhook-reference-1"
            })
        provider.verify.return_value["reference"] = created.json()["provider_reference"]
        body = json.dumps({"event": "charge.success", "data": {"reference": created.json()["provider_reference"]}}, separators=(",", ":")).encode()
        timestamp = str(int(time.time()))
        mac = hmac.new(os.environ["PAYSTACK_WEBHOOK_SECRET"].encode(), timestamp.encode() + b"." + body, hashlib.sha512).hexdigest()
        header = f"t={timestamp},v1=whk_123:{mac}"
        with patch("app.routes.payments._new_client", return_value=provider):
            first = await self.client.post("/webhooks/paystack", content=body, headers={"Paystack-Signature": header})
            duplicate = await self.client.post("/webhooks/paystack", content=body, headers={"Paystack-Signature": header})
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(duplicate.status_code, 200)
        self.assertEqual(provider.verify.await_count, 2)
        with self.Session() as session:
            self.assertEqual(session.get(Wallet, self.user.id).balance_kobo, 1000)
            payment = session.scalar(select(Payment).where(Payment.idempotency_key == "webhook-reference-1"))
            self.assertEqual(payment.provider_transaction_id, "888")

    async def test_invalid_webhook_signature_is_rejected(self) -> None:
        response = await self.client.post(
            "/webhooks/paystack", content=b'{"event":"charge.success"}',
            headers={"Paystack-Signature": f"t={int(time.time())},v1=whk_1:" + "0" * 128},
        )
        self.assertEqual(response.status_code, 401)

    async def test_user_only_sees_own_payment_and_collection_account(self) -> None:
        provider = self.provider_stub(init={
            "reference": "ref-owner", "authorization_url": "https://checkout.paystack.com/ref", "access_code": "access"
        })
        with patch("app.routes.payments._new_client", return_value=provider):
            created = await self.client.post("/payments/initialize", json={
                "amount_kobo": 100, "idempotency_key": "owner-reference-01"
            })
        self.current_user = self.other
        self.assertEqual((await self.client.get(f"/payments/{created.json()['id']}")).status_code, 404)
        self.assertEqual((await self.client.get("/payments/dedicated-account")).status_code, 404)

    async def test_dedicated_account_requires_provider_success_and_encrypts_account_number(self) -> None:
        with self.Session() as session:
            session.add(KYCVerification(user_id=self.user.id, provider="ninja", status="verified", sandbox=False))
            session.commit()
        provider = self.provider_stub(
            customer={"customer_code": "CUS_test123"},
            dva={
                "id": 44, "account_number": "1234567890", "account_name": "TEST USER",
                "currency": "NGN", "active": True, "assigned": True,
                "bank": {"name": "Test Bank", "slug": "test-bank"},
            },
        )
        with patch("app.routes.payments._new_client", return_value=provider):
            created = await self.client.post("/payments/dedicated-account", json={"consent": True})
            fetched = await self.client.get("/payments/dedicated-account")
        self.assertEqual(created.status_code, 200, created.text)
        self.assertEqual(created.json()["mode"], "test")
        self.assertEqual(fetched.json()["account_number"], "1234567890")
        with self.Session() as session:
            from app.models.paystack_account import PaystackAccount
            record = session.get(PaystackAccount, self.user.id)
            self.assertNotIn(b"1234567890", record.account_number_ciphertext)

    async def test_dedicated_account_is_blocked_without_live_identity_verification(self) -> None:
        provider = self.provider_stub()
        with patch("app.routes.payments._new_client", return_value=provider):
            response = await self.client.post("/payments/dedicated-account", json={"consent": True})
        self.assertEqual(response.status_code, 403)
        provider.fetch_customer.assert_not_awaited()


class PaystackClientTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.old_key = os.environ.get("PAYSTACK_SECRET_KEY")

    def tearDown(self) -> None:
        if self.old_key is None:
            os.environ.pop("PAYSTACK_SECRET_KEY", None)
        else:
            os.environ["PAYSTACK_SECRET_KEY"] = self.old_key

    async def test_client_sends_test_mode_checkout_and_validates_response(self) -> None:
        os.environ["PAYSTACK_SECRET_KEY"] = "sk_test_client-unit-test"
        seen = {}

        def handler(request: Request) -> Response:
            seen["url"] = str(request.url)
            seen["auth"] = request.headers["authorization"]
            seen["body"] = json.loads(request.content)
            return Response(200, json={"status": True, "data": {
                "reference": "known-reference", "authorization_url": "https://checkout.paystack.com/known", "access_code": "abc"
            }})

        client = PaystackClient(transport=MockTransport(handler))
        response = await client.initialize(email="test@example.com", amount_kobo=1234, reference="known-reference")
        self.assertEqual(response["reference"], "known-reference")
        self.assertEqual(seen["auth"], "Bearer sk_test_client-unit-test")
        self.assertEqual(seen["body"]["amount"], "1234")
        self.assertEqual(seen["body"]["currency"], "NGN")

    async def test_timeout_is_retryable_and_response_body_is_not_leaked(self) -> None:
        os.environ["PAYSTACK_SECRET_KEY"] = "sk_test_timeout-unit-test"
        def handler(request: Request) -> Response:
            return Response(503, text="private provider content")

        client = PaystackClient(transport=MockTransport(handler))
        with self.assertRaises(PaystackError) as caught:
            await client.verify("reference")
        self.assertTrue(caught.exception.retryable)
        self.assertNotIn("private provider content", str(caught.exception))

    async def test_dedicated_account_request_is_test_bank_only(self) -> None:
        os.environ["PAYSTACK_SECRET_KEY"] = "sk_test_dva-unit-test"
        seen = {}

        def handler(request: Request) -> Response:
            seen["body"] = json.loads(request.content)
            return Response(200, json={"status": True, "data": {
                "id": 12, "account_number": "1234567890", "account_name": "Test Person",
                "currency": "NGN", "active": True, "assigned": True,
                "bank": {"slug": "test-bank", "name": "Test Bank"},
            }})

        response = await PaystackClient(transport=MockTransport(handler)).create_dedicated_account(customer_code="CUS_test")
        self.assertEqual(seen["body"]["preferred_bank"], "test-bank")
        self.assertEqual(response["bank"]["slug"], "test-bank")

    async def test_live_credentials_are_rejected(self) -> None:
        from app.config import get_paystack_settings

        os.environ["PAYSTACK_SECRET_KEY"] = "sk_live_not-allowed"
        with self.assertRaises(RuntimeError):
            get_paystack_settings()


if __name__ == "__main__":
    unittest.main()
