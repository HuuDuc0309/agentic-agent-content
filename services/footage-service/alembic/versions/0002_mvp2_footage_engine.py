"""MVP 2 footage engine schema: descriptor columns, index_rows and support tables

Revision ID: 0002_mvp2_footage_engine
Revises: 0001_create_footage_items
Create Date: 2026-12-08 00:00:00.000000

Notes:
- Adds pgvector/unaccent extensions (also created by infra/postgres/init.sql).
- Extends footage.items with descriptor/index/review columns.
- Deliberately does NOT add `keyframe_count` or a `footage.keyframes` table
  (keyframes and VLM are out of scope for MVP 2).
- Keeps `metadata` and `search_tsv` on footage.items for SearchV0Adapter.
"""
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from sqlalchemy.types import UserDefinedType

from alembic import op

revision: str = "0002_mvp2_footage_engine"
down_revision: str | Sequence[str] | None = "0001_create_footage_items"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


class Vector(UserDefinedType):
    """Minimal pgvector column type for DDL rendering (no pgvector package needed)."""

    cache_ok = True

    def __init__(self, dim: int) -> None:
        self.dim = dim

    def get_col_spec(self, **kw: Any) -> str:
        return f"vector({self.dim})"


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute("CREATE EXTENSION IF NOT EXISTS unaccent")

    # --- footage.items: descriptor & index state columns ---
    op.add_column(
        "items", sa.Column("descriptor", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        schema="footage",
    )
    op.add_column("items", sa.Column("descriptor_hash", sa.Text(), nullable=True), schema="footage")
    op.add_column(
        "items",
        sa.Column(
            "index_status", sa.Text(), nullable=False, server_default=sa.text("'none'")
        ),
        schema="footage",
    )
    op.add_column(
        "items",
        sa.Column(
            "needs_review", sa.Boolean(), nullable=False, server_default=sa.text("false")
        ),
        schema="footage",
    )
    op.add_column(
        "items",
        sa.Column(
            "metadata_suspect", sa.Boolean(), nullable=False, server_default=sa.text("false")
        ),
        schema="footage",
    )
    op.add_column(
        "items",
        sa.Column("completeness", sa.SmallInteger(), nullable=True),
        schema="footage",
    )
    op.add_column(
        "items",
        sa.Column("usage_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        schema="footage",
    )

    # --- footage.index_rows: derived search data ---
    op.create_table(
        "index_rows",
        sa.Column("row_id", sa.Text(), nullable=False),
        sa.Column("footage_id", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False, server_default=sa.text("'primary'")),
        sa.Column("segment_start_s", sa.Double(), nullable=True),
        sa.Column("segment_end_s", sa.Double(), nullable=True),
        sa.Column("contract_version", sa.Text(), nullable=False),
        sa.Column("embedding_model", sa.Text(), nullable=False),
        sa.Column("template_variant", sa.Text(), nullable=False),
        sa.Column("embedding_text", sa.Text(), nullable=False),
        sa.Column("embedding", Vector(1024), nullable=False),
        sa.Column("tsv_en", postgresql.TSVECTOR(), nullable=False),
        sa.Column("tsv_orig", postgresql.TSVECTOR(), nullable=False),
        sa.Column("shot_type", sa.Text(), nullable=False),
        sa.Column("mood", sa.Text(), nullable=False),
        sa.Column("orientation", sa.Text(), nullable=False),
        sa.Column("duration_s", sa.Double(), nullable=False),
        sa.Column(
            "topic_tags",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::text[]"),
        ),
        sa.Column(
            "facets",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column(
            "needs_review", sa.Boolean(), nullable=False, server_default=sa.text("false")
        ),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column(
            "indexed_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(
            ["footage_id"],
            ["footage.items.id"],
            name="fk_index_rows_footage_id",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("row_id"),
        schema="footage",
    )
    op.execute(
        "CREATE INDEX idx_ir_vec ON footage.index_rows "
        "USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64)"
    )
    op.create_index(
        "idx_ir_tsv_en", "index_rows", ["tsv_en"], schema="footage", postgresql_using="gin"
    )
    op.create_index(
        "idx_ir_tsv_orig", "index_rows", ["tsv_orig"], schema="footage", postgresql_using="gin"
    )
    op.create_index(
        "idx_ir_tags", "index_rows", ["topic_tags"], schema="footage", postgresql_using="gin"
    )
    op.create_index(
        "idx_ir_filter",
        "index_rows",
        ["is_active", "orientation", "duration_s"],
        schema="footage",
    )
    op.create_index("idx_ir_footage", "index_rows", ["footage_id"], schema="footage")

    # --- footage.search_events ---
    op.create_table(
        "search_events",
        sa.Column("request_id", sa.Text(), nullable=False),
        sa.Column("mode", sa.Text(), nullable=False),
        sa.Column("profile", sa.Text(), nullable=False),
        sa.Column("project_id", sa.Text(), nullable=True),
        sa.Column("scene_id", sa.Text(), nullable=True),
        sa.Column("topic_id", sa.Text(), nullable=True),
        sa.Column("request", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("parsed_query", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("candidates", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("coverage", sa.Text(), nullable=False),
        sa.Column("stages_run", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column(
            "stages_skipped",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("latency_ms", sa.Integer(), nullable=False),
        sa.Column(
            "llm_calls",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "llm_cost_usd",
            sa.Numeric(10, 5),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column("index_epoch", sa.BigInteger(), nullable=False),
        sa.Column("calibration_id", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("request_id"),
        schema="footage",
    )
    op.execute(
        "CREATE INDEX idx_se_scene ON footage.search_events "
        "(project_id, scene_id, created_at DESC)"
    )

    # --- footage.search_feedback ---
    op.create_table(
        "search_feedback",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("request_id", sa.Text(), nullable=False),
        sa.Column("project_id", sa.Text(), nullable=True),
        sa.Column("scene_id", sa.Text(), nullable=True),
        sa.Column("feedback_type", sa.Text(), nullable=False),
        sa.Column("mode", sa.Text(), nullable=False),
        sa.Column("chosen_footage_id", sa.Text(), nullable=True),
        sa.Column("rank_of_chosen", sa.Integer(), nullable=True),
        sa.Column(
            "rejected_footage_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("raw_text", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(
            ["request_id"],
            ["footage.search_events.request_id"],
            name="fk_search_feedback_request_id",
        ),
        sa.PrimaryKeyConstraint("id"),
        schema="footage",
    )

    # --- footage.prefetch_results ---
    op.create_table(
        "prefetch_results",
        sa.Column("project_id", sa.Text(), nullable=False),
        sa.Column("script_version", sa.Integer(), nullable=False),
        sa.Column("scene_id", sa.Text(), nullable=False),
        sa.Column("request_id", sa.Text(), nullable=False),
        sa.Column("result", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("index_epoch", sa.BigInteger(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("project_id", "script_version", "scene_id"),
        schema="footage",
    )

    # --- footage.llm_cache ---
    op.create_table(
        "llm_cache",
        sa.Column("cache_key", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("value", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("cache_key"),
        schema="footage",
    )

    # --- footage.calibration ---
    op.create_table(
        "calibration",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("embedding_model", sa.Text(), nullable=False),
        sa.Column("template_variant", sa.Text(), nullable=False),
        sa.Column("pipeline_config", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("t_low", sa.Double(), nullable=False),
        sa.Column("t_high", sa.Double(), nullable=False),
        sa.Column("dev_report", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("id"),
        schema="footage",
    )

    # --- footage.reindex_runs ---
    op.create_table(
        "reindex_runs",
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("scope", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("total", sa.Integer(), nullable=False),
        sa.Column("done", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("failed", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("run_id"),
        schema="footage",
    )

    # --- footage.settings ---
    op.create_table(
        "settings",
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("value", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.PrimaryKeyConstraint("key"),
        schema="footage",
    )
    op.execute(
        "INSERT INTO footage.settings (key, value) VALUES "
        "('index_epoch', '0'::jsonb), ('vocab_version', '0'::jsonb) "
        "ON CONFLICT (key) DO NOTHING"
    )


def downgrade() -> None:
    op.drop_table("settings", schema="footage")
    op.drop_table("reindex_runs", schema="footage")
    op.drop_table("calibration", schema="footage")
    op.drop_table("llm_cache", schema="footage")
    op.drop_table("prefetch_results", schema="footage")
    op.drop_table("search_feedback", schema="footage")
    op.drop_table("search_events", schema="footage")
    op.drop_table("index_rows", schema="footage")

    op.drop_column("items", "usage_count", schema="footage")
    op.drop_column("items", "completeness", schema="footage")
    op.drop_column("items", "metadata_suspect", schema="footage")
    op.drop_column("items", "needs_review", schema="footage")
    op.drop_column("items", "index_status", schema="footage")
    op.drop_column("items", "descriptor_hash", schema="footage")
    op.drop_column("items", "descriptor", schema="footage")