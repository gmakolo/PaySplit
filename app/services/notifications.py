"""Idempotent notification persistence and user-scoped inbox operations."""

from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.notification import Notification


def create_notification(
    session: Session,
    *,
    user_id: UUID,
    idempotency_key: str,
    notification_type: str,
    title: str,
    message: str,
    resource_type: str | None = None,
    resource_id: UUID | None = None,
    details: dict | None = None,
) -> tuple[Notification, bool]:
    existing = session.scalar(select(Notification).where(
        Notification.user_id == user_id,
        Notification.idempotency_key == idempotency_key,
    ))
    if existing is not None:
        return existing, False
    notification = Notification(
        user_id=user_id,
        idempotency_key=idempotency_key,
        notification_type=notification_type,
        title=title,
        message=message,
        resource_type=resource_type,
        resource_id=resource_id,
        details=details or {},
    )
    session.add(notification)
    session.flush()
    return notification, True


def list_notifications(session: Session, user_id: UUID, *, limit: int, offset: int, unread_only: bool = False):
    query = select(Notification).where(Notification.user_id == user_id)
    if unread_only:
        query = query.where(Notification.is_read.is_(False))
    return list(session.scalars(query.order_by(Notification.created_at.desc(), Notification.id.desc()).limit(limit).offset(offset)))


def get_owned_notification(session: Session, user_id: UUID, notification_id: UUID) -> Notification | None:
    return session.scalar(select(Notification).where(
        Notification.id == notification_id,
        Notification.user_id == user_id,
    ))


def mark_notification_read(session: Session, notification: Notification) -> Notification:
    if not notification.is_read:
        notification.is_read = True
        notification.read_at = datetime.now(timezone.utc)
        session.flush()
    return notification
