"""The web page at /: what the maintenance planner sees and does, through the test client.

The page is server-rendered HTML with plain forms. The grouping model is a fake.
"""

import html
import json
import re
from datetime import UTC, datetime, timedelta

import pytest
from agent.fakes import FakeModel, by_turbine
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from work_order_agent.app import create_app
from work_order_agent.models import Approval, ExampleRun, Run, WorkOrder, Workspace
from work_order_agent.web import view
from work_order_agent.workspaces import COOKIE, hash_token

from .conftest import BASE_URL, create_draft

CREDIT = (
    "Clerc, A., &amp; Lingkan, E. (2026). Hill of Towie wind farm open dataset "
    "(Version 2.1.0). Zenodo. https://doi.org/10.5281/zenodo.22662930. Released by RES on "
    "behalf of TRIG, CC BY 4.0. Derived figures computed by Kiley Sullivan."
)


@pytest.fixture(autouse=True)
def service(app):
    before = (app.state.grouping_model, app.state.tracer, app.state.daily_run_cap)
    app.state.grouping_model = FakeModel(by_turbine)
    app.state.tracer = None
    app.state.daily_run_cap = 1_000_000
    yield app
    app.state.grouping_model, app.state.tracer, app.state.daily_run_cap = before


@pytest.fixture
def visitor(app) -> TestClient:
    return TestClient(app, base_url=BASE_URL, follow_redirects=True)


@pytest.fixture
def page(visitor) -> TestClient:
    """A planner who has opened the page once, so holds a workspace cookie."""
    assert visitor.get("/").status_code == 200
    return visitor


def text_of(markup: str) -> str:
    """The page as a reader sees it: no tags, entities decoded, whitespace collapsed."""
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", markup)).split())


def card(markup: str, draft_id: str) -> str:
    """The markup of one draft work order."""
    start = markup.index(f'id="draft-{draft_id}"')
    end = markup.find('id="draft-', start + 1)
    return markup[start : end if end != -1 else markup.index("</main>")]


def drafts(client) -> list[dict]:
    return client.get("/api/draft-work-orders").json()


def test_the_first_visit_starts_a_workspace_and_shows_the_campaign(visitor):
    r = visitor.get("/")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")
    assert visitor.cookies.get(COOKIE)
    assert visitor.get("/api/workspace").json()["owner_id"] == "owner-a"

    seen = text_of(r.text)
    assert "3 inspection findings" in seen
    assert "No draft work orders yet" in seen
    assert 'action="/run"' in r.text


def test_the_page_carries_the_credit_and_says_the_findings_are_invented(page):
    r = page.get("/")
    assert CREDIT in r.text
    seen = text_of(r.text)
    assert "The inspection findings are invented" in seen
    assert "They do not cause the lost production measured on these turbines" in seen


def test_each_visit_renews_the_cookie_and_keeps_the_workspace(page):
    token = page.cookies.get(COOKIE)
    r = page.get("/")
    assert COOKIE in r.headers.get("set-cookie", "")
    assert page.cookies.get(COOKIE) == token


def test_starting_a_run_lists_the_drafts_in_the_order_the_api_gives(page):
    r = page.post("/run")
    assert r.status_code == 200  # redirected back to the page
    listed = drafts(page)
    assert [d["finding_ids"] for d in listed] == [["F03"], ["F01", "F02"]]

    positions = [r.text.index(f'id="draft-{d["id"]}"') for d in listed]
    assert positions == sorted(positions)

    stop = text_of(card(r.text, listed[0]["id"]))
    assert "T02" in stop
    assert "F03" in stop
    assert "Severity level 5" in stop
    assert "Stop the turbine" in stop
    assert listed[0]["forced_by"] in stop
    assert f"{listed[0]['priority_score']:g}" in stop

    grouped = card(r.text, listed[1]["id"])
    seen = text_of(grouped)
    assert "T01" in seen
    assert "F01" in seen and "F02" in seen
    assert "Invented test finding one." in seen
    assert listed[1]["explanation"] in seen
    assert "Stop the turbine" not in seen
    assert f'action="/drafts/{listed[1]["id"]}/approve"' in grouped
    assert f'action="/drafts/{listed[1]["id"]}/reject"' in grouped
    assert "No draft work orders yet" not in text_of(r.text)


