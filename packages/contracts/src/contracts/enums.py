from enum import StrEnum


class ProjectStatus(StrEnum):
    DRAFT = "draft"
    SCRIPTING = "scripting"
    SCRIPT_APPROVED = "script_approved"
    FOOTAGE_REVIEW = "footage_review"
    FOOTAGE_APPROVED = "footage_approved"
    DONE = "done"


ALLOWED_PROJECT_TRANSITIONS: dict[ProjectStatus, set[ProjectStatus]] = {
    ProjectStatus.DRAFT: {ProjectStatus.SCRIPTING},
    ProjectStatus.SCRIPTING: {ProjectStatus.SCRIPT_APPROVED},
    ProjectStatus.SCRIPT_APPROVED: {ProjectStatus.FOOTAGE_REVIEW, ProjectStatus.SCRIPTING},
    ProjectStatus.FOOTAGE_REVIEW: {ProjectStatus.FOOTAGE_APPROVED, ProjectStatus.SCRIPTING},
    ProjectStatus.FOOTAGE_APPROVED: {ProjectStatus.DONE},
    ProjectStatus.DONE: set(),
}


def can_transition_project(current: ProjectStatus, target: ProjectStatus) -> bool:
    return target in ALLOWED_PROJECT_TRANSITIONS.get(current, set())


class ScriptStatus(StrEnum):
    DRAFT = "draft"
    APPROVED = "approved"


class FootageStatus(StrEnum):
    PROCESSING = "processing"
    READY = "ready"
    FAILED = "failed"


class Orientation(StrEnum):
    VERTICAL = "vertical"
    HORIZONTAL = "horizontal"
    SQUARE = "square"


class SelectionSource(StrEnum):
    LIBRARY = "library"
    AI_GENERATED = "ai_generated"
    MOCK = "mock"


class MessageRole(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"
    SYSTEM = "system"


class ErrorCode(StrEnum):
    VALIDATION_ERROR = "VALIDATION_ERROR"
    NOT_FOUND = "NOT_FOUND"
    CONFLICT_STATE_TRANSITION = "CONFLICT_STATE_TRANSITION"
    UNAUTHORIZED_INTERNAL = "UNAUTHORIZED_INTERNAL"
    FORBIDDEN_PATH = "FORBIDDEN_PATH"
    UPSTREAM_UNAVAILABLE = "UPSTREAM_UNAVAILABLE"
    DEPENDENCY_TIMEOUT = "DEPENDENCY_TIMEOUT"
    INTERNAL_ERROR = "INTERNAL_ERROR"


class SSEEventType(StrEnum):
    TEXT_DELTA = "agent.text_delta"
    TOOL_START = "agent.tool_start"
    TOOL_RESULT = "agent.tool_result"
    SCRIPT_UPDATED = "agent.script_updated"
    DONE = "agent.done"
    ERROR = "agent.error"
