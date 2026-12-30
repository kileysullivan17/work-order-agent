"""The maintenance system's tables.

Reference data is shared and read-only: turbines, owners, operating guidance, and the
inspection campaign that every new workspace is seeded from. Everything a visitor can
change carries workspace_id and is deleted with its workspace.
"""

import uuid
from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

UNDECIDED, APPROVED, REJECTED = "undecided", "approved", "rejected"
VIEWER, PLANNER, ADMIN = "viewer", "planner", "admin"
AGENT = "agent"  # who the agent acts as; no person has it
DONE, REFUSED = "done", "refused"
RUNNING, AWAITING_PLANNER, COMPLETE, FAILED = "running", "awaiting_planner", "complete", "failed"

SEVERITY_CHECK = "severity_level BETWEEN 1 AND 5"


class Base(DeclarativeBase):
    type_annotation_map = {datetime: DateTime(timezone=True)}


class Turbine(Base):
    """One row of data/turbines.csv: a turbine and its lost production."""

    __tablename__ = "turbines"

    id: Mapped[str] = mapped_column(primary_key=True)
    baseline_from: Mapped[date]
    baseline_to: Mapped[date]
    assessed_from: Mapped[date]
    assessed_to: Mapped[date]
    records_assessed: Mapped[int]
    expected_mwh: Mapped[float]
    actual_mwh: Mapped[float]
    lost_mwh: Mapped[float]
    lost_pct: Mapped[float]
    farm_curve_lost_pct: Mapped[float]


class Owner(Base):
    """An invented turbine owner, with its own operating guidance."""

    __tablename__ = "owners"

    id: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]

    guidance: Mapped[list["Guidance"]] = relationship(order_by="Guidance.severity_level")


class Guidance(Base):
    """What one owner requires for one severity level."""

    __tablename__ = "guidance"
    __table_args__ = (CheckConstraint(SEVERITY_CHECK, name="guidance_severity_level"),)

    owner_id: Mapped[str] = mapped_column(
        ForeignKey("owners.id", ondelete="CASCADE"), primary_key=True
    )
    severity_level: Mapped[int] = mapped_column(primary_key=True)
    stop_turbine: Mapped[bool]
    repair_within_days: Mapped[int | None]
    wording: Mapped[str] = mapped_column(server_default="")


class CampaignFinding(Base):
    """One inspection finding of the inspection campaign, before any workspace copies it."""

    __tablename__ = "campaign_findings"
    __table_args__ = (CheckConstraint(SEVERITY_CHECK, name="campaign_findings_severity_level"),)

    id: Mapped[str] = mapped_column(primary_key=True)
    turbine_id: Mapped[str] = mapped_column(ForeignKey("turbines.id"))
    location: Mapped[str]
    severity_level: Mapped[int]
    description: Mapped[str]
    found_on: Mapped[date]


class Workspace(Base):
    """A private copy of the sample data: a guest's, found by the hash of their cookie, or
    the one team workspace that everyone who signs in shares.
    """

    __tablename__ = "workspaces"
    __table_args__ = (
        CheckConstraint(f"role IN ('{VIEWER}', '{PLANNER}', '{ADMIN}')", name="workspaces_role"),
        Index("workspaces_one_team", "team", unique=True, postgresql_where=text("team")),
    )
    # Who is acting in this request, set when a sign-in finds the workspace. Not a column.
    signed_in = None
    # The run the agent is calling for, when it is the agent that calls. Not a column.
    agent_run = None

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    token_hash: Mapped[str] = mapped_column(unique=True)
    owner_id: Mapped[str | None] = mapped_column(ForeignKey("owners.id"))
    # The role its guest is trying. Python-side too, so a new workspace has it before a reload.
    role: Mapped[str] = mapped_column(default=PLANNER, server_default=PLANNER)
    team: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    last_seen_at: Mapped[datetime] = mapped_column(server_default=func.now(), index=True)

    @property
    def acting_role(self) -> str:
        """The role this request acts in: the agent's, the signed-in person's, or the one a
        guest tries.
        """
        if self.agent_run is not None:
            return AGENT
        return self.signed_in.role if self.signed_in else self.role

    @property
    def person(self) -> str | None:
        return self.signed_in.name if self.signed_in else None


