"""Safe configuration and KYC-gate tests; no provider requests are made."""

import os
import unittest
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import KYCVerification, User
from app.services.kyc import (
    is_eligible_for_dedicated_account,
    is_eligible_for_disbursement,
)
from app.config import get_ninja_settings, get_paystack_settings


class ProviderConfigurationTests(unittest.TestCase):
    def test_paystack_accepts_only_nonempty_test_keys_and_official_host(self) -> None:
        with patch.dict(os.environ, {
            "PAYSTACK_SECRET_KEY": "sk_test_assessment-key",
            "PAYSTACK_API_BASE_URL": "https://api.paystack.co",
            "PAYSTACK_WEBHOOK_SECRET": "",
        }, clear=True):
            self.assertEqual(get_paystack_settings()[0], "https://api.paystack.co")

        for invalid_key in ("sk_live_assessment-key", "sk_test_"):
            with patch.dict(os.environ, {
                "PAYSTACK_SECRET_KEY": invalid_key,
                "PAYSTACK_API_BASE_URL": "https://api.paystack.co",
            }, clear=True):
                with self.subTest(key_type="invalid"):
                    with self.assertRaisesRegex(RuntimeError, "Test Mode"):
                        get_paystack_settings()

        with patch.dict(os.environ, {
            "PAYSTACK_SECRET_KEY": "sk_test_assessment-key",
            "PAYSTACK_API_BASE_URL": "https://example.invalid",
        }, clear=True):
            with self.assertRaisesRegex(RuntimeError, "official API host"):
                get_paystack_settings()

    def test_ninja_requires_complete_sandbox_configuration(self) -> None:
        valid = {
            "NINJA_API_BASE_URL": "https://api.sandbox.ninja.boucloud.io",
            "NINJA_SECRET_KEY": "sk_sandbox_assessment-key",
            "NINJA_KYC_FLOW_ID": "vf_assessmentflow",
            "NINJA_WEBHOOK_SECRET": "sandbox-webhook-secret",
        }
        with patch.dict(os.environ, valid, clear=True):
            self.assertEqual(get_ninja_settings()[0], "https://api.sandbox.ninja.boucloud.io")
        with patch.dict(os.environ, {**valid, "NINJA_SECRET_KEY": "sk_live_key"}, clear=True):
            with self.assertRaisesRegex(RuntimeError, "sandbox secret"):
                get_ninja_settings()
        with patch.dict(os.environ, {**valid, "NINJA_API_BASE_URL": "https://example.invalid"}, clear=True):
            with self.assertRaisesRegex(RuntimeError, "sandbox host"):
                get_ninja_settings()

    def test_sandbox_kyc_only_unlocks_opted_in_test_payout_not_collection_accounts(self) -> None:
        engine = create_engine(
            "sqlite+pysqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(engine)
        Session = sessionmaker(bind=engine, expire_on_commit=False)
        try:
            user = User(email="kyc-gates@example.com", password_hash="unused")
            with Session() as session:
                session.add(user)
                session.flush()
                session.add(KYCVerification(
                    user_id=user.id,
                    provider="ninja",
                    status="verified",
                    sandbox=True,
                    id_type="nin",
                ))
                session.commit()

                demo_environment = {
                    "PAYSTACK_SECRET_KEY": "sk_test_assessment-key",
                    "PAYSTACK_API_BASE_URL": "https://api.paystack.co",
                    "DEMO_ALLOW_SANDBOX_KYC_PAYOUTS": "true",
                }
                with patch.dict(os.environ, demo_environment, clear=True):
                    self.assertTrue(is_eligible_for_disbursement(session, user))
                    self.assertFalse(is_eligible_for_dedicated_account(session, user))
                with patch.dict(os.environ, {**demo_environment, "DEMO_ALLOW_SANDBOX_KYC_PAYOUTS": "false"}, clear=True):
                    self.assertFalse(is_eligible_for_disbursement(session, user))
                    self.assertFalse(is_eligible_for_dedicated_account(session, user))

                session.add(KYCVerification(
                    user_id=user.id,
                    provider="approved_live_provider",
                    status="verified",
                    sandbox=False,
                    id_type="nin",
                ))
                session.commit()
                with patch.dict(os.environ, {**demo_environment, "DEMO_ALLOW_SANDBOX_KYC_PAYOUTS": "false"}, clear=True):
                    self.assertTrue(is_eligible_for_disbursement(session, user))
                    self.assertTrue(is_eligible_for_dedicated_account(session, user))
        finally:
            Base.metadata.drop_all(engine)
            engine.dispose()


if __name__ == "__main__":
    unittest.main()
