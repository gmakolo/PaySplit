# Notes for reviewers

- **Live API:** https://paysplit-4mhm.onrender.com (Swagger at `/docs`). It runs on Render's free tier, so the first request after a quiet spell can take about a minute while it wakes.
- **Demo video:** [demo/PaySplit_demo.mp4](demo/PaySplit_demo.mp4) (4:33)
- **OpenAPI:** [openapi.json](openapi.json) or live at `/openapi.json`
- **Postman:** [postman/PaySplit.postman_collection.json](postman/PaySplit.postman_collection.json)
- **Tool choices:** [TOOL_CHOICES.md](TOOL_CHOICES.md)

## Setup (local)

You need Python 3.11+ and PostgreSQL. The tests do not need PostgreSQL: they use SQLite and mocked providers.

```powershell
git clone https://github.com/gmakolo/PaySplit.git; cd PaySplit
py -m venv venv; .\venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Fill in `.env`:

- `DATABASE_URL`: `postgresql+psycopg://<user>:<password>@localhost:5432/paysplit`
- `JWT_SECRET_KEY`: `python -c "import secrets; print(secrets.token_urlsafe(48))"`
- `BENEFICIARY_ENCRYPTION_KEY`: `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`
- Optional: `PAYSTACK_SECRET_KEY` (an `sk_test_` key only), `DEMO_ALLOW_SANDBOX_KYC_PAYOUTS=true`, `SCHEDULER_TRIGGER_TOKEN`

Then migrate, run the app and run the tests:

```powershell
alembic upgrade head
uvicorn app.main:app --reload --port 8000     # http://127.0.0.1:8000/docs
python -m app.scheduler                       # optional: the schedule/payout worker, in a second terminal
python -m unittest discover -s tests -v       # 103 tests; 5 opt-in integration tests skip by default
```

The PostgreSQL integration tests are opt-in, for example `RUN_POSTGRES_MIGRATION_INTEGRATION=1` with `DATABASE_URL` pointing at a disposable database.

## Architectural choices

1. **Money is integer kobo everywhere.** Database columns, API payloads and arithmetic all use whole kobo (₦600,000 = `60000000`). There are no floats or decimals.
   - Percentage rules use basis points (`1000` = 10%).
   - Remainders are shared by the largest-remainder method, so the same input always gives the same split.

2. **The ledger is a double-entry ledger, and PostgreSQL enforces it.**
   - Every money movement is a journal with balanced debit and credit lines.
   - A *deferred* constraint trigger rejects any journal that doesn't balance at commit.
   - `BEFORE UPDATE OR DELETE` triggers make ledger history append-only. Corrections are new postings.
   - `GET /ledger/reconciliation` checks the wallet balance against the ledger.

3. **Salary is tied to a verified deposit and can't be split twice.**
   - A scheduled cycle claims exactly one verified salary deposit, and unique constraints on the schedule period and the funding source stop a second claim.
   - Earlier wallet funds and unallocated remainders are never re-split.
   - `POST /salary-cycles/simulate` is a dry run and changes nothing.

4. **The client is never trusted for payments.** The wallet is credited only after the server checks the payment with Paystack itself: status, amount, currency, reference and Test Mode domain.
   - Webhooks are HMAC-verified, then still re-verified with Paystack.
   - Payment initialization takes an `Idempotency-Key`.

5. **Payouts are safe to retry.** Each allocation becomes a disbursement with a stable provider reference, and the money stays reserved until the payout settles.
   - **Ambiguous results:** a timeout or provider error leaves the payout `pending`. The worker retries with exponential backoff (30 s, doubling up to 1 h), and checks the *same* reference with Paystack before acting, so an ambiguous failure can never pay twice.
   - **Concurrent workers:** a database lease (`processing_until`) and row locks stop two workers from taking the same payout.

6. **Scheduling works without an always-on worker.** `python -m app.scheduler` is the normal polling worker. Render's free tier has no background workers, so the live demo instead has cron-job.org call `POST /internal/run-scheduler` every minute.
   - The token travels only in the `X-Scheduler-Token` header.
   - Because of the uniqueness and locking above, repeated or late calls are harmless.
   - Schedules are stored in the user's timezone (Africa/Lagos in the demo) and run weekly, bi-weekly or monthly.

7. **Layers.** Routes (`app/routes`) handle validation and the authenticated-user boundary. Services (`app/services`) hold all business and provider logic. Models and schemas are kept separate, and Alembic owns the schema (12 migrations).

8. **Security.**
   - Passwords: Argon2.
   - Tokens: JWTs with an expiry.
   - Account numbers: Fernet-encrypted at rest and masked in responses.
   - KYC: raw NIN/BVN is never stored or logged.
   - Data access: every query is scoped to the authenticated user.
   - Startup checks: live Paystack keys and non-sandbox provider hosts are refused.

## Things to know about the live demo

- **Paystack Test Mode:** checkout and verification are real. Payouts show as **pending** because Paystack does not allow transfers from a Starter Business account ("You cannot initiate third party payouts as a starter business"). This is the retry path in point 5: the money stays reserved, and the same references will complete once the account is upgraded, with no code change.
- **KYC is simulated:** Ninja's hosted KYC flow needs a registered-business account. With `DEMO_ALLOW_SANDBOX_KYC_PAYOUTS=true`, `POST /kyc/simulate` records a clearly labelled simulated result (`provider: simulated`, `sandbox: true`). That result only unlocks Test Mode payouts to Paystack's documented test recipient, never a dedicated account or live money. The real Ninja adapter is in `app/services/ninja_kyc.py`. See [KYC.md](KYC.md).
- **Checkout payments count as salary in the demo:** a dedicated virtual account needs live identity verification, so under the same flag a verified Test Mode checkout payment stands in for the salary deposit.
- **Migration 0012** fixes a ledger trigger bug that made every posting fail on PostgreSQL. SQLite tests can't catch it, so `tests/integration/test_postgres_ledger_posting.py` covers it against a real database.
