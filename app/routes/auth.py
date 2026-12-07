"""Registration, login, and authenticated profile endpoints."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.user import User
from app.routes.dependencies import get_current_user
from app.schemas.auth import AccessTokenResponse, LoginRequest, RegisterRequest, UserResponse
from app.services.auth import (
    create_access_token,
    perform_dummy_password_check,
    verify_password,
)
from app.services.users import create_user, get_user_by_email

router = APIRouter(prefix="/auth", tags=["authentication"])


@router.post("/register", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
def register(payload: RegisterRequest, session: Annotated[Session, Depends(get_db)]) -> User:
    if get_user_by_email(session, str(payload.email)) is not None:
        raise HTTPException(status_code=409, detail="An account with this email already exists.")
    try:
        user = create_user(session, str(payload.email), payload.password)
        session.commit()
        session.refresh(user)
        return user
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(status_code=409, detail="An account with this email already exists.") from exc


@router.post("/login", response_model=AccessTokenResponse)
def login(payload: LoginRequest, session: Annotated[Session, Depends(get_db)]) -> AccessTokenResponse:
    user = get_user_by_email(session, str(payload.email))
    if user is None:
        perform_dummy_password_check(payload.password)
        raise HTTPException(
            status_code=401,
            detail="Invalid email or password.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=401,
            detail="Invalid email or password.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    token, expires_in = create_access_token(user.id)
    return AccessTokenResponse(access_token=token, expires_in=expires_in)


@router.get("/me", response_model=UserResponse)
def read_current_user(current_user: Annotated[User, Depends(get_current_user)]) -> User:
    return current_user
