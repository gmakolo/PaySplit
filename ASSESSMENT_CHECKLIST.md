# Internship assessment checklist

This checklist points to implemented scope and evidence locations. “Implemented” describes repository code, not a claim that a provider sandbox or hosted deployment was exercised.

| Assessment area | Status | Evidence / boundary |
| --- | --- | --- |
| FastAPI application, health endpoint, generated OpenAPI docs | Implemented | `app/main.py`, `app/routes/health.py`; `/docs`, `/redoc`, `/openapi.json` |
| PostgreSQL, SQLAlchemy sessions, declarative models, migrations | Implemented | `app/database.py`, `app/models/`, `migrations/`, `alembic.ini` |
| Local user registration/login, Argon2, expiring JWT | Implemented | `app/routes/auth.py`, `app/services/auth.py`, `AUTHENTICATION.md`; no external auth provider |
| User ownership checks and protected APIs | Implemented | `app/routes/dependencies.py` and owner-scoped services/routes; access-control tests |
| KYC NIN/BVN and selfie/liveness workflow | Sandbox adapter implemented | `KYC.md`; sandbox outcomes are simulated and do not grant disbursement eligibility |
| Wallet and beneficiary CRUD | Implemented | `WALLET.md`; kobo balances, NUBAN checks, encrypted account storage/masked normal response |
| Fixed and percentage allocation engine | Implemented | `ALLOCATION.md`, `app/services/allocation_engine.py`; deterministic integer-kobo calculations and rounding |
| Salary preview without funding | Implemented and regression-tested | `POST /salary-cycles/simulate`; no wallet, cycle, ledger, or disbursement mutation |
| Paystack funding and webhook | Test Mode adapter implemented | `PAYSTACK.md`; server-side verify, signature check, idempotent credit; provider sandbox account not asserted |
| Dedicated collection account | Provider-gated flow implemented | Requires actual Paystack provisioning, consent, and live KYC eligibility; sandbox KYC alone is insufficient |
| Ledger, history, receipts, statements, notifications | Implemented | `LEDGER.md`, `TRANSACTIONS.md`; balanced entries and owner-only views |
| Salary schedule and duplicate execution prevention | Implemented | `app/scheduler.py`, scheduling services/tests; persisted execution records and database constraints |
| Paystack Test Mode disbursement | Narrow adapter implemented | Only documented test recipient/flow; live KYC gate; no production payouts |
| Automated local tests | Test suite present | Run `python -m unittest discover -s tests -v`; provider calls are mocked unless opt-in integration tests are explicitly configured |
| Provider sandbox integration tests | Opt-in, not presumed run | `tests/integration/`; requires sandbox keys and explicit opt-in flags |
| Deployment template | Prepared, not deployed | `render.yaml`; test a deployed `/health` and `/openapi.json` before claiming success |
| Free-tier automatic scheduler | Not provided by template | Render free does not offer a background worker; use a separate always-on worker for dependable automation |
| Live financial operations / production KYC | Not supported | Paystack live credentials and Ninja production host are rejected; do not use for real customer money |

## Submission commands

```powershell
alembic upgrade head
python -m unittest discover -s tests -v
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Then open `/docs` and run a small demo with a disposable local account. Provider sandbox tests and hosted deployment checks are separate evidence and should only be marked complete after they actually pass.
