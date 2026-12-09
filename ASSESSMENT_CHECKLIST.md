# Internship assessment checklist

This checklist points to implemented scope and evidence locations. “Implemented” describes repository code, not a claim that a provider sandbox or hosted deployment was exercised.

| Assessment area | Status | Evidence / boundary |
| --- | --- | --- |
| FastAPI application, health endpoint, generated OpenAPI docs | Implemented | `app/main.py`, `app/routes/health.py`; `/docs`, `/redoc`, `/openapi.json` |
| PostgreSQL, SQLAlchemy sessions, declarative models, migrations | Implemented | `app/database.py`, `app/models/`, `migrations/`, `alembic.ini` |
| Local user registration/login, Argon2, expiring JWT | Implemented | `app/routes/auth.py`, `app/services/auth.py`, `AUTHENTICATION.md`; no external auth provider |
| User ownership checks and protected APIs | Implemented | `app/routes/dependencies.py` and owner-scoped services/routes; access-control tests |
| KYC NIN/BVN and selfie/liveness workflow | Sandbox adapter implemented; demo uses simulated KYC | `KYC.md`; Ninja hosted flows need a registered-business account, so the live demo uses the labelled `POST /kyc/simulate` result, which only passes the Paystack Test Mode demo gate |
| Wallet and beneficiary CRUD | Implemented | `WALLET.md`; kobo balances, NUBAN checks, encrypted account storage/masked normal response |
| Fixed and percentage allocation engine | Implemented | `ALLOCATION.md`, `app/services/allocation_engine.py`; deterministic integer-kobo calculations and rounding |
| Salary preview without funding | Implemented and regression-tested | `POST /salary-cycles/simulate`; no wallet, cycle, ledger, or disbursement mutation |
| Paystack funding and webhook | Test Mode adapter implemented | `PAYSTACK.md`; server-side verify, signature check, idempotent credit; provider sandbox account not asserted |
| Dedicated collection account | Provider-gated flow implemented | Requires actual Paystack provisioning, consent, and live KYC eligibility; sandbox KYC alone is insufficient |
| Ledger, history, receipts, statements, notifications | Implemented | `LEDGER.md`, `TRANSACTIONS.md`; balanced entries and owner-only views |
| Salary schedule and duplicate execution prevention | Implemented; hosted trigger not yet verified | `app/scheduler.py`, `POST /internal/run-scheduler`, protected by `SCHEDULER_TRIGGER_TOKEN`; persisted execution records and database constraints |
| Paystack Test Mode disbursement | Narrow adapter implemented | Only documented test recipient/flow; sandbox KYC requires `DEMO_ALLOW_SANDBOX_KYC_PAYOUTS=true`, which also lets a verified Test Mode checkout payment fund the next scheduled cycle; no production payouts |
| Automated local tests | Test suite present | Run `python -m unittest discover -s tests -v`; provider calls are mocked unless opt-in integration tests are explicitly configured |
| Provider sandbox integration tests | Opt-in, not presumed run | `tests/integration/`; requires sandbox keys and explicit opt-in flags |
| Deployment | Live on Render | https://paysplit-4mhm.onrender.com — `/health`, `/docs`, `/openapi.json` respond; `render.yaml` defines the service |
| Free-tier automatic scheduler | Protected cron trigger implemented; hosted job pending | Call `POST /internal/run-scheduler` using the `X-Scheduler-Token` header; configure a trusted cron service and test it against the live app |
| Live financial operations / production KYC | Not supported | Paystack live credentials and Ninja production host are rejected; do not use for real customer money |

## Submission commands

```powershell
alembic upgrade head
python -m unittest discover -s tests -v
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Then open `/docs` and run a small demo with a disposable local account. Provider sandbox tests and hosted deployment checks are separate evidence and should only be marked complete after they actually pass.
