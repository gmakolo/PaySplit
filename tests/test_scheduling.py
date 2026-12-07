"""Local tests for recurring schedule calculations and durable cycle claims."""

from datetime import date, datetime, timezone
import unittest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models import AllocationRule, Disbursement, ScheduleExecution, ScheduleExecutionAttempt, SalarySchedule, User, Wallet
from app.schemas.schedule import SalaryScheduleUpsert
from app.services.scheduling import execute_due_schedule, next_run_at, scheduled_period_key, upsert_salary_schedule


class ScheduleUnitTests(unittest.TestCase):
    def test_monthly_end_of_month_clamps_and_uses_lagos_time(self):
        result = next_run_at(
            frequency="monthly", day_of_month=31, local_time="09:30", timezone_name="Africa/Lagos",
            after=datetime(2026, 2, 20, tzinfo=timezone.utc),
        )
        self.assertEqual(result, datetime(2026, 2, 28, 8, 30, tzinfo=timezone.utc))

    def test_weekly_and_biweekly_next_occurrence(self):
        now = datetime(2026, 1, 5, 8, tzinfo=timezone.utc)  # Monday 09:00 Lagos
        weekly = next_run_at(frequency="weekly", day_of_week=0, local_time="10:00", timezone_name="Africa/Lagos", after=now)
        biweekly = next_run_at(frequency="biweekly", day_of_week=0, anchor_date=date(2026, 1, 5), local_time="10:00", timezone_name="Africa/Lagos", after=now)
        self.assertEqual(weekly, datetime(2026, 1, 5, 9, tzinfo=timezone.utc))
        self.assertEqual(biweekly, weekly)


class SchedulePersistenceTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False})
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine, expire_on_commit=False)
        self.user = User(email="schedule@example.com", password_hash="unused")
        with self.Session() as session:
            session.add(self.user)
            session.flush()
            session.add(Wallet(user_id=self.user.id, balance_kobo=10000))
            session.add(AllocationRule(
                user_id=self.user.id, name="Savings", destination_name="Savings", rule_type="fixed",
                fixed_amount_kobo=2500, percentage_bps=None, priority=0, is_enabled=True,
            ))
            session.commit()
            session.refresh(self.user)

    def tearDown(self):
        Base.metadata.drop_all(self.engine)
        self.engine.dispose()

    def test_configured_schedule_creates_one_persisted_execution_and_keeps_remainder(self):
        now = datetime(2026, 1, 31, 10, tzinfo=timezone.utc)
        with self.Session() as session:
            schedule = upsert_salary_schedule(session, self.user.id, SalaryScheduleUpsert(
                frequency="monthly", day_of_month=31, local_time="09:00", timezone_name="Africa/Lagos",
            ), now=datetime(2026, 1, 1, tzinfo=timezone.utc))
            schedule.next_run_at = datetime(2026, 1, 31, 8, tzinfo=timezone.utc)
            session.commit()

            execution, attempt, allocated = execute_due_schedule(
                session, schedule_id=schedule.id, trigger_source="manual", now=now,
            )
            session.commit()
            self.assertTrue(allocated)
            self.assertEqual(execution.status, "processing")  # payout is still pending
            self.assertEqual(attempt.status, "succeeded")
            self.assertEqual(session.get(Wallet, self.user.id).balance_kobo, 7500)
            self.assertEqual(session.scalar(select(func.count()).select_from(Disbursement)), 1)

            duplicate, duplicate_attempt, created = execute_due_schedule(
                session, schedule_id=schedule.id, trigger_source="manual", now=now,
                retry_execution_id=execution.id,
            )
            session.commit()
            self.assertFalse(created)
            self.assertEqual(duplicate.id, execution.id)
            self.assertEqual(session.scalar(select(func.count()).select_from(ScheduleExecution)), 1)
            self.assertEqual(session.scalar(select(func.count()).select_from(ScheduleExecutionAttempt)), 2)
            self.assertEqual(scheduled_period_key(schedule, datetime(2026, 1, 31, 8, tzinfo=timezone.utc)), "2026-01")

    def test_manual_execution_before_due_is_rejected(self):
        with self.Session() as session:
            schedule = SalarySchedule(
                user_id=self.user.id, frequency="weekly", day_of_week=0, day_of_month=None,
                anchor_date=None, local_time="09:00", timezone="Africa/Lagos", is_enabled=True,
                next_run_at=datetime(2026, 2, 1, tzinfo=timezone.utc),
            )
            session.add(schedule)
            session.commit()
            from app.services.scheduling import ScheduleError
            with self.assertRaises(ScheduleError):
                execute_due_schedule(session, schedule_id=schedule.id, trigger_source="manual", now=datetime(2026, 1, 1, tzinfo=timezone.utc))


if __name__ == "__main__":
    unittest.main()
