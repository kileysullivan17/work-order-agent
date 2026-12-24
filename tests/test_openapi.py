"""The API's documentation: every endpoint described, in the project's own vocabulary."""

import json
import re
from pathlib import Path

from fastapi.testclient import TestClient

from work_order_agent.app import create_app

CONTEXT = Path(__file__).parent.parent / "CONTEXT.md"

EXPECTED = {
    ("get", "/api/turbines"),
    ("get", "/api/turbines/{turbine_id}"),
    ("get", "/api/inspection-findings"),
    ("get", "/api/inspection-findings/{finding_id}"),
    ("get", "/api/draft-work-orders"),
    ("post", "/api/draft-work-orders"),
    ("get", "/api/draft-work-orders/{draft_work_order_id}"),
    ("post", "/api/draft-work-orders/{draft_work_order_id}/approve"),
    ("post", "/api/draft-work-orders/{draft_work_order_id}/reject"),
    ("get", "/api/work-orders"),
    ("get", "/api/operating-guidance"),
    ("get", "/api/workspace"),
    ("post", "/api/workspace"),
    ("put", "/api/workspace/owner"),
    ("put", "/api/workspace/role"),
    ("post", "/api/workspace/reset"),
    ("get", "/api/activity"),
    ("post", "/api/runs"),
    ("get", "/api/runs/current"),
    ("post", "/api/runs/{run_id}/example"),
}


def openapi() -> dict:
    # No database is configured here; the documentation does not need one.
    return TestClient(create_app(database_url=None)).get("/openapi.json").json()


def operations(spec: dict) -> dict:
    return {
        (method, path): operation
        for path, item in spec["paths"].items()
        for method, operation in item.items()
    }


def avoided_terms() -> list[str]:
    terms = []
    for line in CONTEXT.read_text().splitlines():
        if line.startswith("_Avoid_:"):
            for term in line.removeprefix("_Avoid_:").split(","):
                terms.append(re.sub(r"\(.*?\)", "", term).strip())
    return terms


def test_the_api_has_exactly_the_planned_endpoints():
    api = {key for key in operations(openapi()) if key[1].startswith("/api")}
    assert api == EXPECTED


def test_every_endpoint_has_a_summary_and_a_description():
    for key, operation in operations(openapi()).items():
        assert operation.get("summary"), key
        assert len(operation.get("description", "")) > 20, key


def test_the_documentation_uses_none_of_the_avoided_terms():
    terms = avoided_terms()
    assert "ticket" in terms and "asset" in terms and "anomaly" in terms
    text = json.dumps(openapi()).lower()
    used = [t for t in terms if re.search(rf"\b{re.escape(t.lower())}\b", text)]
    assert used == []


def test_with_no_database_the_api_says_so_and_health_still_answers():
    client = TestClient(create_app(database_url=None))
    assert client.get("/health").status_code == 200
    assert client.get("/api/turbines").status_code == 503
