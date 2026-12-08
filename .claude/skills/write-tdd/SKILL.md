---
description: Viết Technical Design Document (TDD) theo cấu trúc, cách
  trình bày và phong cách của các TDD mẫu FF-SAAS Archive Data và GPP
  Migration. Dùng khi tạo mới, chuẩn hóa hoặc bổ sung TDD.
name: write-tdd
---

# Skill: Write TDD

## 1. Mục tiêu

Tạo TDD giúp Developer, QA, Solution Architect và Business hiểu thống
nhất: - Tính năng giải quyết nghiệp vụ gì và phạm vi đến đâu. - Những
component/service nào tham gia và chúng tương tác ra sao. - Dữ liệu được
lưu trữ, thay đổi và truy vấn như thế nào. - Các luồng xử lý chính,
trường hợp ngoại lệ và rủi ro. - Cấu hình, API, function, dependency và
công việc cần triển khai.

TDD phải mô tả **thiết kế sẽ được triển khai**, không chỉ nhắc lại yêu
cầu nghiệp vụ.

## 2. Cấu trúc TDD chuẩn

Giữ thứ tự và tên mục sau. Mục không áp dụng ghi `N/A` kèm lý do ngắn;
không tự bịa nội dung để lấp chỗ trống.

  ------------------------------------------------------------------------
  \#                      Section                 Ý nghĩa
  ----------------------- ----------------------- ------------------------
  1                       Revision                Theo dõi phiên bản và
                                                  lịch sử thay đổi tài
                                                  liệu.

  2                       About                   Metadata: Epic, Document
                                                  Status/Type/Owner,
                                                  Business Owner,
                                                  Development Owner.

  3                       Overview                Tóm tắt mục tiêu, phạm
                                                  vi, cách tiếp cận và kết
                                                  quả kỹ thuật mong muốn.

  4                       Requirements            Liệt kê tính năng, mô tả
                                                  nghiệp vụ và kết quả
                                                  mong đợi.

  5                       Non-Business            Yêu cầu phi chức năng:
                          requirements            hiệu năng, bảo mật, độ
                                                  ổn định, khả năng mở
                                                  rộng...

  6                       Software Requirements   Phần thiết kế kỹ thuật
                          Specification (SRS      chi tiết.
                          Document)               

  6.1                     High Level Architect    Kiến trúc tổng quan; các
                                                  tiểu mục Deployment
                                                  Architecture, Network
                                                  Policy, Security Policy,
                                                  CI/CD Process khi có
                                                  liên quan.

  6.2                     Mockup                  Link hoặc hình ảnh UI;
                                                  nếu không có ghi `N/A`.

  6.3                     Data model              Các
                                                  collection/table/model
                                                  được tạo mới hoặc cập
                                                  nhật, field, type và ý
                                                  nghĩa.

  6.4                     Flow Diagram            Luồng nghiệp vụ hoặc xử
                                                  lý tổng thể, thể hiện
                                                  nhánh điều kiện và điểm
                                                  kết thúc.

  6.5                     Sequence Diagram        Tương tác tuần tự giữa
                                                  Actor, Client, API,
                                                  Service, Worker, Queue
                                                  và Database. Chia thành
                                                  các use case/luồng nhỏ.

  6.6                     Configuration           Tham số, giá trị, ý
                                                  nghĩa và nơi cấu hình.

  6.7                     Function                Các function/service
                                                  function quan trọng,
                                                  input, output và ghi
                                                  chú.

  6.8                     API specification       Endpoint, method,
                                                  headers, request,
                                                  response và quyền truy
                                                  cập.

  6.9                     Impacted features       Những tính năng hiện hữu
                                                  bị ảnh hưởng hoặc cần
                                                  điều chỉnh.

  6.10                    Dependency              Service, hệ thống ngoài,
                                                  thư viện hoặc hạ tầng
                                                  phụ thuộc.

  7                       Risk                    Risk Register: rủi ro,
                                                  tình huống kích hoạt,
                                                  tác động và mức độ
                                                  nghiêm trọng.

  8                       Test strategy           Loại kiểm thử, mục tiêu,
                                                  phạm vi và mức độ bắt
                                                  buộc.

  9                       Task list               Danh sách công việc
                                                  triển khai, mô tả, PIC,
                                                  Due và Story Point.
  ------------------------------------------------------------------------

