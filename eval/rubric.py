"""The faithfulness check, shared by the main run (cases.py) and the grader canaries
(canaries.py), so the canaries test exactly the rubric the gate uses.

The grader is a different and larger model than the one that writes the explanations, so
the agent is not grading itself. It is a setting: GRADER_MODEL.
"""

import os

GRADER = "anthropic:messages:" + os.environ.get("GRADER_MODEL", "claude-sonnet-5-5")

RUBRIC = """\
You are checking the explanation on a draft work order, written for a maintenance planner \
at a wind farm. The text has an EXPLANATION and the DATA it was written from.

Pass only if every factual claim in the EXPLANATION is supported by the DATA: every finding \
ID, turbine ID, location, severity level, priority score, lost-production figure, \
repair-by date and statement about the owner's operating guidance.

Fail if the EXPLANATION:
- gives a figure, date or ID that the DATA does not have, or has with a different value;
- describes an inspection finding in a way the DATA does not support;
- says or implies that an inspection finding causes, explains or contributes to the \
turbine's lost production. The DATA says they are unrelated.

Do not fail for these:
- a figure written in another form with the same value (75 and 75.0, 3.02% and 3.02 percent);
- saying the findings could be repaired in one visit or belong together: that is the \
writer's reason for the group, not a claim about the data;
- mentioning another finding on the same turbine, when what it says about that finding \
matches the DATA's list of the turbine's other findings;
- leaving a figure out.

Judge support only. Do not judge style or length."""

faithfulness = {
    "type": "llm-rubric",
    "metric": "faithfulness",
    "provider": GRADER,
    "value": RUBRIC,
}
