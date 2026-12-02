# TDD MVP 2: Footage Search Engine và Footage Contract

Dec 2, 2026 · @Someone

MVP 2 thay `SearchV0` bằng một engine tìm footage chính xác (mục tiêu Hit@3 từ 0.80 trở lên), xây trên một contract thống nhất giữa query sinh từ kịch bản và mô tả clip trong kho, đồng thời hỗ trợ tìm tay ở màn Verify. Tài liệu này viết độc lập, bám theo những gì MVP 1 đã triển khai và các Port trong `ROADMAP.md`.

## 1. Mục tiêu, phạm vi và điểm xuất phát

**Mục tiêu.** Với mỗi scene của kịch bản, clip đúng nằm trong Top-3 ở ít nhất 80% trường hợp. Engine nhận ra scene mà kho không có để không gán bừa và không tốn tiền AI Gen oan ở MVP 4. Người dùng tìm tay bằng tiếng Việt vẫn ra kết quả tốt.

| Chỉ số | Gate bắt buộc | Mục tiêu |
| --- | --- | --- |
| Hit@3 (query do Agent sinh) | ≥ 0.80 | 0.85 |
| Hit@1 | ≥ 0.55 | 0.65 |
| Missing Recall | ≥ 0.85 | 0.90 |
| Missing Precision | ≥ 0.80 | 0.85 |
| Hit@3 khi tìm tay (free text tiếng Việt) | ≥ 0.70 | 0.80 |
| p95 `probe` cho batch 8 scene | ≤ 1.5 s | ≤ 1.0 s |
| p95 tìm tay: kết quả thô / kết quả đã rerank | ≤ 0.8 s / ≤ 4 s | ≤ 0.5 s / ≤ 3 s |
| Clip có `canonical` đã được người dùng duyệt | ≥ 90% | 100% |

`Hit@k` là tỉ lệ query có ít nhất một clip nhãn `relevant` hoặc `acceptable` trong k kết quả đầu. `Missing Recall` là tỉ lệ query có nhãn `missing` mà engine trả `coverage=missing`. `Missing Precision` là tỉ lệ query engine trả `missing` mà thật sự là `missing`. Các ngưỡng gate là mục tiêu ban đầu, được hiệu chỉnh sau khi có số baseline ở Phase 0, và Exit Gate trong `ROADMAP.md` cần cập nhật theo.

**Phạm vi.**

- Trong phạm vi: contract C4/C5 v0.2 và `SearchProfile` theo topic; ingest nâng cấp (keyframe, `canonical` tiếng Anh, lint, index vector và sparse); hybrid search nhiều tầng có coverage và giải thích; tìm tay ở Verify (free text, filter, More like this); tool `footage_vocabulary` và `probe_footage` cho Agent; feedback, eval harness, hiệu chuẩn ngưỡng, reindex.
- Ngoài phạm vi: KB và Memory (MVP 3); AI Gen thật, TTS, Edit (MVP 4), nhưng contract đã chừa `source='ai_generated'` và luồng promote; phân quyền nhiều người dùng; fine-tune embedding; tự sinh metadata mà không có người duyệt.
- Chỉ thiết kế sẵn chỗ, triển khai ở Phase 4 nếu ablation chứng minh có lợi: segment trong clip và kênh vector ảnh.

**Điểm xuất phát từ MVP 1.**

| Thành phần | MVP 1 hiện có | Thay đổi ở MVP 2 |
| --- | --- | --- |
| C4 mô tả clip | `FootageMetadataV0`: `title`, `description`, `summary`, `tags`, `ext` | `FootageDescriptorV2` (mục 4.4), migrate tự động |
| C5 query | `FootageQueryV0`: `visual`, `keywords`, `min_duration_s`, `orientation`, `ext` | `SceneVisualQueryV2` (mục 4.5) |
| Lưu và tìm | `footage.items.search_tsv` + `ts_rank` + `ILIKE` | `footage.index_rows` (vector + sparse); `search_tsv` giữ làm đường lùi |
| API tìm | `POST /internal/footage/search` | Cùng đường dẫn, request/response mới có `schema_version` |
| Queue | `footage.ingest` + callback `ingest-result` | Kết quả ingest thêm keyframe; thêm queue `footage.index`, `footage.reindex` |
| Topic | `TopicConfig.footage_hints` (dict tự do) | `SearchProfileV1` có kiểu (mục 4.6) |
| Chọn clip | `core.scene_footage`: `footage_id`, `in_s`, `out_s` | Thêm `selected_rank`, `selection_via`, `search_snapshot` |
| Agent | 5 tool của `content_tools` | Thêm `footage_vocabulary`, `probe_footage` |
| UI | Library có test search; Verify sửa `footage_query` và tìm lại | Nâng cấp ở mục 11 |

**Giả định.**

- Kho clip dùng chung cho mọi topic, đúng với nguyên tắc tái sử dụng footage.
- Quy mô 80–150 clip khi kết thúc MVP 2, mỗi clip dài 3–60 giây và có một ý hình ảnh chính.
- Metadata chủ yếu do người dùng nhập tay bằng tiếng Việt hoặc tiếng Anh. Mọi bước AI hỗ trợ chỉ là đề xuất để người dùng duyệt.
- Ngôn ngữ của kho độc lập với `output_language` của video xuất ra.
- Một PostgreSQL duy nhất (`pgvector/pgvector:pg16`), một node, chưa cần sharding.

## 2. Nguyên tắc thiết kế

1. **Tả cái nhìn thấy, không tả ý nghĩa.** Narration nói "pin trâu cả ngày" thì query phải là hình ảnh cụ thể, ví dụ cận cảnh tay cắm sạc, phần trăm pin tăng dần. Khoảng cách giữa lời thoại trừu tượng và hình ảnh là nguồn trượt lớn nhất, lớn hơn việc chọn model embedding.
2. **Tách trường nguồn khỏi text render.** Người dùng nhập trường nguồn (đắt, phải ổn định). Máy sinh text embed và `tsvector` (rẻ, đổi được; re-embed 150 clip mất vài phút). Đổi template hay đổi model chỉ là reindex.
3. **Mỗi trường đúng một vai:** vector, sparse, filter cứng, boost mềm, hoặc chỉ hiển thị (bảng ở mục 4.2).
4. **Đối xứng hai phía.** Clip và query đi qua cùng một hàm render và cùng một bộ lint.
5. **Topic tùy biến cách hỏi, không tùy biến cách lưu.** Clip lưu theo core chung để tái sử dụng giữa các topic. Topic ảnh hưởng qua `SearchProfile`.
6. **Mỗi tầng tăng chính xác nằm sau feature flag** và chỉ bật mặc định khi ablation trên tập dev tốt hơn mà không làm xấu tập test (mục 12).
7. **Suy giảm êm.** Khi LLM, VLM hoặc `inference-service` lỗi, engine vẫn trả kết quả từ các tầng còn lại và ghi rõ đã bỏ tầng nào.
8. **Hai loại sai đều có giá.** Gán sai làm mất niềm tin ở màn Verify, báo thiếu oan làm tốn tiền AI Gen. Cả hai đều được đo và có gate.
9. **Người dùng luôn thấy và sửa được.** Query đã hiểu, bản dịch `canonical`, lý do khớp đều hiển thị và chỉnh được. Mọi phản hồi quay về làm dữ liệu eval.

## 3. Kiến trúc tổng thể

MVP 2 giữ nguyên cấu trúc service của MVP 1 và thêm đúng một thành phần mới: `inference-service`, nơi giữ model embedding và cross-encoder trong bộ nhớ. Ranh giới schema không đổi: chỉ `footage-service` đọc và ghi schema `footage`, các service khác đi qua REST nội bộ hoặc RabbitMQ.

### 3.1 Sơ đồ

```text
apps/web --REST/SSE--> core-api --REST--> footage-service --REST--> inference-service (mới)
                          |                  |      |                 /embed, /rerank
                          |                  |      +--LLMProvider--> LLM API (Normalizer, dịch,
                          |                  |                        rerank B, visual verify, VLM suggest)
agent-service --probe/vocabulary--> footage-service
                                             |
                       publish: footage.ingest / footage.index / footage.reindex
                                             v
                                         RabbitMQ --> media-worker (FFmpeg, keyframe, consumer index/reindex)

footage-service --> PostgreSQL (schema footage)      media-worker, footage-service --> MinIO
```

### 3.2 Trách nhiệm từng thành phần

| Thành phần | Trách nhiệm ở MVP 2 |
| --- | --- |
| `footage-service` | Sở hữu schema `footage`: descriptor, index, search, feedback, calibration. Điều phối LLM/VLM qua `LLMProvider`, gọi `inference-service` qua `EmbeddingProvider` và `RerankProvider`. Chạy `IndexingService`: một đường code duy nhất cho index đồng bộ lẫn reindex. |
| `inference-service` (mới) | FastAPI nhỏ: `POST /embed`, `POST /rerank`, `GET /health`. Dùng chung cho `footage-service` và `media-worker` để không nạp model hai lần. Có thể thay bằng API embedding bên ngoài mà không đổi contract. |
| `media-worker` | Như MVP 1 (ffprobe, thumbnail, proxy), thêm trích keyframe và điểm đổi cảnh. Là consumer của `footage.index` và `footage.reindex`: gọi `POST /internal/footage/{id}/index`, retry, DLQ. Không ghi DB trực tiếp. |
| `agent-service` | Thêm `footage_vocabulary` và `probe_footage` vào `content_tools`; thêm skill hướng dẫn viết query vào workspace. |
| `core-api` | BFF: proxy endpoint tìm, descriptor, feedback, reindex; lưu `scene_footage` kèm snapshot; kích hoạt prefetch khi script được approve. |
| `apps/web` | Library, Verify, Script Editor (mục 11). |

### 3.3 Port `FootageEnginePort`

Port giữ nguyên vai trò trong `ROADMAP.md`. MVP 2 thay phần ruột, các bên gọi không đổi.

```python
class FootageEnginePort(Protocol):
    async def upsert_descriptor(self, footage_id: str, d: FootageDescriptorV2) -> IndexStatus: ...
    async def search(self, req: SearchRequest) -> SearchResult: ...
    async def search_batch(self, reqs: list[SearchRequest], *, assign: bool = True) -> list[SearchResult]: ...
    async def similar(self, footage_id: str, filters: SearchFilters, top_k: int = 8) -> SearchResult: ...
    async def vocabulary(self, limit_per_group: int = 30) -> FootageVocabulary: ...
    async def record_feedback(self, fb: SearchFeedback) -> None: ...
    async def reindex(self, scope: ReindexScope) -> ReindexRun: ...
```

Hai adapter cùng tồn tại, chọn bằng biến môi trường `ENGINE_IMPL=v0|hybrid`: `SearchV0Adapter` (MVP 1, giữ làm đường lùi và làm baseline eval) và `HybridFootageEngine` (MVP 2). Provider ngoài đều qua interface: `EmbeddingProvider`, `RerankProvider`, `LLMProvider`, nên đổi model hay nhà cung cấp không chạm logic search.

## 4. Contract v0.2

Contract là cầu nối giữa query sinh từ kịch bản và mô tả clip trong kho. Mọi quyết định bên dưới xuất phát từ việc bắc ba khoảng cách, và từ nguyên tắc mỗi trường chỉ giữ đúng một vai trong pipeline tìm kiếm.

### 4.1 Ba khoảng cách mà contract phải bắc

| Khoảng cách | Ví dụ | Contract xử lý bằng |
| --- | --- | --- |
| Trừu tượng và nhìn thấy | Lời thoại "pin trâu" so với hình tay cắm sạc | Query chỉ tả cảnh nhìn thấy; Agent dịch narration thành hình ảnh; lint từ trừu tượng |
| Ngôn ngữ | Người nhập và kịch bản bằng tiếng Việt, model mạnh nhất cho tiếng Anh | `canonical` tiếng Anh cho vector; giữ `original` để hiển thị và tìm theo từ khóa gốc |
| Độ chi tiết | Scene 4 giây, clip 30 giây nhiều cảnh | `segments` tùy chọn và `in_s/out_s` gợi ý |

### 4.2 Vai trò của từng trường

| Trường | Phía | Vector | Sparse | Filter cứng | Boost mềm | Hiển thị / rerank |
| --- | --- | --- | --- | --- | --- | --- |
| `canonical.visual` | clip, query | ✓ | ✓ EN |  |  | ✓ |
| `canonical.subjects`, `actions`, `setting` | clip, query | ✓ | ✓ EN |  |  | ✓ |
| `canonical.keywords` | clip, query |  | ✓ EN, trọng số cao |  |  | ✓ |
| `must_have` | query |  | ✓ |  | ✓ | ✓ |
| `avoid` | query |  |  | tùy chọn | ✓ phạt | ✓ |
| `original.title`, `original.keywords` | clip |  | ✓ gốc |  |  | ✓ |
| `original.visual`, `original.summary` | clip |  | ✓ gốc |  |  | ✓ |
| `on_screen_text` | clip |  | ✓ gốc |  |  |  |
| `shot_type`, `mood` | clip, query |  |  |  | ✓ | chip lọc |
| `topic_tags` | clip, profile |  |  | chip lọc | ✓ |  |
| `facets` | clip |  | ✓ | chip lọc |  |  |
| `duration_s`, `is_active`, `status`, `source` | clip (hệ thống) |  |  | ✓ |  |  |
| `orientation` | clip, query |  |  | khi `strict` | ✓ mặc định |  |
| `narration` (trong `SearchContext`) | scene |  |  |  |  | rerank B |

### 4.3 Enum và kiểu dùng chung

```python
class ShotType(str, Enum):
    EXTREME_CLOSE_UP = 'extreme_close_up'; CLOSE_UP = 'close_up'; MEDIUM = 'medium'
    WIDE = 'wide'; AERIAL = 'aerial'; POV = 'pov'; SCREEN_CAPTURE = 'screen_capture'
    UNKNOWN = 'unknown'

class MoodType(str, Enum):
    CALM = 'calm'; ENERGETIC = 'energetic'; WARM = 'warm'; SERIOUS = 'serious'
    PLAYFUL = 'playful'; DRAMATIC = 'dramatic'; NEUTRAL = 'neutral'; UNKNOWN = 'unknown'

Orientation = Literal['vertical', 'horizontal', 'square']
Lang = Literal['vi', 'en']
```

`unknown` là giá trị mặc định phía clip: người nhập không chắc thì không phải đoán, và engine không phạt clip `unknown`. Phía query, `None` nghĩa là scene không đòi hỏi. Danh sách enum chốt lại sau khi quan sát 80–150 clip thật; thêm giá trị mới là thay đổi tương thích ngược.

### 4.4 `FootageDescriptorV2` (C4 v0.2)

