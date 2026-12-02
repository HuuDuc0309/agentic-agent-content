# PLAN V2: AI Content & Video Production System

> Phiên bản làm lại dựa trên mô tả đã được làm rõ. **Thay thế `plan.md` cũ** (bản cũ dựa trên brief chưa rõ: multi-agent chuyên biệt, workflow kéo thả... nay không còn là trọng tâm).
>
> **Trọng tâm của bản này:** (1) hợp đồng dữ liệu giữa các thành phần, (2) Content Agent, (3) Footage Engine, (4) kế hoạch xây hệ thống. Agent dựng video chưa thiết kế, chỉ chừa điểm cắm (mục 7).

---

## 1. Hiểu lại bài toán

### 1.1 Luồng nghiệp vụ

```mermaid
flowchart LR
    A[1. Tạo project<br/>chọn topic + thông số] --> B[2. Brainstorm kịch bản<br/>chat với Content Agent]
    B -->|approve| C[3. Footage Engine<br/>tìm footage cho từng scene]
    C --> D[4. Verify footage<br/>theo từng scene]
    D -->|scene thiếu| E[AI Gen scene<br/>bộ công cụ riêng]
    E --> D
    D -->|approve| F[5. Agent edit video<br/>chưa thiết kế]
    F --> G[Video hoàn chỉnh]
```

- **1 project = 1 phiên làm việc.** Project đi qua các trạng thái tuần tự, mỗi bước có cổng "approve".
- **Topic** (chủ đề) là đơn vị cấu hình: mỗi topic có skill/contract viết riêng, nên cần màn hình quản lý topic.
- **Scene** là đơn vị xuyên suốt: kịch bản chia theo scene, mỗi scene có mô tả footage dùng làm text search, footage được chọn theo scene, video được dựng theo scene.

### 1.2 Phạm vi bản này

| Trong phạm vi | Chưa làm (ghi nhận) |
|---|---|
| Quản lý project, topic, thông số chung | Auto-sinh metadata footage (đã gác lại) |
| Content Agent + màn brainstorm (chat + script editor) | Tìm kiếm theo đoạn con/timestamp trong video (v2 của engine) |
| Footage library (upload thủ công + metadata) + Footage Engine | Thiết kế chi tiết agent edit video |
| Màn verify footage theo scene | Đăng bài lên mạng xã hội |
| Điểm cắm cho AI Gen (bạn tự làm bộ công cụ) | Multi-user/phân quyền phức tạp |
| Điểm cắm cho agent edit (manifest bàn giao) | |

### 1.3 Giả định (nói lại nếu sai)

1. Mỗi video upload vào kho là **một clip ngắn, thiên về một cảnh** (khoảng vài giây đến dưới 30 giây). Engine v1 tìm ở mức **video/clip**. Nếu kho là video dài nhiều cảnh thì cần thêm bước chia đoạn (mục 5.9).
2. Metadata footage do người dùng điền tay khi upload (title, description, summary, hashtag...). Chất lượng tìm kiếm phụ thuộc chất lượng metadata nên cần form có cấu trúc và kiểm tra đầy đủ.
3. Người dùng chính là bạn hoặc nhóm nhỏ, chưa cần quy mô lớn.
4. Ngôn ngữ **đầu ra** của video có thể thay đổi theo project, nhưng **ngôn ngữ mô tả footage** nên cố định một ngôn ngữ cho cả kho (xem mục 2.4).

---

## 2. Các hợp đồng dữ liệu (làm trước tiên)

Đây là phần quyết định hệ thống chạy trơn tru. Mỗi hợp đồng là một **JSON Schema/Pydantic model có version**, đặt trong `contracts/` và dùng chung cho backend, frontend và agent.

| # | Hợp đồng | Ai tạo | Ai dùng |
|---|---|---|---|
| C1 | Project Params | Frontend (màn tạo project) | Content Agent, Edit Agent |
| C2 | Topic Config | Màn quản lý topic | Content Agent |
| C3 | Script & Scene | Content Agent / người dùng | Footage Engine, màn verify, Edit Agent |
| C4 | Footage Descriptor | Màn upload footage | Footage Engine (index) |
| C5 | Footage Query | Content Agent / người dùng chỉnh | Footage Engine (search) |
| C6 | Production Manifest | Hệ thống sau khi approve footage | Agent edit video |

### 2.1 C1: Project Params (chung cho mọi topic)

```json
{
  "project_id": "prj_001",
  "name": "Video giới thiệu sản phẩm X",
  "topic_id": "topic_review",
  "target_duration_s": 45,
  "output_language": "vi",
  "aspect_ratio": "9:16",
  "tone": "thân thiện",
  "audience": "người mới",
  "extra": {}
}
```

- Các trường trên là **hardcode, topic nào cũng có**. Trường riêng của topic nằm trong `extra` và được khai báo bởi Topic Config (C2) để frontend tự sinh form.

### 2.2 C2: Topic Config

Một topic là một "gói cấu hình" gồm cách viết, ràng buộc cấu trúc và thông số riêng.

```json
{
  "topic_id": "topic_review",
  "name": "Review sản phẩm",
  "version": 3,
  "writing_skill": "# Skill: viết review\n## Cấu trúc\n1. Hook ...\n2. ...\n## Văn phong ...",
  "structure_hint": ["hook", "giới thiệu", "ưu điểm", "nhược điểm", "kết luận", "cta"],
  "scene_rules": {
    "min_scenes": 5,
    "max_scenes": 12,
    "scene_duration_range_s": [3, 8]
  },
  "extra_fields": [
    { "key": "product_name", "label": "Tên sản phẩm", "type": "text", "required": true }
  ],
  "kb_scope": { "tags": ["review", "product"] },
  "footage_hints": { "preferred_shot_types": ["close_up", "medium"], "avoid": ["cảnh người nổi tiếng"] },
  "is_active": true
}
```

- `writing_skill` là Markdown, **là phần "skill viết" của riêng topic**. Lưu trong DB, chỉnh bằng màn quản lý topic.
- Có version: project ghi lại `topic_version` đã dùng để tái lập kết quả.

### 2.3 C3: Script & Scene

Kịch bản **không phải đoạn chat**, mà là một **tài liệu có cấu trúc, có phiên bản**. Chat chỉ là cách chỉnh tài liệu này.

