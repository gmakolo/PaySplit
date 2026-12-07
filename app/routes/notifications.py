"""Authenticated notification inbox routes."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.user import User
from app.routes.dependencies import get_current_user
from app.schemas.notification import NotificationResponse
from app.services.notifications import get_owned_notification, list_notifications, mark_notification_read

router = APIRouter(prefix="/notifications", tags=["notifications"])


@router.get("", response_model=list[NotificationResponse])
def read_notifications(
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db)],
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=10_000),
    unread_only: bool = False,
) -> list[NotificationResponse]:
    return list_notifications(session, current_user.id, limit=limit, offset=offset, unread_only=unread_only)


@router.post("/{notification_id:uuid}/read", response_model=NotificationResponse)
def mark_read(
    notification_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db)],
) -> NotificationResponse:
    notification = get_owned_notification(session, current_user.id, notification_id)
    if notification is None:
        raise HTTPException(status_code=404, detail="Notification not found.")
    mark_notification_read(session, notification)
    session.commit()
    session.refresh(notification)
    return notification
