"""The steps of a run, in the order the graph runs them.

Code does everything that has a right answer: it scores, applies the operating guidance,
checks the model's groups, orders the drafts and writes any draft the model had no part
in. The model only proposes groups and their explanations. No step decides a draft; the
client these steps are given has no way to.
"""

import asyncio
from dataclasses import asdict
from datetime import date
from typing import TypedDict

from langgraph.types import interrupt
from pydantic import BaseModel, Field, ValidationError

from ..guidance import apply_guidance
from ..scoring import PRODUCTION_POINTS, SEVERITY_POINTS, score_findings
from .prompts import build_messages, facts
from .tracing import trace_safely

MAX_ATTEMPTS = 2  # the first answer, and one retry
MAX_ERRORS_SHOWN = 20
TITLE_LIMIT = 200  # the maintenance API's


class Group(BaseModel):
    """One draft work order the model proposes. It has no field for a score or an order."""

    finding_ids: list[str] = Field(description="IDs of the inspection findings in this group.")
    title: str = Field(description="Short; names the turbine and the work.")
    explanation: str = Field(description="Why these findings belong together, citing figures.")


class Grouping(BaseModel):
    groups: list[Group]


class RunState(TypedDict, total=False):
    example: list[dict] | None  # stored groups to use in place of the model, if any
    findings: list[dict]
    turbines: list[dict]
    guidance: dict
    scored: dict[str, dict]  # finding ID to its score, in priority order
    forced: list[str]  # findings the operating guidance gave a draft of their own
    repair_by: dict[str, str]
    groupable: list[str]
    proposal: list[dict] | None
    errors: list[str]
    attempts: int
    grouping: str  # model, example, ungrouped, or none when nothing was left to group
    usage: dict[str, int]
    drafts: list[dict] | None
    undecided: list[str]


def check_groups(groups: list[dict], groupable: list[str], turbine_of: dict[str, str]) -> list[str]:
    """What is wrong with proposed groups, in words the model can act on. Empty when
    every finding to group is in exactly one group and every group can be saved.
    """
    errors = []
    seen: dict[str, int] = {}
    for number, group in enumerate(groups, start=1):
        ids = group["finding_ids"]
        if not ids:
            errors.append(f"group {number} holds no findings")
        for finding_id in ids:
            if finding_id not in groupable:
                errors.append(f"{finding_id} is not one of the inspection findings to group")
            seen[finding_id] = seen.get(finding_id, 0) + 1
        turbines = sorted({turbine_of[i] for i in ids if i in turbine_of})
        if len(turbines) > 1:
            errors.append(
                f"group {number} holds findings on more than one turbine ({', '.join(turbines)})"
            )
        if not group["title"].strip():
            errors.append(f"group {number} has no title")
        if not group["explanation"].strip():
            errors.append(f"group {number} has no explanation")
    for finding_id in groupable:
        count = seen.get(finding_id, 0)
        if count == 0:
            errors.append(f"{finding_id} is in no group")
        elif count > 1:
            errors.append(f"{finding_id} is in more than one group")
    return errors


def score_sentences(score: dict) -> str:
    """Where a finding's priority score comes from, in words a planner can check."""
    turbine, pct, standing = score["turbine_id"], score["lost_pct"], score["standing"]
    if standing <= 0:
        share, why = "none", f"no other turbine lost less production than {turbine}"
    elif standing >= 1:
        share, why = "all", f"{turbine} lost more production than every other turbine"
    else:
        share = f"{round(PRODUCTION_POINTS * standing, 1):g}"
        why = f"{turbine} lost more production than {standing:.0%} of the other turbines"
    floor = ", which counts as zero" if pct < 0 else ""
    return (
        f"The priority score is {score['priority_score']:.1f}: "
        f"{SEVERITY_POINTS[score['severity_level']]} points for severity level "
        f"{score['severity_level']}, plus {share} of a possible {PRODUCTION_POINTS} because "
        f"{why}. {turbine}'s lost production is {pct:.2f} percent of expected output{floor}."
    )


