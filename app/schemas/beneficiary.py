"""Input and masked output schemas for beneficiary management."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.utils.nuban import is_valid_nuban


class BeneficiaryCreate(BaseModel):
    account_name: str = Field(min_length=2, max_length=100)
    bank_code: str = Field(pattern=r"^(?:\d{3}|\d{5})$")
    account_number: str = Field(pattern=r"^\d{10}$")

    @field_validator("account_name")
    @classmethod
    def normalize_account_name(cls, value: str) -> str:
        value = value.strip()
        if len(value) < 2:
            raise ValueError("Account name must contain at least two characters.")
        return value

    @model_validator(mode="after")
    def check_nuban(self):
        if not is_valid_nuban(self.bank_code, self.account_number):
            raise ValueError("Account number does not match the NUBAN check digit for this bank code.")
        return self


class BeneficiaryUpdate(BaseModel):
    account_name: str | None = Field(default=None, min_length=2, max_length=100)
    bank_code: str | None = Field(default=None, pattern=r"^(?:\d{3}|\d{5})$")
    account_number: str | None = Field(default=None, pattern=r"^\d{10}$")

    @field_validator("account_name")
    @classmethod
    def normalize_account_name(cls, value: str | None) -> str | None:
        if value is None:
            return value
        value = value.strip()
        if len(value) < 2:
            raise ValueError("Account name must contain at least two characters.")
        return value

    @model_validator(mode="after")
    def require_changes(self):
        if not self.model_fields_set:
            raise ValueError("At least one beneficiary field must be provided.")
        if any(getattr(self, field) is None for field in self.model_fields_set):
            raise ValueError("Beneficiary fields cannot be null.")
        return self


class BeneficiaryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    account_name: str
    bank_code: str
    account_number_masked: str
    created_at: datetime
    updated_at: datetime
