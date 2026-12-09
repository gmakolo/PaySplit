# Nigerian identity verification

## Supported provider capability

The official [Ninja API documentation](https://www.ninja.ng/docs/) documents `POST /api/flows/:id/links`, `GET /api/verifications/:id`, signed `verification.completed` webhooks, NIN and BVN identity checks, selfie matching, and liveness. Ninja's sandbox supports KYC flows without business KYB approval. Its selfie step performs basic image-quality checks and returns a fixed passing score of 95; when `liveness_required` is enabled it simulates capture and returns a fixed score of 99. These sandbox results exercise integration logic but are not real biometric/liveness evidence.

PaySplit uses the documented hosted flow so users submit ID documents and perform face/liveness steps directly on Ninja. The backend does not accept or retain NIN/BVN numbers, images, names, dates of birth, or raw provider responses. It stores only local/user references, provider IDs, ID type, sandbox flag, status, outcome, and a sanitized failure code.

## One-time Ninja setup

Create a KYC flow in Ninja's Sandbox dashboard/API with both `nin` and `bvn` in `id_types`, and set `selfie_required: true` plus `liveness_required: true`. Configure flow fields to be customer-sourced because PaySplit sends only its internal `customer_ref`. Configure its webhook URL as `https://<public-paysplit-host>/kyc/webhooks/ninja`. Copy the sandbox flow ID and its webhook signing secret into `.env`; set `NINJA_SECRET_KEY` to an `sk_sandbox_...` key. PaySplit rejects a live Ninja API host/key in this implementation. Do not put real customer identity data into sandbox; the documentation provides test fixtures such as `77777777777` and `55555555555`.

Required settings are `NINJA_API_BASE_URL`, `NINJA_SECRET_KEY`, `NINJA_KYC_FLOW_ID`, and `NINJA_WEBHOOK_SECRET`. The flow's liveness and identity-type configuration is managed by Ninja; the API does not claim a flow is liveness-enabled unless it has been configured that way.

## PaySplit endpoints

- `POST /kyc/requests` (authenticated) creates a pending Ninja hosted link. It submits no identity number and returns the one-time URL to the requesting user.
- `GET /kyc/requests/{verification_id}` (authenticated, owner-only) reads the stored status.
- `POST /kyc/webhooks/ninja` accepts only HMAC-SHA256-signed completion events for the configured flow and sandbox. It ignores extra provider fields and never stores the webhook body.
- `GET /kyc/disbursement-eligibility` indicates whether the authenticated user has a verified **live** result.

## Simulated KYC for the demo deployment

Ninja's hosted KYC flows (`POST /api/flows/:id/links`) are only available to registered-business Ninja accounts; an individual account is refused when it tries to create a flow. The demo deployment therefore cannot obtain a real Ninja sandbox result.

When `DEMO_ALLOW_SANDBOX_KYC_PAYOUTS=true` and a Paystack `sk_test_` key are configured, `POST /kyc/simulate` records a simulated outcome for the signed-in user. The body accepts only `id_type` (`nin` or `bvn`) and `outcome` (`verified`, `mismatch` or `liveness_failed`); identity numbers, names and images are rejected. The record is stored with provider `simulated` and `sandbox=true`, and the response says it is not real identity evidence. A simulated `verified` result passes the same Test Mode payout gate as a Ninja sandbox result, so the demo can show the full split-and-payout flow. It never satisfies the live-identity requirement for dedicated virtual accounts, and with the flag off the endpoint returns `404` and simulated records unlock nothing. `tests/test_simulated_kyc.py` covers these rules.

Statuses are `pending`, `verified`, `review`, or `failed`. Ninja outcomes `mismatch`, `not_found`, `underage`, `face_mismatch`, and `liveness_failed` map to `failed`; `review` remains separate from failure. A sandbox result—even one with provider outcome `verified`—does **not** authorize a disbursement. Use `get_disbursement_eligible_user` as a dependency on every future disbursement route. There is currently no disbursement endpoint.

Provider timeouts, connection failures, invalid provider replies, and rejected requests fail closed with sanitized codes. A timed-out link request is not retried automatically because Ninja may have created the session despite the lost response.

## Tests

`tests/test_kyc.py` contains local API/provider-client tests with SQLite, mocked Ninja responses, and locally signed webhook fixtures. These test pending, verified, failed/liveness-failed, ownership, signature validation, timeout, and sandbox gating without contacting Ninja. `tests/integration/test_ninja_sandbox.py` is a separate opt-in test that calls Ninja's sandbox and creates a pending session; enable it with `RUN_NINJA_SANDBOX_INTEGRATION=1` after configuring the sandbox flow. A real Ninja integration run has not been claimed unless that opt-in test is executed successfully.