def forced_draft(forced: dict, finding: dict, score: dict, owner: str) -> dict:
    """The draft work order for a finding that stops its turbine, written without the model.

    The explanation leaves the repair-by date out: the draft carries it in its own field.
    """
    return {
        "turbine_id": forced["turbine_id"],
        "finding_ids": [forced["finding_id"]],
        "title": f"Stop {forced['turbine_id']} and repair {forced['finding_id']}",
        "explanation": (
            f"{finding['id']} on {finding['turbine_id']} ({finding['location']}) is a "
            f"severity level {finding['severity_level']} inspection finding. The operating "
            f"guidance of {owner} requires the turbine to stop at this level, so the finding "
            f"has a draft work order of its own. {score_sentences(score)}"
        ),
        "priority_score": score["priority_score"],
        "forced_by": forced["forced_by"],
        "stop_turbine": True,
        "repair_by": forced["repair_by"],
        "ungrouped": False,
    }


def one_group_each(state: RunState) -> list[dict]:
    """The fallback when grouping failed: every finding alone, explained from the figures."""
    by_id = {f["id"]: f for f in state["findings"]}
    groups = []
    for finding_id in state["groupable"]:
        finding = by_id[finding_id]
        groups.append(
            {
                "finding_ids": [finding_id],
                "title": f"Repair {finding_id} on {finding['turbine_id']}",
                "explanation": (
                    f"{finding_id} on {finding['turbine_id']} ({finding['location']}) is a "
                    f"severity level {finding['severity_level']} inspection finding. It "
                    "stands alone because grouping did not give a usable answer. "
                    f"{score_sentences(state['scored'][finding_id])}"
                ),
            }
        )
    return groups


def plan_drafts(groups: list[dict], state: RunState, ungrouped: bool) -> list[dict]:
    """Checked groups as the drafts to save, in the code's order.

    A draft's priority score is the highest among its findings, and its repair-by date the
    earliest. The model's answer supplies the title and the explanation and nothing else.
    """
    scored, repair_by = state["scored"], state["repair_by"]
    drafts = []
    for group in groups:
        ids = sorted(group["finding_ids"])
        dates = [repair_by[i] for i in ids if i in repair_by]
        drafts.append(
            {
                "turbine_id": scored[ids[0]]["turbine_id"],
                "finding_ids": ids,
                "title": group["title"].strip()[:TITLE_LIMIT],
                "explanation": group["explanation"].strip(),
                "priority_score": max(scored[i]["priority_score"] for i in ids),
                "forced_by": None,
                "stop_turbine": False,
                "repair_by": min(dates) if dates else None,
                "ungrouped": ungrouped,
            }
        )
    return sorted(drafts, key=lambda d: draft_order(d, scored))


def draft_order(draft: dict, scored: dict) -> tuple:
    """Highest priority score first; then the highest severity level; then finding ID."""
    return (
        -draft["priority_score"],
        -max(scored[i]["severity_level"] for i in draft["finding_ids"]),
        min(draft["finding_ids"]),
    )


def read_reply(reply) -> tuple[list[dict] | None, dict[str, int]]:
    """The groups in a model reply, or None when it does not have that shape, and the
    tokens the call used.
    """
    parsed, raw = reply, None
    if isinstance(reply, dict) and "parsed" in reply:
        parsed, raw = reply["parsed"], reply.get("raw")
    used = getattr(raw, "usage_metadata", None) or {}
    usage = {
        "input_tokens": int(used.get("input_tokens", 0)),
        "output_tokens": int(used.get("output_tokens", 0)),
    }
    try:
        grouping = Grouping.model_validate(parsed, from_attributes=True)
    except ValidationError:
        return None, usage
    return [group.model_dump() for group in grouping.groups], usage