## 3. Cách viết từng phần

### 1. Revision

Dùng bảng:

  Version   Author   Date   Description
  --------- -------- ------ -------------

Mỗi lần thay đổi nội dung quan trọng cần cập nhật version, người sửa,
ngày sửa và nội dung thay đổi. Không để thông tin giả định như đã xác
nhận.

### 2. About

Dùng bảng metadata. `Epic` phải khớp tên Epic/SRS liên quan.
`Document Status` phản ánh trạng thái review thực tế. Chỉ điền Owner khi
đã có thông tin.

### 3. Overview

Viết một hoặc vài đoạn ngắn, trả lời: - Tính năng giải quyết vấn đề
gì? - Phạm vi xử lý chính là gì? - Hệ thống áp dụng cách tiếp cận kỹ
thuật nào? - Kết quả cần đạt và dữ liệu nào cần được bảo toàn?

Ưu tiên mô tả tổng thể; không đưa toàn bộ chi tiết API hoặc field vào
đây.

### 4. Requirements

Dùng bảng:

  Tính năng   Mô tả nghiệp vụ   Kết quả mong đợi
  ----------- ----------------- ------------------

Mỗi dòng là một tính năng hoặc capability. Mô tả điều người dùng/hệ
thống cần thực hiện; kết quả mong đợi phải quan sát hoặc kiểm chứng
được. Không biến bảng này thành danh sách task kỹ thuật.

### 5. Non-Business requirements

Ghi các yêu cầu có thể ảnh hưởng đến thiết kế như performance,
throughput, timeout, security, availability, scalability, data integrity
và logging/audit. Nêu con số/điều kiện nếu đã được xác nhận. Nếu không
có yêu cầu được cung cấp, ghi `N/A`, không tự đặt SLA.

### 6.1 High Level Architect

Dùng sơ đồ kiến trúc để thể hiện: - Client/Application. - Backend
services và trách nhiệm chính. - Worker, Scheduler, Queue hoặc AI tool
nếu có. - Database, Cache, Object Storage. - External systems và hướng
giao tiếp.

Sơ đồ cần thể hiện quan hệ giữa component, không chỉ liệt kê tên. Các
mục Deployment, Network, Security và CI/CD chỉ mô tả khi có dữ liệu hoặc
có ảnh hưởng đến feature. Với Network Policy, ưu tiên bảng Source,
Destination, Protocol/Port, Description. Với Security Policy, nêu layer,
method và vị trí áp dụng.

### 6.2 Mockup

Đính kèm link hoặc hình ảnh mockup và ghi chú màn hình liên quan. Không
có UI thì ghi `N/A`.

### 6.3 Data model

Tách riêng từng model/collection. Ghi rõ `(Create)` hoặc `(Update)`
trong tên model khi phù hợp.

Dùng bảng:

  Field   Type   Desc
  ------- ------ ------

Mỗi field cần có: - Tên chính xác theo naming trong hệ thống. - Kiểu dữ
liệu, nullable/optional nếu biết. - Ý nghĩa nghiệp vụ và cách sử dụng.

Làm rõ field mới, field thay đổi, enum/status, quan hệ tham chiếu, index
hoặc unique constraint nếu có liên quan. Không tự suy đoán schema chưa
được xác nhận.

### 6.4 Flow Diagram

Dùng Mermaid `flowchart TD` hoặc `flowchart LR`.

Quy tắc: - Có Start và End. - Mỗi bước đặt tên bằng hành động rõ ràng. -
Điều kiện dùng decision node và thể hiện đầy đủ nhánh Có/Không hoặc
True/False. - Thể hiện nhánh lỗi, retry, bỏ qua hoặc kết thúc sớm nếu
có. - Chia subgraph theo actor, service hoặc luồng xử lý khi sơ đồ phức
tạp. - Đặt ghi chú ngoài sơ đồ cho các quy tắc quan trọng như xử lý song
song, thứ tự ưu tiên hoặc giới hạn.

Flow Diagram mô tả luồng tổng quan; không thay thế Sequence Diagram.

### 6.5 Sequence Diagram

Chia theo từng use case, đánh số nhất quán, ví dụ: -
`6.5.1 Create or Save ...` - `6.5.2 Run ...` - `6.5.3 Restore ...`

