# PaySplit

PaySplit is a Python/FastAPI backend prototype for salary allocation, wallet funding, identity-verification workflows, and auditable transaction history. It is an internship assessment project. Payment and payout integrations are restricted to provider test environments; it must not be used to hold or move real customer money.

## Quick links

- OpenAPI UI: `http://127.0.0.1:8000/docs`
- ReDoc: `http://127.0.0.1:8000/redoc`
- OpenAPI JSON: `http://127.0.0.1:8000/openapi.json`
- API examples: [API_EXAMPLES.md](API_EXAMPLES.md)
- Tool and provider choices: [TOOL_CHOICES.md](TOOL_CHOICES.md)
- Demo script: [DEMO_SCRIPT.md](DEMO_SCRIPT.md)
- Assessment checklist: [ASSESSMENT_CHECKLIST.md](ASSESSMENT_CHECKLIST.md)
- Feature notes: [AUTHENTICATION.md](AUTHENTICATION.md), [WALLET.md](WALLET.md), [ALLOCATION.md](ALLOCATION.md), [LEDGER.md](LEDGER.md), [KYC.md](KYC.md), [PAYSTACK.md](PAYSTACK.md), [TRANSACTIONS.md](TRANSACTIONS.md)

## Architecture

```mermaid
flowchart LR
    Client[Client / Swagger UI] --> API[FastAPI routes]
    API --> Auth[JWT authentication]
    API --> Services[Domain services]
    Services --> DB[(PostgreSQL via SQLAlchemy)]
    Services --> Paystack[Paystack Test Mode]
    Services --> Ninja[Ninja sandbox KYC]
    Scheduler[Persisted schedule worker] --> Services
    Services --> Ledger[Immutable balanced ledger]
```

`app/main.py` assembles the API routers. Routes validate requests, enforce the authenticated user boundary, and call service functions. SQLAlchemy models live under `app/models`; request/response schemas live under `app/schemas`; business and provider logic lives under `app/services`. Alembic revisions in `migrations/` create and evolve the PostgreSQL schema. `app/scheduler.py` is a separate polling process for durable salary-cycle and payout work. A database record, unique period constraints, and row locks protect execution from duplicate claims; the in-process loop is only the polling mechanism.

The main financial path is: a verified Paystack Test Mode funding payment credits a wallet and posts ledger entries; allocation rules calculate a cycle from already available wallet funds; the execution worker checks KYC eligibility before attempting any supported test payout; transaction and notification records preserve the outcome. A user-submitted salary value is accepted only by the balance-neutral `POST /salary-cycles/simulate` preview. This backend never pulls salary from an employer bank account.

## Technology choices

See [TOOL_CHOICES.md](TOOL_CHOICES.md) for the rationale for Python, FastAPI, PostgreSQL, SQLAlchemy/Alembic, Argon2, JWT, HTTPX, Paystack, Ninja, and the demo deployment target.

## Financial allocation rules

- All monetary values in storage and API payloads are integer Nigerian kobo. For example, ₦600,000 is `60000000` kobo.
- A fixed rule reserves its configured kobo amount. A percentage rule uses integer basis points against gross salary for that cycle (`10000` basis points = 100%). Enabled percentage rules may not total more than 100%; fixed rules must fit within the cycle's salary.
- Percentage totals are rounded half-up to the nearest kobo. Fractional kobo are assigned by largest remainder, then ascending rule priority and rule ID, so the same input produces the same breakdown.
- The combined allocations may not exceed the available cycle salary. Any unallocated remainder stays in the user's wallet.
- A cycle's breakdown snapshots rule and destination names. Ledger history is append-only; corrections use balancing entries rather than rewriting posted history.
- Scheduled cycles use wallet funds already present at execution time. They do not initiate salary transfers from an external bank.
- `POST /salary-cycles/simulate` previews a submitted amount without creating a cycle, ledger entry, disbursement, or wallet change. The previous client-funded `POST /salary-cycles` operation is removed.

## Requirements

- Python 3.11 or newer (use the version supported by your deployment runtime).
- PostgreSQL for normal local/deployed use. SQLite is used by local tests.
- Provider sandbox credentials only if you want to exercise the corresponding provider flow.

## Local setup

PowerShell commands below use the existing `venv` if present. Create it only if needed:

