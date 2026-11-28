"""Runs of the agent through the API: started by the planner's request, stopped at the
interrupt, resumed by each decision. The grouping model is a fake; Postgres is real.
"""

import json
from datetime import UTC, datetime

import pytest
from agent.fakes import FakeModel, by_turbine
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select

from work_order_agent.api import runs
from work_order_agent.app import create_app
from work_order_agent.models import Approval, ExampleRun, Run, RunDay, WorkOrder, Workspace
from work_order_agent.workspaces import COOKIE, hash_token

from .conftest import new_planner


@pytest.fixture(autouse=True)
def service(app):
    """Each test gets a fake grouping model, no tracer and a cap far out of reach."""
    before = (app.state.grouping_model, app.state.tracer, app.state.daily_run_cap)
    app.state.grouping_model = FakeModel(by_turbine)
    app.state.tracer = None
    app.state.daily_run_cap = 1_000_000
    yield app
    app.state.grouping_model, app.state.tracer, app.state.daily_run_cap = before


@pytest.fixture
def model(app) -> FakeModel:
    return app.state.grouping_model


def workspace_of(db, client) -> Workspace:
    token_hash = hash_token(client.cookies.get(COOKIE))
    return db.scalar(select(Workspace).where(Workspace.token_hash == token_hash))


def count(db, table, workspace) -> int:
    db.expire_all()
    return db.scalar(
        select(func.count()).select_from(table).where(table.workspace_id == workspace.id)
    )


def asked_today(db) -> int:
    db.rollback()
    return db.scalar(select(RunDay.started).where(RunDay.day == datetime.now(UTC).date())) or 0


def drafts(client) -> list[dict]:
    return client.get("/api/draft-work-orders").json()


def test_starting_a_run_saves_the_drafts_and_waits_for_the_planner(planner, model, db):
    r = planner.post("/api/runs")
    assert r.status_code == 201, r.text
    run = r.json()
    assert run["status"] == "awaiting_planner"
    assert run["grouping"] == "model"
    assert run["owner_id"] == "owner-a"

    # Owner A stops the turbine at level 5: F03 is forced; F01 and F02 share T01.
    listed = drafts(planner)
    assert [d["finding_ids"] for d in listed] == [["F03"], ["F01", "F02"]]
    assert [d["stop_turbine"] for d in listed] == [True, False]
    assert listed[0]["forced_by"].startswith("Owner A, severity level 5")
    assert {d["status"] for d in listed} == {"undecided"}
    assert len(model.inputs) == 1

    # The run decided nothing: no approval and no work order exists.
    workspace = workspace_of(db, planner)
    assert count(db, Approval, workspace) == 0
    assert count(db, WorkOrder, workspace) == 0
    assert planner.get("/api/work-orders").json() == []
    assert planner.get("/api/runs/current").json() == run


def test_starting_again_returns_the_same_run_and_asks_the_model_nothing(planner, model):
    first = planner.post("/api/runs")
    again = planner.post("/api/runs")
    assert (first.status_code, again.status_code) == (201, 200)
    assert again.json() == first.json()
    assert len(model.inputs) == 1
    assert len(drafts(planner)) == 2


def test_a_run_needs_a_workspace_and_a_database(visitor):
    assert visitor.post("/api/runs").status_code == 401
    assert visitor.get("/api/runs/current").status_code == 401
    assert TestClient(create_app(database_url=None)).post("/api/runs").status_code == 503


def test_there_is_no_current_run_before_one_is_started(planner):
    assert planner.get("/api/runs/current").status_code == 404


def test_each_decision_resumes_the_run_and_it_ends_when_none_is_undecided(planner, db):
    planner.post("/api/runs")
    forced, grouped = drafts(planner)

    assert planner.post(f"/api/draft-work-orders/{forced['id']}/approve").status_code == 200
    assert planner.get("/api/runs/current").json()["status"] == "awaiting_planner"

    assert planner.post(f"/api/draft-work-orders/{grouped['id']}/reject").status_code == 200
    assert planner.get("/api/runs/current").json()["status"] == "complete"

    # Only the planner's own two decisions exist.
    workspace = workspace_of(db, planner)
    approvals = db.scalars(select(Approval).where(Approval.workspace_id == workspace.id)).all()
    assert sorted(a.decision for a in approvals) == ["approved", "rejected"]
    assert {a.actor for a in approvals} == {"planner"}
    assert count(db, WorkOrder, workspace) == 1


def test_approving_twice_makes_one_work_order_and_one_approval(planner, model, db):
    # Review Focus 5: a double click, and with it a second resume of the run.
    planner.post("/api/runs")
    forced, grouped = drafts(planner)
    first = planner.post(f"/api/draft-work-orders/{forced['id']}/approve")
    again = planner.post(f"/api/draft-work-orders/{forced['id']}/approve")
    assert (first.status_code, again.status_code) == (200, 200)
    assert again.json() == first.json()

    workspace = workspace_of(db, planner)
    assert count(db, WorkOrder, workspace) == 1
    assert count(db, Approval, workspace) == 1
    assert planner.get("/api/runs/current").json()["status"] == "awaiting_planner"
    assert [d["status"] for d in drafts(planner)] == ["approved", "undecided"]
    assert len(model.inputs) == 1  # resuming never groups again