def test_the_repair_by_date_is_shown_against_the_inspection_date(page):
    page.post("/run")
    listed = drafts(page)
    # Owner A, level 4: repair within 100 days of the inspection on 4 May 2026.
    seen = text_of(card(page.get("/").text, listed[1]["id"]))
    assert "Repair within 100 days of the inspection" in seen
    assert "12 August 2026" in seen


def test_a_card_shows_its_repair_by_date_once(page, app):
    app.state.grouping_model = None  # every explanation is written in code
    page.post("/run")
    html = page.get("/").text
    dated = [d for d in drafts(page) if d["repair_by"]]
    assert dated
    for draft in dated:
        seen = text_of(card(html, draft["id"]))
        assert seen.count("Repair within") == 1
        assert draft["repair_by"] not in seen  # not again inside the explanation


def test_approving_on_the_page_creates_the_work_order(page, db):
    page.post("/run")
    first, second = drafts(page)
    r = page.post(f"/drafts/{first['id']}/approve")
    assert r.status_code == 200
    assert [d["status"] for d in drafts(page)] == ["approved", "undecided"]
    orders = page.get("/api/work-orders").json()
    assert [o["draft_work_order_id"] for o in orders] == [first["id"]]

    decided = card(r.text, first["id"])
    assert "Approved" in text_of(decided)
    assert "/approve" not in decided and "/reject" not in decided
    assert f'action="/drafts/{second["id"]}/approve"' in r.text

    approval = db.scalar(select(Approval).where(Approval.draft_work_order_id == first["id"]))
    assert approval.actor == "planner"
    assert approval.edits is None


def test_approving_with_edits_records_only_what_the_planner_changed(page, db):
    page.post("/run")
    draft = drafts(page)[1]
    form = {
        "title": "Repair both blade findings in one visit",
        "description": draft["explanation"],  # left as it was
        "repair_by": draft["repair_by"],  # left as it was
    }
    r = page.post(f"/drafts/{draft['id']}/approve", data=form)
    assert r.status_code == 200

    order = db.scalar(select(WorkOrder).where(WorkOrder.draft_work_order_id == draft["id"]))
    assert order.title == "Repair both blade findings in one visit"
    assert order.description == draft["explanation"]
    approval = db.scalar(select(Approval).where(Approval.draft_work_order_id == draft["id"]))
    assert approval.edits == {"title": "Repair both blade findings in one visit"}
    assert "Repair both blade findings in one visit" in text_of(card(r.text, draft["id"]))


def test_an_edit_the_api_refuses_changes_nothing_and_says_so(page):
    page.post("/run")
    draft = drafts(page)[1]
    r = page.post(f"/drafts/{draft['id']}/approve", data={"repair_by": "not a date"})
    assert r.status_code == 200
    assert "could not be saved" in text_of(r.text)
    assert drafts(page)[1]["status"] == "undecided"


def test_rejecting_on_the_page_creates_no_work_order(page):
    page.post("/run")
    first, _ = drafts(page)
    r = page.post(f"/drafts/{first['id']}/reject")
    assert r.status_code == 200
    assert drafts(page)[0]["status"] == "rejected"
    assert page.get("/api/work-orders").json() == []
    assert "Rejected" in text_of(card(r.text, first["id"]))


def test_deciding_every_draft_completes_the_run(page):
    page.post("/run")
    first, second = drafts(page)
    page.post(f"/drafts/{first['id']}/approve")
    r = page.post(f"/drafts/{second['id']}/reject")
    assert page.get("/api/runs/current").json()["status"] == "complete"
    assert "Every draft work order is decided" in text_of(r.text)


def test_another_workspaces_draft_cannot_be_decided_from_the_page(page, other_planner):
    theirs = create_draft(other_planner)
    for action in ("approve", "reject"):
        r = page.post(f"/drafts/{theirs['id']}/{action}")
        assert r.status_code == 200
        assert "no longer in this workspace" in text_of(r.text)
    assert other_planner.get(f"/api/draft-work-orders/{theirs['id']}").json()["status"] == (
        "undecided"
    )
    assert other_planner.get("/api/work-orders").json() == []


