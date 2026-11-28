"""The agent's runs, the daily cap and the stored example.

Revision ID: 0002
Revises: 0001

LangGraph's own checkpoint tables are not made here: its checkpointer creates and upgrades
them itself the first time the service starts a run.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

NOW = sa.func.now()


def upgrade() -> None:
    op.create_table(
        "runs",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column(
            "workspace_id",
            sa.Uuid,
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("owner_id", sa.String, sa.ForeignKey("owners.id"), nullable=False),
        sa.Column("status", sa.String, server_default="running", nullable=False),
        sa.Column("grouping", sa.String),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.CheckConstraint(
            "status IN ('running', 'awaiting_planner', 'complete', 'failed')", name="runs_status"
        ),
        sa.UniqueConstraint("workspace_id", "owner_id", name="one_run_per_workspace_per_owner"),
    )
    # Not tied to a workspace, so deleting an idle workspace never gives a run back to the day.
    op.create_table(
        "run_days",
        sa.Column("day", sa.Date, primary_key=True),
        sa.Column("started", sa.Integer, nullable=False),
    )
    op.create_table(
        "example_runs",
        sa.Column(
            "owner_id", sa.String, sa.ForeignKey("owners.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("groups", postgresql.JSONB, nullable=False),
        sa.Column("stored_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
    )


def downgrade() -> None:
    op.drop_table("example_runs")
    op.drop_table("run_days")
    op.drop_table("runs")
