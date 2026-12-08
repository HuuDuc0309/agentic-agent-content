import "@testing-library/jest-dom/vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type {
  PrefetchStatusResponse,
  SearchBatchV2Response,
  SearchResult,
} from "@/api/types";
import {
  COVERAGE_LABELS,
  ProbeCoverageButton,
  ScriptCoverageBadge,
  coverageQueryKey,
  coverageSnapshotFromResults,
  coverageSnapshotFromStatus,
  coverageSnapshotFromProbe,
  mergeCoverage,
  whyWeakForResult,
  type CoverageSnapshot,
  type SceneCoverageInfo,
} from "@/components/script/CoverageBadge";

const prefetchSpy = vi.fn();

vi.mock("@/api/client", () => ({
  api: {
    prefetchProjectFootage: (...args: unknown[]) => prefetchSpy(...args),
  },
}));

afterEach(() => {
  cleanup();
  prefetchSpy.mockReset();
});

function makeSearchResult(overrides: Partial<SearchResult> = {}): SearchResult {
  return {
    schema_version: "0.2",
    request_id: "req_probe_1",
    coverage: "weak",
    candidates: [
      {
        footage_id: "ft_1",
        footage: {
          id: "ft_1",
          status: "ready",
          raw_key: "raw/ft_1.mp4",
          proxy_key: null,
          thumbnail_key: null,
          proxy_url: null,
          thumbnail_url: null,
          duration_s: 6.4,
          width: 1080,
          height: 1920,
          orientation: "vertical",
          source: "library",
          metadata: {
            schema_version: "0.1",
            title: "Morning coffee on a wooden desk",
            description: "A cup of coffee",
            summary: "",
            tags: [],
            ext: {},
          },
          index_status: "indexed",
          needs_review: false,
          metadata_suspect: false,
          usage_count: 0,
          is_active: true,
          created_at: "2026-12-08T10:00:00Z",
        },
        score: 0.42,
        verdict: "unverified",
        reasons: [],
        flags: [],
        breakdown: {},
      },
    ],
    parsed_query: null,
    missing_terms: ["barista", "steam"],
    stages_run: ["dense", "sparse_en"],
    stages_skipped: {},
    latency_ms: 300,
    index_epoch: 2,
    ...overrides,
  };
}

function makeWrapper(client: QueryClient) {
  return function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  };
}

describe("ScriptCoverageBadge — coverage label mapping", () => {
  const cases: Array<[SceneCoverageInfo["coverage"], string]> = [
    ["good", "Good"],
    ["weak", "Weak"],
    ["missing", "Missing"],
  ];

  it.each(cases)("renders %s as the '%s' label", (coverage, label) => {
    render(<ScriptCoverageBadge info={{ sceneId: "scene_1", coverage, topTitle: null, whyWeak: "", missingTerms: [] }} />);
    expect(screen.getByLabelText(`Coverage: ${label}`)).toHaveTextContent(label);
    expect(COVERAGE_LABELS[coverage]).toBe(label);
  });

  it("shows 'Chưa kiểm tra' when no coverage info exists yet", () => {
    render(<ScriptCoverageBadge info={undefined} />);
    expect(screen.getByText("Chưa kiểm tra")).toBeInTheDocument();
  });

  it("puts the top-1 title and why_weak into the tooltip", () => {
    render(
      <ScriptCoverageBadge
        info={{
          sceneId: "scene_1",
          coverage: "weak",
          topTitle: "Morning coffee on a wooden desk",
          whyWeak: "Kho chưa có clip cho: barista, steam.",
          missingTerms: ["barista", "steam"],
        }}
      />,
    );
    const badge = screen.getByLabelText("Coverage: Weak");
    expect(badge).toHaveAttribute(
      "title",
      "Top-1: Morning coffee on a wooden desk — Kho chưa có clip cho: barista, steam.",
    );
  });
});

