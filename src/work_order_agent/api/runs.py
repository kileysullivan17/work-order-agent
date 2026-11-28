"""Runs of the agent: started by the maintenance planner's request, resumed by each of
their decisions.

A run happens inside the request that starts it. The agent reaches the maintenance API
through MaintenanceClient over an in-process connection that carries the caller's
workspace cookie, so it can read and propose in that workspace and nothing else. The run
stops at the graph's interrupt once the drafts are saved; LangGraph's Postgres
checkpointer keeps its state until a decision resumes it.
"""

import logging
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Annotated

import anyio.from_thread
import httpx
from fastapi import APIRouter, Cookie, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.types import Command
from psycopg import AsyncConnection
from psycopg.rows import dict_row
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from ..agent.graph import build_graph
from ..client import MaintenanceClient
from ..models import (
    AWAITING_PLANNER,
    COMPLETE,
    FAILED,
    RUNNING,
    UNDECIDED,
    DraftWorkOrder,
    ExampleRun,
    Run,
    RunDay,
    Workspace,
)
from ..workspaces import COOKIE, find_workspace
from .deps import NO_WORKSPACE, CurrentWorkspace, DbSession
from .schemas import RunOut

log = logging.getLogger(__name__)

router = APIRouter(prefix="/runs", tags=["runs"], responses=NO_WORKSPACE)

# The agent's calls never leave the process; this name only fills in the URL.
INTERNAL_URL = "https://maintenance-api.internal"
# A run still marked running after this long was cut off, and may be started again.
STALE_AFTER = timedelta(minutes=5)


@dataclass
class Begun:
    run: RunOut
    new: bool
    example: list[dict] | None = None


def within_cap(session: Session, day: date, cap: int) -> bool:
    """Count one more run that asks the model today, unless the day's cap is reached.

    One statement, so two runs starting together cannot both take the last place.
    """
    if cap <= 0:
        return False
    counted = insert(RunDay).values(day=day, started=1)
    counted = counted.on_conflict_do_update(
        index_elements=[RunDay.day],
        set_={"started": RunDay.started + 1},
        where=RunDay.started < cap,
    ).returning(RunDay.started)
    return session.scalar(counted) is not None


def in_progress(run: Run, now: datetime) -> bool:
    """Whether the run is running now, not cut off some time ago."""
    return run.status == RUNNING and now - run.started_at <= STALE_AFTER


def lock_workspace(session: Session, workspace: Workspace) -> None:
    """Make starting a run and switching the owner wait for each other.

    A run belongs to the owner it started under, and its drafts are saved under the
    workspace's owner at that moment, so the owner must not change while it runs.
    """
    session.execute(select(Workspace.id).where(Workspace.id == workspace.id).with_for_update())
    session.refresh(workspace)


def undecided_drafts(session: Session, run: Run) -> int:
    return session.scalar(
        select(func.count())
        .select_from(DraftWorkOrder)
        .where(
            DraftWorkOrder.workspace_id == run.workspace_id,
            DraftWorkOrder.owner_id == run.owner_id,
            DraftWorkOrder.status == UNDECIDED,
        )
    )


def as_it_stands(session: Session, run: Run) -> Run:
    """The run with its status brought up to date from the drafts themselves.

    A run waits for the planner only while a draft is undecided. If the resume after the
    last decision never happened, the drafts still say the run is complete.
    """
    if run.status == AWAITING_PLANNER and undecided_drafts(session, run) == 0:
        run.status = COMPLETE
    return run


def begin(sessions: sessionmaker, token: str | None, cap: int, has_model: bool) -> Begun:
    """Find the caller's run under the current owner, or record a new one as running."""
    now = datetime.now(UTC)
    with sessions() as session, session.begin():
        workspace = find_workspace(session, token, now)
        if workspace is None:
            raise HTTPException(401, "No workspace: POST /api/workspace first")
        lock_workspace(session, workspace)
        if workspace.owner_id is None:
            raise HTTPException(409, "Choose an owner first: PUT /api/workspace/owner")
        run = session.scalar(
            select(Run)
            .where(Run.workspace_id == workspace.id, Run.owner_id == workspace.owner_id)
            .with_for_update()
        )
        if run is not None:
            cut_off = run.status == RUNNING and not in_progress(run, now)
            if run.status != FAILED and not cut_off:
                return Begun(RunOut.model_validate(as_it_stands(session, run)), new=False)
            session.delete(run)
            session.flush()

        example = None
        if has_model and not within_cap(session, now.date(), cap):
            stored = session.get(ExampleRun, workspace.owner_id)
            if stored is None:
                raise HTTPException(
                    429,
                    "Today's limit on new runs is reached, and no example run is stored "
                    "yet for this owner. Try again tomorrow.",
                )
            example = stored.groups
        run = Run(
            workspace_id=workspace.id, owner_id=workspace.owner_id, status=RUNNING, started_at=now
        )
        session.add(run)
        session.flush()
        return Begun(RunOut.model_validate(run), new=True, example=example)


def settle(
    sessions: sessionmaker, run_id: uuid.UUID, result: dict | None, started: bool
) -> RunOut | None:
    """Record where the run now stands. `result` is None when it failed."""
    with sessions() as session, session.begin():
        run = session.get(Run, run_id, with_for_update=True)
        if run is None:  # the workspace was deleted meanwhile
            return None
        if result is None:
            run.status = FAILED
            return RunOut.model_validate(run)
        undecided = undecided_drafts(session, run)
        # Two decisions arriving together resume the run twice; the drafts themselves say
        # whether anything is left, whichever resume finishes last.
        waiting = "__interrupt__" in result and undecided > 0
        run.status = AWAITING_PLANNER if waiting else COMPLETE
        run.grouping = result.get("grouping", run.grouping)
        if started and run.grouping == "model" and result.get("proposal"):
            session.merge(
                ExampleRun(
                    owner_id=run.owner_id, groups=result["proposal"], stored_at=datetime.now(UTC)
                )
            )
        return RunOut.model_validate(run)


