"""Pure unit tests for integer-kobo allocation calculations."""

import unittest
from types import SimpleNamespace
from uuid import UUID

from app.services.allocation_engine import AllocationError, calculate_allocation


def make_rule(
    key: int,
    *,
    rule_type: str,
    amount: int | None = None,
    bps: int | None = None,
    priority: int = 0,
    enabled: bool = True,
):
    return SimpleNamespace(
        id=UUID(int=key),
        name=f"rule-{key}",
        destination_name=f"destination-{key}",
        rule_type=rule_type,
        fixed_amount_kobo=amount,
        percentage_bps=bps,
        priority=priority,
        is_enabled=enabled,
    )


class AllocationEngineTests(unittest.TestCase):
    def test_fixed_allocations(self) -> None:
        result = calculate_allocation(10_000, [make_rule(1, rule_type="fixed", amount=2_500)])
        self.assertEqual(result.allocated_kobo, 2_500)
        self.assertEqual(result.unallocated_kobo, 7_500)
        self.assertEqual(result.breakdown[0].amount_kobo, 2_500)

    def test_percentage_allocations(self) -> None:
        result = calculate_allocation(60_000_000, [make_rule(1, rule_type="percentage", bps=1_000)])
        self.assertEqual(result.breakdown[0].amount_kobo, 6_000_000)
        self.assertEqual(result.unallocated_kobo, 54_000_000)

    def test_mixed_allocation_example(self) -> None:
        rules = [
            make_rule(1, rule_type="percentage", bps=1_000, priority=0),
            make_rule(2, rule_type="fixed", amount=10_000_000, priority=1),
            make_rule(3, rule_type="fixed", amount=5_000_000, priority=2),
            make_rule(4, rule_type="fixed", amount=20_000_000, priority=3),
        ]
        result = calculate_allocation(60_000_000, rules)
        self.assertEqual(result.allocated_kobo, 41_000_000)
        self.assertEqual(result.unallocated_kobo, 19_000_000)
        self.assertEqual([line.amount_kobo for line in result.breakdown], [6_000_000, 10_000_000, 5_000_000, 20_000_000])

    def test_insufficient_salary_for_fixed_rules(self) -> None:
        rules = [
            make_rule(1, rule_type="fixed", amount=700),
            make_rule(2, rule_type="fixed", amount=400),
        ]
        with self.assertRaises(AllocationError) as caught:
            calculate_allocation(1_000, rules)
        self.assertEqual(caught.exception.code, "insufficient_salary")

    def test_fixed_plus_percentage_cannot_exceed_salary(self) -> None:
        rules = [
            make_rule(1, rule_type="fixed", amount=800),
            make_rule(2, rule_type="percentage", bps=5_000),
        ]
        with self.assertRaises(AllocationError) as caught:
            calculate_allocation(1_000, rules)
        self.assertEqual(caught.exception.code, "allocation_exceeds_salary")

    def test_percentage_rounding_is_half_up_and_conserves_salary(self) -> None:
        # 50% of 3 kobo is 1.5 kobo, rounded to 2 kobo.
        result = calculate_allocation(3, [make_rule(1, rule_type="percentage", bps=5_000)])
        self.assertEqual(result.allocated_kobo, 2)
        self.assertEqual(result.unallocated_kobo, 1)

    def test_largest_remainder_and_priority_make_fractional_results_deterministic(self) -> None:
        rules = [
            make_rule(2, rule_type="percentage", bps=5_000, priority=2),
            make_rule(1, rule_type="percentage", bps=5_000, priority=1),
        ]
        result = calculate_allocation(1, rules)
        amounts = {line.rule_id: line.amount_kobo for line in result.breakdown}
        self.assertEqual(amounts[UUID(int=1)], 1)
        self.assertEqual(amounts[UUID(int=2)], 0)
        self.assertEqual(result.allocated_kobo, 1)

    def test_unallocated_balance_is_retained_when_rules_total_less_than_salary(self) -> None:
        result = calculate_allocation(10_000, [make_rule(1, rule_type="percentage", bps=2_500)])
        self.assertEqual(result.allocated_kobo, 2_500)
        self.assertEqual(result.unallocated_kobo, 7_500)

    def test_zero_salary_and_zero_value_rules_are_invalid(self) -> None:
        with self.assertRaises(AllocationError):
            calculate_allocation(0, [])
        with self.assertRaises(AllocationError):
            calculate_allocation(1_000, [make_rule(1, rule_type="fixed", amount=0)])
        with self.assertRaises(AllocationError):
            calculate_allocation(1_000, [make_rule(1, rule_type="percentage", bps=0)])

    def test_enabled_percentage_rules_cannot_exceed_100_percent(self) -> None:
        rules = [
            make_rule(1, rule_type="percentage", bps=6_000),
            make_rule(2, rule_type="percentage", bps=5_000),
        ]
        with self.assertRaises(AllocationError) as caught:
            calculate_allocation(10_000, rules)
        self.assertEqual(caught.exception.code, "percentage_total_exceeded")

    def test_disabled_rules_are_not_included_in_the_cycle(self) -> None:
        result = calculate_allocation(
            1_000,
            [make_rule(1, rule_type="fixed", amount=500, enabled=False)],
        )
        self.assertEqual(result.breakdown, ())
        self.assertEqual(result.unallocated_kobo, 1_000)


if __name__ == "__main__":
    unittest.main()
