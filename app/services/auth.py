"""Password hashing and access-token helpers."""

from datetime import datetime, timedelta, timezone
import secrets
from uuid import UUID

import jwt
from fastapi import HTTPException, status
from pwdlib import PasswordHash

from app.config import get_access_token_expire_minutes, get_jwt_secret

password_hasher = PasswordHash.recommended()
# A one-time hash keeps unknown-email login attempts doing Argon2 work too.
_DUMMY_PASSWORD_HASH = password_hasher.hash(secrets.token_urlsafe(32))


def hash_password(password: str) -> str:
    return password_hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return password_hasher.verify(password, password_hash)
    except (ValueError, TypeError):
        return False


def perform_dummy_password_check(password: str) -> None:
    verify_password(password, _DUMMY_PASSWORD_HASH)


def create_access_token(user_id: UUID) -> tuple[str, int]:
    try:
        secret = get_jwt_secret()
        lifetime_minutes = get_access_token_expire_minutes()
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication is not configured.",
        ) from exc

    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(minutes=lifetime_minutes)
    token = jwt.encode(
        {
            "sub": str(user_id),
            "iat": now,
            "exp": expires_at,
            "jti": secrets.token_urlsafe(16),
            "iss": "paysplit-api",
            "type": "access",
        },
        secret,
        algorithm="HS256",
    )
    return token, lifetime_minutes * 60


def decode_access_token(token: str) -> UUID:
    try:
        secret = get_jwt_secret()
        payload = jwt.decode(
            token,
            secret,
            algorithms=["HS256"],
            issuer="paysplit-api",
            options={"require": ["sub", "iat", "exp", "jti", "iss", "type"]},
        )
        if payload.get("type") != "access":
            raise jwt.InvalidTokenError("Wrong token type")
        return UUID(payload["sub"])
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication is not configured.",
        ) from exc
    except (jwt.InvalidTokenError, KeyError, ValueError, TypeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired access token.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
