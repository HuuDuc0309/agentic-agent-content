"""Initial core schema tables.

Revision ID: 0001_initial_core
Revises:
Create Date: 2026-04-01 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0001_initial_core"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CORE_SCHEMA = "core"


def upgrade() -> None:
    op.execute(sa.text(f"CREATE SCHEMA IF NOT EXISTS {CORE_SCHEMA}"))

    op.create_table(
        "topics",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("current_version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("id"),
        schema=CORE_SCHEMA,
    )

    op.create_table(
        "topic_versions",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("topic_id", sa.String(length=64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("config", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(["topic_id"], [f"{CORE_SCHEMA}.topics.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("topic_id", "version", name="uq_topic_versions_topic_version"),
        schema=CORE_SCHEMA,
    )
    op.create_index(
        "ix_core_topic_versions_topic_id",
        "topic_versions",
        ["topic_id"],
        unique=False,
        schema=CORE_SCHEMA,
    )

    op.create_table(
        "projects",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("topic_id", sa.String(length=64), nullable=False),
        sa.Column("topic_version", sa.Integer(), nullable=False),
        sa.Column("params", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="scripting"),
        sa.Column(
            "current_script_version",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("1"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(["topic_id"], [f"{CORE_SCHEMA}.topics.id"]),
        sa.PrimaryKeyConstraint("id"),
        schema=CORE_SCHEMA,
    )
    op.create_index(
        "ix_core_projects_topic_id",
        "projects",
        ["topic_id"],
        unique=False,
        schema=CORE_SCHEMA,
    )

    op.create_table(
        "messages",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("project_id", sa.String(length=64), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column(
            "tool_calls",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("script_version_after", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(["project_id"], [f"{CORE_SCHEMA}.projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        schema=CORE_SCHEMA,
    )
    op.create_index(
        "ix_core_messages_project_id",
        "messages",
        ["project_id"],
        unique=False,
        schema=CORE_SCHEMA,
    )

    op.create_table(
        "script_versions",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("project_id", sa.String(length=64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="draft"),
        sa.Column("data", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_by", sa.String(length=64), nullable=False, server_default="system"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(["project_id"], [f"{CORE_SCHEMA}.projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", "version", name="uq_script_versions_project_version"),
        schema=CORE_SCHEMA,
    )
    op.create_index(
        "ix_core_script_versions_project_id",
        "script_versions",
        ["project_id"],
        unique=False,
        schema=CORE_SCHEMA,
    )

    op.create_table(
        "scene_footage",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("project_id", sa.String(length=64), nullable=False),
        sa.Column("script_version", sa.Integer(), nullable=False),
        sa.Column("scene_id", sa.String(length=64), nullable=False),
        sa.Column("selection_source", sa.String(length=32), nullable=False),
        sa.Column("footage_id", sa.String(length=64), nullable=True),
        sa.Column("asset_uri", sa.String(length=500), nullable=False),
        sa.Column("in_s", sa.Float(), nullable=False, server_default=sa.text("0.0")),
        sa.Column("out_s", sa.Float(), nullable=False),
        sa.Column(
            "edits",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(["project_id"], [f"{CORE_SCHEMA}.projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "project_id",
            "script_version",
            "scene_id",
            name="uq_scene_footage_proj_ver_scene",
        ),
        schema=CORE_SCHEMA,
    )
    op.create_index(
        "ix_core_scene_footage_project_id",
        "scene_footage",
        ["project_id"],
        unique=False,
        schema=CORE_SCHEMA,
    )

    op.create_table(
        "manifests",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("project_id", sa.String(length=64), nullable=False),
        sa.Column("script_version", sa.Integer(), nullable=False),
        sa.Column("data", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(["project_id"], [f"{CORE_SCHEMA}.projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        schema=CORE_SCHEMA,
    )
    op.create_index(
        "ix_core_manifests_project_id",
        "manifests",
        ["project_id"],
        unique=False,
        schema=CORE_SCHEMA,
    )


def downgrade() -> None:
    op.drop_index("ix_core_manifests_project_id", table_name="manifests", schema=CORE_SCHEMA)
    op.drop_table("manifests", schema=CORE_SCHEMA)
    op.drop_index(
        "ix_core_scene_footage_project_id",
        table_name="scene_footage",
        schema=CORE_SCHEMA,
    )
    op.drop_table("scene_footage", schema=CORE_SCHEMA)
    op.drop_index(
        "ix_core_script_versions_project_id",
        table_name="script_versions",
        schema=CORE_SCHEMA,
    )
    op.drop_table("script_versions", schema=CORE_SCHEMA)
    op.drop_index("ix_core_messages_project_id", table_name="messages", schema=CORE_SCHEMA)
    op.drop_table("messages", schema=CORE_SCHEMA)
    op.drop_index("ix_core_projects_topic_id", table_name="projects", schema=CORE_SCHEMA)
    op.drop_table("projects", schema=CORE_SCHEMA)
    op.drop_index(
        "ix_core_topic_versions_topic_id",
        table_name="topic_versions",
        schema=CORE_SCHEMA,
    )
    op.drop_table("topic_versions", schema=CORE_SCHEMA)
    op.drop_table("topics", schema=CORE_SCHEMA)
