# TDD MVP 2: Footage Search Engine v1 & Agent Grounding

- **Điều kiện tiên quyết:** Đạt Exit Gate MVP 1 + đã có tối thiểu **50–150 clip thật** trong kho để quan sát lỗi search thực tế của `SearchV0`.
- **Mục tiêu:** Thay ruột `FootageEnginePort` từ `SearchV0` sang **Hybrid Search (`pgvector` + `tsvector` + RRF + Boost/Penalty + Rerank)**; chốt Contract C4/C5 đầy đủ (template đối xứng + enum); giúp Content Agent **biết kho có gì** (`footage_vocabulary`, `probe_footage`) ngay lúc viết kịch bản.
- **Giữ nguyên không phá vỡ:** `ContentAgentPort`, `ProjectService`, cấu trúc chính của `ScriptDocument`.

---

## 1. Nâng cấp Contracts (v0.1 → v0.2)

### 1.1 Chốt Template Đối xứng C4 & C5
Nguyên tắc cốt lõi: **Descriptor của clip trong kho (C4) và Query từ scene (C5) đều render qua CÙNG MỘT hàm `render_descriptor_text(...)`** trước khi đưa vào Embedding model.

```text
[CẢNH] {title_or_hook}
[HÌNH ẢNH] {visual}
[CHỦ THỂ] {subjects}
[HÀNH ĐỘNG] {actions}
[BỐI CẢNH] {setting}
[GÓC QUAY] {shot_type}
[CẢM XÚC] {mood}
[TỪ KHÓA] {keywords}
```

### 1.2 Contract C4 (`FootageDescriptorV1`) & Completeness Score
```python
class ShotType(str, Enum):
    EXTREME_CLOSE_UP = "extreme_close_up"
    CLOSE_UP = "close_up"
    MEDIUM = "medium"
    WIDE = "wide"
    AERIAL = "aerial"
    POV = "pov"
    SCREEN_CAPTURE = "screen_capture"

class MoodType(str, Enum):
    CALM = "calm"
    ENERGETIC = "energetic"
    WARM = "warm"
    SERIOUS = "serious"
    PLAYFUL = "playful"
    DRAMATIC = "dramatic"
    NEUTRAL = "neutral"

class FootageMetadataV1(BaseModel):
    schema_version: Literal["0.2"] = "0.2"
    title: str = Field(min_length=2, max_length=200)
    visual: str = Field(min_length=10, max_length=1000)   # chuyển từ description -> bắt buộc mô tả nhìn thấy được
    subjects: list[str] = Field(default_factory=list)
    actions: list[str] = Field(default_factory=list)
    setting: str = ""
    shot_type: ShotType
    mood: MoodType
    summary: str = ""                                      # dùng cho hiển thị & bước Rerank, không nhét vào vector chính
    keywords: list[str] = Field(min_length=2, max_length=15)
```

**Tính điểm đầy đủ (Completeness Score 0–100) khi upload:**
- Có `visual` đạt `>= 8` từ (+30), có `subjects` (+15), `actions` (+15), `setting` (+10), `keywords >= 3` (+15), `summary` (+15).
- Nếu `< 70`: cảnh báo trên UI upload, hiển thị cụ thể trường thiếu.
- **Tương thích ngược dữ liệu MVP 1:** Viết migration script chuyển `description` cũ → `visual`, gán `shot_type=MEDIUM`, `mood=NEUTRAL` tạm (đánh dấu `needs_metadata_review=true` để người dùng bổ sung trên UI).

### 1.3 Contract C5 (`FootageQueryV1`) & Machine-Readable Validator
```python
class FootageQueryV1(BaseModel):
    schema_version: Literal["0.2"] = "0.2"
    visual: str = Field(min_length=10, max_length=600)
    subjects: list[str] = Field(default_factory=list, max_length=5)
    actions: list[str] = Field(default_factory=list, max_length=5)
    setting: str = ""
    shot_type: ShotType
    mood: MoodType
    keywords: list[str] = Field(min_length=2, max_length=8)
    must_have: list[str] = Field(default_factory=list, max_length=3)
    avoid: list[str] = Field(default_factory=list, max_length=5)
    min_duration_s: float | None = None
    orientation: Literal["vertical", "horizontal", "square"] | None = None
```

**Validator dùng chung (`validate_footage_query`):**
- Kiểm tra `visual` từ 8–45 từ, không chứa dấu ngoặc kép lời thoại (`"..."` hoặc câu kêu gọi hành động).
- Chuẩn hóa `keywords`, `must_have`, `avoid` về chữ thường, bỏ `#`, loại trùng.
- Nếu lỗi → trả cấu trúc cho Agent tự sửa:
```json
{
  "valid": false,
  "errors": [
    { "path": "footage_query.shot_type", "code": "ENUM", "message": "close_shot không hợp lệ", "allowed": ["close_up", "medium", "..."] }
  ]
}
```

---

## 2. Kiến trúc Footage Engine v1 (`HybridSearchAdapter`)

