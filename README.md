# Capstone Day 28 · Trợ lý pháp luật và nền tảng dữ liệu nội bộ

Nhóm triển khai bằng Docker Compose local trên PC, vận hành qua SSH vào WSL2.
Giữ bài kiểm CRM/ERP của lab, bổ sung tra cứu pháp luật vào luồng tài liệu.
Thiết kế demo dùng OpenAI qua LiteLLM và embedding local 384 chiều.

Platform, Data, Gateway, MCP, Agent và giao diện web có thể chạy cùng nhau bằng `make demo`.
Runner nghiệm thu của lab gọi Agent và đối chiếu kết quả với dữ liệu thật. Lượt nghiệm thu đầy đủ còn kiểm tra trace qua Langfuse.

## Bài toán

Một nhà phân phối thiết bị văn phòng cần trợ lý trả lời bằng tiếng Việt về khách hàng, đơn hàng, hạn mức tín dụng và chính sách nội bộ; được phép đề xuất **nâng hạn mức** nhưng chỉ ghi vào ERP sau khi người có quyền duyệt. Mọi câu trả lời phải đi qua dữ liệu thật của hệ thống (CRM/ERP -> CDC -> lakehouse Gold), có phân quyền, có vết (trace) và đo được (metrics).

## Kiến trúc theo đặc tả (22 container)

```
Postgres(CRM,ERP) --Debezium--> Kafka --> Bronze -> Silver -> [contract] -> Gold -> publish   (Delta trên MinIO, Airflow điều phối)
Tài liệu chính sách --> embed (LiteLLM -> vLLM embedding) --> Qdrant (lọc theo vai trò)
Agent API (FastAPI + LangChain/LangGraph, nhớ hội thoại trong Postgres, duyệt người trước khi ghi)
   -> LiteLLM gateway (alias `llm` -> nhà cung cấp mô hình của nhóm: OpenRouter, OpenAI, Anthropic...) -> 3 MCP server (data / knowledge / actions) -> Postgres, Gold, Qdrant
   -> sandbox-runner (chạy Python lạ, không mạng) ; research-agent (A2A)
Prometheus + Grafana (SLO) ; Langfuse (+ClickHouse, Redis) trace
```

![Tổng quan kiến trúc](assets/diagrams/overview.png)

Giao diện demo chạy thêm một service React và NestJS ở cổng 28117, gọi Agent API trong sơ đồ qua mạng Compose.

## Tái lập demo từ máy sạch

Dùng Linux hoặc WSL2 với Docker Engine và Compose v2, Git, Python 3.12 và Make. Từ máy sạch đã cài các công cụ:

```sh
git clone https://github.com/ChuTungDuongg/K5-Track2-DAY28-YQueFue-Capstone-Lab.git
cd K5-Track2-DAY28-YQueFue-Capstone-Lab
make init-env
```

Trong `.llm.env`, điền khóa API của người chạy. Ví dụ cấu hình OpenAI Luna:

```dotenv
LLM_MODEL=openai/gpt-6-luna
LLM_REASONING_EFFORT=none
LLM_API_KEY=thay-bang-khoa-cua-ban
```

Sau khi lưu, chạy tiếp từ root:

```sh
make demo
make status
python3 modules/gateway-models/scripts/evaluate.py --split all
```

