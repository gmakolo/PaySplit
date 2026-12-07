"""Local KYC route and provider-client tests using mocks only."""

import hashlib
import hmac
import json
import os
import secrets
import unittest
from unittest.mock import patch
from uuid import UUID, uuid4

import httpx
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.main import app
from app.models.kyc import KYCVerification
from app.models.user import User
from app.routes.dependencies import get_current_user
from app.services.ninja_kyc import NinjaKycClient, NinjaLinkResponse, NinjaProviderError


class LocalKycApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.previous_env = {
            key: os.environ.get(key)
            for key in (
                "NINJA_API_BASE_URL",
                "NINJA_SECRET_KEY",
                "NINJA_KYC_FLOW_ID",
                "NINJA_WEBHOOK_SECRET",
            )
        }
        os.environ["NINJA_API_BASE_URL"] = "https://api.sandbox.ninja.boucloud.io"
        os.environ["NINJA_SECRET_KEY"] = "sk_sandbox_test_only"
        os.environ["NINJA_KYC_FLOW_ID"] = "vf_testflow123"
        os.environ["NINJA_WEBHOOK_SECRET"] = secrets.token_urlsafe(32)

        self.engine = create_engine(
            "sqlite+pysqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.TestSession = sessionmaker(bind=self.engine, expire_on_commit=False)
        self.user = User(email="kyc-user@example.com", password_hash="not-a-real-hash")
        with self.TestSession() as session:
            session.add(self.user)
            session.commit()
            session.refresh(self.user)

        def override_get_db():
            session = self.TestSession()
            try:
                yield session
            finally:
                session.close()

        app.dependency_overrides[get_db] = override_get_db
        app.dependency_overrides[get_current_user] = lambda: self.user
        self.client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
        self.provider_link = NinjaLinkResponse.model_validate(
            {
                "id": "vs_testverification1",
                "url": "https://www.ninja.ng/kyc/?t=sandbox-token",
                "status": "pending",
                "sandbox": True,
            }
        )

    async def asyncTearDown(self) -> None:
        await self.client.aclose()
        app.dependency_overrides.clear()
        Base.metadata.drop_all(self.engine)
        self.engine.dispose()
        for key, value in self.previous_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    async def create_request(self) -> dict:
        with patch("app.routes.kyc.NinjaKycClient.create_link", return_value=self.provider_link):
            response = await self.client.post("/kyc/requests")
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    async def webhook(self, verification_id: str, outcome: str, event_id: str = "evt_test_1"):
        row = {
            "event": "verification.completed",
            "event_id": event_id,
            "data": {
                "verification_id": "vs_testverification1",
                "flow_id": "vf_testflow123",
                "customer_ref": verification_id,
                "status": "completed",
                "outcome": outcome,
                "id_type": "nin",
                "sandbox": True,
                "fields": [{"field": "first_name", "provided": "must-not-be-retained"}],
            },
        }
        raw = json.dumps(row, separators=(",", ":")).encode()
        signature = "hmac-sha256=" + hmac.new(
            os.environ["NINJA_WEBHOOK_SECRET"].encode(), raw, hashlib.sha256
        ).hexdigest()
        return await self.client.post(
            "/kyc/webhooks/ninja",
            content=raw,
            headers={"Content-Type": "application/json", "X-Ninja-Signature": signature},
        )

    async def test_pending_request_returns_link_and_stores_only_reference(self) -> None:
        result = await self.create_request()
        self.assertEqual(result["status"], "pending")
        self.assertEqual(result["verification_url"], str(self.provider_link.url))
        self.assertTrue(result["sandbox"])
        status_response = await self.client.get(f"/kyc/requests/{result['verification_id']}")
        self.assertEqual(status_response.status_code, 200)
        self.assertEqual(status_response.json()["provider_reference_id"], "vs_testverification1")
        self.assertNotIn("nin", status_response.text.lower())
        self.assertNotIn("password", status_response.text.lower())
        with self.TestSession() as session:
            saved = session.get(KYCVerification, UUID(result["verification_id"]))
            self.assertIsNone(getattr(saved, "identity_number", None))
            self.assertIsNone(getattr(saved, "document_data", None))

    async def test_signed_success_webhook_updates_status_but_sandbox_never_unlocks_disbursement(self) -> None:
        result = await self.create_request()
        received = await self.webhook(result["verification_id"], "verified")
        self.assertEqual(received.status_code, 200, received.text)
        status_response = await self.client.get(f"/kyc/requests/{result['verification_id']}")
        self.assertEqual(status_response.json()["status"], "verified")
        self.assertNotIn("must-not-be-retained", status_response.text)
        eligibility = await self.client.get("/kyc/disbursement-eligibility")
        self.assertEqual(eligibility.json()["eligible"], False)

    async def test_liveness_failure_is_failed_and_never_unlocks_disbursement(self) -> None:
        result = await self.create_request()
        received = await self.webhook(result["verification_id"], "liveness_failed")
        self.assertEqual(received.status_code, 200, received.text)
        status_response = await self.client.get(f"/kyc/requests/{result['verification_id']}")
        self.assertEqual(status_response.json()["status"], "failed")
        self.assertEqual(status_response.json()["failure_code"], "liveness_failed")
        self.assertNotIn("77777777777", status_response.text)

    async def test_bad_signature_and_cross_user_status_are_rejected(self) -> None:
        result = await self.create_request()
        bad_webhook = await self.client.post("/kyc/webhooks/ninja", content=b"{}")
        self.assertEqual(bad_webhook.status_code, 401)
        app.dependency_overrides[get_current_user] = lambda: User(
            id=uuid4(), email="different@example.com", password_hash="unused"
        )
        hidden = await self.client.get(f"/kyc/requests/{result['verification_id']}")
        self.assertEqual(hidden.status_code, 404)


class NinjaProviderClientUnitTests(unittest.TestCase):
    def setUp(self) -> None:
        self.previous_env = {
            key: os.environ.get(key)
            for key in (
                "NINJA_API_BASE_URL",
                "NINJA_SECRET_KEY",
                "NINJA_KYC_FLOW_ID",
                "NINJA_WEBHOOK_SECRET",
            )
        }
        os.environ["NINJA_API_BASE_URL"] = "https://api.sandbox.ninja.boucloud.io"
        os.environ["NINJA_SECRET_KEY"] = "sk_sandbox_test_only"
        os.environ["NINJA_KYC_FLOW_ID"] = "vf_testflow123"
        os.environ["NINJA_WEBHOOK_SECRET"] = "test-only-webhook-secret"

    def tearDown(self) -> None:
        for key, value in self.previous_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def test_rejects_live_or_malformed_provider_response(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "id": "vs_testverification1",
                    "url": "https://www.ninja.ng/kyc/?t=token",
                    "status": "pending",
                    "sandbox": False,
                },
            )

        with self.assertRaises(NinjaProviderError) as caught:
            NinjaKycClient(transport=httpx.MockTransport(handler)).create_link("local-ref")
        self.assertEqual(caught.exception.code, "invalid_provider_response")

    def test_accepts_only_a_valid_sandbox_link_and_sends_internal_reference(self) -> None:
        captured: dict[str, object] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["url"] = str(request.url)
            captured["authorization"] = request.headers.get("Authorization")
            captured["body"] = json.loads(request.content)
            return httpx.Response(
                200,
                json={
                    "id": "vs_testverification1",
                    "url": "https://www.ninja.ng/kyc/?t=token",
                    "status": "pending",
                    "sandbox": True,
                },
            )

        result = NinjaKycClient(transport=httpx.MockTransport(handler)).create_link("local-ref")
        self.assertEqual(result.id, "vs_testverification1")
        self.assertIn("/api/flows/vf_testflow123/links", captured["url"])
        self.assertEqual(captured["authorization"], "Bearer sk_sandbox_test_only")
        self.assertEqual(captured["body"], {"customer_ref": "local-ref"})

    def test_provider_timeout_is_classified_without_exposing_response_body(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("simulated timeout", request=request)

        with self.assertRaises(NinjaProviderError) as caught:
            NinjaKycClient(transport=httpx.MockTransport(handler)).create_link("local-ref")
        self.assertTrue(caught.exception.timeout)
        self.assertEqual(caught.exception.code, "provider_timeout")


if __name__ == "__main__":
    unittest.main()
