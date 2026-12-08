# PaySplit demo script (about 4 minutes)

## 0:00–0:30 — Introduce the project

“PaySplit is a FastAPI backend prototype for splitting funded wallet salary cycles across fixed-amount and percentage rules. The API uses PostgreSQL, records balanced ledger activity, and keeps payment and identity-provider interactions in sandbox/test mode. It does not fetch salary from an employer bank.”

Show the repository structure and `README.md`. Point out the route/service/model separation and Alembic migrations.

## 0:30–1:00 — Show OpenAPI and health

Open `/health`, then `/docs`, `/redoc`, and `/openapi.json`. Explain that FastAPI builds the schema from declared endpoint and Pydantic types. Open the authentication endpoints in Swagger UI.

## 1:00–1:30 — Register, authenticate, and inspect wallet

Register a demo account and log in. Copy the access token into Swagger's Authorize dialog as a bearer token. Call `/auth/me` and `/wallet`. Explain that registration creates a zero-kobo wallet and the response never includes a password hash.

## 1:30–2:00 — Fund the wallet in Test Mode

Use Paystack Test Mode checkout and complete the provider's test payment flow. Show the server-verified payment record and wallet balance. Never use a live card or live payment key.

## 2:00–2:40 — Create allocation rules

Create one percentage rule and one fixed rule using `API_EXAMPLES.md`. Explain that amounts are integer kobo, percentage rules are based on the cycle salary, and the engine rejects over-allocation. Show how priority and stable tie-breaking make rounding deterministic; remainder stays in the wallet.

## 2:40–3:20 — Trigger a scheduled allocation

Configure a due schedule for the demo account, then call the protected `/internal/run-scheduler` endpoint from the configured cron service (or run `python -m app.scheduler` locally). For the sandbox payout demonstration only, set `DEMO_ALLOW_SANDBOX_KYC_PAYOUTS=true`; complete the Ninja sandbox flow and use Paystack's documented test recipient. Show that provider status is verified before a payout is settled.

## 3:20–3:45 — Inspect payout and ledger

Show `/transactions`, `/statements`, and `/notifications` with the user's token. Explain user-scoped authorization, append-only ledger corrections, idempotency keys, and persisted schedule execution records. The polling worker is a separate process from the web API.

## 3:45–4:00 — Show provider boundaries and close

Open the provider sections in the README or `PAYSTACK.md`/`KYC.md`. Explain that wallet funding and payout settlement require server-side Paystack Test Mode verification; the frontend cannot assert success. Ninja sandbox results are simulations and only unlock the explicit test-recipient demo path. State the live URL and scheduler mechanism only after each has been deployed and exercised. The free web service is demo-only and can sleep; it is not a dependable production worker.

## Before presenting

- Use a disposable local/test database and demo account.
- Do not display `.env`, API keys, real NIN/BVN data, beneficiary account details, or real customer records.
- If provider sandbox credentials are unavailable, narrate the documented flow and use the local mocked tests; do not imply a provider request succeeded.
- Do not state that any deployment succeeded unless you have deployed it and exercised its live health/OpenAPI endpoints.
