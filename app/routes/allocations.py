"""Allocation-rule management and salary-cycle endpoints."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.allocation_cycle import AllocationCycle
from app.models.allocation_rule import AllocationRule
from app.models.user import User
from app.routes.dependencies import get_current_user
from app.schemas.allocation import (
    AllocationBreakdownResponse,
    AllocationRuleCreate,
    AllocationRuleResponse,
    AllocationRuleUpdate,
    AllocationSimulationRequest,
    AllocationSimulationResponse,
    AllocationSimulationLineResponse,
    SalaryCycleResponse,
)
from app.services.allocation_engine import AllocationError
from app.services.allocation_rules import (
    create_rule,
    get_owned_rule,
    list_rules,
    update_rule,
)
from app.services.salary_cycles import get_owned_cycle, list_cycles, simulate_salary_allocation

rules_router = APIRouter(prefix="/allocation-rules", tags=["allocation rules"])
cycles_router = APIRouter(prefix="/salary-cycles", tags=["salary cycles"])


def _raise_allocation_http_error(exc: AllocationError) -> None:
    status_code = 404 if exc.code == "beneficiary_not_found" else 422
    if exc.code == "duplicate_cycle":
        status_code = 409
    if exc.code == "wallet_not_found":
        status_code = 404
    raise HTTPException(status_code=status_code, detail={"code": exc.code, "message": exc.detail}) from exc


def _cycle_response(cycle: AllocationCycle) -> SalaryCycleResponse:
    return SalaryCycleResponse(
        id=cycle.id,
        cycle_reference=cycle.cycle_reference,
        salary_kobo=cycle.salary_kobo,
        allocated_kobo=cycle.allocated_kobo,
        unallocated_kobo=cycle.unallocated_kobo,
        wallet_balance_after_kobo=cycle.wallet_balance_after_kobo,
        created_at=cycle.created_at,
        breakdown=[
            AllocationBreakdownResponse(
                id=item.id,
                allocation_rule_id=item.allocation_rule_id,
                rule_name=item.rule_name_snapshot,
                destination_name=item.destination_snapshot,
                rule_type=item.rule_type,
                amount_kobo=item.amount_kobo,
                position=item.position,
            )
            for item in cycle.breakdown
        ],
    )


@rules_router.post("", response_model=AllocationRuleResponse, status_code=status.HTTP_201_CREATED)
def add_allocation_rule(
    payload: AllocationRuleCreate,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db)],
) -> AllocationRule:
    try:
        rule = create_rule(session, current_user.id, payload)
        session.commit()
        session.refresh(rule)
        return rule
    except AllocationError as exc:
        session.rollback()
        _raise_allocation_http_error(exc)


@rules_router.get("", response_model=list[AllocationRuleResponse])
def read_allocation_rules(
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db)],
) -> list[AllocationRule]:
    return list_rules(session, current_user.id)


@rules_router.get("/{rule_id}", response_model=AllocationRuleResponse)
def read_allocation_rule(
    rule_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db)],
) -> AllocationRule:
    rule = get_owned_rule(session, current_user.id, rule_id)
    if rule is None:
        raise HTTPException(status_code=404, detail="Allocation rule not found.")
    return rule


@rules_router.patch("/{rule_id}", response_model=AllocationRuleResponse)
def edit_allocation_rule(
    rule_id: UUID,
    payload: AllocationRuleUpdate,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db)],
) -> AllocationRule:
    rule = get_owned_rule(session, current_user.id, rule_id)
    if rule is None:
        raise HTTPException(status_code=404, detail="Allocation rule not found.")
    try:
        rule = update_rule(session, rule, payload)
        session.commit()
        session.refresh(rule)
        return rule
    except AllocationError as exc:
        session.rollback()
        _raise_allocation_http_error(exc)


@rules_router.delete("/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_allocation_rule(
    rule_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db)],
) -> Response:
    rule = get_owned_rule(session, current_user.id, rule_id)
    if rule is None:
        raise HTTPException(status_code=404, detail="Allocation rule not found.")
    session.delete(rule)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@cycles_router.post("/simulate", response_model=AllocationSimulationResponse)
def preview_salary_allocation(
    payload: AllocationSimulationRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db)],
) -> AllocationSimulationResponse:
    try:
        result = simulate_salary_allocation(
            session, user_id=current_user.id, salary_kobo=payload.salary_kobo
        )
        return AllocationSimulationResponse(
            salary_kobo=result.salary_kobo,
            allocated_kobo=result.allocated_kobo,
            unallocated_kobo=result.unallocated_kobo,
            breakdown=[
                AllocationSimulationLineResponse(
                    allocation_rule_id=line.rule_id,
                    rule_name=line.rule_name,
                    destination_name=line.destination_name,
                    rule_type=line.rule_type,
                    amount_kobo=line.amount_kobo,
                    priority=line.priority,
                )
                for line in result.breakdown
            ],
        )
    except AllocationError as exc:
        _raise_allocation_http_error(exc)


@cycles_router.get("", response_model=list[SalaryCycleResponse])
def read_salary_cycles(
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db)],
) -> list[SalaryCycleResponse]:
    return [_cycle_response(cycle) for cycle in list_cycles(session, current_user.id)]


@cycles_router.get("/{cycle_id}", response_model=SalaryCycleResponse)
def read_salary_cycle(
    cycle_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db)],
) -> SalaryCycleResponse:
    cycle = get_owned_cycle(session, current_user.id, cycle_id)
    if cycle is None:
        raise HTTPException(status_code=404, detail="Salary cycle not found.")
    return _cycle_response(cycle)
