"""A role for each workspace, and the activity log.

Revision ID: 0003
Revises: 0002

Only adds: a revision of the service that knows nothing of roles keeps working on it.
"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

ROLES = "role IN ('viewer', 'planner', 'admin')"


def upgrade() -> None:
    op.add_column(
        "workspaces", sa.Column("role", sa.String, server_default="planner", nullable=False)
    )
    op.create_check_constraint("workspaces_role", "workspaces", ROLES)
    op.create_table(
        "activity",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column(
            "workspace_id",
            sa.Uuid,
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("role", sa.String, nullable=False),
        sa.Column("action", sa.String, nullable=False),
        sa.Column("outcome", sa.String, nullable=False),
        sa.Column("detail", sa.String),
        sa.Column("at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("outcome IN ('done', 'refused')", name="activity_outcome"),
    )
    op.create_index("activity_workspace", "activity", ["workspace_id", "id"])


def downgrade() -> None:
    op.drop_table("activity")
    op.drop_constraint("workspaces_role", "workspaces")
    op.drop_column("workspaces", "role")
