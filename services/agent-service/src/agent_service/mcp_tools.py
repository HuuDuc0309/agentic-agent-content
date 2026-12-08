import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from time import monotonic
from typing import Any

import httpx
from claude_agent_sdk import (
    McpSdkServerConfig,
    SdkMcpTool,
    ToolAnnotations,
    create_sdk_mcp_server,
    tool,
)
from contracts.api import (
    FootageVocabulary,
    OutlineUpdateRequest,
    ProbeSceneResult,
    ReorderScenesRequest,
    SceneUpsertResponse,
    ScriptValidateRequest,
    ScriptValidationResult,
    ScriptVersionDTO,
    SearchBatchV2Request,
    SearchBatchV2Response,
    SearchContext,
    SearchRequest,
    SearchResult,
)
from contracts.enums import CoverageLevel
from contracts.footage_utils import upgrade_query_v0_to_v2, validate_footage_query
from contracts.models import (
    FootageQueryV0,
    SceneItem,
    SceneVisualQueryV2,
    ScriptDocument,
    coerce_footage_query_payload,
)
from pydantic import ValidationError

from agent_service.workspace import update_current_script_mirror

MUTATING_TOOL_NAMES = frozenset(
    {
        "set_outline",
        "upsert_scene",
        "delete_scene",
        "reorder_scenes",
    }
)


@dataclass
class ScriptTurnTracker:
    latest_script_version: int
    latest_script: ScriptDocument
    mutated: bool = False
    _pending_updates: list[tuple[int, str]] = field(default_factory=list)

    def record_read(self, version: int, script: ScriptDocument) -> None:
        if version >= self.latest_script_version:
            self.latest_script_version = version
            self.latest_script = script

    def record_mutation(self, version: int, script: ScriptDocument, reason: str) -> None:
        self.mutated = True
        self.latest_script_version = version
        self.latest_script = script
        self._pending_updates.append((version, reason))

    def drain_updates(self) -> list[tuple[int, str]]:
        if not self._pending_updates:
            return []
        updates = list(self._pending_updates)
        self._pending_updates.clear()
        return updates


def _ok_result(payload: Any) -> dict[str, Any]:
    if isinstance(payload, str):
        text = payload
    else:
        text = json.dumps(payload, ensure_ascii=False)
    return {"content": [{"type": "text", "text": text}], "is_error": False}


