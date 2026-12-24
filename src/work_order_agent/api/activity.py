from typing import Annotated

from fastapi import APIRouter
from sqlalchemy import select

from ..models import Activity, Workspace
from ..permissions import Action
from .deps import NO_WORKSPACE, REFUSED_ROLE, DbSession, allowed_to
from .schemas import ActivityOut

router = APIRouter(prefix="/activity", tags=["activity log"], responses=NO_WORKSPACE | REFUSED_ROLE)

MOST = 100


@router.get("", summary="Read the activity log")
def list_activity(
    session: DbSession, workspace: Annotated[Workspace, allowed_to(Action.READ_ACTIVITY)]
) -> list[ActivityOut]:
    """What was done in this workspace, in which role, and what was refused: the latest
    100 lines, newest first. For an admin.
    """
    query = (
        select(Activity)
        .where(Activity.workspace_id == workspace.id)
        .order_by(Activity.id.desc())
        .limit(MOST)
    )
    return session.scalars(query).all()
