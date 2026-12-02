# Roadmap & Chiến lược chia MVP — AI Content & Video Production System

> Tài liệu này cụ thể hóa `DESIGN.md` thành **4 MVP tăng tiến**, theo chiến lược **Walking Skeleton trước — Tối ưu sau**. Mục tiêu là có hệ thống chạy thông luồng sớm để thu dữ liệu thật (kịch bản thật, clip thật, lỗi thật), từ đó mới chốt và tối ưu các phần chưa rõ (contracts chi tiết, search engine, chống AI slop, KB/Memory, AI Gen, Edit).

---

## 1. Nguyên tắc kiến trúc xuyên suốt (để không đập đi xây lại)

### 1.1 Quy tắc "Khung cứng — Ruột mềm" cho Contracts
Mỗi hợp đồng dữ liệu (`C1`–`C6`) chia làm 2 phần:
- **Khung cứng (chốt ở MVP 1):** định danh (`project_id`, `topic_id`, `script_version`, `scene_id`, `order`, `footage_id`), luồng trạng thái (`status`), và các trường dòng chảy tối thiểu (`narration`, `est_duration_s`, `asset_uri`, `source`).
- **Ruột mềm (siết dần ở MVP 2–4):** các trường phân tích/lọc sâu (`footage_query` chi tiết, enum `shot_type`/`mood`, `extra_fields`, `edits`, hiệu ứng timeline). Ở MVP 1 để optional hoặc `dict` mở, kèm `schema_version` để nâng cấp an toàn.

### 1.2 Quy tắc "Port & Adapter" giữa các khối
Frontend, API Router và luồng nghiệp vụ **chỉ giao tiếp qua Interface (Port)**, tuyệt đối không gọi trực tiếp DB vector, FFmpeg, hay logic prompt:

| Port (Interface cố định từ MVP 1) | MVP 1 (V0 đơn giản nhất) | MVP 2 | MVP 3 | MVP 4 |
|---|---|---|---|---|
| `ContentAgentPort` | `agent-service` (`claude-agent-sdk` + workspace riêng + 5 MCP tools) | + `footage_vocabulary`, `probe_footage` | + `search_kb`, `memory`, caching, anti-slop | Giữ nguyên |
| `FootageEnginePort` | `footage-service` (Postgres `tsvector` + `ILIKE` + hard filter) + `media-worker` (RabbitMQ) | Hybrid (`pgvector` + `tsvector` + RRF + Rerank) | Giữ nguyên + feedback loop | + Auto-prefill khi lưu asset AI |
| `KBPort` | Stub (trả rỗng / chưa bật) | Stub | Tier 1 (full-doc/SQL) → Tier 2 (pgvector chunks) | Giữ nguyên |
| `MemoryPort` | Stub (trả rỗng) | Stub | Structured Rule Memory per topic | Giữ nguyên |
| `AIGenPort` | Mock Adapter (trả clip mẫu / cho upload tay) | Mock Adapter | Mock Adapter | Async Adapter nối bộ công cụ riêng |
| `EditPort` | Xuất `ProductionManifest` JSON (+ concat thô) | Giữ nguyên | Giữ nguyên | Edit v0 (FFmpeg+TTS+Sub) → Edit Agent (Timeline JSON) |

---

## 2. Tổng quan Lộ trình 4 MVP

```mermaid
flowchart LR
    M1[MVP 1: Walking Skeleton<br/>Khung web + DB + Agent v0 + Search v0] --> M2[MVP 2: Footage Engine<br/>Data thật + Hybrid Vector + Probe]
    M2 --> M3[MVP 3: Content Quality<br/>Anti-slop + KB + Memory + Eval]
    M3 --> M4[MVP 4: Production<br/>AI Gen Adapter + Edit v0/Agent]
```

| Giai đoạn | Trọng tâm | Thời gian ước lượng | Đầu ra kiểm chứng được (Deliverable) |
|---|---|---|---|
| **MVP 1** | Dựng khung multi-service + infra đầy đủ chạy thông E2E | 1.5 – 2 tuần | Monorepo tách service (`web` ReactTS, `core-api`, `agent-service` + workspace, `footage-service`, `media-worker`) + Postgres, RabbitMQ, MinIO; chạy thông từ tạo Topic → Manifest JSON |
| **MVP 2** | Giải quyết tìm đúng footage | 1.5 – 2 tuần | Nạp 80–150 clip thật; chốt C4/C5 & enums; Hybrid Search (`pgvector` + `tsvector` + RRF + Rerank); Agent biết `vocabulary` & `probe`; bộ eval `Hit@3 >= 0.75` |
| **MVP 3** | Kịch bản hay, không slop, bám KB | 1.5 – 2 tuần | Bộ quy tắc `writing_skill` chống slop; `KBPort` + `MemoryPort` chạy thật; Prompt Caching + tóm tắt chat; bộ eval chất lượng kịch bản |
| **MVP 4** | Lấp cảnh thiếu & xuất video MP4 | 2 – 3 tuần | `AIGenPort` bất đồng bộ (callback/polling + budget); `EditPort` v0 (FFmpeg + TTS + Sub) → nâng cấp Timeline IR / Edit Agent |

---

