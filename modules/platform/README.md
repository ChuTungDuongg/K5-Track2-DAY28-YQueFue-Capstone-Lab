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
