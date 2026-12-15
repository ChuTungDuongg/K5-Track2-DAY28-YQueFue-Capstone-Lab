# B · Chạy thử CP2–CP3 trên Docker (2026-12-15)

Người chạy: B (Đỗ Phương Nam). Commit `ecbf560` (nhánh `feat/data`). Máy: Windows 11, Docker 29.5.2,
16 GiB RAM, 12 CPU.

## Môi trường — đọc trước khi dùng làm bằng chứng nộp

Đây là lượt **chạy thử của riêng module B**, chưa phải hệ ghép chính thức:

| Thành phần | Dùng trong lượt này | Khác hệ thật |
|---|---|---|
| kafka, connect, register-cdc, airflow, scheduler, pipeline | đúng `modules/data/compose.yaml` | — |
| postgres | `pgvector/pgvector:pg16`, `wal_level=logical`, script tạo role/DB **tạm** + `modules/data/sql/*` | F sẽ thay bằng script platform |
| S3 (`minio`) | **SeaweedFS 3.80** (S3-compatible, có access key) vì image `minio/minio` không còn tải công khai | F build MinIO từ source |
| qdrant | `qdrant/qdrant:v1.20.3`, bật API key | — |
| embedding (`litellm`) | **server giả** băm bag-of-words 384 chiều | D cung cấp LiteLLM + vLLM thật |

Secret sinh ngẫu nhiên, chỉ nằm ngoài repo. Không có token hay mật khẩu trong file này.

## CP2 · Dữ liệu và CDC

| Kiểm | Kết quả |
|---|---|
| Seed xác định | `generate.py --seed 28 --check` → khớp. sha256 `20-seed.sql` = `a1a0d685…1ff102`, `policies.json` = `073b891f…519f9d` |
| Nạp nguồn | `crm.accounts` 200, `erp.orders` 2000, `erp.credit_requests` 300; publication `day28_publication` có 3 bảng |
| Connector | `register-cdc` thoát 0; `day28-postgres` connector RUNNING, task 0 RUNNING |
| Topic | `vin.crm.accounts`, `vin.erp.orders`, `vin.erp.credit_requests` |
| Snapshot | bước bronze đầu tiên đọc 2.500 sự kiện = 200 + 2000 + 300 |

## CP3 · Lakehouse + Airflow

| Kịch bản | Kết quả quan sát |
|---|---|
| Chạy đủ 5 bước | silver 200/2000/300, contract 23/23 đạt, Gold 200 khách + 8 vùng, publish 200 dòng vào `serving.account_features` (role `ingest`), `cdc_delay_seconds` 18,5 |
| Replay cùng `airflow_run_id` | bronze `changed=false`, `gold_version` giữ 0 |
| Sửa `credit_vnd` C-1001, gọi tay | `gold_version` 0 → 1, `/facts/C-1001` đổi theo |
| Sửa `credit_vnd` C-1002, **để DAG tự chạy** | `gold_version` 3 → 4 sau 19 giây |
| C-1002 (sme) đặt 2,5 tỷ qua DAG | `contract_check` failed (không retry), `silver_to_gold` và `publish` upstream_failed, Gold giữ v4; quarantine ghi `{"id":"C-1002","segment":"sme","credit_vnd":…}` |
| Đặt 1,9 tỷ (vẫn > trần sme 400 triệu) | vẫn bị chặn đúng |
| Sửa về 390 triệu | DAG tự công bố v5 sau 13 giây, `/facts/C-1002` = 390.000.000 |
| Xóa khách C-1200 (11 đơn, cascade) | `/facts/C-1200` → 404, không còn trong `serving.account_features`; Silver còn 199/1989/297 |
| Gold so với SQL nguồn | `sum(amount_vnd) WHERE status IN ('confirmed','paid')` của C-1001, C-1050, C-1100 = 966.000.000 / 11.145.000.000 / 982.000.000, trùng `/facts` tại cùng `gold_version` |
| Lineage | START/COMPLETE từng bước; `/lineage/events` trả mới nhất trước |
| Metric | `day28_pipeline_steps_total{step,outcome}` có `ok`/`failed`/`error`, `day28_pipeline_gold_version` = 5 |

## Tài liệu → Qdrant

| Kiểm | Kết quả |
|---|---|
| Qdrant thiếu API key | HTTP 401 |
| Kho chính sách `docs` | 44 điểm, contract đạt |
| Kho luật | 16 đoạn; 12 hợp lệ, 4 đoạn bản 10/2012/QH13 **bị cách ly** do chưa có URL chính thức |
| Phiên bản chỉ mục | alias `legal_vn` → `legal_vn__vdb7af4a21336`; bộ câu hỏi chuẩn 7/7 (với embedding giả, chưa có ý nghĩa về chất lượng tìm kiếm) |
| DAG `day28_documents` | 8/8 task success |

`docs_embed` có 6 lần `error` trước khi bật server embedding giả: đúng hành vi khi chưa có LiteLLM.

## Chưa kiểm trong lượt này

- MinIO thật, script platform của F, LiteLLM + embedding thật của D, đọc qua MCP của A.
- Nguyên văn luật chưa đối chiếu với nguồn chính thức (`effective_status = chua_xac_minh`).
- Rollback chỉ mục luật trên Qdrant thật (đã có test tự động với Qdrant in-memory).
