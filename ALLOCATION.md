# Salary allocation engine

The allocation API stores user-owned rules and creates immutable salary-cycle
breakdowns against one verified, successful Paystack dedicated-account salary
deposit linked to the cycle. Older wallet funds and checkout deposits are not
used as the salary amount.
Amounts are integers in kobo throughout; request schemas reject fractional
amounts. Percentage rules are expressed in basis points, where `100` means
`1%` and `10000` means `100%`. Percentages apply to the wallet-funded cycle
amount, or to the amount explicitly submitted for a read-only preview.

## Calculation and validation

- Fixed allocations must be positive integer kobo.
- Enabled percentage rules must total no more than `10000` basis points.
- The combined fixed and percentage allocation must not exceed the salary.
- When enabled fixed amounts alone exceed salary, the cycle is rejected with
  `insufficient_salary`.
- Percentage totals are rounded to the nearest kobo, half up. The resulting
  aggregate is distributed across percentage rules using the largest-remainder
  method. Equal fractional remainders are resolved by ascending rule priority,
  then rule ID. The displayed breakdown is also ordered by priority and rule ID.
- During a salary-funded cycle, allocation debits only the allocated amount;
  the unallocated remainder stays in the wallet and the source deposit cannot
  be allocated again. No salary amount supplied by a client is posted as
  funding.

Each executed cycle stores the source payment ID, that deposit's salary amount,
totals, resulting wallet balance, and a snapshot of each rule's name,
destination, type, and amount. The source ID is unique across cycles. Legacy
payments are not automatically marked eligible after migration because older
cycles cannot be reliably associated with individual deposits. Rule edits or
deletion do not change existing breakdowns. Each positive allocation creates a
pending disbursement intent; the worker separately checks KYC and Paystack Test
Mode restrictions before any supported payout attempt.

Incoming wallet funding is handled separately by Paystack. The backend only
credits a wallet after Paystack's server-side Verify Transaction response
matches the expected reference, exact amount, NGN currency, successful status,
and Test Mode environment. Only a successful dedicated-account payment becomes
available as salary funding. Checkout payments remain ordinary wallet funding.
A user-submitted salary amount is never a funding source.

## API

- `POST /allocation-rules`, `GET /allocation-rules`, and
  `GET /allocation-rules/{rule_id}` manage/view a user's rules.
- `PATCH /allocation-rules/{rule_id}` edits a rule or enables/disables it with
  `is_enabled`.
- `DELETE /allocation-rules/{rule_id}` removes a rule.
- `POST /salary-cycles/simulate` accepts a positive integer `salary_kobo` and
  returns a preview only. It does not create a cycle, ledger entry, notification,
  disbursement, or wallet balance change.
- `GET /salary-cycles` and `GET /salary-cycles/{cycle_id}` retrieve the user's
  saved cycle records.
- `POST /salary-schedule/execute` can claim one eligible salary deposit when
  the schedule is due. Each deposit receives its own execution and allocation
  cycle, including when multiple deposits arrive during one schedule period.
- `POST /disbursements/{disbursement_id}/retry` can retry a provider-confirmed
  failed or reversed payout after re-reserving its refunded amount. It rejects
  pending, blocked, or uncertain transfers and preserves the original record.

The old `POST /salary-cycles` client-funded operation is removed. It does not
initiate an external salary transfer, bank debit, or payment to beneficiaries.
The preview endpoint is explicitly balance-neutral. Wallet funding comes from
verified Paystack Test Mode dedicated-account payments; payouts remain
provider-verified and restricted to the documented test flow.