def make_nodes(client, model, tracer=None) -> dict:
    """The graph's nodes, bound to one workspace's client and the grouping model."""

    async def save(drafts: list[dict]) -> None:
        for draft in drafts:
            repair_by = draft["repair_by"]
            await client.create_draft_work_order(
                **draft | {"repair_by": date.fromisoformat(repair_by) if repair_by else None}
            )

    async def load(state: RunState) -> dict:
        findings, turbines, guidance = await asyncio.gather(
            client.list_findings(), client.list_turbines(), client.get_guidance()
        )
        return {"findings": findings, "turbines": turbines, "guidance": guidance}

    async def score(state: RunState) -> dict:
        scored = score_findings(state["findings"], state["turbines"])
        return {"scored": {s.finding_id: asdict(s) for s in scored}}

    async def apply_guidance_node(state: RunState) -> dict:
        """Hard rules, in code. A finding that stops its turbine gets its draft here, before
        the model is asked anything, so it exists whatever the model does.
        """
        outcome = apply_guidance(state["findings"], state["guidance"])
        scored = state["scored"]
        by_id = {f["id"]: f for f in state["findings"]}
        owner = state["guidance"]["owner"]["name"]
        # A finding that already has a draft keeps it: a run started again, after one
        # that was cut off part way, takes up only what is left.
        existing = await client.list_draft_work_orders()
        drafted = {i for d in existing for i in d["finding_ids"]}
        forced = []
        for item in sorted(outcome.forced, key=lambda f: list(scored).index(f.finding_id)):
            if item.finding_id in drafted:
                continue
            as_dict = asdict(item) | {
                "repair_by": item.repair_by.isoformat() if item.repair_by else None
            }
            forced.append(
                forced_draft(as_dict, by_id[item.finding_id], scored[item.finding_id], owner)
            )
        await save(forced)
        return {
            "forced": [f.finding_id for f in outcome.forced],
            "repair_by": {i: day.isoformat() for i, day in outcome.repair_by.items()},
            "groupable": [i for i in outcome.groupable if i not in drafted],
        }

    async def group_and_explain(state: RunState) -> dict:
        attempt = state.get("attempts", 0) + 1
        groupable = state["groupable"]
        if not groupable:
            return {"proposal": [], "grouping": "none", "attempts": attempt}
        if state.get("example") is not None:
            return {"proposal": state["example"], "grouping": "example", "attempts": attempt}
        if model is None:
            return {
                "proposal": None,
                "errors": ["no grouping model is configured"],
                "grouping": "model",
                "attempts": attempt,
            }

        to_group = [f for f in state["findings"] if f["id"] in groupable]
        drafted = [f for f in state["findings"] if f["id"] not in groupable]
        given = facts(to_group, state["scored"], state["repair_by"], state["guidance"], drafted)
        messages = build_messages(given, state.get("errors", [])[:MAX_ERRORS_SHOWN])
        groups, usage, errors = None, {"input_tokens": 0, "output_tokens": 0}, []
        try:
            groups, usage = read_reply(await model.ainvoke(messages))
        except Exception as e:  # the provider is down, the key is wrong, the call timed out
            errors = [f"the model call failed ({type(e).__name__})"]
        else:
            if groups is None:
                errors = ["the answer could not be read as groups"]

        turbine_of = {f["id"]: f["turbine_id"] for f in state["findings"]}
        await trace_safely(
            tracer,
            attempt=attempt,
            messages=messages,
            groups=groups,
            usage=usage,
            errors=errors or check_groups(groups, groupable, turbine_of),
            owner_id=state["guidance"]["owner"]["id"],
        )
        before = state.get("usage", {})
        return {
            "proposal": groups,
            "errors": errors,
            "grouping": "model",
            "attempts": attempt,
            "usage": {key: before.get(key, 0) + used for key, used in usage.items()},
        }

    async def validate(state: RunState) -> dict:
        """Every finding to group is in exactly one group, and every ID exists. Otherwise
        one retry with the errors, then one draft for each finding, flagged ungrouped.
        """
        proposal = state.get("proposal")
        if proposal is None:
            errors = state.get("errors") or ["there was no answer"]
        else:
            turbine_of = {f["id"]: f["turbine_id"] for f in state["findings"]}
            errors = check_groups(proposal, state["groupable"], turbine_of)
        if not errors:
            return {"errors": [], "drafts": plan_drafts(proposal, state, ungrouped=False)}
        if state["grouping"] == "model" and state["attempts"] < MAX_ATTEMPTS:
            return {"errors": errors, "drafts": None}
        return {
            "errors": errors,
            "grouping": "ungrouped",
            "drafts": plan_drafts(one_group_each(state), state, ungrouped=True),
        }

    async def save_drafts(state: RunState) -> dict:
        await save(state["drafts"])
        return {}

    async def await_planner(state: RunState) -> dict:
        """Stop until the maintenance planner decides. Each decision resumes the run, which
        looks again; it ends when no draft is undecided.
        """
        drafts = await client.list_draft_work_orders()
        undecided = [d["id"] for d in drafts if d["status"] == "undecided"]
        if undecided:
            interrupt({"undecided": undecided})
        return {"undecided": undecided}

    return {
        "load": load,
        "score": score,
        "apply_guidance": apply_guidance_node,
        "group_and_explain": group_and_explain,
        "validate": validate,
        "save_drafts": save_drafts,
        "await_planner": await_planner,
    }
