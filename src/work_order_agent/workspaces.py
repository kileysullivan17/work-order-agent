"""Workspaces: the cookie that finds one, the seed that fills it, and its expiry.

A guest's workspace is found by a random token in a cookie; only the token's hash is
stored. A new workspace gets its own copy of the inspection campaign, and a guest's
workspace that nobody has used for seven days is deleted with everything in it.

People who sign in share the one team workspace. Their token, in a cookie of its own,
finds that workspace and says who is acting. The guest cookie is left alone, so signing
out returns the person to the workspace they had.
"""

import hashlib
import secrets
from datetime import datetime, timedelta

from sqlalchemy import delete, func, insert, literal, select
from sqlalchemy.orm import Session, sessionmaker

from .entra import Person
from .models import CampaignFinding, InspectionFinding, Owner, SignIn, Workspace

COOKIE = "workspace"
SIGN_IN_COOKIE = "sign_in"
SIGN_IN_LASTS = timedelta(hours=8)
IDLE_LIMIT = timedelta(days=7)
COOKIE_MAX_AGE = int(IDLE_LIMIT.total_seconds())
# last_seen_at is rewritten at most this often, not on every request.
TOUCH_EVERY = timedelta(hours=1)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_workspace(session: Session, now: datetime, team: bool = False) -> tuple[Workspace, str]:
    """A new workspace seeded with the inspection campaign, and the token for its cookie."""
    token = secrets.token_urlsafe(32)
    first_owner = session.scalar(select(Owner.id).order_by(Owner.id).limit(1))
    workspace = Workspace(
        token_hash=hash_token(token),
        owner_id=first_owner,
        team=team,
        created_at=now,
        last_seen_at=now,
    )
    session.add(workspace)
    session.flush()
    columns = ["id", "turbine_id", "location", "severity_level", "description", "found_on"]
    campaign = select(*(getattr(CampaignFinding, name) for name in columns), literal(workspace.id))
    session.execute(insert(InspectionFinding).from_select([*columns, "workspace_id"], campaign))
    return workspace, token


def find_workspace(session: Session, token: str | None, now: datetime) -> Workspace | None:
    """The workspace a guest's or a signed-in person's token belongs to, noting that it was
    just used, and who is acting if somebody is signed in.
    """
    if not token:
        return None
    digest = hash_token(token)
    workspace = session.scalar(select(Workspace).where(Workspace.token_hash == digest))
    if workspace is None:
        signed_in = session.scalar(
            select(SignIn).where(SignIn.token_hash == digest, SignIn.expires_at > now)
        )
        if signed_in is not None:
            workspace = session.get(Workspace, signed_in.workspace_id)
            workspace.signed_in = signed_in
    if workspace is not None and now - workspace.last_seen_at >= TOUCH_EVERY:
        workspace.last_seen_at = now
    return workspace


def remove_idle_workspaces(session: Session, now: datetime) -> int:
    """Delete every guest workspace unused for seven days. Its rows go with it."""
    idle = Workspace.last_seen_at <= now - IDLE_LIMIT
    result = session.execute(delete(Workspace).where(idle, Workspace.team.is_(False)))
    return result.rowcount


def keep_sign_in(sessions: sessionmaker, person: Person, now: datetime) -> str:
    """Sign a person in to the team workspace. Returns the token for their cookie."""
    token = secrets.token_urlsafe(32)
    with sessions() as session, session.begin():
        # Two first sign-ins together must not both make the team workspace.
        session.execute(select(func.pg_advisory_xact_lock(func.hashtext("team workspace"))))
        team = session.scalar(select(Workspace).where(Workspace.team))
        if team is None:
            team, _ = create_workspace(session, now, team=True)
        session.execute(delete(SignIn).where(SignIn.expires_at <= now))
        session.add(
            SignIn(
                token_hash=hash_token(token),
                workspace_id=team.id,
                person_id=person.id,
                name=person.name,
                role=person.role,
                created_at=now,
                expires_at=now + SIGN_IN_LASTS,
            )
        )
    return token


def holds(sessions: sessionmaker, token: str, now: datetime) -> bool:
    """Whether a sign-in token still stands."""
    with sessions() as session:
        found = select(SignIn.id).where(
            SignIn.token_hash == hash_token(token), SignIn.expires_at > now
        )
        return session.scalar(found) is not None


def end_sign_in(sessions: sessionmaker, token: str) -> None:
    with sessions() as session, session.begin():
        session.execute(delete(SignIn).where(SignIn.token_hash == hash_token(token)))
