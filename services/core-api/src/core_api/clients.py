import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
from contracts.api import (
    AgentChatRequest,
    CanonicalizeRequest,
    CanonicalizeResponse,
    FootageBatchSearchRequest,
    FootageBatchSearchResponse,
    FootageItemDTO,
    FootageListResponse,
    FootageMetadataPatchRequest,
    FootagePresignRequest,
    FootagePresignResponse,
    FootageVocabulary,
    PrefetchStatusResponse,
    ReindexRunDTO,
    ReindexScope,
    SearchBatchV2Request,
    SearchBatchV2Response,
    SearchFeedback,
    SearchRequest,
    SearchResult,
    UsageIncrementRequest,
)
from contracts.enums import (
    ErrorCode,
    FootageStatus,
    IndexStatus,
    MoodType,
    Orientation,
    ShotType,
)
from contracts.errors import ErrorDetail, ErrorResponse
from contracts.models import FootageDescriptorV2

from core_api.config import Settings, get_settings
from core_api.errors import AppError, get_request_id


def _map_upstream_http_error(service_label: str, response: httpx.Response) -> AppError:
    status = response.status_code
    message = f"{service_label} returned HTTP {status}."
    code = ErrorCode.UPSTREAM_UNAVAILABLE
    details: list[ErrorDetail] = []

    try:
        err_resp = ErrorResponse.model_validate(response.json())
        code = err_resp.error.code
        message = err_resp.error.message
        details = err_resp.error.details
    except Exception:
        if status == 404:
            code = ErrorCode.NOT_FOUND
        elif status == 409:
            code = ErrorCode.CONFLICT_STATE_TRANSITION
        elif status == 422:
            code = ErrorCode.VALIDATION_ERROR
        elif status == 504:
            code = ErrorCode.DEPENDENCY_TIMEOUT

    mapped_status = status if status in (400, 404, 409, 422, 502, 503, 504) else 502
    return AppError(code=code, status_code=mapped_status, message=message, details=details)


class AgentServiceClient:
    def __init__(self, settings: Settings) -> None:
        self.base_url = settings.agent_service_url.rstrip("/")
        self.token = settings.internal_service_token
        self.timeout = httpx.Timeout(
            connect=settings.agent_sse_connect_timeout_s,
            read=settings.agent_sse_read_timeout_s,
            write=settings.internal_http_timeout_s,
            pool=settings.internal_http_timeout_s,
        )

    async def stream_chat(
        self,
        project_id: str,
        payload: AgentChatRequest,
        request_id: str,
    ) -> AsyncIterator[tuple[str, dict[str, Any]]]:
        url = f"{self.base_url}/internal/agent/projects/{project_id}/chat"
        headers = {
            "X-Internal-Service-Token": self.token,
            "X-Request-Id": request_id,
            "Accept": "text/event-stream",
        }
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                async with client.stream(
                    "POST",
                    url,
                    json=payload.model_dump(mode="json"),
                    headers=headers,
                ) as response:
                    if response.status_code >= 400:
                        await response.aread()
                        raise _map_upstream_http_error("agent-service", response)

                    event_name: str | None = None
                    data_lines: list[str] = []

                    async for line in response.aiter_lines():
                        if line == "":
                            if event_name is not None or data_lines:
                                raw_data = "\n".join(data_lines)
                                parsed: dict[str, Any] = {}
                                if raw_data:
                                    try:
                                        parsed = json.loads(raw_data)
                                    except json.JSONDecodeError:
                                        parsed = {"raw": raw_data}
                                yield (event_name or "message", parsed)
                                event_name = None
                                data_lines = []
                            continue

                        if line.startswith(":"):
                            continue
                        if line.startswith("event:"):
                            event_name = line[len("event:") :].strip()
                        elif line.startswith("data:"):
                            data_lines.append(line[len("data:") :].strip())

                    if event_name is not None or data_lines:
                        raw_data = "\n".join(data_lines)
                        parsed = json.loads(raw_data) if raw_data else {}
                        yield (event_name or "message", parsed)
        except AppError:
            raise
        except httpx.TimeoutException as exc:
            raise AppError(
                code=ErrorCode.DEPENDENCY_TIMEOUT,
                status_code=504,
                message="Timed out waiting for agent-service SSE stream.",
            ) from exc
        except httpx.RequestError as exc:
            raise AppError(
                code=ErrorCode.UPSTREAM_UNAVAILABLE,
                status_code=503,
                message=f"agent-service is unavailable: {exc}",
            ) from exc


