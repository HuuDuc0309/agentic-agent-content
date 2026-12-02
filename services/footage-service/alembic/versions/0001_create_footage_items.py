"""Create footage.items table

Revision ID: 0001_create_footage_items
Revises:
Create Date: 2026-12-01 00:00:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0001_create_footage_items"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE SCHEMA IF NOT EXISTS footage")
    op.create_table(
        "items",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("raw_key", sa.String(length=512), nullable=False),
        sa.Column("proxy_key", sa.String(length=512), nullable=True),
        sa.Column("thumbnail_key", sa.String(length=512), nullable=True),
        sa.Column("duration_s", sa.Float(), nullable=True),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column("orientation", sa.String(length=16), nullable=True),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("search_tsv", postgresql.TSVECTOR(), nullable=True),
        sa.Column(
            "is_active",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        schema="footage",
    )
    op.create_index(
        "ix_footage_items_search_tsv",
        "items",
        ["search_tsv"],
        unique=False,
        schema="footage",
        postgresql_using="gin",
    )
    op.create_index(
        "ix_footage_items_status_active",
        "items",
        ["status", "is_active"],
        unique=False,
        schema="footage",
    )
    op.create_index(
        "ix_footage_items_created_at",
        "items",
        ["created_at"],
        unique=False,
        schema="footage",
    )


def downgrade() -> None:
    op.drop_index("ix_footage_items_created_at", table_name="items", schema="footage")
    op.drop_index("ix_footage_items_status_active", table_name="items", schema="footage")
    op.drop_index("ix_footage_items_search_tsv", table_name="items", schema="footage")
    op.drop_table("items", schema="footage")
