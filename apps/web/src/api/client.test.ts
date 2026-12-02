import { describe, expect, it } from "vitest";
import { ApiError, isErrorResponse, parseApiErrorResponse } from "./client";

describe("API error parser", () => {
  it("parses standard ErrorResponse JSON payload", async () => {
    const payload = {
      error: {
        code: "CONFLICT_STATE_TRANSITION",
        message: "Cannot approve footage while 2 scenes have no selected clip.",
        details: [{ field: "scenes[1].scene_id", reason: "MISSING_FOOTAGE_SELECTION" }],
        request_id: "req_123",
        service: "core-api",
      },
    };
    const res = new Response(JSON.stringify(payload), {
      status: 409,
      headers: { "Content-Type": "application/json" },
    });

    const parsed = await parseApiErrorResponse(res);
    expect(parsed).toBeInstanceOf(ApiError);
    expect(parsed.status).toBe(409);
    expect(parsed.code).toBe("CONFLICT_STATE_TRANSITION");
    expect(parsed.message).toBe(payload.error.message);
    expect(parsed.details).toHaveLength(1);
    expect(parsed.requestId).toBe("req_123");
    expect(parsed.service).toBe("core-api");
  });

  it("falls back cleanly on non-JSON error body", async () => {
    const res = new Response("Bad Gateway", { status: 502, statusText: "Bad Gateway" });
    const parsed = await parseApiErrorResponse(res);
    expect(parsed.status).toBe(502);
    expect(parsed.code).toBe("HTTP_ERROR");
    expect(parsed.message).toBe("Bad Gateway");
  });

  it("validates ErrorResponse type guard", () => {
    expect(isErrorResponse({ error: { code: "NOT_FOUND", message: "missing" } })).toBe(true);
    expect(isErrorResponse({ detail: "validation error" })).toBe(false);
    expect(isErrorResponse(null)).toBe(false);
  });
});
