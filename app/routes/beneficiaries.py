"""Authenticated beneficiary CRUD routes."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.user import User
from app.routes.dependencies import get_current_user
from app.schemas.beneficiary import BeneficiaryCreate, BeneficiaryResponse, BeneficiaryUpdate
from app.services.beneficiaries import (
    create_beneficiary,
    get_owned_beneficiary,
    list_beneficiaries,
    to_public_beneficiary,
    update_beneficiary,
)

router = APIRouter(prefix="/beneficiaries", tags=["beneficiaries"])


@router.post("", response_model=BeneficiaryResponse, status_code=status.HTTP_201_CREATED)
def add_beneficiary(
    payload: BeneficiaryCreate,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db)],
) -> dict:
    beneficiary = create_beneficiary(
        session,
        user_id=current_user.id,
        account_name=payload.account_name,
        bank_code=payload.bank_code,
        account_number=payload.account_number,
    )
    session.commit()
    return to_public_beneficiary(beneficiary)


@router.get("", response_model=list[BeneficiaryResponse])
def get_beneficiaries(
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db)],
) -> list[dict]:
    return [to_public_beneficiary(item) for item in list_beneficiaries(session, current_user.id)]


@router.get("/{beneficiary_id}", response_model=BeneficiaryResponse)
def get_beneficiary(
    beneficiary_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db)],
) -> dict:
    beneficiary = get_owned_beneficiary(session, current_user.id, beneficiary_id)
    if beneficiary is None:
        raise HTTPException(status_code=404, detail="Beneficiary not found.")
    return to_public_beneficiary(beneficiary)


@router.patch("/{beneficiary_id}", response_model=BeneficiaryResponse)
def edit_beneficiary(
    beneficiary_id: UUID,
    payload: BeneficiaryUpdate,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db)],
) -> dict:
    beneficiary = get_owned_beneficiary(session, current_user.id, beneficiary_id)
    if beneficiary is None:
        raise HTTPException(status_code=404, detail="Beneficiary not found.")
    beneficiary = update_beneficiary(session, beneficiary, payload.model_dump(exclude_unset=True))
    session.commit()
    return to_public_beneficiary(beneficiary)


@router.delete("/{beneficiary_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_beneficiary(
    beneficiary_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db)],
) -> Response:
    beneficiary = get_owned_beneficiary(session, current_user.id, beneficiary_id)
    if beneficiary is None:
        raise HTTPException(status_code=404, detail="Beneficiary not found.")
    session.delete(beneficiary)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
