# MVP 2 Master Contract Specification (v0.2)

> **Trạng thái:** LOCKED v0.2.0 — Single Source of Truth cho toàn bộ đội ngũ Multi-Agent thực hiện MVP 2.
> Mở rộng tương thích ngược trên nền `docs/contracts/MVP-1-CONTRACT.md` (`schema_version` `"0.1"` vẫn được nhận suốt MVP 2).
> Mọi thay đổi trong tài liệu này hoặc `packages/contracts/` chỉ được thực hiện bởi **Team Lead / Architect**.

---

## 0. Quyết định kiến trúc đã chốt cho MVP 2

Các điểm dưới đây đã được chốt dứt điểm trước Phase 0, làm ràng buộc cứng cho mọi service agent:

1. **D1 (Kho clip dùng chung):** Kho footage dùng chung giữa mọi topic; `topic_tags` chỉ dùng để boost mềm hoặc lọc chip trên UI.
2. **D4 & D5 (`inference-service` qua API ngoài):** Vẫn dựng `services/inference-service` (FastAPI, mạng nội bộ Docker, **không publish port ra host**). Bên trong gọi OpenAI-compatible embedding API `POST {EMBEDDING_PROVIDER_BASE_URL}/v1/embeddings` với model `gemini/gemini-embedding-001` và `dimensions=1024`. Rerank A (`/rerank`) chưa nối model thật ở MVP 2 — giữ interface `RerankProvider` + cờ `ENABLE_RERANK_A=false`. Sau này chuyển model local hoặc gắn reranker chỉ sửa `inference-service`.
3. **LLM cho `footage-service`:** Dùng `anthropic.AsyncAnthropic` gọi `/v1/messages` tại `ANTHROPIC_BASE_URL`, mặc định `LLM_FAST_MODEL=high` (canonicalize, Normalizer) và `LLM_STRONG_MODEL=high` (Rerank B). `agent-service` cũng dùng `CLAUDE_MODEL=high`.
4. **Vision / VLM & Keyframes (BỎ khỏi MVP 2):** Không triển khai `ENABLE_VLM_SUGGEST`, không triển khai Tầng 9 `Visual verify`, và **không trích xuất keyframe** trong `media-worker` (không tạo bảng `footage.keyframes`, giữ `thumb.jpg` + `proxy.mp4` như MVP 1). Metadata được user nhập tay (nếu tiếng Việt, text LLM dịch nháp `canonical` EN để user duyệt).
5. **Routing cho `agent-service`:** `agent-service` **chỉ gọi `core-api`**, không gọi thẳng `footage-service`. `core-api` mở 2 route nội bộ `/internal/footage/vocabulary` và `/internal/footage/search_batch` proxy sang `footage-service`.
6. **Tìm tay 2 nhịp (`free_text`):** `SearchRequest` hỗ trợ `fast_raw: bool = False`. Frontend gửi song song 2 REST request (với `AbortController`): request 1 (`fast_raw=true`, bỏ qua LLM Normalizer & Rerank B, trả ≤ 0.8s); request 2 (`fast_raw=false`, chạy full `profile="manual"` ≤ 4s).
7. **Bảo mật:** Tuyệt đối không hard-code hoặc commit API key thật vào git.

---

## 1. Cấu trúc dữ liệu dùng chung (`packages/contracts`)

### 1.1 Enums & Literals mới (`contracts.enums`)

```python
class ShotType(StrEnum):
    EXTREME_CLOSE_UP = "extreme_close_up"
    CLOSE_UP = "close_up"
    MEDIUM = "medium"
    WIDE = "wide"
    AERIAL = "aerial"
    POV = "pov"
    SCREEN_CAPTURE = "screen_capture"
    UNKNOWN = "unknown"

class MoodType(StrEnum):
    CALM = "calm"
    ENERGETIC = "energetic"
    WARM = "warm"
    SERIOUS = "serious"
    PLAYFUL = "playful"
    DRAMATIC = "dramatic"
    NEUTRAL = "neutral"
    UNKNOWN = "unknown"

class IndexStatus(StrEnum):
    NONE = "none"
    PENDING = "pending"
    INDEXED = "indexed"
    STALE = "stale"
    FAILED = "failed"

class CoverageLevel(StrEnum):
    GOOD = "good"
    WEAK = "weak"
    MISSING = "missing"

class VerdictType(StrEnum):
    MATCH = "match"
    PARTIAL = "partial"
    MISMATCH = "mismatch"
    UNVERIFIED = "unverified"

Lang = Literal["vi", "en"]
```

