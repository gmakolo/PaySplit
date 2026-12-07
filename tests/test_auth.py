"""Integration tests for registration, login, and account access control."""

import os
import secrets
import unittest
from datetime import datetime, timedelta, timezone

import jwt
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.main import app
from app.models.user import User
from app.models.wallet import Wallet


class AuthenticationApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.previous_secret = os.environ.get("JWT_SECRET_KEY")
        self.previous_expiration = os.environ.get("JWT_ACCESS_TOKEN_EXPIRE_MINUTES")
        os.environ["JWT_SECRET_KEY"] = secrets.token_urlsafe(48)
        os.environ["JWT_ACCESS_TOKEN_EXPIRE_MINUTES"] = "30"

        self.engine = create_engine(
            "sqlite+pysqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.TestSession = sessionmaker(bind=self.engine, expire_on_commit=False)

        def override_get_db():
            session = self.TestSession()
            try:
                yield session
            finally:
                session.close()

        app.dependency_overrides[get_db] = override_get_db
        self.client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")

    async def asyncTearDown(self) -> None:
        await self.client.aclose()
        app.dependency_overrides.clear()
        Base.metadata.drop_all(self.engine)
        self.engine.dispose()
        if self.previous_secret is None:
            os.environ.pop("JWT_SECRET_KEY", None)
        else:
            os.environ["JWT_SECRET_KEY"] = self.previous_secret
        if self.previous_expiration is None:
            os.environ.pop("JWT_ACCESS_TOKEN_EXPIRE_MINUTES", None)
        else:
            os.environ["JWT_ACCESS_TOKEN_EXPIRE_MINUTES"] = self.previous_expiration

    async def register(self, email: str = "alice@example.com", password: str = "Secure-passphrase-42"):
        return await self.client.post(
            "/auth/register", json={"email": email, "password": password}
        )

    async def login(self, email: str = "alice@example.com", password: str = "Secure-passphrase-42"):
        return await self.client.post("/auth/login", json={"email": email, "password": password})

    async def test_registration_hashes_password_and_omits_hash_from_response(self) -> None:
        response = await self.register()
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["email"], "alice@example.com")
        self.assertNotIn("password_hash", response.json())
        self.assertNotIn("password", response.json())

        with self.TestSession() as session:
            user = session.scalar(select(User).where(User.email == "alice@example.com"))
            self.assertIsNotNone(user)
            self.assertNotEqual(user.password_hash, "Secure-passphrase-42")
            self.assertTrue(user.password_hash.startswith("$argon2id$"))
            wallet = session.get(Wallet, user.id)
            self.assertIsNotNone(wallet)
            self.assertEqual(wallet.balance_kobo, 0)

    async def test_registration_rejects_invalid_email_and_short_password(self) -> None:
        bad_email = await self.register("not-an-email", "Secure-passphrase-42")
        short_password = await self.register("bob@example.com", "short")
        self.assertEqual(bad_email.status_code, 422)
        self.assertEqual(short_password.status_code, 422)

    async def test_duplicate_registration_returns_conflict(self) -> None:
        self.assertEqual((await self.register()).status_code, 201)
        self.assertEqual((await self.register()).status_code, 409)

    async def test_login_returns_signed_expiring_access_token(self) -> None:
        await self.register()
        response = await self.login()
        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertEqual(result["token_type"], "bearer")
        self.assertEqual(result["expires_in"], 1800)
        payload = jwt.decode(
            result["access_token"],
            os.environ["JWT_SECRET_KEY"],
            algorithms=["HS256"],
            issuer="paysplit-api",
        )
        self.assertEqual(payload["type"], "access")

    async def test_invalid_credentials_return_401(self) -> None:
        await self.register()
        wrong_password = await self.login(password="Wrong-password-value-8")
        unknown_email = await self.login(email="nobody@example.com")
        self.assertEqual(wrong_password.status_code, 401)
        self.assertEqual(unknown_email.status_code, 401)
        self.assertEqual(wrong_password.json(), unknown_email.json())

    async def test_protected_route_requires_valid_token_and_returns_current_user(self) -> None:
        await self.register()
        missing = await self.client.get("/auth/me")
        token_response = await self.login()
        token = token_response.json()["access_token"]
        authorized = await self.client.get(
            "/auth/me", headers={"Authorization": f"Bearer {token}"}
        )
        self.assertEqual(missing.status_code, 401)
        self.assertEqual(authorized.status_code, 200)
        self.assertEqual(authorized.json()["email"], "alice@example.com")
        self.assertNotIn("password_hash", authorized.json())

    async def test_expired_token_is_rejected(self) -> None:
        await self.register()
        expired = jwt.encode(
            {
                "sub": "00000000-0000-0000-0000-000000000001",
                "iat": datetime.now(timezone.utc) - timedelta(minutes=3),
                "exp": datetime.now(timezone.utc) - timedelta(minutes=2),
                "iss": "paysplit-api",
                "type": "access",
            },
            os.environ["JWT_SECRET_KEY"],
            algorithm="HS256",
        )
        response = await self.client.get(
            "/auth/me", headers={"Authorization": f"Bearer {expired}"}
        )
        self.assertEqual(response.status_code, 401)

    async def test_users_cannot_read_another_account(self) -> None:
        first = await self.register()
        second = await self.register("bob@example.com", "Different-passphrase-92")
        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 201)
        token = (await self.login()).json()["access_token"]
        own = await self.client.get(
            f"/users/{first.json()['id']}", headers={"Authorization": f"Bearer {token}"}
        )
        other = await self.client.get(
            f"/users/{second.json()['id']}", headers={"Authorization": f"Bearer {token}"}
        )
        self.assertEqual(own.status_code, 200)
        self.assertEqual(other.status_code, 404)


if __name__ == "__main__":
    unittest.main()
