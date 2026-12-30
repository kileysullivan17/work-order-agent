"""The agent's own credentials: what its token opens, and everything it does not."""

import asyncio
import json
import time
from urllib.parse import parse_qs

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from sqlalchemy import select

from work_order_agent.agent_identity import (
    EntraAgent,
    LocalAgent,
    NoAgentToken,
    NotTheAgent,
    make_agent_identity,
)
from work_order_agent.api.deps import RUN_HEADER
from work_order_agent.models import Activity, Approval, Run, WorkOrder
from work_order_agent.settings import Settings
from work_order_agent.workspaces import COOKIE

from .conftest import BASE_URL, agent_for, create_draft, draft_body

TENANT, API, AGENT = "tenant-1", "api-client", "agent-client"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
GRANTED = ["Findings.Read", "Drafts.Propose"]


class StandIn:
    """Entra's token and key endpoints, and what they were asked."""

    def __init__(self):
        self.claims, self.key, self.answers = {}, KEY, True
        self.forms, self.key_calls = [], 0

    def issue(self) -> str:
        now = int(time.time())
        claims = {
            "iss": f"https://login.microsoftonline.com/{TENANT}/v2.0",
            "aud": API,
            "tid": TENANT,
            "azp": AGENT,
            "roles": GRANTED,
            "iat": now,
            "exp": now + 3600,
        } | self.claims
        claims = {k: v for k, v in claims.items() if v is not None}
        return jwt.encode(claims, self.key, algorithm="RS256", headers={"kid": "k1"})

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "metadata.google.internal":
            return httpx.Response(200, text="google-identity")
        assert request.url.host == "login.microsoftonline.com"
        if request.url.path == f"/{TENANT}/discovery/v2.0/keys":
            self.key_calls += 1
            public = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key()))
            return httpx.Response(200, json={"keys": [public | {"kid": "k1", "use": "sig"}]})
        assert request.url.path == f"/{TENANT}/oauth2/v2.0/token"
        self.forms.append({k: v[0] for k, v in parse_qs(request.content.decode()).items()})
        if not self.answers:
            return httpx.Response(401, json={"error": "invalid_client"})
        return httpx.Response(200, json={"access_token": self.issue(), "expires_in": 3599})


@pytest.fixture
def entra(app):
    before = app.state.agent_identity
    stand_in = StandIn()
    app.state.agent_identity = EntraAgent(
        TENANT, API, AGENT, transport=httpx.MockTransport(stand_in)
    )
    yield stand_in
    app.state.agent_identity = before


def with_token(client, token: str, run_id="") -> TestClient:
    headers = {"Authorization": f"Bearer {token}", RUN_HEADER: str(run_id)}
    return TestClient(client.app, base_url=BASE_URL, headers=headers)


def test_the_agent_is_refused_an_approval_by_the_server(planner, db):
    draft = create_draft(planner)
    path = f"/api/draft-work-orders/{draft['id']}"
    with agent_for(planner) as agent:
        assert agent.get(path).status_code == 200
        for decision in ("approve", "reject"):
            r = agent.post(f"{path}/{decision}")
            assert r.status_code == 403 and "planner" in r.json()["detail"]
    line = db.scalars(select(Activity).order_by(Activity.id.desc()).limit(1)).one()
    assert (line.role, line.action, line.outcome) == ("agent", "reject_draft", "refused")
    assert planner.get(path).json()["status"] == "undecided"
    decided = select(Approval).where(Approval.draft_work_order_id == draft["id"])
    assert db.scalars(decided).all() == []
    ordered = select(WorkOrder).where(WorkOrder.draft_work_order_id == draft["id"])
    assert db.scalars(ordered).all() == []


def test_no_grant_lets_the_agent_approve(planner, entra):
    entra.claims = {"roles": [*GRANTED, "planner", "admin", "Drafts.Approve"]}
    draft = create_draft(planner)
    with agent_for(planner) as agent:
        r = agent.post(f"/api/draft-work-orders/{draft['id']}/approve")
    assert r.status_code == 403


def test_the_planners_cookie_beside_the_agents_token_changes_nothing(planner):
    draft = create_draft(planner)
    with agent_for(planner) as agent:
        agent.cookies.set(COOKIE, planner.cookies.get(COOKIE))
        r = agent.post(f"/api/draft-work-orders/{draft['id']}/approve")
    assert r.status_code == 403


@pytest.mark.parametrize("value", ["Bearer nonsense", "Bearer ", "Basic cGxhbm5lcjo="])
def test_a_bad_token_is_not_rescued_by_a_cookie(planner, value):
    r = planner.get("/api/draft-work-orders", headers={"Authorization": value})
    assert r.status_code == 401


def test_the_agent_reaches_only_the_workspace_of_its_run(planner, other_planner):
    theirs = create_draft(other_planner)
    with agent_for(planner) as agent:
        assert agent.get(f"/api/draft-work-orders/{theirs['id']}").status_code == 404
        assert agent.get("/api/draft-work-orders").json() == []


@pytest.mark.parametrize("run", ["", "not-an-id", "00000000-0000-4000-8000-000000000000"])
def test_a_token_with_no_open_run_opens_nothing(planner, run):
    token = asyncio.run(planner.app.state.agent_identity.token())
    assert with_token(planner, token, run).get("/api/inspection-findings").status_code == 401