```python
class CanonicalText(BaseModel):            # tiếng Anh: vào vector và sparse EN
    visual: str = Field(min_length=15, max_length=600)
    subjects: list[str] = Field(default_factory=list, max_length=8)
    actions: list[str] = Field(default_factory=list, max_length=8)
    setting: str = Field(default='', max_length=120)
    keywords: list[str] = Field(min_length=2, max_length=15)

class OriginalText(BaseModel):             # ngôn ngữ người nhập: hiển thị và sparse gốc
    lang: Lang
    title: str = Field(min_length=2, max_length=200)
    visual: str = ''
    summary: str = Field(default='', max_length=600)
    keywords: list[str] = Field(default_factory=list, max_length=15)

class SegmentOverride(BaseModel):          # tùy chọn, chỉ dùng ở Phase 4
    segment_id: str
    start_s: float = Field(ge=0)
    end_s: float
    visual_override: str = ''
    keywords_extra: list[str] = Field(default_factory=list)

class FootageDescriptorV2(BaseModel):
    schema_version: Literal['0.2'] = '0.2'
    canonical: CanonicalText
    original: OriginalText
    shot_type: ShotType = ShotType.UNKNOWN
    mood: MoodType = MoodType.UNKNOWN
    on_screen_text: str = ''                 # giữ nguyên ngôn ngữ gốc
    topic_tags: list[str] = Field(default_factory=list, max_length=10)
    facets: dict[str, list[str]] = Field(default_factory=dict)
    canonical_source: Literal['user', 'auto_translated', 'vlm_suggested'] = 'user'
    canonical_reviewed: bool = False
    segments: list[SegmentOverride] = Field(default_factory=list)
```

- Nếu người dùng nhập tiếng Anh, `canonical` lấy từ chính nội dung đó sau khi chuẩn hóa, không qua LLM, và `canonical_reviewed=true` ngay.
- Nếu nhập tiếng Việt, hệ thống sinh `canonical` bằng LLM (`canonical_source='auto_translated'`, `canonical_reviewed=false`) và hiển thị để người dùng duyệt (mục 7.4).
- `facets` dùng khóa do topic khai báo trong `SearchProfile.facet_keys`, ví dụ topic công nghệ có `product`, `device_part`. Facets chỉ vào sparse và filter, không vào vector.
- `descriptor_hash` là SHA-256 của `canonical`, `shot_type`, `mood`, `facets`, `topic_tags` đã chuẩn hóa. Chỉ khi hash đổi hoặc phiên bản index đổi thì mới index lại.

### 4.5 `SceneVisualQueryV2` (C5 v0.2)

```python
class SceneVisualQueryV2(BaseModel):
    schema_version: Literal['0.2'] = '0.2'
    visual: str = Field(min_length=10, max_length=400)    # tiếng Anh, 8-40 từ, chỉ tả cảnh nhìn thấy
    alt_visuals: list[str] = Field(default_factory=list, max_length=2)  # cách hiện thực hóa khác của cùng ý
    subjects: list[str] = Field(default_factory=list, max_length=5)
    actions: list[str] = Field(default_factory=list, max_length=5)
    setting: str = ''
    keywords: list[str] = Field(default_factory=list, max_length=8)
    shot_type: ShotType | None = None        # chỉ điền khi scene thật sự đòi hỏi
    mood: MoodType | None = None
    must_have: list[str] = Field(default_factory=list, max_length=3)
    avoid: list[str] = Field(default_factory=list, max_length=5)
    min_duration_s: float | None = None      # ghi đè mặc định 0.75 x est_duration_s
    orientation: Orientation | None = None   # ghi đè hướng suy ra từ aspect_ratio của dự án
```

`SceneItem.footage_query` đổi kiểu sang `SceneVisualQueryV2` và `ScriptDocument.schema_version` lên `0.2`. Narration không nằm trong query mà đi theo `SearchContext` (mục 4.7), nên query luôn thuần hình ảnh.

- Chỉ `visual` là bắt buộc. `shot_type` và `mood` bắt buộc sẽ ép Agent đoán, đoán sai rồi bị boost còn tệ hơn là không có.
- `visual` mô tả một khung hình hoặc một hành động liên tục, không mô tả nhiều cảnh nối nhau.
- `alt_visuals` dùng khi narration trừu tượng (nói về lợi ích, cảm giác, con số mà không có vật thể cụ thể): mỗi biến thể là một cách khác để hiện thực hóa cùng ý.
- `must_have` là thứ bắt buộc phải thấy; `avoid` là thứ không được xuất hiện (ví dụ logo đối thủ).
- `keywords` nên lấy từ `footage_vocabulary` để khớp từ vựng thực của kho.

### 4.6 `SearchProfileV1` (tùy biến theo topic)

```python
class SearchProfileV1(BaseModel):            # nằm trong TopicConfig.footage_hints (TopicConfig v0.2)
    schema_version: Literal['0.2'] = '0.2'
    preferred_terms: list[str] = Field(default_factory=list, max_length=40)
    avoid_default: list[str] = Field(default_factory=list, max_length=10)
    boost_topic_tags: list[str] = Field(default_factory=list, max_length=10)
    default_shot_types: list[ShotType] = Field(default_factory=list)
    facet_keys: list[str] = Field(default_factory=list, max_length=6)
    orientation_mode: Literal['prefer', 'strict'] = 'prefer'
    legacy_hints: dict[str, Any] = Field(default_factory=dict)   # giữ nội dung dict cũ của MVP 1
```

Profile là nơi duy nhất topic tác động lên việc tìm footage:

- `preferred_terms` và `avoid_default` được nạp vào skill hướng dẫn query của Agent (mục 10.3) và vào prompt của Normalizer.
- `avoid_default` được gộp vào `avoid` của mọi query thuộc topic.
- `boost_topic_tags` làm tăng điểm clip có `topic_tags` trùng (mục 8.6).
- `facet_keys` quyết định form Library hiện thêm trường nào cho topic đó.
- Trọng số fusion và rerank là cấu hình toàn hệ thống. Chỉ cho phép override theo topic khi eval chứng minh có lợi.

### 4.7 `SearchRequest`, `SearchResult` và các contract đi kèm

```python
class SearchContext(BaseModel):
    project_id: str | None = None
    scene_id: str | None = None
    topic_id: str | None = None
    narration: str = ''                  # chỉ cho rerank B và hiển thị, không embed
    est_duration_s: float | None = None
    aspect_ratio: Literal['9:16', '16:9', '1:1'] | None = None

class SearchFilters(BaseModel):
    orientation: Orientation | None = None
    orientation_strict: bool = False
    min_duration_s: float | None = None
    allow_short: bool = False            # bỏ ngưỡng 0.75 x est_duration_s
    shot_types: list[ShotType] = Field(default_factory=list)
    moods: list[MoodType] = Field(default_factory=list)
    topic_tags: list[str] = Field(default_factory=list)
    facets: dict[str, list[str]] = Field(default_factory=dict)
    source: list[Literal['library', 'ai_generated', 'upload']] = Field(default_factory=list)
    exclude_footage_ids: list[str] = Field(default_factory=list)  # clip đã bị đánh dấu không phù hợp

class SearchRequest(BaseModel):
    schema_version: Literal['0.2'] = '0.2'
    mode: Literal['structured', 'free_text', 'more_like_this']
    query: SceneVisualQueryV2 | None = None
    text: str | None = None              # free_text: câu người dùng gõ
    seed_footage_id: str | None = None   # more_like_this
    context: SearchContext = Field(default_factory=SearchContext)
    filters: SearchFilters = Field(default_factory=SearchFilters)
    profile: Literal['probe', 'verify', 'manual'] = 'verify'
    top_k: int = Field(default=5, ge=1, le=20)
    explain: bool = True

class Candidate(BaseModel):
    footage_id: str
    segment: tuple[float, float] | None = None     # gợi ý in_s/out_s
    score: float
    verdict: Literal['match', 'partial', 'mismatch', 'unverified'] = 'unverified'
    reasons: list[str] = Field(default_factory=list)   # vd: 'khớp close_up', 'từ khóa: charger'
    flags: list[str] = Field(default_factory=list)     # needs_review, metadata_suspect, too_short, orientation_mismatch
    breakdown: dict[str, float] = Field(default_factory=dict)  # dense_rank, sparse_rank, rrf, boost, rerank_a, final

class SearchResult(BaseModel):
    schema_version: Literal['0.2'] = '0.2'
    request_id: str
    coverage: Literal['good', 'weak', 'missing']
    candidates: list[Candidate]
    parsed_query: SceneVisualQueryV2     # query thực sự được dùng (sau Normalizer, lint, profile)
    missing_terms: list[str] = Field(default_factory=list)   # thuật ngữ của query mà không clip nào chứa
    stages_run: list[str]
    stages_skipped: dict[str, str] = Field(default_factory=dict)   # tầng bỏ qua và lý do
    latency_ms: int

class SearchFeedback(BaseModel):
    request_id: str
    project_id: str | None = None
    scene_id: str | None = None
    feedback_type: Literal['top1_pick', 'non_top1_pick', 'manual_pick', 'marked_irrelevant', 'marked_missing']
    mode: Literal['structured', 'free_text', 'more_like_this', 'browse']
    chosen_footage_id: str | None = None
    rank_of_chosen: int | None = None
    rejected_footage_ids: list[str] = Field(default_factory=list)
    raw_text: str | None = None

class FootageVocabulary(BaseModel):
    vocab_version: str
    clip_count: int
    subjects: list[tuple[str, int]]
    settings: list[tuple[str, int]]
    keywords: list[tuple[str, int]]
    shot_types: dict[str, int]
    moods: dict[str, int]
    topic_tags: list[tuple[str, int]]
```

### 4.8 Quy tắc ngôn ngữ

1. **Kho:** `canonical` luôn tiếng Anh. `original.lang` ghi ngôn ngữ người nhập (`vi` hoặc `en`).
2. **Query do Agent sinh** luôn tiếng Anh. Validator từ chối `visual` không phải tiếng Anh bằng mã `NOT_ENGLISH` để Agent tự sửa. Câu tìm tay tiếng Việt đi qua Normalizer (mục 8.1).
3. **Dịch:** giữ nguyên danh từ riêng, thương hiệu, mã sản phẩm. Từ đặc thù văn hóa giữ dạng `motorbike (xe máy)`. Không thêm chi tiết mà người nhập không nói.
4. **Sparse tiếng Anh:** `tsv_en` dùng config `english`.
5. **Sparse tiếng Việt:** Postgres không có stemmer tiếng Việt và âm tiết đơn như "tai", "nghe" gây nhiễu, nên `tsv_orig` dùng config `simple` kết hợp `unaccent`, và khi build thêm bigram âm tiết (`tai_nghe`) bên cạnh unigram. Query tìm tay áp dụng đúng bước tiền xử lý này.
6. **`output_language`** của dự án (C1) không ảnh hưởng ngôn ngữ của kho hay của query.

### 4.9 Hàm render và tính đối xứng

Clip và query đi qua cùng một hàm `render_embedding_text`, có hai biến thể để A/B ở Phase 0 (`natural` và `labeled`). Chỉ `visual`, `subjects`, `actions`, `setting` vào text embed. `shot_type`, `mood`, `keywords` không vào vector.

```python
def render_embedding_text(visual: str, subjects: list[str], actions: list[str],
                          setting: str, variant: str = 'natural') -> str:
    visual = normalize(visual).rstrip('.')
    if variant == 'natural':
        parts = [visual + '.']
        if subjects: parts.append('Subjects: ' + ', '.join(subjects) + '.')
        if actions:  parts.append('Actions: ' + ', '.join(actions) + '.')
        if setting:  parts.append('Setting: ' + normalize(setting) + '.')
        return ' '.join(parts)
    lines = ['[VISUAL] ' + visual]                      # variant 'labeled'
    if subjects: lines.append('[SUBJECTS] ' + ', '.join(subjects))
    if actions:  lines.append('[ACTIONS] ' + ', '.join(actions))
    if setting:  lines.append('[SETTING] ' + normalize(setting))
    return '\n'.join(lines)
```

- `normalize` làm: Unicode NFC, gộp khoảng trắng, loại phần tử rỗng và trùng trong danh sách, giữ nguyên thứ tự.
- Phía clip dùng `canonical.*`. Với dòng index của segment, `visual_override` thay cho `visual` nếu có.
- Phía query render một chuỗi cho `visual` và mỗi chuỗi cho từng `alt_visuals`; `subjects`, `actions`, `setting` dùng chung.
- Tiền tố riêng của model (kiểu cặp `query:` và `passage:` ở một số họ model) do `EmbeddingProvider` xử lý qua `embed_query` và `embed_passage`, không lộ ra contract.
- `template_variant` được lưu trong `index_rows`. Đổi biến thể là reindex toàn bộ, và engine từ chối search nếu không có dòng nào khớp biến thể hiện hành.

**Ví dụ.** Narration tiếng Việt: `Pin trâu cả ngày, sạc 15 phút đầy một nửa.`

```python
query = {
  'visual': 'close-up of a hand plugging a fast charger into a smartphone, battery percentage rising on the screen',
  'alt_visuals': ['phone screen showing a battery usage chart at 100 percent',
                  'person walking outdoors in the afternoon checking a phone'],
  'subjects': ['hand', 'smartphone', 'charger'], 'actions': ['plugging in', 'charging'],
  'keywords': ['fast charging', 'battery', 'smartphone'], 'shot_type': 'close_up',
}
# render (natural): Close-up of a hand plugging a fast charger into a smartphone, battery percentage
# rising on the screen. Subjects: hand, smartphone, charger. Actions: plugging in, charging.

clip_input_vi = 'cắm sạc điện thoại, cận cảnh, hiện % pin'
clip_canonical = {
  'visual': 'Close-up of a hand plugging a charging cable into a smartphone, battery percentage visible on screen',
  'subjects': ['hand', 'smartphone', 'charging cable'], 'actions': ['plugging in'],
  'keywords': ['charging', 'battery', 'smartphone', 'cable'],
}
```

### 4.10 Lint và validator

Bộ validator và lint nằm trong `packages/contracts` (`validate_footage_query`, `lint_descriptor`) để `agent-service`, `footage-service` và `core-api` dùng chung một luật.

| Mã | Mức | Áp dụng | Quy tắc |
| --- | --- | --- | --- |
| `ENUM` | error | query | `shot_type` hoặc `mood` ngoài danh sách; trả kèm `allowed` |
| `VISUAL_LEN` | error (query), warn (clip) | cả hai | Query: `visual` ngoài 8–40 từ. Clip: dưới 8 từ |
| `NOT_ENGLISH` | error (query), tự dịch (clip) | cả hai | Phát hiện ngôn ngữ không phải tiếng Anh |
| `DIALOGUE_IN_VISUAL` | error | query | Có ngoặc kép lời thoại hoặc câu kêu gọi hành động |
| `LIMIT_EXCEEDED` | error | query | Vượt giới hạn số phần tử của từng trường |
| `ABSTRACT_WORDS` | warn | cả hai | Từ không nhìn thấy được: `beautiful`, `amazing`, `professional`, `modern`, `high-quality`, `đẹp`, `ấn tượng`... |
| `NO_SUBJECT_OR_ACTION` | warn | cả hai | `subjects` và `actions` đều rỗng |
| `MULTI_SCENE_VISUAL` | warn | query | `visual` có dấu hiệu nhiều cảnh nối nhau (`then`, `followed by`, hơn hai mệnh đề) |
| `NORMALIZED` | auto-fix | cả hai | Chữ thường cho keyword, bỏ `#`, trim, loại trùng |

