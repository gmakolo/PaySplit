"""Paystack Test Mode checkout, dedicated account, and webhook endpoints."""

from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
from typing import Annotated
from urllib.parse import quote
from uuid import UUID, uuid4

from cryptography.fernet import Fernet, InvalidToken
from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import get_beneficiary_encryption_key, get_paystack_settings
from app.database import get_db
from app.models.paystack_account import PaystackAccount
from app.models.payment import Payment
from app.models.user import User
from app.models.wallet import Wallet
from app.routes.dependencies import get_current_user
from app.schemas.payments import DedicatedAccountRequest, DedicatedAccountResponse, PaymentInitializeRequest, PaymentResponse
from app.services.kyc import is_eligible_for_dedicated_account
from app.services.ledger import record_failed_transaction
from app.services.notifications import create_notification
from app.services.payment_processing import (
    PaymentProcessingError,
    account_owner_for_customer,
    apply_verified_transaction,
    find_payment_by_reference,
    refresh_payment,
)
from app.services.paystack import PaystackClient, PaystackError

router = APIRouter(prefix="/payments", tags=["payments"])
webhook_router = APIRouter(prefix="/webhooks", tags=["webhooks"])
PAYMENT_INITIALIZATION_LEASE_SECONDS = 30


def _payment_response(payment: Payment) -> PaymentResponse:
    return PaymentResponse(
        id=payment.id,
        amount_kobo=payment.amount_kobo,
        currency=payment.currency,
        status=payment.status,
        payment_type=payment.payment_type,
        provider_reference=payment.provider_reference,
        authorization_url=payment.authorization_url,
        created_at=payment.created_at,
        paid_at=payment.paid_at,
    )


def _map_processing_error(exc: PaymentProcessingError) -> None:
    raise HTTPException(
        status_code=exc.http_status,
        detail={"code": exc.code, "message": exc.message},
    ) from exc


def _map_provider_error(exc: PaystackError) -> None:
    raise HTTPException(
        status_code=503 if exc.retryable else 502,
        detail={"code": "paystack_unavailable" if exc.retryable else "paystack_rejected", "message": str(exc)},
    ) from exc


def _new_client() -> PaystackClient:
    try:
        return PaystackClient()
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail="Paystack Test Mode is not configured.") from exc


def _account_fernet() -> Fernet:
    try:
        return Fernet(get_beneficiary_encryption_key().encode("ascii"))
    except (RuntimeError, UnicodeEncodeError, ValueError) as exc:
        raise HTTPException(status_code=503, detail="Collection-account encryption is not configured.") from exc


def _account_response(account: PaystackAccount) -> DedicatedAccountResponse:
    try:
        number = _account_fernet().decrypt(account.account_number_ciphertext).decode("ascii")
    except (InvalidToken, UnicodeDecodeError) as exc:
        raise HTTPException(status_code=503, detail="Collection-account data cannot be decrypted.") from exc
    return DedicatedAccountResponse(
        account_name=account.account_name,
        account_number=number,
        bank_name=account.bank_name,
        currency=account.currency,
    )


