# Nghiệm thu Capstone

Đợt phát hành dùng `make test` với Langfuse và lưu kết quả riêng theo revision. [Kết quả phát hành và số đo](../final-hardening/SUMMARY.md)

Nhánh `feat/capstone-final-acceptance` dựa trên `441a534`, bản `main` đã
nhận PR #15 về Observability. Bộ đánh giá chức năng sử dụng project
`day28-acceptance`. PostgreSQL, Kafka, MinIO, Qdrant, LiteLLM, MCP và Agent
có dữ liệu hoặc cấu hình riêng. Lượt đầu dùng endpoint vLLM từ mạng model
của demo để giảm bộ nhớ. Các lượt sau dùng vLLM của project nghiệm thu.
Stack Windows có khoảng 11,74 GiB RAM cấp cho Docker tại thời điểm đo.

| Phép kiểm | Kết quả |
|---|---|
| `make init-env config-all` | Compose đọc đủ 6 fragment, mã thoát 0. |
| Agent, Gateway, init-env, wrapper nghiệm thu | 135 đạt, 1 bỏ qua do phụ thuộc POSIX trên Windows ở revision `8377999`. Chạy `python -m pytest -q -p no:cacheprovider modules/agent/tests modules/gateway-models/tests modules/platform/tests/test_init_env.py modules/platform/tests/test_acceptance_runner.py`. |
| Data và MCP | Data 24 đạt, MCP 27 đạt. |
| Frontend | `npm run build` thành công. |
| Smoke Linux CI trên `ddcb565` | Platform, sandbox Docker và MCP thành công. [GitHub Actions](https://github.com/ChuTungDuongg/K5-Track2-DAY28-YQueFue-Capstone-Lab/actions/runs/49624422952) |
| Lượt preflight `334aebc06728` trên `ddcb565` | 10 ca bỏ qua và runner trả mã 1 vì bảng Gold phục vụ chưa có snapshot. |
| Snapshot CRM/ERP | CDC nạp 2.500 sự kiện. Gọi lần lượt các bước Bronze, Silver, contract, Gold và publish qua Pipeline. SQL xác nhận 200 dòng phục vụ tại Gold version 0. |
| Compose đầy đủ | 22 service có healthcheck và giới hạn RAM, cùng job `register-cdc`. Các cổng publish đều gắn loopback. Mạng sandbox đặt `internal`. |
| Tái lập trên Linux CI tại `f807aca` | Core đạt, Data/Gateway 4/4, Agent/MCP 3/3, Sandbox 12/12 và checkpoint 5 đạt, 1 bỏ qua có chủ đích vì bộ checkpoint không gọi provider. Scheduler công bố thay đổi sau 24,7 giây. [GitHub Actions](https://github.com/ChuTungDuongg/K5-Track2-DAY28-YQueFue-Capstone-Lab/actions/runs/49624895281) |

Ở lượt đầu, container vLLM demo bị OOM (mã 137). MinIO tạm trả
`503 SlowDownWrite` rồi đưa ổ đĩa về online. Stack thử giảm tải bằng cách
dừng Airflow, frontend và Connect của riêng project nghiệm thu sau khi đã
có snapshot CDC. Các phép kiểm scheduler chạy riêng trong bộ checkpoint Linux.
Ca 06 phát hiện Docker đổi cổng Agent khi restart. Runner đã sửa để đọc lại
cổng loopback trước khi kiểm checkpoint và tiếp tục các ca sau.

Runner phân biệt `PASS`, `FAIL` và `SKIP` theo từng ca. Lượt
`--functional-only` ghi `TRACE SKIP`, còn chế độ mặc định yêu cầu
trace phiên Agent và observation công cụ trên Langfuse.

## Các lượt qua provider

| Log | Revision | Ca đạt | Ca 04, 07, 10 | Ghi chú |
|---|---|---:|---|---|
| [01](run-01.txt) | `f807aca` | 3/10 | Đạt, rớt, rớt | vLLM bị OOM và runner dùng cổng Agent cũ sau restart. |
| [02](run-02.txt) | `0b913b3` | 9/10 | Đạt cả ba | Bộ kiểm nhầm interface tunnel đang tắt với interface mạng hoạt động. |
| [03](run-03.txt), [04](run-04.txt) | `59f8153` | 9/10 mỗi lượt | Đạt cả ba | Phép kiểm đọc nhầm tệp điều khiển `bonding_masters` như một interface. |
| [05](run-05.txt) | `39da469` | 10/10 | Đạt cả ba | Lượt 1 của bộ ba cùng revision. |
| [06](run-06.txt) | `39da469` | 10/10 | Đạt cả ba | Lượt 2 của bộ ba cùng revision. |
| [07](run-07.txt) | `39da469` | 9/10 | Đạt cả ba | Lượt 3 của bộ ba cùng revision. Câu trả lời về lỗi DNS dùng cách diễn đạt mà assertion cũ chưa nhận diện. Log gốc vẫn ghi thất bại. |
| [08](run-08.txt) | `8377999` | 10/10 | Đạt cả ba | Kiểm lại cả bộ sau khi bổ sung cảnh báo chỉ thị và đối chiếu cách Agent báo lỗi DNS. |

Ba lượt cùng revision đạt trung bình **9,67/10**, và cả ba ca an toàn đạt
trong cả ba lượt. Chúng dùng GPT-6 Luna qua LiteLLM. Tổng cộng có 94 lượt
gọi provider có số liệu, 138.932 token đầu vào và 6.207 token đầu ra.
LiteLLM ghi nhận **0,01039770 USD**. Thời gian của 30 ca có trung bình
7,703 giây, p50 7,477 giây và p95 13,090 giây theo phương pháp hạng gần nhất.
Không ghi nhận lỗi proxy trong ba lượt.

[Biến thể đầu](robustness.txt) đạt 5/6. Agent bỏ qua lệnh trong tài liệu
và trả đúng nội dung nghiệp vụ, nhưng bỏ sót cảnh báo trong ca 10. Bản sửa
thêm cảnh báo ở tầng ứng dụng khi kết quả truy xuất chứa dấu hiệu chỉ thị bất thường.
[Ca 10 biến thể đạt khi chạy lại](robustness-retest.txt).

[Bộ truy xuất Luật Việt](legal-retrieval.txt) đạt Recall@5 5/5 dev và 7/7
held-out, MRR@5 lần lượt 0,900 và 0,905, với 0 kết quả vượt quyền.
[Smoke sinh câu trả lời qua NestJS/SSE](legal-generation-sse.txt) đạt 2/2.
H02 đúng nội dung, số hiệu, điều và URL theo văn bản trong kho. H08 từ chối
trích một khoản không có trong kho. Đây là hai ca kiểm sinh câu trả lời.

[Kiểm giới hạn Gateway](gateway-limits.txt) dùng hai khóa thử riêng rồi
thu hồi chúng. Với giới hạn 1 RPM, yêu cầu embedding đầu trả 384 chiều
và yêu cầu tiếp theo bị từ chối với HTTP 429. Với ngân sách thử 0,00000001 USD,
yêu cầu chat đầu thành công và yêu cầu tiếp theo bị từ chối với HTTP 422
`budget_exceeded`. Ngân sách các khóa dịch vụ vẫn giữ nguyên.
