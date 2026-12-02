"""create agent.sessions table

Revision ID: 0001_create_agent_sessions
Revises:
Create Date: 2026-12-01 00:00:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0001_create_agent_sessions"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE SCHEMA IF NOT EXISTS agent")
    op.create_table(
        "sessions",
        sa.Column("project_id", sa.String(length=64), nullable=False),
        sa.Column("sdk_session_id", sa.String(length=255), nullable=True),
        sa.Column("workspace_path", sa.String(length=512), nullable=False),
        sa.Column("topic_id", sa.String(length=64), nullable=True),
        sa.Column("topic_version", sa.Integer(), nullable=True),
        sa.Column(
            "last_seen_script_version",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
        sa.Column(
            "last_seen_snapshot",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=True,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("project_id"),
        schema="agent",
    )


def downgrade() -> None:
    op.drop_table("sessions", schema="agent")
