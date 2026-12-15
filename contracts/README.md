# Điểm tích hợp Day 28

Giữ nguyên [API và ma trận quyền](../docs/API-SPEC.md), [dữ liệu](../docs/DATA-SPEC.md)
và [image, cổng, RAM, healthcheck](../docs/SERVICES.md). Thay đổi hợp đồng cần
Dương và hai đầu kết nối review. Mỗi người viết Compose, migration và test của
module mình. Không import mã giữa các module.

Nhóm đã chốt triển khai local trên PC qua SSH vào WSL2, bỏ Modal Cloud.
Giữ nguyên các API, dữ liệu và yêu cầu nghiệm thu của lab.

## Ghép Compose từ root

```sh
make init-env
make config
```

`make config` kiểm tra các fragment hiện có và liệt kê phần còn thiếu.
`make config-all` yêu cầu đủ sáu fragment theo thứ tự platform, data,
gateway-models, mcp, agent, observability. Hai lệnh chỉ kiểm cấu hình.
Không chia sẻ đầu ra `docker compose config` chưa lọc vì có thể chứa secret.

- Project `vin-day28`. Mỗi service khai báo một lần trong `modules/<module>/compose.yaml`.
  Ví dụ `build.context: ./modules/mcp`, `dockerfile: Dockerfile` theo context.
  Bind mount và `env_file` tính từ root. Mỗi service có `mem_limit` và healthcheck.
- Dùng DNS service và cổng nội bộ giữa các container. Chỉ bind host tại
  `127.0.0.1`. Chọn mạng cần thiết trong `core-net`, `agents-net`, `obs-net`,
  `sandbox-net` và `models`. Hai mạng cuối là nội bộ. Container chạy mã dùng
  `network_mode: none`.
- Tổng cộng 22 container thường trực. Job `register-cdc` phải thoát mã 0.

| Chủ | Service và cổng host theo lab | Không publish |
|---|---|---|
| F | minio 28103/28104, qdrant 28107 | postgres, sandbox-runner |
| B | airflow 28102, connect 28115, pipeline 28116 | kafka, scheduler, register-cdc |
| D | litellm 28108 | vllm-embedding |
| A | mcp-data 28112, mcp-knowledge 28113, mcp-actions 28114 | — |
| C | agent-api 28101, research-agent 28111 | — |
| E | grafana 28105, prometheus 28106, langfuse-web 28109 | langfuse-worker, clickhouse, redis |

## Cấu hình và quyền

`make init-env` bổ sung các secret nội bộ trống hoặc thiếu trong `.env` theo
[.env.example](../.env.example). Hai file `.env` và `.llm.env` có quyền 600. Chỉ truyền từng biến cần
thiết cho service. Chỉ LiteLLM đọc `.llm.env` chứa khóa nhà cung cấp và
`LLM_MODEL`. D cấp virtual key riêng cho agent-api, research-agent, pipeline
và mcp-knowledge. Không dùng `LITELLM_MASTER_KEY` làm key ứng dụng.

| DB | Role và biến mật khẩu |
|---|---|
| capstone | cdc / CDC_PASSWORD (replication, đọc nguồn), ingest / INGEST_DB_PASSWORD (ghi serving), agent_app / APP_DB_PASSWORD (đọc CRM, ERP, serving và chỉ INSERT vào erp.credit_requests) |
| airflow | airflow / AIRFLOW_DB_PASSWORD |
| litellm | litellm / LITELLM_DB_PASSWORD |
| langfuse | langfuse / LANGFUSE_DB_PASSWORD |
| agent | agent_state / AGENT_DB_PASSWORD |

F cấp Postgres, MinIO (bucket `lake`, `artifacts`, `langfuse`) và Qdrant
(`api-key` từ `QDRANT_API_KEY`). B quản lý schema nghiệp vụ, collection và nạp dữ liệu.
A gọi pipeline bằng `PIPELINE_TOKEN`. C dùng `A2A_TOKEN` cho POST tới research-agent.
Xem [địa chỉ nội bộ và cách cấp quyền sau migration](../modules/platform/README.md).

