"""Read-only ledger API ownership and history tests."""

import unittest

from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.main import app
from app.models.user import User
from app.models.wallet import Wallet
from app.routes.dependencies import get_current_user
from app.services.ledger import post_transaction


class LedgerApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.engine = create_engine(
            "sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
        )
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine, expire_on_commit=False)
        self.user = User(email="history-owner@example.com", password_hash="unused")
        self.other = User(email="history-other@example.com", password_hash="unused")
        with self.Session() as session:
            session.add_all([self.user, self.other])
            session.flush()
            session.add_all([Wallet(user_id=self.user.id, balance_kobo=250), Wallet(user_id=self.other.id, balance_kobo=0)])
            session.flush()
            post_transaction(
                session, user_id=self.user.id, idempotency_key="history-opening-001", transaction_type="opening_balance",
                amount_kobo=250, debit_account="opening_equity", credit_account="user_wallet", description="Opening balance",
            )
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

    async def test_transaction_history_reconciliation_and_disbursements_are_owner_scoped(self) -> None:
        history = await self.client.get("/ledger/transactions")
        reconciliation = await self.client.get("/ledger/reconciliation")
        disbursements = await self.client.get("/disbursements")
        self.assertEqual(history.status_code, 200)
        self.assertEqual(len(history.json()), 1)
        self.assertEqual(len(history.json()[0]["entries"]), 2)
        self.assertTrue(reconciliation.json()["reconciled"])
        self.assertEqual(reconciliation.json()["ledger_balance_kobo"], 250)
        self.assertEqual(disbursements.json(), [])

        self.current_user = self.other
        self.assertEqual((await self.client.get("/ledger/transactions")).json(), [])
        self.assertEqual((await self.client.get("/disbursements")).json(), [])
        self.assertTrue((await self.client.get("/ledger/reconciliation")).json()["reconciled"])


if __name__ == "__main__":
    unittest.main()
