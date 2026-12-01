"""The agent's graph, run against a maintenance system in memory and a model that answers
what each test tells it to.
"""

import asyncio
import json
import re
from datetime import date

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from work_order_agent.agent.graph import NODES, build_graph
from work_order_agent.agent.prompts import SYSTEM
from work_order_agent.guidance import apply_guidance
from work_order_agent.scoring import score_findings

from .fakes import FakeClient, FakeModel, answer, by_turbine

THREAD = "3f6c1c1e-1111-4222-8333-444455556666"
NORTH_FORCED = ["F06", "F17"]
SOUTH_FORCED = ["F04", "F06", "F11", "F17", "F19", "F20", "F28"]


class Run:
    """One run of the graph that a test can start, then resume as the planner decides."""

    def __init__(self, client, model, *, example=None, tracer=None) -> None:
        self.client, self.model, self.example = client, model, example
        self.graph = build_graph(client, model, InMemorySaver(), tracer=tracer)
        self.config = {"configurable": {"thread_id": THREAD}}

    def start(self) -> dict:
        return asyncio.run(self.graph.ainvoke({"example": self.example}, self.config))

    def resume(self) -> dict:
        return asyncio.run(self.graph.ainvoke(Command(resume="the planner decided"), self.config))


def started(owner="owner-north", *replies, **kw) -> tuple[Run, dict]:
    run = Run(FakeClient(owner), FakeModel(*(replies or [by_turbine])), **kw)
    return run, run.start()


def waiting_for(result: dict) -> list[str]:
    """The undecided draft work orders a stopped run is waiting on."""
    (stop,) = result["__interrupt__"]
    return stop.value["undecided"]


def scores(client) -> dict:
    return {s.finding_id: s for s in score_findings(client.findings, client.turbines)}


def code_order(client) -> list[str]:
    """The order the code gives the saved drafts, worked out here from the score alone:
    drafts that stop a turbine first, then by priority score.
    """
    scored = scores(client)

    def key(draft):
        of = [scored[i] for i in draft["finding_ids"]]
        return (
            not draft["stop_turbine"],
            -max(s.priority_score for s in of),
            -max(s.severity_level for s in of),
            min(draft["finding_ids"]),
        )

    return [d["id"] for d in sorted(client.drafts, key=key)]


def test_the_graph_has_the_planned_nodes_in_order():
    assert NODES == (
        "load",
        "score",
        "apply_guidance",
        "group_and_explain",
        "validate",
        "save_drafts",
        "await_planner",
    )
    graph = build_graph(FakeClient(), FakeModel([]), InMemorySaver())
    assert set(NODES) <= set(graph.get_graph().nodes)


def test_the_run_stops_at_the_interrupt_with_drafts_saved_and_nothing_decided():
    run, result = started()
    client = run.client

    # Every inspection finding is in exactly one draft work order.
    drafted = [i for d in client.drafts for i in d["finding_ids"]]
    assert sorted(drafted) == sorted(f["id"] for f in client.findings)
    assert len(drafted) == 30

    # The run is waiting for the planner on every draft, and has decided none itself.
    assert sorted(waiting_for(result)) == sorted(d["id"] for d in client.drafts)
    assert {d["status"] for d in client.drafts} == {"undecided"}
    assert set(client.calls) == {
        "list_turbines",
        "list_findings",
        "get_guidance",
        "create_draft_work_order",
        "list_draft_work_orders",
    }
    assert result["grouping"] == "model"
    assert len(run.model.inputs) == 1


def duplicated(findings):
    groups = by_turbine(findings)
    groups[1]["finding_ids"].append(groups[0]["finding_ids"][0])
    return groups


def omitted(findings):
    return by_turbine(findings[:-1])


def invented(findings):
    groups = by_turbine(findings)
    groups[0]["finding_ids"].append("F99")
    return groups


def mixed_turbines(findings):
    groups = by_turbine(findings)
    groups[0]["finding_ids"] += groups.pop(1)["finding_ids"]
    return groups


def no_explanation(findings):
    groups = by_turbine(findings)
    groups[0]["explanation"] = "  "
    return groups