### 2.1 Database Delta
```sql
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE footage_index (
    footage_id TEXT PRIMARY KEY REFERENCES footage_items(id) ON DELETE CASCADE,
    contract_version TEXT NOT NULL,           -- vd "0.2"
    embedding_model TEXT NOT NULL,            -- vd "BAAI/bge-m3"
    descriptor_text TEXT NOT NULL,
    embedding vector(1024) NOT NULL,          -- khớp dim của model chọn
    tsv tsvector NOT NULL,
    shot_type TEXT NOT NULL,
    mood TEXT NOT NULL,
    orientation TEXT NOT NULL,
    duration_s DOUBLE PRECISION NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    indexed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_footage_embedding ON footage_index USING hnsw (embedding vector_cosine_ops);
CREATE INDEX idx_footage_tsv ON footage_index USING gin (tsv);
CREATE INDEX idx_footage_filters ON footage_index (is_active, orientation, duration_s);

CREATE TABLE search_feedback (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    scene_id TEXT NOT NULL,
    query_snapshot JSONB NOT NULL,
    top_candidates JSONB NOT NULL,            -- danh sách footage_id + score lúc search
    chosen_footage_id TEXT,
    rejected_ids JSONB DEFAULT '[]',
    feedback_type TEXT NOT NULL,              -- "non_top1_pick" | "marked_irrelevant"
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
```

### 2.2 Pipeline Ingest & Reindex (Background Worker: RabbitMQ + `media-worker`)
Tận dụng hạ tầng **RabbitMQ + `media-worker`** đã có từ MVP 1 (thêm queue `footage.embed` và `footage.reindex`):
1. Upload lưu file vào MinIO → `footage-service` trả ngay `202 Accepted` (`status='processing'`) và publish job lên RabbitMQ.
2. `media-worker` chạy FFmpeg tạo proxy + thumbnail + tech meta.
3. `media-worker` render `descriptor_text` theo template C4 → gọi Embedding Service (local model `BAAI/bge-m3` hoặc API embedding qua interface `EmbeddingProvider`) → cập nhật bảng `footage.footage_index` (hoặc gọi internal API của `footage-service`).
4. **Reindex an toàn:** API `POST /api/footage/reindex` quét các dòng có `contract_version != CURRENT` hoặc `embedding_model != CURRENT`, đẩy batch job vào queue `footage.reindex` trên RabbitMQ để xử lý tuần tự không nghẽn API.
5. **Upload Query Preview (tùy chọn tăng chất lượng nhập tay):** Khi user nhập metadata ở màn Library, có nút *"Kiểm tra clip sẽ khớp query nào"* gọi model nhỏ sinh 3 query mẫu từ metadata để user tự sửa mô tả nếu quá mơ hồ.

### 2.3 Pipeline Search 9 Bước (Thuật toán v1)
Với mỗi `FootageQueryV1` (hỗ trợ batch `search_batch` chạy song song):

1. **Validate:** Gọi `validate_footage_query`. Nếu không hợp lệ trả `422` kèm danh sách lỗi có cấu trúc.
2. **Hard Filters (SQL `WHERE`):** `is_active = true`, `duration_s >= min_duration_s` (nếu đặt), `orientation = target_orientation` (nếu đặt).
3. **Dense Retrieval:** Render query qua template C5 → embed → lấy Top-30 theo `1 - (embedding <=> query_vec)` (cosine similarity).
4. **Sparse Retrieval:** Tạo `websearch_to_tsquery` từ `keywords + must_have + subjects + actions` → lấy Top-30 theo `ts_rank_cd(tsv, ...)`.
5. **RRF Fusion:** Hợp nhất 2 danh sách bằng Reciprocal Rank Fusion:
   $$\text{RRF}(d) = \frac{w_{dense}}{k + r_{dense}(d)} + \frac{w_{sparse}}{k + r_{sparse}(d)} \quad (k=60)$$
6. **Attribute Boost / Penalty:**
   - `+boost` nếu `shot_type` khớp, `mood` khớp, hoặc xuất hiện đầy đủ từ trong `must_have`.
   - `-penalty` mạnh (hoặc lọc bỏ) nếu `descriptor_text` chứa từ trong `avoid`.
7. **Rerank (Feature flag `ENABLE_RERANK`):**
   - Bật cho Top-10 sau RRF: dùng Cross-encoder (`bge-reranker-v2-m3`) hoặc LLM nhẹ chấm cặp `(query + narration_context, descriptor_text + summary)` để sắp lại Top-K. So sánh chất lượng & latency qua eval trước khi bật mặc định.
8. **Cross-Scene Diversification (khi `search_batch` cho cả kịch bản):**
   - Duyệt các scene theo thứ tự; nếu clip `ft_X` đã nằm ở Top-1 của scene trước đó (hoặc đã được gán), áp dụng hệ số phạt (MMR / penalty `0.7x`) ở các scene sau để tránh 1 video lặp đi lặp lại cùng 1 clip.
