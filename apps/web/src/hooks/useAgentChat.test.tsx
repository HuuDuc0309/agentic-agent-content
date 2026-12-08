import "@testing-library/jest-dom/vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useAgentChat } from "@/hooks/useAgentChat";

/**
 * Minimal SSE body for one chat turn: a `probe_footage` tool result followed by
 * `agent.done`. The real endpoint streams these frames as `event:`/`data:`
 * pairs separated by blank lines.
 */
function sseBody(toolName: string, ok: boolean): string {
  const frames = [
    {
      event: "agent.tool_start",
      data: { tool_name: toolName, tool_use_id: "tu_1" },
    },
    {
      event: "agent.tool_result",
      data: { tool_name: toolName, tool_use_id: "tu_1", ok, summary: "probe done" },
    },
    {
      event: "agent.done",
      data: { message_id: "msg_1", script_version: 2, sdk_session_id: "sdk_1" },
    },
  ];
  return frames.map((f) => `event: ${f.event}\ndata: ${JSON.stringify(f.data)}\n\n`).join("");
}

function sseResponse(toolName: string, ok: boolean): Response {
  return new Response(sseBody(toolName, ok), {
    status: 200,
    headers: { "Content-Type": "text/event-stream" },
  });
}

function makeClient() {
  return new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
}

function makeWrapper(client: QueryClient) {
  return function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  };
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("useAgentChat — coverage invalidation", () => {
  it("invalidates ['coverage', projectId] after a successful probe_footage result", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(sseResponse("probe_footage", true)),
    );
    const client = makeClient();
    const invalidateSpy = vi.spyOn(client, "invalidateQueries");

    const { result } = renderHook(() => useAgentChat("proj_1"), {
      wrapper: makeWrapper(client),
    });

    await act(async () => {
      await result.current.sendMessage("kiểm tra độ phủ kho");
    });

    await waitFor(() =>
      expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["coverage", "proj_1"] }),
    );
  });

  it("does not invalidate coverage when the probe_footage result failed", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(sseResponse("probe_footage", false)),
    );
    const client = makeClient();
    const invalidateSpy = vi.spyOn(client, "invalidateQueries");

    const { result } = renderHook(() => useAgentChat("proj_1"), {
      wrapper: makeWrapper(client),
    });

    await act(async () => {
      await result.current.sendMessage("kiểm tra độ phủ kho");
    });

    expect(invalidateSpy).not.toHaveBeenCalledWith({ queryKey: ["coverage", "proj_1"] });
  });

  it("ignores other tools even when they succeed", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(sseResponse("upsert_scene", true)),
    );
    const client = makeClient();
    const invalidateSpy = vi.spyOn(client, "invalidateQueries");

    const { result } = renderHook(() => useAgentChat("proj_1"), {
      wrapper: makeWrapper(client),
    });

    await act(async () => {
      await result.current.sendMessage("sửa scene 1");
    });

    expect(invalidateSpy).not.toHaveBeenCalledWith({ queryKey: ["coverage", "proj_1"] });
  });
});