def takes_a_forced_finding(findings):
    groups = by_turbine(findings)
    groups.append({"finding_ids": ["F06"], "title": "Repair F06", "explanation": "On T05."})
    return groups


BAD_ANSWERS = {
    duplicated: "is in more than one group",
    omitted: "is in no group",
    invented: "F99 is not one of the inspection findings to group",
    mixed_turbines: "holds findings on more than one turbine",
    no_explanation: "has no explanation",
    takes_a_forced_finding: "F06 is not one of the inspection findings to group",
}


@pytest.mark.parametrize("bad", BAD_ANSWERS, ids=lambda f: f.__name__)
def test_a_bad_answer_gets_one_retry_that_is_told_what_was_wrong(bad):
    # Review Focus 2, first half.
    run, result = started("owner-north", bad, by_turbine)
    assert len(run.model.inputs) == 2
    assert BAD_ANSWERS[bad] in run.model.text(1)
    assert BAD_ANSWERS[bad] not in run.model.text(0)
    assert result["grouping"] == "model"
    assert not any(d["ungrouped"] for d in run.client.drafts)
    assert len(run.client.by_finding()) == 30


@pytest.mark.parametrize("bad", BAD_ANSWERS, ids=lambda f: f.__name__)
def test_a_second_bad_answer_gives_one_draft_for_each_finding_flagged_ungrouped(bad):
    # Review Focus 2, second half.
    run, result = started("owner-north", bad, bad)
    client = run.client
    assert len(run.model.inputs) == 2  # one retry, never a third call
    assert result["grouping"] == "ungrouped"

    by_finding = client.by_finding()
    assert sorted(by_finding) == sorted(f["id"] for f in client.findings)
    assert all(len(d["finding_ids"]) == 1 for d in client.drafts)
    for finding_id, draft in by_finding.items():
        forced = finding_id in NORTH_FORCED
        assert draft["ungrouped"] is not forced, finding_id
        assert draft["title"] and draft["explanation"]
    assert len(waiting_for(result)) == 30
    assert client.by_finding()["F01"]["priority_score"] == scores(client)["F01"].priority_score


def test_an_answer_that_cannot_be_read_counts_as_a_bad_answer():
    unreadable = {"parsed": None, "raw": None, "parsing_error": ValueError("not the shape")}
    run, result = started("owner-north", unreadable, {"parsed": {"groups": "all"}, "raw": None})
    assert len(run.model.inputs) == 2
    assert result["grouping"] == "ungrouped"
    assert len(run.client.by_finding()) == 30


@pytest.mark.parametrize("model", [FakeModel(RuntimeError("the provider is down")), None])
def test_forced_drafts_exist_even_when_the_model_call_fails(model):
    run = Run(FakeClient("owner-south"), model)
    result = run.start()
    client = run.client

    forced = [d for d in client.drafts if d["stop_turbine"]]
    assert sorted(d["finding_ids"][0] for d in forced) == SOUTH_FORCED
    assert all(d["forced_by"] and not d["ungrouped"] for d in forced)
    # Everything else still reaches the planner, one finding to a draft.
    assert result["grouping"] == "ungrouped"
    assert len(client.by_finding()) == 30
    assert len(waiting_for(result)) == 30
    if model is not None:
        assert len(model.inputs) == 2


def test_forced_drafts_are_saved_before_the_model_is_asked_anything():
    client = FakeClient("owner-south")
    seen = []

    def looks_first(findings):
        seen.append(sorted(d["finding_ids"][0] for d in client.drafts))
        return by_turbine(findings)

    Run(client, FakeModel(looks_first)).start()
    assert seen == [SOUTH_FORCED]


def test_a_forced_draft_is_written_in_code_from_the_guidance_and_the_score():
    run, _ = started("owner-south")
    client = run.client
    outcome = apply_guidance(client.findings, client.guidance)
    for forced in outcome.forced:
        draft = client.by_finding()[forced.finding_id]
        assert draft["finding_ids"] == [forced.finding_id]
        assert draft["turbine_id"] == forced.turbine_id
        assert draft["stop_turbine"] is True
        assert draft["forced_by"] == forced.forced_by
        assert draft["repair_by"] == forced.repair_by.isoformat()
        assert draft["priority_score"] == scores(client)[forced.finding_id].priority_score

    f28 = client.by_finding()["F28"]  # level 4 on T12: 55 + 20 x 0.65 = 68.0
    assert f28["title"] == "Stop T12 and repair F28"
    for figure in ("severity level 4", "68.0", "0.50 percent", "South Owner"):
        assert figure in f28["explanation"], figure
    f17 = client.by_finding()["F17"]  # T19 beat its baseline
    assert "-1.52 percent" in f17["explanation"] and "counts as zero" in f17["explanation"]