Mở [Luật Việt](http://127.0.0.1:28117/). Đăng nhập bằng `viewer` hoặc `analyst` cùng
`VIEWER_PASSWORD` hoặc `ANALYST_PASSWORD` trong `.env`. Thử hỏi về Điều 105
Khoản 2 Bộ luật Lao động 2019. Giao diện nhận nội dung qua SSE và hiển thị bước
phê duyệt nếu Agent đề xuất thao tác ghi. API JSON cũ tiếp tục dùng cổng 28101.

`make demo` tải model ghim, khởi tạo cơ sở dữ liệu trên volume mới, đăng ký CDC
và nạp hai kho tài liệu. Demo và `make up` dùng chung bootstrap Platform để
áp schema, publication, quyền truy cập và cấp khóa Gateway. Với volume cũ,
bootstrap giữ dữ liệu CRM/ERP đã có. `make stop` tắt các dịch vụ mà giữ volume.
Khóa và mật khẩu lưu cục bộ, ngoài Git. [Hướng dẫn migration và seed](modules/platform/README.md)

| Cổng localhost | Dùng để |
|---|---|
| 28117 | Giao diện React, phục vụ và chuyển tiếp SSE qua NestJS |
| 28101 | Agent API và giao diện demo cũ |
| 28102 | Airflow |
| 28103 · 28104 | MinIO API và Console |
| 28107 | Qdrant |
| 28108 | LiteLLM |
| 28111 | Research Agent A2A |
| 28112 · 28113 · 28114 | MCP Data, Knowledge và Actions |
| 28115 · 28116 | Kafka Connect và Pipeline API |

### Đẩy container embedding lên Modal

Demo mặc định dùng vLLM local. Để chuyển phần embedding lên Modal, từ root repo
chạy các lệnh sau với Modal CLI 1.7 trở lên:

```sh
modal setup
python3 modules/gateway-models/scripts/models.py
modal volume create --env main day28-minilm-embedding-models
modal volume put --env main day28-minilm-embedding-models \
  models/e8f8c211226b894fcb81acc59f3b34ba3efd5f42 /e8f8c211226b894fcb81acc59f3b34ba3efd5f42
modal deploy --env main modules/gateway-models/modal_embedding.py
```

Nếu volume đã có đủ model như trong workspace của nhóm, chạy thẳng lệnh
`modal deploy`. Script triển khai container vLLM, gắn volume trọng số ở chế độ
chỉ đọc và in URL endpoint cần xác thực.

Tạo Proxy Token trong Modal, rồi thêm hai dòng dưới đây vào `.env` ở root.
Ghép Token ID và Token Secret bằng dấu chấm. [Hướng dẫn Proxy Tokens](https://modal.com/docs/guide/webhook-proxy-auth)

```dotenv
MODAL_EMBEDDING_API_BASE=https://endpoint-cua-ban.modal.run/v1
MODAL_EMBEDDING_API_KEY=wk-token-id.ws-token-secret
```

Nếu đang chạy demo local, dùng `make stop` trước khi đổi backend. Sau đó chạy:

```sh
make demo EMBEDDING_BACKEND=modal
make status EMBEDDING_BACKEND=modal
python3 modules/gateway-models/scripts/evaluate.py --split all
```

Demo kiểm tra endpoint trả vector 384 chiều trước khi nạp dữ liệu, rồi định tuyến
alias `embed` qua Modal. PostgreSQL, MinIO, Qdrant, LiteLLM, Agent và giao diện
vẫn chạy local. Văn bản tạo embedding và câu truy vấn được gửi tới endpoint Modal.
Để quay về vLLM local, chạy `make stop EMBEDDING_BACKEND=modal` rồi `make demo`.

### Ảnh demo Luật Việt

**Tra cứu theo số điều.** Agent trả lời và dẫn nguồn đến Khoản 2 Điều 105 Bộ luật Lao động 2019.

![Luật Việt trả lời câu hỏi theo số điều và hiển thị đường dẫn nguồn](assets/screenshots/luat-viet-tra-cuu-dieu-khoan.png)

**Hỏi tiếp bằng lời thường.** Agent tìm lại cùng căn cứ khi người dùng hỏi về số giờ làm việc tối đa trong ngày.

![Luật Việt trả lời câu hỏi tiếp theo về số giờ làm việc tối đa](assets/screenshots/luat-viet-hoi-tiep.png)

### Đánh giá và kiểm thử

- Bộ câu hỏi ở [evaluation](modules/gateway-models/evaluation/) gồm hai tập synthetic
  `dev` và `held-out` với câu hỏi riêng biệt. Script chạy qua Agent, Gateway, MCP
  và Qdrant với quyền viewer, đo Recall@5, MRR@5, ca không có căn cứ và rò rỉ quyền.
  Ngưỡng là Recall@5 ≥ 80% cho từng tập, tất cả ca rỗng và quyền phải đạt.
  Đây là đánh giá truy xuất và trích dẫn đầu vào, chưa chấm chất lượng văn bản LLM cuối.
- Kho luật tăng từ 16 lên 28 chunk, gồm 12 đoạn tóm tắt có nguồn về thử việc,
  nghỉ chuyển ca và phép năm. Các câu hỏi synthetic nằm ngoài thư mục nạp dữ liệu. Đối chiếu nguyên văn
  qua nguồn trên citation.

Kết quả trên stack Docker, qua đường tra cứu của Agent với embedding MiniLM:

| Tập | Recall@5 | MRR@5 | Ca phải trả rỗng | Kết quả vượt quyền |
|---|---:|---:|---:|---:|
| Dev | 5/5 | 0,900 | 1/1 | 0 |
| Held-out | 7/7 | 0,905 | 1/1 | 0 |

```sh
make test-core
make test-sandbox
make test-data-integration
make test-integration
make test-checkpoints
```

Các bài kiểm hạ tầng dùng project và volume riêng với mã nguồn của checkout hiện tại.
Runner nghiệm thu kiểm 10 ca trên chính stack của nhánh đang chạy.

### Nghiệm thu chức năng trên stack cô lập

Sau khi điền `.llm.env`, chạy các lệnh sau từ root. Dùng Docker Compose v2 có
hỗ trợ `!reset` và `!override`.

```sh
make acceptance-up
make test-functional
make acceptance-stop
```

Project mặc định là `day28-acceptance`, có network, volume, cổng loopback do Docker
cấp và file secret `.env.day28-acceptance` riêng. Muốn dùng một bộ volume mới,
đặt cùng biến `ACCEPTANCE_PROJECT=day28-acceptance-lan2` cho cả ba lệnh.
`acceptance-stop` dừng project và giữ dữ liệu. Trước khi chạy, chờ Airflow publish
snapshot Gold đầu tiên. Runner kiểm điều kiện này ở bước preflight. Lượt nghiệm thu
gọi mô hình qua LiteLLM, khởi động lại Agent ở ca nhớ hội thoại và ghi yêu cầu tín
dụng có mã riêng trong ERP của project thử nghiệm.

`make test-functional` lưu log tại `evidence/test-functional-*.txt` với ID lượt,
revision, trạng thái từng ca, thời gian và mã thoát. Trace được ghi là `SKIP` trong
lượt này. Có thể chạy các biến thể riêng bằng lệnh sau, khi stack vẫn đang hoạt động:

```sh
python3 tests/acceptance.py --project day28-acceptance --functional-only --variant
```

### Nghiệm thu đầy đủ theo đặc tả

`make test` mặc định chạy `python3 tests/acceptance.py` trên project `vin-day28`
và yêu cầu cả các kiểm tra Langfuse. `ACCEPTANCE_COMMAND` là tùy chọn ghi đè.
Sau khi điền `.llm.env`, chạy:

```sh
make init-env
make up
make verify
make test
```

`make up` đợi job CDC, nạp tài liệu và đợi Gold đầu tiên do Airflow công bố.
`make verify` kiểm trạng thái 22 dịch vụ và job CDC, sau đó kiểm publication,
Grafana, quyền đọc dự án Langfuse và 10 target Prometheus qua API.
`VERIFY_COMMAND` là tùy chọn cho phép kiểm bổ sung. Frontend là dịch vụ tùy chọn
ngoài 22 dịch vụ trong đặc tả.

Dùng `PROJECT` để nghiệm thu đầy đủ với cổng loopback và volume riêng:

```sh
make PROJECT=day28-acceptance-final up
make PROJECT=day28-acceptance-final verify
make PROJECT=day28-acceptance-final test
python3 tests/demo_cdc.py --project day28-acceptance-final
python3 modules/observability/scripts/collect_evidence.py --project day28-acceptance-final
make PROJECT=day28-acceptance-final stop
```

Giữ file `.env.<project>` khi giữ volume của project. Langfuse khởi tạo dự án
và khóa ở lần chạy đầu. Khi tiếp tục một volume Langfuse đã có, dùng lại bộ
khóa của chính dự án đó. [Platform](modules/platform/README.md) · [Observability](modules/observability/README.md)

[Bằng chứng phát hành và hướng dẫn demo](evidence/final-hardening/SUMMARY.md) ghi revision, kết quả từng lượt và số đo của stack thật. [Báo cáo nhóm](submission/REPORT.md) · [Đối chiếu rubric](submission/REMAINING-GAPS.md)

- [Bàn giao và kế hoạch tích hợp local](modules/platform/integration/README.md)
- [Cổng, network và hợp đồng](contracts/README.md)
- [Thành viên](TEAM.md)
- [Báo cáo nhóm](submission/REPORT.md)

## Đọc theo thứ tự

1. [guides/00-SETUP-LAPTOP.md](guides/00-SETUP-LAPTOP.md) : máy, Docker, API key mô hình của nhóm, chia vai
2. [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), [docs/SERVICES.md](docs/SERVICES.md) : kiến trúc, danh sách service, cổng, phiên bản
3. [docs/DATA-SPEC.md](docs/DATA-SPEC.md), [docs/API-SPEC.md](docs/API-SPEC.md) : dữ liệu và hợp đồng API
4. [guides/PHASES.md](guides/PHASES.md) : 7 chặng với checkpoint tự kiểm
5. [pseudocode/](pseudocode/) : thuật toán từng thành phần (không phải code để chép)
6. [tests/ACCEPTANCE.md](tests/ACCEPTANCE.md) : 10 case chấp nhận + cách giảng viên chấm
7. [RUBRIC.md](RUBRIC.md), [SUBMISSION.md](SUBMISSION.md), [TROUBLESHOOTING.md](TROUBLESHOOTING.md)

## Quy trình làm việc

Một người tạo repo công khai của nhóm từ repo này (Use this template / fork), mời các bạn còn lại. Mỗi vai một nhánh, hợp nhất bằng Pull Request có review chéo (lịch sử commit là bằng chứng đóng góp). Điền [TEAM.md](TEAM.md). Không commit bí mật (`.env`, khóa mô hình): repo công khai, lộ khóa là bị trừ điểm nặng và khóa bị thu hồi.
