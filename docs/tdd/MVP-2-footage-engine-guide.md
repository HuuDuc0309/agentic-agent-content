# Đọc hiểu TDD MVP 2 — Footage Search Engine

> Bản đồ tư duy cho `TDD_MVP2_v2_claude.md` (1.343 dòng).
> **Cách đọc:** Phần 1–4 đủ để hiểu toàn bộ ý tưởng. Phần 5 là ví dụ chạy xuyên pipeline. Phần 6–10 là bản đồ tra cứu, quyết định, từ điển và câu hỏi tự kiểm.
> Viết theo thứ tự **giải pháp trước — vấn đề và lý do sau**, để bạn có "cái khung" trước khi đọc chi tiết.

---

## 0. Đọc tài liệu này thế nào

| Bạn có | Đọc phần |
| --- | --- |
| 3 phút, cần nắm ý chính | §1 |
| 15 phút, cần hiểu thiết kế | §1 → §4 |
| Cần hình dung một request chạy ra sao | §5 |
| Đang đọc TDD gốc và lạc | §7 (bản đồ section) |
| Cần biết chỗ nào còn bỏ ngỏ | §8 |
| Gặp từ lạ | §9 |
| Muốn tự kiểm đã hiểu chưa | §10 |

---

## 1. Nếu chỉ có 3 phút

**Một câu:** MVP 2 thay ô tìm kiếm bằng từ khóa của MVP 1 bằng một engine "hiểu ý" — nhưng được thiết kế đặc biệt để **biết khi nào nó không tìm được**, vì sự thật đó quyết định tiền AI Gen ở MVP 4.

**Mười điều cần nhớ:**

1. **Trần chất lượng không nằm ở model — nó nằm ở mô tả.** Engine tốt đến đâu cũng không tìm được thứ mà mô tả không nói tới.
2. Vì vậy trọng tâm MVP 2 là **contract**: một ngôn ngữ chung cho clip trong kho và query sinh từ kịch bản, cùng một hàm render, cùng một bộ lint.
3. Mỗi clip/query có **hai bản**: `original` (tiếng người nhập — để hiển thị và tìm chữ gốc) và `canonical` tiếng Anh (để embed).
4. Tìm kiếm là **hybrid**: vector bắt ngữ nghĩa, từ khóa bắt tên riêng/mã sản phẩm, hợp nhất bằng **RRF**.
5. Kết quả đi qua **nhiều tầng tăng dần độ chính xác**. Tầng đắt nằm sau feature flag; `profile` quyết định tầng nào chạy để giữ ngân sách thời gian.
6. Ngoài "clip nào", engine trả **coverage**: `good` / `weak` / `missing` + `missing_terms` (kho thiếu đúng từ gì). Đây là thứ tiết kiệm tiền.
7. Agent có 2 tool mới: `footage_vocabulary` (kho đang có từ gì) và `probe_footage` (scene nào sắp thiếu) — để viết kịch bản không bịa cảnh kho không có.
8. Chất lượng **được đo, không được đoán**: golden set 60–80 query, ablation A0→A8, chỉ tune trên tập dev.
9. Mọi dữ liệu index là **dẫn xuất và rebuild được**; nguồn sự thật là descriptor + contract. Đổi model chỉ là reindex.
10. Luôn có **đường lùi**: `ENGINE_IMPL=v0` trả về engine cũ bất cứ lúc nào, không cần đảo dữ liệu.

**Ba con số để định vị:**

| Con số | Nghĩa |
| --- | --- |
| **≥ 0.80 Hit@3** | 4/5 scene phải có clip đúng nằm trong 3 gợi ý đầu |
| **80–150 clip** | Quy mô kho của MVP 2 — nhỏ, nên đừng tối ưu cho triệu clip |
| **≤ 1.5 s p95 probe** | Agent kiểm tra cả kịch bản (8 scene) không được làm chậm chat |

**Một sơ đồ để nhớ:**

```
Người nhập clip (tiếng Việt) ──> canonical tiếng Anh ──> render ──> vector + tsvector
                                                                    (index_rows)
Kịch bản (narration) ──> Agent viết query tiếng Anh ──> render ──> vector + tsquery
                                                                    │
                          kết quả + coverage  <── 12 tầng  <────────┘
                                 │
                    good / weak / missing + missing_terms
                                 │
              chọn clip / đánh dấu thiếu ──> feedback ──> eval & (MVP 4) AI Gen
```

