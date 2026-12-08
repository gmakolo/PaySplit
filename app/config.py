"""Environment-based application configuration."""

import os
import re
from pathlib import Path

from dotenv import load_dotenv


PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")


def get_database_url() -> str:
    """Return the configured SQLAlchemy URL or explain how to configure it."""
    database_url = os.getenv("DATABASE_URL", "").strip()
    if not database_url:
        raise RuntimeError(
            "DATABASE_URL is not configured. Set it in the environment or .env."
        )
    # Most managed Postgres services expose ``postgres://`` or
    # ``postgresql://`` URLs. This project installs psycopg v3, so make the
    # driver explicit instead of relying on SQLAlchemy's psycopg2 default.
    if database_url.startswith("postgres://"):
        database_url = "postgresql+psycopg://" + database_url.removeprefix("postgres://")
    elif database_url.startswith("postgresql://"):
        database_url = "postgresql+psycopg://" + database_url.removeprefix("postgresql://")
    return database_url


def get_jwt_secret() -> str:
    """Return a configured signing secret; never supply a source-code default."""
    secret = os.getenv("JWT_SECRET_KEY", "").strip()
    if len(secret) < 32:
        raise RuntimeError("JWT_SECRET_KEY must be configured with at least 32 characters.")
    return secret


def get_access_token_expire_minutes() -> int:
    """Return the configured access-token lifetime, defaulting to 30 minutes."""
    raw_value = os.getenv("JWT_ACCESS_TOKEN_EXPIRE_MINUTES", "30").strip()
    try:
        minutes = int(raw_value)
    except ValueError as exc:
        raise RuntimeError("JWT_ACCESS_TOKEN_EXPIRE_MINUTES must be a positive integer.") from exc
    if not 1 <= minutes <= 1440:
        raise RuntimeError("JWT_ACCESS_TOKEN_EXPIRE_MINUTES must be between 1 and 1440.")
    return minutes


def get_ninja_settings() -> tuple[str, str, str, str]:
    """Return the sandbox-only Ninja KYC API settings."""
    base_url = os.getenv(
        "NINJA_API_BASE_URL", "https://api.sandbox.ninja.boucloud.io"
    ).rstrip("/")
    secret_key = os.getenv("NINJA_SECRET_KEY", "").strip()
    flow_id = os.getenv("NINJA_KYC_FLOW_ID", "").strip()
    webhook_secret = os.getenv("NINJA_WEBHOOK_SECRET", "").strip()
    if base_url != "https://api.sandbox.ninja.boucloud.io":
        raise RuntimeError("Ninja integration is restricted to the official sandbox host.")
    if re.fullmatch(r"sk_sandbox_[A-Za-z0-9_-]+", secret_key) is None:
        raise RuntimeError("NINJA_SECRET_KEY must be a Ninja sandbox secret key.")
    if re.fullmatch(r"vf_[A-Za-z0-9]+", flow_id) is None:
        raise RuntimeError("NINJA_KYC_FLOW_ID must identify a preconfigured KYC flow.")
    if not webhook_secret:
        raise RuntimeError("NINJA_WEBHOOK_SECRET must be configured for signed KYC webhooks.")
    return base_url, secret_key, flow_id, webhook_secret


def get_beneficiary_encryption_key() -> str:
    """Return the required Fernet key without a source-code fallback."""
    key = os.getenv("BENEFICIARY_ENCRYPTION_KEY", "").strip()
    if not key:
        raise RuntimeError("BENEFICIARY_ENCRYPTION_KEY is not configured.")
    return key


def demo_sandbox_payouts_enabled() -> bool:
    """Permit the documented Paystack test recipient with sandbox KYC for demos.

    This is opt-in and requires Test Mode credentials. Live-provider credentials
    are rejected by ``get_paystack_settings`` regardless of this setting.
    """
    raw_value = os.getenv("DEMO_ALLOW_SANDBOX_KYC_PAYOUTS", "false").strip().lower()
    if raw_value not in {"true", "false"}:
        raise RuntimeError("DEMO_ALLOW_SANDBOX_KYC_PAYOUTS must be 'true' or 'false'.")
    if raw_value != "true":
        return False
    try:
        get_paystack_settings()
    except RuntimeError:
        return False
    return True


def get_scheduler_trigger_token() -> str:
    """Return the secret required to invoke the scheduler's cron endpoint."""
    token = os.getenv("SCHEDULER_TRIGGER_TOKEN", "").strip()
    if len(token) < 32:
        raise RuntimeError("SCHEDULER_TRIGGER_TOKEN must be configured with at least 32 characters.")
    return token


def get_paystack_settings() -> tuple[str, str, str | None]:
    """Return Paystack Test Mode credentials only; live credentials are rejected."""
    secret_key = os.getenv("PAYSTACK_SECRET_KEY", "").strip()
    webhook_secret = os.getenv("PAYSTACK_WEBHOOK_SECRET", "").strip() or None
    base_url = os.getenv("PAYSTACK_API_BASE_URL", "https://api.paystack.co").rstrip("/")
    if base_url != "https://api.paystack.co":
        raise RuntimeError("Paystack requests must use the official API host.")
    if re.fullmatch(r"sk_test_[A-Za-z0-9_-]+", secret_key) is None:
        raise RuntimeError("PAYSTACK_SECRET_KEY must be a Paystack Test Mode secret key (sk_test_).")
    if webhook_secret is not None and not webhook_secret.startswith("whsec_"):
        raise RuntimeError("PAYSTACK_WEBHOOK_SECRET must be a Paystack webhook signing secret.")
    return base_url, secret_key, webhook_secret
