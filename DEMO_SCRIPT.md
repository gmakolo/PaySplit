# PaySplit demo script (about 4 minutes)

## 0:00–0:30 — Introduce the project

“PaySplit is a FastAPI backend prototype for splitting funded wallet salary cycles across fixed-amount and percentage rules. The API uses PostgreSQL, records balanced ledger activity, and keeps payment and identity-provider interactions in sandbox/test mode. It does not fetch salary from an employer bank.”

Show the repository structure and `README.md`. Point out the route/service/model separation and Alembic migrations.

## 0:30–1:00 — Show OpenAPI and health

Open `/health`, then `/docs`, `/redoc`, and `/openapi.json`. Explain that FastAPI builds the schema from declared endpoint and Pydantic types. Open the authentication endpoints in Swagger UI.

## 1:00–1:45 — Register, authenticate, and inspect wallet

Register a demo account and log in. Copy the access token into Swagger's Authorize dialog as a bearer token. Call `/auth/me` and `/wallet`. Explain that registration creates a zero-kobo wallet and the response never includes a password hash.

## 1:45–2:40 — Explain allocation precision

Create one percentage rule and one fixed rule using `API_EXAMPLES.md`. Explain that amounts are integer kobo, percentage rules are based on the cycle salary, and the engine rejects over-allocation. Show how priority and stable tie-breaking make rounding deterministic; remainder stays in the wallet.

## 2:40–3:20 — Explain the financial controls

Show `/transactions`, `/statements`, and `/notifications` with the user's token. Explain user-scoped authorization, append-only ledger corrections, idempotency keys, and persisted schedule execution records. The polling worker is a separate process from the web API.

## 3:20–4:00 — Show provider boundaries and close

Open the provider sections in the README or `PAYSTACK.md`/`KYC.md`. Explain that Paystack wallet credit requires server-side Test Mode verification; the frontend cannot assert success. Ninja sandbox NIN/BVN/selfie/liveness results are simulations and do not authorize a real payout. State that Render config is prepared but not deployed/tested, and the free tier is demo-only with no dependable background worker.

## Before presenting

- Use a disposable local/test database and demo account.
- Do not display `.env`, API keys, real NIN/BVN data, beneficiary account details, or real customer records.
- If provider sandbox credentials are unavailable, narrate the documented flow and use the local mocked tests; do not imply a provider request succeeded.
- Do not state that any deployment succeeded unless you have deployed it and exercised its live health/OpenAPI endpoints.
