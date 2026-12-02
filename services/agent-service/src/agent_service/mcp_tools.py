import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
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
    OutlineUpdateRequest,
    ReorderScenesRequest,
    SceneUpsertResponse,
    ScriptValidateRequest,
    ScriptValidationResult,
    ScriptVersionDTO,
)
from contracts.models import SceneItem, ScriptDocument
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
            return f"core-api error {resp.status_code} ({err.get('code')}): {err.get('message')}"
        return f"core-api HTTP {resp.status_code}: {json.dumps(body, ensure_ascii=False)}"
    except Exception:
        return f"core-api HTTP {resp.status_code}: {resp.text}"


def build_content_tools(
    *,
    project_id: str,
    core_api_url: str,
    internal_service_token: str,
    request_id: str,
    tracker: ScriptTurnTracker,
    workspace_dir: Path | None = None,
    timeout_s: float = 10.0,
    client_factory: Callable[[], httpx.AsyncClient] | None = None,
) -> tuple[list[SdkMcpTool[Any]], McpSdkServerConfig]:
    base_url = core_api_url.rstrip("/")

    def _headers() -> dict[str, str]:
        return {
            "X-Internal-Service-Token": internal_service_token,
            "X-Request-Id": request_id,
        }

    def _make_client() -> httpx.AsyncClient:
        if client_factory is not None:
            return client_factory()
        return httpx.AsyncClient(base_url=base_url, timeout=timeout_s)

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
        "Create or update a single SceneItem (including footage_query) in the project script.",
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
                        "schema_version": {"type": "string", "enum": ["0.1"]},
                        "visual": {"type": "string", "minLength": 5, "maxLength": 500},
                        "keywords": {"type": "array", "items": {"type": "string"}},
                        "min_duration_s": {"type": ["number", "null"]},
                        "orientation": {
                            "type": ["string", "null"],
                            "enum": ["vertical", "horizontal", "square", None],
                        },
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

    tools_list: list[SdkMcpTool[Any]] = [
        get_script,
        set_outline,
        upsert_scene,
        delete_scene,
        reorder_scenes,
        validate_script,
    ]
    server = create_sdk_mcp_server(name="content_tools", version="1.0.0", tools=tools_list)
    return tools_list, server
