# Gateway và Models · CAPSTONE-D

Chạy từ thư mục gốc với Python 3.12 và Docker Compose v2. Xem [hợp đồng tích hợp](../../contracts/README.md) và [cấu hình máy](../../docs/SERVICES.md). LiteLLM v1.111.0 phục vụ `http://127.0.0.1:28108` trên máy chủ và `http://litellm:4000` trong Compose. `GET /health/liveliness` chỉ xác nhận tiến trình hoạt động. Chạy smoke để kiểm tra từng luồng.

## Chuẩn bị từ máy sạch

Dùng môi trường Python riêng cho Gateway. Trên Windows, thay `.venv/bin/python` bằng `.venv\Scripts\python.exe` hoặc kích hoạt môi trường rồi dùng `python`. Các lệnh dưới đây dùng `python` trong môi trường đã kích hoạt.

```sh
python -m venv .venv
# POSIX
. .venv/bin/activate
# PowerShell có thể dùng .\.venv\Scripts\Activate.ps1
python -m pip install -r modules/gateway-models/requirements-test.txt
python -m pytest modules/gateway-models/tests -q
python -X utf8 modules/platform/scripts/init-env.py
python modules/gateway-models/scripts/models.py
python modules/gateway-models/scripts/models.py --check
```

Lệnh `init-env.py` tương đương `make init-env` và dùng Compose để kiểm tra biến. Giữ `-X utf8` trên Windows có mã mặc định cp1252. Lưu `.env` và `.llm.env` bằng UTF-8 **không BOM**, mỗi biến một dòng. Dùng quyền 600 trên POSIX. Trên Windows giới hạn ACL thư mục checkout và cả hai file cho người vận hành vì file thay thế kế thừa ACL của thư mục. Không chia sẻ đầu ra `compose config` có giá trị thật, file môi trường hoặc log HTTP thô.

Chỉ LiteLLM đọc **`.llm.env`**. Điền hai dòng sau bằng trình soạn thảo riêng, thay giá trị mẫu bằng khóa OpenAI của nhóm trước khi gọi chat.

```dotenv
LLM_MODEL=openai/gpt-4.1-mini
LLM_API_KEY=replace-locally
```

