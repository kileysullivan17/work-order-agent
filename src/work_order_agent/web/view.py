"""What the page shows, worked out from what the maintenance API returned.

Nothing here orders the draft work orders: they are shown in the order the API lists them.
"""

import json
from datetime import UTC, date, datetime
from pathlib import Path

from ..api.runs import STALE_AFTER
from ..permissions import ROLES, WORDING, Action, refusal

# Beside src/ in the repository and in the container (the Dockerfile copies it there).
SEVERITY_LEVELS = Path(__file__).parents[3] / "data" / "severity_levels.json"

CREDIT = (
    "Clerc, A., & Lingkan, E. (2026). Hill of Towie wind farm open dataset (Version 2.1.0). "
    "Zenodo. https://doi.org/10.5281/zenodo.22662930. Released by RES on behalf of TRIG, "
    "CC BY 4.0. Derived figures computed by Kiley Sullivan."
)


def refused(action: Action) -> str:
    """The notice for an action the API refused because of the role."""
    return f"no-{action}"


NOTICES = {
    "sign-in-failed": "Sign-in did not finish, so you are not signed in. Try again.",
    "no-role": "You are not signed in, because your account has no role here, or more than "
    "one. Ask whoever manages the directory to give it one.",
    "limit": "Today's limit on new runs is reached, and no example run is stored for this "
    "owner yet. Try again tomorrow.",
    "failed": "The run failed part way. Nothing is lost: start it again below.",
    "no-agent": "The agent could not get its credentials from Microsoft, so nothing was drafted. "
    "Everything else still works. Try again in a few minutes.",
    "busy": "A run is in progress, so nothing can be switched or reset yet. Try again when "
    "it has stopped.",
    "reset": "The workspace is reset. Every draft work order, work order and run is removed.",
    "gone": "That draft work order is no longer in this workspace.",
    "edit": "That edit could not be saved. Check the title, the description and the "
    "repair-by date, then approve again.",
    "decided": "That draft work order was already decided.",
}


def notice_text(key: str | None, signed_in: bool) -> str | None:
    for action in Action:
        if key == refused(action):
            hint = "" if signed_in else " Switch roles at the top of the page to try it."
            return refusal(action, signed_in) + hint
    return NOTICES.get(key or "")


ROLE_NOTES = {
    "viewer": "A viewer can read everything and change nothing.",
    "planner": "A planner starts the agent, then approves, edits or rejects what it drafts.",
    "admin": "An admin reads the activity log and resets the workspace, but cannot approve a "
    "draft work order.",
}

GROUPING_NOTES = {
    "example": "Today's limit on new runs is reached. These groups come from a stored example "
    "run for this owner, not from a new one.",
    "ungrouped": "Grouping failed, so each inspection finding has a draft work order of its "
    "own. The order still comes from the priority score.",
}


def long_date(day: date) -> str:
    return f"{day.day} {day:%B %Y}"


def severity_levels(path: Path | None = None) -> dict:
    """Names and wording of the five severity levels; empty if the file is not usable."""
    try:
        stored = json.loads((path or SEVERITY_LEVELS).read_text())
        levels = {int(level["severity_level"]): level for level in stored["levels"]}
        return {"draft": stored.get("status") != "approved", "levels": levels}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {"draft": False, "levels": {}}


def run_state(run: dict | None, now: datetime) -> str:
    """Where the run stands, as the page needs to know it.

    A run still marked running after the API's limit was cut off (a request that timed
    out, a restart), and the API lets it be started again; so must the page.
    """
    if run is None:
        return "none"
    if run["status"] == "running":
        age = now - datetime.fromisoformat(run["started_at"])
        return "cut_off" if age > STALE_AFTER else "working"
    return run["status"]


def requirement(level: dict) -> str:
    """What the owner requires at one severity level, in a line."""
    if level.get("wording"):
        return level["wording"]
    stop = "Stop the turbine. " if level["stop_turbine"] else "Keep running. "
    days = level["repair_within_days"]
    return stop + (f"Repair within {days} days." if days is not None else "No repair-by date.")


