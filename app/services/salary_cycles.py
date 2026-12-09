"""Allocate wallet-funded cycles and preview salary allocations without mutation."""

from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models.allocation_cycle import AllocationBreakdown, AllocationCycle
from app.models.allocation_rule import AllocationRule
from app.models.wallet import Wallet
from app.models.disbursement import Disbursement
from app.models.beneficiary import Beneficiary
from app.models.payment import Payment
from app.services.ledger import post_transaction
from app.services.notifications import create_notification
from app.services.allocation_engine import (
    MAX_MONEY_KOBO,
    AllocationError,
    AllocationResult,
    calculate_allocation,
)


def get_next_salary_funding(session: Session, *, user_id: UUID) -> Payment | None:
    """Lock the oldest verified salary deposit awaiting allocation.

    Dedicated-account deposits are always salary funding; checkout payments are
    flagged as salary funding only in the explicit Test Mode demo configuration.
    """
    return session.scalar(
        select(Payment)
        .where(
            Payment.user_id == user_id,
            Payment.status == "success",
            Payment.salary_allocation_available.is_(True),
        )
        .order_by(Payment.paid_at.asc().nulls_last(), Payment.created_at, Payment.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )


def create_wallet_allocation_cycle(
    session: Session,
    *,
    user_id: UUID,
    cycle_reference: str,
    funding_payment_id: UUID,
    idempotency_key: str | None = None,
) -> tuple[AllocationCycle, AllocationResult]:
    wallet = session.scalar(select(Wallet).where(Wallet.user_id == user_id).with_for_update())
    if wallet is None:
        raise AllocationError("wallet_not_found", "Wallet not found for this user.")
    execution_key = idempotency_key or cycle_reference
    duplicate = session.scalar(
        select(AllocationCycle.id).where(
            AllocationCycle.user_id == user_id,
            (AllocationCycle.cycle_reference == cycle_reference)
            | (AllocationCycle.idempotency_key == execution_key)
            | (AllocationCycle.funding_payment_id == funding_payment_id),
        )
    )
    if duplicate is not None:
        raise AllocationError("duplicate_cycle", "This allocation execution has already been processed.")

    payment = session.scalar(
        select(Payment)
        .where(
            Payment.id == funding_payment_id,
            Payment.user_id == user_id,
            Payment.status == "success",
            Payment.salary_allocation_available.is_(True),
        )
        .with_for_update()
    )
    if payment is None:
        raise AllocationError(
            "salary_funding_not_available",
            "No unallocated, verified salary deposit is available for this cycle.",
        )

    rules = list(
        session.scalars(
            select(AllocationRule).where(
                AllocationRule.user_id == user_id,
                AllocationRule.is_enabled.is_(True),
            )
        )
    )
    if wallet.balance_kobo < payment.amount_kobo:
        raise AllocationError(
            "insufficient_wallet_funds",
            "The wallet does not contain the verified salary deposit being allocated.",
        )
    # Allocate only this verified salary deposit. Older wallet funds and
    # unallocated amounts from previous deposits remain untouched.
    salary_kobo = payment.amount_kobo
    result = calculate_allocation(salary_kobo, rules)
    wallet_balance_after = wallet.balance_kobo - result.allocated_kobo
    if wallet_balance_after > MAX_MONEY_KOBO:
        raise AllocationError("wallet_balance_overflow", "Wallet balance would exceed its supported range.")

    cycle = AllocationCycle(
        user_id=user_id,
        cycle_reference=cycle_reference,
        idempotency_key=execution_key,
        funding_payment_id=payment.id,
        salary_kobo=result.salary_kobo,
        allocated_kobo=result.allocated_kobo,
        unallocated_kobo=result.unallocated_kobo,
        wallet_balance_after_kobo=wallet_balance_after,
        breakdown=[
            AllocationBreakdown(
                allocation_rule_id=line.rule_id,
                rule_name_snapshot=line.rule_name,
                destination_snapshot=line.destination_name,
                rule_type=line.rule_type,
                amount_kobo=line.amount_kobo,
                position=position,
            )
            for position, line in enumerate(result.breakdown)
        ],
    )
    session.add(cycle)
    session.flush()
    payment.salary_allocation_available = False

    rules_by_id = {rule.id: rule for rule in rules}
    for breakdown in cycle.breakdown:
        if breakdown.amount_kobo <= 0:
            continue
        post_transaction(
            session,
            user_id=user_id,
            idempotency_key=f"allocation:{breakdown.id}",
            transaction_type="allocation",
            amount_kobo=breakdown.amount_kobo,
            debit_account="user_wallet",
            credit_account="allocation_payable",
            description=f"Salary allocation to {breakdown.destination_snapshot}",
            reference=str(cycle.id),
        )
        session.add(
            Disbursement(
                user_id=user_id,
                allocation_breakdown_id=breakdown.id,
                beneficiary_id=(
                    rules_by_id[breakdown.allocation_rule_id].beneficiary_id
                    if breakdown.allocation_rule_id in rules_by_id
                    else None
                ),
                idempotency_key=f"disbursement:{breakdown.id}",
                provider_reference=f"psd_{uuid4().hex}",
                **_disbursement_beneficiary_snapshot(
                    session, user_id, rules_by_id.get(breakdown.allocation_rule_id)
                ),
                amount_kobo=breakdown.amount_kobo,
                status="pending",
            )
        )
    wallet.balance_kobo = wallet_balance_after
    create_notification(
        session,
        user_id=user_id,
        idempotency_key=f"allocation-created:{cycle.id}",
        notification_type="allocation_completed",
        title="Allocation cycle calculated",
        message="Your allocation breakdown was calculated. Any provider disbursements are tracked separately.",
        resource_type="salary_cycle",
        resource_id=cycle.id,
        details={
            "salary_kobo": result.salary_kobo,
            "allocated_kobo": result.allocated_kobo,
            "unallocated_kobo": result.unallocated_kobo,
            "currency": "NGN",
        },
    )
    session.flush()
    return cycle, result


def simulate_salary_allocation(
    session: Session,
    *,
    user_id: UUID,
    salary_kobo: int,
) -> AllocationResult:
    """Preview configured rules without persisting cycles, ledger entries, or balance changes."""
    rules = list(
        session.scalars(
            select(AllocationRule).where(
                AllocationRule.user_id == user_id,
                AllocationRule.is_enabled.is_(True),
            )
        )
    )
    return calculate_allocation(salary_kobo, rules)


def _disbursement_beneficiary_snapshot(session: Session, user_id: UUID, rule: AllocationRule | None) -> dict:
    if rule is None or rule.beneficiary_id is None:
        return {}
    beneficiary = session.scalar(
        select(Beneficiary).where(
            Beneficiary.id == rule.beneficiary_id,
            Beneficiary.user_id == user_id,
        )
    )
    if beneficiary is None:
        return {}
    return {
        "account_name_snapshot": beneficiary.account_name,
        "bank_code_snapshot": beneficiary.bank_code,
        # Copy already encrypted bytes so a later beneficiary edit cannot redirect a queued payout.
        "account_number_ciphertext": beneficiary.account_number_ciphertext,
    }


def get_owned_cycle(session: Session, user_id: UUID, cycle_id: UUID) -> AllocationCycle | None:
    return session.scalar(
        select(AllocationCycle)
        .options(selectinload(AllocationCycle.breakdown))
        .where(AllocationCycle.id == cycle_id, AllocationCycle.user_id == user_id)
    )


def list_cycles(session: Session, user_id: UUID) -> list[AllocationCycle]:
    return list(
        session.scalars(
            select(AllocationCycle)
            .options(selectinload(AllocationCycle.breakdown))
            .where(AllocationCycle.user_id == user_id)
            .order_by(AllocationCycle.created_at.desc(), AllocationCycle.id)
        )
    )