@pytest.mark.parametrize(
    ("status", "read", "write"),
    [("awaiting_planner", 200, 409), ("complete", 401, 401), ("failed", 401, 401)],
)
def test_a_run_that_has_stopped_proposes_nothing(planner, db, status, read, write):
    with agent_for(planner) as agent:
        run = db.get(Run, agent.headers[RUN_HEADER])
        run.status = status
        db.commit()
        assert agent.get("/api/inspection-findings").status_code == read
        assert agent.post("/api/draft-work-orders", json=draft_body()).status_code == write


def test_the_agent_cannot_follow_a_workspace_to_another_owner(planner):
    with agent_for(planner) as agent:
        with planner.app.state.sessions() as session, session.begin():
            run = session.get(Run, agent.headers[RUN_HEADER])
            run.owner_id = "owner-b"
        assert agent.get("/api/operating-guidance").status_code == 409


def test_the_agent_starts_no_workspace_and_no_run(planner):
    with agent_for(planner) as agent:
        assert agent.post("/api/workspace").status_code == 403
        assert agent.post("/api/runs").status_code == 403


def test_the_agent_can_do_only_what_it_was_granted(planner, entra):
    entra.claims = {"roles": ["Findings.Read"]}
    with agent_for(planner) as agent:
        assert agent.get("/api/inspection-findings").status_code == 200
        assert agent.post("/api/draft-work-orders", json=draft_body()).status_code == 403
    planner.app.state.agent_identity._good_until = 0
    for roles in (["Drafts.Propose"], [], None, "Findings.Read"):
        entra.claims = {"roles": roles}
        planner.app.state.agent_identity._good_until = 0
        with agent_for(planner) as agent:
            assert agent.get("/api/inspection-findings").status_code == 403, roles


@pytest.mark.parametrize(
    "claims",
    [
        {"aud": "another-api"},
        {"iss": "https://login.microsoftonline.com/another/v2.0"},
        {"tid": "another-directory"},
        {"exp": int(time.time()) - 600},
        {"exp": None},
        {"azp": "another-application"},
        {"azp": None},  # as in a person's ID token, which names the same audience
    ],
)
def test_a_token_that_does_not_check_out_is_refused(planner, entra, claims):
    entra.claims = claims
    with agent_for(planner) as agent:
        assert agent.get("/api/inspection-findings").status_code == 401


def test_a_token_signed_with_another_key_is_refused(planner, entra):
    entra.key = OTHER_KEY
    with agent_for(planner) as agent:
        assert agent.get("/api/inspection-findings").status_code == 401


def test_the_token_is_asked_for_with_no_secret_and_kept(planner, entra):
    assert planner.post("/api/runs").status_code == 201
    assert len(entra.forms) == 1 and entra.key_calls == 1
    form = entra.forms[0]
    assert form["grant_type"] == "client_credentials"
    assert (form["client_id"], form["scope"]) == (AGENT, f"api://{API}/.default")
    assert form["client_assertion"] == "google-identity" and "client_secret" not in form


def test_when_entra_refuses_the_run_fails_clearly_and_the_rest_still_works(planner, entra):
    draft = create_draft(planner, finding_ids=["F01"])
    planner.app.state.agent_identity._good_until = 0
    entra.answers = False
    with pytest.raises(NoAgentToken):
        asyncio.run(planner.app.state.agent_identity.token())
    r = planner.post("/api/runs")
    assert r.status_code == 503 and "credentials" in r.json()["detail"]
    assert planner.get("/api/runs/current").json()["status"] == "failed"
    assert planner.post(f"/api/draft-work-orders/{draft['id']}/approve").status_code == 200
    assert "could not get its credentials" in planner.post("/run").text
    entra.answers = True
    assert planner.post("/api/runs").status_code == 201


def test_entra_is_used_only_when_the_agent_is_registered_there():
    settings = {"entra_tenant_id": "t", "entra_client_id": "c"}
    assert isinstance(make_agent_identity(Settings(_env_file=None, **settings)), LocalAgent)
    settings["entra_agent_client_id"] = "a"
    assert isinstance(make_agent_identity(Settings(_env_file=None, **settings)), EntraAgent)


def test_calls_made_together_do_not_refuse_each_other_while_the_keys_are_fetched():
    # The eval gate found this: the first run on a new revision reads three lists at once,
    # and all but the first were refused while Entra's keys were still on their way.
    stand_in = StandIn()

    async def slowly(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.05)
        return stand_in(request)

    async def first_calls():
        agent = EntraAgent(TENANT, API, AGENT, transport=httpx.MockTransport(slowly))
        token = await agent.token()
        return await asyncio.gather(*(agent.granted(token) for _ in range(3)))

    assert asyncio.run(first_calls()) == [frozenset(GRANTED)] * 3


def test_a_token_with_an_unknown_key_does_not_make_the_service_ask_entra_every_time():
    stand_in = StandIn()

    async def many():
        agent = EntraAgent(TENANT, API, AGENT, transport=httpx.MockTransport(stand_in))
        forged = jwt.encode({}, OTHER_KEY, algorithm="RS256", headers={"kid": "unknown"})
        for _ in range(5):
            with pytest.raises(NotTheAgent):
                await agent.granted(forged)

    asyncio.run(many())
    assert stand_in.key_calls == 1
