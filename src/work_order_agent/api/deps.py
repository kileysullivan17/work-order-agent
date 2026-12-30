"""What every endpoint needs: a database session and the caller's workspace."""

import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated

from fastapi import Cookie, Depends, Header, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from ..activity import refuse
from ..agent_identity import PROPOSE_DRAFTS, READ_FINDINGS, NotTheAgent
from ..models import AWAITING_PLANNER, RUNNING, Run, Workspace
from ..permissions import Action, may
from ..workspaces import COOKIE, SIGN_IN_COOKIE, find_workspace, holds

AFTER_COMMIT = "after_commit"  # session.info key: calls to make once the request commits

NO_WORKSPACE = {
    401: {"description": "No workspace cookie or agent token, or one that opens no workspace."},
    503: {"description": "The service has no database configured."},
}

REFUSED_ROLE = {403: {"description": "The workspace's role may not do this."}}


def get_session(request: Request) -> Iterator[Session]:
    """One session for the request, committed if the endpoint returns, else rolled back.

    The commit happens before the response is sent (the dependency is function-scoped), so
    nobody is told a decision was saved while it could still be lost.
    """
    sessions = request.app.state.sessions
    if sessions is None:
        raise HTTPException(503, "No database is configured")
    with sessions() as session:
        with session.begin():
            yield session
        # Only reached once the commit has happened.
        for hook in session.info.pop(AFTER_COMMIT, ()):
            hook()


DbSession = Annotated[Session, Depends(get_session, scope="function")]


def caller_token(
    request: Request,
    guest: Annotated[str | None, Cookie(alias=COOKIE)] = None,
    signed_in: Annotated[str | None, Cookie(alias=SIGN_IN_COOKIE)] = None,
) -> str | None:
    """The token that says who is calling: a sign-in's while it stands, else the guest's."""
    sessions = request.app.state.sessions
    if signed_in and sessions is not None and holds(sessions, signed_in, datetime.now(UTC)):
        return signed_in
    return guest


CallerToken = Annotated[str | None, Depends(caller_token)]


RUN_HEADER = "X-Agent-Run"

agent_token = HTTPBearer(
    auto_error=False, scheme_name="The agent's token", description="Sent by the agent alone."
)


@dataclass(frozen=True)
class AgentCall:
    """A call from the agent: what its token grants, and the run it is made for."""

    granted: frozenset
    run_id: uuid.UUID | None


async def agent_call(
    request: Request,
    bearer: Annotated[HTTPAuthorizationCredentials | None, Depends(agent_token)],
    run: Annotated[
        str | None,
        Header(alias=RUN_HEADER, description="Sent by the agent alone: the run it works for."),
    ] = None,
) -> AgentCall | None:
    """The agent, if it is the agent calling. A request with a token is the agent's or
    nobody's: a cookie sent beside a bad token does not count.
    """
    if bearer is None:
        if "authorization" in request.headers:
            raise HTTPException(401, "Not the agent's token")
        return None
    try:
        granted = await request.app.state.agent_identity.granted(bearer.credentials)
    except NotTheAgent as e:
        raise HTTPException(
            401, "Not the agent's token", headers={"WWW-Authenticate": "Bearer"}
        ) from e
    try:
        return AgentCall(granted, uuid.UUID(run or ""))
    except ValueError:
        return AgentCall(granted, None)


FromAgent = Annotated[AgentCall | None, Depends(agent_call)]


def agent_workspace(session: Session, call: AgentCall) -> Workspace:
    """The workspace of the run the agent is calling for, and no other.

    The token says who is calling; the run says where. A run that has ended opens nothing.
    """
    run = session.get(Run, call.run_id) if call.run_id else None
    if run is None or run.status not in (RUNNING, AWAITING_PLANNER):
        raise HTTPException(401, "The agent has no open run by that ID")
    if READ_FINDINGS not in call.granted:
        raise HTTPException(403, "The agent has not been granted this")
    workspace = session.get(Workspace, run.workspace_id)
    if workspace.owner_id != run.owner_id:
        raise HTTPException(409, "The workspace has moved on to another owner")
    workspace.agent_run = run
    return workspace


def current_workspace(session: DbSession, token: CallerToken, agent: FromAgent) -> Workspace:
    if agent is not None:
        return agent_workspace(session, agent)
    workspace = find_workspace(session, token, datetime.now(UTC))
    if workspace is None:
        raise HTTPException(401, "No workspace: POST /api/workspace first")
    return workspace


CurrentWorkspace = Annotated[Workspace, Depends(current_workspace)]


def allowed_to(action: Action):
    """The caller's workspace, if its role may take this action; otherwise a logged 403."""

    def check(request: Request, workspace: CurrentWorkspace, agent: FromAgent) -> Workspace:
        ungranted = agent is not None and PROPOSE_DRAFTS not in agent.granted
        signed_in = workspace.person is not None
        if ungranted or not may(workspace.acting_role, action, signed_in=signed_in):
            refuse(request.app.state.sessions, workspace, action)
        return workspace

    return Depends(check)
