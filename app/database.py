"""SQLAlchemy engine, declarative base, and request-scoped sessions."""

from collections.abc import Generator

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import get_database_url


class Base(DeclarativeBase):
    """Base class for all SQLAlchemy models and Alembic metadata."""


_engine: Engine | None = None

# A reusable session factory. The engine is bound when a session is requested,
# allowing the API to start before local database credentials are configured.
SessionLocal = sessionmaker(autoflush=False, expire_on_commit=False, class_=Session)


def get_engine() -> Engine:
    """Create the shared engine on demand from environment configuration."""
    global _engine
    if _engine is None:
        _engine = create_engine(get_database_url(), pool_pre_ping=True)
    return _engine


def get_db() -> Generator[Session, None, None]:
    """Yield one database session per request and always close it."""
    try:
        session = SessionLocal(bind=get_engine())
    except (RuntimeError, SQLAlchemyError) as exc:
        raise HTTPException(
            status_code=503,
            detail="Database is unavailable or not configured.",
        ) from exc
    try:
        yield session
    except SQLAlchemyError as exc:
        session.rollback()
        raise HTTPException(
            status_code=503,
            detail="Database operation failed.",
        ) from exc
    finally:
        session.close()
