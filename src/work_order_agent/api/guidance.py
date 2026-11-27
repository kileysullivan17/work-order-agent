from fastapi import APIRouter, HTTPException

from ..models import Owner
from .deps import NO_WORKSPACE, CurrentWorkspace, DbSession
from .schemas import GuidanceOut

router = APIRouter(
    prefix="/operating-guidance", tags=["operating guidance"], responses=NO_WORKSPACE
)


@router.get(
    "",
    summary="Read the operating guidance",
    responses={409: {"description": "No owner is chosen for this workspace."}},
)
def get_guidance(session: DbSession, workspace: CurrentWorkspace) -> GuidanceOut:
    """What this workspace's current owner requires for each severity level: whether the
    turbine must stop, and how soon the repair must happen.
    """
    if workspace.owner_id is None:
        raise HTTPException(409, "Choose an owner first: PUT /api/workspace/owner")
    owner = session.get(Owner, workspace.owner_id)
    return GuidanceOut(owner=owner, levels=owner.guidance)
