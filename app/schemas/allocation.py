"""Pydantic schemas for allocation rules and salary-cycle results."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.services.allocation_engine import MAX_MONEY_KOBO


class AllocationRuleCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    destination_name: str = Field(min_length=1, max_length=100)
    beneficiary_id: UUID | None = None
    rule_type: Literal["fixed", "percentage"]
    fixed_amount_kobo: int | None = Field(default=None, strict=True, gt=0, le=MAX_MONEY_KOBO)
    percentage_bps: int | None = Field(default=None, strict=True, ge=1, le=10_000)
    priority: int = Field(default=0, strict=True, ge=0, le=1_000_000)
    is_enabled: bool = True

    @field_validator("name", "destination_name")
    @classmethod
    def strip_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Value cannot be empty.")
        return value

    @model_validator(mode="after")
    def check_amount_matches_type(self):
        if self.rule_type == "fixed":
            valid = self.fixed_amount_kobo is not None and self.percentage_bps is None
        else:
            valid = self.percentage_bps is not None and self.fixed_amount_kobo is None
        if not valid:
            raise ValueError("Provide only the amount field required by the selected rule type.")
        return self


class AllocationRuleUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    destination_name: str | None = Field(default=None, min_length=1, max_length=100)
    beneficiary_id: UUID | None = None
    rule_type: Literal["fixed", "percentage"] | None = None
    fixed_amount_kobo: int | None = Field(default=None, strict=True, gt=0, le=MAX_MONEY_KOBO)
    percentage_bps: int | None = Field(default=None, strict=True, ge=1, le=10_000)
    priority: int | None = Field(default=None, strict=True, ge=0, le=1_000_000)
    is_enabled: bool | None = None

    @field_validator("name", "destination_name")
    @classmethod
    def strip_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("Value cannot be empty.")
        return value

    @model_validator(mode="after")
    def require_nonempty_patch(self):
        if not self.model_fields_set:
            raise ValueError("At least one allocation rule field must be provided.")
        # Null is accepted only for amount fields to clear the previous type's value.
        null_fields = {
            field for field in self.model_fields_set
            if getattr(self, field) is None and field not in {"fixed_amount_kobo", "percentage_bps"}
        }
        if null_fields:
            raise ValueError("Allocation rule fields cannot be null.")
        return self


class AllocationRuleResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    destination_name: str
    beneficiary_id: UUID | None
    rule_type: Literal["fixed", "percentage"]
    fixed_amount_kobo: int | None
    percentage_bps: int | None
    priority: int
    is_enabled: bool
    created_at: datetime
    updated_at: datetime


class AllocationSimulationRequest(BaseModel):
    salary_kobo: int = Field(strict=True, gt=0, le=MAX_MONEY_KOBO)


class AllocationSimulationLineResponse(BaseModel):
    allocation_rule_id: UUID
    rule_name: str
    destination_name: str
    rule_type: Literal["fixed", "percentage"]
    amount_kobo: int
    priority: int


class AllocationSimulationResponse(BaseModel):
    salary_kobo: int
    allocated_kobo: int
    unallocated_kobo: int
    breakdown: list[AllocationSimulationLineResponse]


class AllocationBreakdownResponse(BaseModel):
    id: UUID
    allocation_rule_id: UUID | None
    rule_name: str
    destination_name: str
    rule_type: Literal["fixed", "percentage"]
    amount_kobo: int
    position: int


class SalaryCycleResponse(BaseModel):
    id: UUID
    cycle_reference: str
    salary_kobo: int
    allocated_kobo: int
    unallocated_kobo: int
    wallet_balance_after_kobo: int
    created_at: datetime
    breakdown: list[AllocationBreakdownResponse]