*(Lưu ý: giữ nguyên `SelectionSource = library | mock | ai_gen`; ở `SearchFilters.source` dùng `Literal["library", "ai_generated", "upload"]` khớp DB/TDD).*

### 1.2 Contracts nghiệp vụ v0.2 (`contracts.models`)

- **C4 v0.2 — `FootageDescriptorV2` (`schema_version: Literal["0.2"] = "0.2"`):**
  - `CanonicalText`: `visual` (15..600 chars), `subjects: list[str]` (max 8), `actions: list[str]` (max 8), `setting` (max 120), `keywords: list[str]` (2..15 items).
  - `OriginalText`: `lang: Lang`, `title` (2..200), `visual: str = ""`, `summary` (max 600), `keywords: list[str]` (max 15).
  - `SegmentOverride`: `segment_id`, `start_s >= 0`, `end_s > start_s`, `visual_override = ""`, `keywords_extra: list[str]` *(chừa sẵn schema cho Phase 4, chưa index ở MVP 2)*.
  - `FootageDescriptorV2`: `schema_version = "0.2"`, `canonical: CanonicalText`, `original: OriginalText`, `shot_type: ShotType = UNKNOWN`, `mood: MoodType = UNKNOWN`, `on_screen_text: str = ""`, `topic_tags: list[str]` (max 10), `facets: dict[str, list[str]]`, `canonical_source: Literal["user", "auto_translated", "vlm_suggested"] = "user"`, `canonical_reviewed: bool = False`, `segments: list[SegmentOverride] = []`.
- **C5 v0.2 — `SceneVisualQueryV2` (`schema_version: Literal["0.2"] = "0.2"`):**
  - `visual` (10..400 chars, tiếng Anh, 8–40 từ khi lint), `alt_visuals: list[str]` (max 2), `subjects` (max 5), `actions` (max 5), `setting: str = ""`, `keywords` (max 8), `shot_type: ShotType | None = None`, `mood: MoodType | None = None`, `must_have: list[str]` (max 3), `avoid: list[str]` (max 5), `min_duration_s: float | None = None`, `orientation: Orientation | None = None`.
- **C3 v0.2 — `SceneItem` & `ScriptDocument`:**
  - `SceneItem.footage_query: SceneVisualQueryV2 | FootageQueryV0` (chấp nhận cả 0.1 và 0.2; mới tạo ghi 0.2).
  - `ScriptDocument.schema_version: Literal["0.1", "0.2"] = "0.2"`.
- **C2 v0.2 — `SearchProfileV1` (`schema_version: Literal["0.2"] = "0.2"`):**
  - `preferred_terms: list[str]` (max 40), `avoid_default: list[str]` (max 10), `boost_topic_tags: list[str]` (max 10), `default_shot_types: list[ShotType]`, `facet_keys: list[str]` (max 6), `orientation_mode: Literal["prefer", "strict"] = "prefer"`, `legacy_hints: dict[str, Any] = {}`.
  - `TopicConfig.footage_hints: SearchProfileV1 | dict[str, Any] = {}` kèm helper `parse_search_profile(topic_config) -> SearchProfileV1`.

### 1.3 Search, Feedback, Vocabulary & Reindex DTOs (`contracts.api`)

- `SearchContext`: `project_id?`, `scene_id?`, `topic_id?`, `narration: str = ""`, `est_duration_s: float | None = None`, `aspect_ratio: Literal["9:16", "16:9", "1:1"] | None = None`.
- `SearchFilters`: `orientation?`, `orientation_strict: bool = False`, `min_duration_s?`, `allow_short: bool = False`, `shot_types: list[ShotType]`, `moods: list[MoodType]`, `topic_tags: list[str]`, `facets: dict[str, list[str]]`, `source: list[Literal["library", "ai_generated", "upload"]]`, `exclude_footage_ids: list[str]`, `restrict_to_footage_ids: list[str] | None = None` *(phục vụ eval snapshot)*, `needs_review?`, `metadata_suspect?`.
- `SearchRequest`:
  - `schema_version: Literal["0.2"] = "0.2"`
  - `mode: Literal["structured", "free_text", "more_like_this", "browse"]`
  - `query: SceneVisualQueryV2 | None = None`
  - `text: str | None = None`
  - `seed_footage_id: str | None = None`
  - `context: SearchContext = SearchContext()`
  - `filters: SearchFilters = SearchFilters()`
  - `profile: Literal["probe", "verify", "manual"] = "verify"`
  - `top_k: int = 5` (`1..20`)
  - `explain: bool = True`
  - `fast_raw: bool = False` *(khi `True` + `free_text`: bỏ Normalizer & Rerank B, chạy raw dense + sparse gốc)*
  - `smart: bool = True` *(khi `False`: chỉ chạy sparse EN + sparse gốc, tắt vector & LLM)*
