# Platform

Chạy từ root bằng Python 3.11+, Make và Docker Compose v2 trở lên. Xem
[điểm tích hợp và phần chờ xác nhận](../../contracts/README.md).

```sh
make init-env
make config
python3 -m unittest discover -s modules/platform/tests -p test_init_env.py
```

`init-env` sinh 16 byte ngẫu nhiên cho mỗi secret nội bộ thiếu hoặc trống.
Script dùng Compose để kiểm tra nội suy trước khi ghi. Khi trùng tên hoặc
giá trị trong file hay shell ngắn hơn 24 ký tự, sửa biến được báo rồi chạy lại.
Không xóa `.env` để tạo lại vì các dịch vụ có thể đang dùng mật khẩu cũ.

`.llm.env` được tạo trống nếu thiếu. Điền `LLM_API_KEY` và `LLM_MODEL`
theo cấu hình gateway của D; chỉ LiteLLM đọc file này.
Test dùng thư mục tạm riêng. Không chia sẻ file môi trường hoặc log chứa khóa.

Khi có đủ sáu module, dùng `make config-all` để kiểm cấu hình ghép.
Các lệnh trên không khởi động container.

## P1 · Hạ tầng dùng chung

Chạy `make core-up` từ root để dựng ba dịch vụ của nhóm. Lần đầu cần
Internet để build MinIO. Lệnh chờ dịch vụ sẵn sàng và tạo các bucket
còn thiếu. Chạy lại vẫn giữ dữ liệu.

**Kiểm thử độc lập** bằng `make test-core` (Bash, curl, jq và Compose hỗ trợ
`!override`). Không cần chạy `make core-up` trước. Bài kiểm tra tự tạo project
`p1-…` với secret, volume và cổng loopback riêng rồi dọn khi kết thúc.
Chỉ ba container thử nghiệm được restart.

- Postgres kiểm tra đăng nhập, quyền từng role trên 5 DB và quyền bảng
  sau hai lần áp dụng `grants.sql` trên schema mẫu.
- MinIO kiểm tra ba bucket và truy cập ẩn danh. Qdrant kiểm tra thiếu và sai key.
- Sau khi khởi tạo lại và restart, đọc lại bản ghi, object và điểm thử 384 chiều.
  Vector thử do script tạo, phần kiểm tra model do D phụ trách.

| Dịch vụ | Địa chỉ trong core-net | Cổng host tại 127.0.0.1 | Volume |
|---|---|---|---|
| Postgres | `postgres:5432` | Không mở | `pg-data` |
| MinIO | `minio:9000` (S3), `minio:9001` (console) | 28103, 28104 | `minio-data` |
| Qdrant | `qdrant:6333` | 28107 | `qdrant-data` |

MinIO và mc dùng hai tag ghim trong [Dockerfile](minio/Dockerfile).
Bản build bằng Go hiển thị `DEVELOPMENT.GOGET`. Phiên bản module thực tế
được ghi trong [kết quả kiểm tra](../../evidence/cp1-core.txt).

Postgres chỉ chạy `init.sql` khi volume trống. Sau khi B tạo bảng CRM,
ERP và serving, chạy lệnh sau để cấp quyền. Chạy lại khi B tạo thêm bảng serving.

```sh
docker compose -p vin-day28 -f compose.yaml -f modules/platform/compose.yaml \
  exec -T postgres psql -U postgres -d capstone -v ON_ERROR_STOP=1 \
  < modules/platform/postgres/grants.sql
```

Fragment Data mount ba file SQL của B sau `00-platform.sql` tạo DB/role
của F: `10-schema.sql`, `20-seed.sql`, `30-grants.sql`. `core-up` ghép
fragment Data khi đã có source, core độc lập vẫn chạy khi chưa có Data.

Trên volume hiện có, dùng `make bootstrap-data` để áp schema, publication
và quyền; lệnh không chạy lại seed. Seed của B cập nhật lại CRM/ERP nên chỉ
dùng `bash modules/platform/scripts/bootstrap-data.sh modules/data/sql seed`
khi ba bảng nguồn đang trống. Không xóa volume để nạp lại dữ liệu.

Airflow và scheduler dùng chung `AIRFLOW_SECRET_KEY`; tài khoản web dùng
`AIRFLOW_ADMIN_PASSWORD`. `init-env` bổ sung các biến thiếu, giữ giá trị đã có.
Pipeline dùng `PIPELINE_S3_ACCESS_KEY`/`PIPELINE_S3_SECRET_KEY`, chỉ có quyền
đọc/ghi bucket `lake`. Các bucket `artifacts` và `langfuse` không được cấp
cho tài khoản này. Không truyền root MinIO cho pipeline.

Dừng riêng ba dịch vụ và giữ các volume:

```sh
docker compose -p vin-day28 -f compose.yaml -f modules/platform/compose.yaml stop postgres minio qdrant
```

## P2 · Sandbox

```sh
make sandbox-up
make test-sandbox
```