---

## 2. Giải pháp trước: MVP 2 gồm 5 khối

Đừng đọc TDD như 16 mục rời. Nó là **5 khối**, mỗi khối giải một nỗi đau:

| Khối | Làm gì | TDD gốc |
| --- | --- | --- |
| **1. Contract v0.2** | Định nghĩa ngôn ngữ chung: clip được mô tả thế nào, query được viết thế nào, render ra sao, lint luật gì | §4 |
| **2. Ingest & Index** | Biến một clip/metadata thành dữ liệu tìm kiếm được (vector + từ khóa), và làm lại được khi đổi model | §6, §7 |
| **3. Hybrid Search** | 12 tầng từ lọc cứng → retrieval → fusion → boost → rerank → coverage | §8, §9 |
| **4. Grounding cho Agent** | Cho Agent biết kho có gì và scene nào sẽ thiếu **trước khi** người dùng approve | §10 |
| **5. Đo & vận hành** | Golden set, ablation, hiệu chuẩn ngưỡng, feature flag, suy giảm êm, chi phí | §12, §13, §14, §15 |

Kiến trúc service gần như **không đổi** so với MVP 1. Chỉ thêm đúng một service:

- `inference-service` (mới): giữ model embedding + cross-encoder trong RAM, phục vụ `POST /embed` và `POST /rerank`. Dùng chung cho `footage-service` và `media-worker` để không nạp model hai lần.
- `footage-service`: sở hữu toàn bộ schema `footage`, chạy search, chạy `IndexingService`.
- `media-worker`: thêm trích keyframe; là consumer của queue index/reindex, **không ghi DB trực tiếp**.
- `agent-service`: thêm 2 tool đọc kho.
- `core-api`: BFF, lưu lựa chọn clip kèm snapshot.

---

## 3. Vấn đề gốc: 7 nỗi đau

| # | Nỗi đau | Vì sao đau |
| --- | --- | --- |
| A | Tìm bằng từ khóa (`ts_rank` + `ILIKE`) trượt khi người ta không gõ đúng từ có trong mô tả | Từ đồng nghĩa, cách gọi khác nhau, mô tả tiếng Việt còn query tiếng Anh |
| B | Kịch bản tiếng Việt, model embedding mạnh nhất cho tiếng Anh | Dịch sai một thuật ngữ là mất clip |
| C | Narration trừu tượng ("pin trâu", "chuyên nghiệp") không phải thứ nhìn thấy được | Query trừu tượng embed ra gần như ngẫu nhiên |
| D | Engine không biết mình sai: vẫn trả top-5 dù kho không có cảnh đó | Người dùng tưởng có, hoặc chấp nhận clip sai; MVP 4 lại tốn tiền AI Gen cho scene lẽ ra đã biết thiếu |
| E | Nếu bật mọi thứ cho chính xác thì chat chậm và tốn tiền LLM/VLM | Trải nghiệm và chi phí |
| F | Không có thước đo thì "tune" bằng cảm tính, đổi một chỗ hỏng chỗ khác | Số đẹp trên vài ví dụ nhưng không tổng quát |
| G | Đổi model embedding / template phải làm lại toàn bộ index | Gián đoạn, dễ hỏng dữ liệu đang chạy |

**Nguyên tắc xuyên suốt của TDD:** mỗi nỗi đau ở trên đều được xử lý bằng một cơ chế **cụ thể, đo được, và có đường lùi** — không phải bằng "dùng model xịn hơn".

---

## 4. Từng vấn đề → giải pháp → vì sao

### 4.1 Vấn đề A — Từ khóa không đủ

**Giải pháp:** Hybrid retrieval 3 kênh, hợp nhất bằng Reciprocal Rank Fusion (RRF).

- Dense: vector cosine trên `embedding` (bắt ngữ nghĩa).
- Sparse tiếng Anh: `tsvector` trên `canonical` (bắt tên riêng, mã sản phẩm, từ chính xác).
- Sparse gốc: `tsvector` trên `original` (chỉ khi người dùng gõ tay).

Công thức: `RRF(d) = Σ w_l / (k + rank_l(d))`, `k = 60`, trọng số khởi điểm 1.0 / 0.6 / 0.5 / 0.3.

**Vì sao cách này:**

