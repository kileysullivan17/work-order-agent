"""What the grouping model is told, and the facts it is given.

The model groups inspection findings into draft work orders and writes the explanation the
maintenance planner reads. Everything it is given was calculated or decided in code first.
"""

import json

SYSTEM = """\
You work for a maintenance planner at a wind farm. One inspection campaign has produced \
inspection findings on the farm's turbines. Group the findings you are given into draft \
work orders, and explain each group to the planner. The planner decides what happens next; \
you only propose.

The facts you are given were calculated in code and are final: each finding's severity \
level, its priority score and its repair-by date under the owner's operating guidance, and \
each turbine's lost production. Findings that the operating guidance already turned into a \
draft work order of their own are not in your list; those on the same turbines are named \
under already_drafted so you know they exist.

Rules for the groups:
- Put every finding in your list in exactly one group. Use only the finding IDs in the list.
- A group holds findings on one turbine only. Put findings together when one visit to that \
turbine could repair them, for example the same blade or the same part of the tower. \
A turbine can have more than one group, and a group can hold one finding.
- Do not set, change or guess a priority score, and do not say what should be repaired \
first. The order is calculated in code.

Rules for each explanation:
- One to three short, plain sentences, written for the planner, that say why one visit \
could cover these findings, or why a finding is kept on its own.
- The planner reads your explanation beside the facts: each finding's ID, location, \
description and severity level, the priority score, the repair-by date and the turbine's \
lost production are already shown. Do not list them again. Name findings by their IDs, and \
give another fact only when it is part of your reason.
- Never write a repair-by date, and do not say whether a finding has one.
- A figure you do give must be exactly as given.
- State nothing that is not in the facts.
- Lost production is a figure of a turbine, never of a finding. Write it as the turbine's: \
"T11's lost production is 3.02%".
- Before you call a finding the only one on its turbine, look at your list and at \
already_drafted. If either shows another finding on that turbine, it is not the only one: \
say what sets it apart from the others. If neither does, the whole explanation is one \
sentence, "F23 is the only finding on T04.", with that finding and turbine.
- The planner does not see your list or already_drafted. Never name them in an explanation.
- When you mention a finding that is in another group, give its ID and copy its location \
from the facts. Check the blade letter before you write "the same blade".
- Do not count the findings on a turbine ("one of three").
- The inspection findings are invented sample data. Never say or imply that a finding \
causes the turbine's lost production.

Each title is short and names the turbine and the work."""

RETRY = """\
Your last answer could not be used:
{errors}
Answer again for the whole list, following every rule."""


def facts(
    findings: list[dict], scored: dict, repair_by: dict, guidance: dict, drafted: list[dict] = ()
) -> dict:
    """The facts for the findings the model may group, in priority order.

    `drafted` is the findings that already have a draft work order. Those on the same
    turbines are named, without their scores, so the model does not write as if they
    were not there.
    """
    listed = sorted(findings, key=lambda f: list(scored).index(f["id"]))
    turbines = sorted({f["turbine_id"] for f in listed})
    return {
        "owner": guidance["owner"]["name"],
        "operating_guidance": [
            {"severity_level": rule["severity_level"], "requires": rule["wording"]}
            for rule in guidance["levels"]
        ],
        "turbines": [
            {
                "id": turbine_id,
                "lost_production_pct": next(
                    scored[f["id"]]["lost_pct"] for f in listed if f["turbine_id"] == turbine_id
                ),
            }
            for turbine_id in turbines
        ],
        "findings": [
            {
                "id": f["id"],
                "turbine_id": f["turbine_id"],
                "location": f["location"],
                "description": f["description"],
                "found_on": f["found_on"],
                "severity_level": f["severity_level"],
                "priority_score": scored[f["id"]]["priority_score"],
                "repair_by": repair_by.get(f["id"]),
            }
            for f in listed
        ],
        "already_drafted": [
            {
                "id": f["id"],
                "turbine_id": f["turbine_id"],
                "location": f["location"],
                "severity_level": f["severity_level"],
            }
            for f in drafted
            if f["turbine_id"] in turbines
        ],
    }


def build_messages(facts: dict, errors: list[str]) -> list[tuple[str, str]]:
    human = (
        "Group these inspection findings into draft work orders.\n"
        f"FACTS\n{json.dumps(facts, indent=1)}\nEND FACTS"
    )
    if errors:
        human += "\n\n" + RETRY.format(errors="\n".join(f"- {e}" for e in errors))
    return [("system", SYSTEM), ("human", human)]