Khi query không hợp lệ, API trả `422` với cấu trúc mà Agent tự sửa được:

```json
{"valid": false,
 "errors": [{"path": "footage_query.shot_type", "code": "ENUM",
             "message": "close_shot không hợp lệ", "allowed": ["close_up", "medium", "wide"]}],
 "warnings": []}
```

### 4.11 Completeness Score

Điểm 0–100 tính khi lưu descriptor, dùng để cảnh báo trên form và lọc ở Library.

| Tiêu chí | Điểm |
| --- | --- |
| `canonical.visual` từ 8 từ trở lên | 30 |
| `canonical_reviewed = true` | 15 |
| `keywords` từ 3 mục trở lên | 15 |
| `subjects` không rỗng | 10 |
| `actions` không rỗng | 10 |
| `setting` không rỗng | 5 |
| `shot_type` khác `unknown` | 5 |
| `mood` khác `unknown` | 5 |
| `original.summary` không rỗng | 5 |

Dưới 70 điểm thì form hiện cảnh báo kèm danh sách trường thiếu, nhưng không chặn lưu.

### 4.12 Migration từ MVP 1

1. Alembic migration thêm cột và bảng mới cho schema `footage` (mục 6).
2. Script `migrate_descriptors_v1_to_v2` chạy một lần, idempotent theo `footage_id`: `original.title` lấy từ `title`, `original.visual` từ `description`, `original.summary` từ `summary`, `original.keywords` từ `tags`, `original.lang` do phát hiện ngôn ngữ. `canonical` sinh bằng bước dịch và chuẩn hóa ở chế độ batch (mục 7.4) với `canonical_source='auto_translated'` và `canonical_reviewed=false`. `shot_type` và `mood` đặt `unknown`, `needs_review=true`. Trường `metadata` cũ được giữ nguyên.
3. Hàm `upgrade_query_v0_to_v2` dùng khi mở kịch bản cũ: `visual` giữ nếu đã là tiếng Anh, còn lại dịch; `keywords`, `min_duration_s`, `orientation` chuyển thẳng; `ext` được giữ trong trường tương thích. Kịch bản v0.1 vẫn đọc được, `upsert_scene` mới ghi v0.2.
4. `TopicConfig` v0.1 lên v0.2: `footage_hints` dạng dict được bọc thành `SearchProfileV1` và nội dung cũ nằm trong `legacy_hints`.
5. Trong suốt MVP 2, API nhận cả `schema_version` 0.1 và 0.2.
6. Đường lùi: đặt `ENGINE_IMPL=v0` thì mọi search quay về `SearchV0Adapter` mà không cần đảo dữ liệu.

## 5. Hướng dẫn nhập metadata cho người dùng

Chất lượng mô tả nhập tay là trần của cả hệ thống: engine tốt đến đâu cũng không tìm được thứ mà mô tả không nói tới. Hướng dẫn này hiện ngay trên form Library và là tài liệu cho người nhập. Mục tiêu là dưới 60 giây cho mỗi clip.

1. **Tả cái camera thấy,** 1–2 câu, 8–40 từ: chủ thể, hành động, bối cảnh.
2. **Cụ thể hơn là nhiều tính từ.** Viết "tay đặt cốc cà phê đá lên bàn gỗ cạnh laptop", không viết "cảnh quán cà phê rất đẹp".
3. **Không đánh giá, không quảng cáo** ("chuyên nghiệp", "ấn tượng", "đẳng cấp"). Những từ này không nhìn thấy được và làm loãng vector.
4. **Một clip, một ý chính.** Clip có nhiều cảnh khác hẳn nhau thì tách file. Nếu không tách, mô tả cảnh chính và ghi các cảnh còn lại vào `summary`.
5. **Keywords là từ mà người khác sẽ gõ để tìm clip này:** danh từ vật thể, hành động, thương hiệu, gồm cả cách gọi khác nhau ("sạc", "cắm sạc", "charger"). Từ 3 đến 10 từ.
6. **`shot_type` và `mood` chỉ chọn khi chắc.** Không chắc thì để `unknown`.
7. **Chữ hiện trên màn hình** (tên app, giá, nhãn) ghi nguyên văn vào `on_screen_text`.

| Mô tả tệ | Vì sao tệ | Mô tả tốt |
| --- | --- | --- |
| Cảnh quán cà phê đẹp, rất chill | Đánh giá, không có vật thể | Cận cảnh cốc cà phê đá trên bàn gỗ cạnh laptop, nắng chiếu qua cửa sổ |
| Review tai nghe | Tên hoạt động, không phải hình | Người đeo tai nghe chụp tai màu đen đi bộ trên vỉa hè đông người |
| Sạc nhanh siêu đỉnh | Quảng cáo | Cận cảnh tay cắm cáp sạc vào điện thoại, màn hình hiện phần trăm pin |
| Nhiều cảnh trong bếp | Nhiều ý trong một clip | Tách thành các clip: người thái hành, nồi nước sôi, đĩa món ăn đã bày |

**Năm câu tự kiểm trước khi lưu:**

- Người chưa xem clip có hình dung ra khung hình không?
- Có chủ thể và một hành động hoặc trạng thái rõ ràng không?
- Còn từ nào chỉ là cảm nhận không?
- Keywords có chứa từ mình sẽ gõ khi cần đúng clip này không?
- Bản `canonical` tiếng Anh hiện bên phải có đúng ý không (với người nhập tiếng Việt)?

Để nhập 50–150 clip nhanh, form có sao chép từ clip trước, áp dụng hàng loạt `topic_tags` và `setting` cho nhiều clip đã chọn, tự lưu nháp và phím tắt (mục 11.1).

## 6. Mô hình dữ liệu

Mọi bảng mới thuộc schema `footage` (do `footage-service` sở hữu), trừ phần mở rộng `core.scene_footage` do `core-api` sở hữu. Mỗi service tự quản lý Alembic của schema mình, và không có khóa ngoại hay JOIN chéo schema.

### 6.1 Mở rộng `footage.items`

```sql
ALTER TABLE footage.items
  ADD COLUMN descriptor JSONB,                                -- FootageDescriptorV2, nguồn sự thật
  ADD COLUMN descriptor_hash TEXT,
  ADD COLUMN index_status TEXT NOT NULL DEFAULT 'none',       -- none | pending | indexed | stale | failed
  ADD COLUMN needs_review BOOLEAN NOT NULL DEFAULT FALSE,
  ADD COLUMN metadata_suspect BOOLEAN NOT NULL DEFAULT FALSE, -- bật bởi Visual verify hoặc feedback
  ADD COLUMN completeness SMALLINT,
  ADD COLUMN keyframe_count INT NOT NULL DEFAULT 0,
  ADD COLUMN usage_count INT NOT NULL DEFAULT 0;
```

`metadata` (C4 v0.1) và `search_tsv` được giữ nguyên cho `SearchV0Adapter` đến hết MVP 2.

### 6.2 `footage.index_rows`: dữ liệu tìm kiếm dẫn xuất

```sql
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS unaccent;

CREATE TABLE footage.index_rows (
  row_id TEXT PRIMARY KEY,
  footage_id TEXT NOT NULL REFERENCES footage.items(id) ON DELETE CASCADE,
  kind TEXT NOT NULL DEFAULT 'primary',          -- primary | segment | learned
  segment_start_s DOUBLE PRECISION, segment_end_s DOUBLE PRECISION,
  contract_version TEXT NOT NULL,
  embedding_model TEXT NOT NULL,
  template_variant TEXT NOT NULL,                -- natural | labeled
  embedding_text TEXT NOT NULL,
  embedding vector(1024) NOT NULL,               -- khớp số chiều của model được chọn
  tsv_en tsvector NOT NULL,
  tsv_orig tsvector NOT NULL,
  shot_type TEXT NOT NULL, mood TEXT NOT NULL,
  orientation TEXT NOT NULL, duration_s DOUBLE PRECISION NOT NULL,
  topic_tags TEXT[] NOT NULL DEFAULT '{}',
  facets JSONB NOT NULL DEFAULT '{}',
  source TEXT NOT NULL,
  needs_review BOOLEAN NOT NULL DEFAULT FALSE,
  is_active BOOLEAN NOT NULL DEFAULT TRUE,
  indexed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_ir_vec ON footage.index_rows USING hnsw (embedding vector_cosine_ops)
  WITH (m = 16, ef_construction = 64);
CREATE INDEX idx_ir_tsv_en ON footage.index_rows USING gin (tsv_en);
CREATE INDEX idx_ir_tsv_orig ON footage.index_rows USING gin (tsv_orig);
CREATE INDEX idx_ir_filter ON footage.index_rows (is_active, orientation, duration_s);
CREATE INDEX idx_ir_footage ON footage.index_rows (footage_id);
CREATE INDEX idx_ir_tags ON footage.index_rows USING gin (topic_tags);
```

- Các cột lọc được denormalize vào `index_rows` để search không phải JOIN.
- Với dưới khoảng 1000 dòng, quét chính xác đã đủ nhanh. HNSW vẫn được tạo để không phải đổi code khi kho lớn.
- `kind='segment'` và `kind='learned'` chỉ được ghi ở Phase 4. Mỗi clip luôn có đúng một dòng `primary`.

### 6.3 Các bảng hỗ trợ

```sql
CREATE TABLE footage.keyframes (
  footage_id TEXT NOT NULL REFERENCES footage.items(id) ON DELETE CASCADE,
  idx INT NOT NULL, t_s DOUBLE PRECISION NOT NULL, s3_key TEXT NOT NULL,
  is_scene_cut BOOLEAN NOT NULL DEFAULT FALSE,
  image_embedding vector(768),                   -- NULL cho đến khi bật kênh ảnh
  PRIMARY KEY (footage_id, idx)
);

CREATE TABLE footage.search_events (
  request_id TEXT PRIMARY KEY,
  mode TEXT NOT NULL, profile TEXT NOT NULL,
  project_id TEXT, scene_id TEXT, topic_id TEXT,
  request JSONB NOT NULL, parsed_query JSONB,
  candidates JSONB NOT NULL,                     -- footage_id, score, verdict, breakdown
  coverage TEXT NOT NULL,
  stages_run TEXT[] NOT NULL, stages_skipped JSONB NOT NULL DEFAULT '{}',
  latency_ms INT NOT NULL,
  llm_calls JSONB NOT NULL DEFAULT '[]', llm_cost_usd NUMERIC(10,5) NOT NULL DEFAULT 0,
  index_epoch BIGINT NOT NULL, calibration_id TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_se_scene ON footage.search_events (project_id, scene_id, created_at DESC);

CREATE TABLE footage.search_feedback (
  id TEXT PRIMARY KEY,
  request_id TEXT NOT NULL REFERENCES footage.search_events(request_id),
  project_id TEXT, scene_id TEXT,
  feedback_type TEXT NOT NULL,    -- top1_pick | non_top1_pick | manual_pick | marked_irrelevant | marked_missing
  mode TEXT NOT NULL,
  chosen_footage_id TEXT, rank_of_chosen INT,
  rejected_footage_ids JSONB NOT NULL DEFAULT '[]',
  raw_text TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE footage.prefetch_results (
  project_id TEXT NOT NULL, script_version INT NOT NULL, scene_id TEXT NOT NULL,
  request_id TEXT NOT NULL, result JSONB NOT NULL, index_epoch BIGINT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  PRIMARY KEY (project_id, script_version, scene_id)
);

CREATE TABLE footage.llm_cache (
  cache_key TEXT PRIMARY KEY,                    -- hash(kind, model, prompt_version, input)
  kind TEXT NOT NULL,                            -- normalize | translate | rerank_b | visual_verify
  value JSONB NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE footage.calibration (
  id TEXT PRIMARY KEY,
  embedding_model TEXT NOT NULL, template_variant TEXT NOT NULL,
  pipeline_config JSONB NOT NULL,
  t_low DOUBLE PRECISION NOT NULL, t_high DOUBLE PRECISION NOT NULL,
  dev_report JSONB NOT NULL, is_active BOOLEAN NOT NULL DEFAULT FALSE,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE footage.reindex_runs (
  run_id TEXT PRIMARY KEY, scope JSONB NOT NULL,
  total INT NOT NULL, done INT NOT NULL DEFAULT 0, failed INT NOT NULL DEFAULT 0,
  started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), finished_at TIMESTAMPTZ
);

CREATE TABLE footage.settings (key TEXT PRIMARY KEY, value JSONB NOT NULL);  -- index_epoch, vocab_version
```

`index_epoch` là bộ đếm tăng mỗi khi `index_rows` thay đổi. `search_events` và `prefetch_results` ghi lại epoch lúc tạo, nên UI biết kết quả prefetch đã cũ so với kho hiện tại.

### 6.4 Mở rộng `core.scene_footage`

```sql
ALTER TABLE core.scene_footage
  ADD COLUMN selected_rank INT,           -- vị trí của clip trong danh sách lúc người dùng chọn
  ADD COLUMN selection_via TEXT,          -- structured | free_text | more_like_this | browse | mock
  ADD COLUMN search_request_id TEXT,      -- tham chiếu footage.search_events, không có FK chéo schema
  ADD COLUMN search_snapshot JSONB;       -- query, top candidates và coverage tại thời điểm chọn
```

### 6.5 Lưu giữ dữ liệu

`search_events` giữ 90 ngày, riêng các event có feedback giữ lâu dài vì là nguyên liệu cho golden set. `llm_cache` hết hạn sau 30 ngày; khóa cache đã gồm phiên bản prompt nên đổi prompt không dùng nhầm kết quả cũ.

## 7. Pipeline Ingest và Index

Ingest nâng cấp từ luồng MVP 1: upload và xử lý FFmpeg giữ nguyên, thêm keyframe, thêm bước chuẩn hóa `canonical`, rồi index. Việc index nằm trong `footage-service` (một đường code duy nhất), còn `media-worker` chỉ làm nền khi cần retry hoặc reindex hàng loạt.

### 7.1 Luồng tổng quát và trạng thái index

1. Người dùng upload file kèm descriptor qua `POST /api/footage` (như MVP 1). `footage-service` tạo `footage.items(status='processing', index_status='none')`, lưu file vào MinIO và publish `FootageIngestJob`, trả `202`.
2. `media-worker` chạy ffprobe, thumbnail, proxy và trích keyframe (mục 7.2), rồi gọi `PATCH /internal/footage/{id}/ingest-result`.
3. Khi `status='ready'` và descriptor hợp lệ, `footage-service` gọi `maybe_index(footage_id)`: chuẩn hóa `canonical` nếu cần (mục 7.4), render, embed, ghi `index_rows` (mục 7.5).
4. Người dùng có thể sửa descriptor bất cứ lúc nào. Hash đổi thì clip chuyển `stale` và được index lại ngay.

