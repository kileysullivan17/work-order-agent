"""Roles: what each one may do, enforced by the API on the request itself."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select

from work_order_agent.models import (
    Activity,
    Approval,
    DraftWorkOrder,
    InspectionFinding,
    Run,
    WorkOrder,
    Workspace,
)
from work_order_agent.workspaces import COOKIE, hash_token

from .conftest import agent_for, create_draft, draft_body, new_planner

V, P, A, G = "viewer", "planner", "admin", "agent"

# The table in docs/superpowers/specs/2026-12-24-sign-in-and-roles-design.md, written out
# again so a change to the code alone cannot change what is expected of it.
READS = (
    "/api/turbines",
    "/api/turbines/T01",
    "/api/inspection-findings",
    "/api/inspection-findings/F01",
    "/api/draft-work-orders",
    "/api/draft-work-orders/{draft}",
    "/api/work-orders",
    "/api/operating-guidance",
    "/api/workspace",
    "/api/runs/current",
)
TABLE = {
    **{("get", path, None): {V, P, A, G} for path in READS},
    ("post", "/api/runs", None): {P},
    ("put", "/api/workspace/owner", '{"owner_id": "owner-b"}'): {P, A},
    ("post", "/api/draft-work-orders", "draft"): {G},
    ("post", "/api/draft-work-orders/{draft}/approve", None): {P},
    ("post", "/api/draft-work-orders/{draft}/reject", None): {P},
    ("get", "/api/activity", None): {A},
    ("post", "/api/workspace/reset", None): {A},
    ("put", "/api/workspace/role", '{"role": "viewer"}'): {V, P, A},
}
CASES = [(*call, role, role in roles) for call, roles in TABLE.items() for role in (V, P, A, G)]


def become(client, role: str):
    r = client.put("/api/workspace/role", json={"role": role})
    assert r.status_code == 200, r.text
    return client


def workspace_id(db, client):
    token_hash = hash_token(client.cookies.get(COOKIE))
    return db.scalar(select(Workspace.id).where(Workspace.token_hash == token_hash))


def log(db, client) -> list[tuple]:
    db.expire_all()
    query = select(Activity).where(Activity.workspace_id == workspace_id(db, client)).order_by("id")
    return [(a.role, a.action, a.outcome) for a in db.scalars(query)]


def count(db, model, client) -> int:
    own = model.workspace_id == workspace_id(db, client)
    return db.scalar(select(func.count()).select_from(model).where(own))


@pytest.mark.parametrize(("method", "path", "body", "role", "allowed"), CASES)
def test_every_role_can_do_what_the_table_says_and_nothing_else(
    planner, method, path, body, role, allowed
):
    draft = create_draft(planner, finding_ids=["F01"])
    if role != G:
        become(planner, role)
    if body == "draft":
        sent = {"json": draft_body(finding_ids=["F02"])}
    else:
        sent = {"content": body, "headers": {"content-type": "application/json"}} if body else {}
    path = path.replace("{draft}", draft["id"])
    if role == G:
        with agent_for(planner) as agent:
            r = agent.request(method, path, **sent)
    else:
        r = planner.request(method, path, **sent)
    if allowed:
        # A run that does not exist yet is a 404, which is still an answer, not a refusal.
        assert r.status_code in (200, 201, 404), r.text
    else:
        assert r.status_code == 403, r.text


def test_the_table_covers_every_endpoint_that_works_in_a_workspace(app):
    spec = app.openapi()["paths"]
    api = {
        (method, path.replace("{draft_work_order_id}", "{draft}"))
        for path, item in spec.items()
        for method in item
        if path.startswith("/api/")
    }
    covered = {
        (m, p.replace("/T01", "/{turbine_id}").replace("/F01", "/{finding_id}"))
        for m, p, _ in TABLE
    }
    # Starting a workspace comes before any role; the stored example is the eval gate's.
    outside = {("post", "/api/workspace"), ("post", "/api/runs/{run_id}/example")}
    assert api - outside == covered


def test_a_new_workspace_starts_as_planner_and_says_what_that_allows(planner):
    seen = planner.get("/api/workspace").json()
    assert seen["role"] == "planner"
    assert "approve_draft" in seen["allowed"]
    assert "reset_workspace" not in seen["allowed"]


def test_a_refusal_changes_nothing_names_the_role_and_is_logged(planner, db):
    draft = create_draft(planner)
    become(planner, "admin")
    r = planner.post(f"/api/draft-work-orders/{draft['id']}/approve")
    assert r.status_code == 403
    assert "planner" in r.json()["detail"]
    assert count(db, WorkOrder, planner) == count(db, Approval, planner) == 0
    assert log(db, planner)[-1] == ("admin", "approve_draft", "refused")


def test_what_was_done_is_logged_once(planner, db):
    draft = create_draft(planner)
    before = len(log(db, planner))
    for _ in range(2):  # a double click
        planner.post(f"/api/draft-work-orders/{draft['id']}/approve")
    assert log(db, planner)[before:] == [("planner", "approve_draft", "done")]


def test_a_request_that_fails_is_not_logged_as_done(planner, db):
    before = log(db, planner)
    missing = "00000000-0000-4000-8000-000000000000"
    assert planner.post(f"/api/draft-work-orders/{missing}/approve").status_code == 404
    assert planner.put("/api/workspace/owner", json={"owner_id": "no"}).status_code == 422
    assert log(db, planner) == before


def test_an_admin_reads_the_log_newest_first_and_only_their_own(planner, other_planner):
    draft = create_draft(planner)
    planner.post(f"/api/draft-work-orders/{draft['id']}/reject")
    become(planner, "admin")
    lines = planner.get("/api/activity").json()
    assert [(x["role"], x["action"], x["outcome"]) for x in lines[:2]] == [
        ("planner", "switch_role", "done"),
        ("planner", "reject_draft", "done"),
    ]
    assert "T01" in lines[1]["detail"]
    become(other_planner, "admin")
    assert len(other_planner.get("/api/activity").json()) == 1


def test_an_unknown_role_is_refused(planner):
    for role in ("agent", "owner", ""):
        assert planner.put("/api/workspace/role", json={"role": role}).status_code == 422
    assert planner.get("/api/workspace").json()["role"] == "planner"


def test_a_role_belongs_to_one_workspace(planner, other_planner):
    become(planner, "viewer")
    assert other_planner.get("/api/workspace").json()["role"] == "planner"


def running(db, client) -> Run:
    run = Run(
        workspace_id=workspace_id(db, client),
        owner_id="owner-a",
        status="running",
        started_at=datetime.now(UTC),
    )
    db.add(run)
    db.commit()
    return run


def test_the_role_cannot_change_while_the_agent_is_running(planner, db):
    running(db, planner)
    assert planner.put("/api/workspace/role", json={"role": "viewer"}).status_code == 409
    assert planner.get("/api/workspace").json()["role"] == "planner"


def test_a_workspace_cannot_be_reset_while_the_agent_is_running(planner, db):
    become(planner, "admin")
    running(db, planner)
    assert planner.post("/api/workspace/reset").status_code == 409
    assert count(db, Run, planner) == 1


def test_a_reset_clears_both_owners_and_keeps_the_log_and_the_findings(planner, other_planner, db):
    create_draft(other_planner)
    for owner in ("owner-a", "owner-b"):
        planner.put("/api/workspace/owner", json={"owner_id": owner})
        draft = create_draft(planner)
        planner.post(f"/api/draft-work-orders/{draft['id']}/approve")
    become(planner, "admin")
    before = len(log(db, planner))

    assert planner.post("/api/workspace/reset").status_code == 200
    for model in (DraftWorkOrder, WorkOrder, Approval, Run):
        assert count(db, model, planner) == 0, model
    assert count(db, InspectionFinding, planner) == 3
    assert log(db, planner)[before:] == [("admin", "reset_workspace", "done")]
    assert len(other_planner.get("/api/draft-work-orders").json()) == 1

    become(planner, "planner")
    assert planner.post("/api/runs").status_code == 201


def test_the_log_goes_with_its_workspace(app, db):
    client = new_planner(app)
    become(client, "admin")
    own = workspace_id(db, client)
    db.delete(db.get(Workspace, own))
    db.commit()
    assert db.scalar(select(func.count()).where(Activity.workspace_id == own)) == 0
