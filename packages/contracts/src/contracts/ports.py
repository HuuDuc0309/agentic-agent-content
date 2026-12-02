from collections.abc import AsyncIterator
from typing import Any, Protocol

from contracts.api import (
    AgentChatRequest,
    FootageBatchSearchRequest,
    FootageBatchSearchResponse,
)
from contracts.events import SSEEvent
from contracts.models import ProductionManifest


class ContentAgentPort(Protocol):
    async def stream_chat(self, request: AgentChatRequest) -> AsyncIterator[SSEEvent]: ...


class FootageEnginePort(Protocol):
    async def search_batch(
        self, request: FootageBatchSearchRequest
    ) -> FootageBatchSearchResponse: ...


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
