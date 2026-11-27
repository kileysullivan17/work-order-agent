"""Workspaces: the cookie that finds one, the seed that fills it, and its expiry.

There is no sign-in. A visitor's workspace is found by a random token in a cookie; only
the token's hash is stored. A new workspace gets its own copy of the inspection campaign,
and a workspace nobody has used for seven days is deleted with everything in it.
"""

import hashlib
import secrets
from datetime import datetime, timedelta

from sqlalchemy import delete, insert, literal, select
from sqlalchemy.orm import Session

from .models import CampaignFinding, InspectionFinding, Owner, Workspace

COOKIE = "workspace"
IDLE_LIMIT = timedelta(days=7)
COOKIE_MAX_AGE = int(IDLE_LIMIT.total_seconds())
# last_seen_at is rewritten at most this often, not on every request.
TOUCH_EVERY = timedelta(hours=1)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_workspace(session: Session, now: datetime) -> tuple[Workspace, str]:
    """A new workspace seeded with the inspection campaign, and the token for its cookie."""
    token = secrets.token_urlsafe(32)
    first_owner = session.scalar(select(Owner.id).order_by(Owner.id).limit(1))
    workspace = Workspace(
        token_hash=hash_token(token), owner_id=first_owner, created_at=now, last_seen_at=now
    )
    session.add(workspace)
    session.flush()
    columns = ["id", "turbine_id", "location", "severity_level", "description", "found_on"]
    campaign = select(*(getattr(CampaignFinding, name) for name in columns), literal(workspace.id))
    session.execute(insert(InspectionFinding).from_select([*columns, "workspace_id"], campaign))
    return workspace, token


def find_workspace(session: Session, token: str | None, now: datetime) -> Workspace | None:
    """The workspace a cookie token belongs to, noting that it was just used."""
    if not token:
        return None
    workspace = session.scalar(select(Workspace).where(Workspace.token_hash == hash_token(token)))
    if workspace is not None and now - workspace.last_seen_at >= TOUCH_EVERY:
        workspace.last_seen_at = now
    return workspace


def remove_idle_workspaces(session: Session, now: datetime) -> int:
    """Delete every workspace unused for seven days. Its rows go with it."""
    result = session.execute(delete(Workspace).where(Workspace.last_seen_at <= now - IDLE_LIMIT))
    return result.rowcount
