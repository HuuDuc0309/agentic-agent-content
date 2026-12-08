import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { FootageDescriptorV2 } from "@/api/types";
import { DescriptorEditorForm } from "@/components/footage/DescriptorEditorForm";
import {
  CompletenessBar,
  LintAndCompletenessPanel,
} from "@/components/footage/LintAndCompletenessPanel";
import { TestQueryPanel } from "@/components/footage/TestQueryPanel";
import { makeDescriptor, makeItem, makeQuery } from "@/components/footage/testFixtures";

// Vitest runs without globals, so Testing Library cannot auto-register cleanup.
afterEach(() => {
  cleanup();
});

describe("footage lint + completeness helpers (TDD §4.10 / §4.11)", () => {
  it("flags abstract words, short visual and missing subject/action as warnings", async () => {
    const { computeCompleteness, lintDescriptor } = await import("@/lib/footageLint");
    const descriptor = makeDescriptor({
      canonical: {
        visual: "Beautiful desk",
        subjects: [],
        actions: [],
        setting: "",
        keywords: ["desk", "wood"],
      },
    });
    const report = lintDescriptor(descriptor);
    const codes = report.warnings.map((issue) => issue.code);
    expect(codes).toContain("VISUAL_LEN");
    expect(codes).toContain("ABSTRACT_WORDS");
    expect(codes).toContain("NO_SUBJECT_OR_ACTION");
    expect(report.valid).toBe(true);

    const completeness = computeCompleteness(descriptor);
    expect(completeness.score).toBe(15);
    expect(completeness.missing).toContain("canonical.visual");
  });

  it("caps completeness at 100 and awards every rubric bucket", async () => {
    const { computeCompleteness } = await import("@/lib/footageLint");
    const descriptor = makeDescriptor({ canonical_reviewed: true });
    expect(computeCompleteness(descriptor)).toEqual({ score: 100, missing: [] });

    const missingReview = makeDescriptor({ canonical_reviewed: false });
    expect(computeCompleteness(missingReview).score).toBe(85);
    expect(computeCompleteness(missingReview).missing).toEqual(["canonical_reviewed"]);
  });
});

describe("CompletenessBar", () => {
  it("renders an accessible progress bar with the score text", () => {
    render(<CompletenessBar score={72.6} />);
    const bar = screen.getByRole("progressbar", { name: "Điểm đầy đủ của descriptor" });
    expect(bar).toHaveAttribute("aria-valuenow", "73");
    expect(bar).toHaveAttribute("aria-valuemax", "100");
    expect(screen.getByText(/Completeness/)).toHaveTextContent("73/100");
  });

  it("warns below the 70 threshold", () => {
    render(<CompletenessBar score={42} />);
    expect(screen.getByText(/dưới ngưỡng 70/)).toBeInTheDocument();
  });
});

describe("LintAndCompletenessPanel", () => {
  it("shows live lint issues with their contract codes as the descriptor changes", () => {
    const descriptor = makeDescriptor({
      canonical: {
        visual: "Beautiful modern desk",
        subjects: [],
        actions: [],
        setting: "",
        keywords: ["desk", "wood"],
      },
    });
    render(<LintAndCompletenessPanel descriptor={descriptor} />);
    const list = screen.getByRole("list", { name: "Danh sách lỗi lint" });
    expect(within(list).getAllByText("ABSTRACT_WORDS").length).toBeGreaterThan(0);
    expect(within(list).getByText("NO_SUBJECT_OR_ACTION")).toBeInTheDocument();
    expect(screen.getByText(/Còn thiếu:/)).toBeInTheDocument();
  });

  it("reports a clean descriptor as fully complete", () => {
    render(<LintAndCompletenessPanel descriptor={makeDescriptor({ canonical_reviewed: true })} />);
    expect(screen.getAllByText("100/100").length).toBeGreaterThan(0);
    expect(screen.getByText(/Không có cảnh báo/)).toBeInTheDocument();
  });
});