- Chỉ vector: mất tên riêng, mã model, thương hiệu — embedding coi "iPhone 15" gần "điện thoại".
- Chỉ từ khóa: mất đồng nghĩa, mất ngữ nghĩa ("cắm sạc" vs "plugging a charger").
- RRF hợp nhất **theo thứ hạng**, không theo điểm thô — nên không phải chuẩn hóa thang điểm giữa các kênh (một việc rất dễ sai).
- Trọng số để tune trên dev, không hard-code niềm tin.

**Điểm tinh tế:** hard filter (thời lượng, `is_active`, hướng khi `strict`) chạy **trước** retrieval để không phí tính toán và không bao giờ trả clip không dùng được.

---

### 4.2 Vấn đề B — Ngôn ngữ

**Giải pháp:** Mỗi clip/query có hai lớp text.

| Lớp | Ngôn ngữ | Dùng cho |
| --- | --- | --- |
| `original` | Người nhập (vi/en) | Hiển thị, `tsv_orig` để tìm chữ gốc, người dùng sửa |
| `canonical` | Luôn tiếng Anh | Vector, `tsv_en`, rerank |

Clip nhập tiếng Việt → LLM sinh `canonical` (`canonical_source='auto_translated'`, `canonical_reviewed=false`) → người dùng duyệt trên form (panel bên phải). Query do Agent sinh **bắt buộc** tiếng Anh, validator trả `NOT_ENGLISH` nếu sai.

**Vì sao không "dịch hết mọi thứ sang một ngôn ngữ":**

- Nếu chỉ giữ tiếng Việt: model embedding tốt nhất vẫn nghiêng tiếng Anh → mất chất lượng.
- Nếu chỉ giữ tiếng Anh: người dùng Việt không đọc/không sửa được, và tìm tay bằng tiếng Việt hỏng.
- Hai lớp cho phép **đối xứng khi embed** (cùng tiếng Anh ở hai phía) mà **không mất bản gốc** để hiển thị và tìm từ khóa.

**Tìm tay tiếng Việt vẫn phải tốt:** Postgres không có stemmer tiếng Việt, âm tiết đơn ("tai", "nghe") gây nhiễu. Nên `tsv_orig` dùng config `simple` + `unaccent`, và thêm **bigram âm tiết** (`tai_nghe`) bên cạnh unigram. Query tìm tay phải tiền xử lý **y hệt lúc index** — nếu lệch, kết quả lệch.

**Rủi ro còn lại (TDD ghi rõ):** dịch sai thuật ngữ. Giảm thiểu bằng `canonical_reviewed`, vẫn tìm được bằng `tsv_orig`, và từ đặc thù văn hóa giữ song ngữ kiểu `motorbike (xe máy)`.

---

### 4.3 Vấn đề C — Trừu tượng vs nhìn thấy

**Giải pháp:** Query chỉ được tả **cái camera thấy**. Narration không nằm trong query.

- `SceneVisualQueryV2.visual` tả một khung hình/hành động liên tục, 8–40 từ, tiếng Anh.
- `alt_visuals` (≤2): cách hiện thực hóa khác của cùng ý — dùng khi narration trừu tượng.
- Lint `ABSTRACT_WORDS` cảnh báo từ không nhìn thấy được (`beautiful`, `amazing`, `đẹp`, `ấn tượng`…).
- **Narration** đi riêng trong `SearchContext`, chỉ dùng cho Rerank B và hiển thị — không embed.

**Vì sao:**

- Khoảng cách "lời thoại trừu tượng → hình ảnh" là **nguồn trượt lớn nhất**, lớn hơn việc chọn model nào (TDD §2.1).
- Nếu nhét narration vào query, vector bị kéo về phía câu chữ thay vì hình ảnh — đúng loại nhiễu cần tránh.
- `alt_visuals` là cách "xin nhiều vé số" cho cùng một ý: "pin trâu" có thể là cận cảnh sạc, màn hình % pin, hoặc người đi ngoài trời cả ngày.
- **`shot_type` và `mood` phía query để optional.** Bắt buộc sẽ ép Agent đoán; đoán sai rồi được boost còn tệ hơn không có. Phía clip, không chắc thì để `unknown` và engine không phạt.

**Ví dụ (nguyên văn TDD):**

```
Narration: "Pin trâu cả ngày, sạc 15 phút đầy một nửa."
visual:    "close-up of a hand plugging a fast charger into a smartphone,
            battery percentage rising on the screen"
alt_visuals: ["phone screen showing a battery usage chart at 100 percent",
              "person walking outdoors in the afternoon checking a phone"]
```

