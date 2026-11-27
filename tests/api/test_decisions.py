"""Approving and rejecting draft work orders: only the planner, once, in their own workspace."""

from sqlalchemy import func, select

from work_order_agent.models import Approval, DraftWorkOrder, WorkOrder

from .conftest import create_draft


def count(db, model, draft_id) -> int:
    column = model.id if model is DraftWorkOrder else model.draft_work_order_id
    return db.scalar(select(func.count()).select_from(model).where(column == draft_id))


def test_approving_creates_one_work_order_and_one_approval_by_the_planner(planner, db):
    draft = create_draft(planner)
    r = planner.post(f"/api/draft-work-orders/{draft['id']}/approve")
    assert r.status_code == 200
    work_order = r.json()
    assert work_order["draft_work_order_id"] == draft["id"]
    assert work_order["title"] == draft["title"]
    assert work_order["finding_ids"] == ["F01", "F02"]

    assert count(db, WorkOrder, draft["id"]) == 1
    approvals = db.scalars(select(Approval).where(Approval.draft_work_order_id == draft["id"]))
    approval = approvals.one()
    assert approval.actor == "planner"
    assert approval.decision == "approved"
    assert approval.edits is None
    assert planner.get(f"/api/draft-work-orders/{draft['id']}").json()["status"] == "approved"
    assert [w["id"] for w in planner.get("/api/work-orders").json()] == [work_order["id"]]


def test_approving_with_edits_applies_them_and_records_them(planner, db):
    draft = create_draft(planner)
    edits = {"title": "Repair blade A and blade B on T01", "repair_by": "2026-12-31"}
    r = planner.post(f"/api/draft-work-orders/{draft['id']}/approve", json=edits)
    assert r.status_code == 200
    assert r.json()["title"] == edits["title"]
    assert r.json()["repair_by"] == "2026-12-31"
    assert r.json()["description"] == draft["explanation"]
    approval = db.scalars(select(Approval).where(Approval.draft_work_order_id == draft["id"])).one()
    assert approval.edits == edits


def test_approving_the_same_draft_twice_makes_one_work_order_and_one_approval(planner, db):
    # Review Focus 5: a double click, or a replayed request.
    draft = create_draft(planner)
    first = planner.post(f"/api/draft-work-orders/{draft['id']}/approve")
    second = planner.post(
        f"/api/draft-work-orders/{draft['id']}/approve", json={"title": "A later edit"}
    )
    assert first.status_code == second.status_code == 200
    assert second.json() == first.json()
    assert count(db, WorkOrder, draft["id"]) == 1
    assert count(db, Approval, draft["id"]) == 1


def test_another_workspaces_draft_cannot_be_approved_or_rejected_or_read(
    planner, other_planner, db
):
    # Review Focus 1: the ID is real, but it belongs to someone else's workspace.
    draft = create_draft(planner)
    for action in ("approve", "reject"):
        r = other_planner.post(f"/api/draft-work-orders/{draft['id']}/{action}")
        assert r.status_code == 404
    assert other_planner.get(f"/api/draft-work-orders/{draft['id']}").status_code == 404
    assert other_planner.get("/api/draft-work-orders").json() == []

    assert count(db, WorkOrder, draft["id"]) == 0
    assert count(db, Approval, draft["id"]) == 0
    assert planner.get(f"/api/draft-work-orders/{draft['id']}").json()["status"] == "undecided"


def test_no_workspace_cookie_is_refused_everywhere(planner, visitor, db):
    draft = create_draft(planner)
    for action in ("approve", "reject"):
        assert visitor.post(f"/api/draft-work-orders/{draft['id']}/{action}").status_code == 401
    assert count(db, Approval, draft["id"]) == 0
    for path in (
        "/api/turbines",
        "/api/inspection-findings",
        "/api/draft-work-orders",
        "/api/work-orders",
        "/api/operating-guidance",
        "/api/workspace",
    ):
        assert visitor.get(path).status_code == 401, path


def test_a_made_up_cookie_is_refused(planner, visitor):
    draft = create_draft(planner)
    visitor.cookies.set("workspace", "not-a-real-workspace")
    assert visitor.post(f"/api/draft-work-orders/{draft['id']}/approve").status_code == 401


def test_rejecting_creates_no_work_order(planner, db):
    draft = create_draft(planner)
    r = planner.post(f"/api/draft-work-orders/{draft['id']}/reject")
    assert r.status_code == 200
    assert r.json()["status"] == "rejected"
    assert count(db, WorkOrder, draft["id"]) == 0
    decision = db.scalars(select(Approval).where(Approval.draft_work_order_id == draft["id"])).one()
    assert (decision.decision, decision.actor) == ("rejected", "planner")
    assert planner.get("/api/work-orders").json() == []

    again = planner.post(f"/api/draft-work-orders/{draft['id']}/reject")
    assert again.status_code == 200
    assert count(db, Approval, draft["id"]) == 1


def test_a_decided_draft_cannot_be_decided_the_other_way(planner, db):
    approved = create_draft(planner, finding_ids=["F01"])
    planner.post(f"/api/draft-work-orders/{approved['id']}/approve")
    assert planner.post(f"/api/draft-work-orders/{approved['id']}/reject").status_code == 409
    assert count(db, WorkOrder, approved["id"]) == 1

    rejected = create_draft(planner, finding_ids=["F02"])
    planner.post(f"/api/draft-work-orders/{rejected['id']}/reject")
    assert planner.post(f"/api/draft-work-orders/{rejected['id']}/approve").status_code == 409
    assert count(db, WorkOrder, rejected["id"]) == 0


def test_an_unknown_draft_is_404(planner):
    missing = "00000000-0000-4000-8000-000000000000"
    assert planner.post(f"/api/draft-work-orders/{missing}/approve").status_code == 404
    assert planner.get(f"/api/draft-work-orders/{missing}").status_code == 404
