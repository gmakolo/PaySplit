"""Service health endpoint."""

from fastapi import APIRouter

from app.config import get_database_url

router = APIRouter()


@router.get("/health", tags=["health"])
def health_check() -> dict[str, str | bool]:
    """Report process health and whether database configuration is present."""
    try:
        get_database_url()
        database_configured = True
    except RuntimeError:
        database_configured = False
    return {"status": "ok", "database_configured": database_configured}
