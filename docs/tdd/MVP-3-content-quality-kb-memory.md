# TDD MVP 3: Anti-Slop Content Agent, KB & Memory

- **Điều kiện tiên quyết:** Đạt Exit Gate MVP 2 + đã có 15–20 kịch bản nháp thực tế sinh ra từ MVP 1–2 để phân tích các lỗi văn phong ("AI slop"), lỗi bịa thông tin, và các kiểu chỉnh sửa lặp đi lặp lại của người dùng.
- **Mục tiêu:** Giải quyết triệt để bài toán chất lượng nội dung: (1) viết kịch bản tự nhiên, không sáo rỗng; (2) bám dữ kiện từ kho tri thức (`KBPort`); (3) nhớ gu và bài học sửa văn (`MemoryPort`); (4) tối ưu Prompt Caching & chi phí; (5) có bộ Eval tự động đo lường chất lượng kịch bản.

---

## 1. Kiến trúc Chống "AI Slop" (3 Lớp phòng thủ)

AI slop xảy ra khi model thiếu ràng buộc cụ thể nên rơi vào văn mẫu quảng cáo chung chung (*"đột phá", "nâng tầm trải nghiệm", "không thể bỏ lỡ", "trong thế giới ngày nay..."*). MVP 3 xử lý ở 3 tầng:

### Lớp 1: Chuẩn hóa cấu trúc `writing_skill` trong Topic Config (C2)
Thay vì để `writing_skill` là 1 ô text tự do dễ viết chung chung, UI quản lý Topic cung cấp **khung soạn skill 5 phần** (lưu chung trong Markdown `writing_skill` hoặc structured sections):
1. **Persona & Đối tượng đọc:** nói chuyện với ai, xưng hô thế nào, mức độ thân mật.
2. **Cấu trúc bắt buộc & Nhịp câu:** số chữ tối đa mỗi câu/scene, nhịp chuyển cảnh.
3. **Danh sách Cấm (Negative Constraints / Anti-Slop Lexicon):**
   - Từ sáo rỗng cấm dùng (VD: *"đỉnh cao", "hoàn hảo", "bứt phá", "tất cả trong một"*).
   - Cấu trúc câu cấm (VD: cấm mở bài bằng câu hỏi tu từ sáo rỗng *"Bạn đã bao giờ..."* trừ khi được phép).
4. **Cặp ví dụ Đối chiếu (Good vs Slop Few-shot):** 3–5 cặp cụ thể:
   - *Slop:* "Sản phẩm mang lại trải nghiệm âm thanh sống động vượt trội."
   - *Đạt:* "Đeo lên tai nghe thử ngoài quán cà phê, tiếng ồn xe cộ giảm hẳn, giọng podcast nghe rõ từng chữ."
5. **Quy tắc bám dữ kiện (Grounding Rule):** Mọi con số, thông số kỹ thuật, giá, tính năng bắt buộc phải xuất hiện trong kết quả `search_kb` hoặc input C1; nếu không có thì **hỏi người dùng hoặc ghi `[CẦN XÁC MINH]` trong `notes`**, tuyệt đối không tự bịa.

### Lớp 2: Quy trình 2 pha bắt buộc (Outline Gate) & Tool Enforcement
- Cập nhật System Prompt & Tool state:
  - Khi `script.scenes` đang rỗng, Agent **ưu tiên gọi `set_outline`** trước để chốt luồng ý (`hook`, danh sách `role` + `key_point` từng scene) và **dừng chờ user xác nhận**. Chỉ sau khi user đồng ý (hoặc bảo viết luôn), Agent mới gọi `upsert_scene` viết lời thoại chi tiết.
- Tool `validate_script()` nâng cấp thêm các kiểm tra deterministic:
  - **Slop Regex / Lexicon Check:** Quét lời thoại theo danh sách `banned_phrases` của hệ thống + của riêng Topic. Nếu vi phạm → trả cảnh báo lỗi để Agent tự viết lại trước khi trình bày.
  - **Speaking Rate Check (`estimate_duration`):** Tính số từ (`vi`: ~2.6–3.0 từ/giây, `en`: ~2.3–2.6 từ/giây). Nếu `narration` dài hơn `est_duration_s * max_wps` → báo `NARRATION_TOO_LONG` để tránh lúc ghép video bị tràn tiếng.

### Lớp 3: Tối ưu `writing_skill`, Skill Files & Context Hygiene trong `agent-service`
- **Tách Knowledge vs Core Rules trong Workspace (`claude-agent-sdk`):**
  - Khi `writing_skill` và tài liệu tham khảo dài ra, tận dụng cơ chế **Agent Skills** trong `/data/workspaces/{project_id}/.claude/skills/`: giữ phần quy tắc cốt lõi + banned phrases trong `CLAUDE.md` / prompt hệ thống, còn ví dụ mẫu dài hoặc guideline chi tiết theo loại video đặt trong `SKILL.md` để `claude-agent-sdk` nạp đúng lúc cần.
  - Nếu gọi trực tiếp tầng model/API phụ cho tóm tắt hoặc rerank: sắp xếp stable prefix (`tools` + `system` + `writing_skill` + `active memory rules`) tách biệt khỏi suffix biến đổi (`current_script` + `user_diff`) để tối ưu Prompt Caching.
