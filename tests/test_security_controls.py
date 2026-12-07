"""Synchronous tests for auth claims, payment verification, and webhook signatures."""

import hashlib
import hmac
import os
import unittest
from datetime import datetime, timezone
from uuid import uuid4
from unittest.mock import patch

import jwt
from fastapi import HTTPException
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import LedgerTransaction, Notification, Payment, User, Wallet
from app.routes.payments import verify_paystack_signature
from app.services.auth import decode_access_token, hash_password, verify_password
from app.services.payment_processing import PaymentProcessingError, apply_verified_transaction


class SecurityControlTests(unittest.TestCase):
    def test_argon2_password_hash_is_not_reversible_or_plaintext(self):
        password = "Strong-security-passphrase-91"
        encoded = hash_password(password)
        self.assertTrue(encoded.startswith("$argon2id$"))
        self.assertNotEqual(encoded, password)
        self.assertTrue(verify_password(password, encoded))
        self.assertFalse(verify_password("wrong-passphrase", encoded))

    def test_jwt_requires_expiration_issuer_and_access_claims(self):
        secret = "test-secret-value-that-is-at-least-32-chars"
        subject = str(uuid4())
        good = jwt.encode({
            "sub": subject, "iat": datetime.now(timezone.utc), "exp": datetime.now(timezone.utc).timestamp() + 300,
            "jti": "test-id", "iss": "paysplit-api", "type": "access",
        }, secret, algorithm="HS256")
        missing_exp = jwt.encode({"sub": subject, "iss": "paysplit-api", "type": "access"}, secret, algorithm="HS256")
        wrong_issuer = jwt.encode({
            "sub": subject, "iat": datetime.now(timezone.utc), "exp": datetime.now(timezone.utc).timestamp() + 300,
            "jti": "test-id", "iss": "another-api", "type": "access",
        }, secret, algorithm="HS256")
        with patch.dict(os.environ, {"JWT_SECRET_KEY": secret}):
            self.assertEqual(decode_access_token(good).hex, uuid4_from_string(subject))
            for token in (missing_exp, wrong_issuer):
                with self.assertRaises(HTTPException) as caught:
                    decode_access_token(token)
                self.assertEqual(caught.exception.status_code, 401)

    def test_webhook_signature_checks_raw_body_and_timestamp(self):
        raw = b'{"event":"charge.success"}'
        secret_key = "sk_test_security-review"
        webhook_secret = "whsec_security-review"
        timestamp = str(int(datetime.now(timezone.utc).timestamp()))
        legacy = hmac.new(secret_key.encode(), raw, hashlib.sha512).hexdigest()
        current = hmac.new(webhook_secret.encode(), timestamp.encode() + b"." + raw, hashlib.sha512).hexdigest()
        with patch.dict(os.environ, {
            "PAYSTACK_SECRET_KEY": secret_key,
            "PAYSTACK_WEBHOOK_SECRET": webhook_secret,
            "PAYSTACK_API_BASE_URL": "https://api.paystack.co",
        }):
            self.assertTrue(verify_paystack_signature(raw, timestamped_signature=None, legacy_signature=legacy))
            self.assertTrue(verify_paystack_signature(raw, timestamped_signature=f"t={timestamp},v1=key:{current}", legacy_signature=None))
            self.assertFalse(verify_paystack_signature(raw + b" ", timestamped_signature=None, legacy_signature=legacy))
            self.assertFalse(verify_paystack_signature(raw, timestamped_signature=f"t=1,v1=key:{current}", legacy_signature=None))

    def test_payment_success_requires_exact_provider_match_and_is_idempotent(self):
        engine = create_engine("sqlite+pysqlite:///:memory:", poolclass=StaticPool)
        Base.metadata.create_all(engine)
        Session = sessionmaker(bind=engine, expire_on_commit=False)
        try:
            user = User(email="payment-security@example.com", password_hash="unused")
            with Session() as session:
                session.add(user)
                session.flush()
                session.add(Wallet(user_id=user.id, balance_kobo=0))
                payment = Payment(
                    user_id=user.id, provider_reference="provider-ref-security", amount_kobo=4000,
                    payment_type="checkout", status="pending",
                )
                session.add(payment)
                session.commit()
                success = {
                    "domain": "test", "reference": payment.provider_reference, "currency": "NGN",
                    "amount": 4000, "status": "success", "id": 123,
                }
                with self.assertRaises(PaymentProcessingError):
                    apply_verified_transaction(session, payment, {**success, "amount": 4001})
                session.rollback()
                payment = session.get(Payment, payment.id)
                apply_verified_transaction(session, payment, success)
                session.commit()
                payment = session.get(Payment, payment.id)
                apply_verified_transaction(session, payment, success)
                session.commit()
                self.assertEqual(session.get(Wallet, user.id).balance_kobo, 4000)
                self.assertEqual(session.scalar(select(func.count()).select_from(LedgerTransaction).where(LedgerTransaction.status == "posted")), 1)
                self.assertEqual(session.scalar(select(func.count()).select_from(Notification).where(Notification.user_id == user.id)), 1)
        finally:
            Base.metadata.drop_all(engine)
            engine.dispose()


def uuid4_from_string(value: str) -> str:
    # Keep the assertion explicit without a second JWT decoder in test code.
    from uuid import UUID
    return UUID(value).hex


if __name__ == "__main__":
    unittest.main()