def test_a_code_written_explanation_says_in_plain_words_where_the_score_comes_from():
    run, _ = started("owner-south")
    told = {i: run.client.by_finding()[i]["explanation"] for i in ("F28", "F17", "F11")}
    # F28, level 4 on T12: 55 + 20 x 0.65. No formula, and no word a planner must look up.
    assert "55 points for severity level 4" in told["F28"]
    assert "13 of a possible 20" in told["F28"]
    assert "T12 lost more production than 65% of the other turbines" in told["F28"]
    # F17 is on T19, which lost nothing.
    assert "none of a possible 20" in told["F17"]
    assert "no other turbine lost less production than T19" in told["F17"]
    # F11 is on T11, which lost the most.
    assert "all of a possible 20" in told["F11"]
    assert "T11 lost more production than every other turbine" in told["F11"]
    for text in told.values():
        assert "standing" not in text and "×" not in text


@pytest.mark.parametrize("owner", ["owner-north", "owner-south"])
def test_a_code_written_explanation_leaves_the_repair_by_date_to_the_draft(owner):
    """The draft carries the date in its own field, and the page shows it beside the text."""
    run = Run(FakeClient(owner), None)  # no model: every explanation is written in code
    run.start()
    assert len(run.client.drafts) == 30
    for draft in run.client.drafts:
        assert not re.search(r"\d{4}-\d{2}-\d{2}", draft["explanation"]), draft["explanation"]
        assert "repair" not in draft["explanation"].lower(), draft["explanation"]


def test_the_grouping_model_is_told_to_leave_the_repair_by_date_out():
    assert "Never write a repair-by date" in SYSTEM
    cited = SYSTEM.split("Cite the figures you rely on")[1].split("\n- ")[0]
    assert "repair" not in cited


def test_the_model_is_given_the_scores_but_only_the_findings_it_may_group():
    run, _ = started("owner-south")
    asked = {f["id"]: f for f in run.model.asked_to_group()}
    scored = scores(run.client)
    outcome = apply_guidance(run.client.findings, run.client.guidance)

    assert sorted(asked) == sorted(outcome.groupable)
    assert not set(asked) & set(SOUTH_FORCED)
    for finding_id, fact in asked.items():
        assert fact["priority_score"] == scored[finding_id].priority_score
        # Lost production belongs to the turbine, so it is not listed under a finding.
        assert "lost_production_pct" not in fact
        assert fact["repair_by"] == outcome.repair_by[finding_id].isoformat()
    assert "68.0" not in run.model.text()  # F28 is forced; the model never sees it
    assert "59.0" in run.model.text()  # F07, level 3 on T08


def test_lost_production_is_given_for_each_turbine_not_for_each_finding():
    run, _ = started("owner-south")
    facts = run.model.facts()
    lost = {t["id"]: t["lost_pct"] for t in run.client.turbines}
    listed = {f["turbine_id"] for f in facts["findings"]}
    assert {t["id"] for t in facts["turbines"]} == listed
    for turbine in facts["turbines"]:
        assert turbine["lost_production_pct"] == lost[turbine["id"]]
    assert "never of a finding" in run.model.text()


def test_the_model_is_told_which_findings_on_its_turbines_are_already_drafted():
    # F17 (level 5) stops T19, so only F18 on T19 is left to group. Without being told
    # about F17 the model has written "the only finding on T19", which is false.
    run, _ = started("owner-north")
    facts = run.model.facts()
    drafted = {f["id"]: f for f in facts["already_drafted"]}
    assert "F17" in drafted and "F18" not in drafted
    assert drafted["F17"]["turbine_id"] == "T19"
    assert drafted["F17"]["severity_level"] == 5
    assert set(drafted["F17"]) == {"id", "turbine_id", "location", "severity_level"}
    # Only findings on turbines the model is grouping, and none it may group.
    listed = {f["turbine_id"] for f in facts["findings"]}
    assert {f["turbine_id"] for f in facts["already_drafted"]} <= listed
    assert not set(drafted) & {f["id"] for f in facts["findings"]}
    assert "only finding on its turbine" in run.model.text()


