# Tích hợp local

Chạy toàn bộ hệ thống trên PC qua SSH vào WSL2. Giữ OpenAI qua LiteLLM,
embedding local 384 chiều và 22 service theo lab.

## Cách chạy và kiểm tra

| Phần | Cách chạy | Bằng chứng |
|---|---|---|
| Cấu hình | `make init-env`, `make config` | Test env và Compose |
| Core | `make core-up`, `make test-core` | [CP1 phần F](../../../evidence/cp1-core.txt) |
| Sandbox | `make sandbox-up`, `make test-sandbox` | [Sandbox](../../../evidence/cp5-sandbox.txt) |
| Agent/MCP | `make test-integration` | [A/C/F trên dịch vụ thật](../../../evidence/p4-local.txt) |
| Data/Gateway | `make test-data-integration` | [SQL, MinIO và key gateway](../../../evidence/platform-data.txt) |
| Liên module | `make test-checkpoints` | [CP1–CP5 không gọi provider](../../../evidence/cp1-cp5-local.txt) |

Thay đổi vào main qua PR có review theo quy định nhóm.
Tú review vận hành, Vũ Dũng review sandbox, Dương và các đầu kết nối
review thay đổi hợp đồng. Secret truyền riêng ngoài Git.

## Kiểm tra với module đã có

`make test-integration` cần uv, Python 3.12, Docker và Git.
Bộ test sao chép MCP, Agent và Platform của checkout hiện tại vào thư mục tạm.

Bài kiểm dùng project, network, volume, cổng loopback và secret riêng.
Tên container/network cố định của C chỉ được đổi trong cấu hình thử
để tránh đụng dịch vụ đang chạy. F không sửa source A/C.

- Build và chạy Postgres, sandbox, ba MCP, Agent API và research-agent thật.
- Dùng MCP client chính thức để khởi tạo session, liệt kê đủ tám tool
  và kiểm viewer bị từ chối ERP/action trước khi truy cập DB.
- Đăng nhập Agent, kiểm quyền viewer, thread chưa tồn tại và gọi Python
  qua `/tools/call`, kiểm `/sandbox/probe`.
- Đọc Agent Card công khai và kiểm POST A2A cần token.
- Kiểm log không chứa secret thử, dọn project và giữ nguyên thời điểm
  khởi động của các container đã có.

Không tạo dữ liệu CRM/ERP thay B, không dùng gateway hoặc kết quả LLM giả.
Các phép kiểm này chưa nghiệm thu CDC, Gold, HITL, nhớ hội thoại sau restart,
nghiên cứu có nguồn hay demo pháp luật.

`make test-checkpoints` ghép các module từ checkout hiện tại.
Chạy `make models` trước. Docker cấp cổng loopback động cho gateway thử.
Bộ kiểm dùng MinIO và embedding local thật, kiểm CDC,
Airflow, Gold, tài liệu, JWT và sandbox trên project riêng. Các kịch bản contract
chạy bằng `airflow dags test`; phép kiểm scheduler bật lịch lakehouse rồi
đợi dữ liệu đổi cùng phiên bản Gold tăng trong tối đa hai phút, rồi tắt lịch khi kết thúc.
Không gọi provider; chat, HITL, nhớ hội thoại và tổng hợp A2A được bỏ qua rõ ràng.

## Bộ chạy kiểm thử và nghiệm thu

`make test` mặc định chạy `python3 tests/acceptance.py` trên stack đầy đủ.
`ACCEPTANCE_COMMAND` cho phép ghi đè lệnh. `make test-legal` nhận `LEGAL_COMMAND`.
`make acceptance-up` và `make test-functional` chạy phần chức năng trên project
riêng. Các lượt nghiệm thu lưu thời điểm, revision và mã thoát.

Để nghiệm thu cả trace trên volume riêng, dùng cùng một giá trị `PROJECT` cho
`make up`, `make verify` và `make test`, ví dụ `PROJECT=day28-acceptance-final`.
Lệnh demo `python3 tests/demo_cdc.py --project day28-acceptance-final` tạo
một khách hàng thử, chờ Airflow công bố thay đổi qua CDC, duyệt yêu cầu ERP và
đối chiếu trace. Script dọn dữ liệu thử theo mã khách hàng sau khi chạy.

Chạy theo [10 ca lab](../../../tests/ACCEPTANCE.md), mục tiêu ba lượt 10/10;
các ca 4, 7, 10 phải đạt cả ba lượt. Chạy L01–L10 riêng. Mỗi lượt lưu
thời điểm, revision, mã lượt, exit code và trace do E đối chiếu.
Nghiệm thu trên bản sao sạch với volume riêng, kiểm chạy lại không mất dữ liệu;
không xóa volume demo. Kiểm đủ 22 service healthy và register-cdc thoát 0
theo [CP1–CP7](../../../guides/PHASES.md).

## Demo qua SSH

Kiểm các dịch vụ đã chạy bằng `make status`. Mở tunnel từ máy xem demo
(tài khoản SSH trên máy này dùng port 2222):

```sh
ssh -p 2222 -N -L 127.0.0.1:28101:127.0.0.1:28101 -L 127.0.0.1:28105:127.0.0.1:28105 -L 127.0.0.1:28109:127.0.0.1:28109 <user>@<dia-chi-PC>
```

Giữ phiên tunnel, mở localhost:28101 cho Agent, 28105 cho Grafana và
28109 cho Langfuse trên máy xem demo. Chỉ mở qua loopback, không mở service
công khai. Nếu cổng máy xem đã dùng, đổi cổng bên trái của `-L`.
Giữ máy demo hoạt động và dùng SSH/tmux cho các lệnh dài.
Trước buổi trình bày, kiểm tunnel từ thiết bị xem demo bằng tài khoản
và khóa SSH đang dùng.

Demo cần hai luồng riêng. Luồng luật hỏi, mở căn cứ và xem trace.
Luồng rubric sửa CRM, quan sát Gold tăng version, hỏi lại, tạo yêu cầu có
duyệt và xem trace. Lưu log/ảnh thật đã che secret, giữ đúng mẫu báo cáo.

## Chốt bằng chứng và bài nộp

Mỗi chủ module gửi lệnh tái lập, thời điểm, mã lượt, kết quả, giới hạn và
phần báo cáo của mình. Việc cần phối hợp tập trung ở [contracts](../../../contracts/README.md).

| Chặng | Đầu mối |
|---|---|
| CP1 | F, D, B |
| CP2 | B, F |
| CP3 | B, A |
| CP4 | A, C, D |
| CP5 | C, F |
| CP6 | E, cả nhóm |
| CP7 | F, cả nhóm |

F tổng hợp [báo cáo nhóm](../../../submission/REPORT.md) theo [mẫu 11 mục](../../../REPORT_TEMPLATE.md)
và đối chiếu [yêu cầu nộp bài](../../../SUBMISSION.md). Dùng số đo và bằng chứng
thực tế của đúng phạm vi đã kiểm, không lấy kết quả Platform thay nghiệm thu toàn stack.
