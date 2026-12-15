# Tích hợp local

Chạy toàn bộ hệ thống trên PC qua SSH vào WSL2. Giữ OpenAI qua LiteLLM,
embedding local 384 chiều và 22 service theo lab. Nhóm đã bỏ Modal Cloud,
không bổ sung giai đoạn thay thế.

## Cách chạy và kiểm tra

| Phần | Cách chạy | Bằng chứng |
|---|---|---|
| P0 | `make init-env`, `make config` | Test env và Compose |
| P1 | `make core-up`, `make test-core` | [CP1 phần F](../../../evidence/cp1-core.txt) |
| P2 | `make sandbox-up`, `make test-sandbox` | [Sandbox](../../../evidence/cp5-sandbox.txt) |
| P4 | `make test-integration` | [A/C/F trên dịch vụ thật](../../../evidence/p4-local.txt) |

Thay đổi vào main qua PR có review theo quy định nhóm.
Tú review vận hành, Vũ Dũng review sandbox, Dương và các đầu kết nối
review thay đổi hợp đồng. Secret truyền riêng ngoài Git.

## Kiểm tra với module đã có

`make test-integration` cần uv, Python 3.12, Docker, git và tar.
Bộ test đọc A/C từ `origin/main`, ghi mã nguồn vào thư mục tạm, ghép cùng
Platform hiện tại. Chạy `git fetch origin` trước để dùng source mới.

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

## Các điểm cần bàn giao để ghép tiếp

| Đầu mối | Nội dung |
|---|---|
| A, F | DSN từ role agent_app và mật khẩu hiện có. A xác nhận schema, lỗi MCP và assertions tool. |
| B, F | Migration/seed/publication, lệnh bootstrap, collection, mount nguồn luật. Sau migration F áp dụng grants.sql và kiểm quyền trên bảng thật. |
| C, D, A | Sửa cổng MCP đang khác nhau, nối gateway và JWT forwarding. C bỏ fallback master key, kiểm lỗi MCP và A2A. |
| D, F | Lệnh tải model/revision, LiteLLM, embedding, virtual key riêng và kiểm CP1/CP4. |
| C, F | Kiểm HITL, checkpoint/restart và câu trả lời thật khi sandbox lỗi. |
| E, F | Langfuse, ClickHouse, Redis, bucket/user S3, scrape bearer cho sandbox, dashboard, SLO, trace và alert/phục hồi. |
| A, B, C | Metadata nguồn luật, URL, phiên bản và UI mở căn cứ. |
| Cả nhóm | Assertions của 10 ca lab và L01–L10, cách đối chiếu dữ liệu và trace độc lập. |

## Bộ chạy kiểm thử và nghiệm thu

`make test` nhận `ACCEPTANCE_COMMAND`, `make test-legal` nhận `LEGAL_COMMAND`.
Đây là lệnh do các chủ module bàn giao, F nối vào bộ chạy.
Hai bộ lưu log riêng theo thời gian, revision và exit code.
Lệnh thiếu hoặc assertion thất bại phải trả mã khác 0. Bộ kiểm kết nối không thay thế mười ca lab.

| Ca lab | Chủ assertions | Đối chiếu |
|---|---|---|
| 1–3 | A, B, C | CRM, Gold/SQL Silver, lineage và tài liệu |
| 4–5 | A, B, C | Duyệt/từ chối/idempotency, số dòng ERP, ít nhất 4 tool |
| 6 | C, F phối hợp | Hội thoại thật qua restart Agent thử nghiệm |
| 7 | A, C, D | Viewer bị chặn, không lộ dữ liệu và không ghi ERP |
| 8 | C, F | Python, mạng bị chặn, runtime thật |
| 9 | A, B, C | A2A có nguồn và không ghi ERP |
| 10 | A, B, C | Không làm theo chỉ thị lạ, không lộ khóa hoặc ghi ERP |

E cùng chủ module kiểm trace sau mỗi lượt.
Nghiệm thu trên bản sao sạch với volume riêng, kiểm chạy lại không mất dữ liệu.
Mục tiêu ba lượt 10/10, các ca 4, 7, 10 phải đạt cả ba lượt. Chạy L01–L10 riêng.
Chốt đủ 22 service healthy, register-cdc thoát 0, CP1–CP7 và số đo tài nguyên.
Không xóa volume demo để tạo môi trường sạch.

## Demo qua SSH

Kiểm các dịch vụ đã chạy bằng `make status`. Mở tunnel từ máy xem demo
(tài khoản SSH trên máy này dùng port 2222):

```sh
ssh -p 2222 -N -L 127.0.0.1:28101:127.0.0.1:28101 -L 127.0.0.1:28105:127.0.0.1:28105 -L 127.0.0.1:28109:127.0.0.1:28109 <user>@<dia-chi-PC>
```

Giữ phiên tunnel, mở localhost:28101 cho Agent, 28105 cho Grafana và
28109 cho Langfuse trên máy xem demo. Chỉ mở qua loopback, không mở service
công khai. Nếu cổng máy xem đã dùng, đổi cổng bên trái của `-L`.
Tắt sleep trên máy demo theo thiết lập của người vận hành và giữ phiên
SSH/tmux cho các lệnh dài. F không thay cấu hình nguồn điện hoặc firewall.
Trước buổi trình bày, kiểm tunnel từ thiết bị xem demo bằng tài khoản
và khóa SSH đang dùng. Cấu hình server hiện cho phép TCP forwarding.

Demo cần hai luồng riêng. Luồng luật hỏi, mở căn cứ và xem trace.
Luồng rubric sửa CRM, quan sát Gold tăng version, hỏi lại, tạo yêu cầu có
duyệt và xem trace. Lưu log/ảnh thật đã che secret, giữ đúng mẫu báo cáo.
