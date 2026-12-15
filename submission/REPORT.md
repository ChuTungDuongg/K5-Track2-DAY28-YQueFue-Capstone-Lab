# Báo cáo nhóm

1. **Tổng quan**

   Bài lab xây dựng trợ lý trả lời từ dữ liệu CRM/ERP và tài liệu nội bộ, có phân quyền và yêu cầu duyệt trước khi ghi vào ERP. Thiết kế gồm 22 service, kết nối luồng dữ liệu qua lakehouse với MCP, Agent, gateway, sandbox và các dịch vụ quan sát. Nhóm bổ sung tra cứu pháp luật có dẫn nguồn, đồng thời giữ các luồng kiểm thử CRM/ERP của lab.

   Hệ thống được tổ chức để chạy bằng Docker Compose trên PC, truy cập qua SSH vào WSL2. Thiết kế sử dụng OpenAI qua LiteLLM và embedding local 384 chiều, không triển khai tác vụ trên Modal Cloud. MinIO được biên dịch từ mã nguồn theo hướng dẫn giảng viên, giữ nguyên giao diện S3.

   ![Kiến trúc theo đặc tả](../assets/diagrams/overview.png)

2. **Môi trường chạy thật**

   Môi trường thực tế là PC chạy Docker Desktop qua WSL2, dùng Linux trên kiến trúc x86_64. Docker được cấp 16 CPU logic và khoảng 23,47 GiB RAM. Sandbox sử dụng runc với các giới hạn quyền và tài nguyên theo lab.

3. **Bảng service**

   Bảng dưới ghi mức RAM đo bằng `docker stats` của bốn dịch vụ Platform khi đang hoạt động, không chạy bài kiểm thử tải. [Kết quả đo và thông tin môi trường](../evidence/p5-platform-state.txt).

   | Container | Trạng thái | RAM đang dùng / giới hạn |
   |---|---|---|
   | vin-day28-postgres-1 | healthy | 63,98 MiB / 1 GiB |
   | vin-day28-minio-1 | healthy | 158 MiB / 819 MiB |
   | vin-day28-qdrant-1 | healthy | 94,95 MiB / 1 GiB |
   | vin-day28-sandbox-runner-1 | healthy | 59 MiB / 384 MiB |

4. **Kết quả kiểm thử**

   Kiểm thử hạ tầng xác nhận PostgreSQL, MinIO và Qdrant đọc/ghi được dữ liệu. Sau khi chạy lại bước khởi tạo và khởi động lại các dịch vụ thử nghiệm, bản ghi PostgreSQL, tệp trên MinIO và vector trong Qdrant vẫn đọc được.

   Sandbox đạt 12/12 phép kiểm về tính toán, xác thực, giới hạn tài nguyên và cách ly mã chạy. Tích hợp MCP, Agent và Platform đạt 3/3 nhóm kiểm trên bảy dịch vụ thật. Các nhóm kiểm bao gồm kết nối MCP, đăng nhập và phân quyền tại Agent, gọi Python qua sandbox, Agent Card và xác thực A2A.

   Kiểm thử điểm nối Data và Gateway đạt 4/4. SQL khởi tạo chạy đúng thứ tự, migration lặp lại giữ dữ liệu đã sửa và từ chối seed trên nguồn có dữ liệu. Pipeline đọc/ghi JSON và Delta được trên MinIO bằng tài khoản riêng. Khóa truy cập do gateway cấp được truyền đúng cho pipeline; phép kiểm này không gọi mô hình hoặc nhà cung cấp LLM.

   Kiểm thử chạy trong môi trường riêng và tự dọn tài nguyên sau khi hoàn tất, giữ nguyên các dịch vụ đang sử dụng.

   Bằng chứng gồm [hạ tầng](../evidence/cp1-core.txt), [sandbox](../evidence/cp5-sandbox.txt), [tích hợp Agent/MCP](../evidence/p4-local.txt) và [tích hợp Data/Gateway](../evidence/platform-data.txt).

5. **Bằng chứng dữ liệu**

6. **An toàn**

   Kiểm thử PostgreSQL xác nhận quyền truy cập cơ sở dữ liệu theo từng vai trò và quyền trên các bảng thử sau khi cấp quyền. MinIO từ chối truy cập ẩn danh, Qdrant từ chối yêu cầu thiếu hoặc sai khóa API. Khi tích hợp, viewer bị chặn đọc ERP và tạo yêu cầu tín dụng ở cả Agent và MCP. JWT sai hoặc hết hạn bị từ chối tại MCP. Thông tin Agent Card được đọc công khai, còn việc gửi tác vụ tới research-agent cần token.

   Pipeline dùng tài khoản MinIO riêng với quyền đọc/ghi bucket `lake`, bị chặn truy cập bucket `artifacts`. Tài khoản `cdc` có quyền replication để phục vụ CDC.

   Mỗi lượt chạy Python dùng container riêng, không có mạng, chạy bằng tài khoản không có quyền root và dùng hệ thống tệp chỉ đọc. Các quyền bổ sung và khả năng nâng quyền bị vô hiệu hóa. Mỗi lượt được giới hạn ở 128 MiB RAM, 0,5 CPU, 64 tiến trình trong khoảng 10 giây. Kiểm thử xác nhận mã không truy cập được mạng hoặc ghi vào vùng chỉ đọc, đồng thời kiểm tra quá hạn, hết bộ nhớ, giới hạn đầu ra và xóa container sau khi chạy. Runner được bảo vệ bằng token nhưng vẫn có rủi ro bảo mật do truy cập Docker socket để tạo container. Container chạy mã không nhận socket hoặc thông tin xác thực của dịch vụ.

7. **Quan sát**

   Sandbox thống kê số lượt chạy theo ba nhóm kết quả: thành công, lỗi và quá hạn. Kiểm thử xác nhận các chỉ số này đọc được khi dùng token hợp lệ, đồng thời từ chối yêu cầu thiếu hoặc sai token.

8. **Chi phí LLM**

9. **Lỗi thật đã gặp và cách sửa**

10. **Phạm vi chưa kiểm chứng**

    Phạm vi chưa kiểm chứng gồm các luồng nghiệp vụ qua dữ liệu, gateway và Agent, cùng phân quyền và quan sát toàn hệ thống. Khả năng vận hành đủ 22 dịch vụ, ba lượt nghiệm thu lab, bộ pháp luật L01–L10, tái lập từ máy sạch và demo SSH chưa có kết quả kiểm chứng.

11. **Đóng góp từng thành viên**

    | Thành viên | Phạm vi phụ trách | Đóng góp |
    |---|---|---|
    | Nguyễn Tuấn Dũng | MCP | Ba MCP server và kiểm thử module |
    | Đỗ Phương Nam | Data | |
    | Vũ Dũng | Agent | Agent API, khung HITL, research-agent và giao diện chat |
    | Dương | Gateway/Models | |
    | Hồ Anh Tú | Observability | |
    | Nguyễn Đức Khương Lam | Platform | Cấu hình vận hành chung, hạ tầng lưu trữ, sandbox, kiểm thử tự động và tích hợp |
