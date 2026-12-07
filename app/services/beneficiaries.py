"""Encrypted beneficiary account operations."""

from uuid import UUID

from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_beneficiary_encryption_key
from app.models.beneficiary import Beneficiary
from app.utils.nuban import is_valid_nuban


def _fernet() -> Fernet:
    try:
        return Fernet(get_beneficiary_encryption_key().encode("ascii"))
    except (RuntimeError, UnicodeEncodeError, ValueError) as exc:
        raise HTTPException(
            status_code=503,
            detail="Beneficiary encryption is not configured.",
        ) from exc


def _decrypt_account_number(beneficiary: Beneficiary) -> str:
    try:
        return _fernet().decrypt(beneficiary.account_number_ciphertext).decode("ascii")
    except (InvalidToken, UnicodeDecodeError) as exc:
        raise HTTPException(
            status_code=503,
            detail="Beneficiary account data cannot be decrypted.",
        ) from exc


def to_public_beneficiary(beneficiary: Beneficiary) -> dict:
    account_number = _decrypt_account_number(beneficiary)
    return {
        "id": beneficiary.id,
        "account_name": beneficiary.account_name,
        "bank_code": beneficiary.bank_code,
        "account_number_masked": "******" + account_number[-4:],
        "created_at": beneficiary.created_at,
        "updated_at": beneficiary.updated_at,
    }


def list_beneficiaries(session: Session, user_id: UUID) -> list[Beneficiary]:
    return list(
        session.scalars(
            select(Beneficiary)
            .where(Beneficiary.user_id == user_id)
            .order_by(Beneficiary.created_at.desc())
        )
    )


def get_owned_beneficiary(
    session: Session, user_id: UUID, beneficiary_id: UUID
) -> Beneficiary | None:
    return session.scalar(
        select(Beneficiary).where(
            Beneficiary.id == beneficiary_id,
            Beneficiary.user_id == user_id,
        )
    )


def create_beneficiary(
    session: Session,
    *,
    user_id: UUID,
    account_name: str,
    bank_code: str,
    account_number: str,
) -> Beneficiary:
    beneficiary = Beneficiary(
        user_id=user_id,
        account_name=account_name,
        bank_code=bank_code,
        account_number_ciphertext=_fernet().encrypt(account_number.encode("ascii")),
    )
    session.add(beneficiary)
    session.flush()
    session.refresh(beneficiary)
    return beneficiary


def update_beneficiary(
    session: Session, beneficiary: Beneficiary, changes: dict
) -> Beneficiary:
    account_number = _decrypt_account_number(beneficiary)
    bank_code = changes.get("bank_code", beneficiary.bank_code)
    account_number = changes.get("account_number", account_number)
    if not is_valid_nuban(bank_code, account_number):
        raise HTTPException(
            status_code=422,
            detail="Account number does not match the NUBAN check digit for this bank code.",
        )

    if "account_name" in changes:
        beneficiary.account_name = changes["account_name"]
    beneficiary.bank_code = bank_code
    if "bank_code" in changes or "account_number" in changes:
        beneficiary.account_number_ciphertext = _fernet().encrypt(account_number.encode("ascii"))
    session.flush()
    session.refresh(beneficiary)
    return beneficiary