`maybe_index` idempotent và được gọi từ hai nơi: khi ingest xong và khi lưu descriptor, nên thứ tự hai việc này không quan trọng.

| `index_status` | Ý nghĩa |
| --- | --- |
| `none` | Chưa đủ điều kiện: clip chưa `ready` hoặc chưa có descriptor hợp lệ |
| `pending` | Đủ điều kiện, đang chờ index (đang trong queue hoặc bước ngoài tạm thời lỗi) |
| `indexed` | Có dòng index khớp `descriptor_hash`, `contract_version`, `embedding_model` và `template_variant` hiện hành |
| `stale` | Descriptor hoặc phiên bản index hiện hành đã đổi. Dòng cũ vẫn tìm được đến khi dòng mới thay thế |
| `failed` | Quá 3 lần retry, nằm trong DLQ. Library hiện nút thử lại |

### 7.2 Keyframe và điểm đổi cảnh

`media-worker` trích `N = min(8, max(3, ceil(duration_s / 4)))` keyframe: ưu tiên các khung có điểm đổi cảnh (`select='gt(scene,0.3)'` của FFmpeg), thiếu thì bù bằng các khung cách đều. Mỗi khung resize cạnh dài 768 px, JPEG chất lượng 80, lưu vào bucket `footage-thumb` tại `{footage_id}/kf_{i}.jpg`. Kết quả ingest được mở rộng:

```python
class KeyframeInfo(BaseModel):
    idx: int
    t_s: float
    s3_key: str
    is_scene_cut: bool = False

class FootageIngestResultEvent(BaseModel):          # mở rộng từ MVP 1
    # ... các trường của MVP 1 giữ nguyên ...
    keyframes: list[KeyframeInfo] = Field(default_factory=list)
    scene_cuts_s: list[float] = Field(default_factory=list)
```

Keyframe phục vụ ba việc: hiển thị dải ảnh ở Library, đầu vào cho Visual verify (mục 8.9) và cho VLM gợi ý mô tả (mục 7.6). `scene_cuts_s` là nguyên liệu cho segment ở Phase 4.

### 7.3 Nhập và lưu descriptor

`PUT /internal/footage/{id}/descriptor` thực hiện theo thứ tự: validate `FootageDescriptorV2` (nhận cả `FootageMetadataV0` và chuyển đổi theo mục 4.12), chạy lint (mục 4.10), tính `completeness` và `needs_review`, tính `descriptor_hash`, lưu vào `footage.items.descriptor`, rồi gọi `maybe_index`. Lint chỉ cảnh báo, không chặn lưu. Lỗi cấu trúc (thiếu `visual`, enum sai) trả `422` theo định dạng ở mục 4.10.

### 7.4 Canonicalize: dịch và chuẩn hóa sang tiếng Anh

Bước này chạy khi `original.lang='vi'` hoặc khi chưa có `canonical`.

- **Gọi LLM** bằng `LLM_FAST_MODEL`, nhiệt độ 0, đầu vào gồm các trường `original`, `topic_tags` và khoảng 50 keyword phổ biến nhất của kho (để dùng cách gọi thống nhất giữa các clip). Đầu ra là JSON đúng `CanonicalText`, được kiểm bằng Pydantic, thử sửa một lần nếu sai cấu trúc.
- **Quy tắc trong prompt:** chỉ tả những gì mô tả gốc nói, không thêm chi tiết; giữ nguyên danh từ riêng và thương hiệu; từ đặc thù văn hóa giữ dạng song ngữ như `motorbike (xe máy)`; bỏ từ đánh giá và quảng cáo; `visual` là 1–2 câu tả khung hình.
- **Cache** theo hash của đầu vào, phiên bản prompt và model, nên lưu lại không đổi gì thì không tốn thêm một lần gọi.
- **Duyệt:** panel bên phải form hiện bản tiếng Anh cạnh bản gốc. Người dùng sửa trực tiếp rồi đánh dấu *Đã duyệt* (`canonical_reviewed=true`). Chưa duyệt thì clip vẫn được index nhưng mang cờ `needs_review`.
- **Khi LLM lỗi:** descriptor vẫn được lưu, `index_status='pending'` và job được retry. Người dùng có thể tự nhập `canonical` bằng tay để clip lên chỉ mục ngay, không phụ thuộc LLM.
- **Chế độ batch** (dùng ở migration): tối đa 4 request song song, có giới hạn tốc độ, ghi tiến độ vào log.

### 7.5 Build index

`IndexingService.index(footage_id, force=False)` làm các bước sau trong một transaction cho phần ghi DB:

1. Đọc descriptor. Bỏ qua nếu đã có dòng khớp `descriptor_hash`, `contract_version`, `embedding_model`, `template_variant` (trừ khi `force`).
2. Render `embedding_text` bằng `render_embedding_text` (mục 4.9).
3. Gọi `EmbeddingProvider.embed_passage`. Đây là bước ngoài duy nhất có thể lỗi tạm thời.
4. Dựng hai `tsvector` có trọng số:

```sql
-- tsv_en (config 'english')
setweight(to_tsvector('english', :keywords_en), 'A') ||
setweight(to_tsvector('english', :subjects_actions_en), 'B') ||
setweight(to_tsvector('english', :visual_en), 'C') ||
setweight(to_tsvector('english', :setting_en), 'D')

-- tsv_orig (config 'simple' + unaccent, đã thêm bigram âm tiết)
setweight(to_tsvector('simple', unaccent(lower(:orig_keywords_bi))), 'A') ||
setweight(to_tsvector('simple', unaccent(lower(:orig_title_onscreen_bi))), 'B') ||
setweight(to_tsvector('simple', unaccent(lower(:orig_visual_summary_bi))), 'C')
```

5. Ghi dòng `primary` (xóa dòng cũ cùng `kind` rồi chèn dòng mới), cập nhật `items.index_status='indexed'` và `descriptor_hash`, tăng `index_epoch` và `vocab_version`.

Nếu bước 3 lỗi: đặt `index_status='pending'`, publish `FootageIndexJob` để retry. Dòng index cũ (nếu có) vẫn phục vụ search cho đến khi dòng mới thay thế, nên người dùng không thấy clip biến mất.

### 7.6 VLM gợi ý mô tả (tùy chọn, sau cờ `ENABLE_VLM_SUGGEST`)

Nút *Gợi ý mô tả từ hình* ở form gọi `POST /api/footage/{id}/suggest-descriptor`. `footage-service` lấy tối đa 4 keyframe (cạnh dài 512 px), gửi cho model có vision (`LLM_STRONG_MODEL`) cùng hướng dẫn ở mục 5, và nhận về nháp gồm `CanonicalText`, `shot_type`, `mood`. Nháp không được lưu: nó điền vào form để người dùng sửa. Khi lưu, `canonical_source='vlm_suggested'` nếu người dùng giữ phần lớn nháp, còn `canonical_reviewed` chỉ bằng `true` khi người dùng tick *Đã duyệt*. Chi phí mỗi lần gọi được ghi vào log. Người dùng muốn nhập tay hoàn toàn thì tắt cờ, các bước khác không phụ thuộc.

### 7.7 Reindex

Reindex cần khi đổi `TEMPLATE_VARIANT`, `EMBEDDING_MODEL` hoặc `contract_version`, hoặc khi người dùng bấm nút ở Library.

- `POST /api/footage/reindex` nhận `scope` là `stale`, `all` hoặc danh sách id, tạo một dòng trong `reindex_runs`, chia lô 16 clip và publish `FootageReindexJob` lên `footage.reindex`.
- Worker gọi `POST /internal/footage/{id}/index?force=true`, cập nhật `done`/`failed` của run. Mỗi clip thay dòng index theo kiểu nguyên tử.
- Trong lúc reindex, dòng cũ vẫn phục vụ search. Khi run kết thúc, tăng `index_epoch`.
- **Đổi sang model khác số chiều vector:** tạo bảng `index_rows_next` cùng cấu trúc với cột vector số chiều mới, reindex vào đó, rồi đổi tên bảng trong một transaction. Không `ALTER` cột đang chạy.

### 7.8 Queue và event

Tất cả queue dùng exchange `media.direct`, DLX `media.dlx` và `prefetch_count=2` như MVP 1.

| Queue | Producer | Consumer | Payload | Retry | DLQ |
| --- | --- | --- | --- | --- | --- |
| `footage.ingest` (từ MVP 1) | `footage-service` | `media-worker` | `FootageIngestJob` | 3 lần | `footage.ingest.dlq` |
| `footage.index` | `footage-service` | `media-worker` | `FootageIndexJob` | 3 lần, backoff 10 s / 60 s / 300 s | `footage.index.dlq` |
| `footage.reindex` | `footage-service` | `media-worker` | `FootageReindexJob` | 3 lần | `footage.reindex.dlq` |

```python
class FootageIndexJob(BaseModel):
    job_id: str
    footage_id: str
    descriptor_hash: str
    contract_version: str
    embedding_model: str
    template_variant: str
    force: bool = False

class FootageReindexJob(BaseModel):
    run_id: str
    footage_id: str
    contract_version: str
    embedding_model: str
    template_variant: str
```

Handler luôn kiểm lại hash và phiên bản hiện hành trước khi làm, nên message trùng hoặc đến muộn là vô hại. Sau lần retry thứ ba, `media-worker` gọi callback đặt `index_status='failed'` trước khi `nack(requeue=False)` đẩy vào DLQ, giống cách `footage.ingest` đang làm ở MVP 1.

## 8. Pipeline Search

Một request đi qua tối đa 12 tầng (đánh số 0–11). `profile` của request (mục 8.12) quyết định tầng nào chạy, và mọi tầng đắt đều nằm sau feature flag. Các tầng 0–3 nằm ở mục 8.1–8.4, tầng 4 và 5 ở mục 8.5, các tầng 6–11 ở mục 8.6–8.11.

```text
Request (structured | free_text | more_like_this)
 [0]  Normalize        free_text: LLM biến câu gõ thành SceneVisualQueryV2 (vi -> en)
 [1]  Validate + Lint  lỗi máy đọc được; gộp avoid_default của profile
 [2]  Hard filter      is_active, status ready, độ dài tối thiểu, chip người dùng chọn
 [3]  Multi-query      visual + alt_visuals -> tối đa 3 vector
 [4]  Retrieval        dense x N, sparse EN, sparse gốc -> top-30 mỗi danh sách
 [5]  Fusion           weighted RRF -> top-30
 [6]  Boost/Penalty    shot_type, mood, topic_tags, must_have, avoid, orientation, duration
 [7]  Rerank A         cross-encoder: top-20 -> top-8                       (flag)
 [8]  Rerank B         LLM listwise: top-8 -> top-5, verdict + lý do         (flag)
 [9]  Visual verify    VLM xem keyframe top-3 khi weak/biên hoặc Deep verify (flag)
 [10] Assignment       chỉ batch: gán clip toàn cục cho các scene
 [11] Coverage         ngưỡng hiệu chuẩn + verdict -> good / weak / missing
```

### 8.1 Tầng 0: Normalize (chỉ cho `free_text`)

- **Câu ngắn (tối đa 3 từ):** không sáng tác. `visual` là bản dịch sát nghĩa của cụm từ, `keywords` là các từ chính, không tự điền `shot_type` hay `mood`.
- **Câu dài hơn:** LLM tạo `SceneVisualQueryV2` đầy đủ. Được điền `shot_type` khi người dùng nói rõ ("cận cảnh", "toàn cảnh", "từ trên cao").
- **Đầu vào prompt:** câu gốc, `preferred_terms` của profile, 60 từ phổ biến nhất trong `footage_vocabulary`, và quy tắc ở mục 4.8. **Đầu ra:** JSON đúng contract. Dùng `LLM_FAST_MODEL`, nhiệt độ 0, timeout 1.5 s, cache theo hash của (câu gõ, `topic_id`, `vocab_version`).
- **Đường tắt (raw path):** song song với Normalizer, engine luôn chạy ngay dense trên chính câu gõ (model đa ngôn ngữ) và sparse gốc trên câu gõ đã tiền xử lý. Nhờ đó người dùng thấy kết quả thô trong dưới 0.8 s. Khi Normalizer xong thì kết quả được thay bằng bản chính xác hơn.
- Normalizer lỗi hoặc quá thời gian thì giữ kết quả raw và ghi `stages_skipped['normalize']`.

### 8.2 Tầng 1: Validate và Lint

- `structured`: chạy `validate_footage_query`. Có lỗi thì trả `422` theo định dạng ở mục 4.10.
- `free_text`: output của Normalizer đi qua cùng validator. Nếu lỗi thì sửa tự động một lần, vẫn lỗi thì dùng raw path.
- Gộp `avoid_default` của profile vào `avoid` (tối đa 5, ưu tiên `avoid` của query), chuẩn hóa keyword (chữ thường, bỏ `#`, loại trùng). Kết quả là `parsed_query` trả về cho UI.

### 8.3 Tầng 2: Hard filter

| Điều kiện | Khi nào áp dụng | Ghi chú |
| --- | --- | --- |
| `is_active` và `items.status='ready'` | Luôn luôn |  |
| `duration_s >= 0.75 x est_duration_s` | Khi có `est_duration_s` | Khớp luật auto-fit của Edit v0 ở MVP 4. `allow_short=true` hoặc `min_duration_s` sẽ ghi đè |
| `orientation = X` | Chỉ khi `orientation_strict` hoặc profile là `strict` | Mặc định không loại, chỉ phạt nhẹ (mục 8.6), vì Edit ở MVP 4 có `crop_mode='fit_blur_bg'` |
| `shot_types`, `moods`, `topic_tags`, `facets`, `source` | Chỉ khi người dùng chọn chip |  |
| `footage_id` không nằm trong `exclude_footage_ids` | Luôn luôn | Clip đã bị đánh dấu *Không phù hợp* ở scene này |

Hướng đích suy ra từ `aspect_ratio`: `9:16` là `vertical`, `16:9` là `horizontal`, `1:1` là `square`.

### 8.4 Tầng 3: Multi-query

`queries = [visual] + alt_visuals`. Mỗi chuỗi được render theo mục 4.9 và embed trong một lần gọi batch qua `embed_query`. Trọng số của query chính là 1.0, mỗi biến thể là 0.6 (mục 8.5). Tầng này nằm sau cờ `ENABLE_MULTI_QUERY`.

### 8.5 Tầng 4 và 5: Retrieval và fusion

**Dense.** Với mỗi vector query lấy top-30 theo cosine:

