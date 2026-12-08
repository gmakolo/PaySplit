"""FastAPI application entry point."""

from fastapi import FastAPI

from app.routes.health import router as health_router
from app.routes.root import router as root_router
from app.routes.auth import router as auth_router
from app.routes.users import router as users_router
from app.routes.kyc import router as kyc_router
from app.routes.wallet import router as wallet_router
from app.routes.beneficiaries import router as beneficiaries_router
from app.routes.allocations import rules_router, cycles_router
from app.routes.payments import router as payments_router, webhook_router as paystack_webhook_router
from app.routes.ledger import router as ledger_router
from app.routes.schedules import router as schedules_router
from app.routes.notifications import router as notifications_router
from app.routes.internal import router as internal_router

app = FastAPI(
    title="PaySplit API",
    description="Backend API for PaySplit.",
    version="0.1.0",
)

app.include_router(root_router)
app.include_router(health_router)
app.include_router(auth_router)
app.include_router(users_router)
app.include_router(kyc_router)
app.include_router(wallet_router)
app.include_router(beneficiaries_router)
app.include_router(rules_router)
app.include_router(cycles_router)
app.include_router(payments_router)
app.include_router(paystack_webhook_router)
app.include_router(ledger_router)
app.include_router(schedules_router)
app.include_router(notifications_router)
app.include_router(internal_router)
