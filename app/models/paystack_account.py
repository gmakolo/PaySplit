"""User's Paystack test-mode dedicated collection-account details."""

import uuid
from datetime import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, LargeBinary, String, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class PaystackAccount(Base):
    __tablename__ = "paystack_accounts"

    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    customer_code: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    dedicated_account_id: Mapped[int] = mapped_column(BigInteger, nullable=False, unique=True)
    account_number_ciphertext: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    account_name: Mapped[str] = mapped_column(String(150), nullable=False)
    bank_name: Mapped[str] = mapped_column(String(100), nullable=False)
    bank_slug: Mapped[str] = mapped_column(String(50), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
