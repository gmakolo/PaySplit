# PaySplit API examples

These examples assume the API runs at `http://127.0.0.1:8000`; replace it with the live demo API `https://paysplit-4mhm.onrender.com` to run them against the deployment. In PowerShell, use `curl.exe` (rather than the `curl` alias). The examples use demo addresses and integer kobo; do not submit real identity or payment data to a sandbox.

## 1. Check service and OpenAPI

```powershell
curl.exe http://127.0.0.1:8000/health
curl.exe http://127.0.0.1:8000/openapi.json
```

Open `http://127.0.0.1:8000/docs` for Swagger UI or `/redoc` for ReDoc.

## 2. Register and log in

```powershell
curl.exe -X POST http://127.0.0.1:8000/auth/register `
  -H "Content-Type: application/json" `
  -d '{"email":"demo@example.com","password":"DemoPassphrase!2026"}'

curl.exe -X POST http://127.0.0.1:8000/auth/login `
  -H "Content-Type: application/json" `
  -d '{"email":"demo@example.com","password":"DemoPassphrase!2026"}'
```

Copy the returned `access_token` into a PowerShell variable for protected calls:

```powershell
$token = "<access-token-from-login>"
$auth = "Authorization: Bearer $token"
curl.exe http://127.0.0.1:8000/auth/me -H $auth
```

## 3. Read wallet and manage an allocation rule

Registration creates an empty wallet. Salary allocation uses only a verified incoming dedicated-account deposit; checkout funding and older wallet funds are not included in a salary cycle. The salary preview below never credits the wallet.

```powershell
curl.exe http://127.0.0.1:8000/wallet -H $auth

curl.exe -X POST http://127.0.0.1:8000/allocation-rules `
  -H $auth -H "Content-Type: application/json" `
  -d '{"name":"Savings","destination_name":"Savings","rule_type":"percentage","percentage_bps":1000,"priority":10,"is_enabled":true}'

curl.exe -X POST http://127.0.0.1:8000/allocation-rules `
  -H $auth -H "Content-Type: application/json" `
  -d '{"name":"Family support","destination_name":"Family support","rule_type":"fixed","fixed_amount_kobo":10000000,"priority":20,"is_enabled":true}'

curl.exe http://127.0.0.1:8000/allocation-rules -H $auth
```

Rule amounts are kobo: `10000000` is ₦100,000. To update a rule, use `PATCH /allocation-rules/{rule_id}`; delete with `DELETE /allocation-rules/{rule_id}`. Preview a salary amount without funding or changing the wallet:

```powershell
curl.exe -X POST http://127.0.0.1:8000/salary-cycles/simulate `
  -H $auth -H "Content-Type: application/json" `
  -d '{"salary_kobo":60000000}'
```

The response contains only the calculated amounts and breakdown. It creates no financial records. An actual scheduled allocation draws from existing wallet balance and rejects rules that exceed the available amount.

## 4. Configure and manually claim a salary schedule

```powershell
curl.exe -X PUT http://127.0.0.1:8000/salary-schedule `
  -H $auth -H "Content-Type: application/json" `
  -d '{"frequency":"monthly","day_of_month":25,"local_time":"09:00","timezone_name":"Africa/Lagos","is_enabled":true}'

curl.exe -X POST http://127.0.0.1:8000/salary-schedule/execute -H $auth
```

Frequency can be `monthly`, `weekly`, or `biweekly`. A biweekly schedule also requires `day_of_week` and an ISO `anchor_date` (for example, `2026-01-02`). Manual execution is only eligible when the persisted schedule is due and at least one verified salary deposit is available. Each deposit gets its own cycle; prior wallet funds and any unallocated remainder are preserved. The separate `python -m app.scheduler` worker handles due work and payout attempts. A manual call is not a provider transfer.

## 5. Transaction history, receipt, statement, and notifications

```powershell
curl.exe "http://127.0.0.1:8000/transactions?limit=20&offset=0&status=posted" -H $auth
curl.exe "http://127.0.0.1:8000/statements?start_date=2026-01-01&end_date=2026-01-31" -H $auth
curl.exe "http://127.0.0.1:8000/notifications?unread_only=true" -H $auth
```

Transaction filters include `start_date`, `end_date`, `transaction_type`, and `status`. Use a record returned by history to call `GET /transactions/{source_type}/{transaction_id}/receipt`. Receipt and statement amounts remain integer kobo. Ownership is always checked against the current token.

## 6. Optional Paystack Test Mode checkout

Configure an `sk_test_` credential locally. This request only initializes a provider-hosted test checkout; opening the authorization URL and completing provider test payment is an explicit separate step. The client cannot set a payment to successful.

```powershell
curl.exe -X POST http://127.0.0.1:8000/payments/initialize `
  -H $auth -H "Content-Type: application/json" `
  -d '{"amount_kobo":2500000,"idempotency_key":"demo-funding-2026-01"}'
```

Then verify the resulting local payment using the returned `id`:

```powershell
curl.exe http://127.0.0.1:8000/payments/<payment-id> -H $auth
```

The wallet is credited only after the server verifies a successful Test Mode transaction with Paystack. Provider setup and limitations are detailed in [PAYSTACK.md](PAYSTACK.md).

## 7. Beneficiary, KYC, and resource ownership

Beneficiary create/update requires a syntactically valid Nigerian NUBAN and bank code; use provider/sample values only and do not use someone else's real account. Responses mask account numbers. `POST /kyc/requests` returns a hosted sandbox verification link when Ninja sandbox settings are configured; `GET /kyc/requests/{verification_id}` reads only the current user's status. Sandbox KYC does not unlock payouts. See [WALLET.md](WALLET.md) and [KYC.md](KYC.md).

## 8. Importable Postman collection

Import postman/PaySplit.postman_collection.json into Postman. Set the collection variables aseUrl and 	oken; keep credentials in a local Postman environment and never commit them. The collection includes health, auth, wallet, rules, schedule, salary preview, payment initialization, and owner-scoped retry requests.
