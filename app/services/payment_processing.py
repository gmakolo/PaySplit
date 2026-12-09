"""Payment state validation and exactly-once wallet crediting."""

from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import demo_sandbox_payouts_enabled
from app.models.paystack_account import PaystackAccount
from app.models.payment import Payment
from app.models.wallet import Wallet
from app.services.ledger import post_transaction, record_failed_transaction
from app.services.notifications import create_notification
from app.services.paystack import PaystackError
from app.services.allocation_engine import MAX_MONEY_KOBO


class PaymentProcessingError(ValueError):
    def __init__(self, code: str, message: str, *, http_status: int = 422):
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status


def apply_verified_transaction(session: Session, payment: Payment, data: dict) -> Payment:
    """Validate Paystack's server response and credit no more than once."""
    # Serialize concurrent webhook/client verification attempts for one payment.
    locked = session.scalar(
        select(Payment)
        .where(Payment.id == payment.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked is not None:
        payment = locked
    if (
        data.get("domain") != "test"
        or data.get("reference") != payment.provider_reference
        or data.get("currency") != "NGN"
        or data.get("amount") != payment.amount_kobo
        or type(data.get("amount")) is not int
        or data.get("amount", 0) > MAX_MONEY_KOBO
    ):
        raise PaymentProcessingError("payment_mismatch", "Verified payment details did not match the expected payment.")

    provider_status = data.get("status")
    if provider_status == "success":
        if payment.status != "success":
            wallet = session.scalar(select(Wallet).where(Wallet.user_id == payment.user_id).with_for_update())
            if wallet is None:
                raise PaymentProcessingError("wallet_not_found", "Wallet not found.", http_status=404)
            if wallet.balance_kobo + payment.amount_kobo > MAX_MONEY_KOBO:
                raise PaymentProcessingError("wallet_balance_overflow", "Wallet balance would exceed its supported range.", http_status=409)
            _journal, created = post_transaction(
                session,
                user_id=payment.user_id,
                idempotency_key=f"paystack-funding:{payment.provider_reference}",
                transaction_type="salary_funding" if payment.payment_type == "dedicated_account" else "payment_funding",
                amount_kobo=payment.amount_kobo,
                debit_account="paystack_clearing",
                credit_account="user_wallet",
                description="Verified Paystack wallet funding",
                reference=payment.provider_reference,
            )
            if created:
                wallet.balance_kobo += payment.amount_kobo
            payment.status = "success"
            payment.paid_at = datetime.now(timezone.utc)
            transaction_id = data.get("id")
            if type(transaction_id) is int and transaction_id >= 0:
                payment.provider_transaction_id = str(transaction_id)
            create_notification(
                session,
                user_id=payment.user_id,
                idempotency_key=f"payment-success:{payment.provider_reference}",
                notification_type="transaction_succeeded",
                title="Transaction successful",
                message="Your wallet funding transaction was confirmed.",
                resource_type="payment",
                resource_id=payment.id,
                details={"amount_kobo": payment.amount_kobo, "currency": "NGN"},
            )
            if payment.payment_type == "dedicated_account" or demo_sandbox_payouts_enabled():
                # Dedicated-account deposits are salary. In the explicit Test Mode
                # demo, a verified checkout payment stands in for a salary deposit.
                payment.salary_allocation_available = True
                create_notification(
                    session,
                    user_id=payment.user_id,
                    idempotency_key=f"salary-received:{payment.provider_reference}",
                    notification_type="salary_received",
                    title="Salary received",
                    message="Your salary funding was verified and added to your wallet.",
                    resource_type="payment",
                    resource_id=payment.id,
                    details={"amount_kobo": payment.amount_kobo, "currency": "NGN"},
                )
    elif provider_status in {"pending", "ongoing", "processing", "queued"}:
        if payment.status != "success":
            payment.status = "pending"
    elif provider_status in {"failed", "abandoned", "reversed"}:
        if payment.status != "success":
            record_failed_transaction(
                session,
                user_id=payment.user_id,
                idempotency_key=f"paystack-failed:{payment.provider_reference}",
                transaction_type="payment_funding_failed",
                amount_kobo=payment.amount_kobo,
                description="Paystack wallet funding did not succeed; no funds posted",
                reference=payment.provider_reference,
            )
            payment.status = "failed"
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
    else:
        raise PaymentProcessingError("invalid_provider_status", "Paystack returned an unsupported transaction status.")
    session.flush()
    return payment


def find_payment_by_reference(session: Session, reference: str) -> Payment | None:
    return session.scalar(select(Payment).where(Payment.provider_reference == reference))


def account_owner_for_customer(session: Session, customer_code: str) -> UUID | None:
    account = session.scalar(select(PaystackAccount).where(PaystackAccount.customer_code == customer_code))
    return account.user_id if account else None


async def refresh_payment(session: Session, payment: Payment, client) -> Payment:
    try:
        verified = await client.verify(payment.provider_reference)
    except PaystackError as exc:
        if exc.not_found:
            raise PaymentProcessingError("provider_reference_not_found", "Paystack has not found this payment yet.", http_status=409) from exc
        raise PaymentProcessingError(
            "provider_unavailable", "Paystack verification is temporarily unavailable; retry safely.", http_status=503
        ) from exc
    try:
        return apply_verified_transaction(session, payment, verified)
    except PaymentProcessingError:
        raise
