"""User-owned salary schedule configuration and execution history."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.allocation_cycle import AllocationBreakdown
from app.models.disbursement import Disbursement
from app.models.salary_schedule import SalarySchedule, ScheduleExecution
from app.models.user import User
from app.routes.dependencies import get_current_user
from app.schemas.schedule import SalaryScheduleUpsert, SalaryScheduleResponse, ScheduleExecutionResponse
from app.services.scheduling import (
    ScheduleError, execute_due_schedule, get_user_schedule, list_user_executions, upsert_salary_schedule,
)
from app.services.kyc import is_eligible_for_disbursement

router = APIRouter(tags=["salary scheduling"])


@router.put("/salary-schedule", response_model=SalaryScheduleResponse)
def configure_schedule(
    payload: SalaryScheduleUpsert,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db)],
):
    try:
        schedule = upsert_salary_schedule(session, user.id, payload)
        session.commit()
        session.refresh(schedule)
        return schedule
    except ScheduleError as exc:
        session.rollback()
        raise HTTPException(status_code=422, detail={"code": exc.code, "message": exc.message}) from exc
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(status_code=409, detail="A salary schedule already exists for this user.") from exc


@router.get("/salary-schedule", response_model=SalaryScheduleResponse)
def read_schedule(user: Annotated[User, Depends(get_current_user)], session: Annotated[Session, Depends(get_db)]):
    schedule = get_user_schedule(session, user.id)
    if schedule is None:
        raise HTTPException(status_code=404, detail="Salary schedule not configured.")
    return schedule


@router.post("/salary-schedule/execute", response_model=ScheduleExecutionResponse, status_code=status.HTTP_202_ACCEPTED)
def run_due_schedule(user: Annotated[User, Depends(get_current_user)], session: Annotated[Session, Depends(get_db)]):
    schedule = get_user_schedule(session, user.id)
    if schedule is None:
        raise HTTPException(status_code=404, detail="Salary schedule not configured.")
    try:
        execution, _attempt, _created = execute_due_schedule(
            session, schedule_id=schedule.id, trigger_source="manual"
        )
        session.commit()
        session.refresh(execution)
        return execution
    except ScheduleError as exc:
        session.rollback()
        raise HTTPException(status_code=exc.http_status, detail={"code": exc.code, "message": exc.message}) from exc
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(status_code=409, detail={"code": "cycle_already_claimed", "message": "This schedule period is already claimed."}) from exc


@router.post("/salary-executions/{execution_id}/retry", response_model=ScheduleExecutionResponse, status_code=status.HTTP_202_ACCEPTED)
def retry_execution(
    execution_id: UUID,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db)],
):
    execution = session.scalar(select(ScheduleExecution).where(
        ScheduleExecution.id == execution_id, ScheduleExecution.user_id == user.id
    ))
    if execution is None:
        raise HTTPException(status_code=404, detail="Salary execution not found.")
    if execution.status not in {"processing", "failed", "blocked"}:
        raise HTTPException(status_code=409, detail="This salary execution is already complete.")
    if execution.last_error_code == "live_kyc_required" and not is_eligible_for_disbursement(session, user):
        raise HTTPException(status_code=403, detail="A successful live identity verification is required before payout retry.")
    try:
        if execution.allocation_cycle_id is not None:
            pending = session.scalars(select(Disbursement).join(
                AllocationBreakdown, Disbursement.allocation_breakdown_id == AllocationBreakdown.id,
            ).where(
                AllocationBreakdown.salary_cycle_id == execution.allocation_cycle_id,
                Disbursement.status == "pending",
            ).with_for_update())
            for item in pending:
                item.processing_until = None
        result, _attempt, _created = execute_due_schedule(
            session, schedule_id=execution.schedule_id, trigger_source="retry",
            retry_execution_id=execution.id,
        )
        session.commit()
        session.refresh(result)
        return result
    except ScheduleError as exc:
        session.rollback()
        raise HTTPException(status_code=exc.http_status, detail={"code": exc.code, "message": exc.message}) from exc


@router.get("/salary-executions", response_model=list[ScheduleExecutionResponse])
def read_executions(user: Annotated[User, Depends(get_current_user)], session: Annotated[Session, Depends(get_db)]):
    return list_user_executions(session, user.id)
