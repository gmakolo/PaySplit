# Financial ledger and allocation execution

PaySplit records financial movements as an append-only, double-entry journal.
All amounts are positive integer kobo; the debit and credit entries of a posted
transaction must equal its amount. Failed attempts are audit events with zero
postings because no money moved. Database constraints check transaction totals,
and the PostgreSQL migration installs triggers that reject updates and deletes
of ledger transactions and entries.

## Wallet activity

- A verified Paystack funding payment posts a debit to `paystack_clearing` and
  a credit to `user_wallet` in the same database transaction that updates the
  wallet and marks the payment successful.
- A salary cycle is an internal simulation. It posts a debit to `salary_source`
  and credit to `user_wallet` for the gross salary, then posts wallet debits and
  `allocation_payable` credits for each positive allocation. The wallet retains
  only the unallocated remainder. No employer bank account is accessed.
- Each positive allocation creates one pending `Disbursement` record. No payout
  provider is integrated and no funds are sent. A trusted future payout adapter
  can call `settle_disbursement` with a verified provider outcome. Success posts
  `allocation_payable` to `payout_settlement`. Failure records a no-posting
  failed event and a new balanced refund posting back to the wallet. Repeating
  a terminal result is idempotent.
- Corrections use `create_wallet_correction`, which adds a new balanced
  correction transaction. It never rewrites historical entries and refuses a
  debit that would make the wallet negative. Keep this service restricted to
  trusted reconciliation/admin workflows.

Every ledger posting has a per-user idempotency key. Salary-cycle execution
also accepts an explicit `idempotency_key` (defaults to its cycle reference for
backward compatibility), and locks the wallet row before checking/performing
the operation. Payment idempotency remains enforced by the payment key and
provider reference. Database uniqueness constraints remain the final duplicate
guard.

## Read and reconcile

- `GET /ledger/transactions` returns the authenticated user's paginated journal
  history with entry lines.
- `GET /ledger/reconciliation` compares the stored wallet balance to the net
  `user_wallet` ledger postings and checks each journal's entry totals. It only
  reports discrepancies; it never silently changes the balance or journal.
- `GET /disbursements` returns only the authenticated user's allocation payout
  intents and their pending/succeeded/failed state.

Migration `0006_ledger_and_disbursements` seeds opening-balance journal entries
for existing nonzero wallets before ledger reconciliation is enabled. Apply
with `alembic upgrade head`. Existing zero-balance wallets need no opening line.

## Tests

`tests/test_ledger.py` covers balanced/idempotent postings, duplicate salary
execution, concurrent execution, successful and failed disbursement records,
refund handling, negative-balance prevention, corrections, and reconciliation.
`tests/test_ledger_api.py` covers history/reconciliation/disbursement API
ownership. Existing Paystack tests also verify that a failed payment creates a
zero-posting audit event and a verified successful payment credits the wallet
through ledger entries.
