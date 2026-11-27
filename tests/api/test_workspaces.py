"""Workspaces: each visitor's private, freshly seeded copy of the inspection campaign."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update

from work_order_agent.models import DraftWorkOrder, InspectionFinding, Workspace
from work_order_agent.workspaces import COOKIE, IDLE_LIMIT, hash_token, remove_idle_workspaces

from .conftest import BASE_URL, CAMPAIGN, create_draft, new_planner


def test_a_new_cookie_gets_a_freshly_seeded_workspace(planner, other_planner):
    assert planner.cookies.get(COOKIE) != other_planner.cookies.get(COOKIE)
    for client in (planner, other_planner):
        findings = client.get("/api/inspection-findings").json()
        assert [f["id"] for f in findings] == [f["id"] for f in CAMPAIGN]
        assert client.get("/api/draft-work-orders").json() == []
        assert client.get("/api/work-orders").json() == []


def test_one_workspaces_drafts_do_not_appear_in_another(planner, other_planner):
    create_draft(planner)
    assert len(planner.get("/api/draft-work-orders").json()) == 1
    assert other_planner.get("/api/draft-work-orders").json() == []
    # The other workspace can still draft its own copy of the same findings.
    create_draft(other_planner)


def test_the_cookie_is_hidden_from_scripts_and_the_token_is_not_stored(visitor, db):
    r = visitor.post("/api/workspace")
    assert r.status_code == 201
    header = r.headers["set-cookie"].lower()
    assert "httponly" in header and "secure" in header and "samesite=lax" in header
    token = visitor.cookies.get(COOKIE)
    assert len(token) >= 32
    assert db.scalar(select(func.count()).where(Workspace.token_hash == token)) == 0


def test_asking_for_a_workspace_again_keeps_the_one_you_have(planner):
    before = planner.cookies.get(COOKIE)
    create_draft(planner)
    r = planner.post("/api/workspace")
    assert r.status_code == 200
    assert planner.cookies.get(COOKIE) == before
    assert len(planner.get("/api/draft-work-orders").json()) == 1


def test_a_finding_from_the_campaign_reads_back_in_full(planner):
    finding = planner.get("/api/inspection-findings/F02").json()
    assert finding == {
        "id": "F02",
        "turbine_id": "T01",
        "location": "blade B, tip",
        "severity_level": 4,
        "description": "Invented test finding two.",
        "found_on": "2026-05-04",
    }
    assert planner.get("/api/inspection-findings/F99").status_code == 404


def test_turbines_carry_the_lost_production_table(planner):
    turbines = planner.get("/api/turbines").json()
    assert [t["id"] for t in turbines] == [f"T{n:02d}" for n in range(1, 22)]
    t11 = planner.get("/api/turbines/T11").json()
    assert t11["lost_pct"] == 3.02
    assert set(t11) == {
        "id",
        "baseline_from",
        "baseline_to",
        "assessed_from",
        "assessed_to",
        "records_assessed",
        "expected_mwh",
        "actual_mwh",
        "lost_mwh",
        "lost_pct",
        "farm_curve_lost_pct",
    }
    assert planner.get("/api/turbines/T99").status_code == 404


def own(client):
    """Selects the workspace a client's cookie belongs to."""
    return Workspace.token_hash == hash_token(client.cookies.get(COOKIE))


def age(db, client, idle: timedelta) -> None:
    """Set a workspace's last request to `idle` ago."""
    db.execute(update(Workspace).where(own(client)).values(last_seen_at=datetime.now(UTC) - idle))
    db.commit()


def test_a_workspace_idle_for_seven_days_is_removed_with_everything_in_it(app, db):
    idle = new_planner(app)
    draft = create_draft(idle)
    idle.post(f"/api/draft-work-orders/{draft['id']}/approve")
    age(db, idle, IDLE_LIMIT + timedelta(minutes=1))

    # The next new workspace triggers the clean-up.
    new_planner(app)

    assert idle.get("/api/inspection-findings").status_code == 401
    assert db.scalar(select(func.count()).where(DraftWorkOrder.id == draft["id"])) == 0
    orphans = select(func.count()).where(
        InspectionFinding.workspace_id.not_in(select(Workspace.id))
    )
    assert db.scalar(orphans) == 0


def test_a_workspace_idle_for_just_under_seven_days_is_kept(app, db):
    recent = new_planner(app)
    age(db, recent, IDLE_LIMIT - timedelta(minutes=1))
    assert remove_idle_workspaces(db, datetime.now(UTC)) == 0
    db.commit()
    assert recent.get("/api/inspection-findings").status_code == 200


def test_using_a_workspace_resets_its_idle_time(app, db):
    client = new_planner(app)
    age(db, client, IDLE_LIMIT - timedelta(hours=2))
    assert client.get("/api/turbines").status_code == 200
    db.expire_all()
    last_seen = db.scalar(select(Workspace.last_seen_at).where(own(client)))
    assert datetime.now(UTC) - last_seen < timedelta(minutes=5)


def test_base_url_is_https_because_the_cookie_is_secure():
    assert BASE_URL.startswith("https://")