ID đề xuất hỗ trợ tool calling và context trên 32k theo [bảng model của bản ghim](https://github.com/BerriAI/litellm/blob/e3370c9d6152cc4407a55e06c101e3c7dd4168ab/model_prices_and_context_window.json#L35710-L35755). **Chưa thử chat bằng tài khoản nhóm.** Khi đổi ID OpenAI, giữ alias `llm`, kiểm tra quyền truy cập, tiếng Việt, tool choice, JSON và bảng giá, tạo lại container LiteLLM rồi chạy smoke đầy đủ. Với khóa mẫu chỉ dùng `--no-provider`. Không đặt khóa nhà cung cấp trong `.env`, biến của ứng dụng hay YAML.

### Platform và PostgreSQL

Bản nền chưa có service `postgres`. Dùng cấu hình dev bên dưới để tạo DB `litellm` riêng trong volume `gateway-pg` trên mạng nội bộ. Cấu hình chính dùng role `litellm` với `LITELLM_DB_PASSWORD` tại `postgres:5432/litellm` trên `core-net`. Khi Platform cấp DB và quyền tạo bảng/migration trong DB này, ghép fragment Platform sau file gốc và bỏ `compose.dev.yaml`. Chờ PostgreSQL sẵn sàng trước khi khởi động gateway. Dùng mật khẩu an toàn trong URL như chuỗi hex do Platform sinh. DB dev không cấp DB Agent, bảng nghiệp vụ hay Qdrant.

`models.py` và các lệnh sau là điểm tích hợp cho `make models` và `make up` khi Platform bổ sung hai target. Giữ cùng bộ file Compose qua các bước.

```sh
docker compose -f compose.yaml -f modules/gateway-models/compose.yaml -f modules/gateway-models/compose.dev.yaml -f modules/mcp/compose.yaml config --quiet
docker compose -f compose.yaml -f modules/gateway-models/compose.yaml -f modules/gateway-models/compose.dev.yaml -f modules/mcp/compose.yaml up -d --build --wait --wait-timeout 600
python modules/gateway-models/scripts/provision.py --metrics
python modules/gateway-models/scripts/provision.py --metrics
docker compose -f compose.yaml -f modules/gateway-models/compose.yaml -f modules/gateway-models/compose.dev.yaml -f modules/mcp/compose.yaml up -d --wait mcp-knowledge
python modules/gateway-models/scripts/smoke.py --no-provider
```

Lần chạy thứ hai phải chỉ báo `Verified` cho từng alias. Tạo lại các service tiêu thụ key sau khi cấp hoặc thay key. Chỉ ghép Agent khi DB `agent` và các phụ thuộc của [Agent](../agent/README.md) đã có. Nếu thay DB, đối chiếu key với đúng DB trước khi chạy tiếp.

## Phân quyền và API

`provision.py` dùng `LITELLM_MASTER_KEY` từ `.env` cho quản trị cục bộ. Bỏ `--metrics` nếu chỉ cần bốn key ứng dụng. Script xác minh registry trước, tra cứu alias, so SHA-256 với key cục bộ và đọc lại chính sách bằng quyền admin. LiteLLM sinh key không thuộc team/project. Script ghi nguyên tử từng key vào `.env` đã gitignore, không in giá trị. Nếu alias trùng, mất key cục bộ, request tạo key bị gián đoạn, sai policy hoặc có biến shell ghi đè, dừng và đối chiếu alias với quản trị viên. Khôi phục đúng bản sao bí mật hoặc thu hồi key cũ theo quy trình của nhóm trước khi cấp lại. Script không tự xoay key hay xóa spend.

Với project Compose cô lập, truyền `--env-file` và `--port` của gateway
trên loopback. Cấu hình provider trong `LLM_MODEL` theo định dạng LiteLLM,
ví dụ `openai/gpt-6-luna`. Agent luôn dùng alias `llm`.

| Service | Biến ở root | Alias model | MCP | USD / key | RPM |
|---|---|---|---|---:|---:|
| agent-api | `LITELLM_AGENT_KEY` | `llm` | data, knowledge, actions | 1.00 | 60 |
| research-agent | `LITELLM_RESEARCH_KEY` | `llm` | knowledge | 0.50 | 30 |
| pipeline | `LITELLM_PIPELINE_KEY` | `embed` | cấm | 0.10 | 120 |
| mcp-knowledge | `MCP_LITELLM_API_KEY` | `embed` | cấm | 0.10 | 60 |
| Prometheus (tùy chọn) | `LITELLM_METRICS_KEY` | cấm | cấm | 0.10 | 60 |

Ngân sách cộng dồn, không tự đặt lại. `embed` có đơn giá 0 USD. RPM là giới hạn cấu hình theo key, chưa đo bằng tải thật. Script từ chối tăng ngân sách tạm thời và RPM động. Hai key embedding và key scrape dùng `no-mcp-servers` để chặn cấp quyền kế thừa. Key scrape dùng `no-default-models`. Chỉ chuyển biến của đúng service thành `LITELLM_API_KEY` trong container ứng dụng.

| Đường dẫn | Yêu cầu và thời gian chờ |
|---|---|
| `POST /v1/chat/completions` | `{"model":"llm","messages":[{"role":"user","content":"Xin chào"}]}`. Gateway 45 giây, Agent 60 giây, research 45 giây. |
| `POST /v1/embeddings` | `{"model":"embed","input":["câu một","câu hai"]}`. Gateway 12 giây, MCP mặc định 15 giây. |
| `POST /mcp/{alias}` | JSON-RPC `tools/list` rồi `tools/call`. Accept JSON và SSE. Client MCP của LiteLLM 25 giây, cấu hình listing 10 giây (SDK có thể dùng giá trị lớn hơn). Agent chờ 30 giây mỗi request. |

- Mọi request ứng dụng dùng `Authorization: Bearer <virtual-key>`. Chỉ request MCP gắn thêm `x-mcp-{alias}-authorization: Bearer <JWT>`. Gateway chuyển JWT tới server tương ứng. Không gắn JWT vào lời gọi model, tham số tool hoặc cấu hình tĩnh. Chỉ gửi câu hỏi đã giảm dữ liệu cá nhân và trích đoạn cần thiết đã được phép tới nhà cung cấp. Gateway không tự ẩn dữ liệu trong prompt.
- Alias `data`, `knowledge`, `actions` trỏ tới `/mcp` trên `mcp-data:28112`, `mcp-knowledge:28113`, `mcp-actions:28114`. Tên từ catalog như `knowledge-search_documents` chỉ dùng ở biên MCP. API ứng dụng giữ `search_documents`. Agent giữ JWT người gọi. Sau xác thực A2A, research ký JWT HS256 riêng có issuer `vin-day28`, role `research`, TTL 120 giây, mặc định chỉ thấy tài liệu viewer.
- Key sai trả 401. Route bị chặn trả 403 có `detail`, model bị chặn trả 403 có `error.type=key_model_access_denied`. Hết ngân sách mặc định trả 422 `budget_exceeded`, RPM trả 429. Kiểm tra chi phí và hạn mức trước khi gọi lại. Router đặt `num_retries=0`.
- HTTP 200 vẫn có thể chứa lỗi JSON-RPC hoặc `result.isError=true`. Agent ánh xạ `UNAUTHORIZED` sang 401, `FORBIDDEN` sang 403, timeout sang 504 và lỗi dịch vụ/giao thức sang 502 tại `/tools/call`. Catalog rỗng, lỗi kết nối và thiếu tool không chứng minh bị từ chối quyền. Không tự gọi lại thao tác ghi sau timeout.

## Bàn giao Data và MCP

[models.lock](models.lock) ghim 10 SHA-256 cho `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` tại `e8f8c211226b894fcb81acc59f3b34ba3efd5f42`. Script chỉ tải lại tệp thiếu hoặc sai hash. `--check` chạy offline. Mount chỉ đọc `models/<revision>` vào `/models/embed`. vLLM CPU v0.35.0 chạy pooling, chỉ nối mạng nội bộ `models` cùng LiteLLM, không mở cổng host. Healthcheck `/health` có 90 giây khởi động và `shm_size: 512m` cho bộ nhớ dùng chung.

Data dùng `LITELLM_PIPELINE_KEY` qua gateway, lô gợi ý 16. Kiểm tra đủ vector, đúng index theo thứ tự đầu vào, mỗi vector 384 số hữu hạn. MCP dùng cùng alias và revision cho truy vấn. Collection lab `docs` dùng cosine và lọc `min_role` ngay trong Qdrant. Kho luật cần version riêng, giữ `doc_id` và đối tượng `citation` trong payload cho cả tìm kiếm và tra cứu. Hai phía thống nhất tokenizer, chia đoạn và cắt đầu vào. `sentence_bert_config.json` đặt 128 token, BERT có 512 vị trí. `--max-model-len 512` là trần máy chủ. Ưu tiên đoạn trong 128 token kể cả token đặc biệt tới khi kiểm đoạn dài, nhất là điều kiện ở cuối văn bản. Đổi model, revision hoặc cách chia đoạn cần tạo lại index, kiểm theo số hiệu và diễn đạt khác trước khi chuyển đồng bộ cả đọc và ghi.

## Bàn giao Monitoring

Scrape `http://litellm:4000/metrics/` mỗi 10 giây qua `obs-net`. Cấp riêng nội dung `LITELLM_METRICS_KEY` qua secret file chỉ đọc. Không cấp master hoặc chuyển cả file `.env`. Ví dụ job của Prometheus sau khi mount secret:

```yaml
- job_name: litellm
  scrape_interval: 10s
  metrics_path: /metrics/
  authorization:
    type: Bearer
    credentials_file: /run/secrets/litellm_metrics
  static_configs:
    - targets: ["litellm:4000"]
```

Dùng histogram `litellm_llm_api_latency_metric` theo `model_group`. Với các họ `litellm_input_tokens_metric`, `litellm_output_tokens_metric` và `litellm_spend_metric` (USD), dùng `api_key_alias` và `model_id`. Schema ghim không đảm bảo `model_group` trên các counter này. Xem thêm `litellm_proxy_failed_requests_metric` và nhãn trạng thái khi có. Spend có thể trễ khoảng một phút. Dùng metric của MCP cho tên tool và role. Không thêm nhãn từ user, JWT, IP, tag, URL, session hay model do client nhập.

Hai container gateway/model tắt thu log Docker. LiteLLM tắt log nội dung, log lỗi DB và bản ghi spend chi tiết vì có thể chứa tham số tool. Vẫn cập nhật tổng spend. Để bật Langfuse, Monitoring cấp `GATEWAY_LANGFUSE_PUBLIC_KEY` và `GATEWAY_LANGFUSE_SECRET_KEY` trong `.env`, nối `langfuse-web:3000` vào `obs-net` và tạo lại LiteLLM. [Callback](litellm/telemetry.py) gửi sự kiện trace và generation riêng qua `/api/public/ingestion`, chỉ gồm ID ngẫu nhiên, tên cố định/model cấu hình, thời gian, trạng thái, số token và chi phí nếu có. Timeout 2 giây, bỏ qua lỗi xuất. Đối chiếu trực tiếp trên Langfuse. Trace tool của Agent và liên kết `traceparent` cần kiểm riêng.

## Smoke và bằng chứng

```sh
python modules/gateway-models/scripts/smoke.py
python modules/gateway-models/scripts/smoke.py --legal-fixture .work/legal-fixture.json
python modules/gateway-models/scripts/smoke.py --no-provider --legal-fixture .work/legal-fixture.json
```

Hai lệnh đầu gọi OpenAI có tính phí. Lệnh có `--no-provider` kiểm truy vấn kho luật và đối chiếu citation qua MCP mà không gọi OpenAI. Smoke đọc `.env` hoặc `--env-file`, ưu tiên biến shell, timeout HTTP 30 giây. Dùng fixture công khai đã phê duyệt. Ví dụ hình dạng file UTF-8, thay bằng dữ liệu đã nạp thật:

```json
{
  "public_doc_id": "DOC-PUBLIC",
  "restricted_doc_id": "DOC-RESTRICTED",
  "absent_doc_id": "DOC-ABSENT",
  "public_excerpt": "Trích đoạn công khai đã duyệt",
  "public_citation": {"document_number": "TEST-09", "article": "7", "clause": "1"},
  "number_query": "Điều 7 khoản 1 văn bản TEST-09",
  "meaning_query": "Câu hỏi diễn đạt khác về cùng điều khoản",
  "visibility_query": "Chủ đề chung của tài liệu công khai và ghi chú hạn chế"
}
```

- **CP1** kiểm liveness, key sai, quyền, vector theo lô so với từng câu. Chế độ đầy đủ kiểm thêm model lạ và gọi tool tiếng Việt.
- **CP4** kiểm catalog, JWT, vai trò và quyền từng key trên cả ba server. Probe ghi dùng số tiền 0, bị chặn trước khi ghi DB. Smoke mặc định kiểm citation giả lập và từ chối trả lời khi bằng chứng giả lập rỗng. Fixture bổ sung kiểm thứ hạng, quyền viewer/analyst, tra cứu research và giữ nguyên citation khi tổng hợp. Bỏ `outside_query` cho tới khi Data/MCP thống nhất ngưỡng liên quan. Top-k hiện có thể trả hàng xóm cho câu ngoài kho. Khi có ngưỡng, thêm trường này để yêu cầu kết quả rỗng.
- **CP6** kiểm scrape có mẫu `litellm_*` và từ chối anonymous/key ứng dụng. Nếu thiếu key scrape, smoke dùng master cục bộ và báo `SKIP` cho kiểm tra quyền riêng của Prometheus. Đối chiếu riêng toàn bộ danh sách `prometheus_exclude_labels` trên scrape thực.

**Bằng chứng cho bản chức năng `0ed26b8`.** Đã kiểm 10 hash snapshot và cấu hình Compose. QA độc lập xác nhận 48 test Gateway, 67 test Agent và 26 test MCP đạt, bỏ qua một test quyền POSIX trên Windows. Daily Partner dùng DB thử nghiệm riêng, build lại cả ba MCP và xác minh chính sách của cả năm key hai lần. Smoke `--no-provider` đạt, gồm liveness, key sai, vector 384 chiều đúng thứ tự, catalog, JWT, phân quyền MCP và scrape. Client Agent stateless thực qua gateway đã qua cả trường hợp cho phép và từ chối. Scrape thực có `model_group=embed` trên latency và không có các nhãn đã loại.

**Còn chờ.** Chưa có số đo chat/chi phí OpenAI, kết quả truy vấn kho luật thật, thử tải RPM, kiểm cắt đoạn dài hoặc trace Langfuse đầu cuối. Ghi SHA, model/revision, phiên bản index, hạng kết quả, số đo và các mục `SKIP` khi chạy. Chỉ lưu bằng chứng đã loại bí mật và nội dung yêu cầu.

### Căn cứ LiteLLM v1.111.0

Các đường dẫn dưới đây tính từ [source ghim e3370c9d](https://github.com/BerriAI/litellm/tree/e3370c9d6152cc4407a55e06c101e3c7dd4168ab/litellm).

- `proxy/mcp_server/mcp_server_manager.py` 1330–1346, 3790–3805, 7990–8013 và `proxy/mcp_server/operations.py` 3463–3477, 3621–3649 quy định header theo server, quyền, registry và lỗi MCP. `proxy/mcp_server/utils.py` 322–355 ghép tên tool.
- `proxy/management_endpoints/key_management_endpoints.py` 5246–5307 và hàm `list_keys` cho phép kiểm bằng hash. `proxy/auth/route_checks.py` 161–270, `proxy/auth/user_api_key_auth.py` 4428–4522, 4904–4923 và `proxy/hooks/parallel_request_limiter_v3.py` 3122–3126, 4106–4125 mô tả kiểm route, ngân sách tạm và RPM. `__init__.py` dòng 393 đặt mã lỗi ngân sách.
- `proxy/middleware/prometheus_auth_middleware.py` 50–90, `integrations/prometheus.py` 1338–1368, `types/integrations/prometheus.py` 198–238 và `proxy/db/db_spend_update_writer.py` 905–935 quy định xác thực scrape, nhãn và cập nhật spend.