```json
{
  "script_id": "scr_001",
  "project_id": "prj_001",
  "version": 4,
  "status": "draft",
  "hook": "Bạn có biết ...?",
  "caption": "...",
  "cta": "...",
  "scenes": [
    {
      "scene_id": "sc_03",
      "order": 3,
      "role": "ưu điểm",
      "narration": "Pin dùng liền hai ngày không cần sạc.",
      "on_screen_text": "Pin 2 ngày",
      "est_duration_s": 5.2,
      "footage_query": {
        "visual": "cận cảnh điện thoại đang đặt trên bàn, màn hình hiện biểu tượng pin đầy",
        "subjects": ["điện thoại"],
        "actions": ["đặt trên bàn"],
        "setting": "bàn làm việc",
        "shot_type": "close_up",
        "mood": "calm",
        "keywords": ["pin", "điện thoại", "sạc"],
        "must_have": ["điện thoại"],
        "avoid": ["người"],
        "min_duration_s": 5
      },
      "footage_selection": null,
      "notes": ""
    }
  ]
}
```

Quy tắc:

- Mỗi scene bắt buộc có `narration` và `footage_query` hợp lệ theo C5.
- Tổng `est_duration_s` phải xấp xỉ `target_duration_s` (sai lệch cho phép, ví dụ ±10%).
- `status`: `draft` → `approved`. Sau khi approve thì khóa phiên bản; sửa tiếp sẽ tạo phiên bản mới.
- `footage_selection` được điền ở bước verify (mục 6).

### 2.4 C4: Footage Descriptor (phía kho)

Kho footage có hai lớp:

1. **Metadata người dùng nhập** (hiển thị, quản lý): title, description, summary, hashtag...
2. **Descriptor chuẩn hóa** (dùng để index): sinh từ metadata theo **một template cố định**.

Ý tưởng cốt lõi: **tài liệu trong kho và truy vấn đều được render ra cùng một template văn bản**, nhờ đó khoảng cách ngữ nghĩa giữa "cái mô tả" và "cái cần tìm" nhỏ nhất.

Template chuẩn (ví dụ):

```
[CẢNH] {title}
[HÌNH ẢNH] {visual}
[CHỦ THỂ] {subjects}
[HÀNH ĐỘNG] {actions}
[BỐI CẢNH] {setting}
[GÓC QUAY] {shot_type}
[CẢM XÚC] {mood}
[TỪ KHÓA] {keywords}
```

Ánh xạ từ metadata hiện có của bạn:

| Metadata nhập tay | Trường descriptor | Ghi chú |
|---|---|---|
| title | `[CẢNH]` | Tên ngắn gọn |
| description | `[HÌNH ẢNH]` (+ chủ thể, hành động, bối cảnh) | Mô tả những gì **nhìn thấy được** |
| summary | Không đưa vào vector chính; dùng cho hiển thị và bước rerank | |
| hashtag | `[TỪ KHÓA]` | Chuẩn hóa chữ thường, bỏ dấu `#` |
| (thêm) shot_type, mood | Trường **enum** | Danh sách đóng để lọc ổn định |

Nguyên tắc:

- **Một ngôn ngữ mô tả cho cả kho** (ví dụ tiếng Việt hoặc tiếng Anh). Content Agent luôn viết `footage_query` bằng ngôn ngữ này, bất kể ngôn ngữ lời thoại của video. Dùng embedding đa ngôn ngữ (ví dụ BGE-M3) làm lớp an toàn, không làm lớp chính.
- Mô tả theo **nội dung nhìn thấy được**, không viết ý đồ marketing ("cảnh truyền cảm hứng").
- Form upload hiển thị gợi ý và **điểm đầy đủ metadata** (thiếu `visual`/`keywords` thì cảnh báo).
- Template có `contract_version`. Đổi template thì chạy lại job reindex.

Enum gợi ý (tùy chỉnh theo kho của bạn):

| Trường | Giá trị |
|---|---|
| `shot_type` | `extreme_close_up`, `close_up`, `medium`, `wide`, `aerial`, `pov`, `screen_capture` |
| `mood` | `calm`, `energetic`, `warm`, `serious`, `playful`, `dramatic`, `neutral` |
| `orientation` | `vertical`, `horizontal`, `square` (tự suy ra từ file) |

### 2.5 C5: Footage Query (phía truy vấn)

Chính là phần `footage_query` trong scene, **cùng các trường với descriptor**, cộng thêm các trường điều khiển tìm kiếm:

| Trường | Loại | Vai trò |
|---|---|---|
| `visual`, `subjects`, `actions`, `setting`, `shot_type`, `mood`, `keywords` | Giống descriptor | Render qua **cùng template** để embed |
| `must_have` | list text | Từ khóa **bắt buộc** (lọc cứng hoặc boost mạnh) |
| `avoid` | list text | Loại trừ/phạt |
| `min_duration_s` | số | Lọc cứng theo độ dài clip |
| `orientation` | enum | Lọc theo tỷ lệ khung hình (suy từ `aspect_ratio` project) |

Quy tắc kiểm tra hợp lệ (**validator của engine**, dùng chung với agent):

1. `visual` bắt buộc, độ dài hợp lý (ví dụ 8 đến 40 từ), không chứa lời thoại.
2. `shot_type`, `mood` phải thuộc enum.
3. `must_have` tối đa 3 mục để tránh truy vấn quá chặt.
4. `keywords` từ 2 đến 8 mục, chữ thường.
5. Không dùng tên riêng/thương hiệu nếu kho không có (cảnh báo mềm).

Validator trả lỗi dạng máy đọc được để agent tự sửa:

```json
{ "valid": false, "errors": [{ "path": "scenes[2].footage_query.shot_type", "code": "ENUM", "message": "close_shot không hợp lệ", "allowed": ["close_up", "medium", "wide"] }] }
```

### 2.6 C6: Production Manifest (bàn giao cho agent edit)

Sinh ra khi người dùng approve bước verify footage. Đây là **đầu vào duy nhất** của agent edit, nhờ vậy bạn có thể thiết kế agent edit sau mà không đụng các bước trước.

```json
{
  "project_id": "prj_001",
  "params": { "target_duration_s": 45, "output_language": "vi", "aspect_ratio": "9:16" },
  "script_version": 4,
  "hook": "...", "caption": "...", "cta": "...",
  "scenes": [
    {
      "scene_id": "sc_03",
      "order": 3,
      "narration": "...",
      "on_screen_text": "...",
      "target_duration_s": 5.2,
      "footage": {
        "source": "library",
        "footage_id": "ft_118",
        "uri": "s3://.../ft_118.mp4",
        "in_s": 0.0,
        "out_s": 5.2,
        "edits": []
      }
    },
    {
      "scene_id": "sc_04",
      "order": 4,
      "footage": { "source": "ai_generated", "asset_id": "gen_22", "uri": "s3://.../gen_22.mp4", "in_s": 0.0, "out_s": 4.0 }
    }
  ]
}
```

---

## 3. Content Agent

### 3.1 Vai trò và ranh giới