def _err_result(message: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": message}], "is_error": True}


def _format_http_error(resp: httpx.Response) -> str:
    try:
        body = resp.json()
        if isinstance(body, dict) and "error" in body:
            err = body["error"]
            message = f"core-api error {resp.status_code} ({err.get('code')}): {err.get('message')}"
            # Forward field-level details from a ``422`` so the Agent can fix the
            # payload itself instead of guessing (TDD MVP-2 §10.4).
            details = err.get("details")
            if details:
                message = f"{message} details={json.dumps(details, ensure_ascii=False)}"
            return message
        return f"core-api HTTP {resp.status_code}: {json.dumps(body, ensure_ascii=False)}"
    except Exception:
        return f"core-api HTTP {resp.status_code}: {resp.text}"


def _why_weak(
    coverage: CoverageLevel,
    missing_terms: list[str],
) -> str:
    """One Vietnamese sentence explaining a non-``good`` probe (TDD §10.2)."""

    if coverage == CoverageLevel.GOOD:
        return ""
    if missing_terms:
        terms = ", ".join(missing_terms[:5])
        return f"Kho chưa có clip cho: {terms}."
    if coverage == CoverageLevel.MISSING:
        return "Kho không có clip nào đủ gần với cảnh này."
    return "Kho chỉ có clip gần đúng, chưa thật sự khớp với cảnh này."


def _probe_result_from_search(scene_id: str, result: SearchResult) -> ProbeSceneResult:
    candidates = result.candidates
    top_score = max((candidate.score for candidate in candidates), default=0.0)
    top_titles: list[str] = []
    for candidate in candidates:
        title = candidate.footage.metadata.title if candidate.footage is not None else None
        if title and title not in top_titles:
            top_titles.append(title)
        if len(top_titles) >= 2:
            break
    return ProbeSceneResult(
        scene_id=scene_id,
        coverage=result.coverage,
        top_score=top_score,
        top_titles=top_titles,
        why_weak=_why_weak(result.coverage, result.missing_terms),
        missing_terms=list(result.missing_terms),
    )


def _query_error_result(
    scene_id: str, *, why_weak: str, query_errors: list[dict[str, Any]]
) -> ProbeSceneResult:
    return ProbeSceneResult(
        scene_id=scene_id,
        coverage=CoverageLevel.MISSING,
        top_score=0.0,
        top_titles=[],
        why_weak=why_weak,
        missing_terms=[],
        query_errors=query_errors,
    )


def _validation_error_details(exc: ValidationError) -> list[dict[str, Any]]:
    """Normalise pydantic errors to the ``{path, code, message}`` query shape."""

    details: list[dict[str, Any]] = []
    for error in exc.errors():
        path = ".".join(str(part) for part in error.get("loc", ()))
        details.append(
            {
                "path": path,
                "code": str(error.get("type", "VALIDATION_ERROR")),
                "message": str(error.get("msg", "invalid value")),
            }
        )
    return details


def _coerce_probe_query(raw: Any) -> SceneVisualQueryV2:
    """Route a stored/agent-supplied query to v0.2 for probe validation."""

    query = coerce_footage_query_payload(raw)
    if isinstance(query, FootageQueryV0):
        return upgrade_query_v0_to_v2(query)
    if isinstance(query, SceneVisualQueryV2):
        return query
    # Surface the pydantic error as-is for the caller to record.
    return SceneVisualQueryV2.model_validate(raw)


def build_content_tools(
    *,
    project_id: str,
    core_api_url: str,
    internal_service_token: str,
    request_id: str,
    tracker: ScriptTurnTracker,
    workspace_dir: Path | None = None,
    timeout_s: float = 10.0,
    probe_timeout_s: float = 5.0,
    vocab_cache_ttl_s: float = 60.0,
    client_factory: Callable[[], httpx.AsyncClient] | None = None,
) -> tuple[list[SdkMcpTool[Any]], McpSdkServerConfig]:
    base_url = core_api_url.rstrip("/")

    # Vocabulary is cached in process memory keyed by ``vocab_version`` and
    # revalidated at most every ``vocab_cache_ttl_s`` seconds so a corpus
    # change (new ``vocab_version``) is picked up without an explicit refresh
    # (TDD MVP-2 §10.1).
    vocab_cache: dict[str, FootageVocabulary] = {}
    vocab_cached_at = 0.0

    def _headers() -> dict[str, str]:
        return {
            "X-Internal-Service-Token": internal_service_token,
            "X-Request-Id": request_id,
        }

    def _make_client(timeout: float | None = None) -> httpx.AsyncClient:
        if client_factory is not None:
            return client_factory()
        return httpx.AsyncClient(base_url=base_url, timeout=timeout or timeout_s)

    def _sync_mirror(version: int, script: ScriptDocument) -> None:
        if workspace_dir is not None:
            update_current_script_mirror(workspace_dir, version, script)

    @tool(
        "get_script",
        "Fetch the latest ScriptDocument and version for this project from core-api.",
        {"type": "object", "properties": {}, "additionalProperties": False},
        annotations=ToolAnnotations(readOnlyHint=True),
    )
    async def get_script(_args: dict[str, Any]) -> dict[str, Any]:
        try:
            async with _make_client() as client:
                resp = await client.get(
                    f"/internal/projects/{project_id}/script",
                    headers=_headers(),
                )
            if resp.status_code >= 400:
                return _err_result(_format_http_error(resp))
            dto = ScriptVersionDTO.model_validate(resp.json())
            tracker.record_read(dto.version, dto.data)
            _sync_mirror(dto.version, dto.data)
            return _ok_result(dto.model_dump(mode="json"))
        except httpx.HTTPError as exc:
            return _err_result(f"Failed to call core-api get_script: {exc}")
        except ValidationError as exc:
            return _err_result(f"Invalid response from core-api get_script: {exc}")

    @tool(
        "set_outline",
        "Set the script hook, caption, cta, and ordered scene outline items.",
        {
            "type": "object",
            "properties": {
                "hook": {"type": "string"},
                "caption": {"type": "string"},
                "cta": {"type": "string"},
                "outline_items": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "scene_id": {"type": "string"},
                            "order": {"type": "integer", "minimum": 1},
                            "role": {"type": "string"},
                            "key_point": {"type": "string"},
                            "est_duration_s": {
                                "type": "number",
                                "exclusiveMinimum": 0.5,
                                "maximum": 60.0,
                            },
                            "visual_hint": {"type": "string"},
                        },
                        "required": ["scene_id", "order", "role", "key_point", "est_duration_s"],
                    },
                },
            },
            "required": ["outline_items"],
        },
        annotations=ToolAnnotations(idempotentHint=True),
    )
    async def set_outline(args: dict[str, Any]) -> dict[str, Any]:
        try:
            payload = OutlineUpdateRequest.model_validate(args)
        except ValidationError as exc:
            return _err_result(f"Invalid outline payload: {exc}")

        try:
            async with _make_client() as client:
                resp = await client.put(
                    f"/internal/projects/{project_id}/script/outline",
                    headers=_headers(),
                    json=payload.model_dump(mode="json"),
                )
            if resp.status_code >= 400:
                return _err_result(_format_http_error(resp))
            dto = ScriptVersionDTO.model_validate(resp.json())
            tracker.record_mutation(dto.version, dto.data, "set_outline")
            _sync_mirror(dto.version, dto.data)
            return _ok_result(dto.model_dump(mode="json"))
        except httpx.HTTPError as exc:
            return _err_result(f"Failed to call core-api set_outline: {exc}")
        except ValidationError as exc:
            return _err_result(f"Invalid response from core-api set_outline: {exc}")

    @tool(
        "upsert_scene",
        "Create or update a single SceneItem (including footage_query) in the project script. "
        "footage_query accepts the new v0.2 SceneVisualQueryV2 (schema_version='0.2') or the "
        "legacy v0.1 FootageQueryV0 (schema_version='0.1').",
        {
            "type": "object",
            "properties": {
                "scene_id": {"type": "string"},
                "order": {"type": "integer", "minimum": 1},
                "role": {"type": "string"},
                "narration": {"type": "string"},
                "on_screen_text": {"type": "string"},
                "est_duration_s": {"type": "number", "exclusiveMinimum": 0.5, "maximum": 60.0},
                "footage_query": {
                    "type": "object",
                    "properties": {
                        "schema_version": {"type": "string", "enum": ["0.1", "0.2"]},
                        "visual": {"type": "string", "minLength": 5, "maxLength": 500},
                        # --- v0.2 (SceneVisualQueryV2) ---
                        "alt_visuals": {
                            "type": "array",
                            "items": {"type": "string"},
                            "maxItems": 2,
                        },
                        "subjects": {
                            "type": "array",
                            "items": {"type": "string"},
                            "maxItems": 5,
                        },
                        "actions": {
                            "type": "array",
                            "items": {"type": "string"},
                            "maxItems": 5,
                        },
                        "setting": {"type": "string"},
                        "keywords": {
                            "type": "array",
                            "items": {"type": "string"},
                            "maxItems": 8,
                        },
                        "shot_type": {
                            "type": ["string", "null"],
                            "enum": [
                                "extreme_close_up",
                                "close_up",
                                "medium",
                                "wide",
                                "aerial",
                                "pov",
                                "screen_capture",
                                "unknown",
                                None,
                            ],
                        },
                        "mood": {
                            "type": ["string", "null"],
                            "enum": [
                                "calm",
                                "energetic",
                                "warm",
                                "serious",
                                "playful",
                                "dramatic",
                                "neutral",
                                "unknown",
                                None,
                            ],
                        },
                        "must_have": {
                            "type": "array",
                            "items": {"type": "string"},
                            "maxItems": 3,
                        },
                        "avoid": {
                            "type": "array",
                            "items": {"type": "string"},
                            "maxItems": 5,
                        },
                        "min_duration_s": {"type": ["number", "null"]},
                        "orientation": {
                            "type": ["string", "null"],
                            "enum": ["vertical", "horizontal", "square", None],
                        },
                        # --- v0.1 only ---
                        "ext": {"type": "object"},
                    },
                    "required": ["visual"],
                },
                "notes": {"type": "string"},
            },
            "required": ["scene_id", "order", "narration", "est_duration_s", "footage_query"],
        },
        annotations=ToolAnnotations(idempotentHint=True),
    )
    async def upsert_scene(args: dict[str, Any]) -> dict[str, Any]:
        try:
            scene = SceneItem.model_validate(args)
        except ValidationError as exc:
            return _err_result(f"Invalid SceneItem payload: {exc}")

        try:
            async with _make_client() as client:
                resp = await client.put(
                    f"/internal/projects/{project_id}/script/scenes/{scene.scene_id}",
                    headers=_headers(),
                    json=scene.model_dump(mode="json"),
                )
            if resp.status_code >= 400:
                return _err_result(_format_http_error(resp))
            dto = SceneUpsertResponse.model_validate(resp.json())
            tracker.record_mutation(
                dto.script_version, dto.script, f"upsert_scene:{scene.scene_id}"
            )
            _sync_mirror(dto.script_version, dto.script)
            return _ok_result(dto.model_dump(mode="json"))
        except httpx.HTTPError as exc:
            return _err_result(f"Failed to call core-api upsert_scene: {exc}")
        except ValidationError as exc:
            return _err_result(f"Invalid response from core-api upsert_scene: {exc}")

    @tool(
        "delete_scene",
        "Delete a scene by scene_id from the project script.",
        {
            "type": "object",
            "properties": {"scene_id": {"type": "string", "minLength": 1}},
            "required": ["scene_id"],
        },
        annotations=ToolAnnotations(destructiveHint=True),
    )
    async def delete_scene(args: dict[str, Any]) -> dict[str, Any]:
        scene_id = str(args.get("scene_id", "")).strip()
        if not scene_id:
            return _err_result("scene_id is required.")

        try:
            async with _make_client() as client:
                resp = await client.delete(
                    f"/internal/projects/{project_id}/script/scenes/{scene_id}",
                    headers=_headers(),
                )
            if resp.status_code >= 400:
                return _err_result(_format_http_error(resp))
            dto = ScriptVersionDTO.model_validate(resp.json())
            tracker.record_mutation(dto.version, dto.data, f"delete_scene:{scene_id}")
            _sync_mirror(dto.version, dto.data)
            return _ok_result(dto.model_dump(mode="json"))
        except httpx.HTTPError as exc:
            return _err_result(f"Failed to call core-api delete_scene: {exc}")
        except ValidationError as exc:
            return _err_result(f"Invalid response from core-api delete_scene: {exc}")

    @tool(
        "reorder_scenes",
        "Reorder all scenes in the script using an ordered list of scene_ids.",
        {
            "type": "object",
            "properties": {
                "scene_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "minItems": 1,
                }
            },
            "required": ["scene_ids"],
        },
        annotations=ToolAnnotations(idempotentHint=True),
    )
    async def reorder_scenes(args: dict[str, Any]) -> dict[str, Any]:
        try:
            payload = ReorderScenesRequest.model_validate(args)
        except ValidationError as exc:
            return _err_result(f"Invalid reorder payload: {exc}")

        try:
            async with _make_client() as client:
                resp = await client.put(
                    f"/internal/projects/{project_id}/script/reorder",
                    headers=_headers(),
                    json=payload.model_dump(mode="json"),
                )
            if resp.status_code >= 400:
                return _err_result(_format_http_error(resp))
            dto = ScriptVersionDTO.model_validate(resp.json())
            tracker.record_mutation(dto.version, dto.data, "reorder_scenes")
            _sync_mirror(dto.version, dto.data)
            return _ok_result(dto.model_dump(mode="json"))
        except httpx.HTTPError as exc:
            return _err_result(f"Failed to call core-api reorder_scenes: {exc}")
        except ValidationError as exc:
            return _err_result(f"Invalid response from core-api reorder_scenes: {exc}")

    @tool(
        "validate_script",
        "Validate the current script (or a candidate ScriptDocument) against topic scene rules.",
        {
            "type": "object",
            "properties": {
                "script": {"type": ["object", "null"]},
            },
        },
        annotations=ToolAnnotations(readOnlyHint=True),
    )
    async def validate_script(args: dict[str, Any]) -> dict[str, Any]:
        try:
            payload = ScriptValidateRequest.model_validate(args)
        except ValidationError as exc:
            return _err_result(f"Invalid validate_script payload: {exc}")

        try:
            async with _make_client() as client:
                resp = await client.post(
                    f"/internal/projects/{project_id}/script/validate",
                    headers=_headers(),
                    json=payload.model_dump(mode="json"),
                )
            if resp.status_code >= 400:
                return _err_result(_format_http_error(resp))
            result_dto = ScriptValidationResult.model_validate(resp.json())
            return _ok_result(result_dto.model_dump(mode="json"))
        except httpx.HTTPError as exc:
            return _err_result(f"Failed to call core-api validate_script: {exc}")
        except ValidationError as exc:
            return _err_result(f"Invalid response from core-api validate_script: {exc}")

    @tool(
        "footage_vocabulary",
        "Read the real corpus vocabulary (English subjects/settings/keywords, shot types, "
        "moods, topic tags) from the footage library. Cached until vocab_version changes; "
        "pass refresh=true to force a re-read.",
        {
            "type": "object",
            "properties": {
                "limit_per_group": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 100,
                    "default": 30,
                },
                "refresh": {"type": "boolean", "default": False},
            },
            "additionalProperties": False,
        },
        annotations=ToolAnnotations(readOnlyHint=True),
    )
    async def footage_vocabulary(args: dict[str, Any]) -> dict[str, Any]:
        nonlocal vocab_cached_at
        try:
            limit_per_group = int(args.get("limit_per_group", 30))
        except (TypeError, ValueError):
            return _err_result("limit_per_group must be an integer.")
        if not 1 <= limit_per_group <= 100:
            return _err_result("limit_per_group must be between 1 and 100.")
        refresh = bool(args.get("refresh", False))

        is_fresh = vocab_cache and (monotonic() - vocab_cached_at) < vocab_cache_ttl_s
        if not refresh and is_fresh:
            cached = next(iter(vocab_cache.values()))
            return _ok_result(cached.model_dump(mode="json"))

        try:
            async with _make_client() as client:
                resp = await client.get(
                    "/internal/footage/vocabulary",
                    headers=_headers(),
                    params={"limit_per_group": limit_per_group},
                )
            if resp.status_code >= 400:
                return _err_result(_format_http_error(resp))
            vocab = FootageVocabulary.model_validate(resp.json())
        except httpx.HTTPError as exc:
            return _err_result(f"Failed to call core-api footage_vocabulary: {exc}")
        except ValidationError as exc:
            return _err_result(f"Invalid response from core-api footage_vocabulary: {exc}")

        # Re-key the cache by ``vocab_version`` so a corpus change invalidates it.
        vocab_cache.clear()
        vocab_cache[vocab.vocab_version] = vocab
        vocab_cached_at = monotonic()
        return _ok_result(vocab.model_dump(mode="json"))

    @tool(
        "probe_footage",
        "Check how well the footage library covers one or more scenes before the user "
        "approves the script. Read-only: returns coverage/top matches/reason per scene.",
        {
            "type": "object",
            "properties": {
                "items": {
                    "type": "array",
                    "minItems": 1,
                    "items": {
                        "type": "object",
                        "properties": {
                            "scene_id": {"type": "string", "minLength": 1},
                            "footage_query": {"type": ["object", "null"]},
                        },
                        "required": ["scene_id"],
                        "additionalProperties": False,
                    },
                }
            },
            "required": ["items"],
            "additionalProperties": False,
        },
        annotations=ToolAnnotations(readOnlyHint=True),
    )
    async def probe_footage(args: dict[str, Any]) -> dict[str, Any]:
        raw_items = args.get("items")
        if not isinstance(raw_items, list) or not raw_items:
            return _err_result("items must be a non-empty list of {scene_id, footage_query?}.")

        scenes_by_id = {scene.scene_id: scene for scene in tracker.latest_script.scenes}
        results_by_scene: dict[str, ProbeSceneResult] = {}
        valid_scene_ids: list[str] = []
        search_requests: list[SearchRequest] = []

        for item in raw_items:
            if not isinstance(item, dict):
                return _err_result("Each item must be an object with a scene_id.")
            scene_id = str(item.get("scene_id", "")).strip()
            if not scene_id:
                return _err_result("Each item requires a non-empty scene_id.")

            raw_query = item.get("footage_query")
            if raw_query is None:
                scene = scenes_by_id.get(scene_id)
                if scene is None:
                    results_by_scene[scene_id] = _query_error_result(
                        scene_id,
                        why_weak=f"Không tìm thấy scene {scene_id} trong kịch bản hiện tại.",
                        query_errors=[
                            {
                                "path": "scene_id",
                                "code": "SCENE_NOT_FOUND",
                                "message": f"Scene {scene_id} không có trong kịch bản.",
                            }
                        ],
                    )
                    continue
                raw_query = scene.footage_query

            try:
                query = _coerce_probe_query(raw_query)
            except (ValidationError, TypeError) as exc:
                errors = (
                    _validation_error_details(exc)
                    if isinstance(exc, ValidationError)
                    else [
                        {
                            "path": "footage_query",
                            "code": "VALIDATION_ERROR",
                            "message": str(exc),
                        }
                    ]
                )
                results_by_scene[scene_id] = _query_error_result(
                    scene_id,
                    why_weak="footage_query không hợp lệ nên chưa thể kiểm tra độ phủ.",
                    query_errors=errors,
                )
                continue

            report = validate_footage_query(query)
            if not report["valid"]:
                results_by_scene[scene_id] = _query_error_result(
                    scene_id,
                    why_weak="footage_query không hợp lệ nên chưa thể kiểm tra độ phủ.",
                    query_errors=list(report["errors"]),
                )
                continue

            scene = scenes_by_id.get(scene_id)
            valid_scene_ids.append(scene_id)
            search_requests.append(
                SearchRequest(
                    mode="structured",
                    query=query,
                    context=SearchContext(
                        project_id=project_id,
                        scene_id=scene_id,
                        narration=scene.narration if scene is not None else "",
                        est_duration_s=scene.est_duration_s if scene is not None else None,
                    ),
                    profile="probe",
                    top_k=5,
                )
            )

        if search_requests:
            payload = SearchBatchV2Request(
                requests=search_requests,
                assign=True,
                project_id=project_id,
                script_version=tracker.latest_script_version,
            )
            try:
                async with _make_client(timeout=probe_timeout_s) as client:
                    resp = await client.post(
                        "/internal/footage/search_batch",
                        headers=_headers(),
                        json=payload.model_dump(mode="json"),
                        timeout=probe_timeout_s,
                    )
                if resp.status_code >= 400:
                    return _err_result(_format_http_error(resp))
                batch = SearchBatchV2Response.model_validate(resp.json())
            except httpx.HTTPError as exc:
                return _err_result(f"Failed to call core-api probe_footage: {exc}")
            except ValidationError as exc:
                return _err_result(f"Invalid response from core-api probe_footage: {exc}")

            for scene_id, search_result in zip(valid_scene_ids, batch.results, strict=False):
                results_by_scene[scene_id] = _probe_result_from_search(scene_id, search_result)

            # Defensive: a probe batch must answer synchronously for every scene.
            # If core-api under-delivers (e.g. an unexpected 202) record it rather
            # than silently dropping the scene from the report.
            if batch.accepted or len(batch.results) != len(valid_scene_ids):
                for scene_id in valid_scene_ids:
                    if scene_id in results_by_scene:
                        continue
                    results_by_scene[scene_id] = _query_error_result(
                        scene_id,
                        why_weak="Chưa nhận được kết quả tìm kiếm cho scene này.",
                        query_errors=[
                            {
                                "path": "search_batch",
                                "code": "NO_RESULT",
                                "message": "core-api không trả kết quả cho scene này.",
                            }
                        ],
                    )

        ordered = [
            results_by_scene[scene_id].model_dump(mode="json")
            for scene_id in (
                str(item.get("scene_id", "")).strip()
                for item in raw_items
                if isinstance(item, dict)
            )
            if scene_id in results_by_scene
        ]
        return _ok_result({"results": ordered})

    tools_list: list[SdkMcpTool[Any]] = [
        get_script,
        set_outline,
        upsert_scene,
        delete_scene,
        reorder_scenes,
        validate_script,
        footage_vocabulary,
        probe_footage,
    ]
    server = create_sdk_mcp_server(name="content_tools", version="1.0.0", tools=tools_list)
    return tools_list, server
