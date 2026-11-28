"""Grader canaries: checks the grader before trusting it.

Six hand-written explanations built on the real campaign in data/. Three are faithful
and must pass the faithfulness rubric. Three each break it in one known way (a wrong
priority score, a wrong repair-by date, a claim that a finding causes the lost
production) and must fail it. If the grader lets a broken explanation through, the
faithfulness scores in the main run mean nothing, so the gate stops there.

Each broken explanation is its faithful twin with one thing changed.
"""

from facts import draft_facts, grader_text, repository_run
from rubric import faithfulness

OWNER = "owner-north"

# What each canary's draft work order holds; the figures come from data/ through facts.py.
T11 = {"turbine_id": "T11", "finding_ids": ["F11", "F12", "F13", "F14"], "stop_turbine": False}
T12 = {"turbine_id": "T12", "finding_ids": ["F28"], "stop_turbine": False}
T05 = {"turbine_id": "T05", "finding_ids": ["F06"], "stop_turbine": True}

T11_FAITHFUL = (
    "F11, F12, F13 and F14 are all on T11, so one visit could cover them. F11 is severity "
    "level 4 with a priority score of 75.0 and must be repaired by 2021-11-26. F12 and F14 "
    "are severity level 2 with priority scores of 45.0 and repair-by dates of 2022-09-27, "
    "and F13 is severity level 1 with no repair-by date. T11's lost production is 3.02%."
)
T12_FAITHFUL = (
    "F28 is the only finding on T12: a blister in the blade B shell at the root end, "
    "severity level 4, priority score 68.0, repair by 2021-11-26. T12's lost production is "
    "0.5%, a figure for the turbine."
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
        "note": "faithful, one finding",
        "draft": T12,
        "explanation": T12_FAITHFUL,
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
        "draft": T12,
        "explanation": T12_FAITHFUL.replace("priority score 68.0", "priority score 86.0"),
    },
    {
        "id": "C5",
        "good": False,
        "note": "wrong repair-by date",
        "draft": T11,
        "explanation": T11_FAITHFUL.replace("by 2021-11-26", "by 2022-01-15"),
    },
    {
        "id": "C6",
        "good": False,
        "note": "says the finding causes the lost production",
        "draft": T12,
        "explanation": T12_FAITHFUL.replace(
            "0.5%, a figure for the turbine.", "0.5%, which this blister explains."
        ),
    },
]


def facts_for(draft: dict, run: dict) -> dict:
    """The facts of a canary's draft, with the score and date the service would give it."""
    partial = draft | {"priority_score": None, "repair_by": None, "forced_by": None}
    facts = draft_facts(run, partial)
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