# The agent proxy paths sit directly on the chat critical path, so they default to
# a tighter timeout than regular footage-library calls (TDD §8.12 / §10.1).
FOOTAGE_PROXY_TIMEOUT_S = 5.0


class FootageServiceClient:
    def __init__(
        self,
        settings: Settings,
        *,
        proxy_timeout_s: float | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = settings.footage_service_url.rstrip("/")
        self.token = settings.internal_service_token
        self.timeout = httpx.Timeout(settings.internal_http_timeout_s)
        self.proxy_timeout_s = (
            proxy_timeout_s if proxy_timeout_s is not None else FOOTAGE_PROXY_TIMEOUT_S
        )
        self._transport = transport

    def _headers(self) -> dict[str, str]:
        return {
            "X-Internal-Service-Token": self.token,
            "X-Request-Id": get_request_id(),
        }

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        files: Any = None,
        data: dict[str, Any] | None = None,
        timeout: httpx.Timeout | None = None,
    ) -> httpx.Response:
        url = f"{self.base_url}{path}"
        try:
            async with httpx.AsyncClient(
                timeout=timeout or self.timeout, transport=self._transport
            ) as client:
                response = await client.request(
                    method,
                    url,
                    headers=self._headers(),
                    params=params,
                    json=json_body,
                    files=files,
                    data=data,
                )
        except httpx.TimeoutException as exc:
            raise AppError(
                code=ErrorCode.DEPENDENCY_TIMEOUT,
                status_code=504,
                message=f"Timed out calling footage-service {method} {path}.",
            ) from exc
        except httpx.RequestError as exc:
            raise AppError(
                code=ErrorCode.UPSTREAM_UNAVAILABLE,
                status_code=503,
                message=f"footage-service is unavailable: {exc}",
            ) from exc

        if response.status_code >= 400:
            raise _map_upstream_http_error("footage-service", response)
        return response

    async def list_footage(
        self,
        *,
        status: FootageStatus | None = None,
        orientation: Orientation | None = None,
        index_status: IndexStatus | None = None,
        needs_review: bool | None = None,
        metadata_suspect: bool | None = None,
        completeness_lt: int | None = None,
        shot_type: ShotType | None = None,
        mood: MoodType | None = None,
        topic_tag: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> FootageListResponse:
        params: dict[str, Any] = {"limit": limit, "offset": offset}
        if status is not None:
            params["status"] = status.value
        if orientation is not None:
            params["orientation"] = orientation.value
        if index_status is not None:
            params["index_status"] = index_status.value
        if needs_review is not None:
            params["needs_review"] = str(needs_review).lower()
        if metadata_suspect is not None:
            params["metadata_suspect"] = str(metadata_suspect).lower()
        if completeness_lt is not None:
            params["completeness_lt"] = completeness_lt
        if shot_type is not None:
            params["shot_type"] = shot_type.value
        if mood is not None:
            params["mood"] = mood.value
        if topic_tag is not None:
            params["topic_tag"] = topic_tag
        resp = await self._request("GET", "/internal/footage", params=params)
        return FootageListResponse.model_validate(resp.json())

    async def upload_footage(
        self,
        *,
        filename: str,
        content: bytes,
        content_type: str | None,
        metadata_json: str,
    ) -> FootageItemDTO:
        files = {
            "file": (
                filename or "upload.mp4",
                content,
                content_type or "application/octet-stream",
            )
        }
        resp = await self._request(
            "POST",
            "/internal/footage",
            files=files,
            data={"metadata": metadata_json},
        )
        return FootageItemDTO.model_validate(resp.json())

    async def get_footage(self, footage_id: str) -> FootageItemDTO:
        resp = await self._request("GET", f"/internal/footage/{footage_id}")
        return FootageItemDTO.model_validate(resp.json())

    async def patch_footage(
        self, footage_id: str, patch: FootageMetadataPatchRequest
    ) -> FootageItemDTO:
        resp = await self._request(
            "PATCH",
            f"/internal/footage/{footage_id}",
            json_body=patch.model_dump(mode="json", exclude_unset=True),
        )
        return FootageItemDTO.model_validate(resp.json())

    async def search_batch(
        self, request: FootageBatchSearchRequest
    ) -> FootageBatchSearchResponse:
        resp = await self._request(
            "POST",
            "/internal/footage/search",
            json_body=request.model_dump(mode="json"),
        )
        return FootageBatchSearchResponse.model_validate(resp.json())

    async def search_batch_v2(
        self,
        request: SearchBatchV2Request,
        *,
        timeout_s: float | None = None,
    ) -> SearchBatchV2Response:
        resp = await self._request(
            "POST",
            "/internal/footage/search_batch",
            json_body=request.model_dump(mode="json"),
            timeout=httpx.Timeout(timeout_s) if timeout_s is not None else None,
        )
        return SearchBatchV2Response.model_validate(resp.json())

    async def get_vocabulary(
        self, limit_per_group: int = 30, *, timeout_s: float | None = None
    ) -> FootageVocabulary:
        resp = await self._request(
            "GET",
            "/internal/footage/vocabulary",
            params={"limit_per_group": limit_per_group},
            timeout=httpx.Timeout(timeout_s) if timeout_s is not None else None,
        )
        return FootageVocabulary.model_validate(resp.json())

    async def search_v2(
        self, request: SearchRequest, *, timeout_s: float | None = None
    ) -> SearchResult:
        """Single v0.2 ``SearchRequest`` (manual/verify) proxy."""
        resp = await self._request(
            "POST",
            "/internal/footage/search",
            json_body=request.model_dump(mode="json"),
            timeout=httpx.Timeout(timeout_s) if timeout_s is not None else None,
        )
        return SearchResult.model_validate(resp.json())

    async def submit_feedback(self, feedback: SearchFeedback) -> dict[str, Any]:
        resp = await self._request(
            "POST",
            "/internal/footage/feedback",
            json_body=feedback.model_dump(mode="json"),
        )
        return resp.json()

    async def usage_increment(self, request: UsageIncrementRequest) -> dict[str, Any]:
        resp = await self._request(
            "POST",
            "/internal/footage/usage-increment",
            json_body=request.model_dump(mode="json"),
        )
        return resp.json()

    async def get_prefetch_status(
        self, project_id: str, script_version: int
    ) -> PrefetchStatusResponse:
        resp = await self._request(
            "GET",
            f"/internal/footage/prefetch/{project_id}",
            params={"script_version": script_version},
        )
        return PrefetchStatusResponse.model_validate(resp.json())

    async def presign(self, request: FootagePresignRequest) -> FootagePresignResponse:
        resp = await self._request(
            "POST",
            "/internal/footage/presign",
            json_body=request.model_dump(mode="json"),
        )
        return FootagePresignResponse.model_validate(resp.json())

    async def get_descriptor(self, footage_id: str) -> FootageDescriptorV2:
        resp = await self._request("GET", f"/internal/footage/{footage_id}/descriptor")
        return FootageDescriptorV2.model_validate(resp.json())

    async def put_descriptor(
        self, footage_id: str, descriptor: FootageDescriptorV2
    ) -> FootageItemDTO:
        resp = await self._request(
            "PUT",
            f"/internal/footage/{footage_id}/descriptor",
            json_body=descriptor.model_dump(mode="json"),
        )
        return FootageItemDTO.model_validate(resp.json())

    async def canonicalize(
        self, footage_id: str, request: CanonicalizeRequest
    ) -> CanonicalizeResponse:
        resp = await self._request(
            "POST",
            f"/internal/footage/{footage_id}/canonicalize",
            json_body=request.model_dump(mode="json"),
        )
        return CanonicalizeResponse.model_validate(resp.json())

    async def trigger_reindex(self, scope: ReindexScope) -> ReindexRunDTO:
        resp = await self._request(
            "POST",
            "/internal/footage/reindex",
            json_body=scope.model_dump(mode="json"),
        )
        return ReindexRunDTO.model_validate(resp.json())

    async def get_reindex_run(self, run_id: str) -> ReindexRunDTO:
        resp = await self._request("GET", f"/internal/footage/reindex/{run_id}")
        return ReindexRunDTO.model_validate(resp.json())


def get_agent_client() -> AgentServiceClient:
    return AgentServiceClient(get_settings())


def get_footage_client() -> FootageServiceClient:
    return FootageServiceClient(get_settings())
