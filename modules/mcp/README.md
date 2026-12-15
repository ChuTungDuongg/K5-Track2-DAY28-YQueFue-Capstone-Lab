# Module MCP (`modules/mcp/`)

Phụ trách bởi **Người A (MCP)** trên nhánh `feat/mcp`. Triển khai **3 MCP server độc lập** dùng giao thức **Streamable HTTP** (`/mcp`), tự xác thực JWT ở từng server (lớp bảo vệ thứ 2) và xuất metrics Prometheus.

---

## 1. Danh sách service & cổng

| Service | Module Python | Cổng nội bộ & host (`127.0.0.1`) | Endpoints | RAM giới hạn |
|---|---|---|---|---|
| `mcp-data` | `mcp_services.mcp_data` | `28112` | `POST/GET /mcp`, `GET /health`, `GET /metrics` | `384 MiB` |
| `mcp-knowledge` | `mcp_services.mcp_knowledge` | `28113` | `POST/GET /mcp`, `GET /health`, `GET /metrics` | `384 MiB` |
| `mcp-actions` | `mcp_services.mcp_actions` | `28114` | `POST/GET /mcp`, `GET /health`, `GET /metrics` | `384 MiB` |

---

## 2. Xác thực JWT & Phân quyền (RBAC 2 lớp)

- **Nguồn token**: Đọc từ HTTP header `Authorization: Bearer <token>` (hoặc header chuyển tiếp của LiteLLM `x-mcp-<server>-authorization`), **tuyệt đối không** nhận token hay `role` từ tham số tool.
- **Xác minh JWT**: Thuật toán cố định `HS256` (từ chối `alg="none"`), kiểm tra `iss == JWT_ISSUER` (mặc định `vin-day28`), bắt buộc có `exp`, `sub`, `role`, và `role ∈ {viewer, analyst, admin, research}`.
- **Ma trận quyền công cụ**:

| Server | Công cụ | `viewer` | `analyst` | `admin` | `research` |
|---|---|---|---|---|---|
| `mcp-data` | `describe_dataset` | ✓ | ✓ | ✓ | ✓ |
| `mcp-data` | `read_crm` | ✓ | ✓ | ✓ | ✗ |
| `mcp-data` | `read_erp` | ✗ | ✓ | ✓ | ✗ |
| `mcp-data` | `query_gold` | ✓ | ✓ | ✓ | ✗ |
| `mcp-data` | `get_lineage` | ✓ | ✓ | ✓ | ✗ |
| `mcp-knowledge` | `search_documents` | ✓ | ✓ | ✓ | ✓ |
| `mcp-knowledge` | `get_document` | ✓ | ✓ | ✓ | ✓ |
| `mcp-actions` | `create_credit_request` | ✗ | ✓ | ✓ | ✗ |

- **Lọc tài liệu trong Qdrant (`min_role`)**:
  - `viewer` -> `["viewer"]`
  - `analyst` -> `["viewer", "analyst"]`
  - `admin` -> `["viewer", "analyst", "admin"]`
  - `research` -> đọc từ `RESEARCH_ALLOWED_MIN_ROLES` (mặc định `viewer`; có thể cấu hình `viewer,analyst` nếu chính sách trần hạn mức đặt `min_role=analyst`).
  - Bộ lọc `min_role` (và `category` nếu có) được đẩy trực tiếp vào `query_filter` / `scroll_filter` của Qdrant, **không** lọc bằng Python sau khi lấy kết quả.

---

## 3. Hợp đồng 8 công cụ & Mã lỗi

### `mcp-data`
1. `describe_dataset(name?: str)` -> `{datasets, pipeline_status, publication, live_tables}`
2. `read_crm(account_id?: str, region?: str, segment?: str, limit: int = 20)` -> `{source, count, rows}`
3. `read_erp(account_id?: str, kind: "orders"|"credit_requests" = "orders", status?: str, limit: int = 20)` -> `{source, kind, count, rows}`
4. `query_gold(view: "account_facts"|"region_summary" = "account_facts", account_id?: str)` -> `{view, gold_version, published_at, data|rows}` (luôn kèm `gold_version`)
5. `get_lineage(limit: int = 10)` -> `{gold_version, published_at, count, events}`

### `mcp-knowledge`
6. `search_documents(query: str, top_k: int = 5, category?: str)` -> `{query, role, allowed_min_roles, count, results}`
   - Gọi `POST {LITELLM_URL}/v1/embeddings` với `model=EMBED_MODEL` (`embed`) và kiểm tra đúng `EMBED_DIM` (`384`).
7. `get_document(doc_id: str)` -> `{document: {doc_id, title, category, min_role, content}}`
   - Nếu không tồn tại hoặc vượt `min_role` của người gọi -> trả lỗi `NOT_FOUND`.