def test_a_decision_with_no_workspace_cookie_is_refused(app):
    stranger = TestClient(app, base_url=BASE_URL, follow_redirects=False)
    r = stranger.post("/drafts/00000000-0000-0000-0000-000000000000/approve")
    assert r.status_code == 401
    assert COOKIE not in r.headers.get("set-cookie", "")


def test_switching_the_owner_shows_that_owners_guidance_and_drafts(page):
    page.post("/run")
    before = text_of(page.get("/").text)
    assert "Operating guidance of Owner A" in before

    r = page.post("/owner", data={"owner_id": "owner-b"})
    assert r.status_code == 200
    assert page.get("/api/workspace").json()["owner_id"] == "owner-b"
    seen = text_of(r.text)
    assert "Operating guidance of Owner B" in seen
    assert "No draft work orders yet" in seen
    assert 'id="draft-' not in r.text

    # Owner B stops the turbine at level 4 as well, so F02 is forced too.
    page.post("/run")
    assert [d["stop_turbine"] for d in drafts(page)] == [True, True, False]


def test_an_owner_that_does_not_exist_is_not_chosen(page):
    r = page.post("/owner", data={"owner_id": "nobody"})
    assert r.status_code == 200
    assert page.get("/api/workspace").json()["owner_id"] == "owner-a"


def test_past_the_days_limit_with_no_example_the_page_says_so(page, app, db):
    db.execute(delete(ExampleRun))  # other tests' runs stored one
    db.commit()
    app.state.daily_run_cap = 0
    r = page.post("/run")
    assert r.status_code == 200
    assert "Today's limit on new runs is reached" in text_of(r.text)
    assert drafts(page) == []


def test_a_run_from_the_stored_example_says_so(page, app, other_planner):
    # Only the eval gate's run can be stored as the example.
    app.state.eval_gate_key = "the-gate-key-of-this-test"
    try:
        gate = {"X-Eval-Gate-Key": app.state.eval_gate_key}
        run = other_planner.post("/api/runs", headers=gate).json()
        assert other_planner.post(f"/api/runs/{run['id']}/example", headers=gate).status_code == 204
    finally:
        app.state.eval_gate_key = None
    app.state.daily_run_cap = 0
    r = page.post("/run")
    assert page.get("/api/runs/current").json()["grouping"] == "example"
    assert "stored example run" in text_of(r.text)
    assert len(drafts(page)) == 2


def test_a_run_that_falls_back_says_the_findings_are_ungrouped(page, app):
    app.state.grouping_model = None
    r = page.post("/run")
    assert page.get("/api/runs/current").json()["grouping"] == "ungrouped"
    assert "Grouping failed" in text_of(r.text)
    assert len(drafts(page)) == 3


def test_what_the_model_wrote_is_shown_as_text_never_as_markup(page):
    create_draft(
        page,
        title="<script>alert(1)</script>",
        explanation='<img src=x onerror="alert(2)"> and so on',
    )
    r = page.get("/")
    assert "<script>alert(1)</script>" not in r.text
    assert "<img src=x" not in r.text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in r.text


def levels_file(tmp_path, status: str):
    path = tmp_path / "severity_levels.json"
    levels = [{"severity_level": 5, "name": "Critical", "wording": "Stop."}]
    path.write_text(json.dumps({"status": status, "levels": levels}))
    return path


def test_the_severity_wording_is_marked_as_a_draft_until_it_is_approved(
    page, tmp_path, monkeypatch
):
    monkeypatch.setattr(view, "SEVERITY_LEVELS", levels_file(tmp_path, "draft"))
    seen = text_of(page.get("/").text)
    assert "Severity level 5, Critical" in seen
    assert "Draft wording" in seen

    monkeypatch.setattr(view, "SEVERITY_LEVELS", levels_file(tmp_path, "approved"))
    seen = text_of(page.get("/").text)
    assert "Severity level 5, Critical" in seen
    assert "Draft wording" not in seen


