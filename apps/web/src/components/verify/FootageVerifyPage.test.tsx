import "@testing-library/jest-dom/vitest";
import { cleanup, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { SearchFilters, SearchResult, SceneVisualQueryV2 } from "@/api/types";
import { makeItem, makeQuery } from "@/components/footage/testFixtures";
import { CandidateCard, candidateNeedsWarning, defaultTrim } from "@/components/verify/CandidateCard";
import { emptyFilters } from "@/components/verify/ChipFilterPanel";
import { CoverageStatusBadge, coverageMeta, whyWeak } from "@/components/verify/CoverageStatusBadge";
import {
  ManualSearchPanel,
  type ManualSearchInput,
} from "@/components/verify/ManualSearchPanel";
import { ParsedQueryEditor } from "@/components/verify/ParsedQueryEditor";

afterEach(() => {
  cleanup();
});

function makeResult(overrides: Partial<SearchResult> = {}): SearchResult {
  return {
    schema_version: "0.2",
    request_id: "req_verify_1",
    coverage: "good",
    candidates: [
      {
        footage_id: "ft_1",
        footage: makeItem(),
        segment: null,
        score: 0.91,
        verdict: "match",
        reasons: ["dense match", "same subject"],
        flags: [],
        breakdown: { final: 0.91 },
      },
    ],
    parsed_query: makeQuery(),
    missing_terms: [],
    stages_run: ["normalize", "dense", "sparse_en", "rrf"],
    stages_skipped: {},
    latency_ms: 640,
    index_epoch: 7,
    ...overrides,
  };
}

describe("coverage badge labels (TDD §11.2)", () => {
  it("always renders an explicit text label, never colour only", () => {
    expect(coverageMeta("good").label).toMatch(/Good/);
    expect(coverageMeta("weak").label).toMatch(/Weak/);
    expect(coverageMeta("missing").label).toMatch(/Missing/);
  });

  it("renders the badge text for all three coverage levels", () => {
    const { rerender } = render(<CoverageStatusBadge coverage="good" topTitle="Cắm sạc" />);
    expect(screen.getByText(/Good/)).toBeInTheDocument();
    rerender(<CoverageStatusBadge coverage="weak" topTitle="Cắm sạc" whyWeakText="Kho hơi lệch" />);
    expect(screen.getByText(/Weak/)).toBeInTheDocument();
    expect(screen.getByLabelText("Coverage weak")).toHaveAttribute(
      "title",
      "Kho chỉ có clip gần đúng • Top-1: Cắm sạc • Kho hơi lệch",
    );
    rerender(<CoverageStatusBadge coverage="missing" />);
    expect(screen.getByText(/Missing/)).toBeInTheDocument();
  });

  it("explains why a scene is weak from missing_terms", () => {
    expect(whyWeak("weak", ["outdoor", "rain"])).toBe("Kho chưa có clip cho: outdoor, rain.");
    expect(whyWeak("missing", [])).toBe("Kho không có clip nào đủ gần với cảnh này.");
    expect(whyWeak("good", ["x"])).toBe("");
  });
});

describe("ParsedQueryEditor — Query đã hiểu panel (TDD §9.2)", () => {
  const parsed = makeQuery({ visual: "Close-up of a hand plugging a charger into a phone" });

  it("shows parsed_query chips and reruns the edited structured query", async () => {
    const user = userEvent.setup();
    const onRerun = vi.fn();
    render(<ParsedQueryEditor parsedQuery={parsed} onRerun={onRerun} />);

    expect(screen.getByLabelText("Query đã hiểu")).toBeInTheDocument();
    expect(screen.getByLabelText(/visual/)).toHaveValue(parsed.visual);
    expect(screen.getByText("hand")).toBeInTheDocument();
    expect(screen.getByText("smartphone")).toBeInTheDocument();

    // Edit the visual, then rerun: onRerun receives the edited v0.2 query.
    const visual = screen.getByLabelText(/visual/);
    await user.clear(visual);
    await user.type(visual, "Wide shot of a person charging a phone at a bright desk");
    await user.click(screen.getByRole("button", { name: /Chạy lại query đã hiểu/i }));

    expect(onRerun).toHaveBeenCalledTimes(1);
    const sent = onRerun.mock.calls[0]?.[0] as SceneVisualQueryV2;
    expect(sent.schema_version).toBe("0.2");
    expect(sent.visual).toBe("Wide shot of a person charging a phone at a bright desk");
    expect(sent.subjects).toEqual(parsed.subjects);
  });

  it("adds a must_have chip and keeps avoid unchanged on rerun", async () => {
    const user = userEvent.setup();
    const onRerun = vi.fn();
    render(
      <ParsedQueryEditor
        parsedQuery={makeQuery({ must_have: [], avoid: ["logo"] })}
        onRerun={onRerun}
      />,
    );

    await user.click(screen.getByLabelText(/parsed must_have/));
    await user.keyboard("charger{Enter}");
    await user.click(screen.getByRole("button", { name: /Chạy lại query đã hiểu/i }));

    const sent = onRerun.mock.calls[0]?.[0] as SceneVisualQueryV2;
    expect(sent.must_have).toEqual(["charger"]);
    expect(sent.avoid).toEqual(["logo"]);
  });

  it("disables rerun while a structured rerun is pending", () => {
    render(<ParsedQueryEditor parsedQuery={parsed} onRerun={() => undefined} pending />);
    expect(screen.getByRole("button", { name: /Chạy lại query đã hiểu/i })).toBeDisabled();
  });
});

describe("ManualSearchPanel — Smart toggle", () => {
  function Harness({ initialSmart = true }: { initialSmart?: boolean }) {
    const [smart, setSmart] = useState(initialSmart);
    const [filters, setFilters] = useState<SearchFilters>(emptyFilters());
    const [visual, setVisual] = useState("người cắm sạc điện thoại");
    const [keywords, setKeywords] = useState<string[]>(["sạc"]);
    const [searches, setSearches] = useState<ManualSearchInput[]>([]);
    return (
      <>
        <ManualSearchPanel
          sceneId="sc_1"
          visual={visual}
          keywords={keywords}
          filters={filters}
          smart={smart}
          topK={6}
          onSmartChange={setSmart}
          onFiltersChange={setFilters}
          onTopKChange={() => undefined}
          onVisualChange={setVisual}
          onKeywordsChange={setKeywords}
          onSearch={(input) => setSearches((prev) => [...prev, input])}
          searchPending={false}
          rawPending={false}
          result={makeResult()}
          onRerunStructured={() => undefined}
          rerunPending={false}
        />
        <button type="button" onClick={() => undefined}>
          noop
        </button>
        <output data-testid="searches">{JSON.stringify(searches)}</output>
      </>
    );
  }

  it("is ON by default and sends smart=true when searching", async () => {
    const user = userEvent.setup();
    render(<Harness />);
    const toggle = screen.getByRole("switch", { name: "Công tắc Smart" });
    expect(toggle).toHaveAttribute("aria-checked", "true");

    await user.click(screen.getByRole("button", { name: "Tìm thủ công cho scene" }));
    const calls = JSON.parse(screen.getByTestId("searches").textContent ?? "[]");
    expect(calls).toHaveLength(1);
    expect(calls[0].smart).toBe(true);
    expect(calls[0].visual).toBe("người cắm sạc điện thoại");
  });

  it("turns OFF and sends smart=false with the current text", async () => {
    const user = userEvent.setup();
    render(<Harness />);
    const toggle = screen.getByRole("switch", { name: "Công tắc Smart" });
    await user.click(toggle);

    expect(toggle).toHaveAttribute("aria-checked", "false");
    expect(screen.getByText(/chỉ sparse từ khóa, tìm sau 800ms/)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Tìm thủ công cho scene" }));
    const calls = JSON.parse(screen.getByTestId("searches").textContent ?? "[]");
    expect(calls[0].smart).toBe(false);
    expect(calls[0].level).toBe("simple");
  });

  it("runs the manual search when Enter is pressed in the simple visual box", async () => {
    const user = userEvent.setup();
    render(<Harness />);
    const visual = screen.getByLabelText(/visual \(mô tả cảnh\)/);
    await user.click(visual);
    await user.keyboard("{Enter}");

    const calls = JSON.parse(screen.getByTestId("searches").textContent ?? "[]");
    expect(calls).toHaveLength(1);
    expect(calls[0]).toMatchObject({ level: "simple", visual: "người cắm sạc điện thoại" });
  });

  it("switches to the advanced tab and includes every SceneVisualQueryV2 field", async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await user.click(screen.getByRole("button", { name: "Nâng cao" }));

    expect(screen.getByLabelText(/alt_visuals/)).toBeInTheDocument();
    expect(screen.getAllByLabelText("subjects").length).toBeGreaterThan(0);
    expect(screen.getAllByLabelText("actions").length).toBeGreaterThan(0);
    expect(screen.getByLabelText(/^setting/)).toBeInTheDocument();
    expect(screen.getAllByLabelText("must_have").length).toBeGreaterThan(0);
    expect(screen.getAllByLabelText("avoid").length).toBeGreaterThan(0);

    await user.click(screen.getByRole("button", { name: "Tìm thủ công cho scene" }));
    const calls = JSON.parse(screen.getByTestId("searches").textContent ?? "[]");
    expect(calls[0].level).toBe("advanced");
    expect(calls[0].queryOverride?.schema_version).toBe("0.2");
  });
});

describe("CandidateCard (TDD §9.2)", () => {
  const candidate = makeResult().candidates[0]!;

  it("shows verdict, reasons and flag labels, then defaults the trim window", () => {
    render(
      <MemoryRouter>
      <CandidateCard
        candidate={{ ...candidate, flags: ["needs_review", "too_short"] }}
        rank={1}
        targetDurationS={5}
        selected={false}
        selectPending={false}
        onSelect={() => undefined}
        onReject={() => undefined}
        onMoreLikeThis={() => undefined}
      />
      </MemoryRouter>,
    );

    expect(screen.getByText("Khớp")).toBeInTheDocument();
    expect(screen.getByText(/dense match/)).toBeInTheDocument();
    const flags = screen.getByRole("list", { name: "Cờ cảnh báo của clip" });
    expect(within(flags).getByText("Cần rà soát metadata")).toBeInTheDocument();
    expect(within(flags).getByText("Quá ngắn")).toBeInTheDocument();
    expect(screen.getByLabelText("in_s cho Cắm sạc điện thoại")).toHaveValue(0);
    expect(screen.getByLabelText("out_s cho Cắm sạc điện thoại")).toHaveValue(5);
    expect(screen.getByLabelText("Thanh chọn out_s cho Cắm sạc điện thoại")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Mở Cắm sạc điện thoại ở Library/ })).toHaveAttribute(
      "href",
      "/footage",
    );
  });

  it("emits the edited trim when Chọn is pressed", async () => {
    const user = userEvent.setup();
    const onSelect = vi.fn();
    render(
      <MemoryRouter>
      <CandidateCard
        candidate={candidate}
        rank={2}
        targetDurationS={4}
        selected={false}
        selectPending={false}
        onSelect={onSelect}
        onReject={() => undefined}
        onMoreLikeThis={() => undefined}
      />
      </MemoryRouter>,
    );

    const outInput = screen.getByLabelText("out_s cho Cắm sạc điện thoại");
    await user.clear(outInput);
    await user.type(outInput, "3.5");
    await user.click(screen.getByRole("button", { name: "Chọn Cắm sạc điện thoại" }));

    expect(onSelect).toHaveBeenCalledTimes(1);
    expect(onSelect.mock.calls[0]?.[1]).toEqual({ in_s: 0, out_s: 3.5 });
  });

  it("flags weak/needs_review/too_short candidates for the approve warning", () => {
    expect(candidateNeedsWarning(candidate)).toBe(false);
    expect(candidateNeedsWarning({ ...candidate, verdict: "partial" })).toBe(true);
    expect(candidateNeedsWarning({ ...candidate, flags: ["needs_review"] })).toBe(true);
    expect(candidateNeedsWarning({ ...candidate, flags: ["too_short"] })).toBe(true);
    expect(defaultTrim({ ...candidate, segment: [1.2, 4.8] }, 5)).toEqual({ in_s: 1.2, out_s: 4.8 });
    expect(defaultTrim({ ...candidate, footage: makeItem({ duration_s: 2 }) }, 9)).toEqual({
      in_s: 0,
      out_s: 2,
    });
  });
});