## 3. Ma trận tiến hóa dữ liệu & tính năng

| Thành phần | MVP 1 | MVP 2 | MVP 3 | MVP 4 |
|---|---|---|---|---|
| **DB Tables** | `topics`, `topic_versions`, `projects`, `messages`, `script_versions`, `footage_items`, `scene_footage`, `manifests` | + `footage_index` (`VECTOR`, `TSVECTOR`), `search_feedback` | + `kb_documents`, `kb_chunks`, `memory_items`, `eval_runs` | + `ai_gen_jobs`, `edit_jobs`, `timelines` |
| **Contract C3/C5** | `visual` + `keywords` + `duration` (lỏng) | Đầy đủ C4/C5 template + enum + validator lỗi cấu trúc | + `notes` gắn nguồn KB, kiểm tra thời lượng đọc | + `edits` (`in_s`, `out_s`, `speed`, `crop`) |
| **Content Agent** | Chat + sửa trực tiếp DB + diff injection | + Probe kho trước khi approve | + Outline gate + KB + Memory + Anti-slop + Caching | Không đổi |
| **Frontend** | 6 màn cơ bản (Topic, Project list/create, Brainstorm, Verify, Library, Manifest preview) | + Coverage badges, query debugger, search feedback buttons | + Màn KB, UI duyệt Memory rules | + UI tiến độ AI Gen, Video player & render status |

---

## 4. Cổng chuyển pha (Exit Gates)

Không chuyển sang MVP kế tiếp nếu chưa đạt Exit Gate của MVP hiện tại:

1. **Gate MVP 1 → MVP 2:**
   - Một người dùng tự chạy trọn luồng từ *Tạo Topic → Tạo Project → Chat ra kịch bản ≥ 4 scene → Sửa tay 1 scene và Agent thấy được diff → Chọn footage cho mọi scene → Xuất `ProductionManifest` hợp lệ* mà không lỗi 500 hay mất state.
   - Đã nạp được ít nhất **30–50 clip mẫu** qua màn Upload để chuẩn bị dữ liệu thật cho MVP 2.
2. **Gate MVP 2 → MVP 3:**
   - Có **80–150 clip** trong kho với metadata chuẩn C4.
   - Có bộ dữ liệu vàng **30–50 queries** và script eval chạy tự động; đạt mục tiêu tối thiểu `Hit@3 >= 0.70–0.75` và phân loại đúng scene `missing`.
   - Agent gọi `probe_footage` trước khi user approve mà không gây lag UX.
3. **Gate MVP 3 → MVP 4:**
   - Thu thập 15–30 brief mẫu; tỷ lệ kịch bản hợp lệ schema & C5 `>= 95%`, sai lệch thời lượng `<= 10%`.
   - Người dùng đánh giá chất lượng kịch bản hết lỗi slop rõ rệt; KB trích đúng thông số thực; Memory lưu và áp dụng được gu sửa văn.
4. **Gate MVP 4 (Hoàn thiện):**
   - Scene `missing` gọi AI Gen bất đồng bộ thành công, chọn được bản ưng ý, có thể lưu lại vào kho.
   - Từ `ProductionManifest` xuất ra được file `.mp4` có hình, voice-over, phụ đề, chạy ổn định.

---

## 5. Danh sách TDD chi tiết từng MVP

- [TDD MVP 1: Walking Skeleton & Core Boundaries](./tdd/MVP-1-walking-skeleton.md)
- [TDD MVP 2: Footage Search Engine v1 & Agent Grounding](./tdd/MVP-2-footage-engine.md)
- [TDD MVP 3: Anti-Slop Content Agent, KB & Memory](./tdd/MVP-3-content-quality-kb-memory.md)
- [TDD MVP 4: AI Gen Adapter & Video Edit Pipeline](./tdd/MVP-4-ai-gen-and-edit.md)

---

## 6. Những quyết định được phép TRÌ HOÃN vs cần CHỐT NGAY trước khi code MVP 1

**Chốt ngay (mất 10 phút trước khi khởi tạo repo):**
1. Ngôn ngữ chính của phần mô tả kho footage (`vi` hay `en` — khuyến nghị thống nhất 1 ngôn ngữ, ví dụ `vi` nếu team dùng tiếng Việt là chính, hoặc `en` nếu dùng nhiều clip stock quốc tế).
2. Output của MVP 1: dừng ở **Manifest JSON + preview từng clip** hay có thêm **1 nút ghép MP4 thô** qua `media-worker`?
3. **(Đã chốt):** Frontend **React + TypeScript (Vite)**; Queue **RabbitMQ**; Kiến trúc **tách service ngay từ MVP 1**; Agent dùng **`claude-agent-sdk` + workspace folder riêng theo project**.

**Được phép trì hoãn sang MVP 2–4:**
- Danh sách enum `shot_type`/`mood` cuối cùng & model embedding tốt nhất (chốt ở MVP 2 khi có clip thật).
- Kiến trúc chunking KB và RAG vector (chốt ở MVP 3 dựa trên kích thước tài liệu thực tế).
- Provider AI Gen video & công nghệ render video cuối (FFmpeg thuần vs Remotion vs Edit Agent) (chốt ở MVP 4).
