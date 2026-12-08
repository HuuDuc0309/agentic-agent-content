from collections.abc import AsyncIterator
from typing import Any, Protocol

from contracts.api import (
    AgentChatRequest,
    FootageVocabulary,
    ReindexRunDTO,
    ReindexScope,
    SearchFeedback,
    SearchFilters,
    SearchRequest,
    SearchResult,
)
from contracts.enums import IndexStatus
from contracts.events import SSEEvent
from contracts.models import FootageDescriptorV2, ProductionManifest


class ContentAgentPort(Protocol):
    async def stream_chat(self, request: AgentChatRequest) -> AsyncIterator[SSEEvent]: ...


class FootageEnginePort(Protocol):
    async def upsert_descriptor(self, footage_id: str, d: FootageDescriptorV2) -> IndexStatus: ...

    async def search(self, req: SearchRequest) -> SearchResult: ...

    async def search_batch(
        self, reqs: list[SearchRequest], *, assign: bool = True
    ) -> list[SearchResult]: ...

    async def similar(
        self, footage_id: str, filters: SearchFilters, top_k: int = 8
    ) -> SearchResult: ...

    async def vocabulary(self, limit_per_group: int = 30) -> FootageVocabulary: ...

    async def record_feedback(self, fb: SearchFeedback) -> None: ...

    async def reindex(self, scope: ReindexScope) -> ReindexRunDTO: ...


class KBPort(Protocol):
    async def search(
        self, query: str, scope: dict[str, Any], top_k: int = 5
    ) -> list[dict[str, Any]]: ...


class MemoryPort(Protocol):
    async def get_active_rules(self, topic_id: str, limit: int = 20) -> list[str]: ...


class AIGenPort(Protocol):
    async def submit_mock(
        self, project_id: str, scene_id: str, duration_s: float
    ) -> dict[str, Any]: ...


class EditPort(Protocol):
    async def build_manifest(self, project_id: str) -> ProductionManifest: ...