def test_a_decision_with_no_run_is_still_saved(planner):
    r = planner.post(
        "/api/draft-work-orders",
        json={
            "turbine_id": "T02",
            "finding_ids": ["F03"],
            "title": "Repair F03",
            "explanation": "One finding on T02.",
            "priority_score": 80.0,
        },
    )
    assert planner.post(f"/api/draft-work-orders/{r.json()['id']}/approve").status_code == 200
    assert planner.get("/api/runs/current").status_code == 404


def test_each_owner_has_its_own_run(planner, model):
    under_a = planner.post("/api/runs").json()
    planner.put("/api/workspace/owner", json={"owner_id": "owner-b"})
    assert planner.get("/api/runs/current").status_code == 404

    r = planner.post("/api/runs")
    assert r.status_code == 201
    under_b = r.json()
    assert under_b["id"] != under_a["id"] and under_b["owner_id"] == "owner-b"
    # Owner B stops the turbine at level 4 too: F03 and F02 are forced, F01 is left.
    listed = drafts(planner)
    assert [d["finding_ids"] for d in listed] == [["F03"], ["F02"], ["F01"]]
    assert [d["stop_turbine"] for d in listed] == [True, True, False]

    planner.put("/api/workspace/owner", json={"owner_id": "owner-a"})
    assert planner.get("/api/runs/current").json() == under_a
    assert len(model.inputs) == 2


def test_over_the_daily_cap_a_stored_example_is_served_and_the_run_says_so(app, model, db):
    app.state.daily_run_cap = asked_today(db) + 1
    first, second = new_planner(app), new_planner(app)

    assert first.post("/api/runs").json()["grouping"] == "model"
    assert asked_today(db) == app.state.daily_run_cap

    r = second.post("/api/runs")
    assert r.status_code == 201
    assert r.json()["grouping"] == "example"
    assert r.json()["status"] == "awaiting_planner"
    assert len(model.inputs) == 1  # the second run asked the model nothing
    assert asked_today(db) == app.state.daily_run_cap

    def shown(client):
        return [(d["finding_ids"], d["title"], d["explanation"]) for d in drafts(client)]

    assert shown(second) == shown(first)


def test_over_the_daily_cap_with_no_example_stored_the_run_is_refused(app, model, db):
    db.execute(delete(ExampleRun))
    db.commit()
    app.state.daily_run_cap = asked_today(db)
    planner = new_planner(app)

    r = planner.post("/api/runs")
    assert r.status_code == 429
    assert "limit" in r.json()["detail"]
    assert model.inputs == []
    assert planner.get("/api/runs/current").status_code == 404
    assert drafts(planner) == []


def test_the_cap_counts_runs_across_workspaces(app, db):
    before = asked_today(db)
    for _ in range(2):
        assert new_planner(app).post("/api/runs").status_code == 201
    assert asked_today(db) == before + 2


def test_with_no_model_the_planner_still_gets_every_finding(app, planner, db):
    db.execute(delete(ExampleRun))
    db.commit()
    app.state.grouping_model = None
    before = asked_today(db)

    r = planner.post("/api/runs")
    assert r.status_code == 201
    assert r.json()["grouping"] == "ungrouped"
    listed = drafts(planner)
    assert [d["finding_ids"] for d in listed] == [["F03"], ["F02"], ["F01"]]
    assert [d["ungrouped"] for d in listed] == [False, True, True]
    # Nothing was asked of a model, so nothing counts against the cap or becomes the example.
    assert asked_today(db) == before
    assert db.scalar(select(func.count()).select_from(ExampleRun)) == 0


def test_a_run_that_fails_part_way_can_be_started_again(planner, monkeypatch, db):
    def broken(*args, **kwargs):
        raise RuntimeError("the graph could not be built")

    with monkeypatch.context() as patch:
        patch.setattr(runs, "build_graph", broken)
        r = planner.post("/api/runs")
    assert r.status_code == 502
    assert "again" in r.json()["detail"]
    assert planner.get("/api/runs/current").json()["status"] == "failed"

    r = planner.post("/api/runs")
    assert r.status_code == 201
    assert r.json()["status"] == "awaiting_planner"
    assert count(db, Run, workspace_of(db, planner)) == 1


class Recorder:
    def __init__(self) -> None:
        self.records = []

    def record(self, **record) -> None:
        self.records.append(record)


def test_a_trace_holds_nothing_about_the_visitor(app, planner, db):
    app.state.tracer = Recorder()
    run = planner.post("/api/runs").json()
    traced = json.dumps(app.state.tracer.records, default=str)
    assert "F01" in traced and "owner-a" in traced
    workspace = workspace_of(db, planner)
    for private in (planner.cookies.get(COOKIE), str(workspace.id), run["id"]):
        assert private not in traced
