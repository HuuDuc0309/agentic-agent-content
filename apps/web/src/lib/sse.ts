import type { AgentSSEEvent, SSEEventType } from "@/api/types";

const VALID_SSE_EVENTS: ReadonlySet<string> = new Set<SSEEventType>([
  "agent.text_delta",
  "agent.tool_start",
  "agent.tool_result",
  "agent.script_updated",
  "agent.done",
  "agent.error",
]);

export interface SSEParseResult {
  events: AgentSSEEvent[];
  remainder: string;
}

/**
 * Parses complete SSE frames separated by a blank line (`\n\n` or `\r\n\r\n`).
 * Returns parsed typed `AgentSSEEvent`s and any trailing incomplete buffer.
 */
export function parseSSEChunk(buffer: string): SSEParseResult {
  const normalized = buffer.replace(/\r\n/g, "\n");
  const blocks = normalized.split("\n\n");
  const remainder = blocks.pop() ?? "";
  const events: AgentSSEEvent[] = [];

  for (const block of blocks) {
    const parsed = parseSingleSSEBlock(block);
    if (parsed) {
      events.push(parsed);
    }
  }

  return { events, remainder };
}

export function parseSingleSSEBlock(block: string): AgentSSEEvent | null {
  const trimmed = block.trim();
  if (!trimmed) return null;

  let eventName = "";
  const dataLines: string[] = [];

  for (const rawLine of trimmed.split("\n")) {
    const line = rawLine.trimEnd();
    if (!line || line.startsWith(":")) {
      continue;
    }
    if (line.startsWith("event:")) {
      eventName = line.slice(6).trim();
    } else if (line.startsWith("data:")) {
      const value = line.slice(5);
      dataLines.push(value.startsWith(" ") ? value.slice(1) : value);
    }
  }

  if (!eventName || !VALID_SSE_EVENTS.has(eventName) || dataLines.length === 0) {
    return null;
  }

  const rawJson = dataLines.join("\n");
  try {
    const data = JSON.parse(rawJson) as unknown;
    if (!data || typeof data !== "object") return null;
    return {
      event: eventName as SSEEventType,
      data,
    } as AgentSSEEvent;
  } catch {
    return null;
  }
}

export function getToolActivityLabel(toolName: string): string {
  switch (toolName) {
    case "get_script":
      return "Đang đọc kịch bản hiện tại...";
    case "set_outline":
      return "Đang lập dàn ý kịch bản...";
    case "upsert_scene":
      return "Đang cập nhật scene...";
    case "delete_scene":
      return "Đang xóa scene...";
    case "reorder_scenes":
      return "Đang sắp xếp lại thứ tự scenes...";
    case "validate_script":
      return "Đang kiểm tra hợp lệ kịch bản...";
    default:
      return `Đang chạy ${toolName}...`;
  }
}
