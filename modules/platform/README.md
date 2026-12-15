# Platform

Chạy từ root bằng Python 3.11+, Make và Docker Compose v2 trở lên. Xem
[điểm tích hợp và phần chờ xác nhận](../../contracts/README.md).

```sh
make init-env
make config
python3 -m unittest discover -s modules/platform/tests
```

`init-env` sinh 16 byte ngẫu nhiên cho mỗi secret nội bộ thiếu hoặc trống.
Script dùng Compose để kiểm tra nội suy trước khi ghi. Khi trùng tên hoặc
giá trị trong file hay shell ngắn hơn 24 ký tự, sửa biến được báo rồi chạy lại.
Không xóa `.env` để tạo lại vì các dịch vụ có thể đang dùng mật khẩu cũ.

`.llm.env` được tạo trống nếu thiếu. D xác nhận tên biến khóa nhà cung cấp.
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

Dừng riêng ba dịch vụ và giữ các volume:

```sh
docker compose -p vin-day28 -f compose.yaml -f modules/platform/compose.yaml stop postgres minio qdrant
```
