# Wallet and beneficiaries

Every new registration creates a zero-balance wallet in the same database transaction. Migration `0003_wallets_beneficiaries` also backfills zero-balance wallets for existing users. Wallet balances are signed 64-bit integer kobo; there are no floating-point money values or balance-changing routes.

Beneficiaries are scoped to their owner. Account numbers are Fernet-encrypted in the database and masked in all API responses. Configure `BENEFICIARY_ENCRYPTION_KEY` with a securely stored Fernet key before beneficiary operations. Generate a key with:

```powershell
.\venv\Scripts\python.exe -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

The API validates 3-digit DMB or 5-digit OFI bank codes, 10-digit account numbers, and the NUBAN check digit described by the [CBN NUBAN standard](https://www.cbn.gov.ng/out/2020/psmd/revised%20standards%20on%20nigeria%20uniform%20bank%20account%20number%20%28nuban%29%20for%20banks%20and%20other%20financial%20institutions%20.pdf). This is format validation only: it does not establish that the account exists or belongs to the named person. That requires a bank name-enquiry service, which is not integrated.

Routes:

- `GET /wallet` returns the authenticated user's integer `balance_kobo`.
- `POST /beneficiaries` creates a beneficiary.
- `GET /beneficiaries` and `GET /beneficiaries/{id}` return owned beneficiary details with a masked account number.
- `PATCH /beneficiaries/{id}` updates owned details.
- `DELETE /beneficiaries/{id}` deletes an owned beneficiary.

No real-money transfers or wallet funding are implemented. Beneficiary records are intended for sandbox project flows only.

Run local tests with `python -m unittest discover -s tests -v`.
