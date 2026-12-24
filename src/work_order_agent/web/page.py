"""The page at / and the forms on it.

Server-rendered, with no build step. The page holds no logic of its own about the
maintenance data: every read and every decision goes through the maintenance API, over
an in-process connection that carries the visitor's workspace cookie, so the page can do
exactly what an API caller holding that cookie can do. Only the maintenance planner's own
form posts reach the approve and reject endpoints.
"""

import asyncio
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

import httpx
from fastapi import APIRouter, Cookie, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from ..api.workspace import set_workspace_cookie
from ..permissions import Action
from ..workspaces import COOKIE
from .view import CREDIT, NOTICES, build, refused

router = APIRouter(include_in_schema=False)
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")

# The page's calls never leave the process; this name only fills in the URL.
INTERNAL_URL = "https://maintenance-api.internal"

Token = Annotated[str | None, Cookie(alias=COOKIE)]


@asynccontextmanager
async def maintenance_api(request: Request, token: str | None) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=request.app)
    cookies = {COOKIE: token} if token else None
    # No timeout: the calls are in-process, and a run lasts as long as the model takes.
    async with httpx.AsyncClient(
        transport=transport, base_url=INTERNAL_URL, cookies=cookies, timeout=None
    ) as api:
        yield api


def back(notice: str | None = None, draft_id: uuid.UUID | None = None) -> RedirectResponse:
    """Back to the page after a form post, so a reload never repeats the post."""
    url = "/" + (f"?notice={notice}" if notice else "") + (f"#draft-{draft_id}" if draft_id else "")
    return RedirectResponse(url, status_code=303)


@router.get("/", response_class=HTMLResponse)
async def show_page(request: Request, token: Token = None, notice: str | None = None):
    """The draft work orders of this workspace, in the order the API lists them."""
    if request.app.state.sessions is None:
        return templates.TemplateResponse(
            request, "page.html", {"no_database": True, "credit": CREDIT}, status_code=503
        )
    async with maintenance_api(request, token) as api:
        # Starting a workspace keeps the visitor's own if they have one, and renews the cookie.
        started = await api.post("/api/workspace")
        started.raise_for_status()
        token = started.cookies.get(COOKIE)
        workspace = started.json()
        guidance, findings, turbines, drafts, work_orders, run = await asyncio.gather(
            api.get("/api/operating-guidance"),
            api.get("/api/inspection-findings"),
            api.get("/api/turbines"),
            api.get("/api/draft-work-orders"),
            api.get("/api/work-orders"),
            api.get("/api/runs/current"),
        )
        log = None
        if Action.READ_ACTIVITY in workspace["allowed"]:
            log = await api.get("/api/activity")
            log.raise_for_status()
    for answer in (guidance, findings, turbines, drafts, work_orders):
        answer.raise_for_status()
    view = build(
        workspace=workspace,
        guidance=guidance.json(),
        findings=findings.json(),
        turbines=turbines.json(),
        drafts=drafts.json(),
        work_orders=work_orders.json(),
        run=run.json() if run.status_code == 200 else None,
        log=log.json() if log else [],
    )
    view["notice"] = NOTICES.get(notice or "")
    response = templates.TemplateResponse(request, "page.html", view)
    set_workspace_cookie(response, token)
    response.headers["Cache-Control"] = "no-store"
    return response


@router.post("/owner")
async def switch_owner(request: Request, owner_id: Annotated[str, Form()], token: Token = None):
    async with maintenance_api(request, token) as api:
        answer = await api.put("/api/workspace/owner", json={"owner_id": owner_id})
    return back({403: refused(Action.SWITCH_OWNER), 409: "busy"}.get(answer.status_code))


@router.post("/role")
async def switch_role(request: Request, role: Annotated[str, Form()], token: Token = None):
    """Try the page as another role. What each may do is the API's to decide."""
    async with maintenance_api(request, token) as api:
        answer = await api.put("/api/workspace/role", json={"role": role})
    return back("busy" if answer.status_code == 409 else None)


@router.post("/reset")
async def reset(request: Request, token: Token = None):
    async with maintenance_api(request, token) as api:
        answer = await api.post("/api/workspace/reset")
    return back(
        {200: "reset", 403: refused(Action.RESET_WORKSPACE), 409: "busy"}.get(answer.status_code)
    )


@router.post("/run")
async def start_run(request: Request, token: Token = None):
    """Have the agent draft work orders. The request lasts as long as the run does."""
    async with maintenance_api(request, token) as api:
        answer = await api.post("/api/runs")
    return back(
        {403: refused(Action.START_RUN), 429: "limit", 502: "failed"}.get(answer.status_code)
    )


NO_WORKSPACE = HTMLResponse(
    "<!doctype html><title>No workspace</title>"
    '<p>No workspace. <a href="/">Open the page</a> first.</p>',
    status_code=401,
)


def as_typed(text: str | None) -> str:
    """A form field as the planner typed it, with the browser's line endings undone."""
    return (text or "").replace("\r\n", "\n").strip()


@router.post("/drafts/{draft_id}/approve")
async def approve(
    request: Request,
    draft_id: uuid.UUID,
    token: Token = None,
    title: Annotated[str | None, Form()] = None,
    description: Annotated[str | None, Form()] = None,
    repair_by: Annotated[str | None, Form()] = None,
):
    """The maintenance planner's approval, with whatever they changed in the form."""
    if not token:
        return NO_WORKSPACE
    async with maintenance_api(request, token) as api:
        found = await api.get(f"/api/draft-work-orders/{draft_id}")
        if found.status_code != 200:
            return back("gone")
        draft = found.json()
        # Only what differs from the draft is an edit; an untouched field is not sent.
        typed = {
            "title": (as_typed(title), draft["title"]),
            "description": (as_typed(description), draft["explanation"].strip()),
            "repair_by": (as_typed(repair_by), draft["repair_by"] or ""),
        }
        edits = {name: new for name, (new, old) in typed.items() if new and new != old}
        answer = await api.post(f"/api/draft-work-orders/{draft_id}/approve", json=edits or None)
    if answer.status_code == 403:
        return back(refused(Action.APPROVE_DRAFT))  # to the top, where the notice is
    notice = {404: "gone", 409: "decided", 422: "edit"}.get(answer.status_code)
    return back(notice, draft_id)


@router.post("/drafts/{draft_id}/reject")
async def reject(request: Request, draft_id: uuid.UUID, token: Token = None):
    """The maintenance planner turns the draft work order down."""
    if not token:
        return NO_WORKSPACE
    async with maintenance_api(request, token) as api:
        answer = await api.post(f"/api/draft-work-orders/{draft_id}/reject")
    if answer.status_code == 403:
        return back(refused(Action.REJECT_DRAFT))
    notice = {404: "gone", 409: "decided"}.get(answer.status_code)
    return back(notice, None if notice == "gone" else draft_id)
