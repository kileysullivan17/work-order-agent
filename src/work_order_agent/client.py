"""The agent's only way into the maintenance system.

The agent reads turbines, inspection findings and operating guidance, and proposes draft
work orders. Deciding a draft is the maintenance planner's alone: this class has no method
for it, and the API refuses the agent's token if it is tried another way. To connect the
agent to a real maintenance system, replace this class.
"""

from datetime import date

import httpx


class MaintenanceClient:
    def __init__(self, http: httpx.AsyncClient) -> None:
        """`http` must carry the agent's token and run, and point at the service's base URL."""
        self._http = http

    async def _get(self, path: str):
        response = await self._http.get(path)
        response.raise_for_status()
        return response.json()

    async def list_turbines(self) -> list[dict]:
        return await self._get("/api/turbines")

    async def list_findings(self) -> list[dict]:
        return await self._get("/api/inspection-findings")

    async def get_guidance(self) -> dict:
        return await self._get("/api/operating-guidance")

    async def list_draft_work_orders(self) -> list[dict]:
        return await self._get("/api/draft-work-orders")

    async def create_draft_work_order(
        self,
        *,
        turbine_id: str,
        finding_ids: list[str],
        title: str,
        explanation: str,
        priority_score: float,
        forced_by: str | None = None,
        stop_turbine: bool = False,
        repair_by: date | None = None,
        ungrouped: bool = False,
    ) -> dict:
        body = {
            "turbine_id": turbine_id,
            "finding_ids": finding_ids,
            "title": title,
            "explanation": explanation,
            "priority_score": priority_score,
            "forced_by": forced_by,
            "stop_turbine": stop_turbine,
            "repair_by": repair_by.isoformat() if repair_by else None,
            "ungrouped": ungrouped,
        }
        response = await self._http.post("/api/draft-work-orders", json=body)
        response.raise_for_status()
        return response.json()
