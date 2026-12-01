"""The data an explanation is checked against.

For one draft work order: its turbine's lost production, its inspection findings with
their severity levels, priority scores and repair-by dates, and the owner's operating
guidance for those levels. The grader reads an explanation beside these facts.

Priority scores come from the project's own scoring code: they are the facts an
explanation must match, not what this eval is testing.
"""

import csv
import json
from datetime import date, timedelta
from pathlib import Path

from work_order_agent.scoring import PRODUCTION_POINTS, SEVERITY_POINTS, score_findings

DATA = Path(__file__).parent.parent / "data"


def draft_facts(run: dict, draft: dict) -> dict:
    """What is true about one draft work order, from the run it belongs to."""
    scored = {s.finding_id: s for s in score_findings(run["findings"], run["turbines"])}
    required = {level["severity_level"]: level for level in run["guidance"]["levels"]}
    finding = {f["id"]: f for f in run["findings"]}
    lost = {t["id"]: t["lost_pct"] for t in run["turbines"]}
    own = [finding[i] for i in draft["finding_ids"]]

    def due(f: dict) -> str | None:
        days = required[f["severity_level"]]["repair_within_days"]
        if days is None:
            return None
        return (date.fromisoformat(str(f["found_on"])) + timedelta(days=days)).isoformat()

    def described(f: dict) -> dict:
        return {
            "id": f["id"],
            "location": f["location"],
            "description": f["description"],
            "found_on": str(f["found_on"]),
            "severity_level": f["severity_level"],
            "severity_points": SEVERITY_POINTS[f["severity_level"]],
            "priority_score": scored[f["id"]].priority_score,
            "repair_by": due(f),
        }

    others = [
        f
        for f in run["findings"]
        if f["turbine_id"] == draft["turbine_id"] and f["id"] not in draft["finding_ids"]
    ]
    draft_of = {i: d for d in run.get("drafts", []) for i in d["finding_ids"]}

    def elsewhere(f: dict) -> dict:
        """Where a finding that is not in this draft work order is instead."""
        its = draft_of.get(f["id"])
        if its is None:
            return {"in_this_draft_work_order": False}
        return {
            "in_this_draft_work_order": False,
            "has_a_draft_work_order_of_its_own": its["finding_ids"] == [f["id"]],
            "in_another_draft_work_order_with": [i for i in its["finding_ids"] if i != f["id"]],
            "its_draft_stops_the_turbine": its["stop_turbine"],
            "its_draft_was_forced_by": its["forced_by"],
        }

    return {
        "owner": run["guidance"]["owner"]["name"],
        "turbine": {
            "id": draft["turbine_id"],
            "lost_production_pct": lost[draft["turbine_id"]],
            "production_standing": round(scored[own[0]["id"]].standing, 2),
        },
        "draft_work_order": {
            "priority_score": draft["priority_score"],
            "repair_by": draft["repair_by"],
            "stops_the_turbine": draft["stop_turbine"],
            "forced_by": draft["forced_by"],
        },
        "findings": [described(f) for f in own],
        # Findings on the same turbine that are in other draft work orders. An
        # explanation may mention them, for example to say why they are kept apart.
        "other_findings_on_this_turbine": [described(f) | elsewhere(f) for f in others],
        "operating_guidance": [
            {
                "severity_level": level,
                "stops_the_turbine": required[level]["stop_turbine"],
                "repair_within_days": required[level]["repair_within_days"],
                "requires": required[level]["wording"],
            }
            for level in sorted({f["severity_level"] for f in own + others})
        ],
        "how_scores_are_made": (
            f"priority score = severity points + {PRODUCTION_POINTS} x production standing "
            "(0 to 1). Production standing is the share of the farm's other turbines that "
            "lost less production than this one: 0.65 means more than 65% of them, 0 means "
            "no other turbine lost less, 1 means more than every other turbine. "
            "Lost production at or below zero counts as zero. A draft's priority "
            "score is the highest among its findings; its repair-by date is the earliest."
        ),
        "note": (
            "Lost production is a measured figure for the turbine. The inspection findings "
            "are invented and do not cause it."
        ),
    }


def grader_text(explanation: str, facts: dict) -> str:
    """What the grader reads: the explanation, then the data it has to match."""
    return f"EXPLANATION:\n{explanation}\n\nDATA:\n{json.dumps(facts, indent=1)}"


def repository_run(owner_id: str, data: Path = DATA) -> dict:
    """The campaign, turbines and one owner's guidance read from data/, shaped like a run.

    Used by the canaries, which need real figures but no deployed service.
    """
    campaign = json.loads((data / "campaign.json").read_text())
    with (data / "turbines.csv").open(newline="") as f:
        turbines = [
            {"id": row["turbine_id"], "lost_pct": float(row["lost_pct"])}
            for row in csv.DictReader(f)
        ]
    owner = json.loads((data / "guidance" / f"{owner_id}.json").read_text())
    return {
        "owner_id": owner_id,
        "findings": [f | {"found_on": campaign["inspected_on"]} for f in campaign["findings"]],
        "turbines": turbines,
        "guidance": {
            "owner": {"id": owner["id"], "name": owner["name"]},
            "levels": owner["guidance"],
        },
    }
