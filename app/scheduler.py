"""Run with ``python -m app.scheduler`` to poll persisted schedules and payouts."""

import asyncio
import logging
from datetime import datetime, timezone

from sqlalchemy import select

from app.database import SessionLocal, get_engine
from app.models.disbursement import Disbursement
from app.models.salary_schedule import SalarySchedule
from app.models.payment import Payment
from app.services.disbursement_worker import process_disbursement
from app.services.scheduling import execute_due_schedule

logger = logging.getLogger("paysplit.scheduler")


async def run_scheduler_once() -> dict[str, int]:
    session = SessionLocal(bind=get_engine())
    try:
        now = datetime.now(timezone.utc)
        salary_funding_exists = select(Payment.id).where(
            Payment.user_id == SalarySchedule.user_id,
            Payment.status == "success",
            Payment.payment_type == "dedicated_account",
            Payment.salary_allocation_available.is_(True),
        ).exists()
        due_ids = list(session.scalars(select(SalarySchedule.id).where(
            SalarySchedule.is_enabled.is_(True), SalarySchedule.next_run_at <= now,
            salary_funding_exists,
        ).order_by(SalarySchedule.next_run_at).limit(100)))
        session.rollback()
        schedules_claimed = 0
        for schedule_id in due_ids:
            try:
                execute_due_schedule(session, schedule_id=schedule_id, trigger_source="scheduler", now=now)
                session.commit()
                schedules_claimed += 1
            except Exception:
                session.rollback()
                logger.exception("Salary schedule claim failed")
        pending_ids = list(session.scalars(select(Disbursement.id).where(
            Disbursement.status == "pending",
            (Disbursement.processing_until.is_(None)) | (Disbursement.processing_until <= now),
        ).order_by(Disbursement.created_at).limit(100)))
        session.rollback()
    finally:
        session.close()
    processed = 0
    for disbursement_id in pending_ids:
        try:
            await process_disbursement(disbursement_id)
            processed += 1
        except Exception:
            logger.exception("Disbursement attempt failed")
    return {"schedules_claimed": schedules_claimed, "disbursements_attempted": processed}


async def main() -> None:
    logging.basicConfig(level=logging.INFO)
    while True:
        try:
            result = await run_scheduler_once()
            logger.info("Scheduler pass complete: %s", result)
        except Exception:
            logger.exception("Scheduler pass failed")
        await asyncio.sleep(20)


if __name__ == "__main__":
    asyncio.run(main())
