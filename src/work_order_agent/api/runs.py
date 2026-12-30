"""Runs of the agent: started by the maintenance planner's request, resumed by each of
their decisions.

A run happens inside the request that starts it. The agent reaches the maintenance API
through MaintenanceClient over an in-process connection that carries the agent's own
token and the run's ID, so it can read and propose in that run's workspace and nothing
else. It never holds the planner's cookie. The run
stops at the graph's interrupt once the drafts are saved; LangGraph's Postgres
checkpointer keeps its state until a decision resumes it.

The eval gate starts runs too, before a new revision takes any visitor. It sends a key
that only it holds. Its runs take no place under the daily cap, which is for visitors.
The stored example comes from the gate alone: a run of its own that it asks to be kept
once it has passed. A visitor's run is never stored.
"""

import logging
import secrets
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Annotated

import anyio.from_thread
import httpx
from fastapi import APIRouter, Header, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.types import Command
from psycopg import AsyncConnection
from psycopg.rows import dict_row
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from ..activity import record, refuse
from ..agent.graph import build_graph
from ..agent_identity import NoAgentToken
from ..client import MaintenanceClient
from ..models import (
    AWAITING_PLANNER,
    COMPLETE,
    FAILED,
    RUNNING,
    UNDECIDED,
    DraftWorkOrder,
    ExampleRun,
    Owner,
    Run,
    RunDay,
    Workspace,
)
from ..permissions import Action, may
from ..workspaces import find_workspace
from .deps import (
    NO_WORKSPACE,
    RUN_HEADER,
    AgentCall,
    CallerToken,
    CurrentWorkspace,
    DbSession,
    FromAgent,
    agent_workspace,
)
from .schemas import RunOut

log = logging.getLogger(__name__)

router = APIRouter(prefix="/runs", tags=["runs"], responses=NO_WORKSPACE)

# The agent's calls never leave the process; this name only fills in the URL.
INTERNAL_URL = "https://maintenance-api.internal"
# A run still marked running after this long was cut off, and may be started again.
STALE_AFTER = timedelta(minutes=5)
GATE_KEY_HEADER = "X-Eval-Gate-Key"
NOT_THE_GATE = "This is not the eval gate's key"
NO_AGENT = "The agent could not get its credentials, so nothing was drafted. Try again soon."

GateKey = Annotated[
    str | None,
    Header(alias=GATE_KEY_HEADER, description="Sent by the eval gate alone. Leave it out."),
]


def from_the_gate(app, key: str | None) -> bool:
    """Whether the request is the eval gate's. A key the service does not hold is refused,
    so the gate can never run as a visitor without noticing.
    """
    if key is None:
        return False
    held = app.state.eval_gate_key
    if not held or not secrets.compare_digest(key.encode(), held.encode()):
        raise HTTPException(403, NOT_THE_GATE)
    return True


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


def begin(
    sessions: sessionmaker,
    token: str | None,
    cap: int,
    has_model: bool,
    gate: bool = False,
    agent: AgentCall | None = None,
) -> Begun:
    """Find the caller's run under the current owner, or record a new one as running.

    The eval gate's runs always ask the model and are not counted under the daily cap.
    """
    now = datetime.now(UTC)
    with sessions() as session, session.begin():
        if agent is not None:
            workspace = agent_workspace(session, agent)
        else:
            workspace = find_workspace(session, token, now)
        if workspace is None:
            raise HTTPException(401, "No workspace: POST /api/workspace first")
        if not may(workspace.acting_role, Action.START_RUN):
            refuse(sessions, workspace, Action.START_RUN)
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
        if has_model and not gate and not within_cap(session, now.date(), cap):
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
        record(session, workspace, Action.START_RUN, session.get(Owner, workspace.owner_id).name)
        session.flush()
        return Begun(RunOut.model_validate(run), new=True, example=example)


def settle(sessions: sessionmaker, run_id: uuid.UUID, result: dict | None) -> RunOut | None:
    """Record where the run now stands. `result` is None when it failed.

    No run becomes the stored example here. Only a run of the eval gate does, and only
    once the gate has passed (see keep_as_example).
    """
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
        return RunOut.model_validate(run)