---

### 4.4 Vấn đề D — Không biết mình thiếu gì

Đây là **khối quan trọng nhất về mặt kinh doanh**, dễ bị đọc lướt.

**Giải pháp: coverage 3 trạng thái + ngưỡng hiệu chuẩn + `missing_terms`.**

| Trạng thái | Nghĩa | Hành động UI |
| --- | --- | --- |
| `good` | Có clip khớp | Chọn bình thường |
| `weak` | Có clip gần đúng, cần người xem | Cảnh báo, cho Deep verify |
| `missing` | Kho không có | Đánh dấu scene thiếu (chuẩn bị AI Gen ở MVP 4) |

- `T_low`, `T_high` **không phải hằng số cảm tính**: hiệu chuẩn trên tập dev để đạt Missing Precision ≥ 0.85, lưu vào `footage.calibration` kèm cấu hình pipeline. Đổi model/template/cờ → phải hiệu chuẩn lại.
- `missing_terms`: với mỗi thuật ngữ trong `subjects`/`must_have`/`keywords`, đếm số clip đang hoạt động có chứa nó. Từ có 0 clip → liệt kê. Không cần LLM, chỉ một câu SQL gộp.
- Kết quả này đi vào `probe_footage.why_weak` — một câu tiếng Việt kiểu "kho có cận cảnh sạc nhưng không có cảnh ngoài trời".

**Vì sao cả hai loại sai đều có giá (TDD §2.8):**

- Gán sai làm mất niềm tin ở màn Verify — người dùng không còn tin danh sách gợi ý.
- Báo thiếu oan làm tốn tiền AI Gen ở MVP 4 — sinh clip cho cảnh kho vốn đã có.
- Vì vậy có **hai gate riêng**: Missing Recall ≥ 0.85 (đừng bỏ sót cảnh thiếu) **và** Missing Precision ≥ 0.80 (đừng báo thiếu bừa).

**Vì sao Agent cần biết trước khi approve:** `probe_footage` chạy `profile='probe'` cho cả kịch bản, trả coverage từng scene. Agent tóm tắt scene nào `weak`/`missing` và hai hướng: viết lại scene theo kho có, hoặc giữ nguyên và bổ sung clip/AI Gen sau. Người dùng quyết định trước khi tốn tiền.

---

### 4.5 Vấn đề E — Chính xác vs tốc độ vs tiền

**Giải pháp: 3 profile + feature flag + prefetch + suy giảm êm + trần chi phí.**

| Profile | Ai dùng | Tầng chạy | Ngân sách p95 |
| --- | --- | --- | --- |
| `probe` | Agent kiểm tra cả kịch bản | 1–6, 10, 11 (+7 nếu còn ngân sách) | ≤ 1.5 s cho 8 scene |
| `verify` | Màn Verify, prefetch khi approve | 0 (nếu free_text), 1–8, 9 theo điều kiện, 10, 11 | có sẵn trước khi mở scene; gọi trực tiếp ≤ 4 s |
| `manual` | Người dùng tìm tay | 0–8, 11; 9 chỉ khi Deep verify | thô ≤ 0.8 s, đã rerank ≤ 4 s |

**Bốn đòn bẩy:**

1. **Profile** cắt tầng theo ngữ cảnh — không chạy VLM khi Agent chỉ cần biết "có hay không".
2. **Prefetch nền:** khi approve kịch bản, `core-api` gọi `search_batch(profile='verify', assign=True)` bất đồng bộ, lưu vào `prefetch_results`. Người dùng mở scene là đã có kết quả.
3. **Feature flag:** mọi tầng đắt mặc định tắt; chỉ bật khi ablation trên dev chứng minh có lợi (xem §4.6).
4. **Suy giảm êm:** `inference-service` chết → bỏ dense + Rerank A, chạy sparse, ghi `stages_skipped`, UI báo "đang tìm bằng từ khóa". LLM lỗi → bỏ tầng 0/8/9. Không có index khớp phiên bản → `409` kèm yêu cầu reindex (hoặc `SearchV0Adapter` cho `manual`).

**Trần chi phí:** mỗi search ghi `llm_cost_usd`; khi sắp vượt `LLM_COST_CAP_PER_SEARCH_USD`, engine bỏ tầng đắt nhất trước (Visual verify → Rerank B) và ghi lại lý do.

