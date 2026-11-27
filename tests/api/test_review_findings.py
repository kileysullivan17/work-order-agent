"""Behaviour the whole-branch review found missing or untested."""

import asyncio

from sqlalchemy import select

from work_order_agent.models import Approval, CampaignFinding
from work_order_agent.seed import seed_campaign, seed_owner, stale_owners
from work_order_agent.workspaces import COOKIE

from .conftest import CAMPAIGN, OWNERS, create_draft, same_database
from .test_decisions import count


def test_a_decision_is_saved_before_the_planner_is_told_it_was(app, planner, db):
    # The planner must not read "approved" while the approval is still uncommitted.
    draft = create_draft(planner)
    saved_when_answered = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        if message["type"] == "http.response.body" and not message.get("more_body"):
            saved_when_answered.append(count(db, Approval, draft["id"]))

    path = f"/api/draft-work-orders/{draft['id']}/approve"
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "https",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "headers": [
            (b"host", b"testserver"),
            (b"cookie", f"{COOKIE}={planner.cookies.get(COOKIE)}".encode()),
        ],
        "client": ("testclient", 50000),
        "server": ("testserver", 443),
    }
    asyncio.run(app(scope, receive, send))
    assert saved_when_answered == [1]


def test_an_edit_sent_as_null_leaves_the_draft_value_in_place(planner, db):
    draft = create_draft(planner, repair_by="2026-12-31")
    r = planner.post(
        f"/api/draft-work-orders/{draft['id']}/approve",
        json={"title": None, "description": None, "repair_by": None},
    )
    assert r.status_code == 200, r.text
    assert r.json()["title"] == draft["title"]
    assert r.json()["description"] == draft["explanation"]
    assert r.json()["repair_by"] == "2026-12-31"
    approval = db.scalars(select(Approval).where(Approval.draft_work_order_id == draft["id"])).one()
    assert approval.edits is None


def test_work_orders_belong_to_the_owner_their_draft_was_made_under(planner):
    under_a = create_draft(planner)
    order_a = planner.post(f"/api/draft-work-orders/{under_a['id']}/approve").json()
    assert order_a["owner_id"] == "owner-a"

    planner.put("/api/workspace/owner", json={"owner_id": "owner-b"})
    assert planner.get("/api/work-orders").json() == []
    under_b = create_draft(planner)
    order_b = planner.post(f"/api/draft-work-orders/{under_b['id']}/approve").json()
    assert [w["id"] for w in planner.get("/api/work-orders").json()] == [order_b["id"]]

    planner.put("/api/workspace/owner", json={"owner_id": "owner-a"})
    assert [w["id"] for w in planner.get("/api/work-orders").json()] == [order_a["id"]]


def test_a_draft_made_under_the_other_owner_cannot_be_read_or_decided(planner, db):
    draft = create_draft(planner)
    planner.put("/api/workspace/owner", json={"owner_id": "owner-b"})
    assert planner.get(f"/api/draft-work-orders/{draft['id']}").status_code == 404
    for action in ("approve", "reject"):
        assert planner.post(f"/api/draft-work-orders/{draft['id']}/{action}").status_code == 404
    assert count(db, Approval, draft["id"]) == 0


def test_the_guard_sees_one_database_behind_its_pooled_and_direct_addresses():
    direct = "postgresql://u:p@ep-one-two-abc123.c-4.us-west-2.aws.neon.tech/neondb?sslmode=require"
    pooled = "postgresql://u:p@ep-one-two-abc123-pooler.c-4.us-west-2.aws.neon.tech/neondb"
    other = "postgresql://u:p@ep-three-four-def456-pooler.c-4.us-west-2.aws.neon.tech/neondb"
    assert same_database(direct, pooled)
    assert same_database(pooled, "postgresql+psycopg://x:y@" + pooled.split("@")[1])
    assert not same_database(pooled, other)
    assert not same_database(direct, direct.replace("/neondb", "/other"))
    assert not same_database(direct, None)


def test_seeding_again_removes_a_finding_that_left_the_campaign(db):
    extra = CAMPAIGN[0] | {"id": "F99"}
    try:
        seed_campaign(db, [*CAMPAIGN, extra])
        db.flush()
        seed_campaign(db, CAMPAIGN)
        db.flush()
        ids = db.scalars(select(CampaignFinding.id).order_by(CampaignFinding.id)).all()
        assert ids == [f["id"] for f in CAMPAIGN]
    finally:
        db.rollback()


def test_the_seed_names_an_owner_that_is_in_the_database_but_not_in_the_files(db):
    try:
        seed_owner(db, {"id": "owner-gone", "name": "Gone", "guidance": []})
        db.flush()
        assert stale_owners(db, OWNERS) == ["owner-gone"]
        assert stale_owners(db, [*OWNERS, {"id": "owner-gone"}]) == []
    finally:
        db.rollback()