SQL khởi tạo chạy theo thứ tự: `00-platform` của F, sau đó `10-schema`,
`20-seed`, `30-grants` của B. Trên volume hiện có chỉ migrate schema/quyền,
không tự chạy lại seed vì seed cập nhật dữ liệu nguồn. F cấp tài khoản S3
riêng cho pipeline, chỉ bucket `lake`; E xác nhận quyền cho hai bucket còn lại.
Airflow dùng `AIRFLOW_SECRET_KEY` và `AIRFLOW_ADMIN_PASSWORD` trong `.env`.
D cấp `LITELLM_PIPELINE_KEY` cho pipeline. Không tự sinh virtual key thay
provisioner của D.

## Giao tiếp theo đề

- C phát JWT HS256 với `JWT_SECRET`, issuer `vin-day28`. Backend và từng MCP
  kiểm quyền theo [ma trận vai trò](../docs/API-SPEC.md). JWT có `sub`, `role`,
  `iat`, `exp`. D chuyển JWT qua `/mcp` tới đúng MCP, tách khỏi virtual key
  và không chuyển JWT tới nhà cung cấp model.
  Giữ tên ngắn của tám tool trong API-SPEC.
- D cung cấp `llm` và `embed`. A và B dùng cùng model/revision cho vector
  384 chiều. Giữ collection `docs` của lab, lọc `min_role` trong truy vấn.
  Kho luật có phiên bản riêng. Luồng luật không kích hoạt thao tác tín dụng.
- E đối chiếu [metrics và SLO](../pseudocode/06-observability.md). LiteLLM dùng
  `/metrics/`, runner dùng `/metrics` với `day28_sandbox_runs_total{outcome}`.
  Trace `agent-chat` dùng `sessionId=<user>:<thread>`, có span từng tool.
  Không đưa token, mật khẩu vào log hay trace, không dùng mã phiên làm nhãn metric.

### C gọi sandbox-runner của F

`POST /run` và `GET /probe` dùng bearer `SANDBOX_TOKEN`. Chỉ nhận `code`
dài 1–8000 ký tự. Ví dụ định dạng cho test của C, số đo chỉ minh họa.

```json
{"code":"print(2 + 3)"}
```
```json
{"exit_code":0,"timed_out":false,"stdout":"5\n","stderr":"","oom_killed":false,"runtime":"runc","seconds":0.2}
```

Quá hạn khoảng 10 giây trả `exit_code=137`, `timed_out=true`. Giữ lỗi thực tế.
`GET /probe` cung cấp kernel và runtime cho `GET /sandbox/probe` của Agent.
Runner có `/health` và `/metrics`, không mở cổng host.

### Mẫu tích hợp để viết test

Các giá trị dưới đây chỉ minh họa định dạng. Dùng dữ liệu và dịch vụ thật khi nghiệm thu.

| Luồng | Yêu cầu mẫu | Kết quả cần kiểm |
|---|---|---|
| C → F | `GET /probe` | Ví dụ `{"kernel":"Linux","runtime":"runc"}`. Khi chạy thật, báo đúng runtime của container tạm. |
| C → D | `POST /v1/chat/completions` với `{"model":"llm","messages":[{"role":"user","content":"Xin chào"}]}` | Có phản hồi ở `choices[0].message`. Sai key trả 401. |
| B, A → D | `POST /v1/embeddings` với `{"model":"embed","input":"điều kiện phê duyệt"}` | `data[0].embedding` có 384 chiều. Dùng cùng revision khi nạp và tìm. |
| C → D → A | MCP Streamable HTTP `/mcp`, tool `search_documents`, đối số `{"query":"hạn mức","top_k":3}` | Kiểm quyền khi tìm và khi gọi `get_document` theo mã. Kết quả rỗng khác lỗi dịch vụ. |
| C → A qua gateway | `POST /tools/call` tại Agent với `{"tool":"read_erp","args":{"account_id":"C-1001"}}` | Viewer nhận 403. Kiểm riêng MCP cũng từ chối. |
| Airflow → pipeline (B) | `POST /steps/bronze` với `{"airflow_run_id":"demo-01"}` | `{"changed":false}` khi không có sự kiện mới. Bước contract trả 422 thì giữ Gold đã công bố. |
| A → B | `GET /facts/C-1001`, `GET /lineage/events?limit=10` | `query_gold` và `get_lineage` phải nêu đúng `gold_version` đã công bố. |