- `Candidate`: `footage_id`, `footage: FootageItemDTO | None = None` *(giúp UI Verify hiển thị ngay)*, `segment: tuple[float, float] | None = None`, `score: float`, `verdict: VerdictType = UNVERIFIED`, `reasons: list[str]`, `flags: list[str]`, `breakdown: dict[str, float]`.
- `SearchResult`: `schema_version = "0.2"`, `request_id`, `coverage: CoverageLevel`, `candidates: list[Candidate]`, `parsed_query: SceneVisualQueryV2 | None = None`, `missing_terms: list[str]`, `stages_run: list[str]`, `stages_skipped: dict[str, str]`, `latency_ms: int`, `index_epoch: int = 0`.
- `SearchBatchV2Request`: `requests: list[SearchRequest]`, `assign: bool = True`, `async_prefetch: bool = False`, `project_id: str | None = None`, `script_version: int | None = None`.
- `SearchBatchV2Response`: `results: list[SearchResult]`, `accepted: bool = False` *(khi `202` async prefetch)*.
- `SearchFeedback`: `request_id`, `project_id?`, `scene_id?`, `feedback_type: Literal["top1_pick", "non_top1_pick", "manual_pick", "marked_irrelevant", "marked_missing"]`, `mode: Literal["structured", "free_text", "more_like_this", "browse"]`, `chosen_footage_id?`, `rank_of_chosen?`, `rejected_footage_ids: list[str]`, `raw_text?`.
- `FootageVocabulary`: `vocab_version: str`, `clip_count: int`, `subjects: list[tuple[str, int]]`, `settings: list[tuple[str, int]]`, `keywords: list[tuple[str, int]]`, `shot_types: dict[str, int]`, `moods: dict[str, int]`, `topic_tags: list[tuple[str, int]]`.
- `ProbeSceneResult`: `scene_id`, `coverage: CoverageLevel`, `top_score: float`, `top_titles: list[str]`, `why_weak: str`, `missing_terms: list[str]`, `query_errors: list[dict[str, Any]]`.
- `ReindexScope`: `scope: Literal["stale", "all", "ids"]`, `footage_ids: list[str] = []`.
- `ReindexRunDTO`: `run_id`, `scope: dict[str, Any]`, `total: int`, `done: int`, `failed: int`, `started_at`, `finished_at: datetime | None`.
- `FootageItemDTO` (mở rộng tương thích ngược): giữ nguyên tất cả field MVP 1 (`metadata: FootageMetadataV0` luôn có giá trị), thêm optional/default fields: `descriptor: FootageDescriptorV2 | None = None`, `index_status: IndexStatus = IndexStatus.NONE`, `needs_review: bool = False`, `metadata_suspect: bool = False`, `completeness: int | None = None`, `usage_count: int = 0`.
- `SceneSelectionRequest` & `SceneFootageDTO` (mở rộng tương thích ngược): thêm optional `selected_rank: int | None = None`, `selection_via: Literal["structured", "free_text", "more_like_this", "browse", "mock"] | None = None`, `search_request_id: str | None = None`, `search_snapshot: dict[str, Any] | None = None`.
- `PrefetchStatusResponse`: `project_id`, `script_version`, `ready: bool`, `total_scenes: int`, `completed_scenes: int`, `current_index_epoch: int`, `results_index_epoch: int | None`, `results: dict[str, SearchResult]`.

### 1.4 Inference Service DTOs (`contracts.api`)