9. **Coverage Classification & Explainability:**
   - Gắn `match_reasons`: VD `["khớp shot_type=close_up", "từ khóa: pin, sạc", "ngữ nghĩa cao (0.81)"]`.
   - Gắn `coverage`: dựa trên ngưỡng hiệu chuẩn từ tập vàng (VD `top1_score >= T_high` → `good`, `>= T_low` → `weak`, `< T_low` → `missing`).

---

## 3. Tích hợp Engine vào Content Agent & Frontend

### 3.1 Thêm 2 Tool mới vào MCP Server của `agent-service`
Trong `agent-service` (MCP server `content_tools`), bổ sung 2 tool gọi sang `footage-service` qua REST nội bộ:
1. `footage_vocabulary(limit_per_group: int = 30)`:
   - Truy vấn tổng hợp từ `footage_index` / `footage_items`: trả về top `subjects`, `settings`, `keywords`, phân bố `shot_type` & `mood` **đang thực sự có trong kho**.
   - Agent gọi tool này 1 lần ở đầu phiên hoặc trước khi viết chi tiết scene để dùng đúng từ vựng của kho.
2. `probe_footage(scene_id: str, footage_query: FootageQueryV1)`:
   - Gọi `FootageEnginePort.search_batch` ở chế độ nhẹ (không rerank nặng, chỉ lấy `coverage`, `top_score`, `candidate_count`, và 2 title clip khớp nhất).
   - **Rule kiểm soát hiệu năng:** Không gọi tự động sau mỗi câu chat nhỏ; Agent gọi khi vừa lên xong bản nháp toàn bộ các scene, hoặc user chủ động bấm nút **"Kiểm tra độ phủ kho"** trên Script Editor UI.

### 3.2 Nâng cấp Frontend ở MVP 2
- **Script Editor:** Hiển thị badge `Good / Weak / Missing` (kèm tooltip top-1 title) ngay trên từng card scene sau khi probe.
- **Verify Screen:**
  - Nút **"Không phù hợp"** trên ứng viên → ghi vào `search_feedback` + ẩn clip khỏi danh sách scene hiện tại.
  - Khi user chọn clip rank #2, #3... thay vì #1 → tự động log `non_top1_pick` vào `search_feedback` để bổ sung dữ liệu eval.
- **Library Screen:** Thanh hiển thị `Completeness Score`, nút filter clip thiếu metadata, khung test query C5 trực quan hiển thị breakdown điểm (`dense_rank`, `sparse_rank`, `rrf`, `rerank`, `final_score`).

---

## 4. Kế hoạch Đánh giá & Kiểm thử (Eval-Driven Development)

Không tinh chỉnh trọng số hay chọn model embedding theo cảm tính — mọi thay đổi thuật toán phải chạy qua `make eval-footage`.

### 4.1 Xây dựng Golden Dataset (`tests/eval/footage_golden.jsonl`)
- Tạo 30–50 mẫu truy vấn thực tế rút ra từ các kịch bản tạo ở MVP 1 + tự viết thêm cho đủ các topic.
- Mỗi mẫu gồm: `query (FootageQueryV1)`, `expected_footage_ids` (gán nhãn `relevant=2`, `acceptable=1`), hoặc `expected_coverage="missing"` (cho các cảnh cố tình không có trong kho để test khả năng phát hiện thiếu!).

### 4.2 Metrics & Ablation Matrix
- **Metrics:** `Hit@1`, `Hit@3`, `Hit@5`, `MRR@5`, `Missing Precision/Recall` (tỉ lệ phát hiện đúng cảnh thiếu mà không báo nhầm), `p95 latency`.
- **Ablation bắt buộc chạy & lưu report:**
  1. Baseline (`SearchV0` từ MVP 1)
  2. `Dense only` (BGE-M3)
  3. `Sparse only` (`tsvector`)
  4. `Hybrid (Dense + Sparse + RRF + Boost/Penalty)`
  5. `Hybrid + Rerank`
- **Target Exit Gate:** `Hit@3 >= 0.75`, `Missing Recall >= 0.80`, `p95 batch search (8 scenes) < 1.5s`.

### 4.3 Test Cases kỹ thuật (Unit & Integration)
- **Symmetry test:** Đảm bảo `render_descriptor(C4)` và `render_query(C5)` cho ra định dạng dòng giống hệt nhau khi cùng giá trị.
- **Validator test:** `shot_type` sai enum, `must_have > 3`, `visual` quá ngắn đều trả đúng format error machine-readable.
- **Hard filter test:** Clip có `duration_s = 3.0` không bao giờ lọt vào kết quả khi `min_duration_s = 5.0`, kể cả cosine similarity = `0.99`.
- **Cross-scene diversification test:** Batch 3 scene cùng query giống nhau không trả cùng 1 clip ở vị trí Top-1 cho cả 3 scene (khi kho có `>= 3` clip đạt ngưỡng).
