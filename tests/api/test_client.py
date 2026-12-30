"""MaintenanceClient: what the agent can do in the maintenance API, and what it cannot."""

import asyncio
import inspect

import httpx

from work_order_agent.client import MaintenanceClient

from .conftest import BASE_URL, agent_for, draft_body


def test_the_agents_client_has_no_way_to_decide_a_draft():
    # No database needed: this is about the shape of the class.
    public = {name for name, _ in inspect.getmembers(MaintenanceClient) if not name.startswith("_")}
    assert public == {
        "list_turbines",
        "list_findings",
        "get_guidance",
        "create_draft_work_order",
        "list_draft_work_orders",
    }
    source = inspect.getsource(MaintenanceClient)
    assert "approve" not in source
    assert "reject" not in source


def test_the_client_reads_and_drafts_inside_one_workspace(app, planner):
    async def run(headers):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url=BASE_URL, headers=headers
        ) as http:
            client = MaintenanceClient(http)
            turbines = await client.list_turbines()
            findings = await client.list_findings()
            guidance = await client.get_guidance()
            body = draft_body()
            draft = await client.create_draft_work_order(**body)
            drafts = await client.list_draft_work_orders()
        return turbines, findings, guidance, draft, drafts

    with agent_for(planner) as agent:
        headers = {k: agent.headers[k] for k in ("authorization", "x-agent-run")}
        turbines, findings, guidance, draft, drafts = asyncio.run(run(headers))
    assert len(turbines) == 21
    assert [f["id"] for f in findings] == ["F01", "F02", "F03"]
    assert guidance["owner"]["id"] == "owner-a"
    assert draft["status"] == "undecided"
    assert drafts == [draft]
    # The planner, not the client, sees the same draft through the page's cookie.
    assert planner.get(f"/api/draft-work-orders/{draft['id']}").json() == draft


def test_the_client_raises_when_the_api_refuses(app):
    async def run():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url=BASE_URL) as http:
            await MaintenanceClient(http).list_findings()

    try:
        asyncio.run(run())
    except httpx.HTTPStatusError as e:
        assert e.response.status_code == 401
    else:
        raise AssertionError("expected the API to refuse a client with no token")
