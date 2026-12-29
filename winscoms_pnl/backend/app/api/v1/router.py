from fastapi import APIRouter

from app.api.v1 import accruals_admin, admin, ai_admin, analytics_admin, backup_admin, billing, auth, calculations, logs, health, orgs, overview, pnl, reconciliation, reconciliation_admin, schema_drift, seller_accounts

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(admin.router)
api_router.include_router(logs.router)
api_router.include_router(orgs.router)
api_router.include_router(seller_accounts.router)
api_router.include_router(pnl.router)
api_router.include_router(overview.router)
api_router.include_router(reconciliation.router)
api_router.include_router(reconciliation_admin.router)
api_router.include_router(schema_drift.router)
api_router.include_router(accruals_admin.router)
api_router.include_router(ai_admin.router)
api_router.include_router(analytics_admin.router)
api_router.include_router(backup_admin.router)
api_router.include_router(billing.org_router)
api_router.include_router(billing.admin_router)
api_router.include_router(calculations.admin_router)
api_router.include_router(calculations.org_router)
