# Paystack wallet funding (Test Mode only)

This integration accepts Paystack `sk_test_` credentials only and sends API
requests to `https://api.paystack.co`. It refuses live keys and custom API
hosts. Configure `PAYSTACK_SECRET_KEY` and, preferably,
`PAYSTACK_WEBHOOK_SECRET` (`whsec_...`) in the untracked `.env`. The old
`X-Paystack-Signature` can be checked with the test secret key if the account
has not enabled the newer webhook signing secret yet.

## Supported flows

- `POST /payments/initialize` creates a server-side NGN checkout transaction.
  The authenticated user's email and requested integer kobo amount are sent to
  Paystack. The client receives an authorization URL and an opaque local
  payment ID/reference. The client cannot declare a payment successful.
- `GET /payments/{payment_id}` calls Paystack's Verify Transaction API and
  checks Test Mode domain, exact reference, NGN currency, amount, and provider
  status before updating state or crediting the wallet.
- `POST /payments/dedicated-account` creates/returns a user-linked Nigerian
  dedicated virtual account with explicit `{"consent": true}` and
  `preferred_bank: "test-bank"`; the returned account number is encrypted at
  rest and visible only to its owner. The route requires a successful **live**
  identity-verification record first.
- `GET /payments/dedicated-account` retrieves the authenticated user's assigned
  test account.
- `POST /webhooks/paystack` validates the exact raw request body before parsing
  it. It supports the current timestamped `Paystack-Signature` HMAC-SHA512
  method (300-second window, constant-time comparison) and the deprecated
  `X-Paystack-Signature` fallback. For payment events it independently verifies
  the transaction with Paystack before recording state or crediting a wallet.

Paystack's official documentation confirms that Test Mode dedicated virtual
accounts use the `test-bank` provider and can receive simulated transfers using
Paystack's demo bank app. DVA provisioning may still depend on product access,
merchant category, and account compliance. PaySplit only returns a collection
account after Paystack successfully provisions one; an unavailable product or
rejected assignment is reported as a provider error. This is not a claim that
every Paystack account is enabled for DVA issuance. Paystack also says Nigerian
financial-services businesses must validate customer identity before account
creation and that DVA creation requires the customer's express consent. PaySplit
therefore requires explicit consent and a live verified KYC state. The current
Ninja KYC adapter is sandbox-only, so this project cannot satisfy the live KYC
gate by itself; the endpoint returns `403` until an approved live identity
verification exists. Test KYC results intentionally do not unlock DVA creation.

Paystack API timeouts leave checkout attempts pending. The persisted
idempotency key and stable reference allow safe retries: an existing attempt is
verified before PaySplit tries initialization again. Duplicate webhook/API
processing is guarded by payment reference, provider transaction ID, unique
user/idempotency key, and a row lock around wallet credit. Successful verified
payments credit the wallet once; pending and failed attempts do not.

This code performs no live payment, payout, or real-money transfer. Dedicated
account funding is a sandbox simulation only. Paystack settlement and some
channels are not available in Test Mode. Apply the schema with
`alembic upgrade head` before running it.

## Salary-cycle payout processing

Configure a salary schedule with `PUT /salary-schedule` (`monthly`, `weekly`,
or `biweekly`), then start one polling worker with `python -m app.scheduler`.
The worker claims due periods under a database row lock; unique source-payment,
schedule-period, and idempotency constraints prevent duplicate cycles. A manual
`POST /salary-schedule/execute` claims one due, unallocated, verified
dedicated-account salary payment. It allocates that deposit's amount only, not
the whole wallet balance; a deposit cannot be allocated twice, and unallocated
kobo remains in the wallet. Checkout funding is not treated as salary. The
backend never connects to an employer bank account or fetches salary funds.

Payouts run through Paystack Test Mode only. The adapter supports only the
official documented Nigerian test recipient (Zenith bank code `057`, account
`1000000001`), and requires the provider response to identify the test domain.
It verifies the stable transfer reference, NGN currency, and exact integer
kobo amount before recording success. Timeouts leave the payout pending; the
next attempt first looks up the same reference, avoiding duplicate transfers.
Pending/OTP responses do not count as success. Other beneficiary accounts are
not sent to Paystack and their reserved allocation is returned to the wallet
as a failed payout. A real live KYC verification is required before creating a
dedicated collection account. For payouts, a verified Ninja sandbox result can
pass only when `DEMO_ALLOW_SANDBOX_KYC_PAYOUTS=true` and a valid `sk_test_` key
is configured; the flag does not grant live operations or dedicated-account
eligibility. No user-facing endpoint can mark a payout successful.

Confirmed `failed` or `reversed` transfers can be retried through
`POST /disbursements/{disbursement_id}/retry`. A retry creates a new linked
disbursement and provider reference, re-reserves the refunded amount with a new
balanced ledger posting, and keeps the original failed record. Pending, blocked,
and uncertain transfers cannot use this path; those remain reserved and are
reconciled by checking the same provider reference first.

Schedule calculation and persistence tests are local unit tests. The opt-in
provider transfer check is in `tests/integration/test_paystack_transfer_sandbox.py`;
it initiates a ₦1,000 Test Mode transfer to the documented test fixture and verifies
its provider record. It requires `RUN_PAYSTACK_TRANSFER_SANDBOX_INTEGRATION=1`
and a `sk_test_` credential. It has not been run because this workspace has no
configured sandbox credential. No live transfers are supported.

Official transfer references: [Paystack Test Mode disbursements](https://paystack.com/docs/v2/disbursements/get-started),
[Transfer API](https://paystack.com/docs/api/transfer/).

## Verification and sandbox tests

Local tests mock Paystack's HTTP responses and exercise request validation,
signature verification, pending/failed/success states, wallet crediting,
authorization, and duplicate delivery without network access. The opt-in
provider test is in `tests/integration/test_paystack_sandbox.py`; it only
initializes and verifies a test transaction and requires
`RUN_PAYSTACK_SANDBOX_INTEGRATION=1` plus a `sk_test_` credential. Completing a
checkout and testing a bank-app transfer require the account's dashboard and
Paystack test app, so those are not claimed as automated sandbox tests.

Official references: [Transaction API](https://paystack.com/docs/api/transaction/),
[Dedicated Virtual Accounts](https://paystack.com/docs/payments/dedicated-virtual-accounts/),
[Test Payments](https://paystack.com/docs/payments/test-payments/),
[Webhooks](https://paystack.com/docs/v2/developer-tools/integration/webhooks).