def grouped_by_model(sessions: sessionmaker, run_id: uuid.UUID) -> str:
    """The owner of a run whose groups came from the grouping model."""
    with sessions() as session, session.begin():
        run = session.get(Run, run_id)
        if run is None:
            raise HTTPException(404, "No such run")
        if run.grouping != "model":
            raise HTTPException(409, "The grouping model did not group this run")
        return run.owner_id


def keep_groups(sessions: sessionmaker, owner_id: str, groups: list[dict]) -> None:
    with sessions() as session, session.begin():
        session.merge(ExampleRun(owner_id=owner_id, groups=groups, stored_at=datetime.now(UTC)))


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


async def advance(app, run_id: uuid.UUID, graph_input) -> dict:
    """Run the graph for one run until it stops at the interrupt or ends."""
    transport = httpx.ASGITransport(app=app)
    token = await app.state.agent_identity.token()
    headers = {"Authorization": f"Bearer {token}", RUN_HEADER: str(run_id)}
    async with (
        httpx.AsyncClient(transport=transport, base_url=INTERNAL_URL, headers=headers) as http,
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
    result = await advance(app, run_id, Command(resume="the planner decided"))
    await run_in_threadpool(settle, sessions, run_id, result)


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
        403: {
            "description": "The workspace's role may not start a run, or an eval gate key was "
            "sent that is not the one the service holds."
        },
        409: {"description": "No owner is chosen for this workspace."},
        429: {"description": "The day's limit on new runs is reached and no example is stored."},
        502: {"description": "The run failed part way; it can be started again."},
        503: {"description": "No database is configured, or the agent got no credentials."},
    },
)
async def start_run(
    request: Request,
    response: Response,
    token: CallerToken,
    agent: FromAgent,
    gate_key: GateKey = None,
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
    gate = from_the_gate(app, gate_key)
    has_model = app.state.grouping_model is not None
    start = (begin, sessions, token, app.state.daily_run_cap, has_model, gate, agent)
    try:
        begun = await run_in_threadpool(*start)
    except IntegrityError:
        # Two requests started the same run together; the other one has it.
        begun = await run_in_threadpool(*start)
    if not begun.new:
        response.status_code = 200
        return begun.run

    try:
        result = await advance(app, begun.run.id, {"example": begun.example})
    except NoAgentToken as e:
        await run_in_threadpool(settle, sessions, begun.run.id, None)
        raise HTTPException(503, NO_AGENT) from e
    except Exception as e:
        log.exception("The run failed")
        await run_in_threadpool(settle, sessions, begun.run.id, None)
        raise HTTPException(
            502, "The run failed part way. POST /api/runs to start it again."
        ) from e
    settled = await run_in_threadpool(settle, sessions, begun.run.id, result)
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


@router.post(
    "/{run_id}/example",
    status_code=204,
    summary="Keep a run as the stored example",
    responses={
        403: {"description": "The eval gate's key is missing or is not the one held here."},
        404: {"description": "No such run."},
        409: {"description": "The grouping model did not group this run."},
    },
)
async def keep_as_example(request: Request, run_id: uuid.UUID, gate_key: GateKey = None) -> None:
    """Store the groups of one of the eval gate's runs as the example for its owner: what
    is served in place of a new run once the day's limit is reached. For the eval gate
    alone, after it has passed; it needs the gate's key and no workspace.
    """
    app = request.app
    if not from_the_gate(app, gate_key):
        raise HTTPException(403, NOT_THE_GATE)
    sessions = app.state.sessions
    if sessions is None:
        raise HTTPException(503, "No database is configured")
    owner_id = await run_in_threadpool(grouped_by_model, sessions, run_id)
    async with checkpointer(app) as saver:
        saved = await saver.aget_tuple({"configurable": {"thread_id": str(run_id)}})
    groups = saved.checkpoint["channel_values"].get("proposal") if saved else None
    if not groups:
        raise HTTPException(409, "The run's groups are no longer held")
    await run_in_threadpool(keep_groups, sessions, owner_id, groups)
