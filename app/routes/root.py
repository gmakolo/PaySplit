"""Root API information endpoint."""

from fastapi import APIRouter

router = APIRouter()


@router.get("/", tags=["root"])
def read_root() -> dict[str, str]:
    return {"name": "PaySplit API", "message": "Welcome to the PaySplit API."}
