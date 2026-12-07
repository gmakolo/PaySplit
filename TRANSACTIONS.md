# Transaction history, receipts, statements, and notifications

All endpoints require the authenticated user's access token and scope database
queries to that user.

## Transaction history

- `GET /transactions`: unified ledger, Paystack funding, and allocation payout
  history. Supports `limit` (1–100, default 50), `offset` (0–10,000),
  `start_date`, `end_date`, `transaction_type`, and `status` filters.
- `GET /transactions/{source_type}/{transaction_id}`: retrieve one record;
  `source_type` is `ledger`, `payment`, or `disbursement`.
- `GET /transactions/{source_type}/{transaction_id}/receipt`: return a
  receipt-shaped JSON representation of that owned record. The status reflects
  the underlying source (for example, a posted allocation journal is not
  presented as a confirmed bank transfer).
- `GET /ledger/transactions`: double-entry journal history, with the same date,
  type, and status filters. This remains useful for audit-level ledger detail.

The unified history uses `pending`, `posted`, `success`, and `failed` status
values. `posted` represents a journal entry; `success` represents a provider
payment or payout confirmed by its server-side flow. Successful provider
funding is represented once in unified history, rather than duplicated as both
a payment record and its corresponding ledger journal.

## Account statements

`GET /statements?start_date=YYYY-MM-DD&end_date=YYYY-MM-DD` returns a bounded,
paginated JSON statement. The inclusive date range may span at most 367 calendar
days. Dates are interpreted in UTC. Opening and closing balances are calculated
from posted wallet ledger entries; pending records are not included in wallet
balance totals. Failed transactions remain visible in the statement activity
list, but do not change its totals.

## Notifications

- `GET /notifications` supports `limit`, `offset`, and `unread_only`.
- `POST /notifications/{notification_id}/read` marks an owned notification as
  read; foreign IDs return 404.

Notification rows are persisted in the same database transaction as the event
they describe. A user/idempotency constraint prevents duplicate records. The
inbox records successful and failed payment/payout outcomes, verified salary
funding, allocation cycle calculations, and completed scheduled allocation
executions. Notification details contain non-sensitive amounts and statuses,
not account numbers or identity data.

Apply the latest Alembic migration with `alembic upgrade head` before using the
notification inbox.