describe("coverage snapshot helpers", () => {
  it("derives why_weak + top-1 title from a SearchResult", () => {
    const withScene = coverageSnapshotFromResults([
      { ...makeSearchResult(), scene_id: "scene_1" } as SearchResult,
    ]);
    expect(withScene.results.scene_1).toMatchObject({
      coverage: "weak",
      topTitle: "Morning coffee on a wooden desk",
      whyWeak: "Kho chưa có clip cho: barista, steam.",
    });
  });

  it("backfills scene_id from script order for positional probe results", () => {
    const response: SearchBatchV2Response = {
      accepted: false,
      results: [makeSearchResult({ coverage: "missing", missing_terms: [] })],
    };
    const snapshot = coverageSnapshotFromProbe(response, ["scene_1", "scene_2"]);
    expect(snapshot.results.scene_1?.coverage).toBe("missing");
    expect(snapshot.results.scene_2).toBeUndefined();
  });

  it("maps reasons for good / missing / weak-without-terms", () => {
    expect(whyWeakForResult(makeSearchResult({ coverage: "good", missing_terms: [] }))).toBe("");
    expect(whyWeakForResult(makeSearchResult({ coverage: "missing", missing_terms: [] }))).toBe(
      "Kho không có clip nào đủ gần với cảnh này.",
    );
    expect(whyWeakForResult(makeSearchResult({ coverage: "weak", missing_terms: [] }))).toBe(
      "Kho chỉ có clip gần đúng, chưa thật sự khớp với cảnh này.",
    );
  });

  it("builds a snapshot from GET /footage/candidates", () => {
    const status: PrefetchStatusResponse = {
      project_id: "proj_1",
      script_version: 3,
      ready: true,
      total_scenes: 1,
      completed_scenes: 1,
      current_index_epoch: 2,
      results_index_epoch: 2,
      results: {
        scene_1: { ...makeSearchResult({ coverage: "good", missing_terms: [] }), scene_id: "scene_1" } as SearchResult,
      },
    };
    const snapshot = coverageSnapshotFromStatus(status);
    expect(snapshot.results.scene_1?.coverage).toBe("good");
  });

  it("mergeCoverage keeps probe-only scenes when candidates refetch later", () => {
    const probe: CoverageSnapshot = {
      results: {
        scene_1: { sceneId: "scene_1", coverage: "good", topTitle: null, whyWeak: "", missingTerms: [] },
      },
    };
    const candidates: CoverageSnapshot = {
      results: {
        scene_2: { sceneId: "scene_2", coverage: "missing", topTitle: null, whyWeak: "", missingTerms: [] },
      },
    };
    const merged = mergeCoverage(probe, candidates);
    expect(Object.keys(merged.results).sort()).toEqual(["scene_1", "scene_2"]);
    expect(merged.results.scene_1?.coverage).toBe("good");
  });
});

describe("ProbeCoverageButton — Kiểm tra độ phủ kho", () => {
  it('calls prefetch with profile="probe" and seeds the coverage cache', async () => {
    const user = userEvent.setup();
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const response: SearchBatchV2Response = {
      accepted: false,
      results: [{ ...makeSearchResult({ coverage: "good" }), scene_id: "scene_1" } as SearchResult],
    };
    prefetchSpy.mockResolvedValue(response);

    render(<ProbeCoverageButton projectId="proj_1" sceneIds={["scene_1"]} />, {
      wrapper: makeWrapper(client),
    });

    await user.click(screen.getByRole("button", { name: /Kiểm tra độ phủ kho/i }));

    await waitFor(() => expect(prefetchSpy).toHaveBeenCalledTimes(1));
    expect(prefetchSpy).toHaveBeenCalledWith("proj_1", "probe");

    await waitFor(() => {
      const cache = client.getQueryData<CoverageSnapshot>(coverageQueryKey("proj_1"));
      expect(cache?.results.scene_1?.coverage).toBe("good");
    });
  });

  it("shows an error message when the probe request fails", async () => {
    const user = userEvent.setup();
    const client = new QueryClient({
      defaultOptions: { mutations: { retry: false } },
    });
    prefetchSpy.mockRejectedValue(new Error("footage-service unavailable"));

    render(<ProbeCoverageButton projectId="proj_1" />, { wrapper: makeWrapper(client) });
    await user.click(screen.getByRole("button", { name: /Kiểm tra độ phủ kho/i }));

    expect(await screen.findByRole("alert")).toHaveTextContent("footage-service unavailable");
  });
});