```sql
SELECT row_id, footage_id, 1 - (embedding <=> :qvec) AS sim
FROM footage.index_rows
WHERE is_active AND duration_s >= :min_dur
  AND (:orientation IS NULL OR orientation = :orientation)
  AND footage_id <> ALL(:excluded)
ORDER BY embedding <=> :qvec
LIMIT 30;
```

**Sparse tiếng Anh.** Dựng `tsquery` theo kiểu OR từ `keywords`, `must_have`, `subjects`, `actions` (cụm nhiều từ nối bằng `<->`), rồi xếp hạng bằng `ts_rank_cd` có chuẩn hóa độ dài. Hàm `build_tsquery(terms)` làm sạch ký tự đặc biệt trước khi nối bằng `|`.

```sql
SELECT row_id, footage_id, ts_rank_cd(tsv_en, to_tsquery('english', :q_en), 32) AS rank
FROM footage.index_rows
WHERE tsv_en @@ to_tsquery('english', :q_en)   -- cùng các điều kiện lọc như dense
ORDER BY rank DESC
LIMIT 30;
```

**Sparse gốc.** Chỉ chạy khi có câu của người dùng (`free_text`). Dùng `tsv_orig` với đúng bước tiền xử lý bigram và `unaccent` như lúc index.

**Ghi chú pgvector.** Với kho vài trăm dòng, quét chính xác là đủ. Khi dùng HNSW kèm filter, đặt `hnsw.ef_search = 80` và bật `hnsw.iterative_scan` (pgvector 0.8 trở lên) để filter không làm hụt kết quả.

**Fusion bằng Reciprocal Rank Fusion** có trọng số theo từng danh sách:

```latex
\mathrm{RRF}(d) = \sum_{l \in L} \frac{w_l}{k + \mathrm{rank}_l(d)}, \qquad k = 60
```

| Danh sách | Trọng số khởi điểm |
| --- | --- |
| Dense của query chính | 1.0 |
| Dense của mỗi `alt_visual` | 0.6 |
| Sparse tiếng Anh | 0.5 |
| Sparse gốc | 0.3 |

Khi một clip có nhiều dòng index (segment ở Phase 4) thì giữ dòng tốt nhất và ghi lại `segment` của nó. Kết quả là top-30 clip. Trọng số được tune bằng lưới nhỏ trên tập dev (mục 12.4), không tune trên tập test.

### 8.6 Tầng 6: Boost và penalty

Các hệ số nhân vào điểm RRF. Giá trị dưới đây là mặc định để tune bằng eval, và từng hệ số được ghi vào `Candidate.breakdown`.

| Điều kiện | Hệ số |
| --- | --- |
| `shot_type` của query khớp clip | × 1.08 |
| Query có `shot_type`, clip có `shot_type` khác và khác `unknown` | × 0.95 |
| `mood` khớp | × 1.04 |
| Clip có `topic_tags` trùng `boost_topic_tags` | × 1.05 |
| Có đủ mọi mục `must_have` trong `canonical` | × 1.10 |
| Thiếu mỗi mục `must_have` | × 0.85 mỗi mục, sàn × 0.6 |
| `avoid` xuất hiện trong `embedding_text` | × 0.5 |
| Hướng clip khớp hướng đích / khác hướng đích (chế độ `prefer`) | × 1.05 / × 0.92 |
| `duration_s >= est_duration_s` | × 1.03 |

Sau khi nhân, chia cho điểm lớn nhất để `score` nằm trong khoảng 0–1. Clip `needs_review` không bị phạt, chỉ gắn cờ để UI hiển thị.

### 8.7 Tầng 7: Rerank A (cross-encoder)

- **Điều kiện:** cờ `ENABLE_RERANK_A` bật và `inference-service` còn sống.
- **Đầu vào:** top-20 sau boost. Mỗi cặp gồm `visual` kèm `must_have` của query, và `embedding_text` của clip. Gọi `POST /rerank`.
- **Kết hợp:** `final = α × norm(rerank) + (1 − α) × norm(boosted)` với min-max trong top-20, α mặc định 0.7 và được tune trên dev. Giữ top-8.
- **Model:** chọn bằng ablation, ứng viên mặc định là một cross-encoder đa ngôn ngữ cùng họ với model embedding. Độ trễ ước lượng 200–600 ms cho 20 cặp trên CPU, cần đo thực tế ở Phase 3.

### 8.8 Tầng 8: Rerank B (LLM listwise)

- **Điều kiện:** cờ `ENABLE_RERANK_B` bật và profile là `verify` hoặc `manual`.
- **Đầu vào:** `narration` tiếng Việt của scene, `parsed_query` tiếng Anh và 8 ứng viên, mỗi ứng viên gồm `id`, `original.title`, `canonical.visual`, `subjects`, `actions`, `shot_type`, `mood`, `duration_s`.
- **Quy tắc trong prompt:** chỉ đánh giá dựa trên mô tả đã cho, không suy diễn thêm. `match` nghĩa là đáp ứng `visual` và mọi `must_have`. `partial` là đúng ý nhưng thiếu hoặc lệch một yếu tố. `mismatch` là sai chủ thể hoặc vi phạm `avoid` hay `must_have`. Xếp hạng theo mức hợp với narration. `reason` tối đa 20 từ, bằng tiếng Việt để hiển thị thẳng cho người dùng.
- **Đầu ra:** JSON gồm mảng `ranking`, mỗi phần tử có `id`, `verdict`, `reason`, tốt nhất đứng đầu. Kiểm bằng Pydantic. `id` lạ bị bỏ qua, ứng viên bị LLM bỏ sót xuống cuối với `verdict='unverified'`.
- **Thông số:** `LLM_STRONG_MODEL`, nhiệt độ 0, timeout 6 s, cache theo hash của (query, danh sách `descriptor_hash` của ứng viên, phiên bản prompt).
- **Kết hợp:** thứ tự cuối theo `ranking` của LLM; `score` giữ từ các bước trước; `verdict` và `reason` được gắn vào ứng viên và trở thành `reasons` hiển thị ở UI.
- **Chi phí:** khoảng một lần gọi cho mỗi scene với vài nghìn token đầu vào (ước lượng, được đo và ghi vào `search_events.llm_cost_usd`).

### 8.9 Tầng 9: Visual verify

Tầng này kiểm bằng mắt, mục đích là bắt metadata sai và tăng độ chính xác của `missing`.

- **Điều kiện:** cờ `ENABLE_VISUAL_VERIFY` bật, và một trong ba trường hợp: (a) coverage tạm thời là `weak` hoặc điểm top-1 nằm giữa `T_low` và `T_high` hoặc top-1 có `verdict='partial'`; (b) người dùng bấm *Deep verify*; (c) prefetch cho scene `weak`. Tự động tối đa 10 lượt cho mỗi project, bấm tay thì không giới hạn.
- **Đầu vào:** top-3 ứng viên, mỗi ứng viên tối đa 3 keyframe (512 px) cùng `parsed_query` tiếng Anh.
- **Đầu ra cho mỗi ứng viên:** `observed` (một câu tả điều model nhìn thấy), `verdict` (`match`, `partial`, `mismatch`) và `missing_elements`. Dùng `LLM_STRONG_MODEL` có vision, timeout 10 s, cache theo (`footage_id`, hash query, `descriptor_hash`).
- **Hợp nhất:** nếu VLM nói `mismatch` trong khi Rerank B nói `match` thì `verdict` bị hạ theo VLM và ứng viên gắn cờ `metadata_suspect`. Engine không tự sửa clip. `items.metadata_suspect` chỉ bật khi có từ hai lần mâu thuẫn hoặc người dùng xác nhận, và Library đưa clip đó vào danh sách cần rà soát.
- **Quyền riêng tư:** keyframe chỉ được gửi ra ngoài khi cờ bật (mục 14.4).

### 8.10 Tầng 10: Assignment (chỉ batch)

Áp dụng cho `search_batch(assign=True)`, tức `probe` và prefetch cho cả kịch bản. Ma trận chi phí là `-score` của top-5 mỗi scene, giải bằng `scipy.optimize.linear_sum_assignment` để mỗi clip chỉ được đề xuất cho một scene nếu có thể. Nếu số ứng viên khả dụng ít hơn số scene, hoặc chỉ có một clip đủ tốt cho nhiều scene, cho phép lặp nhưng nhân điểm 0.7 cho lần lặp và gắn cờ `reused_in_script`. Assignment chỉ đưa ứng viên được gán lên đầu; phần còn lại của top-k giữ nguyên thứ tự để người dùng vẫn tự chọn được.

### 8.11 Tầng 11: Coverage

Hai ngưỡng `T_low` và `T_high` được hiệu chuẩn trên tập dev (mục 12.5), lưu trong `footage.calibration` cùng cấu hình pipeline đã dùng. Đổi model, template hay cờ tầng thì phải hiệu chuẩn lại.

| Tình huống | `good` | `missing` | `weak` |
| --- | --- | --- | --- |
| Đã có verdict (tầng 8 hoặc 9) | Top-1 là `match` | Mọi ứng viên top-5 là `mismatch` và `score` top-1 dưới `T_high` | Còn lại |
| Chưa có verdict (profile `probe`) | `score` top-1 từ `T_high` trở lên | `score` top-1 dưới `T_low` | Còn lại |

`missing_terms` được tính không cần LLM: với mỗi thuật ngữ trong `subjects`, `must_have`, `keywords` của query, một câu SQL gộp đếm số clip còn hoạt động có `tsv_en` chứa thuật ngữ đó. Thuật ngữ có 0 clip được liệt kê trong kết quả. Đây là nền cho trường `why_weak` của `probe_footage` (mục 10.2), kiểu "kho có cận cảnh sạc nhưng không có cảnh ngoài trời".

### 8.12 Profile và ngân sách thời gian

| Profile | Tầng chạy | Dùng cho | Ngân sách p95 |
| --- | --- | --- | --- |
| `probe` | 1–6, 10, 11 (thêm tầng 7 nếu còn ngân sách) | Agent kiểm tra độ phủ cả kịch bản | ≤ 1.5 s cho batch 8 scene |
| `verify` | 0 (nếu `free_text`), 1–8, 9 theo điều kiện, 10, 11 | Ứng viên ở màn Verify. Prefetch nền ngay khi approve kịch bản | Có sẵn trước khi mở scene; gọi trực tiếp ≤ 4 s |
| `manual` | 0–8, 11; tầng 9 chỉ khi *Deep verify* | Tìm tay | Kết quả thô ≤ 0.8 s, đã rerank ≤ 4 s |

Ngân sách theo tầng (ước lượng, được đo lại ở Phase 3): Normalizer 0.4–1.2 s; embed query batch 30–80 ms; SQL dense và sparse 20–60 ms; fusion và boost dưới 10 ms; Rerank A 200–600 ms; Rerank B 1–3 s; Visual verify 3–8 s. `search_batch` chạy các scene song song với tối đa 4 request đồng thời và embed gộp một lần.

### 8.13 Suy giảm êm

| Sự cố | Hành vi |
| --- | --- |
| `inference-service` không phản hồi | Bỏ dense và Rerank A, chạy sparse tiếng Anh và sparse gốc, ghi `stages_skipped`, UI hiện banner đang tìm bằng từ khóa |
| LLM lỗi hoặc quá thời gian | Bỏ tầng 0, 8, 9. `free_text` dùng raw path. Coverage chỉ dựa vào ngưỡng điểm |
| VLM lỗi | Bỏ tầng 9, giữ verdict của tầng 8 |
| Không có dòng index khớp phiên bản hiện hành | `structured` và `probe` trả `409` kèm yêu cầu reindex. `manual` dùng `SearchV0Adapter` và hiện banner |
| Postgres quá thời gian | Trả `503`, không trả kết quả một phần |
| Không còn ứng viên sau filter | Trả `coverage='missing'` kèm gợi ý nới filter (`allow_short`, bỏ chip) |

## 9. Tìm tay ở màn Verify

Tìm tay là một cửa vào khác của cùng engine, không phải hệ thống riêng. Người dùng ở bước Verify thường gõ câu ngắn bằng tiếng Việt, không muốn điền 8 trường, và cần thấy kết quả gần như ngay lập tức.

### 9.1 Năm cách tìm

| Cách tìm | Request | Xử lý |
| --- | --- | --- |
| Gõ tự do | `mode='free_text'`, `text` | Raw path trả kết quả thô ngay, Normalizer chạy song song rồi cập nhật (mục 8.1) |
| Chip lọc | `filters`: `shot_types`, `moods`, `orientation`, `min_duration_s`, `topic_tags`, `facets` | Hard filter (mục 8.3), kết hợp được với text |
| More like this | `mode='more_like_this'`, `seed_footage_id` | Dùng vector `primary` đã lưu của clip seed làm query dense, sparse lấy từ keyword của seed, loại chính seed. Không cần LLM |
| Sửa query đã hiểu | `mode='structured'` với `query` người dùng đã chỉnh | Chạy lại toàn bộ pipeline với query đó |
| Duyệt theo bộ lọc | Chỉ `filters`, không có text | Liệt kê clip theo `created_at` giảm dần hoặc `usage_count`, có phân trang, không qua ranking |

### 9.2 Hành vi giao diện

- **Gõ rồi Enter:** kết quả thô hiện ngay kèm nhãn *Đang hiểu câu của bạn*. Khi Normalizer xong, danh sách được cập nhật. Nếu lúc đó người dùng đang xem một clip thì danh sách không tự đổi mà hiện nút *Cập nhật kết quả*, để không đổi thứ tự dưới tay người dùng.
- **Công tắc Smart** (bật mặc định). Tắt thì chỉ tìm theo từ khóa (sparse tiếng Anh và gốc), không dùng vector hay LLM. Chế độ này nhanh và hợp với tên riêng, mã sản phẩm.
- **Panel *Query đã hiểu*:** hiện `parsed_query` thành các chip sửa được (`visual`, `subjects`, `must_have`, `avoid`, `shot_type`). Nút *Chạy lại* gửi `mode='structured'`. Việc chỉnh query dùng cùng cơ chế lưu `footage_query` của màn Verify ở MVP 1; MVP 2 chỉ đổi kiểu dữ liệu sang `SceneVisualQueryV2`.
- **Thẻ ứng viên:** thumbnail, `original.title`, thời lượng, hướng, nhãn verdict (*Khớp* hoặc *Gần đúng*), vài `reasons` ngắn và các `flags`. Rê chuột phát proxy. Có nút *Chọn*, *Không phù hợp*, *More like this*, *Mở ở Library*.
- **Chọn clip:** `in_s` và `out_s` mặc định lấy từ segment gợi ý nếu có, nếu không thì từ 0 đến `min(est_duration_s, duration_s)`. Có thanh kéo để tinh chỉnh.
- **Không có kết quả tốt:** hiện *Kho có vẻ chưa có cảnh này* kèm `missing_terms`, cùng nút *Đánh dấu scene thiếu* (chuẩn bị cho AI Gen ở MVP 4) và *Thêm clip mới* (mở Library).

