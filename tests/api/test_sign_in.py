"""Microsoft sign-in, against a stand-in for Entra that signs real tokens with its own key."""

import json
import time
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from work_order_agent.entra import Entra
from work_order_agent.models import Activity, SignIn, Workspace
from work_order_agent.workspaces import (
    COOKIE,
    IDLE_LIMIT,
    SIGN_IN_COOKIE,
    hash_token,
    remove_idle_workspaces,
)

from .conftest import BASE_URL, create_draft

TENANT, CLIENT = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


class StandIn:
    """Entra's token and key endpoints, and what they were asked."""

    def __init__(self):
        self.claims, self.key, self.kid, self.answers = {}, KEY, "k1", True
        self.nonce, self.asked = None, {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "metadata.google.internal":
            assert request.headers["metadata-flavor"] == "Google"
            assert request.url.params["audience"] == "api://AzureADTokenExchange"
            return httpx.Response(200, text="google-identity")
        assert request.url.host == "login.microsoftonline.com"
        if request.url.path == f"/{TENANT}/discovery/v2.0/keys":
            public = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key()))
            return httpx.Response(200, json={"keys": [public | {"kid": "k1", "use": "sig"}]})
        assert request.url.path == f"/{TENANT}/oauth2/v2.0/token"
        self.asked = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        if not self.answers:
            return httpx.Response(400, json={"error": "invalid_grant"})
        now = int(time.time())
        claims = {
            "iss": f"https://login.microsoftonline.com/{TENANT}/v2.0",
            "aud": CLIENT,
            "tid": TENANT,
            "oid": "person-1",
            "name": "Test Planner",
            "preferred_username": "planner@example.com",
            "roles": ["planner"],
            "nonce": self.nonce,
            "iat": now,
            "exp": now + 3600,
        } | self.claims
        claims = {k: v for k, v in claims.items() if v is not None}
        token = jwt.encode(claims, self.key, algorithm="RS256", headers={"kid": self.kid})
        return httpx.Response(200, json={"id_token": token})


@pytest.fixture
def entra(app):
    stand_in = StandIn()
    app.state.entra = Entra(
        TENANT, CLIENT, f"{BASE_URL}/auth/callback", transport=httpx.MockTransport(stand_in)
    )
    yield stand_in
    app.state.entra = None


def new_browser(app) -> TestClient:
    return TestClient(app, base_url=BASE_URL)


def go_to_entra(client) -> dict:
    """Follow the sign-in link; what the browser would carry to Entra."""
    r = client.get("/sign-in", follow_redirects=False)
    assert r.status_code == 303
    return {k: v[0] for k, v in parse_qs(urlsplit(r.headers["location"]).query).items()}


def sign_in(client, entra, **claims):
    entra.claims = claims
    asked = go_to_entra(client)
    entra.nonce = asked["nonce"]
    return client.get("/auth/callback", params={"code": "one-time", "state": asked["state"]})


def as_person(app, entra, role: str, name: str | None = None) -> TestClient:
    client = new_browser(app)
    r = sign_in(client, entra, roles=[role], oid=f"oid-{role}", name=name or f"Test {role}")
    assert r.status_code == 200 and client.cookies.get(SIGN_IN_COOKIE), r.text
    return client


@pytest.fixture(autouse=True)
def empty_team(db):
    """Each test starts with no team workspace."""
    db.query(Workspace).filter(Workspace.team).delete()
    db.commit()


def test_with_no_settings_there_is_no_sign_in(app):
    client = new_browser(app)
    assert "Sign in" not in client.get("/").text
    for call in (client.get("/sign-in"), client.get("/auth/callback?code=x&state=y")):
        assert call.status_code == 404


