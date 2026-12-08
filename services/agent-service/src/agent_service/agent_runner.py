import logging
from collections.abc import AsyncIterator, Callable
from dataclasses import replace
from typing import Any

import httpx
from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKError,
    HookMatcher,
    ResultMessage,
    StreamEvent,
    SystemMessage,
    TextBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
    query,
)
from contracts.api import AgentChatRequest
from contracts.enums import ErrorCode
from contracts.events import SSEEvent
from contracts.models import ScriptDocument
from sqlalchemy.ext.asyncio import AsyncSession

from agent_service.config import Settings
from agent_service.diff import compute_script_diff
from agent_service.errors import AppError
from agent_service.hooks import build_path_guard_hook
from agent_service.mcp_tools import ScriptTurnTracker, build_content_tools
from agent_service.models import AgentSession
from agent_service.workspace import sync_workspace

logger = logging.getLogger(__name__)


class _ResumeFailedError(Exception):
    """Raised internally when resuming an existing SDK session fails before output."""


def _summarize_tool_result(content: str | list[dict[str, Any]] | None) -> str:
    if isinstance(content, str):
        text = content.strip()
    elif isinstance(content, list):
        parts = [
            str(item.get("text", ""))
            for item in content
            if isinstance(item, dict) and item.get("text")
        ]
        text = " ".join(parts).strip()
    else:
        text = ""
    if len(text) > 240:
        return text[:237] + "..."
    return text


def build_fallback_prompt(request: AgentChatRequest, diff_block: str | None) -> str:
    sections: list[str] = [
        "[SESSION_RECOVERY]",
        "The previous SDK session could not be resumed. Continue seamlessly using this "
        "conversation summary and the workspace context files (`context/project_params.json`, "
        "`context/current_script.json`, `.claude/skills/topic-guide/SKILL.md`, "
        "`.claude/skills/footage-query-guide/SKILL.md`).",
        "When writing footage queries, follow `.claude/skills/footage-query-guide/SKILL.md`, "
        "and only call `probe_footage` at the three allowed moments (after a full draft, on an "
        "explicit coverage check, or to re-check one rewritten scene).",
    ]

    if request.recent_messages:
        history_lines: list[str] = ["Recent conversation history:"]
        for msg in request.recent_messages[-20:]:
            tool_note = ""
            if msg.tool_calls:
                names = ", ".join(tc.tool_name for tc in msg.tool_calls)
                tool_note = f" [tools: {names}]"
            history_lines.append(f"- {msg.role.value}{tool_note}: {msg.content}")
        sections.append("\n".join(history_lines))

    script = request.current_script
    scene_summaries = [
        f"  {s.order}. {s.scene_id} ({s.role or 'scene'}, {s.est_duration_s}s): {s.narration[:100]}"
        for s in sorted(script.scenes, key=lambda item: (item.order, item.scene_id))
    ]
    script_summary_lines = [
        f"Current persisted script (version {request.current_script_version}):",
        f"- hook: {script.hook!r}",
        f"- caption: {script.caption!r}",
        f"- cta: {script.cta!r}",
        f"- scenes ({len(script.scenes)}):",
        *(scene_summaries or ["  (no scenes yet)"]),
    ]
    sections.append("\n".join(script_summary_lines))
    sections.append("[/SESSION_RECOVERY]")

    if diff_block:
        sections.append(diff_block)

    sections.append(request.user_message)
    return "\n\n".join(sections)