```powershell
.\venv\Scripts\Activate.ps1
# If no venv exists: py -m venv venv; .\venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

The install command installs only the pinned project requirements. Do not commit `.env`; `.gitignore` excludes it. Set `DATABASE_URL` and a generated `JWT_SECRET_KEY` in `.env`. Generate a local JWT secret with:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Generate a Fernet key for encrypted account-number fields with:

```powershell
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

### PostgreSQL setup

Create a database and user using your local PostgreSQL administration method, then set `DATABASE_URL` in `.env`. Example URL shape (replace every placeholder locally; do not commit credentials):

```text
postgresql+psycopg://<user>:<password>@localhost:5432/paysplit
```

Managed Postgres providers may give a `postgres://` or `postgresql://` URL; configuration normalizes those to SQLAlchemy's installed psycopg v3 driver. Keep provider SSL query parameters such as `sslmode=require` if the provider supplies them.

Apply schema migrations before starting the API:

```powershell
alembic upgrade head
```

To create a new migration after a model change, review the generated migration carefully before applying it:

```powershell
alembic revision --autogenerate -m "describe schema change"
alembic upgrade head
```

### Run locally

```powershell
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

The `/health` endpoint reports process health and whether `DATABASE_URL` is configured. It is a liveness/configuration check, not a full database readiness query. Authenticated database routes need a reachable database and applied migrations.

For automatic schedule polling, run a second terminal/process after migrations:

```powershell
python -m app.scheduler
```

Manual schedule execution is available through the API, but it only claims a due period; the separate worker handles payout processing. Do not run more than one worker unless you have verified the database lock and provider settings for your environment.

## Environment variables

`.env.example` contains empty placeholders and safe non-secret defaults. Do not put keys in source files, documentation, committed shell history, or logs. Configure production values through the hosting platform's encrypted environment-variable settings.

| Variable | Required for | Notes |
| --- | --- | --- |
| `DATABASE_URL` | Database-backed routes and migrations | PostgreSQL SQLAlchemy URL; supports standard managed Postgres URI forms. |
| `JWT_SECRET_KEY` | Login/token signing | At least 32 characters; generate a unique value per environment. |
| `JWT_ACCESS_TOKEN_EXPIRE_MINUTES` | JWT lifetime | Optional; defaults to 30, allowed 1–1440. |
| `BENEFICIARY_ENCRYPTION_KEY` | Encrypted provider/account-number fields | Fernet key; generate separately per environment and back it up securely. |
| `PAYSTACK_SECRET_KEY` | Paystack sandbox API calls | Must be an `sk_test_` key; live keys are rejected. |
| `PAYSTACK_WEBHOOK_SECRET` | Timestamped Paystack webhook signatures | Optional for legacy signature mode; use configured test webhook secret where available. |
| `PAYSTACK_API_BASE_URL` | Paystack API host | Must remain `https://api.paystack.co`. |
| `NINJA_API_BASE_URL` | Ninja KYC | Restricted to `https://api.sandbox.ninja.boucloud.io`. |
| `NINJA_SECRET_KEY` | Ninja KYC requests | Sandbox `sk_sandbox_` key only. |
| `NINJA_KYC_FLOW_ID` | Ninja KYC flow creation | ID of a configured sandbox flow. |
| `NINJA_WEBHOOK_SECRET` | Signed KYC webhook handling | Set from the provider's sandbox webhook configuration. |

Provider credentials are optional for booting the API, but provider endpoints return a configuration error until their required settings are present. Never use real identity records or live payment keys in this assessment deployment.

## API usage and OpenAPI

The app exposes FastAPI's interactive docs at `/docs`, ReDoc at `/redoc`, and the machine-readable OpenAPI schema at `/openapi.json`. The schema is generated from the route and Pydantic declarations in the application. Webhook receiver routes are intentionally hidden from interactive docs where configured.

See [API_EXAMPLES.md](API_EXAMPLES.md) for copy-ready PowerShell/curl examples covering registration, login, wallet, allocation rules, schedules, transaction history, statements, notifications, and optional Paystack Test Mode checkout. Typical responses use `201` for creation, `401` for absent/invalid authentication, `403` for a disbursement/KYC gate, `404` for an unowned/missing resource, `409` for idempotency or duplicate conflicts, and `422` for invalid request data.

