import "@testing-library/jest-dom/vitest";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, describe, expect, it } from "vitest";
import type { SearchProfileV1 } from "@/api/types";
import {
  AVOID_DEFAULT_MAX,
  PREFERRED_TERMS_MAX,
  buildSearchProfile,
  emptySearchProfile,
  parseFootageHints,
  renderFootageQueryGuideMd,
} from "@/lib/searchProfile";
import { SearchProfileEditor } from "@/components/topics/SearchProfileEditor";

afterEach(() => {
  cleanup();
});

describe("searchProfile helpers (TDD §4.6 / §11.4)", () => {
  it("moves a v0.1 free-form footage_hints dict into legacy_hints", () => {
    const raw = { style: "fast cuts", tone: "energetic" };
    const parsed = parseFootageHints(raw);

    expect(parsed.structured).toBe(false);
    expect(parsed.legacyHints).toEqual(raw);
    expect(parsed.profile).toEqual(emptySearchProfile());
    expect(parsed.profile.preferred_terms).toEqual([]);
  });

  it("keeps unknown keys in legacy_hints while cleaning SearchProfileV1 fields", () => {
    const parsed = parseFootageHints({
      schema_version: "0.2",
      preferred_terms: ["Close-up", "close-up", " natural light "],
      avoid_default: ["logo"],
      boost_topic_tags: [],
      default_shot_types: ["close_up", "not-a-shot"],
      facet_keys: ["product"],
      orientation_mode: "strict",
      legacy_hints: { style: "fast cuts" },
      custom_key: "keep me",
    });

    expect(parsed.structured).toBe(true);
    expect(parsed.profile.preferred_terms).toEqual(["Close-up", "natural light"]);
    expect(parsed.profile.default_shot_types).toEqual(["close_up"]);
    expect(parsed.profile.orientation_mode).toBe("strict");
    expect(parsed.legacyHints).toEqual({ style: "fast cuts", custom_key: "keep me" });
    expect(Object.keys(parsed.profile)).not.toContain("custom_key");
  });

  it("buildSearchProfile trims, dedupes, caps lists and preserves legacy_hints", () => {
    const profile: SearchProfileV1 = {
      ...emptySearchProfile(),
      preferred_terms: Array.from(
        { length: PREFERRED_TERMS_MAX + 5 },
        (_, index) => ` term-${index} `,
      ),
      avoid_default: ["blurry", " Blurry ", "logo"],
    };

    const built = buildSearchProfile(profile, { style: "fast cuts" });

    expect(built.preferred_terms).toHaveLength(PREFERRED_TERMS_MAX);
    expect(built.preferred_terms[0]).toBe("term-0");
    expect(built.avoid_default).toEqual(["blurry", "logo"]);
    expect(built.avoid_default.length).toBeLessThanOrEqual(AVOID_DEFAULT_MAX);
    expect(built.legacy_hints).toEqual({ style: "fast cuts" });
    expect(built.schema_version).toBe("0.2");
  });
});

describe("renderFootageQueryGuideMd", () => {
  it("renders SearchProfileV1 fields and strict orientation into the skill preview", () => {
    const profile: SearchProfileV1 = {
      ...emptySearchProfile(),
      preferred_terms: ["close-up", "wooden desk"],
      avoid_default: ["competitor logo"],
      default_shot_types: ["close_up"],
      orientation_mode: "strict",
    };

    const md = renderFootageQueryGuideMd({
      topicName: "Review công nghệ",
      topicVersion: 3,
      profile,
      legacyHints: { style: "fast cuts" },
    });

    expect(md).toContain("Topic: **Review công nghệ** (v3)");
    expect(md).toContain("`preferred_terms`: close-up, wooden desk");
    expect(md).toContain("`avoid_default`: competitor logo");
    expect(md).toContain("`default_shot_types`: close_up");
    expect(md).toContain("`orientation_mode`: strict");
    expect(md).toContain("chỉ nhận clip đúng hướng (strict)");
    expect(md).toContain("Close-up shot showing close-up in real use");
    expect(md).toContain('"style": "fast cuts"');
  });

  it("falls back to prefer mode and placeholder text for an empty profile", () => {
    const md = renderFootageQueryGuideMd({
      topicName: "",
      topicVersion: null,
      profile: emptySearchProfile(),
    });

    expect(md).toContain("Topic: **Topic chưa đặt tên**");
    expect(md).toContain("`preferred_terms`: (chưa cấu hình)");
    expect(md).toContain("ưu tiên đúng hướng nhưng vẫn nhận clip gần đúng (prefer)");
    expect(md).not.toContain("## 8. Legacy hints");
  });
});

function EditorHarness({ onChange }: { onChange?: (next: SearchProfileV1) => void }) {
  const [profile, setProfile] = useState<SearchProfileV1>(emptySearchProfile());
  return (
    <SearchProfileEditor
      profile={profile}
      legacyHints={{ style: "fast cuts" }}
      topicName="Review công nghệ"
      topicVersion={2}
      onChange={(next) => {
        setProfile(next);
        onChange?.(next);
      }}
    />
  );
}

describe("SearchProfileEditor", () => {
  it("renders every SearchProfileV1 control and the legacy hints panel", () => {
    render(<EditorHarness />);

    expect(screen.getByTestId("search-profile-editor")).toBeInTheDocument();
    expect(screen.getByLabelText("Preferred terms")).toBeInTheDocument();
    expect(screen.getByLabelText("Avoid by default")).toBeInTheDocument();
    expect(screen.getByLabelText("Boost topic tags")).toBeInTheDocument();
    expect(screen.getByLabelText("Facet keys")).toBeInTheDocument();
    expect(screen.getByLabelText("Orientation mode")).toBeInTheDocument();
    expect(screen.getByLabelText("Shot type Close-up")).toBeInTheDocument();
    expect(screen.getByTestId("legacy-hints-panel")).toHaveTextContent("style");
    expect(screen.getByText("Profile mặc định")).toBeInTheDocument();
  });

  it("updates preferred_terms and shot types, then reflects them in the live preview", async () => {
    const user = userEvent.setup();
    render(<EditorHarness />);

    const preferred = screen.getByLabelText("Preferred terms");
    await user.type(preferred, "close-up{Enter}");
    await user.click(screen.getByLabelText("Shot type Close-up"));

    expect(screen.getByText("Profile đã cấu hình")).toBeInTheDocument();
    const preview = screen.getByLabelText("Xem trước SKILL.md");
    expect(preview).toHaveTextContent("`preferred_terms`: close-up");
    expect(preview).toHaveTextContent("`default_shot_types`: close_up");
    expect(preview).toHaveTextContent("Close-up shot showing close-up in real use");
  });

  it("updates avoid_default and orientation_mode in the preview", async () => {
    const user = userEvent.setup();
    render(<EditorHarness />);

    await user.type(screen.getByLabelText("Avoid by default"), "competitor logo{Enter}");
    await user.selectOptions(screen.getByLabelText("Orientation mode"), "strict");

    const preview = screen.getByLabelText("Xem trước SKILL.md");
    expect(preview).toHaveTextContent("`avoid_default`: competitor logo");
    expect(preview).toHaveTextContent("`orientation_mode`: strict");
    expect(preview).toHaveTextContent("chỉ nhận clip đúng hướng (strict)");
  });
});