def test_the_link_sends_the_browser_to_entra_with_pkce_and_no_secret(app, entra):
    client = new_browser(app)
    assert 'href="/sign-in"' in client.get("/").text
    r = client.get("/sign-in", follow_redirects=False)
    url = urlsplit(r.headers["location"])
    assert (url.netloc, url.path) == (
        "login.microsoftonline.com",
        f"/{TENANT}/oauth2/v2.0/authorize",
    )
    asked = {k: v[0] for k, v in parse_qs(url.query).items()}
    assert asked["client_id"] == CLIENT
    assert asked["redirect_uri"] == f"{BASE_URL}/auth/callback"
    assert (asked["response_type"], asked["code_challenge_method"]) == ("code", "S256")
    assert set(asked["scope"].split()) == {"openid", "profile"}
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "secure" in cookie and "samesite=lax" in cookie

    entra.nonce = asked["nonce"]
    client.get("/auth/callback", params={"code": "one-time", "state": asked["state"]})
    assert entra.asked["client_assertion"] == "google-identity"
    assert entra.asked["code"] == "one-time" and len(entra.asked["code_verifier"]) >= 43
    assert "client_secret" not in entra.asked


def test_a_person_acts_in_the_role_entra_gives_them(app, entra, db):
    client = new_browser(app)
    page = sign_in(client, entra, name="Pat Planner").text
    assert "Pat Planner" in page and "Try it as" not in page
    seen = client.get("/api/workspace").json()
    assert (seen["person"], seen["role"]) == ("Pat Planner", "planner")
    assert "approve_draft" in seen["allowed"] and "switch_role" not in seen["allowed"]
    kept = db.scalar(select(SignIn).where(SignIn.name == "Pat Planner"))
    assert kept.token_hash == hash_token(client.cookies.get(SIGN_IN_COOKIE))
    assert "example.com" not in str(vars(kept))  # no email address is stored


@pytest.mark.parametrize(
    ("role", "approve", "reset", "log"),
    [("viewer", 403, 403, 403), ("planner", 200, 403, 403), ("admin", 403, 200, 200)],
)
def test_the_api_enforces_the_persons_role(app, entra, role, approve, reset, log):
    draft = create_draft(as_person(app, entra, "planner"))
    client = as_person(app, entra, role)
    path = f"/api/draft-work-orders/{draft['id']}"
    assert client.get(path).status_code == 200  # one workspace, shared by the team
    assert client.post(f"{path}/approve").status_code == approve
    assert client.get("/api/activity").status_code == log
    assert client.post("/api/workspace/reset").status_code == reset


def test_nobody_signed_in_can_switch_their_own_role(app, entra):
    client = as_person(app, entra, "viewer")
    r = client.put("/api/workspace/role", json={"role": "planner"})
    assert r.status_code == 403 and "Microsoft Entra" in r.json()["detail"]
    assert "Microsoft Entra" in client.post("/role", data={"role": "planner"}).text
    assert client.get("/api/workspace").json()["role"] == "viewer"


def test_the_log_names_the_person_and_a_guests_does_not(app, entra, planner, db):
    client = as_person(app, entra, "planner", "Pat Planner")
    draft = create_draft(client)
    client.post(f"/api/draft-work-orders/{draft['id']}/reject")
    lines = as_person(app, entra, "admin").get("/api/activity").json()
    assert (lines[0]["person"], lines[0]["action"]) == ("Pat Planner", "reject_draft")
    planner.put("/api/workspace/role", json={"role": "admin"})
    assert planner.get("/api/activity").json()[0]["person"] is None


def test_the_agent_runs_in_the_team_workspace(app, entra):
    client = as_person(app, entra, "planner")
    assert client.post("/api/runs").status_code == 201
    first, *_ = client.get("/api/draft-work-orders").json()
    assert client.post(f"/api/draft-work-orders/{first['id']}/approve").status_code == 200
    assert as_person(app, entra, "viewer").post("/api/runs").status_code == 403


def refused(app, entra, **claims) -> str:
    client = new_browser(app)
    r = sign_in(client, entra, **claims)
    assert client.cookies.get(SIGN_IN_COOKIE) is None
    assert client.get("/api/workspace").json().get("person") is None
    return r.text


@pytest.mark.parametrize(
    "claims",
    [
        {"aud": "another-app"},
        {"iss": "https://login.microsoftonline.com/another/v2.0"},
        {"tid": "another-directory"},
        {"exp": int(time.time()) - 600},
        {"nonce": "from another attempt"},
        {"nonce": None},
        {"oid": None},
        {"exp": None},
    ],
)
def test_a_token_that_does_not_check_out_signs_nobody_in(app, entra, claims):
    assert "Sign-in did not finish" in refused(app, entra, **claims)