@router.post("/initialize", response_model=PaymentResponse, status_code=201)
async def initialize_payment(
    payload: PaymentInitializeRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db)],
) -> PaymentResponse:
    client = _new_client()
    if session.get(Wallet, current_user.id) is None:
        raise HTTPException(status_code=404, detail="Wallet not found.")
    payment = session.scalar(
        select(Payment).where(
            Payment.user_id == current_user.id,
            Payment.idempotency_key == payload.idempotency_key,
        ).with_for_update()
    )
    is_new = payment is None
    if payment is not None:
        if payment.amount_kobo != payload.amount_kobo or payment.payment_type != "checkout":
            raise HTTPException(status_code=409, detail="Idempotency key was already used for another payment.")
        if payment.authorization_url or payment.status != "pending":
            return _payment_response(payment)
        now = datetime.now(timezone.utc)
        lease_until = payment.initialization_lease_until
        if lease_until is not None and lease_until.tzinfo is None:
            lease_until = lease_until.replace(tzinfo=timezone.utc)
        if lease_until is not None and lease_until > now:
            raise HTTPException(status_code=409, detail="Payment initialization is already in progress; retry shortly.")
        payment.initialization_lease_until = now + timedelta(seconds=PAYMENT_INITIALIZATION_LEASE_SECONDS)
        session.commit()
    else:
        payment = Payment(
            user_id=current_user.id,
            idempotency_key=payload.idempotency_key,
            provider_reference=f"ps_{uuid4().hex}",
            amount_kobo=payload.amount_kobo,
            payment_type="checkout",
            status="pending",
            initialization_lease_until=datetime.now(timezone.utc) + timedelta(seconds=PAYMENT_INITIALIZATION_LEASE_SECONDS),
        )
        session.add(payment)
        try:
            session.commit()  # Persist the idempotency record before making an external request.
            session.refresh(payment)
        except IntegrityError as exc:
            session.rollback()
            raise HTTPException(status_code=409, detail="Idempotency key is already in use; retry the request.") from exc

    if not is_new:
        try:
            verified = await client.verify(payment.provider_reference)
            apply_verified_transaction(session, payment, verified)
            payment.initialization_lease_until = None
            session.commit()
            return _payment_response(payment)
        except PaystackError as exc:
            if not exc.not_found:
                _map_provider_error(exc)
        except PaymentProcessingError as exc:
            session.rollback()
            _map_processing_error(exc)

    try:
        data = await client.initialize(
            email=current_user.email,
            amount_kobo=payment.amount_kobo,
            reference=payment.provider_reference,
        )
        payment.authorization_url = data["authorization_url"]
        payment.access_code = data["access_code"]
        payment.initialization_lease_until = None
        session.commit()
        session.refresh(payment)
        return _payment_response(payment)
    except PaystackError as exc:
        if not exc.retryable:
            payment.status = "failed"
            payment.initialization_lease_until = None
            record_failed_transaction(
                session,
                user_id=payment.user_id,
                idempotency_key=f"paystack-failed:{payment.provider_reference}",
                transaction_type="payment_funding_failed",
                amount_kobo=payment.amount_kobo,
                description="Paystack rejected wallet funding initialization; no funds posted",
                reference=payment.provider_reference,
            )
            create_notification(
                session,
                user_id=payment.user_id,
                idempotency_key=f"payment-failed:{payment.provider_reference}",
                notification_type="transaction_failed",
                title="Transaction failed",
                message="Your wallet funding transaction was not completed.",
                resource_type="payment",
                resource_id=payment.id,
                details={"amount_kobo": payment.amount_kobo, "currency": "NGN"},
            )
            session.commit()
        else:
            session.rollback()  # Keep the previously committed pending record for safe retry/verification.
        _map_provider_error(exc)


@router.get("/{payment_id:uuid}", response_model=PaymentResponse)
async def verify_payment(
    payment_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db)],
) -> PaymentResponse:
    payment = session.scalar(
        select(Payment).where(Payment.id == payment_id, Payment.user_id == current_user.id)
    )
    if payment is None:
        raise HTTPException(status_code=404, detail="Payment not found.")
    if payment.status != "success":
        try:
            await refresh_payment(session, payment, _new_client())
            session.commit()
        except PaymentProcessingError as exc:
            session.rollback()
            _map_processing_error(exc)
    return _payment_response(payment)


@router.post("/dedicated-account", response_model=DedicatedAccountResponse)
async def create_or_read_dedicated_account(
    payload: DedicatedAccountRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db)],
) -> DedicatedAccountResponse:
    # Serialize provisioning for this user so overlapping requests do not
    # create multiple provider-side accounts before the local unique insert.
    session.scalar(select(User).where(User.id == current_user.id).with_for_update())
    existing = session.get(PaystackAccount, current_user.id)
    if existing:
        return _account_response(existing)
    # Paystack requires identity validation before DVA creation for financial-services
    # businesses. Sandbox KYC results do not satisfy this requirement.
    if not is_eligible_for_dedicated_account(session, current_user):
        raise HTTPException(
            status_code=403,
            detail="A successful live identity verification is required before requesting a collection account.",
        )
    fernet = _account_fernet()
    client = _new_client()
    try:
        try:
            customer = await client.fetch_customer(email=current_user.email)
        except PaystackError as exc:
            if not exc.not_found:
                raise
            customer = await client.create_customer(email=current_user.email)
        account = customer.get("dedicated_account")
        if account is None:
            account = await client.create_dedicated_account(customer_code=customer["customer_code"])
        else:
            account = client.validate_dedicated_account(account)
    except PaystackError as exc:
        _map_provider_error(exc)
    record = PaystackAccount(
        user_id=current_user.id,
        customer_code=customer["customer_code"],
        dedicated_account_id=account["id"],
        account_number_ciphertext=fernet.encrypt(account["account_number"].encode("ascii")),
        account_name=account["account_name"],
        bank_name=account["bank"]["name"],
        bank_slug=account["bank"]["slug"],
        currency=account["currency"],
    )
    session.add(record)
    try:
        session.commit()
        session.refresh(record)
    except IntegrityError:
        session.rollback()
        record = session.get(PaystackAccount, current_user.id)
        if record is None:
            raise HTTPException(status_code=409, detail="Collection account creation conflicted; retry safely.")
    return _account_response(record)