Runner nội bộ tại `http://sandbox-runner:8000`, không publish cổng host.
`/run`, `/probe` và `/metrics` dùng bearer `SANDBOX_TOKEN`, `/health` công khai.
C dùng token trong adapter, E cấu hình bearer token khi scrape.

Runner chạy FastAPI và Docker SDK. Mỗi lượt tạo container Python riêng,
image ghim digest, user 65534, không mạng, filesystem chỉ đọc, bỏ capabilities
và bật `no-new-privileges`. Giới hạn 128 MiB RAM/swap, 0,5 CPU, 64 PID,
tmpfs 16 MiB noexec, timeout 10 giây. Đầu ra giữ tối đa 4.000 ký tự stdout
và 2.000 ký tự stderr. `/probe` chạy container thật và trả kernel, runtime.
Runtime dùng runsc nếu Docker đã có, còn lại dùng runc.

Runner mount Docker socket để tạo container. Đây là rủi ro của cách làm lab
đơn người dùng. Container chạy mã không nhận socket, secret hoặc volume host.
Người gọi chỉ được gửi code, không chọn image hoặc cấu hình container.

`make test-sandbox` dùng uv và Python 3.12, tự tạo project Docker, cổng và
file môi trường và token riêng, không cần .env sẵn có. Suite kiểm bảo mật, tính toán, timeout, OOM, cấu hình container,
cleanup và adapter nguyên bản của C. Source C được đọc từ workspace nếu có,
hoặc từ `origin/main`. Cần `git fetch origin` trước khi kiểm tích hợp.
Tài nguyên thử được dọn sau suite, dịch vụ P1 đang chạy giữ nguyên.

## Điều phối toàn hệ thống

Các lệnh lab đã có đầu vào để nối lệnh module thực tế. Trước khi chạy toàn
stack, cần đủ sáu fragment và các lệnh do chủ module cung cấp.

| Biến truyền cho Make | Người bàn giao | Công việc |
|---|---|---|
| `MODELS_COMMAND` | D | Tải model/revision embedding vào models, chạy lại an toàn |
| `BOOTSTRAP_COMMAND` | B, D phối hợp F | Migration, seed, publication và virtual key, chạy lại an toàn |
| `VERIFY_COMMAND` | A–E | Kiểm CP1–CP6 theo phạm vi từng module |
| `ACCEPTANCE_COMMAND` | Các chủ module, F ghép | Assertions của 10 ca lab, lỗi trả exit code khác 0 |

Khi source D đã có, mặc định `make models` gọi `scripts/models.py` của D.
Bootstrap gọi migration của F và `scripts/provision.py --metrics` của D.
Pipeline đọc `LITELLM_PIPELINE_KEY` do D cấp. Các virtual key chỉ được
provisioner tạo, không sinh ngẫu nhiên bằng `init-env`.

Đây là biến đầu vào của Makefile F, không buộc module khác đổi cách tổ chức.
F nối lệnh đã bàn giao, không viết lại logic Data hoặc Gateway.

- `make models` gọi lệnh tải model của D.
- `make up` kiểm đủ cấu hình, tải model và image Python, build, chờ nhóm
  core/model/gateway, bootstrap rồi khởi động các service còn lại.
  Job register-cdc được chờ riêng theo exit code 0.
- `make status` xem cả service đang chạy và đã dừng.
- `make verify` kiểm 22 service healthy và register-cdc thoát 0, rồi chạy
  phép kiểm các chặng của chủ module.
- `make test` gọi bộ assertions, lưu thời gian và exit code trong
  `evidence/test-lab-*.txt`. Không đặt secret trong câu lệnh hoặc đầu ra test.
- `make stop` dừng service, giữ volume.

Các lệnh thiếu fragment hoặc lệnh module sẽ báo dependency. Chưa có bằng
chứng chạy toàn stack hoặc 10 ca lab. Các điểm cần phối hợp được ghi tại
[contracts](../../contracts/README.md). CI kiểm env, Compose và sandbox trên
Docker riêng, không gọi dịch vụ trên máy tích hợp.

## P4 · Tích hợp local và bàn giao

Chạy `make test-integration` để kiểm A/C/F trên Docker riêng.
Bộ lab dùng `make test`, bộ pháp luật dùng `make test-legal` với
`LEGAL_COMMAND` do các chủ module bàn giao.
Xem [hướng dẫn tích hợp và demo SSH](integration/README.md).

`make test-data-integration` kiểm SQL, migration, quyền MinIO với thư viện
storage nguyên bản của B và việc cấp key bằng gateway D trên project riêng.
Test lấy Data từ `origin/main`, chỉ lấy module Gateway/Models từ
`origin/feat/gateway-models`; không mang theo các sửa đổi A/C trên branch D.
Lệnh cần cổng 28108 trống cho provisioner của D. Không gọi provider hoặc model,
không thay thế nghiệm thu CDC, Gold hay truy vấn pháp luật.