- `EmbedRequest`: `texts: list[str]` (1..64), `kind: Literal["query", "passage"]`, `model: str | None = None`, `dimensions: int | None = None`.
- `EmbedResponse`: `vectors: list[list[float]]`, `model: str`, `dim: int`, `usage_tokens: int = 0`.
- `RerankRequest`: `query: str`, `documents: list[str]`, `model: str | None = None`.
- `RerankResponse`: `scores: list[float]`, `model: str`.

### 1.5 Shared Port & Pure Utilities (`contracts.ports`, `contracts.footage_utils`)

- **`FootageEnginePort`:**
  - `upsert_descriptor(footage_id: str, d: FootageDescriptorV2) -> IndexStatus`
  - `search(req: SearchRequest) -> SearchResult`
  - `search_batch(reqs: list[SearchRequest], *, assign: bool = True) -> list[SearchResult]`
  - `similar(footage_id: str, filters: SearchFilters, top_k: int = 8) -> SearchResult`
  - `vocabulary(limit_per_group: int = 30) -> FootageVocabulary`
  - `record_feedback(fb: SearchFeedback) -> None`
  - `reindex(scope: ReindexScope) -> ReindexRunDTO`
- **`render_embedding_text(visual, subjects, actions, setting, variant="natural") -> str`** — dùng chung tuyệt đối cho cả clip và query.
- **`validate_footage_query(query: SceneVisualQueryV2 | dict, *, strict_lang: bool = True)`** & **`lint_descriptor(d: FootageDescriptorV2)`** — dùng chung bảng mã lỗi/cảnh báo (`ENUM`, `VISUAL_LEN`, `NOT_ENGLISH`, `DIALOGUE_IN_VISUAL`, `LIMIT_EXCEEDED`, `ABSTRACT_WORDS`, `NO_SUBJECT_OR_ACTION`, `MULTI_SCENE_VISUAL`, `NORMALIZED`).
- **`compute_completeness(d: FootageDescriptorV2) -> tuple[int, list[str]]`** (thang 100 điểm theo TDD §4.11).
- **`compute_descriptor_hash(d: FootageDescriptorV2) -> str`** (SHA-256 trên `canonical`, `shot_type`, `mood`, `facets`, `topic_tags` đã chuẩn hóa).
- **`upgrade_metadata_v0_to_descriptor_v2(...)`** & **`upgrade_query_v0_to_v2(...)`**.

---

## 2. API Contract giữa các Service (Bổ sung/Nâng cấp cho MVP 2)

### 2.1 Public BFF API (`core-api` — chỉ `apps/web` gọi)

| Method & Path | Request | Response | Ghi chú |
|---|---|---|---|
| `POST /api/footage` | `file` + `metadata` (`FootageMetadataV0` **hoặc** `FootageDescriptorV2`) | `FootageItemDTO` (`202`) | Giữ tương thích 0.1 & 0.2 |
| `GET /api/footage` | Query: `status?`, `orientation?`, `index_status?`, `needs_review?`, `metadata_suspect?`, `completeness_lt?`, `shot_type?`, `mood?`, `topic_tag?`, `limit?`, `offset?` | `FootageListResponse` (`200`) | Hỗ trợ tab *Cần rà soát* |
| `GET /api/footage/{id}/descriptor` | — | `FootageDescriptorV2` (`200`) | Tự upgrade v0.1 nếu clip cũ chưa migrate |
| `PUT /api/footage/{id}/descriptor` | `FootageDescriptorV2` (hoặc `FootageMetadataV0`) | `FootageItemDTO` (`200`) | Validate, lint, save, `maybe_index` |
| `POST /api/footage/{id}/canonicalize` | `OriginalText` + `topic_tags` | `CanonicalizeResponse` (`200`) | Preview bản dịch EN, **không lưu DB** |
| `POST /api/footage/search` | `SearchRequest` (`profile="manual"`) | `SearchResult` (`200`) | Hỗ trợ `fast_raw`, `smart`, `free_text`, `more_like_this`, `structured`, `browse` |
| `GET /api/footage/vocabulary` | Query: `limit_per_group=30` | `FootageVocabulary` (`200`) | |
| `POST /api/footage/feedback` | `SearchFeedback` | `{"ok": true}` (`200`) | |
| `POST /api/footage/reindex` | `ReindexScope` | `ReindexRunDTO` (`202`) | |
| `GET /api/footage/reindex/{run_id}` | — | `ReindexRunDTO` (`200`) | Polling tiến độ |
| `POST /api/projects/{id}/scenes/{sid}/footage/search` | `SceneSingleSearchRequest` hoặc `SearchRequest` | `SearchResult` (`200`) | Lấy `SearchContext` + `SearchProfileV1` từ DB |
| `POST /api/projects/{id}/footage/prefetch` | `{"profile": "probe" \| "verify"}` | `SearchBatchV2Response` (`200` khi `probe`, `202` khi `verify`) | Tự gọi `verify` khi `approve_script` |
| `GET /api/projects/{id}/footage/candidates` | — | `PrefetchStatusResponse` (`200`) | Trả kết quả prefetch + `current_index_epoch` |
| `POST /api/projects/{id}/scenes/{sid}/footage/select` | `SceneSelectionRequest` (kèm `selected_rank`, `selection_via`, `search_request_id`) | `SceneFootageDTO` (`200`) | Lưu snapshot + ghi `SearchFeedback` (`PUT .../selection` giữ làm alias) |

