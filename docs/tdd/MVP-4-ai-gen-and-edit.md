# TDD MVP 4: AI Gen Adapter & Video Edit Pipeline

- **Điều kiện tiên quyết:** Đạt Exit Gate MVP 3 (luồng tạo kịch bản, tìm & verify footage hoạt động ổn định, cho ra `ProductionManifest` tin cậy).
- **Mục tiêu:**
  1. **AI Gen (`AIGenPort`):** Lấp đầy các scene bị thiếu footage (`coverage=missing`) bằng bộ công cụ AI Gen riêng qua giao diện bất đồng bộ, có kiểm soát chi phí và tái sử dụng vào kho.
  2. **Video Edit (`EditPort`):** Hiện thực lộ trình 2 bước từ **Edit v0 (Deterministic FFmpeg Pipeline)** đến **Edit v1 (Edit Agent sinh Timeline JSON)**, tách biệt rõ *quyết định sáng tạo* khỏi *render kỹ thuật*.

---

## Phần A: Kiến trúc Tích hợp AI Gen (`AIGenPort`)

### A.1 Nguyên tắc thiết kế
- Hệ thống chính **không biết** bộ công cụ AI Gen bên dưới dùng model/workflow nào (Runway, Kling, ComfyUI local, Sora/Veo wrapper...). Nó chỉ giao tiếp qua **Job Interface bất đồng bộ**.
- Mọi asset do AI sinh ra luôn gắn nhãn `source = "ai_generated"`, có theo dõi chi phí và tách biệt rõ với clip quay thật.

### A.2 Database Delta cho AI Gen
```sql
CREATE TABLE ai_gen_jobs (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    script_version INT NOT NULL,
    scene_id TEXT NOT NULL,
    request_payload JSONB NOT NULL,           -- prompt_source, constraints, provider_opts
    status TEXT NOT NULL,                     -- queued | submitted | processing | succeeded | failed | canceled
    external_job_id TEXT,
    result_assets JSONB DEFAULT '[]',         -- cho phép 1 hoặc nhiều candidate/phiên bản
    error_message TEXT,
    cost_usd NUMERIC(10, 4) DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX idx_aigen_project_scene ON ai_gen_jobs (project_id, scene_id);
```

### A.3 Contract Giao tiếp Adapter (`AIGenRequest` & `AIGenCallback`)
```python
class AIGenRequest(BaseModel):
    request_id: str
    project_id: str
    scene_id: str
    prompt_source: dict[str, Any]      # narration + FootageQueryV1 (visual, shot_type, mood, setting, avoid)
    custom_prompt_override: str | None = None  # cho phép user sửa prompt trước khi gen
    constraints: dict[str, Any]        # duration_s, aspect_ratio, style_preset, seed
    callback_url: str

class AIGenAssetResult(BaseModel):
    asset_id: str
    uri: str                           # MinIO/S3 hoặc URL tải về để worker ingest vào MinIO
    proxy_uri: str | None = None
    thumbnail_uri: str | None = None
    duration_s: float
    cost_usd: float = 0.0
    metadata: dict[str, Any] = Field(default_factory=dict)  # provider, prompt_used, model

class AIGenCallbackPayload(BaseModel):
    request_id: str
    status: Literal["succeeded", "failed"]
    assets: list[AIGenAssetResult] = Field(default_factory=list)
    error_message: str | None = None
```

### A.4 Luồng xử lý & Bảo vệ (Safety Guards)
1. **Submit Job:**
   - Kiểm tra **Project Budget Cap** (`sum(cost_usd) + estimated_cost <= project_max_aigen_budget`). Vượt hạn mức → chặn và yêu cầu user nâng cap.
   - Cho phép user xem trước/chỉnh sửa prompt được tổng hợp tự động từ `footage_query.visual + shot_type + mood` trước khi gửi.
   - Tạo row `ai_gen_jobs(status='queued')`, publish message vào queue `aigen.submit` trên **RabbitMQ** để `ai-gen-worker` (hoặc `media-worker`) gọi API bộ công cụ AI Gen của bạn.
2. **Nhận kết quả (Dual mode: Callback + Fallback Polling):**
   - **Ưu tiên Webhook/Callback:** `POST /api/hooks/ai-gen` xác thực HMAC signature header (`X-Signature`), đảm bảo **idempotent** theo `request_id` (nhận 2 lần không tạo duplicate asset).
   - **Fallback Polling:** Worker định kỳ poll `external_job_id` nếu quá thời gian dự kiến mà chưa thấy callback; đánh dấu `failed` nếu vượt `MAX_JOB_TIMEOUT`.
   - Khi `succeeded`: tải file video kết quả về MinIO nội bộ của hệ thống (không phụ thuộc link ngoài có thể hết hạn), chạy FFmpeg tạo thumbnail & proxy, cập nhật `ai_gen_jobs`.
