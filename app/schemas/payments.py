"""Public Paystack payment request and response schemas."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.services.allocation_engine import MAX_MONEY_KOBO


class PaymentInitializeRequest(BaseModel):
    amount_kobo: int = Field(strict=True, gt=0, le=MAX_MONEY_KOBO)
    idempotency_key: str = Field(min_length=8, max_length=100, pattern=r"^[A-Za-z0-9._:-]+$")


class DedicatedAccountRequest(BaseModel):
    consent: Literal[True] = Field(description="Explicitly consent to Paystack creating a dedicated collection account.")


class PaymentResponse(BaseModel):
    id: UUID
    amount_kobo: int
    currency: str
    status: Literal["pending", "success", "failed"]
    payment_type: Literal["checkout", "dedicated_account"]
    provider_reference: str
    authorization_url: str | None = None
    created_at: datetime
    paid_at: datetime | None = None


class DedicatedAccountResponse(BaseModel):
    account_name: str
    account_number: str
    bank_name: str
    currency: str
    mode: Literal["test"] = "test"


class PaymentCreatedResponse(PaymentResponse):
    pass