def test_without_the_severity_file_the_levels_are_shown_by_number(page, tmp_path, monkeypatch):
    monkeypatch.setattr(view, "SEVERITY_LEVELS", tmp_path / "missing.json")
    r = page.get("/")
    assert r.status_code == 200
    seen = text_of(r.text)
    assert "Severity level 5" in seen
    assert "Critical" not in seen and "Draft wording" not in seen


def run_of(db, client) -> Run:
    token_hash = hash_token(client.cookies.get(COOKIE))
    workspace = db.scalar(select(Workspace).where(Workspace.token_hash == token_hash))
    db.expire_all()
    return db.scalar(select(Run).where(Run.workspace_id == workspace.id))


def test_a_run_under_way_shows_no_start_button(page, db):
    token_hash = hash_token(page.cookies.get(COOKIE))
    workspace = db.scalar(select(Workspace).where(Workspace.token_hash == token_hash))
    db.add(
        Run(
            workspace_id=workspace.id,
            owner_id="owner-a",
            status="running",
            started_at=datetime.now(UTC),
        )
    )
    db.commit()
    r = page.get("/")
    assert "The agent is working" in text_of(r.text)
    assert 'action="/run"' not in r.text


def test_a_run_that_was_cut_off_can_be_started_again_from_the_page(page, db):
    token_hash = hash_token(page.cookies.get(COOKIE))
    workspace = db.scalar(select(Workspace).where(Workspace.token_hash == token_hash))
    db.add(
        Run(
            workspace_id=workspace.id,
            owner_id="owner-a",
            status="running",
            started_at=datetime.now(UTC) - timedelta(minutes=30),
        )
    )
    db.commit()
    r = page.get("/")
    assert "The run was cut off" in text_of(r.text)
    assert 'action="/run"' in r.text

    page.post("/run")
    assert run_of(db, page).status == "awaiting_planner"
    assert len(drafts(page)) == 2


def test_a_failed_run_that_saved_some_drafts_can_be_started_again_from_the_page(page, db):
    page.post("/run")
    run = run_of(db, page)
    run.status = "failed"
    db.commit()

    r = page.get("/")  # no notice in the address: the page itself says the run failed
    assert "The run failed part way" in text_of(r.text)
    assert 'action="/run"' in r.text
    assert 'id="draft-' in r.text

    page.post("/run")
    assert run_of(db, page).status == "awaiting_planner"
    assert 'action="/run"' not in page.get("/").text


def test_with_no_database_the_page_says_so():
    client = TestClient(create_app(database_url=None), base_url=BASE_URL)
    r = client.get("/")
    assert r.status_code == 503
    assert r.headers["content-type"].startswith("text/html")
    assert "No database is configured" in text_of(r.text)


def test_the_page_routes_stay_out_of_the_api_documentation(app):
    paths = TestClient(app, base_url=BASE_URL).get("/openapi.json").json()["paths"]
    assert not [p for p in paths if not p.startswith(("/api/", "/health"))]


def test_each_decision_button_says_which_draft_it_decides(page):
    page.post("/run")
    first, second = drafts(page)
    markup = page.get("/").text
    for draft in (first, second):
        buttons = re.findall(r"<button[^>]*>(.*?)</button>", card(markup, draft["id"]), re.S)
        names = [text_of(b) for b in buttons]
        assert names[0] == f"Approve {draft['turbine_id']}: {draft['title']}"
        assert names[1] == f"Reject {draft['turbine_id']}: {draft['title']}"


def test_the_chosen_owner_is_marked_as_current_not_as_a_toggle(page):
    markup = page.get("/").text
    assert "aria-pressed" not in markup
    current = r'<button[^>]*name="owner_id"[^>]*aria-current="true"[^>]*>(.*?)</button>'
    chosen = re.findall(current, markup, re.S)
    assert [text_of(b) for b in chosen] == ["Owner A"]


def test_headings_go_down_one_level_at_a_time(page):
    page.post("/run")
    levels = [int(n) for n in re.findall(r"<h([1-6])", page.get("/").text)]
    assert levels[0] == 1
    assert all(b - a <= 1 for a, b in zip(levels, levels[1:], strict=False))


