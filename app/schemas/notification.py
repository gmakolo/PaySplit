"""Public notification inbox response."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class NotificationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    notification_type: str
    title: str
    message: str
    resource_type: str | None
    resource_id: UUID | None
    details: dict
    is_read: bool
    created_at: datetime
    read_at: datetime | None
