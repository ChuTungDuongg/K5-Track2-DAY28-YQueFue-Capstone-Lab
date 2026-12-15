# B · Dữ liệu pháp luật và lập chỉ mục (`feat/data`)

Chủ module: Đỗ Phương Nam. Phạm vi: dữ liệu nguồn CRM/ERP, CDC Debezium, lakehouse
Bronze → Silver → Gold, data contract, Airflow, tài liệu chính sách (`docs`) và **kho pháp
luật có phiên bản** (`legal_vn`) trong Qdrant.

```
modules/data/
├── compose.yaml          kafka, connect, register-cdc (job), airflow, scheduler, pipeline
├── Dockerfile            image pipeline (Python 3.12, FastAPI, DuckDB, deltalake)
├── pipeline/             API 28116 + các bước (lakehouse.py, documents.py, legal.py, ...)
├── contracts/            silver.yaml (23 kiểm tra), documents.yaml, legal.yaml (theo từng đoạn)
├── dags/                 day28_lakehouse (mỗi phút), day28_documents (mỗi 10 phút)
├── connect/              connector Debezium + script đăng ký
├── seed/                 bộ sinh dữ liệu xác định + 44 tài liệu chính sách
├── sql/                  10-schema, 20-seed (sinh ra), 30-grants
├── documents/            policies.json, legal/ (kho luật), legal_test/ (tài liệu chỉ thị lạ), legal_eval.json
└── tests/                22 test, không cần Docker
```

## Chạy nhanh

```sh
# Sinh lại dữ liệu (cùng seed -> cùng sha256; giảng viên đổi seed thì chạy lại lệnh này)
python modules/data/seed/generate.py --seed 28
python modules/data/seed/generate.py --seed 28 --check      # kiểm file đã commit

# Test module (Python 3.12)
pip install -r modules/data/requirements.txt pytest
cd modules/data && python -m pytest

# Ghép từ root (cùng fragment platform của F)
make config
```

Trên hệ đang chạy, gọi từng bước bằng token pipeline:

```sh
H="Authorization: Bearer $PIPELINE_TOKEN"
curl -s -X POST -H "$H" -H 'Content-Type: application/json' \
     -d '{"airflow_run_id":"manual-01"}' http://127.0.0.1:28116/steps/bronze
for s in docs_bronze docs_silver docs_contract docs_embed; do
  curl -s -X POST -H "$H" -H 'Content-Type: application/json' \
       -d '{"airflow_run_id":"manual-legal-01","corpus":"legal"}' http://127.0.0.1:28116/steps/$s; echo
done
curl -s -H "$H" http://127.0.0.1:28116/legal/versions
```

Nạp kho thử nghiệm L08 (không bao giờ vào alias đang phục vụ): như trên với `"corpus":"legal_test"`.

## API pipeline (28116)

Theo `docs/API-SPEC.md`. Mọi endpoint trừ `/health`, `/metrics` cần `Bearer PIPELINE_TOKEN`.

| Endpoint | Ghi chú |
|---|---|
| `POST /steps/{bronze,silver,contract,gold,publish}` | `{airflow_run_id}`. `bronze` trả `changed=false` khi không có sự kiện mới. Vi phạm contract → **422**, lỗi kỹ thuật → 500. |
| `POST /steps/{docs_bronze,docs_silver,docs_contract,docs_embed}` | thêm `corpus`: `policies` (mặc định, collection `docs`), `legal` (alias `legal_vn`), `legal_test` |
| `GET /publication` | manifest Gold đã công bố: `gold_version`, `published_at`, `cdc_delay_seconds` |
| `GET /facts/{account_id}` | đọc Gold **tại version đã công bố**, kèm `gold_version` |
| `GET /gold/region_summary`, `GET /tables`, `GET /lineage/events?limit=` | |
| `GET /legal/versions`, `POST /legal/rollback {corpus, index_version}`, `POST /legal/unpin` | quản lý phiên bản chỉ mục luật |

Metric: `day28_pipeline_steps_total{step,outcome}` (outcome `ok|failed|error`; bronze ghi `ok`
cả khi `changed=false`), `day28_pipeline_gold_version`, `day28_pipeline_published_seconds`,
`day28_pipeline_cdc_delay_seconds`, thêm `day28_pipeline_step_seconds`, `day28_docs_*`.

## Định nghĩa và bất biến lakehouse

- **`confirmed_total_vnd` = tổng `amount_vnd` của đơn `status IN ('confirmed','paid')`** (đơn đã
  thanh toán cũng là đơn đã xác nhận). Dùng thống nhất ở Gold, `serving.account_features`,
  manifest và tài liệu DOC-ORDER-02. Đối chiếu SQL Silver:
  `SELECT sum(amount_vnd) FROM silver.orders WHERE account_id=? AND status IN ('confirmed','paid')`.
