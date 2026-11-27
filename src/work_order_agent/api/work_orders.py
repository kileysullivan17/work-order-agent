from fastapi import APIRouter
from sqlalchemy import select

from ..models import WorkOrder
from .deps import NO_WORKSPACE, CurrentWorkspace, DbSession
from .schemas import WorkOrderOut

router = APIRouter(prefix="/work-orders", tags=["work orders"], responses=NO_WORKSPACE)


@router.get("", summary="List the work orders")
def list_work_orders(session: DbSession, workspace: CurrentWorkspace) -> list[WorkOrderOut]:
    """The work orders in this workspace, oldest first.

    Each one exists because the maintenance planner approved a draft work order.
    """
    query = (
        select(WorkOrder)
        .where(WorkOrder.workspace_id == workspace.id)
        .order_by(WorkOrder.created_at, WorkOrder.id)
    )
    return session.scalars(query).all()
