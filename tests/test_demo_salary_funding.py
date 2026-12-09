"""Demo-mode salary funding: a verified checkout payment can drive a scheduled cycle."""

import os
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import AllocationRule, Payment, User, Wallet
from app.models.allocation_cycle import AllocationCycle
from app.schemas.schedule import SalaryScheduleUpsert
from app.services.payment_processing import apply_verified_transaction
from app.services.scheduling import execute_due_schedule, upsert_salary_schedule

DEMO_ENV = {
    "DEMO_ALLOW_SANDBOX_KYC_PAYOUTS": "true",
    "PAYSTACK_SECRET_KEY": "sk_test_demo-key",
    "PAYSTACK_API_BASE_URL": "https://api.paystack.co",
}
DEFAULT_ENV = {"DEMO_ALLOW_SANDBOX_KYC_PAYOUTS": "false"}


class DemoSalaryFundingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine(
            "sqlite+pysqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine, expire_on_commit=False)
        with self.Session() as session:
            user = User(email="demo-salary@example.com", password_hash="unused")
            session.add(user)
            session.flush()
            session.add(Wallet(user_id=user.id, balance_kobo=0))
            session.add(AllocationRule(
                user_id=user.id, name="Savings", destination_name="Savings", rule_type="percentage",
                fixed_amount_kobo=None, percentage_bps=1000, priority=0, is_enabled=True,
            ))
            session.add(AllocationRule(
                user_id=user.id, name="Mother", destination_name="Mother", rule_type="fixed",
                fixed_amount_kobo=10_000_000, percentage_bps=None, priority=1, is_enabled=True,
            ))
            session.commit()
            self.user_id = user.id

    def tearDown(self) -> None:
        self.engine.dispose()

    def _verify_checkout(self, session, reference: str, amount: int) -> Payment:
        payment = Payment(
            user_id=self.user_id, provider_reference=reference, amount_kobo=amount,
            payment_type="checkout", status="pending",
        )
        session.add(payment)
        session.flush()
        apply_verified_transaction(session, payment, {
            "domain": "test", "reference": reference, "currency": "NGN",
            "amount": amount, "status": "success", "id": 1,
        })
        session.commit()
        return payment

    def test_checkout_is_not_salary_funding_by_default(self) -> None:
        with patch.dict(os.environ, DEFAULT_ENV, clear=True), self.Session() as session:
            payment = self._verify_checkout(session, "checkout-default", 60_000_000)
            self.assertEqual(payment.status, "success")
            self.assertFalse(payment.salary_allocation_available)
            self.assertEqual(session.get(Wallet, self.user_id).balance_kobo, 60_000_000)

    def test_demo_checkout_funds_a_scheduled_split(self) -> None:
        with patch.dict(os.environ, DEMO_ENV, clear=True), self.Session() as session:
            payment = self._verify_checkout(session, "checkout-demo", 60_000_000)
            self.assertTrue(payment.salary_allocation_available)

            schedule = upsert_salary_schedule(session, self.user_id, SalaryScheduleUpsert(
                frequency="monthly", day_of_month=28, local_time="09:00", timezone_name="Africa/Lagos",
            ), now=datetime(2026, 1, 1, tzinfo=timezone.utc))
            schedule.next_run_at = datetime(2026, 1, 28, 8, tzinfo=timezone.utc)
            session.commit()

            execution, _, _ = execute_due_schedule(
                session, schedule_id=schedule.id, trigger_source="scheduler",
                now=datetime(2026, 1, 28, 9, tzinfo=timezone.utc),
            )
            session.commit()

            cycle = session.get(AllocationCycle, execution.allocation_cycle_id)
            self.assertEqual(cycle.funding_payment_id, payment.id)
            self.assertEqual(cycle.salary_kobo, 60_000_000)
            # 10% of 600,000 = 60,000 plus fixed 100,000 = 160,000 naira.
            self.assertEqual(cycle.allocated_kobo, 16_000_000)
            self.assertEqual(cycle.unallocated_kobo, 44_000_000)
            self.assertFalse(session.scalar(
                select(Payment.salary_allocation_available).where(Payment.id == payment.id)
            ))


if __name__ == "__main__":
    unittest.main()
