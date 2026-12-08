"""Authenticated ledger history, payout status, and wallet reconciliation."""

from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.disbursement import Disbursement
from app.models.user import User
from app.routes.dependencies import get_current_user
from app.schemas.ledger import (
    AccountStatementResponse,
    DisbursementResponse,
    LedgerReconciliationResponse,
    TransactionHistoryItemResponse,
    LedgerTransactionResponse,
    TransactionReceiptResponse,
)
from app.services.ledger import LedgerError, reconcile_wallet
from app.services.disbursement_retries import (
    DisbursementRetryError,
    retry_failed_disbursement,
)
from app.services.transaction_history import account_statement, get_owned_transaction, list_transaction_history
from app.services.transaction_records import get_owned_transaction_record, list_transaction_records

router = APIRouter(tags=["ledger"])


@router.get("/transactions", response_model=list[TransactionHistoryItemResponse])
def read_transaction_history(
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db)],
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=10_000),
    start_date: date | None = Query(default=None),
    end_date: date | None = Query(default=None),
    transaction_type: str | None = Query(default=None, min_length=1, max_length=40),
    status: Literal["pending", "posted", "success", "failed"] | None = Query(default=None),
) -> list[TransactionHistoryItemResponse]:
    _validate_date_range(start_date, end_date)
    return list_transaction_records(
        session, current_user.id, limit=limit, offset=offset, start_date=start_date, end_date=end_date,
        transaction_type=transaction_type, status=status,
    )


@router.get("/transactions/{source_type}/{transaction_id:uuid}", response_model=TransactionHistoryItemResponse)
def read_transaction_record(
    source_type: Literal["ledger", "payment", "disbursement"],
    transaction_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db)],
) -> TransactionHistoryItemResponse:
    record = get_owned_transaction_record(session, current_user.id, source_type, transaction_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Transaction not found.")
    return TransactionHistoryItemResponse(**record)


@router.get("/transactions/{source_type}/{transaction_id:uuid}/receipt", response_model=TransactionReceiptResponse)
def read_unified_transaction_receipt(
    source_type: Literal["ledger", "payment", "disbursement"],
    transaction_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db)],
) -> TransactionReceiptResponse:
    record = get_owned_transaction_record(session, current_user.id, source_type, transaction_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Transaction not found.")
    return TransactionReceiptResponse(
        receipt_id=f"PS-{source_type}-{transaction_id}", transaction_id=transaction_id,
        source_type=source_type, status=record["status"], transaction_type=record["transaction_type"],
        amount_kobo=record["amount_kobo"], currency="NGN", description=record["description"],
        reference=record["reference"], issued_at=record["created_at"], entries=record["entries"],
    )


@router.get("/ledger/transactions", response_model=list[LedgerTransactionResponse])
def read_ledger_transactions(
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db)],
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=10_000),
    start_date: date | None = Query(default=None),
    end_date: date | None = Query(default=None),
    transaction_type: str | None = Query(default=None, min_length=1, max_length=40),
    status: Literal["posted", "failed"] | None = Query(default=None),
) -> list[LedgerTransactionResponse]:
    _validate_date_range(start_date, end_date)
    return list_transaction_history(
        session, current_user.id, limit=limit, offset=offset, start_date=start_date,
        end_date=end_date, transaction_type=transaction_type, status=status,
    )


@router.get("/ledger/transactions/{transaction_id:uuid}", response_model=LedgerTransactionResponse)
def read_ledger_transaction(
    transaction_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db)],
) -> LedgerTransactionResponse:
    transaction = get_owned_transaction(session, current_user.id, transaction_id)
    if transaction is None:
        raise HTTPException(status_code=404, detail="Transaction not found.")
    return transaction


@router.get("/ledger/transactions/{transaction_id:uuid}/receipt", response_model=TransactionReceiptResponse)
def read_transaction_receipt(
    transaction_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db)],
) -> TransactionReceiptResponse:
    transaction = get_owned_transaction(session, current_user.id, transaction_id)
    if transaction is None:
        raise HTTPException(status_code=404, detail="Transaction not found.")
    return TransactionReceiptResponse(
        receipt_id=f"PS-{transaction.id}", transaction_id=transaction.id,
        source_type="ledger",
        status=transaction.status,
        transaction_type=transaction.transaction_type, amount_kobo=transaction.amount_kobo,
        description=transaction.description, reference=transaction.reference,
        issued_at=transaction.created_at, entries=transaction.entries,
    )


@router.get("/statements", response_model=AccountStatementResponse)
@router.get("/ledger/statement", response_model=AccountStatementResponse, include_in_schema=False)
def read_account_statement(
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db)],
    start_date: date = Query(...),
    end_date: date = Query(...),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=10_000),
) -> AccountStatementResponse:
    _validate_date_range(start_date, end_date, require_range=True)
    return AccountStatementResponse(**account_statement(
        session, current_user.id, start_date=start_date, end_date=end_date, limit=limit, offset=offset,
    ))


def _validate_date_range(start_date: date | None, end_date: date | None, *, require_range: bool = False) -> None:
    if require_range and (start_date is None or end_date is None):
        raise HTTPException(status_code=422, detail="Both start_date and end_date are required.")
    if end_date is not None and end_date.year == 9999:
        raise HTTPException(status_code=422, detail="end_date is outside the supported range.")
    if start_date is not None and end_date is not None:
        days = (end_date - start_date).days
        if days < 0 or days > 366:
            raise HTTPException(status_code=422, detail="Date range must be ordered and no longer than 367 calendar days.")


@router.get("/ledger/reconciliation", response_model=LedgerReconciliationResponse)
def read_wallet_reconciliation(
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db)],
) -> LedgerReconciliationResponse:
    try:
        result = reconcile_wallet(session, current_user.id)
    except LedgerError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return LedgerReconciliationResponse(**result.__dict__)


@router.get("/disbursements", response_model=list[DisbursementResponse])
def read_my_disbursements(
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db)],
    limit: int = Query(default=100, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=10_000),
) -> list[DisbursementResponse]:
    return list(
        session.scalars(
            select(Disbursement)
            .where(Disbursement.user_id == current_user.id)
            .order_by(Disbursement.created_at.desc(), Disbursement.id.desc())
            .limit(limit)
            .offset(offset)
        )
    )


@router.post(
    "/disbursements/{disbursement_id:uuid}/retry",
    response_model=DisbursementResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def retry_my_failed_disbursement(
    disbursement_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db)],
) -> DisbursementResponse:
    try:
        retry = retry_failed_disbursement(
            session, user_id=current_user.id, disbursement_id=disbursement_id
        )
        session.commit()
        session.refresh(retry)
        return retry
    except DisbursementRetryError as exc:
        session.rollback()
        raise HTTPException(
            status_code=exc.http_status,
            detail={"code": exc.code, "message": exc.message},
        ) from exc
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(
            status_code=409,
            detail={"code": "disbursement_already_retried", "message": "This disbursement already has a retry."},
        ) from exc