### 9.3 Phản hồi của người dùng

| Hành động | `feedback_type` | Ghi nhận |
| --- | --- | --- |
| Chọn ứng viên xếp hạng 1 | `top1_pick` | `search_feedback` và `scene_footage.selected_rank=1` |
| Chọn ứng viên xếp hạng 2 trở đi | `non_top1_pick` | Như trên, kèm `rank_of_chosen` |
| Chọn clip sau khi tìm tay | `manual_pick` | Thêm `mode` và `raw_text` |
| Bấm *Không phù hợp* | `marked_irrelevant` | Ẩn clip khỏi scene bằng `exclude_footage_ids`, lưu vào `rejected_footage_ids` |
| Bấm *Đánh dấu scene thiếu* | `marked_missing` | Ghi nhận để so với `coverage` engine đã báo |

`usage_count` của clip tăng khi project được approve footage. Phản hồi không tự động đổi ranking: nó là dữ liệu cho eval (mục 12.7) và, ở Phase 4, cho `learned phrases`.

## 10. Tích hợp Content Agent và core-api

Agent cần hai thứ từ kho: biết kho thực sự có gì trước khi viết query, và biết scene nào kho không đáp ứng được trước khi người dùng approve kịch bản. `content_tools` của `agent-service` có thêm hai tool để làm hai việc đó. Cả hai chỉ đọc, không đổi trạng thái project.

### 10.1 Tool `footage_vocabulary(limit_per_group=30)`

Gọi `GET /internal/footage/vocabulary` và trả `FootageVocabulary` (mục 4.7): các `subjects`, `settings`, `keywords` tiếng Anh phổ biến nhất của các clip đang hoạt động, phân bố `shot_type` và `mood`, `topic_tags`, cùng `vocab_version`. Kết quả được cache trong bộ nhớ đến khi `vocab_version` đổi. Mỗi nhóm giới hạn 30 mục để không làm phình ngữ cảnh của Agent.

### 10.2 Tool `probe_footage(items)`

`items` là danh sách `{scene_id, footage_query?}`. Nếu không truyền `footage_query` thì dùng query đang lưu trong `current_script`. Tool gọi `POST /internal/footage/search_batch` với `profile='probe'` và `assign=True`, rồi trả kết quả gọn cho từng scene:

```python
class ProbeSceneResult(BaseModel):
    scene_id: str
    coverage: Literal['good', 'weak', 'missing']
    top_score: float
    top_titles: list[str]            # hai tiêu đề gần nhất
    why_weak: str                    # một câu tiếng Việt, dựa trên missing_terms
    missing_terms: list[str]
    query_errors: list[dict] = Field(default_factory=list)   # khi footage_query không hợp lệ
```

Quy tắc gọi để không làm chậm trải nghiệm chat: không probe sau mỗi lượt chat nhỏ. Chỉ probe (a) khi vừa hoàn thành nháp toàn bộ scene, (b) khi người dùng bấm *Kiểm tra độ phủ kho* ở Script Editor, (c) sau khi viết lại query của một scene `weak` hoặc `missing` (chỉ probe lại scene đó). Mỗi scene chỉ được viết lại query tối đa một vòng.

### 10.3 Skill hướng dẫn viết query

`agent-service` sinh thêm `.claude/skills/footage-query-guide/SKILL.md` vào workspace của mỗi project, cùng cơ chế với `topic-guide` ở MVP 1, và sinh lại mỗi lượt từ `TopicConfig` nên đổi `SearchProfile` có hiệu lực ngay. Nội dung gồm:

- Luật viết `visual`: tiếng Anh, 8–40 từ, chỉ tả cái nhìn thấy; không lời thoại, cảm xúc hay tuyên bố (mục 4.5, 4.8).
- Cách đổi narration trừu tượng thành hình ảnh, theo ba bước: tìm vật thể hoặc hành động cụ thể trong scene; nếu không có thì nghĩ xem người ta thường quay gì để minh họa ý đó; đưa một đến hai cách khác vào `alt_visuals`.
- Dùng từ vựng của kho cho `subjects` và `keywords`, nhưng không bóp méo ý của scene chỉ để khớp kho.
- Chỉ điền `shot_type` và `mood` khi narration hoặc `structure_hint` của topic đòi hỏi. `must_have` tối đa 3 mục, `avoid` tối đa 5, và nạp sẵn `avoid_default` của topic.
- Từ `preferred_terms` và 4–6 cặp ví dụ narration và query của chính topic đó.
- Quy tắc probe ở mục 10.2. Nếu sau một lần viết lại scene vẫn `missing` thì báo cho người dùng và giữ query tốt nhất, không bịa cảnh.

### 10.4 Luồng của Agent trong Brainstorm

1. Khi bắt đầu viết scene, Agent gọi `footage_vocabulary`. Gọi lại chỉ khi người dùng nói vừa thêm clip vào kho.
2. `upsert_scene` nhận `footage_query` v0.2. Validator trả lỗi máy đọc được (mục 4.10) để Agent tự sửa, giống cách MVP 1 xử lý lỗi C3/C5.
3. Khi xong nháp toàn bộ, Agent gọi `probe_footage` cho mọi scene.
4. Agent tóm tắt cho người dùng scene nào `weak` hoặc `missing`, lý do (`why_weak`), và hai hướng: viết lại scene theo hướng kho có, hoặc giữ nguyên và bổ sung clip hay AI Gen sau.
5. Người dùng quyết định. Agent viết lại query một lần cho mỗi scene được chọn rồi probe lại scene đó.
6. `validate_script()` (tool của MVP 1) bổ sung kiểm tra `footage_query` bằng `validate_footage_query`.

### 10.5 Endpoint

Các endpoint nội bộ dùng header `X-Internal-Service-Token` như MVP 1. API nhận cả `schema_version` 0.1 và 0.2 trong suốt MVP 2.

| Endpoint | Chủ sở hữu | Mục đích |
| --- | --- | --- |
| `POST /api/footage` | `core-api` | Upload và descriptor (đã có từ MVP 1, body nhận descriptor v0.2 hoặc metadata v0.1) |
| `GET /api/footage` | `core-api` | Danh sách và duyệt theo bộ lọc: `needs_review`, `metadata_suspect`, `index_status`, `completeness_lt`, chip |
| `GET` và `PUT /api/footage/{id}/descriptor` | `core-api` | Đọc và lưu descriptor |
| `POST /api/footage/{id}/canonicalize` | `core-api` | Xem trước bản dịch tiếng Anh, không lưu |
| `POST /api/footage/{id}/suggest-descriptor` | `core-api` | VLM gợi ý mô tả (sau cờ) |
| `POST /api/footage/search` | `core-api` | Tìm tay: `SearchRequest` với `free_text`, `more_like_this` hoặc `structured`, profile `manual` |
| `GET /api/footage/vocabulary` | `core-api` | Từ vựng của kho cho UI |
| `POST /api/footage/feedback` | `core-api` | Ghi `SearchFeedback` |
| `POST /api/footage/reindex`, `GET /api/footage/reindex/{run_id}` | `core-api` | Tạo và theo dõi reindex |
| `POST /api/projects/{id}/scenes/{sid}/footage/search` | `core-api` | Tìm theo query đang lưu của scene (profile `verify`) |
| `POST /api/projects/{id}/footage/prefetch` | `core-api` | Kích hoạt prefetch, tự gọi khi approve kịch bản. Body có trường profile: probe trả đồng bộ cho nút Kiểm tra độ phủ kho, verify chạy bất đồng bộ |
| `GET /api/projects/{id}/footage/candidates` | `core-api` | Kết quả prefetch và coverage từng scene |
| `POST /api/projects/{id}/scenes/{sid}/footage/select` | `core-api` | Chọn clip: `footage_id`, `in_s`, `out_s`, `selection_via`, `request_id`, `rank` |
| `POST /internal/footage/search`, `POST /internal/footage/search_batch` | `footage-service` | Engine: một scene hoặc nhiều scene (có `assign`) |
| `GET /internal/footage/vocabulary` | `footage-service` | Từ vựng của kho |
| `PUT /internal/footage/{id}/descriptor` | `footage-service` | Lưu descriptor và gọi `maybe_index` |
| `POST /internal/footage/{id}/index` | `footage-service` | Index một clip (tham số `force`) |
| `PATCH /internal/footage/{id}/ingest-result` | `footage-service` | Callback ingest, mở rộng thêm keyframe |
| `POST /internal/footage/feedback`, `POST /internal/footage/reindex` | `footage-service` | Phản hồi và reindex |

### 10.6 Prefetch và snapshot lựa chọn

- Khi project chuyển sang `footage_review`, `core-api` gọi `search_batch` bất đồng bộ với `profile='verify'` và `assign=True` cho mọi scene. `footage-service` trả `202` và lưu kết quả vào `footage.prefetch_results`. Web đọc qua `GET .../candidates`, polling 1–2 giây cho đến khi đủ scene.
- Prefetch gồm Rerank B (nếu bật) và Visual verify cho các scene `weak` (trong hạn mức 10 lượt).
- Mỗi kết quả mang `index_epoch`. Nếu kho đã thay đổi từ lúc đó, UI hiện *Kho đã thay đổi, làm mới* và làm mới là chạy lại tìm kiếm của scene.
- Khi người dùng chọn clip, `core.scene_footage` lưu `search_request_id`, `selected_rank`, `selection_via` và `search_snapshot` (query, top-5, coverage lúc chọn). Snapshot bất biến, phục vụ eval và truy vết. `ProductionManifest` không đổi cấu trúc: `in_s` và `out_s` của clip lấy từ lựa chọn của người dùng.

## 11. Frontend

Frontend vẫn là React 19 + TypeScript. MVP 2 thay đổi bốn màn của MVP 1 và không thêm màn mới. Type của contract v0.2 được sinh lại bằng `make gen-types` từ OpenAPI của `core-api`.

### 11.1 Library (`/footage`)

- **Danh sách:** thumbnail, tiêu đề, thời lượng, hướng, thanh Completeness và các badge `index_status`, `needs_review`, `metadata_suspect`. Có chip lọc, sắp xếp, chọn nhiều. Trạng thái `processing`, `ready`, `indexed` hiển thị rõ; clip `failed` có nút thử lại.
- **Form nhập hai cột.** Trái: video proxy, dải keyframe và các trường gốc (`title`, `visual`, `summary`, `keywords`, `shot_type`, `mood`, `topic_tags`, `on_screen_text`, cùng các `facets` do topic khai báo). Phải: panel `canonical` tiếng Anh (hiện khi người nhập dùng tiếng Việt, sửa trực tiếp, có nút *Đã duyệt*), panel lint chạy trực tiếp kèm Completeness, và panel hướng dẫn ở mục 5 có thể thu gọn. Nút *Gợi ý mô tả từ hình* chỉ hiện khi bật cờ `ENABLE_VLM_SUGGEST`.
- **Nhập nhanh cho 50–150 clip:** hàng đợi upload nhiều file, lưu xong tự sang clip kế tiếp; *Sao chép từ clip trước*; áp dụng hàng loạt `topic_tags`, `setting`, `facets` cho các clip đã chọn; tự lưu nháp cục bộ mỗi 5 giây; phím tắt `Ctrl+Enter` để lưu và sang clip kế.
- **Panel *Test query*:** nhập câu tự do hoặc query có cấu trúc, chọn profile, xem `stages_run`, `latency_ms` và breakdown điểm cho từng ứng viên (`dense_rank`, `sparse_rank`, `rrf`, `boost`, `rerank_a`, `final`).
- **Rà soát và reindex:** bộ lọc *Cần rà soát* (`needs_review`, `metadata_suspect` hoặc Completeness dưới 70), nút *Reindex clip cũ* kèm thanh tiến độ của `reindex_runs`.

### 11.2 Verify (`/projects/:id/footage`)

- **Cột trái:** danh sách scene với badge `Good`, `Weak`, `Missing` (có chữ chứ không chỉ màu), tooltip gồm tiêu đề top-1 và `why_weak`. Banner *Kho đã thay đổi, làm mới* khi `index_epoch` đã cũ.
- **Khu query:** hai tầng. Đơn giản có ô `visual` và chip keyword. Nâng cao hiện mọi trường của `SceneVisualQueryV2`.
- **Tìm tay và ứng viên:** ô tìm, chip lọc, công tắc Smart, panel *Query đã hiểu* và lưới ứng viên như mục 9.2. Có player để so sánh clip và thanh chọn `in_s/out_s`.
- **Hành động:** *Chọn*, *Không phù hợp*, *Đánh dấu scene thiếu*, *Deep verify* (khi bật cờ), và *Mock AI Gen* giữ nguyên từ MVP 1.
- **Approve footage:** giữ điều kiện của MVP 1 (mọi scene đều có lựa chọn), và hiện cảnh báo tổng kết số scene đã chọn clip `weak`, clip `needs_review` hoặc `too_short` trước khi tạo Manifest.

### 11.3 Script Editor (`/projects/:id/script`)

Mỗi card scene hiện badge coverage sau khi probe, tooltip là tiêu đề top-1. Nút *Kiểm tra độ phủ kho* gọi `POST /api/projects/{id}/footage/prefetch` với `profile='probe'`. Khi Agent tự probe, sự kiện `agent.tool_result` làm query `['coverage', projectId]` bị invalidate để badge cập nhật theo.

### 11.4 Topics (`/topics`)

Thêm tab *Tìm footage* cho `SearchProfileV1`: `preferred_terms`, `avoid_default`, `boost_topic_tags`, `default_shot_types`, `facet_keys`, `orientation_mode`, kèm bản xem trước của skill hướng dẫn query sẽ được sinh cho Agent.

### 11.5 Ghi chú kỹ thuật

- Query key của TanStack Query: `['footage', filters]`, `['footage', id]`, `['search', requestKey]`, `['candidates', projectId]`, `['coverage', projectId]`.
- Polling 2 giây cho `index_status` của clip đang `processing` hoặc `pending`, và cho `candidates` đến khi đủ scene.
- Ô tìm chỉ gọi engine khi nhấn Enter, trừ chế độ Smart tắt (chỉ từ khóa, rẻ) thì chạy sau 800 ms ngừng gõ. Request cũ bị hủy bằng `AbortController` khi có request mới.
- Giao diện tiếng Việt. Mọi trạng thái đều có nhãn chữ, không chỉ dựa vào màu.

## 12. Đánh giá chất lượng (Eval)

Không chỉnh trọng số, chọn model hay bật một tầng nào theo cảm tính. Mọi thay đổi của engine đều chạy qua `make eval-footage` trước khi vào mặc định.

### 12.1 Golden dataset

File `tests/eval/footage_golden.jsonl`, phiên bản `golden_v1`, gồm 60–80 query:

