"""Read-only financial history and reconciliation response schemas."""

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class LedgerEntryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    account_code: str
    side: Literal["debit", "credit"]
    amount_kobo: int


class LedgerTransactionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    idempotency_key: str
    transaction_type: str
    status: Literal["posted", "failed"]
    amount_kobo: int
    debit_total_kobo: int
    credit_total_kobo: int
    description: str
    reference: str | None
    created_at: datetime
    entries: list[LedgerEntryResponse]


class LedgerReconciliationResponse(BaseModel):
    wallet_balance_kobo: int
    ledger_balance_kobo: int
    difference_kobo: int
    unbalanced_transactions: int
    reconciled: bool


class DisbursementResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    allocation_breakdown_id: UUID
    idempotency_key: str
    provider_reference: str | None
    amount_kobo: int
    status: Literal["pending", "succeeded", "failed"]
    failure_code: str | None
    created_at: datetime
    completed_at: datetime | None


class TransactionReceiptResponse(BaseModel):
    receipt_id: str
    transaction_id: UUID
    source_type: Literal["ledger", "payment", "disbursement"]
    status: Literal["pending", "posted", "success", "failed"]
    transaction_type: str
    amount_kobo: int
    currency: Literal["NGN"] = "NGN"
    description: str
    reference: str | None
    issued_at: datetime
    entries: list[LedgerEntryResponse]


class TransactionHistoryItemResponse(BaseModel):
    id: UUID
    source_type: Literal["ledger", "payment", "disbursement"]
    transaction_type: str
    status: Literal["pending", "posted", "success", "failed"]
    amount_kobo: int
    currency: Literal["NGN"]
    description: str
    reference: str | None
    created_at: datetime
    entries: list[LedgerEntryResponse]


class AccountStatementResponse(BaseModel):
    start_date: date
    end_date: date
    opening_balance_kobo: int
    closing_balance_kobo: int
    total_credits_kobo: int
    total_debits_kobo: int
    transactions: list[LedgerTransactionResponse]
    limit: int
    offset: int
