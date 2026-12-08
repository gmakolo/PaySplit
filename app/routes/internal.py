"""Protected operational endpoints intended for trusted cron triggers."""

import hmac
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException

from app.config import get_scheduler_trigger_token
from app.scheduler import run_scheduler_once

router = APIRouter(prefix="/internal", tags=["internal operations"])


def validate_scheduler_token(supplied_token: str | None) -> None:
    """Reject missing configuration and invalid cron credentials."""
    try:
        expected_token = get_scheduler_trigger_token()
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail="Scheduler trigger is not configured.") from exc
    if supplied_token is None or not hmac.compare_digest(expected_token, supplied_token):
        raise HTTPException(status_code=401, detail="Invalid scheduler token.")


@router.post("/run-scheduler", status_code=200)
async def trigger_scheduler(
    supplied_token: Annotated[str | None, Header(alias="X-Scheduler-Token")] = None,
) -> dict[str, int]:
    """Run one durable scheduler pass; intended for an external cron service."""
    validate_scheduler_token(supplied_token)
    return await run_scheduler_once()