def awaiting_run(sessions: sessionmaker, token: str) -> uuid.UUID | None:
    """The caller's run under the current owner, if it is waiting for the planner."""
    with sessions() as session, session.begin():
        workspace = find_workspace(session, token, datetime.now(UTC))
        if workspace is None or workspace.owner_id is None:
            return None
        return session.scalar(
            select(Run.id).where(
                Run.workspace_id == workspace.id,
                Run.owner_id == workspace.owner_id,
                Run.status == AWAITING_PLANNER,
            )
        )


def psycopg_url(url: str) -> str:
    """The connection string as psycopg itself reads it, with no SQLAlchemy driver name."""
    scheme, sep, rest = url.partition("://")
    return scheme.split("+")[0] + sep + rest


@asynccontextmanager
async def checkpointer(app) -> AsyncIterator[AsyncPostgresSaver]:
    """LangGraph's checkpointer on the service's own Postgres, for one request.

    A connection for each request, not a pool: a run is one request long. Statements are
    not prepared, because Neon's pooled connections do not keep them.
    """
    connection = await AsyncConnection.connect(
        psycopg_url(app.state.database_url),
        autocommit=True,
        prepare_threshold=None,
        row_factory=dict_row,
    )
    async with connection:
        saver = AsyncPostgresSaver(connection)
        if not app.state.checkpoints_ready:
            await saver.setup()  # creates or upgrades LangGraph's own tables
            app.state.checkpoints_ready = True
        yield saver


async def advance(app, token: str, run_id: uuid.UUID, graph_input) -> dict:
    """Run the graph for one workspace until it stops at the interrupt or ends."""
    transport = httpx.ASGITransport(app=app)
    cookies = {COOKIE: token}
    async with (
        httpx.AsyncClient(transport=transport, base_url=INTERNAL_URL, cookies=cookies) as http,
        checkpointer(app) as saver,
    ):
        graph = build_graph(
            MaintenanceClient(http), app.state.grouping_model, saver, tracer=app.state.tracer
        )
        return await graph.ainvoke(graph_input, {"configurable": {"thread_id": str(run_id)}})


async def resume_run(app, token: str) -> None:
    sessions = app.state.sessions
    run_id = await run_in_threadpool(awaiting_run, sessions, token)
    if run_id is None:
        return
    result = await advance(app, token, run_id, Command(resume="the planner decided"))
    await run_in_threadpool(settle, sessions, run_id, result, False)


def resume_after_decision(app, token: str) -> None:
    """Resume the caller's run once a planner decision is saved.

    Called from the request's worker thread, after its commit. The decision is already
    the planner's and already saved, so nothing that goes wrong here may undo it or turn
    the planner's request into an error.
    """
    try:
        anyio.from_thread.run(resume_run, app, token)
    except Exception:
        log.exception("Could not resume the run after a planner decision")


@router.post(
    "",
    status_code=201,
    summary="Start a run of the agent",
    responses={
        200: {"description": "This workspace already has a run under its owner; it is returned."},
        409: {"description": "No owner is chosen for this workspace."},
        429: {"description": "The day's limit on new runs is reached and no example is stored."},
        502: {"description": "The run failed part way; it can be started again."},
        503: {"description": "The service has no database configured."},
    },
)
async def start_run(
    request: Request,
    response: Response,
    token: Annotated[str | None, Cookie(alias=COOKIE)] = None,
) -> RunOut:
    """Have the agent turn this workspace's inspection findings into draft work orders
    under the current owner, then wait for the maintenance planner.

    Code calculates each priority score and applies the operating guidance; a finding that
    stops its turbine gets a draft work order of its own. A model groups the rest and
    explains each group. The run decides nothing: it stops once the drafts are saved, and
    each approval or rejection resumes it until none is undecided. A workspace has one run
    under each owner. Once the day's limit on new runs is reached, the groups of a stored
    example run are used and the run says so in `grouping`.
    """
    app = request.app
    sessions = app.state.sessions
    if sessions is None:
        raise HTTPException(503, "No database is configured")
    has_model = app.state.grouping_model is not None
    try:
        begun = await run_in_threadpool(begin, sessions, token, app.state.daily_run_cap, has_model)
    except IntegrityError:
        # Two requests started the same run together; the other one has it.
        begun = await run_in_threadpool(begin, sessions, token, app.state.daily_run_cap, has_model)
    if not begun.new:
        response.status_code = 200
        return begun.run

    try:
        result = await advance(app, token, begun.run.id, {"example": begun.example})
    except Exception as e:
        log.exception("The run failed")
        await run_in_threadpool(settle, sessions, begun.run.id, None, True)
        raise HTTPException(
            502, "The run failed part way. POST /api/runs to start it again."
        ) from e
    settled = await run_in_threadpool(settle, sessions, begun.run.id, result, True)
    if settled is None:
        raise HTTPException(401, "No workspace: POST /api/workspace first")
    return settled


@router.get(
    "/current",
    summary="Read the current run",
    responses={404: {"description": "No run has been started under this owner."}},
)
def current_run(session: DbSession, workspace: CurrentWorkspace) -> RunOut:
    """This workspace's run under its current owner: whether it is waiting for the
    maintenance planner, and how the inspection findings were grouped.
    """
    run = session.scalar(
        select(Run).where(Run.workspace_id == workspace.id, Run.owner_id == workspace.owner_id)
    )
    if run is None:
        raise HTTPException(404, "No run has been started under this owner")
    return as_it_stands(session, run)
