"""Search feedback and usage increment (T2-FT-03, TDD §9.3).

* ``POST /internal/footage/feedback`` validates that ``request_id`` exists in
  ``footage.search_events`` (unknown -> ``404``) and writes one
  ``footage.search_feedback`` row.
* ``POST /internal/footage/usage-increment`` bumps ``footage.items.usage_count``
  for the clips of an approved project (best effort; unknown ids are ignored).

Feedback is evaluation data only: it never changes ranking (TDD §9.3).
"""

from __future__ import annotations

import logging
from uuid import uuid4

from contracts.api import SearchFeedback, UsageIncrementRequest
from contracts.enums import ErrorCode
from contracts.errors import ErrorDetail
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from footage_service.errors import AppError
from footage_service.models import FootageItem, SearchEvent
from footage_service.models import SearchFeedback as SearchFeedbackRow

logger = logging.getLogger(__name__)


async def record_feedback(session: AsyncSession, feedback: SearchFeedback) -> str:
    """Persist one feedback row after checking the referenced search event."""

    exists = await session.get(SearchEvent, feedback.request_id)
    if exists is None:
        raise AppError(
            code=ErrorCode.NOT_FOUND,
            status_code=404,
            message=f"Search request {feedback.request_id} not found",
            details=[
                ErrorDetail(field="request_id", reason="SEARCH_REQUEST_NOT_FOUND")
            ],
        )

    feedback_id = f"fb_{uuid4().hex[:16]}"
    mode = feedback.mode or exists.mode
    row = SearchFeedbackRow(
        id=feedback_id,
        request_id=feedback.request_id,
        project_id=feedback.project_id or exists.project_id,
        scene_id=feedback.scene_id or exists.scene_id,
        feedback_type=feedback.feedback_type,
        mode=mode,
        chosen_footage_id=feedback.chosen_footage_id,
        rank_of_chosen=feedback.rank_of_chosen,
        rejected_footage_ids=list(feedback.rejected_footage_ids),
        raw_text=feedback.raw_text,
    )
    session.add(row)
    await session.flush()
    await session.commit()
    logger.info(
        "footage.feedback request_id=%s type=%s mode=%s rejected=%d",
        feedback.request_id,
        feedback.feedback_type,
        mode,
        len(feedback.rejected_footage_ids),
    )
    return feedback_id


async def increment_usage(
    session: AsyncSession, payload: UsageIncrementRequest
) -> int:
    """Increment ``usage_count`` for every existing clip id; return the count."""

    footage_ids = [footage_id for footage_id in payload.footage_ids if footage_id]
    if not footage_ids:
        return 0

    found = (
        await session.execute(
            select(FootageItem.id).where(FootageItem.id.in_(footage_ids))
        )
    ).scalars().all()
    if found:
        await session.execute(
            update(FootageItem)
            .where(FootageItem.id.in_(list(found)))
            .values(usage_count=FootageItem.usage_count + 1)
        )
    await session.commit()
    logger.info("footage.usage_increment requested=%d updated=%d", len(footage_ids), len(found))
    return len(found)


__all__ = ["increment_usage", "record_feedback"]