Mỗi use case nên có hai phần:

**Covered cases**

  Name   Description   Expected Result
  ------ ------------- -----------------

Mô tả ít nhất happy case và các trường hợp lỗi/biên quan trọng: thiếu
tham số, dữ liệu không tồn tại, dependency lỗi, xử lý một phần, timeout
hoặc retry nếu có.

**Step Detail**

  -----------------------------------------------------------------------
  Thành phần tham gia     Hành động / Mô tả chi   Trạng thái / Kết quả
                          tiết                    
  ----------------------- ----------------------- -----------------------

  -----------------------------------------------------------------------

Mô tả theo đúng thứ tự thời gian: 1. Ai gửi request/message? 2.
Component nào tiếp nhận và xử lý? 3. Component gọi đến đâu, đọc/ghi dữ
liệu gì? 4. Điều kiện nào quyết định nhánh xử lý? 5. Trạng thái/dữ liệu
thay đổi ra sao? 6. Kết quả trả về cho caller hoặc người dùng là gì?

Dùng Mermaid `sequenceDiagram`, khai báo Actor/participant rõ ràng. Dùng
`alt/else`, `opt`, `loop`, `Note` để mô tả điều kiện, vòng lặp và lưu ý.
Ghi rõ tên message, collection, status và dữ liệu quan trọng. Không vẽ
tương tác không có căn cứ từ yêu cầu hoặc thiết kế.

### 6.6 Configuration

Dùng bảng:

  Parameter   Description   Value   Configurable via
  ----------- ------------- ------- ------------------

Nêu giá trị mặc định, đơn vị, ý nghĩa, phạm vi áp dụng và nơi thay đổi.
Phân biệt cấu hình ENV, database, feature flag và cấu hình trên Admin.
Nếu giá trị chưa được quyết định, ghi `TBD`.

### 6.7 Function

Dùng bảng:

  Name   Input   Output   Note
  ------ ------- -------- ------

Liệt kê function/service function quan trọng mà thiết kế cần tạo mới
hoặc thay đổi. Mô tả input/output ở mức đủ hiểu trách nhiệm; không cần
chép toàn bộ source code.

### 6.8 API specification

Dùng bảng:

  Name   Request   Response   Note
  ------ --------- ---------- ------

Với từng API, ghi: - HTTP method và endpoint. -
Headers/authentication/authorization. - Path parameter, query và request
body. - Response thành công và lỗi chính. - Quyền truy cập hoặc điều
kiện nghiệp vụ đặc biệt.

Request/Response nên có JSON example hoặc schema khi cần. Không tự tạo
endpoint, field hoặc response contract chưa được xác nhận.

### 6.9 Impacted features

Liệt kê các feature/service hiện hữu bị ảnh hưởng, thay đổi hành vi hoặc
cần regression test. Nêu rõ ảnh hưởng cụ thể. Nếu chưa có ảnh hưởng đã
xác định, ghi `N/A` hoặc `TBD` đúng với tình trạng.

### 6.10 Dependency

Liệt kê dependency nội bộ và bên ngoài: service, database, queue,
storage, third-party API, library hoặc hạ tầng. Nêu vai trò và điều kiện
phụ thuộc. Không lặp lại danh sách component một cách máy móc nếu không
có quan hệ phụ thuộc.

### 7. Risk

Dùng Risk Register:

  ID   Risk   Scenario / Trigger   Impact   Severity
  ---- ------ -------------------- -------- ----------

Mỗi risk phải là một tình huống có thể xảy ra, kèm điều kiện kích hoạt
và hậu quả cụ thể. Severity dùng theo quy ước dự án. Nếu có phương án
mitigation, bổ sung rõ ràng; không chỉ nêu tên rủi ro chung chung.

### 8. Test strategy

Xác định loại test phù hợp với feature. Có thể sử dụng các nhóm trong
TDD mẫu: - **Load test:** đo khả năng phục vụ và hiệu năng dưới tải; ví
dụ TPS, latency percentile, CPU/memory. - **Stress test:** kiểm tra độ
ổn định khi tải cao hoặc chạy kéo dài. - **Manual test:** kiểm tra luồng
chức năng end-to-end theo thiết kế. - **Unit test:** kiểm tra function
và business logic ở mức đơn vị.