def contrast(a: str, b: str) -> float:
    def luminance(colour: str) -> float:
        parts = [int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        lin = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in parts]
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]

    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_text_and_focus_colours_keep_their_contrast(page):
    css = page.get("/").text.split("<style>")[1].split("</style>")[0]
    colour = dict(re.findall(r"--([a-z0-9-]+):\s*(#[0-9a-f]{6})", css))
    # Nothing is dimmed with opacity, which lowers contrast without changing a colour.
    assert not re.search(r"opacity:\s*0?\.\d", css.replace("opacity: 0.6; cursor: progress", ""))
    for surface in ("sheet", "panel", "decided"):
        for text in ("ink", "quiet", "stop", "done", "sea"):
            assert contrast(colour[text], colour[surface]) >= 4.5, (text, surface)
    for surface in ("mist", "sheet", "panel", "decided"):
        assert contrast(colour["focus"], colour[surface]) >= 3, surface
        assert contrast(colour["field-edge"], colour[surface]) >= 3, surface


def as_role(page, role: str) -> str:
    """The page after switching to a role with the header's own form."""
    r = page.post("/role", data={"role": role})
    assert r.status_code == 200
    return r.text


def test_a_guest_starts_as_planner_and_the_switch_marks_the_current_role(page):
    current = r'<button[^>]*name="role"[^>]*aria-current="true"[^>]*>(.*?)</button>'
    assert re.findall(current, page.get("/").text, re.S) == ["Planner"]
    for role in ("viewer", "admin", "planner"):
        assert re.findall(current, as_role(page, role), re.S) == [role.capitalize()]


def test_a_viewer_reads_the_drafts_and_is_offered_no_action(page):
    page.post("/run")
    markup = as_role(page, "viewer")
    assert re.findall(r'<form[^>]*action="([^"]+)"', markup) == ["/role"]
    seen = text_of(markup)
    assert "Only a planner can approve or reject it" in seen
    assert "until a planner approves it" in seen
    assert "Activity log" not in seen
    assert drafts(page)[0]["title"] in seen


def test_a_viewer_with_no_drafts_is_told_who_starts_the_agent(page):
    seen = text_of(as_role(page, "viewer"))
    assert "No draft work orders yet" in seen
    assert "Only a planner can start the agent" in seen


def test_an_admin_sees_the_log_and_the_reset_and_cannot_decide(page):
    page.post("/run")
    first, _ = drafts(page)
    page.post(f"/drafts/{first['id']}/approve")
    markup = as_role(page, "admin")
    assert set(re.findall(r'<form[^>]*action="([^"]+)"', markup)) == {"/role", "/reset", "/owner"}
    seen = text_of(markup)
    assert "Activity log" in seen
    assert f"Approve a draft work order: {first['turbine_id']}: {first['title']}" in seen


def test_a_refused_action_says_which_role_it_needs_and_reaches_the_log(page):
    page.post("/run")
    draft = drafts(page)[0]
    as_role(page, "admin")
    for action in ("approve", "reject"):
        r = page.post(f"/drafts/{draft['id']}/{action}")
        assert "#" not in r.history[0].headers["location"]  # the notice is at the top
        assert f"Only a planner can {action} a draft work order" in text_of(r.text)
    assert "Only a planner can start the agent" in text_of(page.post("/run").text)
    assert text_of(page.get("/").text).count("Refused") == 3
    assert drafts(page)[0]["status"] == "undecided"

    as_role(page, "viewer")
    assert "Only an admin can reset the workspace" in text_of(page.post("/reset").text)
    r = page.post("/owner", data={"owner_id": "owner-b"})
    assert "Only a planner or an admin can switch the owner" in text_of(r.text)


def test_a_reset_from_the_page_starts_the_workspace_over(page):
    page.post("/run")
    as_role(page, "admin")
    r = page.post("/reset")
    assert "The workspace is reset" in text_of(r.text)
    assert drafts(page) == []
    assert 'action="/run"' in as_role(page, "planner")
