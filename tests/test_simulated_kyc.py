"""Demo-only simulated KYC: gated by the demo flag, never unlocks live features."""

import os
import unittest
from unittest.mock import patch

from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.main import app
from app.models.kyc import KYCVerification
from app.models.user import User
from app.routes.dependencies import get_current_user
from app.services.kyc import is_eligible_for_dedicated_account, is_eligible_for_disbursement

DEMO_ENV = {
    "DEMO_ALLOW_SANDBOX_KYC_PAYOUTS": "true",
    "PAYSTACK_SECRET_KEY": "sk_test_demo-key",
    "PAYSTACK_API_BASE_URL": "https://api.paystack.co",
}


class SimulatedKycTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.engine = create_engine(
            "sqlite+pysqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine, expire_on_commit=False)
        self.user = User(email="simulated-kyc@example.com", password_hash="unused")
        with self.Session() as session:
            session.add(self.user)
            session.commit()
            session.refresh(self.user)

        def override_get_db():
            session = self.Session()
            try:
                yield session
            finally:
                session.close()

        app.dependency_overrides[get_db] = override_get_db
        app.dependency_overrides[get_current_user] = lambda: self.user
        self.client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")

    async def asyncTearDown(self) -> None:
        await self.client.aclose()
        app.dependency_overrides.clear()
        self.engine.dispose()

    async def test_endpoint_is_hidden_without_demo_flag(self) -> None:
        with patch.dict(os.environ, {"DEMO_ALLOW_SANDBOX_KYC_PAYOUTS": "false"}, clear=True):
            response = await self.client.post("/kyc/simulate", json={})
        self.assertEqual(response.status_code, 404)
        with self.Session() as session:
            self.assertIsNone(session.scalar(select(KYCVerification.id)))

    async def test_demo_verified_result_unlocks_test_payouts_only(self) -> None:
        with patch.dict(os.environ, DEMO_ENV, clear=True):
            response = await self.client.post("/kyc/simulate", json={"id_type": "bvn"})
            self.assertEqual(response.status_code, 201)
            body = response.json()
            self.assertEqual(body["provider"], "simulated")
            self.assertEqual(body["status"], "verified")
            self.assertTrue(body["sandbox"])
            with self.Session() as session:
                user = session.get(User, self.user.id)
                self.assertTrue(is_eligible_for_disbursement(session, user))
                self.assertFalse(is_eligible_for_dedicated_account(session, user))

        # Turning the demo flag off removes payout eligibility again.
        with patch.dict(os.environ, {"DEMO_ALLOW_SANDBOX_KYC_PAYOUTS": "false"}, clear=True):
            with self.Session() as session:
                self.assertFalse(is_eligible_for_disbursement(session, session.get(User, self.user.id)))

    async def test_failed_outcome_does_not_unlock_payouts(self) -> None:
        with patch.dict(os.environ, DEMO_ENV, clear=True):
            response = await self.client.post("/kyc/simulate", json={"outcome": "liveness_failed"})
            self.assertEqual(response.status_code, 201)
            self.assertEqual(response.json()["status"], "failed")
            with self.Session() as session:
                self.assertFalse(is_eligible_for_disbursement(session, session.get(User, self.user.id)))

    async def test_identity_data_is_rejected(self) -> None:
        with patch.dict(os.environ, DEMO_ENV, clear=True):
            response = await self.client.post("/kyc/simulate", json={"nin": "77777777777"})
        self.assertEqual(response.status_code, 422)


if __name__ == "__main__":
    unittest.main()
