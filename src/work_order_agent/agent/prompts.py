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
- Two to four plain sentences that say why these findings belong in one draft work order.
- Cite the figures you rely on exactly as given: finding IDs, severity levels, priority \
scores, lost production in percent.
- Never write a repair-by date. The planner sees it on the line under your explanation.
- State nothing that is not in the facts.
- Lost production is a figure of a turbine, never of a finding. Write it as the turbine's: \
"T11's lost production is 3.02%".
- Do not say a finding is the only finding on its turbine when your list or already_drafted \
shows another one there.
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