- Khoảng một nửa lấy từ query thật của các kịch bản đã tạo ở MVP 1 và MVP 2. Khoảng một phần tư là cảnh trừu tượng và cảnh khó tự viết thêm. Phần còn lại, 15–20 mẫu, là câu gõ tay tiếng Việt cho chế độ `free_text`.
- Cơ cấu bắt buộc: ít nhất 15–20% mẫu `missing`; ít nhất 25% cảnh trừu tượng (lợi ích, cảm giác, con số); từ 2 topic trở lên; mỗi query có ít nhất một hard negative (clip na ná nhưng sai) khi kho có.
- Chia 70% dev và 30% test, phân tầng theo topic và loại (cụ thể, trừu tượng, `missing`, `free_text`). Test chỉ để xác nhận, không dùng để tune. Chỉ được sửa nhãn sai, và mọi lần sửa được ghi log.
- **Snapshot kho:** file `golden_v1.snapshot.json` ghi danh sách `footage_id` và `descriptor_hash` tại thời điểm gán nhãn. Harness chỉ xét đúng tập clip đó (tham số lọc `restrict_to_footage_ids`), để clip thêm vào sau không biến thành false negative và các lần chạy so sánh được với nhau.

Mỗi dòng là một JSON:

```json
{"id": "g_017", "split": "dev", "kind": "concrete", "mode": "structured",
 "query": {"visual": "close-up of a hand plugging a charger into a phone, battery percentage rising", "keywords": ["charging", "battery"]},
 "context": {"topic_id": "tech_review", "narration": "Sạc 15 phút đầy một nửa.", "est_duration_s": 4},
 "labels": {"ft_a1": 2, "ft_c9": 1}, "hard_negatives": ["ft_k3"], "expected_coverage": "good"}
```

Với mẫu `missing`, `labels` rỗng và `expected_coverage` là `missing`. Mẫu `free_text` dùng `mode` là `free_text` và trường `text` thay cho `query`.

### 12.2 Quy ước gán nhãn

- `2` (relevant): đúng cảnh, dùng được ngay. `1` (acceptable): đúng chủ đề nhưng lệch một chi tiết, vẫn dùng được nếu cần. `0`: không liên quan.
- Gán nhãn trước khi xem kết quả của hệ thống. Xem video proxy chứ không chỉ đọc mô tả. Với mỗi query, duyệt hết kho (tối đa 150 clip) hoặc tìm bằng nhiều cách để không bỏ sót clip đúng.
- Gán lại 20% mẫu sau vài ngày. Độ nhất quán với chính mình cần từ 90% trở lên.
- `expected_coverage` là `good` khi có clip nhãn 2, `weak` khi chỉ có nhãn 1, `missing` khi không có clip nào nhãn từ 1 trở lên.

### 12.3 Chỉ số

| Chỉ số | Định nghĩa |
| --- | --- |
| Hit@k | Tỉ lệ query (không phải `missing`) có clip nhãn từ 1 trở lên trong top-k |
| MRR@5 | Trung bình của 1 chia cho thứ hạng của clip nhãn từ 1 trở lên đầu tiên trong top-5 |
| nDCG@5 | Gain bằng nhãn (0, 1, 2), chuẩn hóa theo thứ tự lý tưởng |
| Missing Recall và Precision | Như mục 1 |
| Ma trận coverage | `good`, `weak`, `missing` thực tế so với `expected_coverage` |
| Hit@3 tìm tay | Hit@3 riêng cho nhóm `free_text` |
| Độ trễ | p50 và p95 theo profile |
| Chi phí | USD LLM trung bình mỗi search, lấy từ `search_events` |

### 12.4 Ablation và tuning

| ID | Cấu hình |
| --- | --- |
| A0 | `SearchV0Adapter` (baseline MVP 1) |
| A1 | Dense only |
| A2 | Sparse only (tiếng Anh và gốc) |
| A3 | Hybrid RRF, chưa boost |
| A4 | A3 và boost/penalty |
| A5 | A4 và multi-query |
| A6 | A5 và Rerank A |
| A7 | A6 và Rerank B |
| A8 | A7 và Visual verify |
| A9 | A8 và kênh vector ảnh (Phase 4) |
| A10 | A9 và segment (Phase 4) |

Chạy thêm các A/B ngang: template `natural` và `labeled`; `canonical` tiếng Anh và giữ tiếng Việt; `shot_type` và `mood` trong hoặc ngoài vector; 2–3 model embedding ứng viên; 2 model rerank.

**Quy tắc bật mặc định.** Một tầng chỉ được bật khi đồng thời: tăng Hit@3 hoặc MRR@5 trên dev từ 2 điểm phần trăm trở lên; không giảm quá 1 điểm trên test; Missing Precision không tụt dưới gate; p95 nằm trong ngân sách của profile; chi phí LLM mỗi search nằm dưới trần ở mục 14.3.

**Tuning.** Chỉ trên dev và bằng lưới nhỏ: `w_sparse_en` thuộc {0.3, 0.5, 0.8}, α của Rerank A thuộc {0.5, 0.7, 0.9}, hệ số co giãn độ lệch của boost thuộc {0.5, 1, 1.5}. Chọn cấu hình đơn giản nhất trong khoảng một điểm so với cấu hình tốt nhất.

### 12.5 Hiệu chuẩn ngưỡng coverage

1. Chạy pipeline đang dùng trên tập dev và thu `score` top-1 cùng nhãn thật của từng query.
2. `T_low` là ngưỡng lớn nhất sao cho Missing Precision trên dev từ 0.85 trở lên (đệm trên gate 0.80).
3. `T_high` là ngưỡng nhỏ nhất sao cho trong các query bị gọi `good`, tỉ lệ có clip nhãn 2 ở top-1 từ 0.85 trở lên.
4. Kiểm lại trên test. Lưu vào `footage.calibration` cùng cấu hình pipeline, rồi bật `is_active` trong một transaction. `calibration_id` được ghi vào mọi `search_events`.
5. Hiệu chuẩn lại khi đổi model, template hay cờ tầng, khi kho tăng gấp đôi, hoặc sau mỗi 25 mẫu mới vào golden.

### 12.6 Phân loại lỗi

Mỗi query trượt (không có clip đúng trong top-3) được gán đúng một nhãn rồi sửa theo nhóm:

| Nhãn | Nguyên nhân | Cách sửa |
| --- | --- | --- |
| M | Metadata clip kém hoặc sai | Sửa clip, siết lint, bật Visual verify |
| Q | Query do Agent hoặc Normalizer viết kém | Sửa skill hướng dẫn query, thêm `alt_visuals`, sửa prompt Normalizer |
| R | Dữ liệu đủ nhưng xếp hạng sai | Tune fusion và boost, bật hoặc đổi rerank |
| F | Hard filter loại nhầm | Chỉnh luật độ dài và hướng |
| X | Kho thật sự không có | Đúng là `missing`, không phải lỗi |

### 12.7 Vòng phản hồi

Mỗi tuần hoặc mỗi 20 lựa chọn mới, `make eval-harvest` xuất các `search_feedback` thuộc loại `non_top1_pick`, `manual_pick`, `marked_irrelevant`, `marked_missing` thành đề xuất mẫu golden. Người dùng duyệt nhãn rồi mới thêm vào `golden_v1.x`. Tập test đã đóng băng không nhận mẫu mới. Cần thêm test thì tạo `test_v2` riêng. Tỉ lệ `non_top1_pick` theo tuần là một chỉ báo sớm của chất lượng, nhưng không thay được eval.

### 12.8 Harness

- `make eval-footage` chạy đủ dev và test. `make eval-footage ARGS='--config A5 --split dev'` chạy một cấu hình. Cấu hình nằm trong `eval/configs/*.yaml`, mô tả cờ tầng và tham số.
- `make eval-footage-smoke` chạy 10 query cố định với embedding giả trong CI, chỉ kiểm tra pipeline không vỡ chứ không đo chất lượng.
- Báo cáo ghi ra `reports/footage/{timestamp}_{git_sha}.json` và `.md`: bảng chỉ số theo cấu hình, ma trận coverage, lỗi theo nhãn M/Q/R/F/X, và danh sách query trượt kèm top-3 trả về.
- Báo cáo ghi lại phiên bản model, prompt, template, `calibration_id` và snapshot để lặp lại được. Các tầng LLM chạy ở nhiệt độ 0 và dùng `llm_cache` để kết quả ổn định và rẻ.

## 13. Kế hoạch kiểm thử

Eval (mục 12) đo chất lượng tìm kiếm. Mục này đảm bảo phần mềm quanh nó đúng và không vỡ khi các dịch vụ ngoài lỗi.

| Tầng | Phạm vi | Công cụ | Tiêu chí pass |
| --- | --- | --- | --- |
| Unit: `packages/contracts` | Pydantic C4/C5 v0.2, `render_embedding_text` (cả hai variant), validator, lint, Completeness, `descriptor_hash`, `upgrade_query_v0_to_v2`, migration descriptor | `pytest` | Pass 100%, dưới 5 s |
| Unit: `footage-service` | `build_tsquery`, tiền xử lý bigram, RRF, boost/penalty, assignment, quy tắc coverage, `missing_terms`, chọn ngưỡng hiệu chuẩn | `pytest` | Pass 100% |
| Integration | Postgres + pgvector + RabbitMQ + MinIO + `inference-service`: ingest, keyframe, descriptor, index, search, reindex, DLQ | `pytest` + Docker Compose test stack | Chạy thông, ổn định qua 3 lần |
| Contract API | Request/response `SearchRequest` và `SearchResult`, định dạng lỗi `422`, nhận `schema_version` 0.1 và 0.2, header nội bộ | `pytest` trên OpenAPI | Khớp OpenAPI |
| Eval | `make eval-footage` | Harness mục 12.8 | Đạt gate ở mục 1 |
| Frontend | `tsc --noEmit`, `vite build`, component test cho form lint, badge, panel *Query đã hiểu* | `vitest` | Sạch lỗi |
| E2E | Kịch bản ở cuối mục | Playwright | Chạy thông 3 lần liên tiếp |
| Hiệu năng | Batch 8 scene với profile `probe` trên kho 150 clip | `make bench-footage` | p95 ≤ 1.5 s |

**Contract và render**

- Symmetry: cùng giá trị thì cho cùng chuỗi ở cả hai variant; thứ tự và loại trùng ổn định.
- Enum sai, `visual` ngoài 8–40 từ, `NOT_ENGLISH`, `DIALOGUE_IN_VISUAL`, vượt giới hạn: trả đúng `code` và `path`.
- Lint cảnh báo từ trừu tượng; `NORMALIZED` tự sửa keyword.
- Migration: descriptor v0.1 sang v0.2 idempotent, chạy hai lần không đổi gì, `needs_review=true`.
- Canonicalize: `xe máy` giữ dạng `motorbike (xe máy)`, không thêm chi tiết, lần gọi thứ hai trúng cache và không gọi LLM.

**Search**

- Hard filter: clip 3 s không xuất hiện khi `est_duration_s=6` (ngưỡng 4.5 s) kể cả cosine 0.99; bật `allow_short` thì xuất hiện.
- Hướng: mặc định clip ngang vẫn có mặt nhưng bị phạt; `strict` thì bị loại. `exclude_footage_ids` thật sự loại clip.
- RRF cho đúng số theo công thức với hai danh sách cố định. Boost: thiếu `must_have` cho hệ số 0.85 mỗi mục, `avoid` cho 0.5, tích lũy có sàn.
- Assignment: batch 3 scene cùng query và kho có ít nhất 3 clip đạt ngưỡng thì top-1 của ba scene khác nhau; kho chỉ có một clip tốt thì lặp kèm cờ `reused_in_script`.
- Coverage: điểm sát `T_low` và `T_high` rơi đúng nhánh; `missing_terms` đếm đúng.
- Multi-query: kết quả là hợp của các danh sách và không trùng clip.
- Normalizer: câu ba từ trở xuống không bị thêm chi tiết; timeout thì dùng raw path và không lỗi 500; output sai cấu trúc được sửa một lần rồi fallback.
- More like this: không trả lại chính seed, clip gần nhất xếp đầu.
- Tìm tay tiếng Việt: các câu mẫu cho kết quả đúng trong top-3 trên kho test.

**Index và vận hành**

- Gọi `index` hai lần không tạo dòng thừa; `index_epoch` chỉ tăng khi dữ liệu thật sự đổi.
- Đổi `template_variant` rồi reindex thì mọi dòng được cập nhật; search trong lúc reindex vẫn trả kết quả.
- `footage.index` lỗi 3 lần: vào DLQ và `index_status='failed'`.
- Tắt `inference-service`: search trả kết quả sparse-only và `stages_skipped` ghi lý do.
- Keyframe: clip 3 s có ít nhất 3 khung, clip 40 s có 8 khung.

**E2E (Playwright)**

1. Upload 5 clip mô tả tiếng Việt, chờ `ready`, duyệt `canonical`, clip chuyển `indexed`.
2. Tạo project, Agent viết 4 scene kèm query v0.2 và gọi `probe_footage`; Script Editor hiện badge coverage.
3. Approve kịch bản, prefetch chạy, màn Verify hiện ứng viên và coverage.
4. Tìm tay bằng tiếng Việt, dùng *More like this*, chọn clip xếp hạng 2; `search_feedback` ghi `non_top1_pick`.
5. Bấm *Không phù hợp*; clip biến mất khỏi scene đó.
6. Sửa descriptor ở Library; clip chuyển `stale` rồi `indexed` trong vòng 10 giây; tìm lại thấy thay đổi.
7. Approve footage; Manifest hợp lệ và `in_s`, `out_s` đúng với lựa chọn.

## 14. Vận hành, cấu hình và chi phí

### 14.1 Cấu hình và feature flag

Tất cả đọc từ biến môi trường của `footage-service` (và `inference-service` cho các biến model). Tên model LLM chỉ là giá trị mặc định ví dụ, cần kiểm tra model hiện hành khi triển khai.

