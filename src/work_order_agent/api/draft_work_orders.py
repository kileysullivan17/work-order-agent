import uuid
from typing import Annotated

from fastapi import APIRouter, Body, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..activity import record
from ..models import (
    APPROVED,
    PLANNER,
    REJECTED,
    RUNNING,
    UNDECIDED,
    Approval,
    DraftWorkOrder,
    DraftWorkOrderFinding,
    InspectionFinding,
    Turbine,
    WorkOrder,
    Workspace,
)
from ..permissions import Action
from .deps import (
    AFTER_COMMIT,
    NO_WORKSPACE,
    REFUSED_ROLE,
    CallerToken,
    CurrentWorkspace,
    DbSession,
    allowed_to,
)
from .schemas import DraftWorkOrderIn, DraftWorkOrderOut, Edits, WorkOrderOut

router = APIRouter(prefix="/draft-work-orders", tags=["draft work orders"], responses=NO_WORKSPACE)

NOT_FOUND = {404: {"description": "No such draft work order in this workspace."}}
DECIDED = {409: {"description": "The draft work order was already decided the other way."}}


def own_draft(
    session: Session, workspace: Workspace, draft_id: uuid.UUID, lock: bool = False
) -> DraftWorkOrder:
    """A draft in the caller's workspace, made under its current owner.

    Another workspace's draft does not exist here, and neither does one made under the
    owner the workspace is not currently using.
    """
    query = select(DraftWorkOrder).where(
        DraftWorkOrder.id == draft_id,
        DraftWorkOrder.workspace_id == workspace.id,
        DraftWorkOrder.owner_id == workspace.owner_id,
    )
    if lock:
        # Two approvals of one draft arriving together wait for each other here.
        query = query.with_for_update()
    draft = session.scalar(query)
    if draft is None:
        raise HTTPException(404, "No such draft work order")
    return draft


def tell_the_agent(request: Request, session: Session, token: str | None) -> None:
    """Once this decision is saved, let the agent's run for this workspace look again.

    The maintenance API knows nothing about the agent beyond this call: the service
    registers what to do, and a maintenance system with no agent registers nothing.
    """
    on_decision = getattr(request.app.state, "on_decision", None)
    if on_decision and token:
        session.info.setdefault(AFTER_COMMIT, []).append(lambda: on_decision(request.app, token))


@router.get("", summary="List the draft work orders")
def list_drafts(session: DbSession, workspace: CurrentWorkspace) -> list[DraftWorkOrderOut]:
    """This workspace's draft work orders under its current owner. Drafts that stop a
    turbine come first, then the highest priority score. Decided drafts stay in the list
    with their status.
    """
    query = (
        select(DraftWorkOrder)
        .where(
            DraftWorkOrder.workspace_id == workspace.id,
            DraftWorkOrder.owner_id == workspace.owner_id,
        )
        .order_by(
            DraftWorkOrder.stop_turbine.desc(),
            DraftWorkOrder.priority_score.desc(),
            DraftWorkOrder.created_at,
        )
    )
    return session.scalars(query).all()


@router.post(
    "",
    status_code=201,
    summary="Propose a draft work order",
    responses=REFUSED_ROLE
    | {
        409: {"description": "A finding is already in a draft, or the run has stopped."},
    },
)
def create_draft(
    body: DraftWorkOrderIn,
    session: DbSession,
    workspace: Annotated[Workspace, allowed_to(Action.CREATE_DRAFT)],
) -> DraftWorkOrderOut:
    """Propose repairing one or more inspection findings on one turbine.

    For the agent alone, with its own token, while its run is running. Nothing is booked:
    the draft work order waits for the maintenance planner. The priority score is taken as
    given, because it is calculated in code before this call. Under one owner, an
    inspection finding can be in only one draft work order.
    """
    if workspace.agent_run.status != RUNNING:
        raise HTTPException(409, "The run has stopped; it proposes nothing more")
    if len(set(body.finding_ids)) != len(body.finding_ids):
        raise HTTPException(422, "An inspection finding is listed twice")
    if session.get(Turbine, body.turbine_id) is None:
        raise HTTPException(422, "No such turbine")
    findings = session.scalars(
        select(InspectionFinding).where(
            InspectionFinding.workspace_id == workspace.id,
            InspectionFinding.id.in_(body.finding_ids),
        )
    ).all()
    if len(findings) != len(body.finding_ids):
        raise HTTPException(422, "An inspection finding does not exist in this workspace")
    if any(f.turbine_id != body.turbine_id for f in findings):
        raise HTTPException(422, "An inspection finding is on a different turbine")

    draft = DraftWorkOrder(
        workspace_id=workspace.id,
        owner_id=workspace.owner_id,
        status=UNDECIDED,
        **body.model_dump(exclude={"finding_ids"}),
    )
    draft.findings = [
        DraftWorkOrderFinding(
            finding_id=finding_id, workspace_id=workspace.id, owner_id=workspace.owner_id
        )
        for finding_id in body.finding_ids
    ]
    session.add(draft)
    try:
        session.flush()
    except IntegrityError as e:
        raise HTTPException(
            409, "An inspection finding is already in a draft work order under this owner"
        ) from e
    session.refresh(draft)
    return draft


