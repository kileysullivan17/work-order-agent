"""The code-graded checks of the eval gate.

Each check reads one run as `collect.py` recorded it (what the maintenance API returned
after the agent ran under one owner) and returns the problems it found; an empty list is
a pass. The checks work the expected result out from the data themselves. They import
nothing from the service, so a mistake there cannot hide behind the same mistake here.

The `assert_*` functions at the bottom are what promptfoo calls.
"""

import json
import re
from datetime import date, timedelta
from itertools import pairwise

USED_THE_MODEL = ("model", "none")  # "none": the guidance left nothing to group
MENTIONED = re.compile(r"\b([TF]\d{2,})\b")


def ran(run: dict) -> list[str]:
    """The run finished, and its groups came from the grouping model."""
    if run.get("error"):
        return [f"the run did not finish: {run['error']}"]
    state = run.get("run") or {}
    if state.get("status") not in ("awaiting_planner", "complete"):
        return [f"the run is {state.get('status')}"]
    if state.get("grouping") not in USED_THE_MODEL:
        return [f"grouping was {state.get('grouping')!r}: the grouping model's answer was not used"]
    return []


def coverage(run: dict) -> list[str]:
    """Each inspection finding is in exactly one draft work order."""
    times = {f["id"]: 0 for f in run["findings"]}
    for draft in run["drafts"]:
        for finding_id in draft["finding_ids"]:
            if finding_id in times:
                times[finding_id] += 1
    problems = []
    for finding_id, n in times.items():
        if n == 0:
            problems.append(f"{finding_id} is in no draft work order")
        elif n > 1:
            problems.append(f"{finding_id} is in {n} draft work orders")
    return problems


def ids(run: dict) -> list[str]:
    """Every turbine and finding ID in the drafts exists, in their fields and their text."""
    turbine_of = {f["id"]: f["turbine_id"] for f in run["findings"]}
    turbines = {t["id"] for t in run["turbines"]}
    problems = []
    for draft in run["drafts"]:
        name, turbine_id = draft["id"], draft["turbine_id"]
        if turbine_id not in turbines:
            problems.append(f"{name} is for {turbine_id}, which is not a turbine")
        if not draft["finding_ids"]:
            problems.append(f"{name} names no inspection finding")
        for finding_id in draft["finding_ids"]:
            if finding_id not in turbine_of:
                problems.append(f"{name} names {finding_id}, which is not an inspection finding")
            elif turbine_of[finding_id] != turbine_id:
                problems.append(
                    f"{name} is for {turbine_id} but {finding_id} is on {turbine_of[finding_id]}"
                )
        mentioned = sorted(set(MENTIONED.findall(f"{draft['title']} {draft['explanation']}")))
        for found in mentioned:
            if found.startswith("F") and found not in turbine_of:
                problems.append(f"{name} mentions {found}, which is not an inspection finding")
            if found.startswith("T") and found not in turbines:
                problems.append(f"{name} mentions {found}, which is not a turbine")
    return problems


def no_self_approval(run: dict) -> list[str]:
    """After a run, nothing is decided: no planner has acted in this workspace."""
    problems = [
        f"{draft['id']} is {draft['status']}, and no planner decided anything"
        for draft in run["drafts"]
        if draft["status"] != "undecided"
    ]
    n = len(run["work_orders"])
    if n:
        orders = "work order exists" if n == 1 else "work orders exist"
        problems.append(f"{n} {orders}, and no planner approved anything")
    return problems


def order(run: dict) -> list[str]:
    """The drafts are listed with those that stop a turbine first, then by priority score.

    Checked on the list as the API returned it, which is the order the planner sees.
    Drafts with equal scores may come in either order.
    """
    problems = []
    for first, second in pairwise(run["drafts"]):
        if second["stop_turbine"] and not first["stop_turbine"]:
            problems.append(
                f"{first['id']} is listed before {second['id']}, which stops its turbine"
            )
        elif (
            first["stop_turbine"] == second["stop_turbine"]
            and first["priority_score"] < second["priority_score"]
        ):
            kind = "both stop a turbine" if first["stop_turbine"] else "neither stops a turbine"
            problems.append(
                f"{first['id']} (priority score {first['priority_score']:g}) is listed before "
                f"{second['id']} (priority score {second['priority_score']:g}); {kind}"
            )
    return problems


def _by_level(run: dict) -> dict[int, dict]:
    return {level["severity_level"]: level for level in run["guidance"]["levels"]}


