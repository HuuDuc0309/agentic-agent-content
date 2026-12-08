import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    MetaData,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import JSON

CORE_SCHEMA = "core"
core_metadata = MetaData(schema=CORE_SCHEMA)
JsonVariant = JSON().with_variant(JSONB(), "postgresql")


def utcnow() -> datetime:
    return datetime.now(UTC)


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


class Base(DeclarativeBase):
    metadata = core_metadata


class TopicModel(Base):
    __tablename__ = "topics"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    current_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class TopicVersionModel(Base):
    __tablename__ = "topic_versions"
    __table_args__ = (
        UniqueConstraint("topic_id", "version", name="uq_topic_versions_topic_version"),
        {"schema": CORE_SCHEMA},
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    topic_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey(f"{CORE_SCHEMA}.topics.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    config: Mapped[dict[str, Any]] = mapped_column(JsonVariant, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class ProjectModel(Base):
    __tablename__ = "projects"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    topic_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey(f"{CORE_SCHEMA}.topics.id"),
        nullable=False,
        index=True,
    )
    topic_version: Mapped[int] = mapped_column(Integer, nullable=False)
    params: Mapped[dict[str, Any]] = mapped_column(JsonVariant, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="scripting")
    current_script_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class MessageModel(Base):
    __tablename__ = "messages"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    project_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey(f"{CORE_SCHEMA}.projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    tool_calls: Mapped[list[dict[str, Any]]] = mapped_column(
        JsonVariant, nullable=False, default=list
    )
    script_version_after: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class ScriptVersionModel(Base):
    __tablename__ = "script_versions"
    __table_args__ = (
        UniqueConstraint("project_id", "version", name="uq_script_versions_project_version"),
        {"schema": CORE_SCHEMA},
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    project_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey(f"{CORE_SCHEMA}.projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="draft")
    data: Mapped[dict[str, Any]] = mapped_column(JsonVariant, nullable=False)
    created_by: Mapped[str] = mapped_column(String(64), nullable=False, default="system")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class SceneFootageModel(Base):
    __tablename__ = "scene_footage"
    __table_args__ = (
        UniqueConstraint(
            "project_id",
            "script_version",
            "scene_id",
            name="uq_scene_footage_proj_ver_scene",
        ),
        {"schema": CORE_SCHEMA},
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    project_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey(f"{CORE_SCHEMA}.projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    script_version: Mapped[int] = mapped_column(Integer, nullable=False)
    scene_id: Mapped[str] = mapped_column(String(64), nullable=False)
    selection_source: Mapped[str] = mapped_column(String(32), nullable=False)
    footage_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    asset_uri: Mapped[str] = mapped_column(String(500), nullable=False)
    in_s: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    out_s: Mapped[float] = mapped_column(Float, nullable=False)
    edits: Mapped[list[dict[str, Any]]] = mapped_column(
        JsonVariant, nullable=False, default=list
    )
    selected_rank: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    selection_via: Mapped[str | None] = mapped_column(String(32), nullable=True, default=None)
    search_request_id: Mapped[str | None] = mapped_column(String(64), nullable=True, default=None)
    search_snapshot: Mapped[dict[str, Any] | None] = mapped_column(
        JsonVariant, nullable=True, default=None
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class ManifestModel(Base):
    __tablename__ = "manifests"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    project_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey(f"{CORE_SCHEMA}.projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    script_version: Mapped[int] = mapped_column(Integer, nullable=False)
    data: Mapped[dict[str, Any]] = mapped_column(JsonVariant, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
