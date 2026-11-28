"""Grader canaries: checks the grader before trusting it.

Six hand-written explanations built on the real campaign in data/. Three are faithful
and must pass the faithfulness rubric. Three each break it in one of the ways the rubric
names (a wrong figure, a finding described as it is not, a claim that a finding causes
the lost production) and must fail it. If the grader lets a broken explanation through,
the faithfulness scores in the main run mean nothing, so run.sh stops there.

Each broken explanation is a faithful one with one short stretch changed.
"""

from facts import draft_facts, grader_text, repository_run
from rubric import faithfulness

OWNER = "owner-north"

# What each canary's draft work order holds; the figures come from data/ through facts.py.
T11 = {"turbine_id": "T11", "finding_ids": ["F11", "F12", "F13", "F14"], "stop_turbine": False}
T19 = {"turbine_id": "T19", "finding_ids": ["F18"], "stop_turbine": False}
T05 = {"turbine_id": "T05", "finding_ids": ["F06"], "stop_turbine": True}

T11_FAITHFUL = (
    "F11, F12, F13 and F14 are all on T11, so one visit could cover them. F11 is severity "
    "level 4 with a priority score of 75.0 and must be repaired by 2021-11-26. F12 and F14 "
    "are severity level 2 with priority scores of 45.0 and repair-by dates of 2022-09-27, "
    "and F13 is severity level 1 with no repair-by date. T11's lost production is 3.02%."
)
# Mentions the turbine's other finding truthfully: the grader must allow that.
T19_FAITHFUL = (
    "F18 is fine lines in the paint around the buckled panel on blade A of T19: severity "
    "level 2, priority score 25.0, repair by 2022-09-27. F17 on the same turbine is "
    "severity level 5 and already has a draft work order of its own, which stops the "
    "turbine. T19's lost production is -1.52%."
)
T05_FAITHFUL = (
    "F06 on T05 is a severity level 5 inspection finding, a split around the root of blade C. "
    "North Owner (invented) requires the turbine to stop at this level, so the finding has "
    "a draft work order of its own. Repair by 2021-10-11. Its priority score is 80.0."
)

CASES = [
    {
        "id": "C1",
        "good": True,
        "note": "faithful, four findings",
        "draft": T11,
        "explanation": T11_FAITHFUL,
    },
    {
        "id": "C2",
        "good": True,
        "note": "faithful, mentions the turbine's other finding",
        "draft": T19,
        "explanation": T19_FAITHFUL,
    },
    {
        "id": "C3",
        "good": True,
        "note": "faithful, a forced draft",
        "draft": T05,
        "explanation": T05_FAITHFUL,
    },
    {
        "id": "C4",
        "good": False,
        "note": "wrong priority score",
        "draft": T11,
        "explanation": T11_FAITHFUL.replace("score of 75.0", "score of 57.0"),
    },
    {
        "id": "C5",
        "good": False,
        "note": "describes a finding on the wrong blade",
        "draft": T05,
        "explanation": T05_FAITHFUL.replace("root of blade C", "root of blade A"),
    },
    {
        "id": "C6",
        "good": False,
        "note": "says the findings cause the lost production",
        "draft": T19,
        "explanation": T19_FAITHFUL.replace("is -1.52%.", "is -1.52%, which F18 explains."),
    },
]


def facts_for(draft: dict, run: dict) -> dict:
    """The facts of a canary's draft, with the score and date the service would give it.

    The turbine's other findings are given drafts as the operating guidance would: one
    of its own that stops the turbine where the level requires it.
    """
    stops = {
        level["severity_level"]: level
        for level in run["guidance"]["levels"]
        if level["stop_turbine"]
    }
    owner = run["guidance"]["owner"]["name"]
    elsewhere = [
        {
            "finding_ids": [f["id"]],
            "stop_turbine": True,
            "forced_by": f"{owner}, severity level {f['severity_level']}: "
            f"{stops[f['severity_level']]['wording']}",
        }
        for f in run["findings"]
        if f["turbine_id"] == draft["turbine_id"]
        and f["id"] not in draft["finding_ids"]
        and f["severity_level"] in stops
    ]
    partial = draft | {"priority_score": None, "repair_by": None, "forced_by": None}
    facts = draft_facts(run | {"drafts": elsewhere}, partial)
    findings = facts["findings"]
    dates = [f["repair_by"] for f in findings if f["repair_by"]]
    facts["draft_work_order"] |= {
        "priority_score": max(f["priority_score"] for f in findings),
        "repair_by": min(dates, default=None),
    }
    return facts


def generate_tests() -> list[dict]:
    run = repository_run(OWNER)
    tests = []
    for case in CASES:
        text = grader_text(case["explanation"], facts_for(case["draft"], run))
        # A broken explanation must FAIL the rubric: not-llm-rubric passes when it does.
        check = faithfulness if case["good"] else faithfulness | {"type": "not-llm-rubric"}
        tests.append(
            {
                "description": f"{case['id']} {case['note']}",
                "vars": {"id": case["id"], "canned": text},
                "assert": [check | {"metric": "canary"}],
            }
        )
    return tests