**Điểm tinh tế trong tìm tay:** Normalizer chạy song song với "raw path" — dense trên chính câu gõ + sparse gốc. Người dùng thấy kết quả thô ≤ 0.8 s; khi Normalizer xong, danh sách được cập nhật. Nếu người dùng đang xem một clip thì **không tự đổi thứ tự dưới tay họ**, chỉ hiện nút *Cập nhật kết quả*.

---

### 4.6 Vấn đề F — Không đo được thì không biết mình giỏi lên hay tệ đi

**Giải pháp: eval là công dân hạng nhất.**

- **Golden set** `tests/eval/footage_golden.jsonl` (`golden_v1`), 60–80 query, cơ cấu bắt buộc: ≥15–20% `missing`, ≥25% cảnh trừu tượng, ≥2 topic, mỗi query có hard negative.
- Chia **70% dev / 30% test**, phân tầng. **Test đóng băng** — chỉ xác nhận, không tune.
- **Snapshot kho** (`golden_v1.snapshot.json`): harness chỉ xét đúng tập clip lúc gán nhãn, để clip thêm sau không thành false negative.
- **Ablation A0→A10:** A0 là `SearchV0Adapter` (baseline MVP 1), mỗi bước bật thêm một tầng. Quy tắc bật mặc định: tăng ≥2 điểm % trên dev, không giảm >1 điểm trên test, Missing Precision không tụt gate, p95 trong ngân sách, chi phí dưới trần.
- **Phân loại lỗi** mỗi query trượt thành đúng một nhãn: M (metadata kém), Q (query kém), R (xếp hạng sai), F (filter loại nhầm), X (kho thật sự không có). Sửa theo nhóm, không sửa mò.
- **Vòng phản hồi:** `make eval-harvest` biến feedback (`non_top1_pick`, `manual_pick`, `marked_irrelevant`, `marked_missing`) thành đề xuất mẫu golden; người duyệt rồi mới thêm. Tập test không nhận mẫu mới.

**Vì sao chặt như vậy:** golden set nhỏ (60–80) rất dễ overfit. Tách dev/test, đóng băng test, chọn cấu hình **đơn giản nhất trong khoảng 1 điểm** so với tốt nhất — tất cả để số đẹp không phải ảo giác.

---

### 4.7 Vấn đề G — Đổi model, đổi template, dịch vụ lỗi

**Giải pháp: mọi thứ index đều là dẫn xuất.**

- Nguồn sự thật: `footage.items.descriptor` (JSONB) + contract. `index_rows` chỉ là bản rebuild được.
- `descriptor_hash` = SHA-256 của các trường ảnh hưởng index. Hash đổi hoặc version index đổi → mới index lại.
- `template_variant` lưu trong từng dòng index; engine **từ chối search** nếu không có dòng khớp biến thể hiện hành (tránh trộn kết quả của hai chiến lược embed).
- `index_epoch` tăng mỗi khi `index_rows` đổi; `search_events` và `prefetch_results` ghi epoch lúc tạo → UI biết kết quả prefetch đã cũ.
- Đổi model **cùng số chiều**: reindex `all`. **Khác số chiều**: tạo bảng `index_rows_next`, reindex vào đó, đổi tên trong một transaction — không `ALTER` cột đang chạy.
- Trong lúc reindex, dòng cũ vẫn phục vụ search; clip không biến mất khỏi kết quả.

**Vì sao không index tại chỗ mỗi lần đổi:** reindex 150 clip chỉ mất vài phút, nhưng nếu index là nguồn sự thật thì một lần hỏng là mất dữ liệu. Tách "descriptor" (đắt, ổn định, người nhập) khỏi "index" (rẻ, đổi được) là quyết định kiến trúc xuyên suốt.

---

## 5. Một scene chạy xuyên pipeline

Lấy đúng ví dụ trong TDD.

**Bên kho:** người dùng nhập `"cắm sạc điện thoại, cận cảnh, hiện % pin"`.

1. `FootageDescriptorV2` được tạo; LLM dịch thành `canonical`:
   `"Close-up of a hand plugging a charging cable into a smartphone, battery percentage visible on screen"`.
2. `render_embedding_text` (variant `natural`) tạo chuỗi embed từ `visual` + `subjects` + `actions` + `setting`.
3. `embed_passage` → vector 1024 chiều; dựng `tsv_en` (trọng số A/B/C/D) và `tsv_orig` (có bigram).
4. Ghi **đúng một** dòng `kind='primary'` vào `index_rows`; `index_status='indexed'`; tăng `index_epoch`.

