import { useCallback, useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { API_BASE_URL, parseApiErrorResponse } from "@/api/client";
import type { AgentSSEEvent, ChatRequest } from "@/api/types";
import { getToolActivityLabel, parseSingleSSEBlock, parseSSEChunk } from "@/lib/sse";

export interface ActiveToolActivity {
  toolUseId: string;
  toolName: string;
  label: string;
  status: "running" | "done" | "error";
  summary?: string;
}

export interface UseAgentChatResult {
  sendMessage: (message: string) => Promise<void>;
  stop: () => void;
  clearError: () => void;
  isStreaming: boolean;
  pendingUserMessage: string | null;
  streamingText: string;
  toolActivities: ActiveToolActivity[];
  error: string | null;
  lastScriptUpdatedReason: string | null;
}

export function useAgentChat(projectId: string): UseAgentChatResult {
  const queryClient = useQueryClient();
  const abortRef = useRef<AbortController | null>(null);

  const [isStreaming, setIsStreaming] = useState(false);
  const [pendingUserMessage, setPendingUserMessage] = useState<string | null>(null);
  const [streamingText, setStreamingText] = useState("");
  const [toolActivities, setToolActivities] = useState<ActiveToolActivity[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [lastScriptUpdatedReason, setLastScriptUpdatedReason] = useState<string | null>(null);

  useEffect(() => {
    return () => {
      abortRef.current?.abort();
    };
  }, [projectId]);

  const stop = useCallback(() => {
    abortRef.current?.abort();
    abortRef.current = null;
    setIsStreaming(false);
  }, []);

  const clearError = useCallback(() => {
    setError(null);
  }, []);

  const handleEvent = useCallback(
    async (evt: AgentSSEEvent) => {
      switch (evt.event) {
        case "agent.text_delta":
          setStreamingText((prev) => prev + evt.data.delta);
          break;

        case "agent.tool_start":
          setToolActivities((prev) => [
            ...prev,
            {
              toolUseId: evt.data.tool_use_id,
              toolName: evt.data.tool_name,
              label: getToolActivityLabel(evt.data.tool_name),
              status: "running",
            },
          ]);
          break;

        case "agent.tool_result":
          setToolActivities((prev) => {
            const idx = prev.findIndex((t) => t.toolUseId === evt.data.tool_use_id);
            if (idx === -1) {
              return [
                ...prev,
                {
                  toolUseId: evt.data.tool_use_id,
                  toolName: evt.data.tool_name,
                  label: getToolActivityLabel(evt.data.tool_name),
                  status: evt.data.ok ? "done" : "error",
                  summary: evt.data.summary,
                },
              ];
            }
            return prev.map((t, i) =>
              i === idx
                ? {
                    ...t,
                    status: evt.data.ok ? "done" : "error",
                    summary: evt.data.summary,
                  }
                : t,
            );
          });
          // `probe_footage` is the Agent-side coverage check; refresh the
          // Script Editor's `['coverage', projectId]` badges on success.
          if (evt.data.tool_name === "probe_footage" && evt.data.ok) {
            await queryClient.invalidateQueries({ queryKey: ["coverage", projectId] });
          }
          break;

        case "agent.script_updated":
          setLastScriptUpdatedReason(evt.data.reason || `v${evt.data.script_version}`);
          await Promise.all([
            queryClient.invalidateQueries({ queryKey: ["script", projectId] }),
            queryClient.invalidateQueries({ queryKey: ["project", projectId] }),
          ]);
          break;

        case "agent.done":
          await Promise.all([
            queryClient.invalidateQueries({ queryKey: ["script", projectId] }),
            queryClient.invalidateQueries({ queryKey: ["messages", projectId] }),
            queryClient.invalidateQueries({ queryKey: ["project", projectId] }),
          ]);
          break;

        case "agent.error":
          setError(`[${evt.data.code}] ${evt.data.message}`);
          break;
      }
    },
    [projectId, queryClient],
  );

  const sendMessage = useCallback(
    async (rawMessage: string) => {
      const trimmed = rawMessage.trim();
      if (!trimmed || isStreaming) return;

      abortRef.current?.abort();
      const controller = new AbortController();
      abortRef.current = controller;

      setError(null);
      setIsStreaming(true);
      setPendingUserMessage(trimmed);
      setStreamingText("");
      setToolActivities([]);
      setLastScriptUpdatedReason(null);

      try {
        const body: ChatRequest = { message: trimmed };
        const res = await fetch(
          `${API_BASE_URL}/api/projects/${encodeURIComponent(projectId)}/chat`,
          {
            method: "POST",
            headers: {
              "Content-Type": "application/json",
              Accept: "text/event-stream",
              "X-Actor-Id": "local-user",
            },
            body: JSON.stringify(body),
            signal: controller.signal,
          },
        );

        if (!res.ok) {
          const apiErr = await parseApiErrorResponse(res);
          setError(`[${apiErr.code}] ${apiErr.message}`);
          return;
        }

        if (!res.body) {
          setError("Trình duyệt không hỗ trợ ReadableStream cho SSE response.");
          return;
        }

        const reader = res.body.getReader();
        const decoder = new TextDecoder("utf-8");
        let buffer = "";
        let receivedDone = false;

        while (true) {
          const { done, value } = await reader.read();
          if (done) {
            buffer += decoder.decode();
            break;
          }
          buffer += decoder.decode(value, { stream: true });
          const { events, remainder } = parseSSEChunk(buffer);
          buffer = remainder;
          for (const evt of events) {
            if (evt.event === "agent.done") {
              receivedDone = true;
            }
            await handleEvent(evt);
          }
        }

        if (buffer.trim()) {
          const trailing = parseSingleSSEBlock(buffer);
          if (trailing) {
            if (trailing.event === "agent.done") {
              receivedDone = true;
            }
            await handleEvent(trailing);
          }
        }

        if (!receivedDone) {
          await queryClient.invalidateQueries({ queryKey: ["messages", projectId] });
          await queryClient.invalidateQueries({ queryKey: ["script", projectId] });
        }
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") {
          return;
        }
        setError(err instanceof Error ? err.message : "Lỗi kết nối SSE tới agent.");
      } finally {
        abortRef.current = null;
        setIsStreaming(false);
        setPendingUserMessage(null);
        setStreamingText("");
      }
    },
    [handleEvent, isStreaming, projectId, queryClient],
  );

  return {
    sendMessage,
    stop,
    clearError,
    isStreaming,
    pendingUserMessage,
    streamingText,
    toolActivities,
    error,
    lastScriptUpdatedReason,
  };
}