- **Một agent duy nhất** dựng bằng **Claude Agent SDK**, hành vi thay đổi theo **topic** (nạp skill và quy tắc của topic vào mỗi phiên).
- Agent **không** tự do trên máy chủ. Chỉ được dùng các tool do bạn cung cấp; tắt các tool tích hợp sẵn như đọc/ghi file, chạy lệnh (cấu hình bằng quyền `allowedTools`/`permissionMode`).
- Agent **chỉnh tài liệu kịch bản có cấu trúc (C3) thông qua tool**, không chỉ trả văn bản trong chat.

### 3.2 Những gì Agent SDK cung cấp và dùng ở đâu

Các tính năng sau được mô tả trong tài liệu chính thức của Agent SDK: custom tool qua MCP server chạy cùng tiến trình, kết nối MCP server ngoài, session (tiếp tục/resume/fork), Agent Skills, hook, structured output và streaming. Tài liệu: [custom tools](https://code.claude.com/docs/en/agent-sdk/custom-tools), [sessions](https://code.claude.com/docs/en/agent-sdk/sessions), [skills](https://code.claude.com/docs/en/agent-sdk/skills), [streaming output](https://code.claude.com/docs/en/agent-sdk/streaming-output), [structured outputs](https://code.claude.com/docs/en/agent-sdk/structured-outputs), [MCP](https://code.claude.com/docs/en/agent-sdk/mcp).

| Nhu cầu của bạn | Dùng tính năng SDK nào |
|---|---|
| KB, script editor, probe footage, memory | **Custom tools** (in-process MCP server) |
| Tool từ nguồn ngoài (nếu có) | **MCP server ngoài** |
| Chat nhiều lượt, quay lại project cũ | **Session resume** (map `project_id` ↔ `session_id`) |
| Chat hiện chữ dần cho người dùng | **Streaming output** → SSE ra frontend |
| Ép định dạng dữ liệu | **Structured output / validate trong tool** |
| Quy tắc viết riêng từng topic | Nạp `writing_skill` vào system prompt, hoặc dùng **Agent Skills** (xem 3.4) |
| Chặn hành vi nguy hiểm, giới hạn chi phí | **Hooks**, `max_turns`, ngân sách |

> Cần kiểm tra khi triển khai (đừng giả định): cách SDK lưu session, chạy nhiều instance backend cùng lúc ra sao, mỗi phiên tốn bao nhiêu tài nguyên tiến trình. Vì vậy **không dùng session làm nguồn sự thật**; nguồn sự thật là DB (mục 3.3).

### 3.3 Nguyên tắc thiết kế quan trọng nhất: kịch bản là dữ liệu, chat chỉ là giao diện

```mermaid
flowchart LR
    U[Người dùng] -- chat --> AG[Content Agent]
    U -- sửa tay --> ED[Script Editor UI]
    AG -- tool: update_scene... --> DB[(script_versions<br/>scenes)]
    ED -- lưu --> DB
    DB -- diff & phiên bản hiện tại --> AG
    DB --> ED
```

- Cả agent lẫn người dùng đều ghi vào **cùng một tài liệu** (C3) trong DB.
- Mỗi lần người dùng gửi tin nhắn, backend **tiêm vào ngữ cảnh**: phiên bản kịch bản hiện tại + **diff** so với lần agent nhìn thấy gần nhất. Nhờ vậy agent biết người dùng đã sửa tay gì.
- Lịch sử chat lưu trong DB: nếu session SDK hỏng hoặc đổi instance, dựng lại được phiên từ DB (kịch bản hiện tại + tóm tắt hội thoại).
- Khi người dùng bấm **Approve**: khóa phiên bản, chuyển sang bước footage.

### 3.4 Cách nạp topic vào agent

Hai cách, nên bắt đầu bằng cách A:

| Cách | Mô tả | Ưu | Nhược |
|---|---|---|---|
| **A. Tiêm vào system prompt (khuyên dùng v1)** | Ghép: prompt gốc + `writing_skill` của topic + thông số project (C1) + quy tắc scene + hướng dẫn contract C5 | Đơn giản, sửa topic trong DB có hiệu lực ngay, dễ debug | Prompt dài nếu skill dài |
| B. Agent Skills (thư mục `SKILL.md`) | Sinh thư mục skill từ DB cho từng phiên, agent nạp khi cần | Tiết kiệm ngữ cảnh khi skill lớn | Phức tạp: phải đồng bộ DB ↔ thư mục, cần cho SDK đọc file |

Nâng cấp lên B khi `writing_skill` của các topic dài và nhiều, hoặc khi muốn tách phần "kiến thức tham khảo" ra khỏi phần quy tắc cốt lõi.

### 3.5 Bộ tool của Content Agent

| Nhóm | Tool | Chức năng |
|---|---|---|
| **Kịch bản** | `get_script()` | Lấy kịch bản hiện tại (C3) |
| | `set_outline(outline)` | Đặt dàn ý/các scene khung |
| | `upsert_scene(scene)` | Thêm/sửa một scene (validate C5 ngay khi ghi) |
| | `delete_scene(scene_id)`, `reorder_scenes(ids)` | Xóa, sắp xếp lại |
| | `validate_script()` | Kiểm tra toàn bộ: schema, tổng thời lượng, contract C5, số scene |
| | `estimate_duration(text, lang)` | Ước lượng thời lượng đọc lời thoại |
| **Tri thức** | `search_kb(query, filters)` | Tìm trong kho tri thức (KB) |
| | `search_past_scripts(query)` | Tìm kịch bản cũ để tham khảo, tránh trùng |
| **Nhận biết kho footage** | `footage_vocabulary(topic?)` | Trả về nhóm từ khóa, chủ thể, bối cảnh **đang có** trong kho |
| | `probe_footage(footage_query)` | Thử tìm nhanh, trả về điểm cao nhất và số lượng ứng viên đạt ngưỡng |
| **Bộ nhớ** | `memory_search(query)`, `memory_save(note)` | Sở thích người dùng, bài học theo topic (cấu hình chi tiết sau) |
| **Khác** | MCP ngoài nếu có | Tự cấu hình |

### 3.6 Điểm tối ưu then chốt: viết kịch bản "biết trước kho có gì"

Nguyên tắc "ưu tiên tái sử dụng" nghĩa là kịch bản nên **được viết sao cho khớp với footage đang có**, chứ không viết trước rồi mới phát hiện thiếu. Cách làm:

1. **Từ vựng của kho:** `footage_vocabulary()` cho agent biết kho có những chủ thể, bối cảnh, góc quay nào. Agent dùng đúng từ đó khi viết `footage_query`.
2. **Probe sớm:** sau khi có bản nháp scene, agent (hoặc người dùng bấm nút "Kiểm tra footage") gọi `probe_footage` để biết scene nào có khả năng thiếu. Agent đề xuất: đổi mô tả cho khớp kho, hoặc ghi nhận scene đó sẽ cần AI Gen.
3. **Hiển thị trong script editor:** mỗi scene có huy hiệu "đã có footage khớp / yếu / chưa có" (kết quả probe, cache lại).
4. Probe chỉ chạy **theo yêu cầu hoặc ở mốc nhất định** (trước khi approve), không gọi cho mọi lần sửa nhỏ để tránh chậm và tốn kém.

### 3.7 Quy trình hội thoại gợi ý (do prompt điều khiển)

1. **Làm rõ:** hỏi tối đa vài câu cần thiết (mục tiêu, đối tượng, ý chính, điều cấm) dựa trên topic. Thông tin đã có trong C1 thì không hỏi lại.
2. **Truy xuất:** gọi KB và kịch bản cũ.
3. **Đề xuất dàn ý** (`set_outline`) và xin người dùng xác nhận trước khi viết chi tiết (tránh viết dài rồi bị bác).
4. **Viết chi tiết từng scene** (`upsert_scene`), có `footage_query` theo C5.
5. **Tự kiểm tra:** `validate_script`, `estimate_duration`, tùy chọn `probe_footage`.
6. **Trình bày và chỉnh sửa** theo phản hồi; lưu bài học vào memory khi người dùng sửa theo một xu hướng rõ ràng.
7. **Approve** do người dùng bấm, không phải agent tự quyết.

### 3.8 Chất lượng, chi phí, an toàn

| Vấn đề | Cách xử lý |
|---|---|
| Agent ghi dữ liệu sai schema | Tool validate trước khi ghi, trả lỗi có cấu trúc để agent tự sửa |
| Chat dài làm phình ngữ cảnh | Kịch bản nằm ngoài chat; tóm tắt hội thoại cũ; chỉ tiêm kịch bản hiện tại + diff |
| Lặp vô hạn / tốn tiền | `max_turns`, ngân sách token mỗi project, hook cảnh báo |
| Tool nguy hiểm | Tắt tool tích hợp sẵn không cần; chỉ bật tool trong danh sách |
| Nội dung bịa thông tin | Bắt buộc bám KB với các claim về sản phẩm/số liệu; gắn nguồn trong `notes` |
| Chọn model | Dùng model mạnh cho bước viết; có thể dùng model nhỏ cho các bước phụ (tóm tắt hội thoại, phân loại). Chốt phiên bản model khi triển khai vì tên và giá thay đổi |

### 3.9 Đánh giá Content Agent

Tập kiểm thử vàng: 15 đến 30 brief, rải đều các topic.

| Chỉ số | Cách đo | Mục tiêu khởi điểm |
|---|---|---|
| Hợp lệ schema | Tỉ lệ kịch bản qua `validate_script` ngay lần đầu | ≥ 95% |
| Tuân thủ contract C5 | Tỉ lệ `footage_query` qua validator | ≥ 95% |
| Khớp thời lượng | Sai lệch giữa tổng `est_duration_s` và `target_duration_s` | ≤ 10% |
| Độ phủ footage | Điểm top-1 trung bình và tỉ lệ scene có ứng viên đạt ngưỡng (qua probe) trên kho thật | Theo dõi, tăng dần |
| Số lượt chỉnh | Số vòng chat trung bình đến khi approve | Giảm dần |
| Chất lượng viết | Chấm theo rubric của từng topic (người chấm, kèm LLM-as-judge tham khảo) | ≥ 4/5 |

---

## 4. Quản lý Topic (màn cấu hình)

Màn hình cho phép:

- Tạo/sửa/nhân bản/tắt topic.
- Soạn `writing_skill` (editor Markdown) và xem trước.
- Khai báo `extra_fields` (form động cho màn tạo project).
- Đặt `scene_rules`, `structure_hint`, `kb_scope`, `footage_hints`.
- **Nút "thử topic":** nhập một brief mẫu, chạy agent ở chế độ thử (không lưu thành project) để xem ngay kết quả.
- Lưu **phiên bản** mỗi lần sửa; project cũ giữ nguyên phiên bản đã dùng.

---

## 5. Footage Engine

### 5.1 Phạm vi và ranh giới

Engine là **một module độc lập có API rõ ràng**, không biết gì về agent hay project. Thứ duy nhất nó cần biết là C4 (descriptor) và C5 (query). Điều này cho phép:

- Test và đánh giá riêng bằng bộ dữ liệu vàng.
- Thay thuật toán bên trong (embedding, rerank) mà không đụng agent/UI.
- Về sau thêm tự động sinh metadata hoặc tìm theo đoạn mà không đổi hợp đồng.

### 5.2 Kiến trúc

```mermaid
flowchart TB
    subgraph Ingest
      UP[Upload video + form metadata] --> VAL[Validate metadata]
      VAL --> NORM[Chuẩn hóa + render template C4]
      NORM --> EMB[Embedding]
      EMB --> IDX[(Postgres + pgvector + tsvector)]
      UP --> PROC[Tạo proxy, thumbnail, đọc độ dài/khung hình]
    end
    subgraph Search
      Q[Footage Query C5] --> QV[Validate query]
      QV --> QR[Render template C5 → text]
      QR --> QE[Embedding]
      QE --> HYB[Dense + Full-text + Filter]
      HYB --> RRF[Hợp nhất RRF]
      RRF --> RR[Rerank top N]
      RR --> DIV[Đa dạng hóa / tránh trùng]
      DIV --> OUT[Top-K kèm điểm + lý do]
    end
    IDX --> HYB
```

### 5.3 Ingest (kho footage)

1. Người dùng upload file kèm form metadata (C4).
2. Hệ thống đọc thông số kỹ thuật: độ dài, độ phân giải, tỷ lệ khung hình, fps.
3. Tạo **proxy nhẹ** (xem nhanh) và **thumbnail**.
4. Validate metadata, tính **điểm đầy đủ** và cảnh báo trường thiếu.
5. Render descriptor theo template, tính embedding, lưu vector + tsvector + các cột lọc.
6. Cho phép **sửa metadata sau này** (tự reindex) và **xóa/ẩn** footage.
7. Lưu `contract_version` và `embedding_model` để biết khi nào cần reindex.

### 5.4 Search: thuật toán v1

Với mỗi `footage_query` (C5):

| Bước | Nội dung |
|---|---|
| 1. Validate | Kiểm tra theo quy tắc mục 2.5 |
| 2. Lọc cứng | `min_duration_s`, `orientation`; footage đã ẩn/xóa |
| 3. Dense | Embed văn bản render từ template, lấy top 30 theo cosine |
| 4. Full-text | Tìm theo `keywords`, `must_have` trên tsvector, top 30 |
| 5. Hợp nhất | **RRF** (Reciprocal Rank Fusion) giữa dense và full-text |
| 6. Boost/phạt | Boost nếu khớp `must_have`, `shot_type`, `mood`; phạt nếu dính `avoid` |
| 7. Rerank (tùy chọn) | Cross-encoder (ví dụ bge-reranker) hoặc LLM chấm top 10 theo "có dùng được cho scene này không", dùng `summary` làm ngữ cảnh thêm |
| 8. Đa dạng hóa | Khi tìm cho cả kịch bản: tránh chọn cùng một clip cho nhiều scene (phạt clip đã được gán, hoặc MMR) |
| 9. Trả về | Top-K kèm `score`, `match_reasons`, `matched_fields`, thumbnail, độ dài |

Ví dụ kết quả:

```json
{
  "scene_id": "sc_03",
  "status": "ok",
  "candidates": [
    {
      "footage_id": "ft_118",
      "score": 0.82,
      "match_reasons": ["khớp shot_type=close_up", "từ khóa: pin, điện thoại"],
      "duration_s": 6.4,
      "thumbnail_uri": "s3://.../ft_118.jpg",
      "preview_uri": "s3://.../ft_118_proxy.mp4"
    }
  ],
  "coverage": "good"
}
```

`coverage` suy ra từ ngưỡng: `good` (top-1 đạt ngưỡng cao), `weak` (đạt ngưỡng thấp), `missing` (không có gì đạt). Scene `missing` là ứng viên cho AI Gen.

### 5.5 API của engine

| Method + Path | Mô tả |
|---|---|
| `POST /footage/items` | Upload + metadata, bắt đầu ingest |
| `GET /footage/items`, `GET /footage/items/{id}` | Danh sách / chi tiết |
| `PATCH /footage/items/{id}` | Sửa metadata (tự reindex) |
| `DELETE /footage/items/{id}` | Ẩn/xóa |
| `POST /footage/validate-query` | Kiểm tra C5, trả lỗi có cấu trúc (agent và UI cùng dùng) |
| `POST /footage/search` | Tìm cho một hoặc **nhiều query** cùng lúc, trả top-K mỗi query |
| `POST /footage/reindex` | Chạy lại index khi đổi template/model |
| `GET /footage/vocabulary` | Thống kê từ vựng của kho (cho `footage_vocabulary`) |

### 5.6 Công nghệ cho engine v1

| Thành phần | Chọn | Lý do |
|---|---|---|
| Lưu trữ + vector + full-text | **PostgreSQL + pgvector + tsvector** | Một DB cho metadata, vector và lọc; đủ cho quy mô đồ án |
| Embedding | **BGE-M3** (hoặc embedding đa ngôn ngữ khác) | Đa ngôn ngữ, phù hợp tiếng Việt; thử nghiệm so sánh trước khi chốt |
| Rerank | **bge-reranker** hoặc LLM rerank | Tăng độ chính xác top 3; bật/tắt theo kết quả đánh giá |
| Xử lý video | **FFmpeg** | Proxy, thumbnail, đọc thông số |
| Tác vụ nền | Celery + Redis (hoặc cơ chế job nhẹ hơn) | Ingest/reindex/render proxy không chặn API |
| Lưu file | MinIO / S3 | |

> Khi kho lớn (hàng chục nghìn clip trở lên) hoặc cần lọc phức tạp hơn thì cân nhắc Qdrant. Với đồ án, pgvector là đủ.

### 5.7 Đánh giá engine (làm sớm, trước khi tối ưu)

1. **Bộ dữ liệu vàng:** 30 đến 50 truy vấn mô phỏng scene thực, mỗi truy vấn gán nhãn các clip đúng (từ kho thật của bạn).
2. **Chỉ số:** Hit@1, Hit@3, Hit@5, MRR; thêm tỉ lệ `coverage` đúng (scene thật sự thiếu có được đánh dấu `missing` không).
3. **So sánh (ablation):** dense-only vs full-text-only vs hybrid vs hybrid + rerank; embedding A vs B; template A vs B.
4. **Chạy tự động** bằng một lệnh (`make eval-footage`) mỗi khi đổi template, model, trọng số.
5. Mục tiêu khởi điểm: Hit@3 ≥ 0.75 (điều chỉnh theo kết quả thực).

### 5.8 Cách tăng chất lượng mà không cần AI sinh metadata

Vì tự sinh metadata đã được gác lại, chất lượng dựa vào metadata nhập tay nên:

- **Form có cấu trúc** + ví dụ mẫu + enum cho `shot_type`, `mood`.
- **Điểm đầy đủ** và cảnh báo ("chưa mô tả hành động", "thiếu từ khóa").
- **Chế độ kiểm tra tìm kiếm ngay khi upload:** sau khi nhập metadata, hiển thị "với metadata này, clip sẽ được tìm thấy bởi các truy vấn mẫu nào" (sinh vài truy vấn thử bằng LLM) để người nhập tự điều chỉnh. Đây là hỗ trợ tùy chọn, không phải tự sinh metadata.
- **Vòng phản hồi:** khi người dùng ở màn verify **chọn một clip không phải top-1**, hoặc **bấm "không phù hợp"**, ghi lại cặp (query, clip). Dùng để mở rộng bộ dữ liệu vàng và phát hiện clip có metadata kém.

### 5.9 Lộ trình nâng cấp engine (v2, v3)

| Phiên bản | Bổ sung |
|---|---|
| v1 | Tìm mức clip, metadata nhập tay, hybrid + rerank |
| v2 | Tìm theo **đoạn con** (có in/out): cắt cảnh tự động (PySceneDetect), mỗi đoạn có descriptor riêng |
| v3 | Tự sinh metadata bằng mô hình thị giác/phiên âm; embedding hình ảnh (SigLIP/CLIP) kết hợp; gợi ý sửa metadata |

Hợp đồng C4/C5 giữ nguyên qua các phiên bản; chỉ thêm trường tùy chọn.

---

## 6. Màn Verify Footage và AI Gen

### 6.1 Màn verify (theo từng scene)

Bố cục: danh sách scene bên trái; chi tiết scene bên phải.

| Khu vực | Chức năng |
|---|---|
| Thông tin scene | Lời thoại, thời lượng cần, `footage_query` (sửa trực tiếp, có validator) |
| Ứng viên | Top-K clip với thumbnail, điểm, lý do khớp, nút xem nhanh |
| Chọn clip | Chọn một clip làm footage cho scene |
| Chỉnh clip | Chọn đoạn in/out, tốc độ, crop theo tỷ lệ (chỉ lưu thông số trong `edits`, chưa render) |
| Tìm lại | Sửa query rồi bấm tìm lại (gọi `POST /footage/search`) |
| Upload | Tải clip mới lên, điền metadata, được index ngay rồi tìm lại để chọn |
| Thiếu cảnh | Nút **"Dùng AI gen cảnh này"** |
| Trạng thái | Mỗi scene: `chưa chọn` / `đã chọn (thư viện)` / `đã chọn (AI)` |

Quy tắc:

- Chỉ cho **Approve toàn bộ** khi mọi scene đã có footage.
- Tự động chạy tìm kiếm hàng loạt cho tất cả scene khi vào màn này (một request nhiều query), cache kết quả.
- Scene `coverage=missing` được tô nổi bật kèm gợi ý AI Gen.

### 6.2 Điểm cắm AI Gen (bạn tự làm bộ công cụ)

Định nghĩa **interface** để hệ thống chính không phụ thuộc cách bạn hiện thực:

```json
// Yêu cầu
{
  "request_id": "gen_req_22",
  "project_id": "prj_001",
  "scene_id": "sc_04",
  "prompt_source": {
    "narration": "...",
    "footage_query": { "visual": "...", "shot_type": "wide", "mood": "warm" }
  },
  "constraints": { "duration_s": 4.0, "aspect_ratio": "9:16", "style": "..." },
  "callback": "https://backend/hooks/ai-gen"
}

// Kết quả
{
  "request_id": "gen_req_22",
  "status": "succeeded",
  "asset": { "uri": "s3://.../gen_22.mp4", "duration_s": 4.0, "cost": 0.0 },
  "metadata": { "provider": "...", "prompt_used": "..." }
}
```

- Chạy **bất đồng bộ** (job + callback hoặc polling), người dùng thấy trạng thái trên scene.
- Người dùng có thể **sinh lại**, xem nhiều phiên bản, chọn một.
- **Tái sử dụng:** asset AI được chọn có tùy chọn **"lưu vào kho"**; vì ta đã có `footage_query` của scene, có thể điền sẵn metadata theo C4 cho asset đó, làm giàu kho cho lần sau.
- Có **hạn mức chi phí** mỗi project và cảnh báo.
- Gắn nhãn rõ `source=ai_generated` ở mọi nơi (verify, manifest).

---

## 7. Agent Edit Video (chưa thiết kế, chừa điểm cắm)

Chỉ cố định **đầu vào** và **đầu ra**:

- **Đầu vào:** Production Manifest (C6).
- **Đầu ra:** file video + trạng thái; người dùng xem và duyệt trước khi xuất bản.

Các câu hỏi để mở, quyết định sau khi hai phần trọng tâm ổn định:

| Câu hỏi | Gợi ý hướng |
|---|---|
| Ai là "bộ não" dựng? | Agent sinh **timeline JSON** rồi renderer xác định (FFmpeg/MoviePy/Remotion) thực thi; tránh để LLM tự gọi lệnh FFmpeg tùy ý |
| Voice-over, phụ đề, nhạc | Dịch vụ TTS + căn thời lượng theo giọng đọc; phụ đề từ lời thoại; thư viện nhạc có bản quyền |
| Chỉnh sửa sau render | Sửa timeline rồi render lại phần thay đổi |

**Bản v0 tối thiểu để kịp demo:** ghép clip theo manifest, thêm giọng đọc và phụ đề, xuất MP4, không có agent. Sau đó mới nâng thành agent.

---

## 8. Kiến trúc hệ thống

### 8.1 Sơ đồ

```mermaid
flowchart TB
    FE[Next.js Frontend] -->|REST| API[FastAPI Backend]
    FE <-->|SSE chat stream| API
    API --> PS[Project Service<br/>state machine]
    API --> TS[Topic Service]
    API --> CA[Content Agent Service<br/>Claude Agent SDK]
    API --> FE2[Footage Engine<br/>module độc lập]
    API --> AIG[AI Gen Adapter<br/>gọi bộ công cụ của bạn]
    API --> ED[Edit Service<br/>v0 / agent sau]
    CA -->|custom tools| KB[(KB)]
    CA -->|custom tools| MEM[(Memory)]
    CA -->|custom tools| SC[(Script store)]
    CA -->|probe / vocabulary| FE2
    FE2 --> DB[(Postgres + pgvector)]
    PS --> DB
    TS --> DB
    SC --> DB
    API --> Q[Job queue]
    Q --> W[Workers: ingest, reindex, ai-gen, render]
    W --> S3[(Object storage)]
```

### 8.2 Máy trạng thái của project

```mermaid
stateDiagram-v2
    [*] --> draft: tạo project
    draft --> scripting: bắt đầu brainstorm
    scripting --> script_approved: approve kịch bản
    script_approved --> footage_review: tìm footage hàng loạt
    footage_review --> scripting: quay lại sửa kịch bản
    footage_review --> footage_approved: approve footage
    footage_approved --> editing: bàn giao manifest
    editing --> done: duyệt video
    editing --> footage_review: cần đổi cảnh
    done --> [*]
```

- Mỗi lần quay lui đều tạo **phiên bản mới** của kịch bản/lựa chọn footage, không ghi đè.
- Sửa kịch bản sau khi đã chọn footage: scene đổi `footage_query` thì đánh dấu cần tìm lại; scene không đổi giữ nguyên lựa chọn.

### 8.3 Mô hình dữ liệu (rút gọn)

| Bảng | Trường chính |
|---|---|
| `topics` | id, name, is_active, current_version |
| `topic_versions` | topic_id, version, config (JSONB: writing_skill, scene_rules, extra_fields, ...) |
| `projects` | id, name, topic_id, topic_version, params (JSONB, C1), status, created_at |
| `messages` | id, project_id, role, content, tool_calls (JSONB), created_at |
| `agent_sessions` | project_id, sdk_session_id, last_seen_script_version |
| `script_versions` | id, project_id, version, status, data (JSONB, C3), created_by (agent/user) |
| `footage_items` | id, uri, proxy_uri, thumbnail_uri, duration_s, width, height, source (library/uploaded/ai_generated), metadata (JSONB), completeness, is_active |
| `footage_index` | footage_id, contract_version, embedding_model, descriptor_text, embedding VECTOR, tsv TSVECTOR, filters (shot_type, mood, orientation, duration) |
| `scene_footage` | project_id, script_version, scene_id, footage_id, in_s, out_s, edits (JSONB), selected_by |
| `ai_gen_jobs` | id, project_id, scene_id, request (JSONB), status, result (JSONB), cost |
| `search_feedback` | project_id, scene_id, query (JSONB), chosen_footage_id, rejected_ids, created_at |
| `kb_documents`, `kb_chunks` | Kho tri thức (cấu hình chi tiết sau) |
| `memory_items` | Bộ nhớ agent (cấu hình chi tiết sau) |
| `manifests` | project_id, version, data (JSONB, C6) |

### 8.4 API chính phía project

| Nhóm | Endpoint | Mô tả |
|---|---|---|
| Topic | `GET/POST /topics`, `GET/PUT /topics/{id}`, `POST /topics/{id}/test` | Quản lý và thử topic |
| Project | `GET/POST /projects`, `GET /projects/{id}` | Tạo, xem project |
| Chat | `POST /projects/{id}/chat` (SSE) | Gửi tin nhắn, nhận stream phản hồi và sự kiện tool |
| Script | `GET /projects/{id}/script`, `PUT /projects/{id}/script` | Lấy / lưu kịch bản (người dùng sửa tay) |
| | `POST /projects/{id}/script/approve` | Approve kịch bản |
| Footage | `POST /projects/{id}/footage/search-all` | Tìm hàng loạt cho mọi scene |
| | `PUT /projects/{id}/scenes/{sid}/footage` | Chọn/chỉnh footage cho scene |
| | `POST /projects/{id}/scenes/{sid}/ai-gen` | Yêu cầu AI Gen |
| | `POST /projects/{id}/footage/approve` | Approve → tạo manifest |
| Edit | `POST /projects/{id}/edit` | Chạy dựng (v0 hoặc agent) |

Sự kiện SSE gợi ý:

```json
{ "type": "text_delta", "text": "..." }
{ "type": "tool_call", "name": "upsert_scene", "scene_id": "sc_03" }
{ "type": "script_updated", "version": 5 }
{ "type": "done" }
```

Khi có `script_updated`, frontend tải lại tài liệu kịch bản để hiển thị thay đổi tức thì.

### 8.5 Frontend: các màn hình

| # | Màn | Nội dung chính |
|---|---|---|
| 1 | Danh sách project | Trạng thái, tìm kiếm, tạo mới |
| 2 | Tạo project | Chọn topic, độ dài, ngôn ngữ, tỷ lệ khung hình, `extra_fields` động theo topic |
| 3 | Quản lý topic | Soạn skill, scene rules, form động, thử topic, phiên bản |
| 4 | Brainstorm | **Chat** (trái) + **Script editor có cấu trúc** (phải): sửa tay từng scene, badge coverage, nút Approve/Yêu cầu agent sửa |
| 5 | Verify footage | Mục 6.1 |
| 6 | Dựng video | Placeholder → xem video, duyệt |
| 7 | Thư viện footage | Upload + form metadata, tìm thử, sửa/xóa, điểm đầy đủ |
| 8 | Quản lý KB | Upload/tìm kiếm tài liệu tri thức (chi tiết sau) |

### 8.6 Tech stack

| Lớp | Công cụ |
|---|---|
| Frontend | Next.js, TypeScript, Tailwind, shadcn/ui; editor Markdown cho skill; thư viện kéo thả cho sắp xếp scene |
| Backend | Python, FastAPI, Pydantic v2, SQLAlchemy, Alembic |
| Agent | Claude Agent SDK (Python) + custom tools qua MCP in-process |
| LLM phụ (rerank, tóm tắt, sinh truy vấn thử) | Model nhỏ qua một lớp provider để dễ đổi |
| DB | PostgreSQL + pgvector |
| Job | Celery + Redis |
| Lưu file | MinIO / S3 |
| Video | FFmpeg (proxy, thumbnail, render v0) |
| Quan sát | Langfuse hoặc log có cấu trúc: trace từng lượt agent, tool call, chi phí |
| Triển khai | Docker Compose |

---

## 9. Roadmap

> Giả định ~10 tuần; co giãn theo deadline thật. **Thứ tự được chọn có chủ đích:** hợp đồng → engine → agent → luồng UI → AI Gen → dựng video, vì agent phụ thuộc hợp đồng C5 và khả năng probe của engine.

### Phase 0. Hợp đồng và khung dự án (Tuần 1)

- [ ] Viết JSON Schema/Pydantic cho C1 đến C6, có `version`
- [ ] Viết validator dùng chung cho C3 và C5 (backend + xuất schema cho frontend)
- [ ] Chốt template descriptor (C4) và enum `shot_type`, `mood`; chốt ngôn ngữ mô tả kho
- [ ] Soạn 5 đến 10 ví dụ mẫu cho mỗi hợp đồng (làm dữ liệu test)
- [ ] Dựng repo, Docker Compose (postgres+pgvector, redis, minio, backend, frontend), CI lint/test
- [ ] Khung FastAPI + Next.js, Alembic migration đầu tiên

**DoD:** `make up` chạy được; hợp đồng có test; mọi người thống nhất template C4/C5 bằng ví dụ thật.

### Phase 1. Footage Library + Engine v1 (Tuần 2–3)

- [ ] Upload + form metadata có cấu trúc + điểm đầy đủ
- [ ] Xử lý proxy/thumbnail/thông số bằng FFmpeg
- [ ] Render descriptor, embedding, lưu index (vector + tsvector + cột lọc)
- [ ] `validate-query`, `search` (dense + full-text + RRF + boost/phạt), `vocabulary`
- [ ] Màn thư viện footage + khung tìm thử (nhập query C5, xem top-K kèm lý do)
- [ ] **Nạp kho thật:** tối thiểu 80 đến 150 clip với metadata nhập đúng chuẩn
- [ ] Xây bộ dữ liệu vàng 30–50 query + script `make eval-footage`
- [ ] Thử rerank và so sánh ablation; chốt cấu hình v1

**DoD:** đạt Hit@3 mục tiêu trên bộ vàng; engine gọi được qua API; có báo cáo ablation (dùng cho báo cáo cuối khóa).

### Phase 2. Content Agent + Brainstorm (Tuần 3–5)

- [ ] Dựng service agent với Claude Agent SDK; tắt tool tích hợp sẵn, chỉ bật custom tools
- [ ] Hiện thực tool: `get_script`, `set_outline`, `upsert_scene`, `delete_scene`, `reorder_scenes`, `validate_script`, `estimate_duration`
- [ ] Hiện thực `search_kb`, `search_past_scripts`, `memory_*` ở mức giao diện (cấu hình chi tiết sau)
- [ ] Hiện thực `footage_vocabulary`, `probe_footage` gọi engine
- [ ] Ghép topic vào system prompt (cách A, mục 3.4); viết **2 topic mẫu** thật kỹ
- [ ] Lưu tin nhắn vào DB; map project ↔ session; dựng lại phiên từ DB khi cần
- [ ] Stream chat qua SSE; tiêm kịch bản hiện tại + diff mỗi lượt
- [ ] Màn Brainstorm: chat + script editor có cấu trúc, sửa tay, approve
- [ ] Bộ đánh giá agent (mục 3.9) + script chạy tự động, lưu kết quả để so sánh các phiên bản prompt

**DoD:** từ một brief, agent tạo kịch bản hợp lệ theo topic, người dùng sửa tay/nhờ agent sửa qua lại ổn định, chỉ số mục 3.9 đạt mục tiêu khởi điểm.

### Phase 3. Luồng project và màn quản lý topic (Tuần 5–6)

- [ ] Máy trạng thái project và các cổng approve
- [ ] Màn danh sách/tạo project với form động theo topic
- [ ] Màn quản lý topic (soạn skill, scene rules, extra_fields, thử topic, versioning)
- [ ] Màn verify footage: tìm hàng loạt, chọn clip, sửa query và tìm lại, upload clip mới
- [ ] Lưu `scene_footage`, `search_feedback`
- [ ] Xử lý quay lui (sửa kịch bản sau khi đã chọn footage)

**DoD:** đi hết luồng từ tạo project đến approve footage trên dữ liệu thật, không mất trạng thái khi quay lui.

### Phase 4. AI Gen tích hợp (Tuần 7)

- [ ] Hiện thực adapter theo interface mục 6.2 (job bất đồng bộ + callback/polling)
- [ ] Nút "Dùng AI gen" trên scene thiếu; hiển thị trạng thái, xem trước, sinh lại, chọn phiên bản
- [ ] Hạn mức chi phí; gắn nhãn `ai_generated`
- [ ] Tùy chọn lưu asset AI vào kho với metadata điền sẵn từ query
- [ ] Mock adapter để test không tốn tiền

**DoD:** scene thiếu footage được lấp bằng asset AI và đi tiếp đến bước manifest.

### Phase 5. Manifest và dựng video v0 (Tuần 8–9)

- [ ] Sinh Production Manifest (C6) khi approve footage
- [ ] Dựng v0: cắt/ghép theo manifest, giọng đọc (TTS), phụ đề, nhạc nền, xuất MP4 qua FFmpeg
- [ ] Màn xem/duyệt video
- [ ] (Tùy thời gian) nâng v0 thành agent edit theo hướng timeline JSON

**DoD:** từ brief ra được video MP4 hoàn chỉnh end-to-end.

### Phase 6. Đánh giá, hoàn thiện, demo (Tuần 10)

- [ ] Chạy lại toàn bộ bộ đánh giá, thu số liệu cho báo cáo
- [ ] Xử lý trường hợp biên: kho trống, brief mơ hồ, lỗi nhà cung cấp, mất kết nối giữa chừng
- [ ] Tối ưu hiệu năng: cache kết quả search, tìm hàng loạt song song
- [ ] Tài liệu cài đặt và kiến trúc; video demo dự phòng

**DoD:** demo chạy ổn 3 lần liên tiếp; có video quay sẵn.

### Tổng hợp

| Tuần | Phase | Kết quả |
|---|---|---|
| 1 | 0 | Hợp đồng + khung dự án |
| 2–3 | 1 | Footage Engine v1 + đánh giá |
| 3–5 | 2 | Content Agent + màn Brainstorm |
| 5–6 | 3 | Luồng project, quản lý topic, màn verify |
| 7 | 4 | AI Gen |
| 8–9 | 5 | Manifest + dựng video v0 |
| 10 | 6 | Đánh giá + demo |

**Nếu thiếu thời gian:** giữ Phase 0 đến 3 làm lõi (phần bạn muốn tối ưu), AI Gen chỉ cần mock, dựng video chỉ cần v0 đơn giản.

---

## 10. Rủi ro

| # | Rủi ro | Giảm thiểu |
|---|---|---|
| 1 | **Metadata nhập tay kém/không đồng nhất** làm tìm kiếm sai | Form có cấu trúc + enum + điểm đầy đủ + kiểm tra truy vấn thử khi upload; hướng dẫn viết mô tả |
| 2 | Hợp đồng đổi giữa chừng làm hỏng các phần khác | Hợp đồng có version, test, và chốt sớm ở Phase 0; chỉ thêm trường tùy chọn về sau |
| 3 | Agent và người dùng cùng sửa kịch bản gây xung đột | Phiên bản hóa, diff tiêm vào ngữ cảnh, khóa phiên bản khi approve |
| 4 | Ngữ cảnh chat phình to, chi phí tăng | Kịch bản nằm ngoài chat, tóm tắt hội thoại, giới hạn lượt và ngân sách |
| 5 | Phụ thuộc cách Agent SDK quản lý session/tiến trình | Nguồn sự thật ở DB; dựng lại phiên được; thử tải sớm ở Phase 2 |
| 6 | Truy vấn do agent viết không khớp từ vựng kho | `footage_vocabulary`, validator có phản hồi, `probe_footage`, vòng phản hồi chọn clip |
| 7 | Kho footage quá nhỏ để đánh giá có ý nghĩa | Nạp sớm kho thật ≥ 80–150 clip ở Phase 1; nếu cần, bổ sung clip miễn phí bản quyền |
| 8 | Ngôn ngữ video khác ngôn ngữ mô tả kho | Cố định ngôn ngữ mô tả kho; agent luôn viết `footage_query` bằng ngôn ngữ đó |
| 9 | AI Gen tốn kém, chậm, chất lượng không đều | Job bất đồng bộ, hạn mức, mock, cho phép sinh lại, ưu tiên tái sử dụng từ kho |
| 10 | Phạm vi phình to (agent edit) | Giữ v0 không agent; chỉ cố định C6 làm điểm cắm |

---

## 11. Quyết định cần chốt sớm

| # | Quyết định | Hạn | Gợi ý |
|---|---|---|---|
| 1 | Footage trong kho là clip ngắn một cảnh hay video dài nhiều cảnh? | Trước Phase 0 | Quyết định độ chi tiết của engine (mục 1.3 và 5.9) |
| 2 | Ngôn ngữ mô tả kho footage | Phase 0 | Một ngôn ngữ duy nhất; thử embedding trên ngôn ngữ đó |
| 3 | Danh sách enum `shot_type`, `mood` và các trường bắt buộc trong form | Phase 0 | Bắt đầu nhỏ, mở rộng dần |
| 4 | Số topic mẫu để demo (và nội dung skill từng topic) | Phase 2 | 2 topic viết thật kỹ tốt hơn 5 topic sơ sài |
| 5 | Quy mô và nguồn kho footage để demo | Phase 1 | Tối thiểu 80 đến 150 clip |
| 6 | Cách nạp topic vào agent (prompt hay Agent Skills) | Phase 2 | Bắt đầu bằng prompt |
| 7 | Hình thức AI Gen: gọi API nào, đồng bộ hay bất đồng bộ | Phase 4 | Bất đồng bộ + callback |
| 8 | Cấp độ dựng v0 (có TTS? phụ đề? nhạc?) | Phase 5 | Tối thiểu: ghép clip + giọng đọc + phụ đề |
| 9 | Kiểu người dùng (một người hay nhiều người) | Phase 0 | Một người trước, thiết kế sẵn `user_id` |
