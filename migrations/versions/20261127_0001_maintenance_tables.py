"""The maintenance system's tables.

Revision ID: 0001
Revises:
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

SEVERITY = "severity_level BETWEEN 1 AND 5"
NOW = sa.func.now()


def timestamp(name: str, **kw) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), server_default=NOW, nullable=False, **kw)


def finding_columns() -> list[sa.Column]:
    return [
        sa.Column("turbine_id", sa.String, sa.ForeignKey("turbines.id"), nullable=False),
        sa.Column("location", sa.String, nullable=False),
        sa.Column("severity_level", sa.Integer, nullable=False),
        sa.Column("description", sa.String, nullable=False),
        sa.Column("found_on", sa.Date, nullable=False),
    ]


def workspace_fk(**kw) -> sa.Column:
    return sa.Column(
        "workspace_id",
        sa.Uuid,
        sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
        **kw,
    )


def draft_fk(**kw) -> sa.Column:
    return sa.Column(
        "draft_work_order_id",
        sa.Uuid,
        sa.ForeignKey("draft_work_orders.id", ondelete="CASCADE"),
        nullable=False,
        **kw,
    )


def upgrade() -> None:
    # Reference data: shared by every workspace, read-only to the API.
    op.create_table(
        "turbines",
        sa.Column("id", sa.String, primary_key=True),
        sa.Column("baseline_from", sa.Date, nullable=False),
        sa.Column("baseline_to", sa.Date, nullable=False),
        sa.Column("assessed_from", sa.Date, nullable=False),
        sa.Column("assessed_to", sa.Date, nullable=False),
        sa.Column("records_assessed", sa.Integer, nullable=False),
        sa.Column("expected_mwh", sa.Float, nullable=False),
        sa.Column("actual_mwh", sa.Float, nullable=False),
        sa.Column("lost_mwh", sa.Float, nullable=False),
        sa.Column("lost_pct", sa.Float, nullable=False),
        sa.Column("farm_curve_lost_pct", sa.Float, nullable=False),
    )
    op.create_table(
        "owners",
        sa.Column("id", sa.String, primary_key=True),
        sa.Column("name", sa.String, nullable=False),
    )
    op.create_table(
        "guidance",
        sa.Column(
            "owner_id", sa.String, sa.ForeignKey("owners.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("severity_level", sa.Integer, primary_key=True),
        sa.Column("stop_turbine", sa.Boolean, nullable=False),
        sa.Column("repair_within_days", sa.Integer),
        sa.Column("wording", sa.String, server_default="", nullable=False),
        sa.CheckConstraint(SEVERITY, name="guidance_severity_level"),
    )
    op.create_table(
        "campaign_findings",
        sa.Column("id", sa.String, primary_key=True),
        *finding_columns(),
        sa.CheckConstraint(SEVERITY, name="campaign_findings_severity_level"),
    )

    # Per visitor: every row belongs to a workspace and is deleted with it.
    op.create_table(
        "workspaces",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("token_hash", sa.String, nullable=False, unique=True),
        sa.Column("owner_id", sa.String, sa.ForeignKey("owners.id")),
        timestamp("created_at"),
        timestamp("last_seen_at"),
    )
    op.create_index("ix_workspaces_last_seen_at", "workspaces", ["last_seen_at"])
    op.create_table(
        "inspection_findings",
        workspace_fk(primary_key=True),
        sa.Column("id", sa.String, primary_key=True),
        *finding_columns(),
        sa.CheckConstraint(SEVERITY, name="inspection_findings_severity_level"),
    )
    op.create_table(
        "draft_work_orders",
        sa.Column("id", sa.Uuid, primary_key=True),
        workspace_fk(),
        sa.Column("owner_id", sa.String, sa.ForeignKey("owners.id"), nullable=False),
        sa.Column("turbine_id", sa.String, sa.ForeignKey("turbines.id"), nullable=False),
        sa.Column("title", sa.String, nullable=False),
        sa.Column("explanation", sa.String, nullable=False),
        sa.Column("priority_score", sa.Float, nullable=False),
        sa.Column("forced_by", sa.String),
        sa.Column("stop_turbine", sa.Boolean, server_default="false", nullable=False),
        sa.Column("repair_by", sa.Date),
        sa.Column("ungrouped", sa.Boolean, server_default="false", nullable=False),
        sa.Column("status", sa.String, server_default="undecided", nullable=False),
        timestamp("created_at"),
        sa.CheckConstraint(
            "status IN ('undecided', 'approved', 'rejected')", name="draft_work_orders_status"
        ),
    )
    op.create_index(
        "draft_work_orders_workspace_owner", "draft_work_orders", ["workspace_id", "owner_id"]
    )
    op.create_table(
        "draft_work_order_findings",
        draft_fk(primary_key=True),
        sa.Column("finding_id", sa.String, primary_key=True),
        sa.Column("workspace_id", sa.Uuid, nullable=False),
        sa.Column("owner_id", sa.String, sa.ForeignKey("owners.id"), nullable=False),
        sa.ForeignKeyConstraint(
            ["workspace_id", "finding_id"],
            ["inspection_findings.workspace_id", "inspection_findings.id"],
            ondelete="CASCADE",
        ),
        # Under one owner, a finding is in at most one draft work order.
        sa.UniqueConstraint(
            "workspace_id", "owner_id", "finding_id", name="one_draft_per_finding_per_owner"
        ),
    )
    op.create_table(
        "work_orders",
        sa.Column("id", sa.Uuid, primary_key=True),
        workspace_fk(),
        # Unique: approving a draft twice can never make two work orders.
        draft_fk(unique=True),
        sa.Column("turbine_id", sa.String, sa.ForeignKey("turbines.id"), nullable=False),
        sa.Column("title", sa.String, nullable=False),
        sa.Column("description", sa.String, nullable=False),
        sa.Column("stop_turbine", sa.Boolean, nullable=False),
        sa.Column("repair_by", sa.Date),
        timestamp("created_at"),
    )
    op.create_index("ix_work_orders_workspace_id", "work_orders", ["workspace_id"])
    op.create_table(
        "approvals",
        sa.Column("id", sa.Uuid, primary_key=True),
        workspace_fk(),
        draft_fk(unique=True),
        sa.Column("decision", sa.String, nullable=False),
        sa.Column("edits", postgresql.JSONB),
        sa.Column("actor", sa.String, nullable=False),
        timestamp("decided_at"),
        sa.CheckConstraint("decision IN ('approved', 'rejected')", name="approvals_decision"),
        # Only a person approves.
        sa.CheckConstraint("actor = 'planner'", name="approvals_actor_is_the_planner"),
    )


def downgrade() -> None:
    for table in (
        "approvals",
        "work_orders",
        "draft_work_order_findings",
        "draft_work_orders",
        "inspection_findings",
        "workspaces",
        "campaign_findings",
        "guidance",
        "owners",
        "turbines",
    ):
        op.drop_table(table)
