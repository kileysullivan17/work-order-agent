"""Who may do what: the one table every role check reads.

Everyone with a workspace may read it. Only a planner decides drafts; an admin runs the
system and cannot approve a repair. Only the agent creates drafts, with credentials of its
own, and it can do nothing else but read.
"""

from enum import StrEnum

from .models import ADMIN, AGENT, PLANNER, VIEWER

# The roles a person can have. The agent's is not one of them.
ROLES = (VIEWER, PLANNER, ADMIN)


class Action(StrEnum):
    SWITCH_ROLE = "switch_role"
    START_RUN = "start_run"
    SWITCH_OWNER = "switch_owner"
    CREATE_DRAFT = "create_draft"
    APPROVE_DRAFT = "approve_draft"
    REJECT_DRAFT = "reject_draft"
    READ_ACTIVITY = "read_activity"
    RESET_WORKSPACE = "reset_workspace"


ROLES_FOR: dict[Action, tuple[str, ...]] = {
    Action.SWITCH_ROLE: ROLES,
    Action.START_RUN: (PLANNER,),
    Action.SWITCH_OWNER: (PLANNER, ADMIN),
    Action.CREATE_DRAFT: (AGENT,),
    Action.APPROVE_DRAFT: (PLANNER,),
    Action.REJECT_DRAFT: (PLANNER,),
    Action.READ_ACTIVITY: (ADMIN,),
    Action.RESET_WORKSPACE: (ADMIN,),
}

# As a person reads it: in a refusal, and in the activity log.
WORDING: dict[Action, str] = {
    Action.SWITCH_ROLE: "switch the role",
    Action.START_RUN: "start the agent",
    Action.SWITCH_OWNER: "switch the owner",
    Action.CREATE_DRAFT: "create a draft work order",
    Action.APPROVE_DRAFT: "approve a draft work order",
    Action.REJECT_DRAFT: "reject a draft work order",
    Action.READ_ACTIVITY: "read the activity log",
    Action.RESET_WORKSPACE: "reset the workspace",
}


def may(role: str, action: Action, signed_in: bool = False) -> bool:
    """A guest may try any role. A signed-in person has the one Entra gives them."""
    if signed_in and action is Action.SWITCH_ROLE:
        return False
    return role in ROLES_FOR[action]


def allowed(role: str, signed_in: bool = False) -> list[Action]:
    return [action for action in Action if may(role, action, signed_in)]


def refusal(action: Action, signed_in: bool = False) -> str:
    """Who can do it instead, in one sentence."""
    if signed_in and action is Action.SWITCH_ROLE:
        return "Your role comes from Microsoft Entra and cannot be switched here."
    if ROLES_FOR[action] == (AGENT,):
        return f"Only the agent can {WORDING[action]}."
    who = " or ".join(f"{'an' if r == ADMIN else 'a'} {r}" for r in ROLES_FOR[action])
    return f"Only {who} can {WORDING[action]}."