**Bên query:** narration `"Pin trâu cả ngày, sạc 15 phút đầy một nửa."`, scene 4 giây, dự án 9:16.

| Tầng | Chuyện gì xảy ra |
| --- | --- |
| 0 Normalize | Không chạy (structured). Nếu free_text: LLM biến câu gõ thành `SceneVisualQueryV2` |
| 1 Validate/Lint | Check enum, độ dài, tiếng Anh; gộp `avoid_default` của topic |
| 2 Hard filter | `is_active`, `status=ready`, `duration_s ≥ 0.75 × 4 = 3 s`, hướng đích `vertical` (chỉ phạt, chưa loại) |
| 3 Multi-query | Render `visual` + 2 `alt_visuals` → 3 vector; trọng số 1.0 / 0.6 / 0.6 |
| 4 Retrieval | Dense top-30 mỗi vector; sparse EN top-30; sparse gốc **không chạy** (structured) |
| 5 Fusion | RRF top-30 |
| 6 Boost | `shot_type=close_up` khớp ×1.08; `must_have` đủ ×1.10; hướng khớp ×1.05; clip quá ngắn ×0.92 |
| 7 Rerank A | Cross-encoder top-20 → top-8 (nếu bật cờ) |
| 8 Rerank B | LLM đọc narration tiếng Việt + 8 ứng viên → top-5 kèm `verdict` + `reason` tiếng Việt |
| 9 Visual verify | Chỉ khi `weak`/biên/partial: VLM xem keyframe top-3 (nếu bật cờ) |
| 10 Assignment | Chỉ batch: mỗi clip chỉ đề xuất cho một scene nếu có thể |
| 11 Coverage | So `score` top-1 với `T_low`/`T_high` + verdict → `good` / `weak` / `missing` |

**Ra màn Verify:** thẻ clip có thumbnail, `original.title`, verdict (*Khớp* / *Gần đúng*), `reasons`, `flags`; panel *Query đã hiểu* cho sửa `parsed_query` rồi chạy lại (`mode='structured'`).

**Chọn clip:** lưu `scene_footage` với `selected_rank`, `selection_via`, `search_request_id`, `search_snapshot` (bất biến, phục vụ eval và truy vết).

**Feedback:** chọn rank 2 → `non_top1_pick` + `rank_of_chosen=2`; bấm *Không phù hợp* → `marked_irrelevant` + clip vào `exclude_footage_ids` của scene; bấm *Đánh dấu scene thiếu* → `marked_missing`, đối chiếu với `coverage` engine đã báo.

**Điểm mấu chốt của cả hành trình:** clip và query đi qua **cùng một hàm render**, cùng một bộ lint, cùng một enum — nếu lệch một trong ba, vector hai phía không còn so sánh được.

---

## 6. Những "câu thần chú" thiết kế

Đây là 9 nguyên tắc ở TDD §2, dịch sang ngôn ngữ thường:

| Nguyên tắc | Nghĩa thực dụng |
| --- | --- |
| Tả cái nhìn thấy, không tả ý nghĩa | Query là hình ảnh, không phải lời thoại |
| Tách trường nguồn khỏi text render | Người nhập trường; máy sinh text embed; đổi template chỉ là reindex |
| Mỗi trường đúng một vai | Vector / sparse / filter cứng / boost / hiển thị — không trường nào làm hai việc |
| Đối xứng hai phía | Clip và query dùng chung render + lint |
| Topic tùy biến cách hỏi, không tùy biến cách lưu | Kho dùng chung; topic chỉ tác động qua `SearchProfile` |
| Tầng tăng chính xác nằm sau flag | Bật bằng số liệu ablation, không bằng niềm tin |
| Suy giảm êm | Mất một dependency vẫn trả kết quả từ các tầng còn lại |
| Hai loại sai đều có giá | Có gate cho cả Hit@k và Missing Precision |
| Người dùng luôn thấy và sửa được | `parsed_query`, `canonical`, `reasons` đều hiển thị và chỉnh được |

**Ẩn ý quan trọng nhất:** *"Topic tùy biến cách hỏi, không tùy biến cách lưu"*. Nếu mỗi topic có kho và cách lưu riêng, footage không tái sử dụng được — mất toàn bộ giá trị của kho.

