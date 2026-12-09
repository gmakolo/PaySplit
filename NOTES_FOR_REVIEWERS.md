# Notes for reviewers

**Live API:** https://paysplit-4mhm.onrender.com/docs (free tier: the first request can take about a minute to wake it) · **Video:** [demo/PaySplit_demo.mp4](demo/PaySplit_demo.mp4)

## Setup

```powershell
py -m venv venv; .\venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env   # set DATABASE_URL, JWT_SECRET_KEY, BENEFICIARY_ENCRYPTION_KEY
alembic upgrade head
uvicorn app.main:app --reload  # http://127.0.0.1:8000/docs
python -m unittest discover -s tests   # 103 tests, no database or keys needed
```

## Key design choices

- **Integer kobo everywhere.** Percentages are basis points, and no floats touch money.
- **Double-entry ledger enforced by PostgreSQL.** Deferred triggers reject unbalanced journals, and posted history can't be edited.
- **No double splits or double payouts.** Each salary deposit can be split only once. Payouts use stable references and are re-checked with Paystack before any retry.
- **Server-side payment verification.** The wallet is credited only after Paystack confirms the payment.
- **Scheduler.** It runs as a worker, or a cron job calls a token-protected endpoint (the live demo does this every minute).

## Demo limitations

- **Payouts stay pending.** A Paystack Starter Business account can't make transfers, so the money stays reserved and the payouts retry safely.
- **KYC is simulated and clearly labelled.** Ninja's hosted flow needs a registered business.
