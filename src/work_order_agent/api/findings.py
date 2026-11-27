from fastapi import APIRouter, HTTPException
from sqlalchemy import select

from ..models import InspectionFinding
from .deps import NO_WORKSPACE, CurrentWorkspace, DbSession
from .schemas import FindingOut

router = APIRouter(
    prefix="/inspection-findings", tags=["inspection findings"], responses=NO_WORKSPACE
)


@router.get("", summary="List the inspection findings")
def list_findings(session: DbSession, workspace: CurrentWorkspace) -> list[FindingOut]:
    """The inspection findings of this workspace's inspection campaign, in ID order.

    The findings are invented for the demonstration. They do not cause the lost
    production measured on their turbines.
    """
    query = (
        select(InspectionFinding)
        .where(InspectionFinding.workspace_id == workspace.id)
        .order_by(InspectionFinding.id)
    )
    return session.scalars(query).all()


@router.get(
    "/{finding_id}",
    summary="Read one inspection finding",
    responses={404: {"description": "No such finding in this workspace."}},
)
def get_finding(finding_id: str, session: DbSession, workspace: CurrentWorkspace) -> FindingOut:
    """One inspection finding of this workspace, with its turbine and severity level."""
    finding = session.get(InspectionFinding, (workspace.id, finding_id))
    if finding is None:
        raise HTTPException(404, "No such inspection finding")
    return finding