## Provider integrations and limits

### Paystack

The integration uses the official Paystack API host and accepts Test Mode keys only. Checkout initialization creates a provider transaction; the backend verifies its status, reference, amount, currency, and test domain before wallet credit. Webhooks are signature checked and then verified independently with Paystack. Payment references and idempotency constraints prevent duplicate credits. Dedicated virtual account availability depends on account/product access, explicit user consent, provider response, and identity requirements. A DVA is returned only when Paystack actually provisions it. Transfers are limited to the documented Test Mode fixture and a successful **live** KYC eligibility gate; sandbox KYC does not satisfy that gate. See [PAYSTACK.md](PAYSTACK.md).

### Ninja identity checks

The adapter targets Ninja's documented sandbox flow, including Nigerian NIN/BVN checks and selfie/liveness flow capabilities when the provider flow is configured accordingly. The sandbox simulates identity and face/liveness outcomes; a sandbox pass is not real-world identity evidence and never authorizes a disbursement. The backend stores provider references and minimal status metadata rather than NIN/BVN values, biometric images, or full provider payloads. See [KYC.md](KYC.md).

Local provider tests use mocked HTTP requests and signed fixtures. Live sandbox integration tests are opt-in and require explicit test credentials. Do not interpret local unit tests as evidence that a real provider account or production capability has been provisioned.

## Security summary

- Argon2 password hashing; raw passwords and password hashes are excluded from user responses.
- JWTs are signed with an environment secret, carry expiration, and are checked by a shared authentication dependency.
- Database access uses SQLAlchemy bound parameters; user-owned queries scope data by authenticated user ID.
- Money uses strict integer-kobo schemas and arithmetic. Ledger posts are balanced, idempotent, and protected by database constraints/transactions; wallet debits cannot make the balance negative.
- KYC responses and logs omit raw NIN/BVN and documents. Beneficiary/provider account numbers are encrypted at rest and masked in normal beneficiary responses.
- Paystack webhook signatures use constant-time comparison; provider verification is required before crediting the wallet.
- Salary execution has durable rows, unique schedule-period/idempotency constraints, and database locking. Provider timeouts remain pending and use stable references for safe recovery.
- `.env`, virtual environments, Python caches, and compiled Python files are ignored by Git.

This is an assessment backend, not a compliance-certified financial service. Review [ASSESSMENT_CHECKLIST.md](ASSESSMENT_CHECKLIST.md) for implemented scope and operational limits.

## Tests

Run local unit/API tests from the project root:

```powershell
python -m unittest discover -s tests -v
```

These use local test databases and mocked provider responses; they do not contact Paystack or Ninja. Optional provider integration tests are separately located under `tests/integration/` and require their documented opt-in environment flags and sandbox credentials. A passing local suite does not claim a provider sandbox or deployed service has been tested.

## Free demo deployment (Render)

`render.yaml` defines a Render free web service and a Render free PostgreSQL database. Review it and create the service from the Blueprint; this repository has not been deployed or live-tested. The startup command applies Alembic migrations and then launches Uvicorn on Render's injected `PORT`, bound to `0.0.0.0`. Render's Blueprint secret entries use `sync: false`; enter sandbox credentials and generate distinct deployment secrets in Render's dashboard. Never copy `.env` into the repository or Blueprint.

This is suitable for an assessment/demo, not dependable financial production. Render's free web services sleep after 15 minutes without inbound traffic and may take about a minute to wake; the free Postgres instance is limited and expires after 30 days, with no backups. Render does not offer free background workers, so the salary polling worker in `app.scheduler` is **not** started by this free web template. Run a worker on an appropriate always-on host for automatic scheduling; do not assume the free web service reliably processes schedules while asleep. See Render's current [FastAPI deployment guide](https://render.com/docs/deploy-fastapi), [free instance limits](https://render.com/docs/free), [Blueprint specification](https://render.com/docs/blueprint-spec), and [deployment command behavior](https://render.com/docs/deploys).

For a real production service, use a supported paid/always-on web and worker setup, managed PostgreSQL with backups, production observability, key rotation, security/compliance review, and approved live-provider credentials. This project currently refuses live Paystack credentials and Ninja production hosts, so it is not ready for real-money deployment.
