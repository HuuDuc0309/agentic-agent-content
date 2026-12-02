from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from contracts.api import AgentChatRequest, WorkspaceSyncRequest
from contracts.enums import Orientation
from contracts.models import (
    FootageQueryV0,
    ProjectParams,
    SceneItem,
    SceneRules,
    ScriptDocument,
    TopicConfig,
)
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from agent_service.config import Settings
from agent_service.db import Base


@pytest.fixture
async def db_session() -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        execution_options={"schema_translate_map": {"agent": None}},
    )

    @event.listens_for(engine.sync_engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as session:
        yield session

    await engine.dispose()


@pytest.fixture
def test_settings(tmp_path: Path) -> Settings:
    return Settings(
        internal_service_token="test-secret-token",
        database_url="sqlite+aiosqlite:///:memory:",
        core_api_url="http://core-api.test",
        anthropic_api_key="sk-ant-test",
        claude_model="claude-opus-5-5",
        agent_workspace_dir=tmp_path / "agent_content_workspace",
        agent_max_turns=6,
    )


def make_topic_config() -> TopicConfig:
    return TopicConfig(
        writing_skill="Viết súc tích, mở đầu bằng câu hỏi gây tò mò trong 3 giây đầu.",
        structure_hint=["Hook gây chú ý", "Vấn đề thực tế", "Giải pháp & CTA"],
        scene_rules=SceneRules(min_scenes=3, max_scenes=8, scene_duration_range_s=(2.0, 12.0)),
    )


def make_project_params() -> ProjectParams:
    return ProjectParams(
        target_duration_s=45,
        output_language="vi",
        aspect_ratio="9:16",
        tone="gần gũi",
        audience="người trẻ đi làm",
    )


def make_scene(
    scene_id: str = "sc_1",
    order: int = 1,
    narration: str = "Bạn có từng mất tập trung khi làm việc ở quán cà phê?",
    est_duration_s: float = 4.0,
) -> SceneItem:
    return SceneItem(
        scene_id=scene_id,
        order=order,
        role="hook" if order == 1 else "body",
        narration=narration,
        on_screen_text="Mất tập trung?",
        est_duration_s=est_duration_s,
        footage_query=FootageQueryV0(
            visual="Người trẻ ngồi làm việc với laptop trong quán cà phê ồn ào",
            keywords=["quán cà phê", "laptop", "tập trung"],
            min_duration_s=3.0,
            orientation=Orientation.VERTICAL,
        ),
        notes="",
    )


def make_script(
    scenes: list[SceneItem] | None = None,
    hook: str = "Hook ban đầu",
) -> ScriptDocument:
    return ScriptDocument(
        hook=hook,
        caption="Caption mẫu",
        cta="Theo dõi kênh ngay!",
        scenes=scenes if scenes is not None else [make_scene()],
    )


def make_chat_request(
    project_id: str = "proj_1",
    user_message: str = "Hãy viết lại scene 1 hấp dẫn hơn.",
    current_script_version: int = 1,
    current_script: ScriptDocument | None = None,
) -> AgentChatRequest:
    return AgentChatRequest(
        project_id=project_id,
        user_message=user_message,
        topic_id="top_1",
        topic_version=2,
        topic_config=make_topic_config(),
        params=make_project_params(),
        current_script_version=current_script_version,
        current_script=current_script or make_script(),
        recent_messages=[],
    )


def make_sync_request(
    current_script_version: int = 1,
    current_script: ScriptDocument | None = None,
) -> WorkspaceSyncRequest:
    return WorkspaceSyncRequest(
        topic_id="top_1",
        topic_version=2,
        topic_config=make_topic_config(),
        params=make_project_params(),
        current_script_version=current_script_version,
        current_script=current_script or make_script(),
    )
