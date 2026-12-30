from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Response
from sqlalchemy import delete, select

from ..activity import record
from ..models import DraftWorkOrder, Owner, Run, Workspace
from ..permissions import Action, allowed
from ..settings import get_settings
from ..workspaces import (
    COOKIE,
    COOKIE_MAX_AGE,
    create_workspace,
    find_workspace,
    remove_idle_workspaces,
)
from .deps import (
    NO_WORKSPACE,
    REFUSED_ROLE,
    CallerToken,
    CurrentWorkspace,
    DbSession,
    FromAgent,
    allowed_to,
)
from .runs import in_progress, lock_workspace
from .schemas import OwnerChoice, RoleChoice, WorkspaceOut

router = APIRouter(prefix="/workspace", tags=["workspace"])


def describe(session, workspace) -> WorkspaceOut:
    owners = session.scalars(select(Owner).order_by(Owner.id)).all()
    return WorkspaceOut(
        owner_id=workspace.owner_id,
        owners=owners,
        person=workspace.person,
        role=workspace.acting_role,
        allowed=allowed(workspace.acting_role, signed_in=workspace.person is not None),
    )


def hold_still(session, workspace, why: str) -> None:
    """Lock the workspace, and refuse with 409 while the agent is running in it."""
    lock_workspace(session, workspace)
    now = datetime.now(UTC)
    runs = session.scalars(select(Run).where(Run.workspace_id == workspace.id)).all()
    if any(in_progress(run, now) for run in runs):
        raise HTTPException(409, f"A run is in progress; {why} when it has stopped")


def set_workspace_cookie(response: Response, token: str) -> None:
    """Send the workspace cookie, good for another seven days.

    SameSite=Lax keeps it off forms posted from other sites, so only the page's own forms
    can act in a workspace.
    """
    response.set_cookie(
        COOKIE,
        token,
        max_age=COOKIE_MAX_AGE,
        httponly=True,
        secure=get_settings().cookie_secure,
        samesite="lax",
    )


@router.post(
    "",
    summary="Start a workspace",
    responses={
        200: {"description": "The caller already has a workspace; it is kept."},
        201: {"description": "A new workspace, with its cookie set."},
        403: {"description": "The agent does not start workspaces."},
        503: {"description": "The service has no database configured."},
    },
)
def start_workspace(
    response: Response,
    session: DbSession,
    token: CallerToken,
    agent: FromAgent,
) -> WorkspaceOut:
    """Give the caller a private workspace: their own copy of the inspection campaign,
    found by a cookie. No sign-in is needed. It starts in the planner's role.

    A caller who already has one keeps it, and a signed-in caller has the team's. A guest's
    workspace not used for seven days is deleted with everything in it.
    """
    if agent is not None:
        raise HTTPException(403, "The agent works in the workspace of its run")
    now = datetime.now(UTC)
    workspace = find_workspace(session, token, now)
    if workspace is None:
        remove_idle_workspaces(session, now)
        workspace, token = create_workspace(session, now)
        response.status_code = 201
    if workspace.person is None:
        set_workspace_cookie(response, token)
    return describe(session, workspace)


@router.get("", summary="Read the workspace", responses=NO_WORKSPACE)
def get_workspace(session: DbSession, workspace: CurrentWorkspace) -> WorkspaceOut:
    """Which owner's operating guidance applies in this workspace, the owners to choose
    from, who is signed in if anyone is, and the role with what it may do.
    """
    return describe(session, workspace)


@router.put(
    "/owner",
    summary="Choose the owner",
    responses=NO_WORKSPACE
    | REFUSED_ROLE
    | {
        409: {"description": "A run of the agent is in progress in this workspace."},
        422: {"description": "No such owner."},
    },
)
def choose_owner(
    body: OwnerChoice,
    session: DbSession,
    workspace: Annotated[Workspace, allowed_to(Action.SWITCH_OWNER)],
) -> WorkspaceOut:
    """View the same inspection campaign under another owner's operating guidance.

    Draft work orders belong to the owner they were made under, so switching shows that
    owner's drafts and hides the other's. The owner cannot be switched while a run of
    the agent is in progress, because the run saves its drafts under the owner it
    started with.
    """
    owner = session.get(Owner, body.owner_id)
    if owner is None:
        raise HTTPException(422, "No such owner")
    hold_still(session, workspace, "switch the owner")
    if workspace.owner_id != owner.id:
        workspace.owner_id = owner.id
        record(session, workspace, Action.SWITCH_OWNER, f"to {owner.name}")
    return describe(session, workspace)


BUSY = {409: {"description": "A run of the agent is in progress in this workspace."}}


@router.put("/role", summary="Try another role", responses=NO_WORKSPACE | REFUSED_ROLE | BUSY)
def choose_role(
    body: RoleChoice,
    session: DbSession,
    workspace: Annotated[Workspace, allowed_to(Action.SWITCH_ROLE)],
) -> WorkspaceOut:
    """Try this workspace as a viewer, a planner or an admin. A guest may always switch,
    because the workspace is their own copy; a signed-in person's role comes from
    Microsoft Entra and cannot be switched. The role cannot change while a run of the
    agent is in progress, because the run acts in it.
    """
    hold_still(session, workspace, "switch the role")
    if workspace.role != body.role:
        record(session, workspace, Action.SWITCH_ROLE, f"to {body.role}")
        workspace.role = body.role
    return describe(session, workspace)


@router.post("/reset", summary="Reset the workspace", responses=NO_WORKSPACE | REFUSED_ROLE | BUSY)
def reset_workspace(
    session: DbSession, workspace: Annotated[Workspace, allowed_to(Action.RESET_WORKSPACE)]
) -> WorkspaceOut:
    """Remove every draft work order, work order and run in this workspace, under every
    owner. The inspection findings and the activity log stay. For an admin.
    """
    hold_still(session, workspace, "reset the workspace")
    # Work orders, approvals and the links to findings go with their drafts.
    session.execute(delete(DraftWorkOrder).where(DraftWorkOrder.workspace_id == workspace.id))
    session.execute(delete(Run).where(Run.workspace_id == workspace.id))
    record(session, workspace, Action.RESET_WORKSPACE)
    return describe(session, workspace)
