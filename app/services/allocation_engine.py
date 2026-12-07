"""Deterministic salary allocation math using integer kobo only."""

from dataclasses import dataclass
from typing import Iterable


MAX_MONEY_KOBO = 9_223_372_036_854_775_807
BASIS_POINTS_PER_WHOLE = 10_000


class AllocationError(ValueError):
    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class AllocationLine:
    rule_id: object
    rule_name: str
    destination_name: str
    rule_type: str
    amount_kobo: int
    priority: int


@dataclass(frozen=True)
class AllocationResult:
    salary_kobo: int
    allocated_kobo: int
    unallocated_kobo: int
    breakdown: tuple[AllocationLine, ...]


def _rule_sort_key(rule) -> tuple[int, str]:
    return (rule.priority, str(rule.id))


def calculate_allocation(salary_kobo: int, rules: Iterable[object]) -> AllocationResult:
    """Compute enabled rules, rounding aggregate percentages by largest remainder.

    Percentages apply to gross salary. The aggregate percentage amount is rounded
    half-up to the nearest kobo; fractional kobo are apportioned to the largest
    remainders, then by ascending priority and rule ID for deterministic ties.
    """
    if type(salary_kobo) is not int or not 0 < salary_kobo <= MAX_MONEY_KOBO:
        raise AllocationError("invalid_salary", "Salary must be a positive integer amount in kobo.")

    enabled_rules = sorted((rule for rule in rules if rule.is_enabled), key=_rule_sort_key)
    fixed_rules = []
    percentage_rules = []
    total_fixed = 0
    total_basis_points = 0

    for rule in enabled_rules:
        if rule.rule_type == "fixed":
            if type(rule.fixed_amount_kobo) is not int or rule.fixed_amount_kobo <= 0:
                raise AllocationError("invalid_rule", "An enabled fixed rule has an invalid amount.")
            if rule.percentage_bps is not None:
                raise AllocationError("invalid_rule", "A fixed rule cannot also contain a percentage.")
            total_fixed += rule.fixed_amount_kobo
            fixed_rules.append(rule)
        elif rule.rule_type == "percentage":
            if type(rule.percentage_bps) is not int or not 1 <= rule.percentage_bps <= BASIS_POINTS_PER_WHOLE:
                raise AllocationError("invalid_rule", "An enabled percentage rule must be from 1 to 10000 basis points.")
            if rule.fixed_amount_kobo is not None:
                raise AllocationError("invalid_rule", "A percentage rule cannot also contain a fixed amount.")
            total_basis_points += rule.percentage_bps
            percentage_rules.append(rule)
        else:
            raise AllocationError("invalid_rule", "An enabled rule has an unsupported type.")

    if total_basis_points > BASIS_POINTS_PER_WHOLE:
        raise AllocationError("percentage_total_exceeded", "Enabled percentage rules cannot total more than 100%.")
    if total_fixed > salary_kobo:
        raise AllocationError("insufficient_salary", "Salary is lower than the total of fixed allocations.")

    calculated: dict[object, int] = {rule.id: rule.fixed_amount_kobo for rule in fixed_rules}
    if percentage_rules:
        floors: dict[object, int] = {}
        remainders: dict[object, int] = {}
        for rule in percentage_rules:
            numerator = salary_kobo * rule.percentage_bps
            floors[rule.id], remainders[rule.id] = divmod(numerator, BASIS_POINTS_PER_WHOLE)

        target_percentage_total = (
            salary_kobo * total_basis_points + BASIS_POINTS_PER_WHOLE // 2
        ) // BASIS_POINTS_PER_WHOLE
        residual_kobo = target_percentage_total - sum(floors.values())
        calculated.update(floors)
        remainder_order = sorted(
            percentage_rules,
            key=lambda rule: (-remainders[rule.id], *_rule_sort_key(rule)),
        )
        for rule in remainder_order[:residual_kobo]:
            calculated[rule.id] += 1

    allocated = sum(calculated.values())
    if allocated > salary_kobo:
        raise AllocationError("allocation_exceeds_salary", "Configured allocations exceed the available salary.")

    lines = tuple(
        AllocationLine(
            rule_id=rule.id,
            rule_name=rule.name,
            destination_name=rule.destination_name,
            rule_type=rule.rule_type,
            amount_kobo=calculated[rule.id],
            priority=rule.priority,
        )
        for rule in enabled_rules
    )
    return AllocationResult(
        salary_kobo=salary_kobo,
        allocated_kobo=allocated,
        unallocated_kobo=salary_kobo - allocated,
        breakdown=lines,
    )
