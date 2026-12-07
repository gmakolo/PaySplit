# Authentication

PaySplit uses application-managed email and password accounts. Passwords are hashed with Argon2 and access tokens are signed JWTs using HS256. Access tokens expire after `JWT_ACCESS_TOKEN_EXPIRE_MINUTES` (30 minutes by default). There is no external authentication-provider integration. Nigerian KYC is a separate hosted verification workflow with Ninja; see `KYC.md`.

## Configuration

Set `DATABASE_URL` and a random `JWT_SECRET_KEY` of at least 32 characters in the local `.env` file or process environment. Set `JWT_ACCESS_TOKEN_EXPIRE_MINUTES` to an integer from 1 to 1440. Do not commit `.env` or reuse the signing secret in another environment. `.env.example` contains variable names only.

Install dependencies with `pip install -r requirements.txt`, then apply migrations with `alembic upgrade head`. Start the API with `uvicorn app.main:app --reload`.

## Endpoints

- `POST /auth/register` creates an account and returns its public profile.
- `POST /auth/login` accepts an email and password and returns a bearer access token.
- `GET /auth/me` and `GET /users/me` return the authenticated user's profile.
- `GET /users/{user_id}` permits access only when the requested account belongs to the authenticated user; other account IDs return 404.

Protected endpoints require `Authorization: Bearer <access-token>`. User response schemas intentionally omit password hashes.

## Tests

Run the automated authentication tests with `python -m unittest discover -s tests -v`. Tests use an isolated in-memory SQLite database and a randomly generated test-only JWT signing key.