---

## 7. Bản đồ đọc TDD gốc

Khi mở file gốc, đừng đọc tuần tự. Tra theo câu hỏi:

| Bạn muốn biết | Đọc mục |
| --- | --- |
| Mục tiêu và các ngưỡng gate | §1 |
| Tư duy thiết kế cốt lõi | §2 |
| Service nào làm gì, thêm gì | §3 |
| Clip và query được định nghĩa ra sao | §4.1–4.9 |
| Luật lint, lỗi 422 | §4.10 |
| Điểm đầy đủ metadata | §4.11 |
| Cách nâng cấp dữ liệu MVP 1 | §4.12 |
| Hướng dẫn người nhập metadata | §5 |
| Bảng, cột, index DB | §6 |
| Luồng upload → index, trạng thái index | §7.1–7.3 |
| Dịch `canonical`, build index, reindex, queue | §7.4–7.8 |
| 12 tầng search | §8.1–8.12 |
| Khi dịch vụ lỗi thì sao | §8.13 |
| Tìm tay và hành vi UI Verify | §9 |
| Agent dùng kho thế nào | §10 |
| Màn hình nào đổi gì | §11 |
| Golden set, chỉ số, ablation, hiệu chuẩn | §12 |
| Test phần mềm (không phải chất lượng search) | §13 |
| Cấu hình, flag, chi phí, bảo mật, runbook | §14 |
| Chia phase và Exit Gate | §15 |
| Quyết định mở và rủi ro | §16 |

**Ba mục dễ bị bỏ qua nhưng quan trọng nhất:**

- **§4.2** (vai trò từng trường): quyết định toàn bộ pipeline; hiểu bảng này là hiểu 70% TDD.
- **§8.5** (RRF + trọng số): trái tim của hybrid search.
- **§12.5** (hiệu chuẩn ngưỡng): biến "coverage" từ cảm tính thành đo được.

---

## 8. Quyết định còn mở và rủi ro lớn

**Ba quyết định cần xác nhận trước Phase 1** (TDD §16.1):

| ID | Vấn đề | Mặc định | Vì sao cần chốt sớm |
| --- | --- | --- | --- |
| D1 | Kho dùng chung giữa các topic? | Có | Nếu topic gần như tách biệt, có thể phải dùng `topic_tags` làm filter cứng — đổi hành vi search |
| D5 | Embedding/rerank chạy local hay qua API? | Local trong `inference-service` | Quyết định RAM/GPU của hạ tầng trước Phase 1 |
| D6 | VLM gợi ý mô tả từ hình? | Tắt, giữ nhập tay | Ảnh hưởng chi phí và quyền riêng tư (keyframe gửi ra ngoài) |

Các quyết định khác có mặc định và chốt bằng số liệu ở phase ghi kèm (D2/D3/D4 ở Phase 0, D7/D8 ở Phase 3, D9 sau Exit Gate).

**Ba rủi ro đáng nhớ:**

1. **Metadata nhập tay kém là trần của cả hệ thống.** Giảm thiểu: hướng dẫn §5, lint, duyệt `canonical`, Visual verify, nhãn lỗi M để biết clip nào cần sửa.
2. **Overfit golden set nhỏ.** Giảm thiểu: dev/test tách biệt, test đóng băng, chọn cấu hình đơn giản nhất, thêm mẫu từ feedback.
3. **Kho nhỏ nên ngưỡng lệch khi kho lớn lên.** Giảm thiểu: hiệu chuẩn lại khi kho gấp đôi.

---

## 9. Từ điển nhanh

