"""Authenticated wallet read endpoint."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.user import User
from app.models.wallet import Wallet
from app.routes.dependencies import get_current_user
from app.schemas.wallet import WalletResponse

router = APIRouter(prefix="/wallet", tags=["wallet"])


@router.get("", response_model=WalletResponse)
def get_my_wallet(
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db)],
) -> Wallet:
    wallet = session.get(Wallet, current_user.id)
    if wallet is None:
        raise HTTPException(status_code=404, detail="Wallet not found.")
    return wallet
