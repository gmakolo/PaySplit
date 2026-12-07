"""Protected account resource endpoints."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.user import User
from app.routes.dependencies import get_current_user
from app.schemas.auth import UserResponse
from app.services.users import get_user_by_id

router = APIRouter(prefix="/users", tags=["users"])


@router.get("/me", response_model=UserResponse)
def read_my_account(current_user: Annotated[User, Depends(get_current_user)]) -> User:
    return current_user


@router.get("/{user_id}", response_model=UserResponse)
def read_user_account(
    user_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db)],
) -> User:
    if user_id != current_user.id:
        # Hide whether another account exists.
        raise HTTPException(status_code=404, detail="User not found.")
    user = get_user_by_id(session, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found.")
    return user
