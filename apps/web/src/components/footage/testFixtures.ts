/**
 * Shared fixture + test helpers for Footage Library v2 component tests.
 */
import "@testing-library/jest-dom/vitest";
import type { FootageDescriptorV2, FootageItemDTO, SceneVisualQueryV2 } from "@/api/types";
import { emptyDescriptor } from "@/lib/footageLint";

export function makeDescriptor(overrides: Partial<FootageDescriptorV2> = {}): FootageDescriptorV2 {
  return emptyDescriptor({
    canonical: {
      visual: "Close-up of a hand plugging a charging cable into a smartphone on a wooden desk",
      subjects: ["hand", "smartphone"],
      actions: ["plugging in"],
      setting: "wooden desk",
      keywords: ["charging", "battery", "smartphone"],
    },
    original: {
      lang: "vi",
      title: "Cắm sạc điện thoại",
      visual: "Cận cảnh tay cắm cáp sạc vào điện thoại trên bàn gỗ",
      summary: "Cắm sạc điện thoại",
      keywords: ["sạc", "điện thoại"],
    },
    shot_type: "close_up",
    mood: "calm",
    canonical_source: "auto_translated",
    canonical_reviewed: false,
    ...overrides,
  });
}

export function makeItem(overrides: Partial<FootageItemDTO> = {}): FootageItemDTO {
  return {
    id: "ft_1",
    status: "ready",
    raw_key: "raw/ft_1.mp4",
    proxy_key: "proxy/ft_1.mp4",
    thumbnail_key: "thumb/ft_1.jpg",
    proxy_url: "http://minio/proxy/ft_1.mp4",
    thumbnail_url: "http://minio/thumb/ft_1.jpg",
    duration_s: 6.4,
    width: 1080,
    height: 1920,
    orientation: "vertical",
    source: "library",
    metadata: {
      schema_version: "0.1",
      title: "Cắm sạc điện thoại",
      description: "Cận cảnh tay cắm cáp sạc vào điện thoại trên bàn gỗ",
      summary: "Cắm sạc",
      tags: ["sạc", "điện thoại"],
      ext: {},
    },
    descriptor: makeDescriptor(),
    index_status: "indexed",
    needs_review: false,
    metadata_suspect: false,
    completeness: 90,
    usage_count: 0,
    is_active: true,
    created_at: "2026-12-08T10:00:00Z",
    ...overrides,
  };
}

export function makeQuery(overrides: Partial<SceneVisualQueryV2> = {}): SceneVisualQueryV2 {
  return {
    schema_version: "0.2",
    visual: "Close-up of a hand plugging a charger into a smartphone on a wooden desk",
    alt_visuals: [],
    subjects: ["hand", "smartphone"],
    actions: ["plugging in"],
    setting: "wooden desk",
    keywords: ["charger", "smartphone"],
    shot_type: null,
    mood: null,
    must_have: [],
    avoid: [],
    min_duration_s: null,
    orientation: null,
    ...overrides,
  };
}