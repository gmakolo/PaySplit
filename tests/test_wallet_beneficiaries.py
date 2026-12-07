"""Local wallet and beneficiary API tests with an in-memory SQLite database."""

import os
import unittest
from uuid import UUID, uuid4

from cryptography.fernet import Fernet
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.main import app
from app.models.beneficiary import Beneficiary
from app.models.user import User
from app.models.wallet import Wallet
from app.services.ledger import post_transaction
from app.routes.dependencies import get_current_user
from app.utils.nuban import is_valid_nuban


class WalletBeneficiaryApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.previous_key = os.environ.get("BENEFICIARY_ENCRYPTION_KEY")
        os.environ["BENEFICIARY_ENCRYPTION_KEY"] = Fernet.generate_key().decode("ascii")
        self.engine = create_engine(
            "sqlite+pysqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.TestSession = sessionmaker(bind=self.engine, expire_on_commit=False)
        self.owner = User(email="owner@example.com", password_hash="unused")
        self.other = User(email="other@example.com", password_hash="unused")
        with self.TestSession() as session:
            session.add_all([self.owner, self.other])
            session.flush()
            session.add_all(
                [
                    Wallet(user_id=self.owner.id, balance_kobo=125050),
                    Wallet(user_id=self.other.id, balance_kobo=500),
                ]
            )
            session.flush()
            post_transaction(
                session, user_id=self.owner.id, idempotency_key="test-owner-opening",
                transaction_type="opening_balance", amount_kobo=125050,
                debit_account="opening_equity", credit_account="user_wallet", description="Test fixture opening balance",
            )
            post_transaction(
                session, user_id=self.other.id, idempotency_key="test-other-opening",
                transaction_type="opening_balance", amount_kobo=500,
                debit_account="opening_equity", credit_account="user_wallet", description="Test fixture opening balance",
            )
            session.commit()
            session.refresh(self.owner)
            session.refresh(self.other)
        self.current_user = self.owner

        def override_get_db():
            session = self.TestSession()
            try:
                yield session
            finally:
                session.close()

        app.dependency_overrides[get_db] = override_get_db
        app.dependency_overrides[get_current_user] = lambda: self.current_user
        self.client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")

    async def asyncTearDown(self) -> None:
        await self.client.aclose()
        app.dependency_overrides.clear()
        Base.metadata.drop_all(self.engine)
        self.engine.dispose()
        if self.previous_key is None:
            os.environ.pop("BENEFICIARY_ENCRYPTION_KEY", None)
        else:
            os.environ["BENEFICIARY_ENCRYPTION_KEY"] = self.previous_key

    async def create_beneficiary(self, name: str = "Example Person", account: str = "0000014579"):
        return await self.client.post(
            "/beneficiaries",
            json={"account_name": name, "bank_code": "011", "account_number": account},
        )

    async def test_wallet_balance_is_integer_kobo_and_owner_scoped(self) -> None:
        response = await self.client.get("/wallet")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["balance_kobo"], 125050)
        self.assertIsInstance(response.json()["balance_kobo"], int)
        self.current_user = self.other
        other_response = await self.client.get("/wallet")
        self.assertEqual(other_response.json()["balance_kobo"], 500)

    async def test_beneficiary_create_list_get_update_delete(self) -> None:
        created = await self.create_beneficiary()
        self.assertEqual(created.status_code, 201, created.text)
        created_data = created.json()
        self.assertEqual(created_data["account_number_masked"], "******4579")
        self.assertNotIn("account_number", created_data)

        listed = await self.client.get("/beneficiaries")
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(len(listed.json()), 1)
        beneficiary_id = created_data["id"]
        fetched = await self.client.get(f"/beneficiaries/{beneficiary_id}")
        self.assertEqual(fetched.status_code, 200)

        updated = await self.client.patch(
            f"/beneficiaries/{beneficiary_id}", json={"account_name": "Updated Person"}
        )
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.json()["account_name"], "Updated Person")

        deleted = await self.client.delete(f"/beneficiaries/{beneficiary_id}")
        self.assertEqual(deleted.status_code, 204)
        self.assertEqual((await self.client.get("/beneficiaries")).json(), [])

    async def test_beneficiary_account_number_is_encrypted_at_rest(self) -> None:
        response = await self.create_beneficiary()
        beneficiary_id = UUID(response.json()["id"])
        with self.TestSession() as session:
            record = session.get(Beneficiary, beneficiary_id)
            self.assertNotEqual(record.account_number_ciphertext, b"0000014579")
            self.assertNotIn(b"0000014579", record.account_number_ciphertext)

    async def test_rejects_bad_bank_code_account_length_and_nuban_check_digit(self) -> None:
        bad_bank = await self.client.post(
            "/beneficiaries",
            json={"account_name": "Example Person", "bank_code": "11", "account_number": "0000014579"},
        )
        bad_length = await self.client.post(
            "/beneficiaries",
            json={"account_name": "Example Person", "bank_code": "011", "account_number": "12345"},
        )
        bad_checksum = await self.create_beneficiary(account="0000014578")
        self.assertEqual(bad_bank.status_code, 422)
        self.assertEqual(bad_length.status_code, 422)
        self.assertEqual(bad_checksum.status_code, 422)
        self.assertTrue(is_valid_nuban("50547", "0000214579"))

    async def test_update_rejects_invalid_nuban_and_empty_patch(self) -> None:
        created = await self.create_beneficiary()
        beneficiary_id = created.json()["id"]
        bad_update = await self.client.patch(
            f"/beneficiaries/{beneficiary_id}", json={"account_number": "0000014578"}
        )
        empty_update = await self.client.patch(f"/beneficiaries/{beneficiary_id}", json={})
        self.assertEqual(bad_update.status_code, 422)
        self.assertEqual(empty_update.status_code, 422)

    async def test_users_cannot_access_each_others_beneficiaries(self) -> None:
        created = await self.create_beneficiary()
        beneficiary_id = created.json()["id"]
        self.current_user = self.other
        self.assertEqual((await self.client.get("/beneficiaries")).json(), [])
        self.assertEqual((await self.client.get(f"/beneficiaries/{beneficiary_id}")).status_code, 404)
        self.assertEqual(
            (await self.client.patch(f"/beneficiaries/{beneficiary_id}", json={"account_name": "Hacker"})).status_code,
            404,
        )
        self.assertEqual((await self.client.delete(f"/beneficiaries/{beneficiary_id}")).status_code, 404)

    async def test_wallet_requires_authentication(self) -> None:
        app.dependency_overrides.pop(get_current_user)
        response = await self.client.get("/wallet")
        self.assertEqual(response.status_code, 401)


if __name__ == "__main__":
    unittest.main()
