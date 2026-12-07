# Technology and provider choices

| Choice | Why it fits PaySplit | Assessment scope and trade-off |
| --- | --- | --- |
| Python | Clear, widely used language with mature support for financial APIs and test tooling. | Integer arithmetic and explicit validation are used for money; floating-point money is avoided. |
| FastAPI | Typed request/response validation, dependency injection, async endpoints, and generated OpenAPI/Swagger/ReDoc docs. | API documentation is generated from route and Pydantic schema declarations rather than maintained separately. |
| PostgreSQL | Relational constraints, transactions, row locks, unique indexes, and durable financial history. | These are important for idempotency, ledger integrity, and claiming a schedule period once. SQLite is used for local unit tests, not as a substitute for deployment concurrency behavior. |
| SQLAlchemy | ORM and SQL expression support for transactions, ownership-scoped queries, and model relationships. | Database access remains parameterized; the app uses psycopg v3 for PostgreSQL. |
| Alembic | Versioned, reviewable schema changes that can be applied in local and hosted environments. | Migrations are run before serving the app in the demo deployment start command. |
| Argon2 (`pwdlib`) | Memory-hard password hashing suitable for password storage. | Password hashes are never returned through public schemas. |
| JWT (`PyJWT`) | Stateless bearer access tokens with explicit expiration and an environment-provided signing key. | Refresh tokens and external identity-provider login are outside current scope. |
| HTTPX | Maintained HTTP client for Paystack and Ninja APIs; supports async network calls and timeout handling. | Provider timeouts and errors fail closed; local tests mock provider responses. |
| Paystack Test Mode | Requested Nigerian payment provider with official transaction verification, webhooks, and test transfer endpoints. | Only test credentials/API flows are accepted. Dedicated virtual-account access depends on provider/account entitlements. No live money movement is enabled. |
| Ninja sandbox | Assessment-requested provider with documented Nigerian NIN/BVN and selfie/liveness flow features. | Sandbox identity and biometric outcomes are simulations, so they do not meet the live KYC gate for disbursement. |
| Render free demo target | Supports Python/FastAPI web services and managed PostgreSQL with a straightforward Blueprint configuration. | Free web services sleep; free PostgreSQL expires; no free background worker. This is for a short assessment demo, not dependable production scheduling. |

No external authentication provider is integrated. User authentication is local email/password plus JWT. Provider integrations are distinct: Ninja is for sandbox KYC workflow tests; Paystack is for Test Mode checkout, verification, webhooks, and narrowly supported test payouts.
