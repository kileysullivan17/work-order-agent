from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Cookie, HTTPException, Response
from sqlalchemy import select

from ..models import Owner, Run
from ..settings import get_settings
from ..workspaces import (
    COOKIE,
    COOKIE_MAX_AGE,
    create_workspace,
    find_workspace,
    remove_idle_workspaces,
)
from .deps import NO_WORKSPACE, CurrentWorkspace, DbSession
from .runs import in_progress, lock_workspace
from .schemas import OwnerChoice, WorkspaceOut

router = APIRouter(prefix="/workspace", tags=["workspace"])


def describe(session, workspace) -> WorkspaceOut:
    owners = session.scalars(select(Owner).order_by(Owner.id)).all()
    return WorkspaceOut(owner_id=workspace.owner_id, owners=owners)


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
        503: {"description": "The service has no database configured."},
    },
)
def start_workspace(
    response: Response,
    session: DbSession,
    token: Annotated[str | None, Cookie(alias=COOKIE)] = None,
) -> WorkspaceOut:
    """Give the caller a private workspace: their own copy of the inspection campaign,
    found by a cookie. There is no sign-in.

    A caller who already has one keeps it. A workspace not used for seven days is
    deleted with everything in it.
    """
    now = datetime.now(UTC)
    workspace = find_workspace(session, token, now)
    if workspace is None:
        remove_idle_workspaces(session, now)
        workspace, token = create_workspace(session, now)
        response.status_code = 201
    set_workspace_cookie(response, token)
    return describe(session, workspace)


@router.get("", summary="Read the workspace", responses=NO_WORKSPACE)
def get_workspace(session: DbSession, workspace: CurrentWorkspace) -> WorkspaceOut:
    """Which owner's operating guidance applies in this workspace, and the owners to
    choose from.
    """
    return describe(session, workspace)


@router.put(
    "/owner",
    summary="Choose the owner",
    responses=NO_WORKSPACE
    | {
        409: {"description": "A run of the agent is in progress in this workspace."},
        422: {"description": "No such owner."},
    },
)
def choose_owner(
    body: OwnerChoice, session: DbSession, workspace: CurrentWorkspace
) -> WorkspaceOut:
    """View the same inspection campaign under another owner's operating guidance.

    Draft work orders belong to the owner they were made under, so switching shows that
    owner's drafts and hides the other's. The owner cannot be switched while a run of
    the agent is in progress, because the run saves its drafts under the owner it
    started with.
    """
    if session.get(Owner, body.owner_id) is None:
        raise HTTPException(422, "No such owner")
    lock_workspace(session, workspace)
    now = datetime.now(UTC)
    runs = session.scalars(select(Run).where(Run.workspace_id == workspace.id)).all()
    if any(in_progress(run, now) for run in runs):
        raise HTTPException(409, "A run is in progress; switch the owner when it has stopped")
    workspace.owner_id = body.owner_id
    return describe(session, workspace)
