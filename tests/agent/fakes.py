"""Stand-ins for the agent's tests: a maintenance system in memory, and a model that
answers what a test tells it to. Neither needs a database or a network.
"""

import csv
import json
import uuid
from pathlib import Path
from types import SimpleNamespace

from work_order_agent.seed import read_campaign, read_owners

REPO = Path(__file__).parent.parent.parent
DATA = REPO / "data"


def as_json(value):
    """What a value looks like after a trip through the maintenance API."""
    return json.loads(json.dumps(value, default=str))


class FakeClient:
    """Has MaintenanceClient's five methods, and keeps what it is given in memory.

    `decide` is the maintenance planner acting through the page. It is not something
    the agent's real client can do.
    """

    def __init__(self, owner_id: str = "owner-north") -> None:
        with (DATA / "turbines.csv").open(newline="") as f:
            self.turbines = [
                {"id": r["turbine_id"], "lost_pct": float(r["lost_pct"])} for r in csv.DictReader(f)
            ]
        self.findings = as_json(read_campaign(DATA))
        owner = next(o for o in read_owners(DATA) if o["id"] == owner_id)
        self.guidance = as_json(
            {"owner": {"id": owner["id"], "name": owner["name"]}, "levels": owner["guidance"]}
        )
        self.drafts: list[dict] = []
        self.calls: list[str] = []

    async def list_turbines(self) -> list[dict]:
        self.calls.append("list_turbines")
        return as_json(self.turbines)

    async def list_findings(self) -> list[dict]:
        self.calls.append("list_findings")
        return as_json(self.findings)

    async def get_guidance(self) -> dict:
        self.calls.append("get_guidance")
        return as_json(self.guidance)

    async def list_draft_work_orders(self) -> list[dict]:
        self.calls.append("list_draft_work_orders")
        # The API's order: drafts that stop a turbine first, then by priority score.
        ordered = sorted(
            self.drafts, key=lambda d: (not d["stop_turbine"], -d["priority_score"], d["created"])
        )
        return as_json(ordered)

    async def create_draft_work_order(self, **draft) -> dict:
        self.calls.append("create_draft_work_order")
        on_turbine = {f["id"]: f["turbine_id"] for f in self.findings}
        taken = {i for d in self.drafts for i in d["finding_ids"]}
        for finding_id in draft["finding_ids"]:
            if on_turbine.get(finding_id) != draft["turbine_id"]:
                raise AssertionError(f"{finding_id} is not on {draft['turbine_id']}")
            if finding_id in taken:
                raise AssertionError(f"{finding_id} is already in a draft work order")
        if not draft["title"] or len(draft["title"]) > 200 or not draft["explanation"]:
            raise AssertionError("the API would refuse this title or explanation")
        saved = {
            "forced_by": None,
            "stop_turbine": False,
            "repair_by": None,
            "ungrouped": False,
            **draft,
            "id": str(uuid.uuid4()),
            "status": "undecided",
            "created": len(self.drafts),
        }
        saved = as_json(saved)  # dates arrive as text, as they do over HTTP
        self.drafts.append(saved)
        return dict(saved)

    def decide(self, draft_id: str, status: str = "approved") -> None:
        next(d for d in self.drafts if d["id"] == draft_id)["status"] = status

    def by_finding(self) -> dict[str, dict]:
        return {i: d for d in self.drafts for i in d["finding_ids"]}


def answer(groups: list[dict], input_tokens: int = 900, output_tokens: int = 400) -> dict:
    """What the grouping model hands back: the parsed groups and the raw message."""
    usage = {"input_tokens": input_tokens, "output_tokens": output_tokens}
    return {
        "parsed": {"groups": groups},
        "raw": SimpleNamespace(usage_metadata=usage),
        "parsing_error": None,
    }


class FakeModel:
    """Answers each call with the next reply. A reply is groups, an exception to raise,
    or a function of the findings the model was asked to group.
    """

    def __init__(self, *replies) -> None:
        self.replies = list(replies)
        self.inputs: list[list] = []

    def text(self, call: int = -1) -> str:
        return "\n".join(content for _, content in self.inputs[call])

    def facts(self, call: int = -1) -> dict:
        human = self.inputs[call][1][1]
        return json.loads(human.split("FACTS\n", 1)[1].split("\nEND FACTS", 1)[0])

    def asked_to_group(self, call: int = -1) -> list[dict]:
        return self.facts(call)["findings"]

    async def ainvoke(self, messages, config=None):
        self.inputs.append(list(messages))
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, BaseException):
            raise reply
        if callable(reply):
            reply = reply(self.asked_to_group())
        return reply if isinstance(reply, dict) else answer(reply)


def by_turbine(findings: list[dict]) -> list[dict]:
    """A correct grouping: the findings of each turbine together."""
    groups: dict[str, list[str]] = {}
    for finding in findings:
        groups.setdefault(finding["turbine_id"], []).append(finding["id"])
    return [
        {
            "finding_ids": ids,
            "title": f"Repair {len(ids)} on {turbine}",
            "explanation": f"These are on {turbine}.",
        }
        for turbine, ids in groups.items()
    ]
