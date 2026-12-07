"""Salary-cycle schedule and execution status schemas."""

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class SalaryScheduleUpsert(BaseModel):
    frequency: Literal["monthly", "weekly", "biweekly"]
    day_of_month: int | None = Field(default=None, ge=1, le=31)
    day_of_week: int | None = Field(default=None, ge=0, le=6, description="Monday=0 through Sunday=6")
    anchor_date: date | None = None
    local_time: str = Field(default="09:00", pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    timezone_name: str = Field(default="Africa/Lagos", min_length=1, max_length=64)
    is_enabled: bool = True

    @model_validator(mode="after")
    def validate_frequency_fields(self):
        if self.frequency == "monthly":
            if self.day_of_month is None or self.day_of_week is not None or self.anchor_date is not None:
                raise ValueError("Monthly schedules require day_of_month only.")
        else:
            if self.day_of_week is None or self.day_of_month is not None:
                raise ValueError("Weekly and biweekly schedules require day_of_week only.")
            if self.frequency == "biweekly" and self.anchor_date is None:
                raise ValueError("Biweekly schedules require an anchor_date.")
            if self.frequency == "weekly" and self.anchor_date is not None:
                raise ValueError("Weekly schedules do not use anchor_date.")
        return self


class SalaryScheduleResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    frequency: Literal["monthly", "weekly", "biweekly"]
    day_of_month: int | None
    day_of_week: int | None
    anchor_date: date | None
    local_time: str
    timezone: str
    is_enabled: bool
    next_run_at: datetime
    created_at: datetime
    updated_at: datetime


class ScheduleExecutionAttemptResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    attempt_number: int
    trigger_source: Literal["manual", "scheduler", "retry", "provider"]
    status: str
    failure_code: str | None
    started_at: datetime
    finished_at: datetime | None


class ScheduleExecutionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    schedule_id: UUID
    period_key: str
    idempotency_key: str
    status: str
    attempt_count: int
    allocation_cycle_id: UUID | None
    last_error_code: str | None
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None
    attempts: list[ScheduleExecutionAttemptResponse] = Field(default_factory=list)
