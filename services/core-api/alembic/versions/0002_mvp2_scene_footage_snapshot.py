"""MVP 2 scene footage selection snapshot columns.

Revision ID: 0002_mvp2_scene_footage_snapshot
Revises: 0001_initial_core
Create Date: 2026-12-08 00:00:00.000000

Notes:
- Adds selection provenance columns to core.scene_footage so the Verify screen can
  persist the chosen rank, search channel, search request id and an immutable
  search snapshot for traceability / eval data (TDD §6.4, §10.6).
- Deliberately no FK or JOIN into the `footage` schema (cross-schema boundaries banned).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0002_mvp2_scene_footage_snapshot"
down_revision: str | None = "0001_initial_core"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CORE_SCHEMA = "core"

# Ordered so upgrade/downgrade stay symmetric; every column is nullable.
_SNAPSHOT_COLUMNS: tuple[tuple[str, sa.types.TypeEngine], ...] = (
    ("selected_rank", sa.Integer()),
    ("selection_via", sa.String(length=32)),
    ("search_request_id", sa.String(length=64)),
    ("search_snapshot", postgresql.JSONB(astext_type=sa.Text())),
)


def upgrade() -> None:
    for name, column_type in _SNAPSHOT_COLUMNS:
        op.add_column(
            "scene_footage",
            sa.Column(name, column_type, nullable=True),
            schema=CORE_SCHEMA,
        )


def downgrade() -> None:
    for name, _column_type in reversed(_SNAPSHOT_COLUMNS):
        op.drop_column("scene_footage", name, schema=CORE_SCHEMA)