class SignIn(Base):
    """One person signed in through Entra, until it expires or they sign out.

    The role is the one in their token when they signed in. No email address is kept.
    """

    __tablename__ = "sign_ins"
    __table_args__ = (
        CheckConstraint(f"role IN ('{VIEWER}', '{PLANNER}', '{ADMIN}')", name="sign_ins_role"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    token_hash: Mapped[str] = mapped_column(unique=True)
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    person_id: Mapped[str]
    name: Mapped[str]
    role: Mapped[str]
    created_at: Mapped[datetime]
    expires_at: Mapped[datetime]


class InspectionFinding(Base):
    __tablename__ = "inspection_findings"
    __table_args__ = (CheckConstraint(SEVERITY_CHECK, name="inspection_findings_severity_level"),)

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True
    )
    id: Mapped[str] = mapped_column(primary_key=True)
    turbine_id: Mapped[str] = mapped_column(ForeignKey("turbines.id"))
    location: Mapped[str]
    severity_level: Mapped[int]
    description: Mapped[str]
    found_on: Mapped[date]


class DraftWorkOrder(Base):
    __tablename__ = "draft_work_orders"
    __table_args__ = (
        CheckConstraint(
            f"status IN ('{UNDECIDED}', '{APPROVED}', '{REJECTED}')",
            name="draft_work_orders_status",
        ),
        Index("draft_work_orders_workspace_owner", "workspace_id", "owner_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    owner_id: Mapped[str] = mapped_column(ForeignKey("owners.id"))
    turbine_id: Mapped[str] = mapped_column(ForeignKey("turbines.id"))
    title: Mapped[str]
    explanation: Mapped[str]
    priority_score: Mapped[float]
    forced_by: Mapped[str | None]
    stop_turbine: Mapped[bool] = mapped_column(server_default="false")
    repair_by: Mapped[date | None]
    ungrouped: Mapped[bool] = mapped_column(server_default="false")
    status: Mapped[str] = mapped_column(server_default=UNDECIDED)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())

    findings: Mapped[list["DraftWorkOrderFinding"]] = relationship(
        order_by="DraftWorkOrderFinding.finding_id", passive_deletes=True
    )

    @property
    def finding_ids(self) -> list[str]:
        return [link.finding_id for link in self.findings]


class DraftWorkOrderFinding(Base):
    """Puts an inspection finding in a draft work order: at most one for each owner."""

    __tablename__ = "draft_work_order_findings"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "finding_id"],
            ["inspection_findings.workspace_id", "inspection_findings.id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint(
            "workspace_id", "owner_id", "finding_id", name="one_draft_per_finding_per_owner"
        ),
    )

    draft_work_order_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("draft_work_orders.id", ondelete="CASCADE"), primary_key=True
    )
    finding_id: Mapped[str] = mapped_column(primary_key=True)
    workspace_id: Mapped[uuid.UUID]
    owner_id: Mapped[str] = mapped_column(ForeignKey("owners.id"))


class WorkOrder(Base):
    """What an approval creates. One for each approved draft work order, never two."""

    __tablename__ = "work_orders"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    draft_work_order_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("draft_work_orders.id", ondelete="CASCADE"), unique=True
    )
    turbine_id: Mapped[str] = mapped_column(ForeignKey("turbines.id"))
    title: Mapped[str]
    description: Mapped[str]
    stop_turbine: Mapped[bool]
    repair_by: Mapped[date | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())

    draft: Mapped[DraftWorkOrder] = relationship()

    @property
    def finding_ids(self) -> list[str]:
        return self.draft.finding_ids

    @property
    def owner_id(self) -> str:
        return self.draft.owner_id


class Approval(Base):
    """The maintenance planner's decision on a draft work order. One for each draft."""

    __tablename__ = "approvals"
    __table_args__ = (
        CheckConstraint(f"decision IN ('{APPROVED}', '{REJECTED}')", name="approvals_decision"),
        CheckConstraint(f"actor = '{PLANNER}'", name="approvals_actor_is_the_planner"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    draft_work_order_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("draft_work_orders.id", ondelete="CASCADE"), unique=True
    )
    decision: Mapped[str]
    edits: Mapped[dict | None] = mapped_column(JSONB)
    actor: Mapped[str]
    decided_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Activity(Base):
    """One line of a workspace's activity log. Lines are added, never changed."""

    __tablename__ = "activity"
    __table_args__ = (
        CheckConstraint(f"outcome IN ('{DONE}', '{REFUSED}')", name="activity_outcome"),
        Index("activity_workspace", "workspace_id", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    role: Mapped[str]
    action: Mapped[str]
    outcome: Mapped[str]
    detail: Mapped[str | None]
    person: Mapped[str | None]  # empty for a guest
    at: Mapped[datetime] = mapped_column(server_default=func.now())


class Run(Base):
    """One run of the agent: at most one for a workspace under each owner.

    Its ID is also the thread LangGraph keeps the run's state under.
    """

    __tablename__ = "runs"
    __table_args__ = (
        CheckConstraint(
            f"status IN ('{RUNNING}', '{AWAITING_PLANNER}', '{COMPLETE}', '{FAILED}')",
            name="runs_status",
        ),
        UniqueConstraint("workspace_id", "owner_id", name="one_run_per_workspace_per_owner"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    owner_id: Mapped[str] = mapped_column(ForeignKey("owners.id"))
    status: Mapped[str] = mapped_column(server_default=RUNNING)
    # How the findings were grouped: model, example, ungrouped or none. Empty until saved.
    grouping: Mapped[str | None]
    started_at: Mapped[datetime] = mapped_column(server_default=func.now())


class RunDay(Base):
    """How many runs asked the model on one day, across every workspace: the daily cap."""

    __tablename__ = "run_days"

    day: Mapped[date] = mapped_column(Date, primary_key=True)
    started: Mapped[int]


class ExampleRun(Base):
    """The groups of the last run under an owner that passed the eval gate. Served in place
    of a new model call once the daily cap is reached. Sample data only: it comes from the
    gate's own run, never a visitor's.
    """

    __tablename__ = "example_runs"

    owner_id: Mapped[str] = mapped_column(
        ForeignKey("owners.id", ondelete="CASCADE"), primary_key=True
    )
    groups: Mapped[list] = mapped_column(JSONB)
    stored_at: Mapped[datetime] = mapped_column(server_default=func.now())