@router.get("/{draft_work_order_id}", summary="Read one draft work order", responses=NOT_FOUND)
def get_draft(
    draft_work_order_id: uuid.UUID, session: DbSession, workspace: CurrentWorkspace
) -> DraftWorkOrderOut:
    """One draft work order of this workspace, with its inspection findings and status."""
    return own_draft(session, workspace, draft_work_order_id)


@router.post(
    "/{draft_work_order_id}/approve",
    summary="Approve a draft work order",
    responses=NOT_FOUND | DECIDED | REFUSED_ROLE,
)
def approve_draft(
    draft_work_order_id: uuid.UUID,
    request: Request,
    session: DbSession,
    token: CallerToken,
    workspace: Annotated[Workspace, allowed_to(Action.APPROVE_DRAFT)],
    edits: Annotated[Edits | None, Body()] = None,
) -> WorkOrderOut:
    """The maintenance planner's approval: turns the draft work order into a work order,
    with or without edits.

    For the planner only. The agent's token is refused here, whatever it was granted.
    Approving a draft that is already approved changes nothing and returns the same
    work order, so a double click cannot book a repair twice.
    """
    draft = own_draft(session, workspace, draft_work_order_id, lock=True)
    if draft.status == REJECTED:
        raise HTTPException(409, "This draft work order was rejected")
    tell_the_agent(request, session, token)
    if draft.status == APPROVED:
        return session.scalars(
            select(WorkOrder).where(WorkOrder.draft_work_order_id == draft.id)
        ).one()

    # A field left out, or sent as null, keeps the draft's value.
    changed = edits.model_dump(exclude_none=True, mode="json") if edits else {}
    work_order = WorkOrder(
        workspace_id=workspace.id,
        draft_work_order_id=draft.id,
        turbine_id=draft.turbine_id,
        title=edits.title if "title" in changed else draft.title,
        description=edits.description if "description" in changed else draft.explanation,
        stop_turbine=draft.stop_turbine,
        repair_by=edits.repair_by if "repair_by" in changed else draft.repair_by,
    )
    draft.status = APPROVED
    record(session, workspace, Action.APPROVE_DRAFT, f"{draft.turbine_id}: {work_order.title}")
    session.add_all(
        [
            work_order,
            Approval(
                workspace_id=workspace.id,
                draft_work_order_id=draft.id,
                decision=APPROVED,
                edits=changed or None,
                actor=PLANNER,
            ),
        ]
    )
    session.flush()
    session.refresh(work_order)
    return work_order


@router.post(
    "/{draft_work_order_id}/reject",
    summary="Reject a draft work order",
    responses=NOT_FOUND | DECIDED | REFUSED_ROLE,
)
def reject_draft(
    draft_work_order_id: uuid.UUID,
    request: Request,
    session: DbSession,
    token: CallerToken,
    workspace: Annotated[Workspace, allowed_to(Action.REJECT_DRAFT)],
) -> DraftWorkOrderOut:
    """The maintenance planner turns the draft work order down. No work order is created.

    For the planner only. The agent's token is refused here, whatever it was granted.
    Rejecting a draft that is already rejected changes nothing.
    """
    draft = own_draft(session, workspace, draft_work_order_id, lock=True)
    if draft.status == APPROVED:
        raise HTTPException(409, "This draft work order was approved")
    tell_the_agent(request, session, token)
    if draft.status == UNDECIDED:
        draft.status = REJECTED
        record(session, workspace, Action.REJECT_DRAFT, f"{draft.turbine_id}: {draft.title}")
        session.add(
            Approval(
                workspace_id=workspace.id,
                draft_work_order_id=draft.id,
                decision=REJECTED,
                edits=None,
                actor=PLANNER,
            )
        )
    return draft
