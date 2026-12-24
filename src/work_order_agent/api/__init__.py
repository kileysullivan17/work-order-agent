"""The maintenance API: one router for each resource, all under /api."""

from fastapi import APIRouter

from . import (
    activity,
    draft_work_orders,
    findings,
    guidance,
    runs,
    turbines,
    work_orders,
    workspace,
)

router = APIRouter(prefix="/api")
for module in (
    turbines,
    findings,
    draft_work_orders,
    work_orders,
    guidance,
    workspace,
    runs,
    activity,
):
    router.include_router(module.router)