3. **UX trên màn Verify & Tái sử dụng vào kho:**
   - User có thể bấm **"Sinh lại"** nhiều lần, so sánh các phiên bản và chọn 1 bản gắn vào `scene_footage` (`selection_source='ai_generated'`).
   - Nút **"Lưu vào kho Footage (Promote to Library)":** mở modal đã **điền sẵn form C4** từ chính `footage_query` của scene đó (`visual`, `subjects`, `actions`, `shot_type`, `mood`, `keywords`), gắn `source='ai_generated'`. User bấm xác nhận là clip được index vào `footage_index` cho các project sau tái sử dụng!

---

## Phần B: Kiến trúc Video Edit (`EditPort` & Timeline IR)

### B.1 Quyết định kiến trúc quan trọng nhất: Lớp trung gian `Timeline JSON`
Tuyệt đối **không** để LLM/Agent tự viết lệnh CLI FFmpeg dài ngoằng dễ lỗi cú pháp và khó sửa cục bộ. Thay vào đó, tách thành 2 lớp:

```mermaid
flowchart LR
    M[C6: ProductionManifest] --> PLAN[Edit Planner<br/>v0: Deterministic<br/>v1: Edit Agent]
    PLAN --> TL[Timeline JSON IR<br/>đã validate]
    TL --> REND[Deterministic Renderer<br/>FFmpeg / Remotion]
    REND --> MP4[Video MP4 + Preview]
```

### B.2 Contract `TimelineJSON` (Intermediate Representation)
```python
class AudioTrackItem(BaseModel):
    item_id: str
    kind: Literal["tts_voice", "bgm", "sfx"]
    uri: str
    start_s: float
    end_s: float
    volume: float = 1.0
    ducking_under_voice: bool = False  # tự giảm âm lượng nhạc nền khi có voice

class VideoClipItem(BaseModel):
    scene_id: str
    order: int
    uri: str
    source_in_s: float                 # cắt từ giây nào trong clip gốc
    source_out_s: float
    timeline_start_s: float
    timeline_end_s: float
    speed: float = 1.0                 # tự điều chỉnh nhẹ (0.85–1.25) để khớp thời lượng voice
    crop_mode: Literal["center_fill", "fit_blur_bg", "custom"] = "center_fill"
    transition_in: Literal["cut", "crossfade_short"] = "cut"

class SubtitleItem(BaseModel):
    scene_id: str
    start_s: float
    end_s: float
    text: str
    style: Literal["default_caption", "highlight_hook", "on_screen_title"] = "default_caption"

class TimelineJSON(BaseModel):
    schema_version: Literal["0.1"] = "0.1"
    project_id: str
    manifest_id: str
    width: int                         # vd 1080 cho 9:16
    height: int                        # vd 1920
    fps: int = 30
    video_tracks: list[VideoClipItem]
    audio_tracks: list[AudioTrackItem]
    subtitles: list[SubtitleItem]
```

### B.3 Lộ trình triển khai Edit theo 2 bước

#### Bước 1 — Edit v0 (Deterministic Compiler — Làm trước để có MP4 hoàn chỉnh)
Không cần Agent, chạy hoàn toàn xác định qua RabbitMQ queue `edit.render` (`edit-worker` / `media-worker`):
1. **TTS Per Scene:** Gọi `TTSPort` (ElevenLabs / OpenAI / Azure / FptAI / local TTS tùy chọn) sinh audio lời thoại cho từng scene → dùng `ffprobe` đo **`actual_voice_duration_s`** (thời lượng đọc thật, chuẩn xác hơn `est_duration_s`).
2. **Auto-Fit Thời lượng (Rule xác định):**
   - Mỗi scene trên timeline có `scene_duration = actual_voice_duration_s + padding (0.3s)`.
   - Nếu clip chọn ở kho dài hơn `scene_duration`: cắt từ `in_s` đến `in_s + scene_duration`.
   - Nếu clip ngắn hơn chút (`>= 0.75 * scene_duration`): giảm nhẹ `speed` (tối đa xuống `0.8x`) hoặc ping-pong/loop nhẹ nếu là cảnh nền, hoặc cảnh báo user nếu quá ngắn.