*(Tất cả route MVP 1 như `/api/projects/{id}/footage/search-batch` giữ nguyên để không gãy backward compatibility).*

### 2.2 Internal API (`core-api` — dành cho `agent-service`)

Mọi route dùng header `X-Internal-Service-Token`:
- `GET /internal/footage/vocabulary` → proxy tới `footage-service /internal/footage/vocabulary`.
- `POST /internal/footage/search_batch` → proxy tới `footage-service /internal/footage/search_batch`.
- `PUT /internal/projects/{project_id}/script/scenes/{scene_id}` → chấp nhận `SceneItem` có `footage_query` v0.1 hoặc v0.2; với v0.2 chạy `validate_footage_query`, lỗi trả `422` chuẩn với `details` chứa `path`, `code`, `allowed` để Agent tự sửa.

### 2.3 Internal API (`footage-service`: `http://footage-service:8002`)

Mọi route dùng header `X-Internal-Service-Token`:
- `POST /internal/footage/search` (`SearchRequest` → `SearchResult`) — giữ thêm route tương thích hoặc hỗ trợ payload v0.1/v0.2.
- `POST /internal/footage/search_batch` (`SearchBatchV2Request` → `SearchBatchV2Response`) — dùng cho `probe`, `verify` prefetch (`202`), và batch legacy v0.1.
- `GET /internal/footage/prefetch/{project_id}` (`script_version` → `PrefetchStatusResponse`).
- `GET /internal/footage/vocabulary` → `FootageVocabulary`.
- `GET /internal/footage/{id}/descriptor` → `FootageDescriptorV2`.
- `PUT /internal/footage/{id}/descriptor` → `FootageItemDTO`.
- `POST /internal/footage/{id}/canonicalize` → `CanonicalizeResponse`.
- `POST /internal/footage/{id}/index?force=false` → `IndexStatusDTO`.
- `PATCH /internal/footage/{id}/index-status` → callback từ `media-worker` khi quá 3 retry đặt `index_status="failed"`.
- `POST /internal/footage/feedback` → `{"ok": true}`.
- `POST /internal/footage/usage-increment` (`{"footage_ids": list[str]}`) → tăng `usage_count` khi `approve_footage`.
- `POST /internal/footage/reindex` → `ReindexRunDTO`, `GET /internal/footage/reindex/{run_id}` → `ReindexRunDTO`.

### 2.4 Internal API (`inference-service`: `http://inference-service:8003`, nội bộ Docker)

- `GET /health` → `HealthResponse` (kiểm tra config embedding endpoint sẵn sàng).
- `POST /embed` → `EmbedRequest` → `EmbedResponse` (gọi OpenAI-compatible `/v1/embeddings` với `model`, `dimensions`).
- `POST /rerank` → `RerankRequest` → `RerankResponse` (khi chưa cấu hình reranker trả `501` với `ErrorResponse`; `footage-service` bắt lỗi này và suy giảm êm khi cờ bật nhầm).

---

## 3. RabbitMQ Topology & Payloads (`contracts.events`)

Exchange `media.direct` & DLX `media.dlx` (durable, `prefetch_count=2`):