def test_a_token_signed_with_another_key_signs_nobody_in(app, entra):
    entra.key = OTHER_KEY
    assert "Sign-in did not finish" in refused(app, entra)
    entra.kid = "unknown"
    assert "Sign-in did not finish" in refused(app, entra)


def test_entra_saying_no_signs_nobody_in(app, entra):
    entra.answers = False
    assert "Sign-in did not finish" in refused(app, entra)


@pytest.mark.parametrize("roles", [None, [], ["superuser"], ["viewer", "planner"], "planner"])
def test_a_person_needs_exactly_one_role(app, entra, roles):
    assert "no role" in refused(app, entra, roles=roles)


def test_the_callback_needs_the_attempt_this_browser_started(app, entra):
    asked = go_to_entra(new_browser(app))
    entra.nonce = asked["nonce"]
    other = new_browser(app)
    r = other.get("/auth/callback", params={"code": "c", "state": asked["state"]})
    assert "Sign-in did not finish" in r.text and not other.cookies.get(SIGN_IN_COOKIE)
    go_to_entra(other)
    r = other.get("/auth/callback", params={"code": "c", "state": asked["state"]})
    assert "Sign-in did not finish" in r.text and not other.cookies.get(SIGN_IN_COOKIE)
    r = other.get("/auth/callback", params={"error": "access_denied", "state": "x"})
    assert "Sign-in did not finish" in r.text


def test_an_attempt_works_once(app, entra):
    client = new_browser(app)
    asked = go_to_entra(client)
    entra.nonce = asked["nonce"]
    params = {"code": "c", "state": asked["state"]}
    client.get("/auth/callback", params=params)
    client.post("/sign-out")
    assert "Sign-in did not finish" in client.get("/auth/callback", params=params).text


def test_signing_out_ends_it_on_the_server_and_returns_the_guest_workspace(app, entra, planner):
    draft = create_draft(planner)
    sign_in(planner, entra)
    assert planner.get("/api/draft-work-orders").json() == []
    token = planner.cookies.get(SIGN_IN_COOKIE)
    assert "Try it as" in planner.post("/sign-out").text
    assert [d["id"] for d in planner.get("/api/draft-work-orders").json()] == [draft["id"]]
    copied = new_browser(app)
    copied.cookies.set(SIGN_IN_COOKIE, token)
    assert copied.get("/api/workspace").status_code == 401


def test_a_sign_in_that_has_run_out_returns_the_guest_workspace(app, entra, planner, db):
    guest = planner.cookies.get(COOKIE)
    draft = create_draft(planner)
    sign_in(planner, entra)
    planner.get("/")
    assert planner.cookies.get(COOKIE) == guest
    kept = db.scalar(
        select(SignIn).where(SignIn.token_hash == hash_token(planner.cookies.get(SIGN_IN_COOKIE)))
    )
    assert timedelta(hours=7) < kept.expires_at - datetime.now(UTC) <= timedelta(hours=8)
    kept.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    db.commit()
    assert "Try it as" in planner.get("/").text
    assert planner.cookies.get(COOKIE) == guest
    assert [d["id"] for d in planner.get("/api/draft-work-orders").json()] == [draft["id"]]


def test_the_team_workspace_is_one_and_outlives_a_quiet_week(app, entra, db):
    as_person(app, entra, "planner")
    as_person(app, entra, "viewer")
    team = db.scalars(select(Workspace).where(Workspace.team)).one()
    team.last_seen_at = datetime.now(UTC) - IDLE_LIMIT * 2
    db.commit()
    remove_idle_workspaces(db, datetime.now(UTC))
    db.commit()
    assert db.scalar(select(func.count()).select_from(Workspace).where(Workspace.team)) == 1


def test_an_address_other_than_the_registered_one_goes_there_first(app, entra):
    client = TestClient(app, base_url="https://other-name.example")
    r = client.get("/sign-in", follow_redirects=False)
    assert r.headers["location"] == f"{BASE_URL}/sign-in"


def test_a_refusal_is_logged_with_the_persons_name(app, entra, db):
    viewer = as_person(app, entra, "viewer", "Vic Viewer")
    viewer.post("/api/workspace/reset")
    line = db.scalars(select(Activity).order_by(Activity.id.desc()).limit(1)).one()
    assert (line.person, line.role, line.outcome) == ("Vic Viewer", "viewer", "refused")
