"""The activity log: what was done in a workspace, in which role, and what was refused.

A signed-in person is named. A guest is not: the log is of their own private workspace.
"""

from typing import NoReturn

from fastapi import HTTPException
from sqlalchemy.orm import Session, sessionmaker

from .models import DONE, REFUSED, Activity, Workspace
from .permissions import Action, refusal


def record(
    session: Session, workspace: Workspace, action: Action, detail: str | None = None
) -> None:
    """Log something done. It is saved, or lost, together with the thing itself."""
    session.add(
        Activity(
            workspace_id=workspace.id,
            role=workspace.acting_role,
            person=workspace.person,
            action=action,
            outcome=DONE,
            detail=detail,
        )
    )


def refuse(sessions: sessionmaker, workspace: Workspace, action: Action) -> NoReturn:
    """Log the refusal, then refuse. The request's own session rolls back on the 403, so
    the line is written in a session of its own.
    """
    with sessions() as session, session.begin():
        session.add(
            Activity(
                workspace_id=workspace.id,
                role=workspace.acting_role,
                person=workspace.person,
                action=action,
                outcome=REFUSED,
            )
        )
    raise HTTPException(403, refusal(action, signed_in=workspace.person is not None))