def test_the_saved_order_is_the_codes_whatever_the_model_says():
    def scrambled(findings):
        groups = list(reversed(by_turbine(findings)))
        for place, group in enumerate(groups):
            group["priority_score"] = 1000.0 - place  # not the model's to set
            group["stop_turbine"] = True
            group["repair_by"] = "2030-01-01"
        return groups

    for owner in ("owner-north", "owner-south"):
        run, _ = started(owner, scrambled)
        client = run.client
        listed = asyncio.run(client.list_draft_work_orders())
        assert [d["id"] for d in listed] == code_order(client)

        scored = scores(client)
        for draft in client.drafts:
            of = [scored[i].priority_score for i in draft["finding_ids"]]
            assert draft["priority_score"] == max(of)
            assert draft["stop_turbine"] is (draft["forced_by"] is not None)
            assert draft["repair_by"] != "2030-01-01"
        # Drafts that stop a turbine come first, then the highest score.
        stops = [d["stop_turbine"] for d in listed]
        assert stops == sorted(stops, reverse=True)
        rest = [d["priority_score"] for d in listed if not d["stop_turbine"]]
        assert rest == sorted(rest, reverse=True)


def test_a_grouped_draft_takes_its_highest_score_and_its_earliest_repair_by_date():
    run, _ = started("owner-north")
    client = run.client
    t11 = client.by_finding()["F11"]  # F11 (4), F12 (2), F13 (1), F14 (2), all on T11
    assert sorted(t11["finding_ids"]) == ["F11", "F12", "F13", "F14"]
    assert t11["priority_score"] == 75.0
    # Level 4 under North Owner: 60 days from 2021-09-27. F13 (level 1) has no date at all.
    assert t11["repair_by"] == date(2021, 11, 26).isoformat()

    t16 = client.by_finding()["F21"]
    if t16["finding_ids"] == ["F21"]:  # a level 1 alone: no repair-by date under North
        assert t16["repair_by"] is None


def test_each_decision_resumes_the_run_and_it_ends_when_no_draft_is_undecided():
    run, result = started()
    client = run.client
    waiting = waiting_for(result)
    drafts_saved = len(client.drafts)

    client.decide(waiting[0], "approved")
    result = run.resume()
    assert sorted(waiting_for(result)) == sorted(waiting[1:])

    client.decide(waiting[1], "rejected")
    result = run.resume()
    assert sorted(waiting_for(result)) == sorted(waiting[2:])

    for draft_id in waiting[2:]:
        client.decide(draft_id)
    result = run.resume()
    assert "__interrupt__" not in result
    assert result["undecided"] == []

    # Resuming never groups again and never saves again.
    assert len(run.model.inputs) == 1
    assert len(client.drafts) == drafts_saved


def test_resuming_twice_for_one_decision_changes_nothing():
    # Review Focus 5, the agent's half: a replayed resume decides nothing and saves nothing.
    run, result = started()
    client = run.client
    waiting = waiting_for(result)
    client.decide(waiting[0])
    calls_before = len(client.calls)
    first = run.resume()
    again = run.resume()
    assert sorted(waiting_for(first)) == sorted(waiting_for(again)) == sorted(waiting[1:])
    assert len(client.drafts) == len(waiting)
    assert [d["status"] for d in client.drafts].count("approved") == 1
    assert set(client.calls[calls_before:]) == {"list_draft_work_orders"}


def test_a_stored_example_is_used_in_place_of_the_model():
    example = by_turbine([f for f in FakeClient().findings if f["id"] not in NORTH_FORCED])
    model = FakeModel(RuntimeError("must not be called"))
    run = Run(FakeClient(), model, example=example)
    result = run.start()
    assert model.inputs == []
    assert result["grouping"] == "example"
    assert len(run.client.by_finding()) == 30
    assert not any(d["ungrouped"] for d in run.client.drafts)


