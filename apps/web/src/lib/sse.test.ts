import { describe, expect, it } from "vitest";
import { getToolActivityLabel, parseSSEChunk, parseSingleSSEBlock } from "./sse";

describe("SSE parser", () => {
  it("parses all 6 agent.* events across chunked frames", () => {
    const chunk1 = [
      'event: agent.text_delta\ndata: {"delta":"Xin "}',
      'event: agent.tool_start\ndata: {"tool_name":"upsert_scene","tool_use_id":"tu_1"}',
      'event: agent.tool_result\ndata: {"tool_name":"upsert_scene","tool_use_id":"tu_1","ok":true,"summary":"Scene 1 saved"}',
      'event: agent.script_updated\ndata: {"script_version":2,"reason":"upsert_scene"}',
      'event: agent.done\ndata: {"message_id":"msg_1","script_version":2,"sdk_session_id":"sdk_1"}',
      'event: agent.error\ndata: {"code":"INTERNAL_ERROR","message":"boom"}',
      "",
    ].join("\n\n");

    const { events, remainder } = parseSSEChunk(chunk1);
    expect(remainder).toBe("");
    expect(events).toHaveLength(6);
    expect(events[0]).toEqual({ event: "agent.text_delta", data: { delta: "Xin " } });
    expect(events[1]).toEqual({
      event: "agent.tool_start",
      data: { tool_name: "upsert_scene", tool_use_id: "tu_1" },
    });
    expect(events[2]).toEqual({
      event: "agent.tool_result",
      data: { tool_name: "upsert_scene", tool_use_id: "tu_1", ok: true, summary: "Scene 1 saved" },
    });
    expect(events[3]).toEqual({
      event: "agent.script_updated",
      data: { script_version: 2, reason: "upsert_scene" },
    });
    expect(events[4]).toEqual({
      event: "agent.done",
      data: { message_id: "msg_1", script_version: 2, sdk_session_id: "sdk_1" },
    });
    expect(events[5]).toEqual({
      event: "agent.error",
      data: { code: "INTERNAL_ERROR", message: "boom" },
    });
  });

  it("handles split chunks across frames and CRLF line endings", () => {
    const partA = 'event: agent.text_delta\r\ndata: {"delta":"Chào ';
    const partB = 'bạn"}\r\n\r\nevent: agent.done\r\ndata: {"message_id":"m2","script_version":1,"sdk_session_id":""}\r\n\r\n';

    const first = parseSSEChunk(partA);
    expect(first.events).toHaveLength(0);
    expect(first.remainder).toBe('event: agent.text_delta\ndata: {"delta":"Chào ');

    const second = parseSSEChunk(first.remainder + partB);
    expect(second.remainder).toBe("");
    expect(second.events).toHaveLength(2);
    expect(second.events[0]).toEqual({ event: "agent.text_delta", data: { delta: "Chào bạn" } });
    expect(second.events[1]).toEqual({
      event: "agent.done",
      data: { message_id: "m2", script_version: 1, sdk_session_id: "" },
    });
  });

  it("handles chunk boundary right inside CRLF delimiter", () => {
    const partA = 'event: agent.text_delta\r\ndata: {"delta":"ok"}\r\n\r';
    const partB = "\n";
    const first = parseSSEChunk(partA);
    expect(first.events).toHaveLength(0);
    const second = parseSSEChunk(first.remainder + partB);
    expect(second.events).toEqual([{ event: "agent.text_delta", data: { delta: "ok" } }]);
    expect(second.remainder).toBe("");
  });

  it("ignores unknown SSE events and malformed JSON safely", () => {
    expect(parseSingleSSEBlock('event: ping\ndata: {"ok":true}')).toBeNull();
    expect(parseSingleSSEBlock("event: agent.text_delta\ndata: {not-json")).toBeNull();
  });

  it("maps tool names to friendly Vietnamese activity labels", () => {
    expect(getToolActivityLabel("upsert_scene")).toBe("Đang cập nhật scene...");
    expect(getToolActivityLabel("set_outline")).toContain("dàn ý");
    expect(getToolActivityLabel("custom_tool")).toBe("Đang chạy custom_tool...");
  });
});