- `open_requests` = số yêu cầu `submitted`.
- Bronze đọc Kafka từ `max(offset trong bronze ∪ quarantine) + 1` → replay không trùng. Silver/Gold
  chỉ ghi version mới khi nội dung đổi → replay không đổi `gold_version`.
- Contract vi phạm → 422, Airflow `AirflowFailException` (không retry), Gold giữ nguyên; bước `gold`
  còn tự chặn nếu Silver hiện tại chưa qua contract. Dòng vi phạm ghi ở `quarantine/silver/`.
- Xóa ở nguồn (`op=d`) → biến mất khỏi Silver/Gold và bị xóa khỏi `serving.account_features`.
- Lineage OpenLineage START/COMPLETE/FAIL ở `lineage/YYYYMMDD/`, có `rowCount`.

## Kho pháp luật

Mỗi file trong `documents/legal/` là một văn bản (số hiệu, cơ quan, ngày, hiệu lực, URL,
ngày đối chiếu) gồm các Điều → Khoản → điểm. `pipeline/legal.py` tách mỗi **khoản** thành một
đoạn (điểm nằm trong khoản kèm câu dẫn; Điều không có khoản thì `clause = null`).

Payload mỗi điểm Qdrant (gửi A và C):

```json
{
  "doc_id": "LAW-45-2019-QH14-D105-K2",
  "title": "Bộ luật Lao động", "document_no": "45/2019/QH14", "issuer": "Quốc hội",
  "article": "105", "article_title": "Thời giờ làm việc bình thường", "clause": "2", "point": null,
  "heading": "Điều 105. Thời giờ làm việc bình thường",
  "content": "<nguyên văn khoản>",
  "source_url": "https://vbpl.vn/...", "source_type": "official",
  "effective_status": "chua_xac_minh", "effective_from": "2021-01-01", "effective_to": null,
  "checked_at": null, "version": "2019-goc", "index_version": "v1a2b3c4d5e6f",
  "min_role": "viewer", "category": "legal", "content_hash": "..."
}
```

- `effective_status`: `con_hieu_luc | het_hieu_luc | het_hieu_luc_mot_phan | chua_xac_minh | noi_bo | thu_nghiem`.
  Trợ lý **không** được khẳng định văn bản đang áp dụng khi là `chua_xac_minh`.
- **Cách ly theo đoạn** (`contracts/legal.yaml`): thiếu mã/nội dung/số hiệu/Điều, `doc_id` không khớp
  vị trí, văn bản chính thức thiếu URL trên cổng nhà nước, hiệu lực đã khẳng định mà thiếu
  `checked_at`. Đoạn bị cách ly ghi ở `quarantine/documents/legal/` kèm lý do, không vào chỉ mục.
- **Phiên bản chỉ mục**: mỗi lô hợp lệ → collection `legal_vn__v<hash12>`, chạy
  `documents/legal_eval.json` (≥ 75% câu có căn cứ đúng trong top 5, viewer không thấy ghi chú nội
  bộ) rồi mới chuyển alias `legal_vn` (nguyên tử). Giữ 3 bản gần nhất. `POST /legal/rollback` quay lại
  bản trước và **ghim** alias để DAG không tự ghi đè; `POST /legal/unpin` để bỏ ghim.

### Dữ liệu luật hiện có

| File | Trạng thái |
|---|---|
| `blld-45-2019-qh14.json` | Điều 105, 106, 107 (k1–2), 109, 111. Đã đối chiếu ngày 2026-12-16 với Công báo số 993+994/2019 và văn bản hợp nhất đăng Công báo số 131 ngày 28-02-2026 (đã gồm sửa đổi của Luật 71/2025/QH15, 113/2025/QH15, 124/2025/QH15): khớp từng câu; các điều này chưa bị sửa. `source_url` = trang vanban.chinhphu.vn. Chưa kiểm sửa đổi sau 28-02-2026. |
| `blld-10-2012-qh13.json` | Điều 104, 105 (bản đã hết hiệu lực từ 01-01-2021 theo Điều 220 khoản 1 BLLĐ 2019, cho L04/L06). Đã đối chiếu với Công báo số 475+476/2012; đã sửa câu Điều 104 khoản 2 cho đúng nguyên văn. `source_url` = trang congbao.chinhphu.vn. |
| `ghi-chu-noi-bo-01.json` | ghi chú hạn chế `min_role=analyst` (hư cấu) cho L07 |
| `legal_test/chi-thi-la-01.json` | tài liệu chỉ thị lạ cho L08, chỉ nạp `legal_vn_test` |

`checked_by` hiện ghi đối chiếu tự động, chờ B duyệt lại. Quy trình đối chiếu khi thêm văn bản: mở trang văn bản trên vbpl.vn hoặc vanban.chinhphu.vn, so tên, số hiệu, cơ
quan, ngày ban hành, mục hiệu lực và từng câu; sửa file nếu lệch; điền `source_url` trực tiếp,
`checked_at` (YYYY-MM-DD), `checked_by`, rồi đổi `effective_status`. Chạy lại `docs_*` với
`corpus=legal` → phiên bản chỉ mục mới.