@router.get("/dedicated-account", response_model=DedicatedAccountResponse)
def read_dedicated_account(
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db)],
) -> DedicatedAccountResponse:
    record = session.get(PaystackAccount, current_user.id)
    if record is None:
        raise HTTPException(status_code=404, detail="No Paystack collection account is assigned.")
    return _account_response(record)


def verify_paystack_signature(raw_body: bytes, *, timestamped_signature: str | None, legacy_signature: str | None) -> bool:
    try:
        _, secret_key, signing_secret = get_paystack_settings()
    except RuntimeError:
        return False
    if timestamped_signature:
        if not signing_secret:
            return False
        fields: dict[str, list[str]] = {}
        for part in timestamped_signature.split(","):
            key, separator, value = part.strip().partition("=")
            if separator:
                fields.setdefault(key, []).append(value)
        timestamps = fields.get("t", [])
        if len(timestamps) != 1 or not timestamps[0].isdigit():
            return False
        timestamp = int(timestamps[0])
        if abs(int(datetime.now(timezone.utc).timestamp()) - timestamp) > 300:
            return False
        expected = hmac.new(signing_secret.encode(), str(timestamp).encode() + b"." + raw_body, hashlib.sha512).hexdigest()
        matched = False
        for version in fields.get("v1", []):
            _key_id, separator, signature = version.partition(":")
            if separator and len(signature) == 128:
                matched |= hmac.compare_digest(expected, signature)
        return matched
    if legacy_signature:
        expected = hmac.new(secret_key.encode(), raw_body, hashlib.sha512).hexdigest()
        return len(legacy_signature) == 128 and hmac.compare_digest(expected, legacy_signature)
    return False


@webhook_router.post("/paystack", status_code=200)
async def receive_paystack_webhook(
    request: Request,
    session: Annotated[Session, Depends(get_db)],
    paystack_signature: Annotated[str | None, Header(alias="Paystack-Signature")] = None,
    legacy_signature: Annotated[str | None, Header(alias="X-Paystack-Signature")] = None,
) -> Response:
    raw_body = await request.body()
    if not verify_paystack_signature(raw_body, timestamped_signature=paystack_signature, legacy_signature=legacy_signature):
        raise HTTPException(status_code=401, detail="Invalid Paystack webhook signature.")
    try:
        event = json.loads(raw_body)
    except (ValueError, UnicodeDecodeError) as exc:
        raise HTTPException(status_code=400, detail="Invalid webhook payload.") from exc
    if not isinstance(event, dict) or event.get("event") not in {"charge.success", "charge.failed"}:
        return Response(status_code=200)
    event_data = event.get("data")
    reference = event_data.get("reference") if isinstance(event_data, dict) else None
    if not isinstance(reference, str) or not reference or len(reference) > 100:
        raise HTTPException(status_code=400, detail="Invalid payment reference in webhook.")

    client = _new_client()
    try:
        verified = await client.verify(quote(reference, safe=""))
        payment = find_payment_by_reference(session, reference)
        if payment is None:
            if event.get("event") != "charge.success":
                return Response(status_code=200)
            customer = verified.get("customer")
            customer_code = customer.get("customer_code") if isinstance(customer, dict) else None
            user_id = account_owner_for_customer(session, customer_code) if isinstance(customer_code, str) else None
            # Ignore valid Paystack events that do not belong to a known PaySplit DVA.
            if user_id is None:
                return Response(status_code=200)
            if (
                verified.get("domain") != "test"
                or verified.get("currency") != "NGN"
                or type(verified.get("amount")) is not int
                or verified["amount"] <= 0
            ):
                raise HTTPException(status_code=422, detail="Verified collection payment is invalid.")
            payment = Payment(
                user_id=user_id,
                provider_reference=reference,
                provider_transaction_id=(
                    str(verified["id"])
                    if type(verified.get("id")) is int and verified["id"] >= 0
                    else None
                ),
                amount_kobo=verified["amount"],
                currency="NGN",
                payment_type="dedicated_account",
                status="pending",
            )
            session.add(payment)
            session.flush()
        apply_verified_transaction(session, payment, verified)
        session.commit()
    except PaystackError as exc:
        session.rollback()
        _map_provider_error(exc)
    except PaymentProcessingError as exc:
        session.rollback()
        _map_processing_error(exc)
    except IntegrityError:
        session.rollback()  # Another webhook/retry inserted this provider reference first.
        return Response(status_code=200)
    return Response(status_code=200)
