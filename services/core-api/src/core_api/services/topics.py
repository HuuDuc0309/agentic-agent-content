from contracts.api import TopicCreateRequest, TopicDTO, TopicUpdateRequest
from contracts.enums import ErrorCode
from contracts.models import TopicConfig
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core_api.errors import AppError
from core_api.models import TopicModel, TopicVersionModel, new_id, utcnow


def _to_topic_dto(topic: TopicModel, version_row: TopicVersionModel) -> TopicDTO:
    return TopicDTO(
        id=topic.id,
        name=topic.name,
        is_active=topic.is_active,
        current_version=topic.current_version,
        config=TopicConfig.model_validate(version_row.config),
        created_at=topic.created_at,
    )


async def list_topics(session: AsyncSession) -> list[TopicDTO]:
    stmt = (
        select(TopicModel, TopicVersionModel)
        .join(
            TopicVersionModel,
            (TopicVersionModel.topic_id == TopicModel.id)
            & (TopicVersionModel.version == TopicModel.current_version),
        )
        .order_by(TopicModel.created_at.desc(), TopicModel.id.desc())
    )
    rows = (await session.execute(stmt)).all()
    return [_to_topic_dto(topic, version_row) for topic, version_row in rows]


async def create_topic(session: AsyncSession, req: TopicCreateRequest) -> TopicDTO:
    now = utcnow()
    topic = TopicModel(
        id=new_id("top"),
        name=req.name,
        is_active=True,
        current_version=1,
        created_at=now,
    )
    version_row = TopicVersionModel(
        id=new_id("tv"),
        topic_id=topic.id,
        version=1,
        config=req.config.model_dump(mode="json"),
        created_at=now,
    )
    session.add(topic)
    session.add(version_row)
    await session.commit()
    await session.refresh(topic)
    await session.refresh(version_row)
    return _to_topic_dto(topic, version_row)


async def get_topic(session: AsyncSession, topic_id: str) -> TopicDTO:
    stmt = (
        select(TopicModel, TopicVersionModel)
        .join(
            TopicVersionModel,
            (TopicVersionModel.topic_id == TopicModel.id)
            & (TopicVersionModel.version == TopicModel.current_version),
        )
        .where(TopicModel.id == topic_id)
    )
    row = (await session.execute(stmt)).first()
    if row is None:
        raise AppError(
            code=ErrorCode.NOT_FOUND,
            status_code=404,
            message=f"Topic '{topic_id}' not found.",
        )
    topic, version_row = row
    return _to_topic_dto(topic, version_row)


async def get_topic_at_version(
    session: AsyncSession, topic_id: str, version: int
) -> TopicDTO:
    stmt = (
        select(TopicModel, TopicVersionModel)
        .join(
            TopicVersionModel,
            (TopicVersionModel.topic_id == TopicModel.id)
            & (TopicVersionModel.version == version),
        )
        .where(TopicModel.id == topic_id)
    )
    row = (await session.execute(stmt)).first()
    if row is None:
        raise AppError(
            code=ErrorCode.NOT_FOUND,
            status_code=404,
            message=f"Topic '{topic_id}' version {version} not found.",
        )
    topic, version_row = row
    return _to_topic_dto(topic, version_row)


async def update_topic(
    session: AsyncSession, topic_id: str, req: TopicUpdateRequest
) -> TopicDTO:
    topic = await session.get(TopicModel, topic_id)
    if topic is None:
        raise AppError(
            code=ErrorCode.NOT_FOUND,
            status_code=404,
            message=f"Topic '{topic_id}' not found.",
        )

    if req.name is not None:
        topic.name = req.name
    if req.is_active is not None:
        topic.is_active = req.is_active
    topic.current_version += 1

    version_row = TopicVersionModel(
        id=new_id("tv"),
        topic_id=topic.id,
        version=topic.current_version,
        config=req.config.model_dump(mode="json"),
        created_at=utcnow(),
    )
    session.add(version_row)
    await session.commit()
    await session.refresh(topic)
    await session.refresh(version_row)
    return _to_topic_dto(topic, version_row)
