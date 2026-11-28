"""What every endpoint needs: a database session and the caller's workspace."""

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Annotated

from fastapi import Cookie, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from ..models import Workspace
from ..workspaces import COOKIE, find_workspace

AFTER_COMMIT = "after_commit"  # session.info key: calls to make once the request commits

NO_WORKSPACE = {
    401: {"description": "No workspace cookie, or one that matches no workspace."},
    503: {"description": "The service has no database configured."},
}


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


def current_workspace(
    session: DbSession, token: Annotated[str | None, Cookie(alias=COOKIE)] = None
) -> Workspace:
    workspace = find_workspace(session, token, datetime.now(UTC))
    if workspace is None:
        raise HTTPException(401, "No workspace: POST /api/workspace first")
    return workspace


CurrentWorkspace = Annotated[Workspace, Depends(current_workspace)]
