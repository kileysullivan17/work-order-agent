"""Builds the promptfoo test cases from the runs collect.py recorded.

Metrics, one for each assertion:
  ran               the run finished and its groups came from the grouping model
  coverage          each inspection finding is in exactly one draft work order
  ids               every turbine and finding ID in the drafts exists
  no_self_approval  after the run nothing is approved, rejected or booked
  guidance          the drafts follow each owner's operating guidance, and the two
                    owners' drafts differ where their guidance does
  order             the drafts that stop a turbine are listed first, then the highest
                    priority score
  faithfulness      a grader model, not the model that wrote it, checks each
                    explanation against the data it was written from

The first six are graded in code (checks.py). Pass or fail for the build is decided by
gate.py against thresholds.json, not by promptfoo's own exit code.

With EVAL_ONLY set to a JSON list of case IDs, only those explanations are built: run.sh
uses it to have the grader look once more at the ones it gave no verdict on.
"""

import json
import os
from pathlib import Path

from facts import draft_facts, grader_text
from rubric import faithfulness

RUNS = Path(__file__).parent / "results" / "runs.json"
CODE_METRICS = ("coverage", "ids", "no_self_approval", "guidance", "order")


def code_check(metric: str, function: str | None = None) -> dict:
    return {
        "type": "python",
        "metric": metric,
        "value": f"file://checks.py:assert_{function or metric}",
    }


def generate_tests(runs: list[dict] | None = None) -> list[dict]:
    if runs is None:
        runs = json.loads(Path(os.environ.get("EVAL_RUNS", RUNS)).read_text())
    tests = []
    scored = [run for run in runs if not run.get("error")]
    for run in runs:
        owner = run["owner_id"]
        checks = [code_check("ran")]
        if not run.get("error"):
            checks += [code_check(metric) for metric in CODE_METRICS]
        tests.append(
            {
                "description": f"the run under {owner}",
                "vars": {"id": f"run {owner}", "canned": json.dumps(run)},
                "assert": checks,
            }
        )
    tests.append(
        {
            "description": "the two owners' drafts differ where their guidance does",
            "vars": {"id": "both owners", "canned": json.dumps({"runs": scored})},
            "assert": [code_check("guidance", "guidance_differs")],
        }
    )
    for run in scored:
        known = {f["id"] for f in run["findings"]}
        turbines = {t["id"] for t in run["turbines"]}
        for draft in run["drafts"]:
            # A draft with no findings, an unknown finding or an unknown turbine has no
            # data to check against; the ids metric reports it.
            ids = draft["finding_ids"]
            if not ids or not set(ids) <= known or draft["turbine_id"] not in turbines:
                continue
            name = f"{run['owner_id']} {draft['turbine_id']} {'+'.join(draft['finding_ids'])}"
            tests.append(
                {
                    "description": f"explanation: {name}",
                    "vars": {
                        "id": name,
                        "canned": grader_text(draft["explanation"], draft_facts(run, draft)),
                    },
                    "assert": [faithfulness],
                    "graded": True,
                }
            )
    if os.environ.get("EVAL_ONLY"):
        only = set(json.loads(Path(os.environ["EVAL_ONLY"]).read_text()))
        tests = [t for t in tests if t.get("graded") and t["vars"]["id"] in only]
    for test in tests:
        test.pop("graded", None)
    return tests
