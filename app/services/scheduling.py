"""Timezone-aware recurring salary schedules and durable execution claims."""

import calendar
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models.salary_schedule import SalarySchedule, ScheduleExecution, ScheduleExecutionAttempt
from app.services.salary_cycles import create_wallet_allocation_cycle, get_next_salary_funding
from app.models.wallet import Wallet
from app.services.allocation_engine import AllocationError
from app.services.notifications import create_notification


class ScheduleError(ValueError):
    def __init__(self, code: str, message: str, http_status: int = 422):
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status


def _zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ScheduleError("invalid_timezone", "Use a valid IANA timezone name.") from exc


def next_run_at(
    *, frequency: str, local_time: str, timezone_name: str,
    day_of_month: int | None = None, day_of_week: int | None = None,
    anchor_date: date | None = None, after: datetime | None = None,
) -> datetime:
    zone = _zone(timezone_name)
    now = after or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    now_local = now.astimezone(zone)
    hour, minute = map(int, local_time.split(":"))
    if frequency == "monthly":
        if day_of_month is None or not 1 <= day_of_month <= 31:
            raise ScheduleError("invalid_schedule", "Monthly schedule needs day_of_month from 1 to 31.")
        year, month = now_local.year, now_local.month
        for _ in range(24):
            day = min(day_of_month, calendar.monthrange(year, month)[1])
            candidate = datetime(year, month, day, hour, minute, tzinfo=zone)
            if candidate > now_local:
                return candidate.astimezone(timezone.utc)
            month += 1
            if month == 13:
                month, year = 1, year + 1
    elif frequency in {"weekly", "biweekly"}:
        if day_of_week is None or day_of_week not in range(7):
            raise ScheduleError("invalid_schedule", "Weekly schedule needs a weekday from 0 to 6.")
        if frequency == "biweekly" and anchor_date is None:
            raise ScheduleError("invalid_schedule", "Biweekly schedule requires an anchor date.")
        for offset in range(1_100):
            candidate_date = now_local.date() + timedelta(days=offset)
            if candidate_date.weekday() != day_of_week or (frequency == "biweekly" and candidate_date < anchor_date):
                continue
            if frequency == "biweekly" and ((candidate_date - anchor_date).days // 7) % 2:
                continue
            candidate = datetime.combine(candidate_date, time(hour, minute), tzinfo=zone)
            if candidate > now_local:
                return candidate.astimezone(timezone.utc)
    raise ScheduleError("schedule_calculation_failed", "Unable to find the next schedule time.")


def scheduled_period_key(schedule: SalarySchedule, due_at: datetime) -> str:
    local_date = due_at.astimezone(_zone(schedule.timezone)).date()
    if schedule.frequency == "monthly":
        return local_date.strftime("%Y-%m")
    if schedule.frequency == "weekly":
        year, week, _ = local_date.isocalendar()
        return f"W:{year:04d}-{week:02d}"
    if schedule.anchor_date is None:
        raise ScheduleError("invalid_schedule", "Biweekly schedule is missing its anchor date.")
    period_number = max(0, (local_date - schedule.anchor_date).days // 14)
    return f"B:{schedule.anchor_date.isoformat()}:{period_number}"


def upsert_salary_schedule(session: Session, user_id: UUID, payload, *, now: datetime | None = None) -> SalarySchedule:
    # Validate IANA timezone and compute the first future wall-clock occurrence.
    next_at = next_run_at(
        frequency=payload.frequency,
        local_time=payload.local_time,
        timezone_name=payload.timezone_name,
        day_of_month=payload.day_of_month,
        day_of_week=payload.day_of_week,
        anchor_date=payload.anchor_date,
        after=now,
    )
    schedule = session.scalar(select(SalarySchedule).where(SalarySchedule.user_id == user_id).with_for_update())
    values = {
        "frequency": payload.frequency,
        "day_of_month": payload.day_of_month,
        "day_of_week": payload.day_of_week,
        "anchor_date": payload.anchor_date,
        "local_time": payload.local_time,
        "timezone": payload.timezone_name,
        "is_enabled": payload.is_enabled,
        "next_run_at": next_at,
    }
    if schedule is None:
        schedule = SalarySchedule(user_id=user_id, **values)
        session.add(schedule)
    else:
        for field, value in values.items():
            setattr(schedule, field, value)
    session.flush()
    return schedule


def get_user_schedule(session: Session, user_id: UUID) -> SalarySchedule | None:
    return session.scalar(select(SalarySchedule).where(SalarySchedule.user_id == user_id))


def _new_attempt(session: Session, execution: ScheduleExecution, source: str) -> ScheduleExecutionAttempt:
    execution.attempt_count += 1
    attempt = ScheduleExecutionAttempt(
        execution_id=execution.id,
        attempt_number=execution.attempt_count,
        trigger_source=source,
        status="running",
    )
    session.add(attempt)
    session.flush()
    return attempt


def _finish(attempt: ScheduleExecutionAttempt, execution: ScheduleExecution, *, status: str, error: str | None = None) -> None:
    now = datetime.now(timezone.utc)
    attempt.status = status
    attempt.failure_code = error
    attempt.finished_at = now
    execution.status = status if status != "duplicate" else execution.status
    if status in {"failed", "blocked", "succeeded", "partially_failed"}:
        execution.last_error_code = error
    if status in {"failed", "blocked", "succeeded", "partially_failed"}:
        execution.updated_at = now
        if status != "blocked":
            execution.completed_at = now


def execute_due_schedule(
    session: Session,
    *,
    schedule_id: UUID,
    trigger_source: str,
    now: datetime | None = None,
    retry_execution_id: UUID | None = None,
) -> tuple[ScheduleExecution, ScheduleExecutionAttempt, bool]:
    """Create one durable execution claim; caller commits before provider I/O.

    Returns (execution, attempt, newly_allocated). Provider transfers are handled
    only by the Paystack worker after this transaction commits.
    """
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    schedule = session.scalar(
        select(SalarySchedule).where(SalarySchedule.id == schedule_id).with_for_update()
    )
    if schedule is None:
        raise ScheduleError("schedule_not_found", "Salary schedule not found.", 404)
    if not schedule.is_enabled and retry_execution_id is None:
        raise ScheduleError("schedule_disabled", "Salary schedule is disabled.", 409)

    funding_payment = None
    if retry_execution_id:
        execution = session.scalar(
            select(ScheduleExecution)
            .where(ScheduleExecution.id == retry_execution_id, ScheduleExecution.schedule_id == schedule.id)
            .with_for_update()
        )
        if execution is None:
            raise ScheduleError("execution_not_found", "Schedule execution not found.", 404)
        scheduled_for = schedule.next_run_at
    else:
        if now < schedule.next_run_at:
            raise ScheduleError("cycle_not_due", "The next scheduled salary cycle is not due yet.", 409)
        scheduled_for = schedule.next_run_at
        funding_payment = get_next_salary_funding(session, user_id=schedule.user_id)
        if funding_payment is None:
            raise ScheduleError(
                "salary_funding_not_found",
                "No unallocated, verified salary deposit is available for this cycle.",
                409,
            )
        period_key = f"{scheduled_period_key(schedule, scheduled_for)}:{funding_payment.id.hex}"
        execution = session.scalar(
            select(ScheduleExecution)
            .where(ScheduleExecution.schedule_id == schedule.id, ScheduleExecution.period_key == period_key)
            .with_for_update()
        )
        if execution is None:
            execution = ScheduleExecution(
                schedule_id=schedule.id,
                user_id=schedule.user_id,
                period_key=period_key,
                idempotency_key=f"schedule:{schedule.id}:{funding_payment.id.hex}",
                status="processing",
            )
            session.add(execution)
            session.flush()

    attempt = _new_attempt(session, execution, trigger_source)
    if execution.status in {"succeeded", "partially_failed"}:
        _finish(attempt, execution, status="duplicate", error="already_executed")
        return execution, attempt, False

    if execution.allocation_cycle_id is None:
        if funding_payment is None:
            funding_payment = get_next_salary_funding(session, user_id=schedule.user_id)
        if funding_payment is None:
            raise ScheduleError(
                "salary_funding_not_found",
                "No unallocated, verified salary deposit is available for this cycle.",
                409,
            )
        wallet = session.scalar(select(Wallet).where(Wallet.user_id == schedule.user_id).with_for_update())
        if wallet is None or wallet.balance_kobo < funding_payment.amount_kobo:
            _finish(attempt, execution, status="failed", error="insufficient_wallet_funds")
            _advance_schedule(schedule, now)
            return execution, attempt, False
        cycle_reference = f"{schedule.id}:{funding_payment.id.hex}"
        try:
            cycle, _result = create_wallet_allocation_cycle(
                session,
                user_id=schedule.user_id,
                cycle_reference=cycle_reference,
                funding_payment_id=funding_payment.id,
                idempotency_key=execution.idempotency_key,
            )
        except AllocationError as exc:
            _finish(attempt, execution, status="failed", error=exc.code)
            _advance_schedule(schedule, now)
            return execution, attempt, False
        execution.allocation_cycle_id = cycle.id
        execution.status = "processing"
        execution.last_error_code = None
        if get_next_salary_funding(session, user_id=schedule.user_id) is None:
            _advance_schedule(schedule, now)
        if not cycle.allocated_kobo:
            _finish(attempt, execution, status="succeeded")
            create_notification(
                session,
                user_id=schedule.user_id,
                idempotency_key=f"allocation-execution-completed:{execution.id}",
                notification_type="allocation_execution_completed",
                title="Allocation execution completed",
                message="Your salary cycle was processed and all remaining funds stayed in your wallet.",
                resource_type="schedule_execution",
                resource_id=execution.id,
                details={"status": "succeeded", "currency": "NGN"},
            )
            return execution, attempt, True
        _finish(attempt, execution, status="succeeded")
        execution.status = "processing"  # Allocation committed; payouts may still be pending.
        execution.completed_at = None
        return execution, attempt, True

    # Retry an existing execution without creating another cycle or allocation journal.
    execution.status = "processing"
    execution.last_error_code = None
    _finish(attempt, execution, status="succeeded")
    execution.status = "processing"
    execution.completed_at = None
    return execution, attempt, False


def _advance_schedule(schedule: SalarySchedule, after: datetime) -> None:
    schedule.next_run_at = next_run_at(
        frequency=schedule.frequency,
        local_time=schedule.local_time,
        timezone_name=schedule.timezone,
        day_of_month=schedule.day_of_month,
        day_of_week=schedule.day_of_week,
        anchor_date=schedule.anchor_date,
        after=after,
    )


def list_user_executions(session: Session, user_id: UUID, limit: int = 100) -> list[ScheduleExecution]:
    return list(
        session.scalars(
            select(ScheduleExecution)
            .options(selectinload(ScheduleExecution.attempts))
            .where(ScheduleExecution.user_id == user_id)
            .order_by(ScheduleExecution.created_at.desc())
            .limit(limit)
        )
    )