**A2A do C phụ trách.** Đọc công khai `GET /.well-known/agent-card.json`.
Gọi `POST /` bằng bearer `A2A_TOKEN`. Mẫu theo client hiện tại của C:

```json
{"jsonrpc":"2.0","id":"1","method":"message/send","params":{"message":{"role":"user","parts":[{"kind":"text","text":"Trần hạn mức theo phân khúc?"}]}}}
```

Task chuyển từ `working` sang `completed` với artifact `answer` và `sources`,
hoặc `failed` khi lỗi. Viewer không được gọi A2A.

## Kết quả tích hợp và phần cần phối hợp

Các điểm nối Data, Gateway, MCP và Agent đã được kiểm trên project riêng,
không gọi provider. Bảng dưới ghi kết quả đã kiểm và phần chủ module cần
xác nhận tiếp. `make config` chỉ kiểm cú pháp và cách ghép.

| Đầu mối | Phối hợp | Nội dung cần xác nhận |
|---|---|---|
| D (Dương) | A, C | Đã kiểm các route `/mcp/data`, `/mcp/knowledge`, `/mcp/actions`, chuyển JWT và catalog tám tool. A/C/D kiểm tiếp tool calling và A2A có nguồn qua LLM. |
| D | A, B, C, F | Đã kiểm key riêng do provisioner cấp, embedding 384 chiều và lệnh tải model. C không dùng fallback master key. D/C kiểm tiếp chat, ngân sách/spend bằng provider thật. |
| A (Tuấn Dũng) | F, B | Đã kiểm DSN dùng `agent_app`/`APP_DB_PASSWORD`, đọc CRM, Gold/lineage và action idempotent trên schema B. A/B xác nhận bộ assertions và dữ liệu đối chiếu cho nghiệm thu. Không ghi DSN thật vào repo. |
| B (Nam) | A, D, C | Chốt model/revision với D, index version và payload với A. Gửi C mẫu có/thiếu căn cứ, mã văn bản, điều/khoản/điểm, URL chính thức, ngày kiểm tra, hiệu lực, bộ lọc quyền. Chốt định nghĩa doanh thu và đối chiếu SQL Silver với Gold. |
| C (Vũ Dũng) | F, A | Đã kiểm sandbox qua Agent, lỗi mạng, runtime và token A2A. C/F kiểm tiếp HITL, checkpoint qua restart và cách trả lời lỗi thật trong hội thoại; C/A kiểm artifact research có nguồn. |
| E (Tú) | Cả nhóm | Chốt DNS, cổng nội bộ, healthcheck, quyền scrape, danh sách target, truyền trace và che bí mật. Mỗi chủ module xác nhận metric và span của mình. |
| F (Khương Lam) | B, E | Đã kiểm thứ tự SQL, migration giữ dữ liệu và tài khoản S3 riêng chỉ truy cập `lake`. B xác nhận nguồn luật/version index; E xác nhận quyền DB và hai bucket `artifacts`, `langfuse`. Không cấp tài khoản root cho ứng dụng. |

## Bàn giao P2 của F

- C nối `http://sandbox-runner:8000/run` và `/probe`, bearer `SANDBOX_TOKEN`.
  Adapter hiện tại của C dùng timeout 20 s cho run và 5 s cho probe.
  F kiểm trực tiếp adapter với runner thật. C kiểm tiếp đường `run_python`
  qua Agent và cách trình bày lỗi mạng, timeout, runtime.
- E scrape `http://sandbox-runner:8000/metrics` bằng bearer `SANDBOX_TOKEN`.
  Metric giữ tên `day28_sandbox_runs_total{outcome="ok|error|timeout"}`.
  E xác nhận cấu hình scrape, C/E xác nhận trace phiên có span tool.
- F đã nối lệnh bootstrap SQL và tải model/provision key của D vào
  [lệnh vận hành](../modules/platform/README.md). A–E bàn giao assertions
  kiểm chặng và test lab; F ghép runner, không sửa logic module.
- Kiểm tích hợp dùng source các module đã merge vào main. A/C/D review các
  điểm nối gateway; chủ module xác nhận assertions và E kiểm trace trước
  khi nghiệm thu toàn stack.