- **Tóm tắt lịch sử khi chat dài (Conversation Compaction):**
  - Vì tài liệu kịch bản (C3) đã lưu riêng ở `core-api`, khi lịch sử chat vượt ngưỡng (VD `> 20` lượt hoặc `> 40k` tokens), `agent-service` nén phần đầu thành 1 bản tóm tắt quyết định thiết kế (`conversation_summary`) lưu DB, giữ nguyên 6–8 lượt gần nhất (hoặc khởi tạo lại session `claude-agent-sdk` sạch từ summary + `current_script.json`).

---

## 2. Thiết kế KB Architecture (`KBPort` — Progressive)

Nguyên tắc: **Không làm Vector RAG nặng khi chưa cần.** Bọc mọi thứ sau `KBPort` và triển khai theo 2 tier.

### 2.1 Database Schema KB
```sql
CREATE TABLE kb_documents (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    topic_tags JSONB DEFAULT '[]',            -- lọc theo TopicConfig.kb_scope
    source_type TEXT NOT NULL,                -- "markdown" | "pdf" | "url" | "product_sheet"
    raw_content TEXT NOT NULL,
    token_count INT NOT NULL,
    metadata JSONB DEFAULT '{}',
    is_active BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE kb_chunks (
    id TEXT PRIMARY KEY,
    document_id TEXT REFERENCES kb_documents(id) ON DELETE CASCADE,
    chunk_index INT NOT NULL,
    heading_path TEXT DEFAULT '',
    content TEXT NOT NULL,
    embedding vector(1024),                   -- nullable ở Tier 1, bắt buộc ở Tier 2
    tsv tsvector NOT NULL
);

CREATE INDEX idx_kb_chunks_tsv ON kb_chunks USING gin (tsv);
CREATE INDEX idx_kb_chunks_vec ON kb_chunks USING hnsw (embedding vector_cosine_ops);
```

### 2.2 Chiến lược 2 Tier cho `search_kb`
- **Tier 1 (Khi tổng tài liệu khớp `kb_scope` của Topic nhỏ, `< 15,000` tokens):**
  - `get_kb_overview(topic_id)` có thể trả thẳng tóm tắt/bảng thông số cốt lõi, và `search_kb` dùng Postgres `tsvector` + trả nguyên section theo heading để không bị đứt ngữ cảnh bảng biểu.
- **Tier 2 (Khi KB lớn):**
  - Chunk tài liệu theo Markdown heading (`max ~400–600 tokens/chunk`, overlap ~50 tokens, giữ nguyên bảng thông số trong 1 chunk).
  - Search Hybrid (`pgvector` + `tsvector` + RRF) lọc theo `topic_tags` của `TopicConfig.kb_scope`.
- **Trả về có trích nguồn:** mỗi hit trả `chunk_id`, `doc_title`, `heading_path`, `content`. Khi Agent dùng số liệu đó viết scene, tool `upsert_scene` khuyến khích ghi `kb_refs: [chunk_id]` vào `scene.notes` để người dùng kiểm chứng ở Script Editor.

---

## 3. Thiết kế Memory Architecture (`MemoryPort` — Progressive)

Tránh làm "vector memory" mù mờ khiến Agent nhớ nhầm hoặc tự ghi rác. MVP 3 dùng **Structured Rule Memory có kiểm soát**:

### 3.1 Database Schema Memory
```sql
CREATE TABLE memory_items (
    id TEXT PRIMARY KEY,
    scope TEXT NOT NULL,                      -- "global" | "topic:{topic_id}"
    category TEXT NOT NULL,                   -- "style_preference" | "banned_phrase" | "domain_fact" | "footage_lesson"
    rule_text TEXT NOT NULL,                  -- câu quy tắc ngắn, rõ ràng
    source TEXT NOT NULL,                     -- "user_explicit" | "agent_extracted" | "edit_pattern"
    status TEXT NOT NULL DEFAULT 'proposed',  -- "proposed" | "active" | "archived"
    confidence DOUBLE PRECISION DEFAULT 1.0,
    created_from_project_id TEXT,
    created_at TIMESTAMPTZ DEFAULT NOW()
);
```

### 3.2 Vòng đời Memory an toàn (Human-in-the-loop)
1. **Ghi nhận:**
   - Khi người dùng nhắc rõ trong chat (*"Từ sau đừng xưng 'mình' nữa, xưng 'tôi'"*) hoặc sửa tay cùng một kiểu lỗi ở ≥ 2 scene → Agent gọi `memory_save(scope, category, rule_text)` → lưu với `status='proposed'` (hoặc `active` nếu user ra lệnh trực tiếp, có thông báo UI để undo).
