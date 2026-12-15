# Module Agent (người C)

`agent-api` (28101) và `research-agent` (28111). Hội thoại LangGraph, checkpoint Postgres, HITL ghi hạn mức, adapter sandbox, A2A, UI tĩnh.

## Cung cấp

| Service | Cổng host | API |
|---|---|---|
| agent-api | 127.0.0.1:28101 | `/health`, `/auth/login`, `/chat`, `/chat/resume`, `/threads/{id}`, `/tools/call`, `/sandbox/probe`, `/metrics`, UI `/` |
| research-agent | 127.0.0.1:28111 | `GET /.well-known/agent-card.json` (công khai), `POST /` JSON-RPC (cần `A2A_TOKEN`) |

Agent không đọc SQL/Qdrant. LLM qua LiteLLM alias `llm`. MCP qua các route LiteLLM theo alias (JWT người dùng). Sandbox `POST /run`. A2A `message/send`.

Thread nội bộ: `<sub>:<thread_id>`. `tool_calls` dùng tên ngắn (`read_crm`).

## Phụ thuộc

Postgres db `agent` (user `agent_state`), LiteLLM, 3 MCP, sandbox-runner, Langfuse (tuỳ chọn).

## Biến môi trường

Xem [.env.example](.env.example). Compose đọc `JWT_SECRET`, mật khẩu login, `AGENT_DB_PASSWORD`, virtual key LiteLLM, `SANDBOX_TOKEN`, `A2A_TOKEN`.

## Chạy

Từ root (F ghép `-f`):

```bash
docker compose -f compose.yaml -f modules/agent/compose.yaml config --quiet
```

Module test (không cần stack):

```bash
cd modules/agent
pip install -r requirements.txt
PYTHONPATH=. pytest tests -q
```

## HITL

`create_credit_request` kiểm `C-<số>`, số tiền > 0, lý do rồi `interrupt`. Viewer `POST /chat/resume` → 403. Từ chối: không gọi MCP ghi. Duyệt: `idempotency_key = sha256(thread_key|account|vnd|reason)[:32]`.

## A2A

Agent card không cần token. `POST /` cần `Authorization: Bearer $A2A_TOKEN`. Research dùng JWT `role=research` ttl 120s để `search_documents`, rồi LLM alias `llm`.


Gateway: Compose injects `LITELLM_AGENT_KEY` and `LITELLM_RESEARCH_KEY` as the respective service `LITELLM_API_KEY`; no master-key fallback. MCP calls use `/mcp/data`, `/mcp/knowledge`, `/mcp/actions`, the virtual key in Authorization, and the caller JWT in `x-mcp-{alias}-authorization`. Research issues its own 120-second research JWT after A2A authentication. Gateway catalog names are translated at the MCP boundary. Research sources include `doc_ids` and structured `documents`.

`POST /tools/call` trả 401 khi xác thực MCP thất bại, 403 khi bị từ chối quyền, 502 khi gateway hoặc giao thức lỗi, và 504 khi quá hạn. Thiếu tool hoặc catalog rỗng là lỗi dịch vụ, không phải bằng chứng từ chối quyền. Không tự gửi lại lệnh ghi.
