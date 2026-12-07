"""Wallet response schema; all money values are integer kobo."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class WalletResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: UUID
    balance_kobo: int
    created_at: datetime
    updated_at: datetime
