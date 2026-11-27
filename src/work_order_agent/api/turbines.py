from fastapi import APIRouter, HTTPException
from sqlalchemy import select

from ..models import Turbine
from .deps import NO_WORKSPACE, CurrentWorkspace, DbSession
from .schemas import TurbineOut

router = APIRouter(prefix="/turbines", tags=["turbines"], responses=NO_WORKSPACE)


@router.get("", summary="List the turbines")
def list_turbines(session: DbSession, _: CurrentWorkspace) -> list[TurbineOut]:
    """All 21 turbines with their lost production, in ID order.

    Lost production is measured from the open Hill of Towie dataset and is the same in
    every workspace.
    """
    return session.scalars(select(Turbine).order_by(Turbine.id)).all()


@router.get(
    "/{turbine_id}", summary="Read one turbine", responses={404: {"description": "No such ID."}}
)
def get_turbine(turbine_id: str, session: DbSession, _: CurrentWorkspace) -> TurbineOut:
    """One turbine and its lost production, by dataset ID (T01 to T21)."""
    turbine = session.get(Turbine, turbine_id)
    if turbine is None:
        raise HTTPException(404, "No such turbine")
    return turbine
