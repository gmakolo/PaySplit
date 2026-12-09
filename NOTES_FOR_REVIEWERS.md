# Notes for reviewers

**Setup:** `pip install -r requirements.txt`, copy `.env.example` to `.env`, then `alembic upgrade head` and `uvicorn app.main:app`. Run the tests with `python -m unittest discover -s tests`.

**Design:**
- Money is stored as integer kobo.
- PostgreSQL enforces the double-entry ledger.
- Each salary deposit can be split only once.
- Payouts retry with the same reference, so they can't pay twice.

**Demo limits:**
- Payouts stay pending because Paystack doesn't allow transfers from a Starter Business account.
- KYC is simulated.