def test_a_stored_example_that_no_longer_fits_falls_back_to_ungrouped():
    run = Run(FakeClient(), FakeModel(RuntimeError("must not be called")), example=[])
    result = run.start()
    assert run.model.inputs == []
    assert result["grouping"] == "ungrouped"
    assert len(run.client.by_finding()) == 30


def test_when_every_finding_is_forced_the_model_is_not_asked():
    client = FakeClient("owner-south")
    client.findings = [f for f in client.findings if f["id"] in SOUTH_FORCED]
    model = FakeModel(RuntimeError("must not be called"))
    result = Run(client, model).start()
    assert model.inputs == []
    assert len(client.drafts) == len(SOUTH_FORCED)
    assert len(waiting_for(result)) == len(SOUTH_FORCED)


def test_starting_over_does_not_draft_a_finding_twice():
    # A run that failed part way is started again from the top.
    client = FakeClient("owner-south")
    Run(client, FakeModel(by_turbine)).start()
    saved = len(client.drafts)
    graph = build_graph(client, FakeModel(by_turbine), InMemorySaver())
    again = asyncio.run(
        graph.ainvoke({"example": None}, {"configurable": {"thread_id": "another"}})
    )
    assert len(client.drafts) == saved
    assert len(waiting_for(again)) == saved


class Recorder:
    def __init__(self, fail: bool = False) -> None:
        self.records, self.fail = [], fail

    def record(self, **record) -> None:
        self.records.append(record)
        if self.fail:
            raise RuntimeError("tracing is down")


def test_a_trace_holds_finding_ids_scores_groups_and_token_usage_and_no_visitor_detail():
    tracer = Recorder()
    run, _ = started("owner-north", duplicated, by_turbine, tracer=tracer)
    assert [r["attempt"] for r in tracer.records] == [1, 2]
    first, second = tracer.records

    text = json.dumps(second, default=str)
    for expected in ("F07", "59.0", "T08"):
        assert expected in text
    assert second["usage"] == {"input_tokens": 900, "output_tokens": 400}
    assert sorted(i for g in second["groups"] for i in g["finding_ids"]) == sorted(
        f["id"] for f in run.model.asked_to_group()
    )
    assert second["errors"] == [] and first["errors"]
    assert set(second) == {"attempt", "messages", "groups", "usage", "errors", "owner_id"}
    # Nothing that identifies a visitor or their run.
    assert THREAD not in json.dumps(tracer.records, default=str)


def test_a_tracing_failure_never_fails_a_run():
    tracer = Recorder(fail=True)
    run, result = started("owner-north", tracer=tracer)
    assert tracer.records
    assert result["grouping"] == "model"
    assert len(run.client.by_finding()) == 30


def test_token_usage_is_added_up_across_attempts():
    _, result = started(
        "owner-north", answer(duplicated(FakeClient().findings), 100, 10), by_turbine
    )
    assert result["usage"] == {"input_tokens": 1000, "output_tokens": 410}


def one_each(findings):
    return [
        {"finding_ids": [f["id"]], "title": f"Repair {f['id']}", "explanation": "Alone."}
        for f in findings
    ]


def test_starting_over_after_a_partial_save_groups_only_what_is_left():
    # Review finding: a second start whose groups overlapped saved drafts failed every time.
    client = FakeClient("owner-north")
    Run(client, FakeModel(by_turbine)).start()
    kept = [d for d in client.drafts if d["turbine_id"] != "T11"]
    lost = sorted(i for d in client.drafts if d["turbine_id"] == "T11" for i in d["finding_ids"])
    client.drafts = kept  # the first run was cut off before T11's draft was saved

    model = FakeModel(one_each)  # and this time the model groups differently
    graph = build_graph(client, model, InMemorySaver())
    again = asyncio.run(graph.ainvoke({"example": None}, {"configurable": {"thread_id": "two"}}))

    assert sorted(f["id"] for f in model.asked_to_group()) == lost
    assert sorted(client.by_finding()) == sorted(f["id"] for f in client.findings)
    assert len(client.by_finding()) == 30
    assert len(waiting_for(again)) == len(client.drafts)