2. **Đọc & Áp dụng:**
   - Lúc bắt đầu turn, `MemoryPort.get_rules(topic_id)` lấy tối đa **20–30 rule `active`** (ưu tiên rule mới nhất của topic đó + global) tiêm thẳng vào `system` prompt (nằm trong phần cached prefix!).
   - Nếu vượt quá 30 rule trong tương lai → lúc đó mới mở thêm `memory_search` theo vector/keyword.
3. **Quản trị trên UI:**
   - Có tab **"Bộ nhớ & Gu viết"** trong màn Topic / Project Settings để người dùng duyệt `proposed → active`, sửa câu chữ hoặc xóa rule sai.

---

## 4. Nâng cấp Content Agent & Frontend (MVP 3)

### 4.1 Bộ Tools đầy đủ của Content Agent
Gồm 5 tool MVP 1 + 2 tool MVP 2 + 3 tool mới của MVP 3:
- `search_kb(query, doc_type?)`
- `search_past_scripts(query, topic_id?)` (tham khảo kịch bản `approved` cũ để tránh lặp hook/góc tiếp cận)
- `memory_save(category, rule_text, scope='topic')`

### 4.2 Frontend bổ sung ở MVP 3
1. **Màn Quản lý KB (`/kb`):** Upload Markdown/PDF/Text, gán `topic_tags`, xem chunks đã tách, test search KB thử.
2. **Màn Topic Manager nâng cấp:**
   - Form cấu trúc cho `writing_skill` (tabs: *Phong cách & Luật*, *Ví dụ Đạt/Slop*, *Từ cấm*), cấu hình `kb_scope`.
   - Nút **"Thử Topic" (Sandbox):** nhập 1 brief nhanh → chạy Agent tạo nháp không lưu thành project để tinh chỉnh `writing_skill` ngay tại chỗ.
3. **Brainstorm Screen:** Hiển thị nút badge cảnh báo nếu scene dính từ cấm hoặc quá tốc độ đọc; hiển thị gợi ý "Lưu thành quy tắc nhớ?" khi user sửa tay câu văn.

---

## 5. Bộ Eval Chất lượng Kịch bản & Kiểm thử (MVP 3)

### 5.1 Golden Brief Suite (`tests/eval/script_briefs.jsonl`)
- 15–30 brief thật rải đều across các topic đã tạo (tối thiểu 2–3 topic được chăm chút kỹ).

### 5.2 Pipeline Eval Tự động (`make eval-agent`)
Chạy Agent ở chế độ không tương tác (giả lập user confirm outline hoặc single-shot brief) trên tập brief và đo:

| Nhóm chỉ số | Cách đo | Mục tiêu |
|---|---|---|
| **Schema & Contract Compliance** | Tỉ lệ chạy `validate_script()` + `validate_footage_query()` pass không lỗi | `>= 95%` |
| **Duration Accuracy** | `|sum(est_duration_s) - target_duration_s| / target_duration_s` & kiểm tra WPM lời thoại | `<= 10%` |
| **Anti-Slop Score (Deterministic)** | Số lần xuất hiện cụm từ trong `banned_phrases` / tổng số kịch bản | `0` lỗi cứng |
| **Footage Grounding (từ MVP 2)** | Tỉ lệ scene đạt `coverage = good/weak` khi probe trên kho thật | Tăng so với baseline MVP 2 |
| **Fact Grounding (LLM-as-judge)** | Judge đối chiếu claim số liệu trong kịch bản với output `search_kb` đã gọi | Không bịa số liệu |
| **Writing Quality (Human + Judge)** | Rubric 1–5 điểm (Hook tự nhiên, Mạch logic, Không sáo rỗng, Chuyển cảnh mượt) | `>= 4.0 / 5.0` |
| **Prompt Cache Efficiency** | Tỉ lệ `cache_read_input_tokens / total_input_tokens` trên các phiên chat multi-turn | `>= 60%` từ turn 2 trở đi |

### 5.3 Test Cases kỹ thuật (Unit & Integration)
- **Diff & Memory test:** User sửa tay 1 câu thoại → turn sau Agent nhận biết đúng diff và không ghi đè lại đoạn user vừa sửa.
- **Anti-slop validator test:** Lời thoại chứa từ cấm hoặc vượt quá WPM chuẩn → `upsert_scene` hoặc `validate_script` trả lỗi rõ ràng để Agent tự sửa.
- **Cache prefix stability test:** Kiểm tra log request gửi lên Anthropic API qua 3 lượt chat liên tiếp giữ nguyên byte-for-byte phần `tools` + `system` prefix (tránh lỗi vô tình chèn timestamp hay ID động vào đầu `system`).
- **Compaction test:** Hội thoại 25 lượt → kích hoạt nén còn summary + 6 lượt cuối → Agent vẫn nhớ quyết định từ lượt đầu và không làm sai `script_versions`.