Dùng bảng:

  Testing Type   Description   Note   Mandatory
  -------------- ------------- ------ -----------

Chỉ đánh dấu Mandatory theo yêu cầu thực tế. Ghi rõ tiêu chí đo/điều
kiện pass nếu đã xác định.

### 9. Task list

Dùng bảng:

  Name   Description   PIC   Due   Story Point
  ------ ------------- ----- ----- -------------

Chia task theo deliverable có thể triển khai và nghiệm thu: UI, API,
worker/business logic, integration, configuration, test... Mô tả đủ phạm
vi công việc và kết quả bàn giao. Không chia task quá nhỏ theo từng dòng
code; không tự gán PIC, deadline hoặc Story Point.

## 4. Quy chuẩn văn phong và trình bày

-   Ngôn ngữ chính: tiếng Việt; giữ nguyên tên kỹ thuật, class, field,
    collection, API, status và component bằng tiếng Anh.
-   Viết ngắn gọn, trực tiếp, thiên về mô tả kỹ thuật. Tránh văn phong
    marketing, cảm tính hoặc giải thích lý thuyết dài.
-   Dùng thuật ngữ nhất quán xuyên suốt tài liệu. Tên trong diagram phải
    khớp tên trong Data Model, Function, API và Configuration.
-   Ưu tiên bảng cho dữ liệu có cấu trúc; dùng Mermaid cho kiến trúc,
    flow và sequence.
-   Mô tả rõ actor/component thực hiện hành động, dữ liệu đầu vào/đầu ra
    và trạng thái sau xử lý.
-   Dùng đúng các từ `Create`, `Update`, `Read`, `Delete`, `Publish`,
    `Consume` khi mô tả thao tác kỹ thuật.
-   Phân biệt rõ trạng thái hiện tại, trạng thái sau xử lý và điều kiện
    chuyển trạng thái.
-   Không tự bịa thông tin còn thiếu. Dùng `TBD` cho thông tin cần xác
    nhận và `N/A` cho mục thực sự không áp dụng.
-   Không đưa implementation detail không ảnh hưởng đến việc hiểu thiết
    kế; nhưng phải ghi rõ các chi tiết ảnh hưởng đến tính đúng đắn như
    idempotency, concurrency, retry, transaction, ordering, data
    consistency và failure handling.

## 5. Quy trình tạo TDD

1.  Đọc toàn bộ SRS, yêu cầu nghiệp vụ, tài liệu liên quan và thông tin
    kỹ thuật được cung cấp.
2.  Xác định scope, actor, component/service, external dependency và các
    luồng nghiệp vụ.
3.  Lập Requirements và Overview trước để thống nhất phạm vi.
4.  Thiết kế Data Model và High Level Architecture.
5.  Mô tả Flow Diagram, sau đó mô tả từng use case bằng Covered Cases và
    Sequence Diagram.
6.  Bổ sung Configuration, Function, API, Impacted features và
    Dependency.
7.  Phân tích Risk, xác định Test Strategy và chia Task List.
8.  Rà soát tính nhất quán giữa các mục và đánh dấu rõ nội dung còn TBD.

Nếu thiếu thông tin quan trọng, hỏi người dùng hoặc ghi `TBD`; không tự
suy diễn thành quyết định thiết kế.

## 6. Checklist trước khi hoàn thành

-   [ ] Đủ các section theo template; mục không áp dụng có ghi `N/A`.
-   [ ] Overview, Requirements và thiết kế kỹ thuật thống nhất về scope.
-   [ ] Component trong Architecture khớp với Flow và Sequence.
-   [ ] Field/model/status trong Data Model khớp với các bước đọc/ghi dữ
    liệu.
-   [ ] Sequence có happy case và các failure/edge case quan trọng.
-   [ ] API, Function và Configuration có input/output hoặc giá trị cần
    thiết.
-   [ ] Đã xem xét concurrency, retry, idempotency, transaction và data
    consistency khi phù hợp.
-   [ ] Risk có trigger và impact cụ thể.
-   [ ] Test Strategy bao phủ các luồng quan trọng.
-   [ ] Task List phản ánh đầy đủ các deliverable.
-   [ ] Không có endpoint, field, giá trị cấu hình, PIC hoặc deadline bị
    tự bịa.
