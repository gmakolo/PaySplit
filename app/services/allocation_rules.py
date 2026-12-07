"""Owner-scoped allocation rule CRUD and validation."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.allocation_rule import AllocationRule
from app.models.beneficiary import Beneficiary
from app.schemas.allocation import AllocationRuleCreate, AllocationRuleUpdate
from app.services.allocation_engine import AllocationError, BASIS_POINTS_PER_WHOLE


def list_rules(session: Session, user_id: UUID) -> list[AllocationRule]:
    return list(
        session.scalars(
            select(AllocationRule)
            .where(AllocationRule.user_id == user_id)
            .order_by(AllocationRule.priority, AllocationRule.id)
        )
    )


def get_owned_rule(session: Session, user_id: UUID, rule_id: UUID) -> AllocationRule | None:
    return session.scalar(
        select(AllocationRule).where(
            AllocationRule.id == rule_id,
            AllocationRule.user_id == user_id,
        )
    )


def _validate_owned_beneficiary(
    session: Session, user_id: UUID, beneficiary_id: UUID | None
) -> None:
    if beneficiary_id is None:
        return
    owned = session.scalar(
        select(Beneficiary.id).where(
            Beneficiary.id == beneficiary_id,
            Beneficiary.user_id == user_id,
        )
    )
    if owned is None:
        raise AllocationError("beneficiary_not_found", "Beneficiary not found.")


def _validate_percentage_total(
    session: Session,
    user_id: UUID,
    *,
    rule_id: UUID | None,
    rule_type: str,
    percentage_bps: int | None,
    is_enabled: bool,
) -> None:
    if not is_enabled:
        return
    existing = list(
        session.scalars(
            select(AllocationRule).where(
                AllocationRule.user_id == user_id,
                AllocationRule.is_enabled.is_(True),
                AllocationRule.id != rule_id if rule_id is not None else True,
            )
        )
    )
    total = sum(
        (rule.percentage_bps or 0)
        for rule in existing
        if rule.rule_type == "percentage"
    )
    if rule_type == "percentage":
        total += percentage_bps or 0
    if total > BASIS_POINTS_PER_WHOLE:
        raise AllocationError(
            "percentage_total_exceeded",
            "Enabled percentage rules cannot total more than 100%.",
        )


def create_rule(session: Session, user_id: UUID, payload: AllocationRuleCreate) -> AllocationRule:
    _validate_owned_beneficiary(session, user_id, payload.beneficiary_id)
    _validate_percentage_total(
        session,
        user_id,
        rule_id=None,
        rule_type=payload.rule_type,
        percentage_bps=payload.percentage_bps,
        is_enabled=payload.is_enabled,
    )
    rule = AllocationRule(user_id=user_id, **payload.model_dump())
    session.add(rule)
    session.flush()
    session.refresh(rule)
    return rule


def update_rule(
    session: Session, rule: AllocationRule, payload: AllocationRuleUpdate
) -> AllocationRule:
    changes = payload.model_dump(exclude_unset=True)
    values = {
        "rule_type": rule.rule_type,
        "fixed_amount_kobo": rule.fixed_amount_kobo,
        "percentage_bps": rule.percentage_bps,
        "is_enabled": rule.is_enabled,
    }
    values.update({key: value for key, value in changes.items() if key in values})
    if values["rule_type"] == "fixed":
        valid_amount = type(values["fixed_amount_kobo"]) is int and values["fixed_amount_kobo"] > 0
        valid_other = values["percentage_bps"] is None
    else:
        valid_amount = (
            type(values["percentage_bps"]) is int
            and 1 <= values["percentage_bps"] <= BASIS_POINTS_PER_WHOLE
        )
        valid_other = values["fixed_amount_kobo"] is None
    if not valid_amount or not valid_other:
        raise AllocationError(
            "invalid_rule",
            "Rule type and amount fields must match; clear the unused amount field when changing types.",
        )

    _validate_owned_beneficiary(
        session, rule.user_id, changes.get("beneficiary_id", rule.beneficiary_id)
    )
    _validate_percentage_total(
        session,
        rule.user_id,
        rule_id=rule.id,
        rule_type=values["rule_type"],
        percentage_bps=values["percentage_bps"],
        is_enabled=values["is_enabled"],
    )

    for field, value in changes.items():
        setattr(rule, field, value)
    session.flush()
    session.refresh(rule)
    return rule
