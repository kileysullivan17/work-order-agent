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

from .conftest import BASE_URL, new_planner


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
    asked = db.scalar(select(RunDay.started).where(RunDay.day == datetime.now(UTC).date())) or 0
    # Leave no transaction open: the first run's one-time checkpoint setup waits for them.
    db.rollback()
    return asked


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


def test_the_owner_cannot_be_switched_while_a_run_is_in_progress(app, planner):
    # Review finding: a switch during the model call saved drafts under the other owner.
    switched = []

    def switches_owner_mid_run(findings):
        r = planner.put("/api/workspace/owner", json={"owner_id": "owner-b"})
        switched.append(r.status_code)
        return by_turbine(findings)

    app.state.grouping_model = FakeModel(switches_owner_mid_run)
    run = planner.post("/api/runs")
    assert run.status_code == 201
    assert switched == [409]
    assert planner.get("/api/workspace").json()["owner_id"] == "owner-a"
    assert [d["finding_ids"] for d in drafts(planner)] == [["F03"], ["F01", "F02"]]
    assert {d["owner_id"] for d in drafts(planner)} == {"owner-a"}

    # Once the run has stopped at the interrupt, the owner can be switched again.
    assert planner.put("/api/workspace/owner", json={"owner_id": "owner-b"}).status_code == 200
    assert drafts(planner) == []


def test_a_run_works_round_a_finding_that_already_has_a_draft(planner, model):
    # Review finding: a group overlapping an existing draft failed the run on every start.
    existing = planner.post(
        "/api/draft-work-orders",
        json={
            "turbine_id": "T01",
            "finding_ids": ["F01"],
            "title": "Repair F01",
            "explanation": "One finding on T01.",
            "priority_score": 43.0,
        },
    ).json()
    r = planner.post("/api/runs")
    assert r.status_code == 201, r.text
    assert r.json()["status"] == "awaiting_planner"
    assert [f["id"] for f in model.asked_to_group()] == ["F02"]
    listed = drafts(planner)
    assert sorted(i for d in listed for i in d["finding_ids"]) == ["F01", "F02", "F03"]
    assert existing["id"] in [d["id"] for d in listed]


def test_a_run_reads_as_complete_even_when_the_last_resume_failed(planner, monkeypatch):
    # Review finding: the status stayed awaiting_planner with nothing left to decide.
    planner.post("/api/runs")
    forced, grouped = drafts(planner)
    planner.post(f"/api/draft-work-orders/{forced['id']}/approve")

    async def broken(*args, **kwargs):
        raise RuntimeError("the checkpointer is unreachable")

    with monkeypatch.context() as patch:
        patch.setattr(runs, "advance", broken)
        r = planner.post(f"/api/draft-work-orders/{grouped['id']}/reject")
    assert r.status_code == 200  # the decision is the planner's and is saved regardless
    assert planner.get("/api/runs/current").json()["status"] == "complete"
    assert planner.post("/api/runs").json()["status"] == "complete"


GATE = {"X-Eval-Gate-Key": "the-gate-key-of-this-test"}


@pytest.fixture
def gate(app):
    """The service knows the eval gate's key, as a deployed one does."""
    app.state.eval_gate_key = GATE["X-Eval-Gate-Key"]
    yield GATE
    app.state.eval_gate_key = None


def stored_examples(db) -> int:
    db.rollback()
    stored = db.scalar(select(func.count()).select_from(ExampleRun))
    db.rollback()
    return stored


def test_a_gate_run_takes_no_place_under_the_daily_cap(app, model, db, gate):
    db.execute(delete(ExampleRun))
    db.commit()
    app.state.daily_run_cap = asked_today(db)  # reached: a visitor would be refused

    r = new_planner(app).post("/api/runs", headers=gate)
    assert r.status_code == 201, r.text
    assert r.json()["grouping"] == "model"
    assert len(model.inputs) == 1
    assert asked_today(db) == app.state.daily_run_cap


def test_a_gate_run_becomes_the_stored_example_only_when_it_is_kept(app, model, db, gate):
    db.execute(delete(ExampleRun))
    db.commit()
    first = new_planner(app)
    run = first.post("/api/runs", headers=gate).json()
    assert run["grouping"] == "model"
    assert stored_examples(db) == 0

    kept = TestClient(app, base_url=BASE_URL).post(f"/api/runs/{run['id']}/example", headers=gate)
    assert kept.status_code == 204, kept.text
    assert stored_examples(db) == 1

    # A visitor past the cap is now served the gate run's groups.
    app.state.daily_run_cap = asked_today(db)
    second = new_planner(app)
    assert second.post("/api/runs").json()["grouping"] == "example"
    assert [d["explanation"] for d in drafts(second)] == [d["explanation"] for d in drafts(first)]


def test_a_gate_run_that_is_not_kept_leaves_the_stored_example_as_it_was(app, db, gate):
    run = new_planner(app).post("/api/runs").json()
    assert run["grouping"] == "model"
    stored_at = select(ExampleRun.stored_at).where(ExampleRun.owner_id == run["owner_id"])
    db.rollback()
    before = db.scalar(stored_at)
    assert before is not None

    assert new_planner(app).post("/api/runs", headers=gate).status_code == 201
    db.rollback()
    assert db.scalar(stored_at) == before


@pytest.mark.parametrize("configured", ["another-key", None])
def test_a_gate_key_the_service_does_not_hold_is_refused(app, model, db, configured):
    app.state.eval_gate_key = configured
    try:
        planner = new_planner(app)
        r = planner.post("/api/runs", headers=GATE)
        assert r.status_code == 403
        assert model.inputs == []
        assert planner.get("/api/runs/current").status_code == 404

        run = planner.post("/api/runs").json()
        assert planner.post(f"/api/runs/{run['id']}/example", headers=GATE).status_code == 403
        assert planner.post(f"/api/runs/{run['id']}/example").status_code == 403
    finally:
        app.state.eval_gate_key = None


def test_only_a_run_the_model_grouped_can_be_kept_as_the_example(app, db, gate):
    client = TestClient(app, base_url=BASE_URL)
    missing = "00000000-0000-4000-8000-000000000000"
    assert client.post(f"/api/runs/{missing}/example", headers=gate).status_code == 404

    app.state.grouping_model = None
    run = new_planner(app).post("/api/runs", headers=gate).json()
    assert run["grouping"] == "ungrouped"
    before = stored_examples(db)
    assert client.post(f"/api/runs/{run['id']}/example", headers=gate).status_code == 409
    assert stored_examples(db) == before