### `mcp-actions`
8. `create_credit_request(account_id: str, requested_vnd: int, reason: str, idempotency_key: str)` -> `{request_id, status, created, idempotent_replay}`
   - Kiểm tra `account_id` khớp `^C-\d+$` và tồn tại trong `crm.accounts`.
   - Kiểm tra `0 < requested_vnd <= 5_000_000_000`, `reason` (3..500 ký tự), `idempotency_key` (8..80 ký tự).
   - Sinh `request_id` xác định dạng `R-<10 chữ số>` từ SHA-256 của `idempotency_key`.
   - Cùng `idempotency_key` + cùng `(account_id, requested_vnd, reason)` -> trả lại bản ghi cũ (`created=False, idempotent_replay=True`), không chèn thêm dòng.
   - Cùng `idempotency_key` + payload khác -> báo lỗi `IDEMPOTENCY_CONFLICT`.

### Mã lỗi chuẩn (trả qua MCP `ToolError`)
- `UNAUTHORIZED`: Thiếu token, token hết hạn, sai chữ ký/issuer, hoặc thuật toán khác `HS256`.
- `FORBIDDEN`: Role không có quyền gọi tool hoặc role không hợp lệ.
- `VALIDATION_ERROR`: Sai kiểu/khoảng/định dạng tham số.
- `NOT_FOUND`: Không tìm thấy `account_id`, Gold facts, hoặc `doc_id` (bao gồm bị ẩn bởi `min_role`).
- `IDEMPOTENCY_CONFLICT`: Dùng lại `idempotency_key` với nội dung khác.
- `UPSTREAM_ERROR`: Lỗi kết nối/phản hồi từ Postgres, Pipeline API, LiteLLM hoặc Qdrant.

---

## 4. Biến môi trường & Phụ thuộc giữa các module

Xem mẫu đầy đủ tại [`.env.example`](./.env.example).

- **Phụ thuộc từ Data (Người B)**:
  - Postgres (`capstone`, user `agent_app`): đọc `crm.accounts`, `erp.orders`, `erp.credit_requests`, `serving.account_features`; `INSERT` `erp.credit_requests` với `UNIQUE(idempotency_key)`.
  - Pipeline API (`PIPELINE_URL`, bearer `PIPELINE_TOKEN`): `/publication`, `/facts/{account_id}`, `/gold/region_summary`, `/tables`, `/lineage/events`.
  - Qdrant collection `docs` (`QDRANT_URL`, `QDRANT_API_KEY`): payload có `doc_id` (hoặc `id`), `title`, `category`, `min_role`, `content`; vector 384 chiều cosine.
- **Phụ thuộc từ Gateway/Models (Dương)**:
  - LiteLLM (`LITELLM_URL`, `LITELLM_API_KEY`) phục vụ `POST /v1/embeddings` với model alias `embed` (384 chiều).
  - LiteLLM `/mcp` chuyển tiếp JWT tới 3 server (ví dụ `mcp-data`, `mcp-knowledge`, `mcp-actions`):
    ```yaml
    mcp_servers:
      mcp_data:
        url: "http://mcp-data:28112/mcp"
        transport: "http"
      mcp_knowledge:
        url: "http://mcp-knowledge:28113/mcp"
        transport: "http"
      mcp_actions:
        url: "http://mcp-actions:28114/mcp"
        transport: "http"
    ```
  - Hỗ trợ cả `Authorization: Bearer <jwt>` lẫn `x-mcp-<server>-authorization`.
- **Phụ thuộc từ Agent (Người C)**:
  - Ký JWT `HS256` (`iss="vin-day28"`, `sub`, `role`, `iat`, `exp`) dùng chung `JWT_SECRET`.
- **Cung cấp cho Monitoring (Người E)**:
  - Scrape `GET /metrics` trên 3 server:
    - `day28_agent_tool_denied_total{tool, role}` (tên cố định theo `API-SPEC.md`)
    - `day28_mcp_tool_calls_total{server, tool, outcome}`
    - `day28_mcp_tool_duration_seconds{server, tool}`
    - `day28_mcp_auth_errors_total{server, reason}`

---

## 5. Cách chạy & kiểm thử cục bộ

### Chạy unit test & Streamable HTTP E2E test
```bash
uv venv --python 3.12 .venv-mcp
uv pip install --python .venv-mcp/bin/python -r modules/mcp/requirements.txt pytest pytest-asyncio
PYTHONPATH=modules/mcp/src .venv-mcp/bin/pytest modules/mcp/tests -v
```

### Kiểm tra Compose fragment từ thư mục gốc repo
```bash
docker compose -f modules/mcp/compose.yaml config
# Nếu chạy lẻ không kèm root compose.yaml, truyền --project-directory . để context ./modules/mcp trỏ đúng:
JWT_SECRET=dev-only-jwt-secret docker compose --project-directory . -f modules/mcp/compose.yaml up --build -d
```

### Chạy lẻ từng server ở local (dev)
```bash
PYTHONPATH=modules/mcp/src JWT_SECRET=dev-secret-change-me MCP_PORT=28112 \
  .venv-mcp/bin/python -m mcp_services.mcp_data
```


Compose supplies `MCP_LITELLM_API_KEY` to knowledge as its `LITELLM_API_KEY`; it must be an embed-only virtual key. There is no generic-key fallback.
