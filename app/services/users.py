"""User account operations."""

from sqlalchemy import select
from sqlalchemy.orm import Session
from uuid import UUID

from app.models.user import User
from app.models.wallet import Wallet
from app.services.auth import hash_password


def create_user(session: Session, email: str, password: str) -> User:
    user = User(email=email, password_hash=hash_password(password))
    session.add(user)
    session.flush()
    session.add(Wallet(user_id=user.id, balance_kobo=0))
    session.refresh(user)
    return user


def get_user_by_email(session: Session, email: str) -> User | None:
    return session.scalar(select(User).where(User.email == email))


def get_user_by_id(session: Session, user_id: UUID) -> User | None:
    return session.get(User, user_id)