| Thuật ngữ | Nghĩa ngắn |
| --- | --- |
| **C4 / C5** | Contract mô tả clip (C4) / query từ scene (C5) |
| **Descriptor** | Toàn bộ mô tả một clip (`FootageDescriptorV2`) — nguồn sự thật |
| **canonical** | Bản tiếng Anh dùng để embed và tìm từ khóa |
| **original** | Bản người nhập, giữ nguyên ngôn ngữ, để hiển thị và tìm chữ gốc |
| **render** | Hàm biến trường có cấu trúc thành một chuỗi text để embed — dùng chung cho clip và query |
| **embedding / dense** | Vector ngữ nghĩa; tìm theo độ gần cosine |
| **sparse / tsvector** | Chỉ mục từ khóa của Postgres; tìm theo từ chính xác |
| **tsv_en / tsv_orig** | Sparse tiếng Anh (canonical) / sparse ngôn ngữ gốc |
| **RRF** | Reciprocal Rank Fusion — hợp nhất nhiều danh sách theo thứ hạng |
| **boost / penalty** | Nhân điểm mềm theo shot_type, mood, must_have, avoid, hướng, thời lượng |
| **rerank A / B** | Cross-encoder (A) / LLM listwise (B) xếp lại top ứng viên |
| **coverage** | `good` / `weak` / `missing` — engine tự đánh giá kho có đáp ứng không |
| **missing_terms** | Thuật ngữ của query mà không clip nào chứa |
| **Hit@k** | Tỉ lệ query có clip đúng trong k kết quả đầu |
| **profile** | `probe` / `verify` / `manual` — chọn tầng chạy và ngân sách thời gian |
| **prefetch** | Tìm trước cho mọi scene khi approve kịch bản, lưu vào `prefetch_results` |
| **index_epoch** | Bộ đếm tăng mỗi khi index thay đổi; dùng để biết kết quả cũ |
| **ablation** | Chạy từng cấu hình A0→A10 để chứng minh mỗi tầng có lợi |
| **calibration** | Hiệu chuẩn `T_low`/`T_high` trên dev, lưu kèm cấu hình pipeline |
| **hard negative** | Clip na ná nhưng sai — dùng để kiểm tra engine có phân biệt được |
| **suy giảm êm** | Mất một dependency vẫn trả kết quả từ các tầng còn lại, ghi `stages_skipped` |

---

## 10. Tự kiểm: hiểu chưa?

Trả lời được 8 câu này là bạn nắm TDD:

1. Vì sao clip và query phải đi qua **cùng một** hàm render? Nếu lệch thì hỏng ở đâu?
2. Vì sao `canonical` tiếng Anh nhưng vẫn phải giữ `original`?
3. Khi nào engine dùng sparse gốc, khi nào không? Vì sao?
4. `shot_type` phía query vì sao optional còn phía clip có `unknown`?
5. Phân biệt `probe`, `verify`, `manual`: mỗi profile bỏ tầng nào và vì sao?
6. `coverage=missing` được quyết bằng gì? Vì sao cần **cả** Missing Recall và Missing Precision?
7. Vì sao index là dữ liệu dẫn xuất? Đổi embedding model khác số chiều thì làm gì?
8. Một tầng mới (ví dụ kênh vector ảnh) muốn bật mặc định thì phải qua những điều kiện nào?

<details>
<summary>Gợi ý đáp án</summary>

1. Vì vector chỉ so sánh được khi hai phía được tạo theo cùng cách. Lệch render/lint → cùng một ý cho hai vector xa nhau, mọi tầng sau đó vô nghĩa.
2. `canonical` để embed bằng model mạnh nhất (tiếng Anh) và để `tsv_en`; `original` để người dùng Việt đọc/sửa, để `tsv_orig` tìm đúng chữ họ gõ, và để không mất nghĩa khi dịch sai.
3. Chỉ khi request là `free_text` (người dùng gõ câu). Query structured do Agent sinh bằng tiếng Anh nên không cần sparse gốc.
4. Bắt buộc `shot_type`/`mood` sẽ ép Agent đoán; đoán sai rồi được boost còn tệ hơn không có. Phía clip, người nhập không chắc thì `unknown`, engine không phạt.
5. `probe`: bỏ Normalizer/rerank nặng, có assignment, ngân sách 1.5 s/8 scene. `verify`: đủ tầng 0–8 + 9 theo điều kiện, prefetch nền. `manual`: 0–8, chỉ Deep verify mới có 9, ưu tiên độ trễ.
6. Bằng `score` top-1 so với `T_low`/`T_high` (đã hiệu chuẩn) và verdict của rerank/verify. Recall ≥ 0.85 để không bỏ sót cảnh thiếu; Precision ≥ 0.80 để không báo thiếu bừa (báo bừa → tốn tiền AI Gen).
7. Vì descriptor + contract là nguồn sự thật; index rebuild được. Khác số chiều → bảng `index_rows_next`, reindex, đổi tên trong transaction, không `ALTER` cột đang chạy.
8. Tăng ≥ 2 điểm % Hit@3 hoặc MRR@5 trên dev; không giảm > 1 điểm trên test; Missing Precision không tụt gate; p95 trong ngân sách profile; chi phí LLM dưới trần.

</details>