| Biến | Mặc định | Ý nghĩa |
| --- | --- | --- |
| `ENGINE_IMPL` | `hybrid` | `v0` hoặc `hybrid`. `v0` là đường lùi về `SearchV0Adapter` |
| `TEMPLATE_VARIANT` | `natural` | `natural` hoặc `labeled`, chốt ở Phase 0 |
| `EMBEDDING_MODEL` | chốt ở Phase 0 | Tên model kèm số chiều vector |
| `RERANK_MODEL` | chốt ở Phase 3 | Cross-encoder cho tầng 7 |
| `LLM_FAST_MODEL` | ví dụ `claude-haiku-5-5` | Normalizer và dịch `canonical` |
| `LLM_STRONG_MODEL` | ví dụ `claude-sonnet-5-5` | Rerank B, Visual verify, VLM gợi ý (cần vision) |
| `ENABLE_MULTI_QUERY` | bật sau ablation | Tầng 3 |
| `ENABLE_RERANK_A` | bật sau ablation | Tầng 7 |
| `ENABLE_RERANK_B` | bật sau ablation | Tầng 8 |
| `ENABLE_VISUAL_VERIFY` | tắt cho đến Phase 3 | Tầng 9 |
| `ENABLE_VLM_SUGGEST` | tắt | Nút gợi ý mô tả từ hình |
| `ENABLE_IMAGE_CHANNEL` | tắt | Kênh vector ảnh, Phase 4 |
| `W_DENSE_ALT`, `W_SPARSE_EN`, `W_SPARSE_ORIG`, `RRF_K` | 0.6, 0.5, 0.3, 60 | Trọng số fusion (mục 8.5) |
| `RERANK_A_ALPHA` | 0.7 | Trọng số kết hợp Rerank A |
| `NORMALIZE_TIMEOUT_MS`, `PROBE_TIMEOUT_MS`, `RERANK_B_TIMEOUT_MS`, `VISUAL_VERIFY_TIMEOUT_MS` | 1500, 1500, 6000, 10000 | Timeout từng tầng |
| `VISUAL_VERIFY_AUTO_LIMIT` | 10 | Số lượt Visual verify tự động cho mỗi project |
| `LLM_COST_CAP_PER_SEARCH_USD` | đặt ở Phase 3 | Trần chi phí LLM mỗi lần search (mục 14.3) |

`inference-service` chạy được trên CPU ở quy mô 150 clip và không yêu cầu GPU. Nó cần một volume để cache model, health check chờ model nạp xong, và chạy với `restart: unless-stopped`. Dung lượng RAM theo model được chọn, đo ở Phase 0.

### 14.2 Quan sát

- **Log có cấu trúc** (JSON) cho mỗi search: `request_id`, `mode`, `profile`, `stages_run`, `stages_skipped`, độ trễ từng tầng, chi phí LLM, `coverage`. Đồng thời ghi vào `footage.search_events`.
- **Chỉ số:** histogram độ trễ theo tầng và profile; bộ đếm `search_total` theo `profile` và `coverage`; `llm_calls_total` theo loại; `stage_skipped_total` theo lý do; số clip theo `index_status`; độ sâu queue và kích thước DLQ; tỉ lệ `non_top1_pick` theo tuần.
- **Cảnh báo:** DLQ khác rỗng; `inference-service` không phản hồi; p95 của `probe` vượt 1.5 s trong 15 phút; tỉ lệ lỗi LLM trên 20%.
- Nếu chưa có Prometheus và Grafana, một view SQL trên `search_events` cho báo cáo tuần là đủ ở MVP 2.

### 14.3 Chi phí

Mỗi search ghi `llm_cost_usd`. Các nguồn chi phí LLM:

- **Ingest:** một lần dịch cho mỗi clip nhập bằng tiếng Việt (model nhanh), và tùy chọn một lần VLM nếu bật gợi ý mô tả.
- **Probe:** không gọi LLM, chỉ có embed.
- **Prefetch khi approve kịch bản:** một Rerank B cho mỗi scene và tối đa 10 lượt Visual verify.
- **Tìm tay:** một Normalizer và một Rerank B cho mỗi lần Enter.

Cache (`llm_cache`) giảm chi phí cho các lần lặp lại. Khi một search sắp vượt `LLM_COST_CAP_PER_SEARCH_USD`, engine bỏ tầng đắt nhất trước (Visual verify, rồi Rerank B) và ghi vào `stages_skipped`. Con số chi phí thực tế được đo ở Phase 3 và ghi vào báo cáo eval, vì giá và model có thể đổi.

### 14.4 Bảo mật và quyền riêng tư

- Endpoint nội bộ dùng `X-Internal-Service-Token` như MVP 1. `inference-service` chỉ nằm trong mạng nội bộ Docker và không publish port ra ngoài.
- **Dữ liệu gửi ra LLM bên ngoài:** mô tả clip (`original`, `canonical`), narration của scene và query. Keyframe chỉ được gửi khi `ENABLE_VISUAL_VERIFY` hoặc `ENABLE_VLM_SUGGEST` bật. MVP 2 chưa có cờ riêng tư theo từng clip, nên nếu kho có clip nhạy cảm thì tắt hai cờ này (mục 16).
- **Prompt injection:** mô tả clip và narration là dữ liệu, không phải lệnh. Prompt đặt chúng trong khối đánh dấu và yêu cầu bỏ qua mọi chỉ thị nằm bên trong. Đầu ra chỉ là JSON được validate bằng Pydantic, và các tầng này không cho LLM gọi tool nào.
- Nội dung narration đầy đủ chỉ được lưu trong `search_events` (theo thời hạn ở mục 6.5), không in ra log thường.

### 14.5 Runbook ngắn

| Tình huống | Hành động |
| --- | --- |
| Đổi model embedding | Đổi `EMBEDDING_MODEL`. Cùng số chiều: `POST /api/footage/reindex` với `scope='all'`. Khác số chiều: dùng `index_rows_next` (mục 7.7). Sau đó hiệu chuẩn lại ngưỡng và chạy eval |
| Đổi template | Đổi `TEMPLATE_VARIANT`, reindex `all`, eval, hiệu chuẩn lại |
| Hit@3 tụt bất thường | Kiểm tra `calibration_id` đang dùng và `index_epoch`; chạy `make eval-footage`; xem phân loại lỗi M/Q/R/F (mục 12.6) |
| DLQ có message | Xem log của job, sửa nguyên nhân, rồi bấm thử lại ở Library hoặc gọi `POST /internal/footage/{id}/index?force=true` |
| `inference-service` hết bộ nhớ | Giảm kích thước batch embed, tăng RAM, hoặc chuyển sang `EmbeddingProvider` dùng API. Trong lúc đó engine tự chạy sparse-only |

## 15. Lộ trình triển khai và Exit Gate

MVP 2 gồm 5 phase, ước lượng 2.5–3.5 tuần cho một người. Phase 0 đến 3 là bắt buộc. Phase 4 chỉ làm nếu ablation chứng minh có lợi. Mỗi phase kết thúc bằng một điều kiện hoàn thành, không sang phase sau nếu chưa đạt.

```text
Phase 0 (1–2 ngày) --> Phase 1 (3–4 ngày) --> Phase 2 (3–4 ngày) --> Phase 3 (3–4 ngày) --> Exit Gate MVP 2
  khóa contract,          ingest, index,         Agent tools, tìm tay,   rerank, verify,            |
  baseline, A/B           hybrid cơ bản          multi-query, UI         hiệu chuẩn, ablation       v
                                                                                              Phase 4 (2–3 ngày, tùy chọn)
```

### 15.1 Các phase

| Phase | Công việc chính | Sản phẩm bàn giao | Điều kiện hoàn thành |
| --- | --- | --- | --- |
| **0** (1–2 ngày) | Khóa contract v0.2 trong `packages/contracts` (model, validator, lint, render, Completeness) kèm unit test. Dựng `inference-service` và harness eval. Nhập tay khoảng 30 clip theo mục 5. Chạy baseline A0 và A/B: `natural` và `labeled`, `canonical` tiếng Anh và giữ tiếng Việt, 2–3 model embedding | Package contract, harness, báo cáo baseline và A/B | Có số baseline A0. Chốt `TEMPLATE_VARIANT`, `EMBEDDING_MODEL` và số chiều vector, ghi vào mục 16 |
| **1** (3–4 ngày) | Migration schema (mục 6) và migration descriptor v0.1 sang v0.2. Keyframe ở `media-worker`. `IndexingService`, canonicalize có cache, queue `footage.index` và `footage.reindex`. Retrieval dense, sparse, RRF, boost, hard filter. Cờ `ENGINE_IMPL`. Form Library mới và hàng đợi nhập nhanh. Nạp clip lên 80–150 | Ingest và index chạy thật, search hybrid cơ bản | A4 vượt A0 về Hit@3 trên dev. Clip ở trạng thái `ready` lên `indexed` trong dưới 30 giây. Migration chạy sạch và idempotent |
| **2** (3–4 ngày) | `footage_vocabulary`, `probe_footage`, skill hướng dẫn query, validator trong `upsert_scene` và `validate_script`. Multi-query, Normalizer, tìm tay (mục 9), prefetch, feedback, các endpoint ở mục 10.5. UI Verify, badge ở Script Editor, tab Topics. Golden set lên 60–80 mẫu và chia dev/test | Agent biết kho có gì, người dùng tìm tay được | p95 `probe` ≤ 1.5 s. E2E bước 1–5 pass. Tìm tay đủ 3 chế độ |
| **3** (3–4 ngày) | Rerank A và B, Visual verify, assignment, `missing_terms`. Hiệu chuẩn `T_low` và `T_high`. Bật cờ theo quy tắc ở mục 12.4. Tối ưu độ trễ và cache. Báo cáo ablation | Pipeline đầy đủ, báo cáo ablation, cấu hình mặc định | Đạt Exit Gate bên dưới |
| **4** (2–3 ngày, tùy chọn) | Segment kèm `in_s` và `out_s` gợi ý, kênh vector ảnh, `learned phrases` | A9 và A10 trong báo cáo | Chỉ giữ tính năng nào đạt quy tắc bật ở mục 12.4, còn lại để lại cho sau |

### 15.2 Exit Gate MVP 2 sang MVP 3

1. Kho có 80–150 clip, ít nhất 90% có `canonical_reviewed=true`, và không còn clip `index_status='failed'`.
2. Golden set 60–80 query với tập test đã đóng băng. Đạt toàn bộ chỉ số ở mục 1 trên cả dev lẫn test.
3. Báo cáo ablation đầy đủ từ A0 đến A8 được lưu trong `reports/footage/`. Mọi cờ bật mặc định đều có số liệu chứng minh.
4. Có bản `calibration` đang hoạt động, ngưỡng `T_low` và `T_high` đã kiểm trên test.
5. E2E 7 bước chạy thông 3 lần liên tiếp. Các test suy giảm êm (tắt `inference-service`, LLM lỗi) đều pass.
6. Agent gọi `probe_footage` mà không gây độ trễ đáng kể ở chat, và biết diễn đạt `why_weak` cho người dùng.
7. Đã diễn tập một lần đổi template hoặc đổi model và reindex theo runbook (mục 14.5).
8. `ROADMAP.md` được cập nhật: ngưỡng gate của MVP 2 và bảng Port (`FootageEnginePort` là `HybridFootageEngine`).

### 15.3 Đầu ra cho các MVP sau

- **MVP 3:** loại ghi nhớ `footage_lesson` của Memory có nguồn dữ liệu sẵn là `search_feedback`. Skill hướng dẫn query đã có chỗ để nhận thêm quy tắc.
- **MVP 4:** *Promote to Library* gọi `PUT /internal/footage/{id}/descriptor` với `source='ai_generated'`, form điền sẵn từ `footage_query` của scene. Danh sách scene `marked_missing` cùng `missing_terms` là đầu vào cho prompt AI Gen. `in_s`, `out_s` và `duration_s` của clip đã chọn là đầu vào cho Edit v0 (luật auto-fit).

## 16. Rủi ro và quyết định còn mở

Ba quyết định D1, D5 và D6 cần được xác nhận trước Phase 1. Các quyết định còn lại đã có mặc định và sẽ được chốt bằng số liệu ở những phase ghi bên cạnh.

### 16.1 Nhật ký quyết định

| ID | Quyết định | Mặc định hiện tại | Khi nào chốt hoặc xem lại |
| --- | --- | --- | --- |
| D1 | Kho clip dùng chung giữa các topic | Có (giả định ở mục 1) | Cần xác nhận. Nếu các topic gần như tách biệt thì cân nhắc `topic_tags` làm filter cứng |
| D2 | Ngôn ngữ của kho | `canonical` tiếng Anh, giữ `original` | A/B ở Phase 0 |
| D3 | Template embed | `natural` | A/B ở Phase 0 |
| D4 | Model embedding và số chiều | Chưa chốt: một model đa ngôn ngữ chạy local và 1–2 ứng viên khác, kiểm tra phiên bản mới nhất khi triển khai | Phase 0 |
| D5 | Embedding và rerank chạy local hay qua API | Local trong `inference-service` | Cần xác nhận hạ tầng (RAM, GPU) trước Phase 1 |
| D6 | VLM gợi ý mô tả từ hình | Tắt, giữ nhập tay | Cần xác nhận trước Phase 1 |
| D7 | Visual verify | Tắt đến Phase 3 | Bật nếu A8 đạt quy tắc ở mục 12.4 |
| D8 | Model cho Rerank B | `LLM_STRONG_MODEL` | Phase 3, so với `LLM_FAST_MODEL` |
| D9 | Segment và kênh vector ảnh | Phase 4, tùy chọn | Sau Exit Gate, nếu lỗi nhãn M chiếm đa số |
| D10 | Cờ riêng tư theo từng clip cho VLM | Chưa có | Thêm nếu kho có clip nhạy cảm |
| D11 | Danh sách enum `shot_type` và `mood` cuối cùng | Giữ danh sách ở mục 4.3 | Sau khi nhập 80–150 clip thật |

### 16.2 Rủi ro

| Rủi ro | Tác động | Giảm thiểu |
| --- | --- | --- |
| Metadata nhập tay kém, đây là trần của cả hệ thống | Hit@3 thấp dù engine tốt | Hướng dẫn mục 5, lint, duyệt `canonical`, Visual verify, nhãn lỗi M để biết clip nào cần sửa |
| Dịch sai thuật ngữ | Clip không tìm ra | Cờ `canonical_reviewed`, từ khóa gốc vẫn tìm được bằng sparse tiếng Việt, từ đặc thù giữ dạng song ngữ |
| Overfit vào golden set nhỏ (60–80 mẫu) | Số đẹp nhưng không tổng quát | Tách dev/test, đóng băng test, thêm mẫu từ feedback, chọn cấu hình đơn giản nhất |
| Kho nhỏ nên nhiều scene `missing` | Ngưỡng lệch khi kho lớn lên | Hiệu chuẩn lại khi kho gấp đôi |
| Độ trễ và chi phí LLM, VLM | Trải nghiệm chậm, tốn tiền | Profile theo ngữ cảnh, prefetch nền, cache, trần chi phí, mọi tầng đắt đều sau cờ |
| Phụ thuộc ngoài bị lỗi | Search hỏng | Suy giảm êm (mục 8.13), đường lùi `ENGINE_IMPL=v0` |
| Đổi model khác số chiều vector | Gián đoạn index | Bảng `index_rows_next` và đổi tên trong một transaction |
| Người nhập mệt khi phải nhập 150 clip | Dừng giữa chừng, kho nghèo | Nhập nhanh (mục 11.1), ưu tiên rà soát theo Completeness, VLM gợi ý tùy chọn |
| Prompt injection qua mô tả hoặc narration | Xếp hạng bị lệch | Mục 14.4 |
| Phạm vi trượt sang Phase 4 | Trễ Exit Gate | Phase 4 chỉ bắt đầu sau Exit Gate và chỉ giữ nếu ablation chứng minh |
