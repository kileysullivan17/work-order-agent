"""Sign-ins, the team workspace they share, and names in the activity log.

Revision ID: 0004
Revises: 0003

Only adds: a revision of the service that knows nothing of sign-in keeps working on it.
"""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "workspaces", sa.Column("team", sa.Boolean, server_default=sa.false(), nullable=False)
    )
    # One team workspace at most.
    op.create_index(
        "workspaces_one_team",
        "workspaces",
        ["team"],
        unique=True,
        postgresql_where=sa.text("team"),
    )
    op.add_column("activity", sa.Column("person", sa.String))
    op.create_table(
        "sign_ins",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("token_hash", sa.String, nullable=False, unique=True),
        sa.Column(
            "workspace_id",
            sa.Uuid,
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("person_id", sa.String, nullable=False),
        sa.Column("name", sa.String, nullable=False),
        sa.Column("role", sa.String, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("role IN ('viewer', 'planner', 'admin')", name="sign_ins_role"),
    )


def downgrade() -> None:
    op.drop_table("sign_ins")
    op.drop_column("activity", "person")
    op.execute("DELETE FROM workspaces WHERE team")
    op.drop_index("workspaces_one_team", "workspaces")
    op.drop_column("workspaces", "team")
