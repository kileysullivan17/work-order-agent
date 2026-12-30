"""Creating draft work orders, choosing the owner, and reading operating guidance."""

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext

from work_order_agent.models import Base

from .conftest import agent_for, create_draft, draft_body


def test_a_draft_reads_back_as_created_and_undecided(planner):
    draft = create_draft(planner, forced_by="Owner A: level 5 stops the turbine", stop_turbine=True)
    assert draft["status"] == "undecided"
    assert draft["finding_ids"] == ["F01", "F02"]
    assert draft["owner_id"] == "owner-a"
    assert draft["priority_score"] == 61.5
    assert draft["stop_turbine"] is True
    assert draft["ungrouped"] is False
    assert planner.get(f"/api/draft-work-orders/{draft['id']}").json() == draft


def test_drafts_are_listed_by_priority_score_highest_first(planner):
    low = create_draft(planner, finding_ids=["F01"], priority_score=10.0)
    high = create_draft(planner, finding_ids=["F02"], priority_score=90.0)
    mid = create_draft(planner, turbine_id="T02", finding_ids=["F03"], priority_score=50.0)
    listed = [d["id"] for d in planner.get("/api/draft-work-orders").json()]
    assert listed == [high["id"], mid["id"], low["id"]]


def test_drafts_that_stop_a_turbine_are_listed_first_whatever_their_score(planner):
    # Kiley's decision of 2026-11-27: stops first, then by priority score.
    high = create_draft(planner, finding_ids=["F02"], priority_score=90.0)
    stop = create_draft(
        planner, turbine_id="T02", finding_ids=["F03"], priority_score=55.0, stop_turbine=True
    )
    low = create_draft(planner, finding_ids=["F01"], priority_score=10.0)
    listed = [d["id"] for d in planner.get("/api/draft-work-orders").json()]
    assert listed == [stop["id"], high["id"], low["id"]]


def test_a_draft_must_name_findings_that_exist_on_its_turbine(planner):
    cases = [
        draft_body(finding_ids=["F01", "F99"]),  # no such finding
        draft_body(finding_ids=["F01", "F03"]),  # F03 is on T02
        draft_body(turbine_id="T99"),  # no such turbine
        draft_body(finding_ids=[]),  # nothing to repair
        draft_body(finding_ids=["F01", "F01"]),  # the same finding twice
    ]
    for body in cases:
        with agent_for(planner) as agent:
            assert agent.post("/api/draft-work-orders", json=body).status_code == 422, body
    assert planner.get("/api/draft-work-orders").json() == []


def test_a_finding_cannot_be_in_two_drafts_under_the_same_owner(planner):
    create_draft(planner, finding_ids=["F01"])
    with agent_for(planner) as agent:
        r = agent.post("/api/draft-work-orders", json=draft_body(finding_ids=["F01", "F02"]))
    assert r.status_code == 409
    assert len(planner.get("/api/draft-work-orders").json()) == 1


def test_the_workspace_starts_under_the_first_owner_and_can_switch(planner):
    workspace = planner.get("/api/workspace").json()
    assert workspace["owner_id"] == "owner-a"
    assert [o["id"] for o in workspace["owners"]] == ["owner-a", "owner-b"]

    r = planner.put("/api/workspace/owner", json={"owner_id": "owner-b"})
    assert r.status_code == 200
    assert r.json()["owner_id"] == "owner-b"
    assert planner.put("/api/workspace/owner", json={"owner_id": "nobody"}).status_code == 422
    assert planner.get("/api/workspace").json()["owner_id"] == "owner-b"


def test_operating_guidance_follows_the_chosen_owner(planner):
    a = planner.get("/api/operating-guidance").json()
    assert a["owner"] == {"id": "owner-a", "name": "Owner A"}
    assert [g["severity_level"] for g in a["levels"]] == [1, 2, 3, 4, 5]
    assert [g["stop_turbine"] for g in a["levels"]] == [False, False, False, False, True]

    planner.put("/api/workspace/owner", json={"owner_id": "owner-b"})
    b = planner.get("/api/operating-guidance").json()
    assert [g["stop_turbine"] for g in b["levels"]] == [False, False, False, True, True]
    assert a["levels"][3]["repair_within_days"] != b["levels"][3]["repair_within_days"]


def test_drafts_belong_to_the_owner_they_were_made_under(planner):
    under_a = create_draft(planner)
    planner.put("/api/workspace/owner", json={"owner_id": "owner-b"})
    assert planner.get("/api/draft-work-orders").json() == []
    # The same findings can be drafted again under the other owner.
    under_b = create_draft(planner)
    assert under_b["owner_id"] == "owner-b"

    planner.put("/api/workspace/owner", json={"owner_id": "owner-a"})
    assert [d["id"] for d in planner.get("/api/draft-work-orders").json()] == [under_a["id"]]


def test_the_migrations_build_exactly_the_tables_the_models_describe(engine):
    def ours(obj, name, type_, reflected, compare_to) -> bool:
        # LangGraph's checkpointer makes and upgrades its own checkpoint tables.
        table = name if type_ == "table" else getattr(getattr(obj, "table", None), "name", "")
        return not (table or "").startswith("checkpoint")

    with engine.connect() as conn:
        context = MigrationContext.configure(conn, opts={"include_object": ours})
        diff = compare_metadata(context, Base.metadata)
    assert diff == []