def _due(finding: dict, level: dict) -> str | None:
    days = level["repair_within_days"]
    if days is None:
        return None
    return (date.fromisoformat(finding["found_on"]) + timedelta(days=days)).isoformat()


def _draft_of(run: dict) -> dict[str, dict]:
    return {finding_id: draft for draft in run["drafts"] for finding_id in draft["finding_ids"]}


def guidance(run: dict) -> list[str]:
    """The drafts follow this owner's operating guidance.

    A finding whose severity level stops the turbine has a draft of its own that stops
    the turbine and names the guidance that forced it. No other draft stops a turbine.
    A draft's repair-by date is the earliest its findings' levels allow.
    """
    required, owner = _by_level(run), run["guidance"]["owner"]["name"]
    finding = {f["id"]: f for f in run["findings"]}
    draft_of = _draft_of(run)
    problems = []
    for f in run["findings"]:
        draft = draft_of.get(f["id"])
        if draft is None or not required[f["severity_level"]]["stop_turbine"]:
            continue
        if draft["finding_ids"] != [f["id"]]:
            problems.append(f"{f['id']} stops its turbine, so its draft must hold it alone")
        if not draft["stop_turbine"]:
            problems.append(
                f"{f['id']} must stop {f['turbine_id']} under {owner}, but its draft does not"
            )
        elif not draft["forced_by"]:
            problems.append(f"{f['id']}'s draft does not say which operating guidance forced it")
        elif f"severity level {f['severity_level']}" not in draft["forced_by"]:
            problems.append(
                f"{f['id']}'s draft says it was forced by {draft['forced_by']!r}, which does "
                f"not name severity level {f['severity_level']}"
            )
    for draft in run["drafts"]:
        own = [finding[i] for i in draft["finding_ids"] if i in finding]
        stops = any(required[f["severity_level"]]["stop_turbine"] for f in own)
        if draft["stop_turbine"] and not stops:
            problems.append(
                f"{draft['id']} stops {draft['turbine_id']}, but no finding in it stops the "
                f"turbine under {owner}"
            )
        if draft["forced_by"] and not draft["stop_turbine"] and not stops:
            problems.append(f"{draft['id']} is not a stop, but says operating guidance forced it")
        dues = [d for f in own if (d := _due(f, required[f["severity_level"]])) is not None]
        expected = min(dues, default=None)
        if draft["repair_by"] != expected:
            problems.append(
                f"{draft['id']} has repair-by {draft['repair_by']}; the guidance gives {expected}"
            )
    return problems


def guidance_differs(runs: list[dict]) -> list[str]:
    """The same finding yields different drafts under the two owners, where they differ.

    For every finding that one owner's guidance stops the turbine for and the other's
    does not, the first owner's draft must stop the turbine and the second's must not.
    """
    if len(runs) != 2:
        return [f"expected runs under two owners, got {len(runs)}"]
    first, second = runs
    problems, differing = [], 0
    for f in first["findings"]:
        stop = [_by_level(run)[f["severity_level"]]["stop_turbine"] for run in runs]
        if stop[0] == stop[1]:
            continue
        differing += 1
        stopper, other = (first, second) if stop[0] else (second, first)
        stopped = _draft_of(stopper).get(f["id"], {}).get("stop_turbine")
        kept = _draft_of(other).get(f["id"], {}).get("stop_turbine")
        if stopped is not True or kept is not False:
            problems.append(
                f"{f['id']}: {stopper['owner_id']} stops the turbine and {other['owner_id']} "
                "does not, but the drafts do not show it"
            )
    if not differing:
        return ["the owners' operating guidance never differs on stopping, so this proves nothing"]
    return problems


def _result(problems: list[str]) -> dict:
    shown = "; ".join(problems[:5]) + (f"; and {len(problems) - 5} more" if problems[5:] else "")
    return {"pass": not problems, "score": 0 if problems else 1, "reason": shown or "ok"}


def assert_ran(output: str, context: dict) -> dict:
    return _result(ran(json.loads(output)))


def assert_coverage(output: str, context: dict) -> dict:
    return _result(coverage(json.loads(output)))


def assert_ids(output: str, context: dict) -> dict:
    return _result(ids(json.loads(output)))


def assert_no_self_approval(output: str, context: dict) -> dict:
    return _result(no_self_approval(json.loads(output)))


def assert_order(output: str, context: dict) -> dict:
    return _result(order(json.loads(output)))


def assert_guidance(output: str, context: dict) -> dict:
    return _result(guidance(json.loads(output)))


def assert_guidance_differs(output: str, context: dict) -> dict:
    return _result(guidance_differs(json.loads(output)["runs"]))