class AgentRunner:
    def __init__(
        self,
        *,
        settings: Settings,
        query_fn: Callable[..., AsyncIterator[Any]] | None = None,
        core_api_client_factory: Callable[[], httpx.AsyncClient] | None = None,
    ) -> None:
        self._settings = settings
        self._query_fn = query_fn
        self._core_api_client_factory = core_api_client_factory

    def _get_query_fn(self) -> Callable[..., AsyncIterator[Any]]:
        return self._query_fn if self._query_fn is not None else query

    def _build_options(
        self,
        *,
        workspace_dir_str: str,
        mcp_server: Any,
        allowed_tools: list[str],
        path_guard_hook: Any,
        resume_session_id: str | None,
    ) -> ClaudeAgentOptions:
        env_vars: dict[str, str] = {}
        if self._settings.anthropic_api_key:
            env_vars["ANTHROPIC_API_KEY"] = self._settings.anthropic_api_key
        if self._settings.anthropic_base_url:
            env_vars["ANTHROPIC_BASE_URL"] = self._settings.anthropic_base_url

        return ClaudeAgentOptions(
            cwd=workspace_dir_str,
            setting_sources=["project"],
            skills="all",
            tools=["Read", "Write", "Edit", "Glob", "Grep"],
            mcp_servers={"content_tools": mcp_server},
            strict_mcp_config=True,
            allowed_tools=allowed_tools,
            disallowed_tools=["Bash", "WebSearch", "WebFetch", "Agent"],
            hooks={"PreToolUse": [HookMatcher(matcher=None, hooks=[path_guard_hook])]},
            model=self._settings.claude_model,
            max_turns=self._settings.agent_max_turns,
            resume=resume_session_id,
            include_partial_messages=True,
            permission_mode="bypassPermissions",
            env=env_vars,
        )

    async def stream_chat(
        self,
        *,
        request: AgentChatRequest,
        request_id: str,
        db_session: AsyncSession,
    ) -> AsyncIterator[SSEEvent]:
        workspace_dir = sync_workspace(
            workspace_dir=self._settings.agent_workspace_dir,
            project_id=request.project_id,
            topic_id=request.topic_id,
            topic_version=request.topic_version,
            topic_config=request.topic_config,
            params=request.params,
            current_script_version=request.current_script_version,
            current_script=request.current_script,
        )

        session_row = await db_session.get(AgentSession, request.project_id)

        diff_block: str | None = None
        if (
            session_row is not None
            and session_row.last_seen_snapshot is not None
            and request.current_script_version > session_row.last_seen_script_version
        ):
            try:
                prev_script = ScriptDocument.model_validate(session_row.last_seen_snapshot)
                diff_block = compute_script_diff(
                    prev_script,
                    request.current_script,
                    prev_version=session_row.last_seen_script_version,
                    curr_version=request.current_script_version,
                )
            except Exception:
                logger.warning(
                    "Failed to parse last_seen_snapshot for project %s; skipping diff.",
                    request.project_id,
                    exc_info=True,
                )

        turn_prompt = (
            f"{diff_block}\n\n{request.user_message}" if diff_block else request.user_message
        )

        tracker = ScriptTurnTracker(
            latest_script_version=request.current_script_version,
            latest_script=request.current_script,
        )
        tools_list, mcp_server = build_content_tools(
            project_id=request.project_id,
            core_api_url=self._settings.core_api_url,
            internal_service_token=self._settings.internal_service_token,
            request_id=request_id,
            tracker=tracker,
            workspace_dir=workspace_dir,
            timeout_s=self._settings.core_api_timeout_s,
            probe_timeout_s=self._settings.probe_timeout_s,
            client_factory=self._core_api_client_factory,
        )
        allowed_tools = [
            "Read",
            "Write",
            "Edit",
            "Glob",
            "Grep",
            "Skill",
            *(f"mcp__content_tools__{t.name}" for t in tools_list),
        ]
        path_guard_hook = build_path_guard_hook(workspace_dir)

        resume_id = (
            session_row.sdk_session_id
            if session_row and session_row.sdk_session_id
            else None
        )
        options = self._build_options(
            workspace_dir_str=str(workspace_dir),
            mcp_server=mcp_server,
            allowed_tools=allowed_tools,
            path_guard_hook=path_guard_hook,
            resume_session_id=resume_id,
        )

        observed_session_id: str | None = None
        emitted_any_client_event = False
        used_fallback = False

        async def _consume(
            prompt_text: str, run_options: ClaudeAgentOptions
        ) -> AsyncIterator[SSEEvent]:
            nonlocal observed_session_id, emitted_any_client_event
            streamed_text_this_turn = False
            emitted_tool_starts: set[str] = set()
            emitted_tool_results: set[str] = set()
            tool_names_by_id: dict[str, str] = {}

            def _drain_script_updates() -> list[SSEEvent]:
                events: list[SSEEvent] = []
                for ver, reason in tracker.drain_updates():
                    events.append(SSEEvent.script_updated(script_version=ver, reason=reason))
                return events

            def _handle_tool_result(block: ToolResultBlock) -> list[SSEEvent]:
                nonlocal emitted_any_client_event
                events: list[SSEEvent] = []
                if block.tool_use_id not in emitted_tool_results:
                    emitted_tool_results.add(block.tool_use_id)
                    tname = tool_names_by_id.get(block.tool_use_id, "unknown")
                    emitted_any_client_event = True
                    events.append(
                        SSEEvent.tool_result(
                            tool_name=tname,
                            tool_use_id=block.tool_use_id,
                            ok=not bool(block.is_error),
                            summary=_summarize_tool_result(block.content),
                        )
                    )
                for upd in _drain_script_updates():
                    emitted_any_client_event = True
                    events.append(upd)
                return events

            run_query = self._get_query_fn()
            async for msg in run_query(prompt=prompt_text, options=run_options):
                if isinstance(msg, StreamEvent):
                    if msg.session_id:
                        observed_session_id = msg.session_id
                    ev = msg.event or {}
                    ev_type = ev.get("type")
                    if ev_type == "content_block_start":
                        cb = ev.get("content_block") or {}
                        if cb.get("type") == "tool_use":
                            tid = str(cb.get("id", ""))
                            tname = str(cb.get("name", ""))
                            if tid and tid not in emitted_tool_starts:
                                emitted_tool_starts.add(tid)
                                tool_names_by_id[tid] = tname
                                emitted_any_client_event = True
                                yield SSEEvent.tool_start(tool_name=tname, tool_use_id=tid)
                    elif ev_type == "content_block_delta":
                        delta = ev.get("delta") or {}
                        if delta.get("type") == "text_delta":
                            text = str(delta.get("text", ""))
                            if text:
                                streamed_text_this_turn = True
                                emitted_any_client_event = True
                                yield SSEEvent.text_delta(text)
                    elif ev_type == "message_stop":
                        streamed_text_this_turn = False

                elif isinstance(msg, AssistantMessage):
                    if msg.session_id:
                        observed_session_id = msg.session_id
                    if msg.error:
                        err_text = f"Claude SDK assistant error: {msg.error}"
                        if run_options.resume and not emitted_any_client_event:
                            raise _ResumeFailedError(err_text)
                        raise AppError(
                            code=ErrorCode.UPSTREAM_UNAVAILABLE,
                            status_code=502,
                            message=err_text,
                        )
                    for block in msg.content:
                        if isinstance(block, TextBlock):
                            if not streamed_text_this_turn and block.text:
                                emitted_any_client_event = True
                                yield SSEEvent.text_delta(block.text)
                        elif isinstance(block, ToolUseBlock):
                            tool_names_by_id[block.id] = block.name
                            if block.id not in emitted_tool_starts:
                                emitted_tool_starts.add(block.id)
                                emitted_any_client_event = True
                                yield SSEEvent.tool_start(
                                    tool_name=block.name, tool_use_id=block.id
                                )
                        elif isinstance(block, ToolResultBlock):
                            for ev_item in _handle_tool_result(block):
                                yield ev_item
                    streamed_text_this_turn = False

                elif isinstance(msg, UserMessage):
                    if isinstance(msg.content, list):
                        for block in msg.content:
                            if isinstance(block, ToolResultBlock):
                                for ev_item in _handle_tool_result(block):
                                    yield ev_item

                elif isinstance(msg, SystemMessage):
                    if msg.subtype == "init" and isinstance(msg.data, dict):
                        sid = msg.data.get("session_id")
                        if sid:
                            observed_session_id = str(sid)

                elif isinstance(msg, ResultMessage):
                    if msg.session_id:
                        observed_session_id = msg.session_id
                    if msg.is_error:
                        err_msg = (
                            "; ".join(msg.errors or [])
                            or msg.result
                            or f"Agent execution failed ({msg.subtype})"
                        )
                        if run_options.resume and not emitted_any_client_event:
                            raise _ResumeFailedError(err_msg)
                        raise AppError(
                            code=ErrorCode.UPSTREAM_UNAVAILABLE,
                            status_code=502,
                            message=err_msg,
                        )

            for upd in _drain_script_updates():
                emitted_any_client_event = True
                yield upd

        try:
            try:
                async for sse_event in _consume(turn_prompt, options):
                    yield sse_event
            except (_ResumeFailedError, ClaudeSDKError, Exception) as exc:
                if resume_id and not emitted_any_client_event:
                    logger.warning(
                        "Failed to resume SDK session %s for project %s (%s); "
                        "falling back to fresh session.",
                        resume_id,
                        request.project_id,
                        exc,
                    )
                    used_fallback = True
                    observed_session_id = None
                    fallback_prompt = build_fallback_prompt(request, diff_block)
                    fallback_options = replace(options, resume=None)
                    async for sse_event in _consume(fallback_prompt, fallback_options):
                        yield sse_event
                else:
                    raise

            if observed_session_id:
                final_sdk_session_id = observed_session_id
            elif not used_fallback and resume_id and session_row:
                final_sdk_session_id = session_row.sdk_session_id or ""
            else:
                final_sdk_session_id = ""

            if session_row is None:
                session_row = AgentSession(
                    project_id=request.project_id,
                    sdk_session_id=final_sdk_session_id or None,
                    workspace_path=str(workspace_dir),
                    topic_id=request.topic_id,
                    topic_version=request.topic_version,
                    last_seen_script_version=tracker.latest_script_version,
                    last_seen_snapshot=tracker.latest_script.model_dump(mode="json"),
                )
                db_session.add(session_row)
            else:
                session_row.sdk_session_id = final_sdk_session_id or None
                session_row.workspace_path = str(workspace_dir)
                session_row.topic_id = request.topic_id
                session_row.topic_version = request.topic_version
                session_row.last_seen_script_version = tracker.latest_script_version
                session_row.last_seen_snapshot = tracker.latest_script.model_dump(mode="json")

            await db_session.commit()

            yield SSEEvent.done(
                script_version=tracker.latest_script_version,
                sdk_session_id=final_sdk_session_id,
                message_id="",
            )
        except TimeoutError as exc:
            logger.error("Agent timeout for project %s: %s", request.project_id, exc)
            yield SSEEvent.error(
                code=ErrorCode.DEPENDENCY_TIMEOUT,
                message=f"Agent execution timed out: {exc}",
            )
        except AppError as exc:
            logger.error("Agent AppError for project %s: %s", request.project_id, exc.message)
            yield SSEEvent.error(code=exc.code, message=exc.message)
        except ClaudeSDKError as exc:
            logger.error("Claude SDK error for project %s: %s", request.project_id, exc)
            yield SSEEvent.error(
                code=ErrorCode.UPSTREAM_UNAVAILABLE,
                message=f"Claude SDK error: {exc}",
            )
        except Exception as exc:
            logger.exception("Unexpected agent error for project %s", request.project_id)
            yield SSEEvent.error(
                code=ErrorCode.INTERNAL_ERROR,
                message=f"Unexpected agent error: {exc}",
            )