| Queue | Routing Key | DLQ / DLX Key | Retry | Payload |
|---|---|---|---|---|
| `footage.ingest` (MVP 1) | `footage.ingest` | `footage.ingest.dlq` | 3 lần | `FootageIngestJob` |
| `footage.index` (MVP 2) | `footage.index` | `footage.index.dlq` | 3 lần, backoff `10s / 60s / 300s` | `FootageIndexJob` |
| `footage.reindex` (MVP 2) | `footage.reindex` | `footage.reindex.dlq` | 3 lần | `FootageReindexJob` |

- `FootageIndexJob`: `job_id`, `footage_id`, `descriptor_hash`, `contract_version`, `embedding_model`, `template_variant`, `force: bool = False`.
- `FootageReindexJob`: `run_id`, `footage_id`, `contract_version`, `embedding_model`, `template_variant`.
- Khi `footage.index` hoặc `footage.reindex` quá 3 retry, `media-worker` gọi `PATCH /internal/footage/{id}/index-status` đặt `index_status="failed"` trước khi `nack(requeue=False)` đẩy vào DLQ.

---

## 4. Định dạng Lỗi Validation Query (`422`)

Khi `validate_footage_query` thất bại (trong `POST /api/footage/search` chế độ `structured`, `PUT .../script/scenes/{scene_id}`, hoặc `probe_footage`), trả HTTP `422` theo `ErrorResponse` với `error.code = "VALIDATION_ERROR"` và `error.details`:

```json
{
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "SceneVisualQueryV2 validation failed",
    "details": [
      {
        "field": "footage_query.shot_type",
        "reason": "ENUM",
        "extra": {
          "message": "close_shot không hợp lệ",
          "allowed": ["extreme_close_up", "close_up", "medium", "wide", "aerial", "pov", "screen_capture", "unknown"]
        }
      }
    ],
    "request_id": "req_...",
    "service": "core-api"
  }
}
```

---

## 5. Database Schema Contract (MVP 2)

- **Schema `footage` (sở hữu bởi `footage-service`):**
  - Extensions: `vector`, `unaccent`.
  - `footage.items` mở rộng: `descriptor JSONB`, `descriptor_hash TEXT`, `index_status TEXT NOT NULL DEFAULT 'none'`, `needs_review BOOLEAN NOT NULL DEFAULT FALSE`, `metadata_suspect BOOLEAN NOT NULL DEFAULT FALSE`, `completeness SMALLINT`, `usage_count INT NOT NULL DEFAULT 0`. *(Giữ nguyên `metadata`, `search_tsv` cho `SearchV0Adapter`).*
  - Bảng mới: `footage.index_rows` (`embedding vector(1024)` + HNSW cosine `m=16, ef_construction=64`, `tsv_en`, `tsv_orig`), `footage.search_events`, `footage.search_feedback`, `footage.prefetch_results`, `footage.llm_cache`, `footage.calibration`, `footage.reindex_runs`, `footage.settings`. *(KHÔNG tạo `footage.keyframes`).*
- **Schema `core` (sở hữu bởi `core-api`):**
  - `core.scene_footage` mở rộng: `selected_rank INT`, `selection_via TEXT`, `search_request_id TEXT`, `search_snapshot JSONB`.

---

## 6. Environment Variables Contract (`.env.example` bổ sung)

```env
# --- MVP 2 Inference & Embedding Gateway ---
INFERENCE_SERVICE_URL=http://inference-service:8003
INFERENCE_SERVICE_PORT=8003
EMBEDDING_PROVIDER_BASE_URL=http://160.187.229.104:20128/v1
EMBEDDING_API_KEY=
EMBEDDING_MODEL=gemini/gemini-embedding-001
EMBEDDING_DIM=1024

# --- MVP 2 Footage Search Engine ---
ENGINE_IMPL=hybrid
TEMPLATE_VARIANT=natural
LLM_FAST_MODEL=high
LLM_STRONG_MODEL=high
RERANK_MODEL=
ENABLE_MULTI_QUERY=false
ENABLE_RERANK_A=false
ENABLE_RERANK_B=false
W_DENSE_ALT=0.6
W_SPARSE_EN=0.5
W_SPARSE_ORIG=0.3
RRF_K=60
NORMALIZE_TIMEOUT_MS=1500
PROBE_TIMEOUT_MS=1500
RERANK_B_TIMEOUT_MS=6000
LLM_COST_CAP_PER_SEARCH_USD=0.05
```
*(Bổ sung `CLAUDE_MODEL=high` mặc định cho `agent-service` trong `.env.example` và `docker-compose.yml`).*