def repair_line(repair_by: str | None, inspected: date | None) -> str:
    """The repair-by date as the planner reads it: counted from the inspection."""
    if repair_by is None:
        return "No repair-by date"
    day = date.fromisoformat(repair_by)
    if inspected is not None and day >= inspected:
        within = (day - inspected).days
        return f"Repair within {within} days of the inspection, by {long_date(day)}"
    return f"Repair by {long_date(day)}"


def log_line(line: dict) -> dict:
    at = datetime.fromisoformat(line["at"]).astimezone(UTC)
    what = WORDING[Action(line["action"])]
    return {
        "at": f"{at.day} {at:%b}, {at:%H:%M} UTC",
        "role": line["role"].capitalize(),
        "person": line["person"],
        "what": what[0].upper() + what[1:],
        "detail": line["detail"] or "",
        "refused": line["outcome"] == "refused",
    }


def build(*, workspace, guidance, findings, turbines, drafts, work_orders, run, log) -> dict:
    """Everything the template needs, as plain values."""
    severity = severity_levels()
    names = {n: level.get("name", "") for n, level in severity["levels"].items()}
    finding = {f["id"]: f for f in findings}
    turbine = {t["id"]: t for t in turbines}
    order_for = {o["draft_work_order_id"]: o for o in work_orders}
    inspected = [date.fromisoformat(f["found_on"]) for f in findings]

    cards = []
    for draft in drafts:
        own = [finding[i] for i in draft["finding_ids"] if i in finding]
        found = min((date.fromisoformat(f["found_on"]) for f in own), default=None)
        order = order_for.get(draft["id"])
        shown = order or draft
        cards.append(
            {
                "id": draft["id"],
                "status": draft["status"],
                "turbine_id": draft["turbine_id"],
                "lost_pct": turbine.get(draft["turbine_id"], {}).get("lost_pct"),
                "score": f"{draft['priority_score']:g}",
                "stop_turbine": draft["stop_turbine"],
                "forced_by": draft["forced_by"],
                "ungrouped": draft["ungrouped"],
                "title": shown["title"],
                "explanation": order["description"] if order else draft["explanation"],
                "repair_by": shown["repair_by"] or "",
                "repair_line": repair_line(shown["repair_by"], found),
                "findings": [
                    {**f, "severity_name": names.get(f["severity_level"], "")} for f in own
                ],
            }
        )

    state = run_state(run, datetime.now(UTC))
    count = {s: sum(c["status"] == s for c in cards) for s in ("undecided", "approved", "rejected")}
    owners = {o["id"]: o["name"] for o in workspace["owners"]}
    return {
        "person": workspace["person"],
        "role": workspace["role"],
        "roles": ROLES,
        "role_note": ROLE_NOTES[workspace["role"]],
        # What the API says this role may do; the page offers nothing else.
        "may": {action: action in workspace["allowed"] for action in Action},
        "log": [log_line(line) for line in log],
        "owner_id": workspace["owner_id"],
        "owner_name": owners.get(workspace["owner_id"], ""),
        "owners": workspace["owners"],
        "guidance": [
            {
                **level,
                "name": names.get(level["severity_level"], ""),
                "meaning": severity["levels"].get(level["severity_level"], {}).get("wording", ""),
                "requirement": requirement(level),
            }
            for level in sorted(guidance["levels"], key=lambda g: g["severity_level"], reverse=True)
        ],
        "draft_wording": severity["draft"],
        "finding_count": len(findings),
        "turbine_count": len({f["turbine_id"] for f in findings}),
        "inspected": long_date(min(inspected)) if inspected else "",
        "cards": cards,
        "count": count,
        "all_decided": bool(cards) and count["undecided"] == 0,
        "run": run,
        "run_state": state,
        # The run can be started when there is none and nothing is drafted, or when the
        # last one failed or was cut off; a restart works round what is already drafted.
        "can_start": state in ("failed", "cut_off") or (state == "none" and not cards),
        "grouping_note": GROUPING_NOTES.get((run or {}).get("grouping")),
        "credit": CREDIT,
    }