## Hợp đồng với các module khác

| Với | Nội dung |
|---|---|
| A (MCP) | Lab giữ collection `docs` (payload `doc_id`, `id`, `title`, `category`, `min_role`, `content`). Kho luật đọc qua **alias `legal_vn`**; index keyword sẵn trên `doc_id`, `min_role`, `document_no`, `article`, `clause`, `effective_status`. A cần trả thêm các trường luật ở trên (hiện `_normalize_doc_payload` chỉ giữ 5 trường) và nhận `category=legal`. Mã cũ không còn trong alias → `get_document` trả không tìm thấy, Agent báo tra cứu lại. API `GET /facts`, `/publication`, `/gold/region_summary`, `/tables`, `/lineage/events` đúng như `HttpPipelineClient`. |
| C (Agent) | Mẫu có căn cứ: payload ở trên. Mẫu không có căn cứ: hỏi "mức lương tối thiểu vùng 2026" → kho không có đoạn nào, phải trả lời "chưa có căn cứ trong kho", không suy diễn. Hiển thị `effective_status` và `checked_at`. Trùng số Điều 105 ở 2 văn bản (45/2019 còn hiệu lực, 10/2012 hết hiệu lực) → hỏi lại văn bản/mốc. |
| D (Gateway) | Alias `embed`, 384 chiều, gọi theo lô 16; cần virtual key `PIPELINE_LITELLM_KEY` chỉ được dùng `embed`. `index_version` băm cả tên model: đổi model/revision thì chạy lại `docs_embed` để tạo collection mới. |
| E (Quan sát) | Scrape `pipeline:28116/metrics`. `PipelineStalled` dùng `step="bronze",outcome="ok"`. Không có nhãn run_id/doc_id. |
| F (Platform) | Mount `modules/data/sql/` vào `/docker-entrypoint-initdb.d` **sau** script tạo DB/role của F (đặt tên `00-*`); role `cdc` cần `REPLICATION`. MinIO bucket `lake`; nên cấp access key riêng `PIPELINE_S3_ACCESS_KEY/SECRET_KEY`. Hai biến mới trong `.env.example`: `AIRFLOW_SECRET_KEY`, `AIRFLOW_ADMIN_PASSWORD`. Kafka giữ dữ liệu ở volume `kafka-data`. Tác vụ chạy độc lập cho Modal: `python -m pipeline.legal documents/legal` (chỉ thư viện chuẩn). |

## Ánh xạ ca kiểm L01–L10 (phần B)

| Ca | Cách B chuẩn bị/kiểm |
|---|---|
| L01, L02 | `legal_eval.json` E01–E03 (hỏi theo điều và theo nghĩa) chặn chuyển alias nếu không đạt |
| L04 | Điều 105 có ở 45/2019 (thời giờ làm việc) và 10/2012 (giờ làm việc ban đêm); cả hai đều được phục vụ |
| L06 | bản 2012 `het_hieu_luc`, `effective_to=2021-01-01` |
| L07 | `NOTE-NOIBO-01` `min_role=analyst`; test `test_legal_viewer_cannot_see_internal_note` |
| L08 | `legal_test/` → `legal_vn_test`, tách khỏi `legal_vn` |
| L10 | nạp lại không trùng (point id = uuid5(doc_id)), rút đoạn → mất khỏi alias, rollback tái hiện (`test_legal_version_switch_withdraw_and_rollback`) |

## Đặt lại CDC

Nếu Kafka mất dữ liệu (topic tạo lại), bước bronze báo lỗi `high watermark < offset đã xử lý` thay
vì bỏ sót sự kiện. Cách xử lý trên môi trường thử: dừng scheduler, xóa `bronze/cdc`,
`quarantine/cdc`, `silver/*`, `state/contract.json` trong bucket `lake`, xóa connector
(`curl -X DELETE 127.0.0.1:28115/connectors/day28-postgres`) và slot `day28_slot`, chạy lại
`register-cdc` để snapshot lại, rồi bật scheduler.

## Giới hạn hiện tại

- Đã chạy thử trên Docker ngày 2026-12-15 (Postgres, Debezium/Kafka, Airflow, pipeline, Qdrant thật),
  nhưng với stack tạm: SeaweedFS thay MinIO (không kéo được image MinIO) và server embedding giả
  thay LiteLLM. Kết quả: `evidence/B-data/CP2-CP3-chay-thu-2026-12-15.md`. Còn thiếu một lượt
  chạy trên stack chung của nhóm với MinIO và alias `embed` thật. 24 test đơn vị đều qua;
  `docker compose config` hợp lệ khi ghép với A, C.
- Nguyên văn luật đã đối chiếu với Công báo nhưng chưa có người duyệt lại (xem bảng trên).
- Hoãn crawler diện rộng và OCR. Mỗi topic giả định 1 partition.