describe("DescriptorEditorForm — canonical review toggle", () => {
  function Harness({
    initial,
    onChangeSpy,
  }: {
    initial: FootageDescriptorV2;
    onChangeSpy: (next: FootageDescriptorV2) => void;
  }) {
    const [descriptor, setDescriptor] = useState(initial);
    return (
      <DescriptorEditorForm
        item={makeItem()}
        descriptor={descriptor}
        loading={false}
        saving={false}
        error={null}
        notice={null}
        showCanonical
        onToggleCanonical={() => undefined}
        onChange={(next) => {
          onChangeSpy(next);
          setDescriptor(next);
        }}
        onSave={() => undefined}
        onSaveAndNext={() => undefined}
        onCanonicalize={() => undefined}
        canonicalizePending={false}
        onCopyPrevious={() => undefined}
        canCopyPrevious={false}
        rightSlot={<LintAndCompletenessPanel descriptor={descriptor} />}
      />
    );
  }

  it("sets canonical_reviewed=true when the operator ticks Đã duyệt", async () => {
    const user = userEvent.setup();
    const spies: FootageDescriptorV2[] = [];
    render(<Harness initial={makeDescriptor()} onChangeSpy={(next) => spies.push(next)} />);

    const toggle = screen.getByRole("checkbox", { name: "Đã duyệt canonical" });
    expect(toggle).not.toBeChecked();
    await user.click(toggle);

    expect(toggle).toBeChecked();
    expect(spies.at(-1)?.canonical_reviewed).toBe(true);
    // The toggle also feeds the live completeness panel (15 points).
    expect(screen.getAllByText(/100\s*\/\s*100/).length).toBeGreaterThan(0);
  });

  it("shows the canonical panel for Vietnamese originals and hides it on demand", () => {
    render(
      <DescriptorEditorForm
        item={makeItem()}
        descriptor={makeDescriptor()}
        loading={false}
        saving={false}
        error={null}
        notice={null}
        showCanonical
        onToggleCanonical={() => undefined}
        onChange={() => undefined}
        onSave={() => undefined}
        onSaveAndNext={() => undefined}
        onCanonicalize={() => undefined}
        canonicalizePending={false}
        onCopyPrevious={() => undefined}
        canCopyPrevious={false}
      />,
    );
    expect(screen.getByLabelText(/Canonical visual/)).toHaveValue(
      makeDescriptor().canonical.visual,
    );
    expect(screen.getByText(/Bắt buộc duyệt bản dịch/)).toBeInTheDocument();
  });

  it("saves and advances on Ctrl+Enter", async () => {
    const user = userEvent.setup();
    const onSaveAndNext = vi.fn();
    render(
      <DescriptorEditorForm
        item={makeItem()}
        descriptor={makeDescriptor()}
        loading={false}
        saving={false}
        error={null}
        notice={null}
        showCanonical
        onToggleCanonical={() => undefined}
        onChange={() => undefined}
        onSave={() => undefined}
        onSaveAndNext={onSaveAndNext}
        onCanonicalize={() => undefined}
        canonicalizePending={false}
        onCopyPrevious={() => undefined}
        canCopyPrevious={false}
      />,
    );
    await user.click(screen.getByLabelText(/Tiêu đề/));
    await user.keyboard("{Control>}{Enter}{/Control}");
    expect(onSaveAndNext).toHaveBeenCalled();
  });
});

describe("TestQueryPanel", () => {
  const result = {
    schema_version: "0.2" as const,
    request_id: "req_test_1",
    coverage: "good" as const,
    parsed_query: null,
    missing_terms: [],
    stages_run: ["normalize", "dense", "sparse_en", "rrf", "boost"],
    stages_skipped: { rerank_b: "disabled" },
    latency_ms: 812,
    index_epoch: 3,
    candidates: [
      {
        footage_id: "ft_1",
        footage: makeItem(),
        score: 0.91,
        verdict: "unverified" as const,
        reasons: ["dense match"],
        flags: [],
        breakdown: { dense_rank: 1, sparse_rank: 2, rrf: 0.71, boost: 0.2, final: 0.91 },
      },
    ],
  };

  it("displays stages_run, latency_ms and per-candidate score breakdown", async () => {
    const user = userEvent.setup();
    const onRun = vi.fn().mockResolvedValue(result);
    render(<TestQueryPanel onRun={onRun} defaultMode="free_text" initialText="plug charger" />);

    await user.click(screen.getByRole("button", { name: /Chạy test query/i }));

    expect(await screen.findByText(/req_test_1/)).toBeInTheDocument();
    expect(screen.getByText(/812 ms/)).toBeInTheDocument();
    expect(screen.getByText(/normalize/)).toBeInTheDocument();
    const breakdown = screen.getByRole("table", { name: /Điểm breakdown/i });
    expect(within(breakdown).getByText("dense_rank")).toBeInTheDocument();
    expect(within(breakdown).getByText("0.910")).toBeInTheDocument();
    expect(onRun).toHaveBeenCalledTimes(1);
    expect(onRun.mock.calls[0]?.[0]).toMatchObject({ mode: "free_text", text: "plug charger" });
  });
});

describe("structured query building", () => {
  it("builds a SceneVisualQueryV2 from the structured fields", async () => {
    const { buildStructuredQuery } = await import("@/components/footage/TestQueryPanel");
    const query = buildStructuredQuery({
      visual: "A hand plugs a charger into a smartphone on a wooden desk",
      keywords: ["charger", "desk"],
      shotType: "close_up",
      mood: "",
      profile: "manual",
    });
    expect(query.schema_version).toBe("0.2");
    expect(query.keywords).toEqual(["charger", "desk"]);
    expect(query.shot_type).toBe("close_up");
    expect(query.mood).toBeNull();
    expect(makeQuery().schema_version).toBe("0.2");
  });
});