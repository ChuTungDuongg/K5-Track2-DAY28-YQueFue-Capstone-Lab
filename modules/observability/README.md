# Observability (`modules/observability/`)

Module quan sát toàn hệ thống cho Capstone Day 28: thu thập metrics (Prometheus + SLO alerts), trực quan hóa (Grafana provisioning), và truy vết LLM/Agent (Langfuse v3 + ClickHouse + Redis).

## Kiến trúc & Dịch vụ

| Service | Image | Cổng host (`127.0.0.1`) | Cổng nội bộ | Mạng |
|---|---|---|---|---|
| `prometheus` | `prom/prometheus:v3.5.0` | `28106` | `9090` | `obs-net`, `core-net`, `agents-net` |
| `grafana` | `grafana/grafana:12.1.1` | `28105` | `3000` | `obs-net` |
| `langfuse-web` | `langfuse/langfuse:3.227.1` | `28109` | `3000` | `obs-net`, `core-net` |
| `langfuse-worker` | `langfuse/langfuse-worker:3.227.1` | Không publish | `3030` | `obs-net`, `core-net` |
| `clickhouse` | `clickhouse/clickhouse-server:25.8.33.6-alpine` | Không publish | `8123`, `9000` | `obs-net` |
| `redis` | `redis:7.2.11-alpine` | Không publish | `6379` | `obs-net` |

## Biến môi trường

- **Từ `.env` gốc** (tạo qua `make init-env`): `LANGFUSE_DB_PASSWORD`, `MINIO_ROOT_PASSWORD`, `SANDBOX_TOKEN`, `QDRANT_API_KEY`.
- **Riêng module** (xem [`.env.example`](.env.example), đều có giá trị mặc định an toàn cho local dev): `CLICKHOUSE_USER`, `CLICKHOUSE_PASSWORD`, `REDIS_PASSWORD`, `LANGFUSE_NEXTAUTH_SECRET`, `LANGFUSE_SALT`, `LANGFUSE_ENCRYPTION_KEY` (64 hex), `LANGFUSE_INIT_*`, `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `GRAFANA_ADMIN_USER`, `GRAFANA_ADMIN_PASSWORD`.

## Cách chạy & Kiểm tra

Chạy từ thư mục root của repository:

```sh
# 1. Tạo secret nền tảng nếu chưa có
make init-env

# 2. Kiểm tra cấu hình Compose
make config

# 3. Chạy unit test kiểm tra cấu hình observability (offline)
python -m unittest discover -s modules/observability/tests -p "test_*.py" -v

# 4. Dựng stack observability cùng nền tảng (Postgres, MinIO, Qdrant)
docker compose -p vin-day28 -f compose.yaml -f modules/platform/compose.yaml -f modules/observability/compose.yaml up -d --wait

# 5. Kiểm tra runtime (Prometheus targets/rules, Grafana, Langfuse ingestion)
python modules/observability/tests/smoke_runtime.py

# 6. Thu thập bằng chứng CP6/CP7 (không chứa secret) vào evidence/E-observability/
python modules/observability/scripts/collect_evidence.py
```

## Quy ước Instrumentation cho các thành viên

Xem mẫu code copy-paste tại [`examples/instrumentation_guide.py`](examples/instrumentation_guide.py).

1. **Prometheus**:
   - Giữ đúng tên các metric bắt buộc trong `docs/API-SPEC.md`: `day28_agent_chats_total{outcome}`, `day28_agent_chat_seconds`, `day28_agent_tool_denied_total{tool,role}`, `day28_pipeline_steps_total{step,outcome}`, `day28_pipeline_gold_version`, `day28_pipeline_published_seconds`, `day28_pipeline_cdc_delay_seconds`, `day28_sandbox_runs_total{outcome}`, `day28_a2a_tasks_total{outcome}`.
   - **Không** đưa `user_id`, `thread_id`, `prompt`, hay `trace_id` vào label của Prometheus.
   - `litellm` expose metrics tại `/metrics/` (có dấu `/` cuối); `sandbox-runner` yêu cầu `Authorization: Bearer <SANDBOX_TOKEN>` tại `/metrics`.
2. **Langfuse (`agent-api` & `litellm`)**:
   - `agent-api` tạo **1 trace** tên `agent-chat` cho mỗi lượt hỏi/resume, gắn `session_id = "<user>:<thread>"`, có span cho `CHAT` và từng `TOOL`.
   - LiteLLM gửi trace riêng (`litellm-acompletion`); khuyến khích truyền W3C `traceparent` để liên kết.
   - Không ghi mật khẩu, JWT, hoặc API key vào input/output/metadata của trace.