3. **Sinh Timeline JSON v0:** Xếp nối tiếp `video_tracks`, `audio_tracks` (voice + BGM chọn theo `mood` tổng thể có ducking), `subtitles` (tạo file `.ass` từ `on_screen_text` và `narration` chia theo word-level/sentence-level timestamp).
4. **FFmpeg Render:** Thực thi graph FFmpeg theo `TimelineJSON` → chuẩn hóa resolution/fps/SAR, burn phụ đề `.ass` (hoặc xuất soft-sub), mix audio (`amix` / `sidechaincompress` ducking) → xuất MP4 lên MinIO.

#### Bước 2 — Edit v1 (Nâng cấp thành Edit Agent — Tùy chọn sau khi v0 chạy ổn)
Khi v0 đã chạy trơn tru, thay thế phần `Edit Planner` bằng **Edit Agent** (chỉ thao tác trên `TimelineJSON` thông qua tool, **không** đụng FFmpeg):
- **Input cho Edit Agent:** `ProductionManifest` + danh sách `actual_voice_duration_s` + thông số kỹ thuật clip thật + các rule nhịp dựng (pacing).
- **Tools của Edit Agent:** `get_timeline()`, `adjust_clip_window(scene_id, in_s, out_s, speed)`, `set_transition(...)`, `place_on_screen_text(...)`, `validate_timeline()`.
- **Giá trị mang lại:**
  - Chỉnh sửa hậu kỳ bằng chat (VD: *"Scene 2 cắt trễ lại 1 giây lấy đoạn cầm máy lên, giảm nhạc nền đoạn hook"* → Agent sửa `TimelineJSON` → Re-render nhanh).
  - Bắt lỗi kỹ thuật qua `validate_timeline()` (chồng lấn audio, khoảng đen không có hình, speed quá méo) trước khi render.

### B.4 Database Delta cho Edit
```sql
CREATE TABLE edit_jobs (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    manifest_id TEXT NOT NULL REFERENCES manifests(id),
    timeline_id TEXT,
    status TEXT NOT NULL,                     -- planning | rendering | succeeded | failed
    output_video_uri TEXT,
    duration_s DOUBLE PRECISION,
    error_message TEXT,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE timelines (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    version INT NOT NULL,
    data JSONB NOT NULL,                      -- TimelineJSON
    created_by TEXT NOT NULL,                 -- "compiler_v0" | "edit_agent" | "user"
    created_at TIMESTAMPTZ DEFAULT NOW()
);
```

---

## Phần C: Kế hoạch Kiểm thử & Nghiệm thu (MVP 4)

### C.1 Test Cases cho AI Gen
- **Mock vs Real Parity:** Mock Adapter giả lập đầy đủ độ trễ (delay 3s), lỗi timeout, lỗi failed, và callback HTTP thật về `POST /api/hooks/ai-gen`.
- **Idempotency Test:** Gửi trùng 2 lần cùng 1 `AIGenCallbackPayload` → chỉ download/ingest MinIO 1 lần, không nhân đôi record hay cộng dồn 2 lần `cost_usd`.
- **Budget Guard Test:** Project đặt cap `$1.00`, job đã tốn `$0.90`, submit job ước lượng `$0.30` → API từ chối `402/400 BUDGET_EXCEEDED`.
- **Promote to Library Test:** Promote 1 asset AI vào kho → kiểm tra tồn tại trong `footage_index` với `source='ai_generated'` và search ra được ở project mới.

### C.2 Test Cases cho Video Edit & Render
- **Timeline Validator Unit Tests:**
  - Phát hiện gap (khoảng trống không có hình giữa 2 scene).
  - Phát hiện `source_out_s > clip_duration_s` hoặc `speed` ngoài ngưỡng an toàn `[0.75, 1.35]`.
  - Kiểm tra tổng thời lượng video khớp tổng độ dài `audio_tracks` voice (sai số `< 0.2s`).
- **FFmpeg Render Smoke Test (Integration):**
  - Chạy `Edit v0` với 1 `ProductionManifest` mẫu 3 scenes (clip tỷ lệ khác nhau: 1 dọc 9:16, 1 ngang 16:9 test crop, 1 clip ngắn test trim/fit) + audio TTS mock + BGM.
  - Dùng `ffprobe` kiểm tra file MP4 đầu ra: có đủ cả video stream + audio stream, đúng resolution `1080x1920`, `fps = 30`, không bị corrupt frame, thời lượng khớp timeline.
- **Full E2E Test toàn hệ thống (MVP 1 → 4):**
  - Từ 1 brief mới → Brainstorm (dùng KB + Memory + Probe) → Approve Script → Verify (chọn 2 clip kho + 1 clip AI Gen Mock/Real) → Approve Footage → Render MP4 hoàn chỉnh chạy được trên trình duyệt.
