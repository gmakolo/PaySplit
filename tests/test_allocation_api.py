"""Local API tests for rule CRUD, safe salary previews, and ownership."""

import unittest
from uuid import uuid4

from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.main import app
from app.models.allocation_cycle import AllocationCycle
from app.models.ledger import LedgerTransaction
from app.models.user import User
from app.models.wallet import Wallet
from app.services.ledger import post_transaction
from app.routes.dependencies import get_current_user


class AllocationApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.engine = create_engine(
            "sqlite+pysqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.TestSession = sessionmaker(bind=self.engine, expire_on_commit=False)
        self.owner = User(email="salary-owner@example.com", password_hash="unused")
        self.other = User(email="salary-other@example.com", password_hash="unused")
        with self.TestSession() as session:
            session.add_all([self.owner, self.other])
            session.flush()
            session.add_all([
                Wallet(user_id=self.owner.id, balance_kobo=500),
                Wallet(user_id=self.other.id, balance_kobo=0),
            ])
            session.flush()
            post_transaction(
                session, user_id=self.owner.id, idempotency_key="test-opening-balance",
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

    async def create_fixed(self, name="Fixed", destination="Family", amount=200):
        return await self.client.post(
            "/allocation-rules",
            json={
                "name": name,
                "destination_name": destination,
                "rule_type": "fixed",
                "fixed_amount_kobo": amount,
                "priority": 1,
            },
        )

    async def test_rule_create_edit_disable_enable_delete_and_owner_scope(self) -> None:
        created = await self.create_fixed()
        self.assertEqual(created.status_code, 201, created.text)
        rule_id = created.json()["id"]
        changed = await self.client.patch(
            f"/allocation-rules/{rule_id}", json={"name": "Updated fixed rule", "is_enabled": False}
        )
        self.assertEqual(changed.status_code, 200)
        self.assertFalse(changed.json()["is_enabled"])
        reenabled = await self.client.patch(f"/allocation-rules/{rule_id}", json={"is_enabled": True})
        self.assertTrue(reenabled.json()["is_enabled"])
        self.current_user = self.other
        self.assertEqual((await self.client.get("/allocation-rules")).json(), [])
        self.assertEqual((await self.client.get(f"/allocation-rules/{rule_id}")).status_code, 404)
        self.assertEqual((await self.client.delete(f"/allocation-rules/{rule_id}")).status_code, 404)
        self.current_user = self.owner
        self.assertEqual((await self.client.delete(f"/allocation-rules/{rule_id}")).status_code, 204)

    async def test_invalid_rules_and_percentage_total_are_rejected(self) -> None:
        zero_fixed = await self.create_fixed(amount=0)
        mixed_fields = await self.client.post(
            "/allocation-rules",
            json={
                "name": "Invalid",
                "destination_name": "Invalid",
                "rule_type": "fixed",
                "fixed_amount_kobo": 100,
                "percentage_bps": 100,
            },
        )
        self.assertEqual(zero_fixed.status_code, 422)
        self.assertEqual(mixed_fields.status_code, 422)

        first = await self.client.post(
            "/allocation-rules",
            json={"name": "First", "destination_name": "One", "rule_type": "percentage", "percentage_bps": 6_000},
        )
        too_much = await self.client.post(
            "/allocation-rules",
            json={"name": "Second", "destination_name": "Two", "rule_type": "percentage", "percentage_bps": 4_001},
        )
        self.assertEqual(first.status_code, 201, first.text)
        self.assertEqual(too_much.status_code, 422)

    async def test_salary_simulation_previews_breakdown_without_crediting_or_persisting(self) -> None:
        fixed = await self.create_fixed(amount=200)
        percentage = await self.client.post(
            "/allocation-rules",
            json={"name": "Ten percent", "destination_name": "Investment", "rule_type": "percentage", "percentage_bps": 1_000, "priority": 0},
        )
        self.assertEqual(fixed.status_code, 201, fixed.text)
        self.assertEqual(percentage.status_code, 201, percentage.text)

        response = await self.client.post(
            "/salary-cycles/simulate",
            json={"salary_kobo": 1_000},
        )
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual(result["salary_kobo"], 1_000)
        self.assertEqual(result["allocated_kobo"], 300)
        self.assertEqual(result["unallocated_kobo"], 700)
        self.assertEqual([item["amount_kobo"] for item in result["breakdown"]], [100, 200])

        wallet = await self.client.get("/wallet")
        self.assertEqual(wallet.json()["balance_kobo"], 500)
        listed = await self.client.get("/salary-cycles")
        self.assertEqual(listed.json(), [])
        with self.TestSession() as session:
            self.assertEqual(session.scalar(select(func.count()).select_from(LedgerTransaction)), 1)
            self.assertEqual(session.scalar(select(func.count()).select_from(AllocationCycle)), 0)

        # The former client-funded endpoint no longer exists.
        rejected = await self.client.post(
            "/salary-cycles",
            json={"cycle_reference": "salary-2026-12", "salary_kobo": 1_000},
        )
        self.assertEqual(rejected.status_code, 405)
        self.assertEqual((await self.client.get("/wallet")).json()["balance_kobo"], 500)
        with self.TestSession() as session:
            self.assertEqual(session.scalar(select(func.count()).select_from(LedgerTransaction)), 1)
            self.assertEqual(session.scalar(select(func.count()).select_from(AllocationCycle)), 0)

    async def test_insufficient_salary_and_excess_allocations_do_not_change_wallet(self) -> None:
        await self.create_fixed(name="Fixed", destination="Family", amount=700)
        insufficient = await self.client.post(
            "/salary-cycles/simulate", json={"salary_kobo": 600}
        )
        self.assertEqual(insufficient.status_code, 422)
        self.assertEqual(insufficient.json()["detail"]["code"], "insufficient_salary")

        await self.client.post(
            "/allocation-rules",
            json={"name": "Half", "destination_name": "Savings", "rule_type": "percentage", "percentage_bps": 5_000},
        )
        exceeding = await self.client.post(
            "/salary-cycles/simulate", json={"salary_kobo": 1_000}
        )
        self.assertEqual(exceeding.status_code, 422)
        self.assertEqual(exceeding.json()["detail"]["code"], "allocation_exceeds_salary")
        wallet = await self.client.get("/wallet")
        self.assertEqual(wallet.json()["balance_kobo"], 500)
        self.assertEqual((await self.client.get("/salary-cycles")).json(), [])

    async def test_client_cannot_create_cycle_and_cycle_listing_is_owner_scoped(self) -> None:
        former_funding = await self.client.post(
            "/salary-cycles", json={"cycle_reference": "salary-ref", "salary_kobo": 100}
        )
        self.assertEqual(former_funding.status_code, 405)
        self.assertEqual((await self.client.get("/wallet")).json()["balance_kobo"], 500)
        self.current_user = self.other
        self.assertEqual((await self.client.get("/salary-cycles")).json(), [])


if __name__ == "__main__":
    unittest.main()
