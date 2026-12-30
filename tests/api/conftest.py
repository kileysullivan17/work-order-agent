"""Fixtures for the maintenance API tests, which need a real Postgres.

They run against TEST_DATABASE_URL (a service container in CI, a Neon branch locally) and
skip when it is unset. The test database is emptied and rebuilt from the migrations at the
start of each test session, so it must never be the database the service uses.
"""

import asyncio
from contextlib import contextmanager
from datetime import UTC, date, datetime
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from work_order_agent.agent_identity import LocalAgent
from work_order_agent.api.deps import RUN_HEADER
from work_order_agent.app import create_app
from work_order_agent.db import make_engine
from work_order_agent.models import RUNNING, Run
from work_order_agent.seed import seed_campaign, seed_owner, seed_turbines
from work_order_agent.settings import get_settings
from work_order_agent.workspaces import COOKIE, SIGN_IN_COOKIE, find_workspace

REPO = Path(__file__).parent.parent.parent
BASE_URL = "https://testserver"  # the workspace cookie is marked Secure

OWNERS = [
    {
        "id": "owner-a",
        "name": "Owner A",
        "guidance": [
            {"severity_level": n, "stop_turbine": n >= 5, "repair_within_days": 400 - 75 * n}
            for n in range(1, 6)
        ],
    },
    {
        "id": "owner-b",
        "name": "Owner B",
        "guidance": [
            {"severity_level": n, "stop_turbine": n >= 4, "repair_within_days": 200 - 35 * n}
            for n in range(1, 6)
        ],
    },
]

CAMPAIGN = [
    {
        "id": "F01",
        "turbine_id": "T01",
        "location": "blade A, outer third",
        "severity_level": 2,
        "description": "Invented test finding one.",
        "found_on": date(2026, 5, 4),
    },
    {
        "id": "F02",
        "turbine_id": "T01",
        "location": "blade B, tip",
        "severity_level": 4,
        "description": "Invented test finding two.",
        "found_on": date(2026, 5, 4),
    },
    {
        "id": "F03",
        "turbine_id": "T02",
        "location": "tower, door",
        "severity_level": 5,
        "description": "Invented test finding three.",
        "found_on": date(2026, 5, 4),
    },
]


def same_database(a: str | None, b: str | None) -> bool:
    """Whether two connection strings reach one database, whatever the driver or user.

    Neon gives each branch a direct host and a "-pooler" host; both are the same database.
    """

    def where(url: str) -> tuple[str, int, str]:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        label, dot, rest = host.partition(".")
        return label.removesuffix("-pooler") + dot + rest, parts.port or 5432, parts.path

    return bool(a and b) and where(a) == where(b)


def alembic_config(url: str) -> Config:
    config = Config(str(REPO / "alembic.ini"))
    config.attributes["url"] = url
    return config


@pytest.fixture(scope="session")
def database_url() -> str:
    settings = get_settings()
    url = settings.test_database_url
    if not url:
        pytest.skip("TEST_DATABASE_URL is not set; the maintenance API tests need a Postgres")
    if same_database(url, settings.database_url):
        pytest.fail("TEST_DATABASE_URL is the service's database; the tests would empty it")
    return url


@pytest.fixture(scope="session")
def engine(database_url):
    engine = make_engine(database_url)
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    command.upgrade(alembic_config(database_url), "head")
    with Session(engine) as session, session.begin():
        seed_turbines(session, REPO / "data" / "turbines.csv")
        for owner in OWNERS:
            seed_owner(session, owner)
        seed_campaign(session, CAMPAIGN)
    yield engine
    engine.dispose()


@pytest.fixture(scope="session")
def app(engine, database_url):
    app = create_app(database_url=database_url)
    # Whatever keys are in .env, no test calls a real model or sends a real trace.
    app.state.grouping_model = None
    app.state.tracer = None
    app.state.entra = None
    app.state.agent_identity = LocalAgent()
    return app


@pytest.fixture
def db(engine):
    """A session for reading what the API wrote, and for ageing a workspace."""
    with Session(engine) as session:
        yield session


@pytest.fixture
def visitor(app):
    """A client with no workspace cookie."""
    return TestClient(app, base_url=BASE_URL)


def new_planner(app) -> TestClient:
    client = TestClient(app, base_url=BASE_URL)
    assert client.post("/api/workspace").status_code == 201
    return client


@pytest.fixture
def planner(app):
    """A maintenance planner: a client holding the cookie of a freshly seeded workspace."""
    return new_planner(app)


@pytest.fixture
def other_planner(app):
    return new_planner(app)


def draft_body(**changes) -> dict:
    body = {
        "turbine_id": "T01",
        "finding_ids": ["F01", "F02"],
        "title": "Repair two blade findings on T01",
        "explanation": "Both findings are on T01, which lost 1.07 percent of expected output.",
        "priority_score": 61.5,
    }
    return body | changes


@contextmanager
def agent_for(client: TestClient):
    """The agent, holding its own token, while a run of it is running in the client's
    workspace. A run already there is borrowed and put back as it was.
    """
    token = client.cookies.get(SIGN_IN_COOKIE) or client.cookies.get(COOKIE)
    sessions = client.app.state.sessions
    now = datetime.now(UTC)
    with sessions() as session, session.begin():
        workspace = find_workspace(session, token, now)
        where = {"workspace_id": workspace.id, "owner_id": workspace.owner_id}
        run = session.query(Run).filter_by(**where).one_or_none()
        before = run.status if run else None
        if run is None:
            run = Run(**where, started_at=now)
            session.add(run)
        run.status = RUNNING
        session.flush()
        run_id = run.id
    access = asyncio.run(client.app.state.agent_identity.token())
    headers = {"Authorization": f"Bearer {access}", RUN_HEADER: str(run_id)}
    try:
        yield TestClient(client.app, base_url=BASE_URL, headers=headers)
    finally:
        with sessions() as session, session.begin():
            run = session.get(Run, run_id)
            if run is not None and before is None:
                session.delete(run)
            elif run is not None:
                run.status = before


def propose(client: TestClient, **changes):
    """The agent's answer from the API when it proposes a draft in the client's workspace."""
    with agent_for(client) as agent:
        return agent.post("/api/draft-work-orders", json=draft_body(**changes))


def create_draft(client: TestClient, **changes) -> dict:
    r = propose(client, **changes)
    assert r.status_code == 201, r.text
    return r.json()
