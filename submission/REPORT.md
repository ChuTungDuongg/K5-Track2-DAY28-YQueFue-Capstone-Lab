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

   Sandbox đạt 12/12 phép kiểm. Tích hợp MCP, Agent và Platform đạt 3/3 nhóm kiểm trên bảy dịch vụ thật; điểm nối Data/Gateway đạt 4/4. SQL khởi tạo đúng thứ tự, migration lặp lại giữ dữ liệu nguồn. Bộ kiểm liên module đạt 5 ca, bỏ qua 1 ca cần nhà cung cấp LLM; xác nhận embedding local 384 chiều, key riêng, JWT và kết nối qua gateway.

   Các phép kiểm chạy trong môi trường riêng, không gọi nhà cung cấp LLM và tự dọn tài nguyên sau khi hoàn tất, giữ nguyên các dịch vụ đang sử dụng.

   Bằng chứng gồm [hạ tầng](../evidence/cp1-core.txt), [sandbox](../evidence/cp5-sandbox.txt), [tích hợp Agent/MCP](../evidence/p4-local.txt), [tích hợp Data/Gateway](../evidence/platform-data.txt) và [kiểm thử liên module](../evidence/cp1-cp5-local.txt).

5. **Bằng chứng dữ liệu**

   Snapshot ban đầu có 200 khách hàng, 2.000 đơn hàng và 300 yêu cầu tín dụng. Doanh thu xác nhận của ba khách được đối chiếu giữa SQL nguồn, SQL trên Silver và Gold, cho kết quả trùng nhau. Chạy lại pipeline hai lần không làm tăng phiên bản Gold khi dữ liệu không đổi.

   Khi hạn mức vượt trần phân khúc, bước kiểm contract thất bại, các bước tính Gold và publish bị chặn. Bản Gold đã công bố được giữ nguyên và dòng vi phạm được cách ly. Sau khi sửa hạn mức, DAG chạy thành công; khi xóa khách ở nguồn, khách cũng biến mất khỏi Gold và bảng phục vụ. Scheduler tự công bố thay đổi và tăng phiên bản Gold theo lịch trong giới hạn hai phút. Lineage ghi nhận các bước thành công và thất bại.

6. **An toàn**

   Kiểm thử PostgreSQL xác nhận quyền truy cập cơ sở dữ liệu theo từng vai trò và quyền trên các bảng thử sau khi cấp quyền. MinIO từ chối truy cập ẩn danh, Qdrant từ chối yêu cầu thiếu hoặc sai khóa API. Khi tích hợp, viewer bị chặn đọc ERP và tạo yêu cầu tín dụng ở cả Agent và MCP. JWT sai hoặc hết hạn bị từ chối tại MCP. Thông tin Agent Card được đọc công khai, còn việc gửi tác vụ tới research-agent cần token.

   Pipeline dùng tài khoản MinIO riêng với quyền đọc/ghi bucket `lake`, bị chặn truy cập bucket `artifacts`. Tài khoản `cdc` có quyền replication để phục vụ CDC.

   Mỗi lượt chạy Python dùng container riêng, không mạng, không quyền root, hệ thống tệp chỉ đọc và bị chặn nâng quyền. Giới hạn mỗi lượt là 128 MiB RAM, 0,5 CPU, 64 tiến trình và khoảng 10 giây; kiểm thử đạt về cách ly, quá hạn, hết bộ nhớ, giới hạn đầu ra và cleanup. Runner có token bảo vệ nhưng vẫn có rủi ro do truy cập Docker socket; container chạy mã không nhận socket hoặc secret của dịch vụ.

7. **Quan sát**

   Sandbox thống kê số lượt chạy theo ba nhóm kết quả: thành công, lỗi và quá hạn. Kiểm thử xác nhận các chỉ số này đọc được khi dùng token hợp lệ, đồng thời từ chối yêu cầu thiếu hoặc sai token.

8. **Chi phí LLM**

9. **Lỗi thật đã gặp và cách sửa**

10. **Phạm vi chưa kiểm chứng**

    Các luồng chat dùng LLM, duyệt HITL, nhớ hội thoại sau restart và tổng hợp A2A chưa được kiểm chứng. Quan sát toàn hệ thống, vận hành đủ 22 dịch vụ, ba lượt nghiệm thu lab, bộ pháp luật L01–L10, tái lập từ máy sạch và demo SSH cũng chưa có kết quả kiểm chứng.

11. **Đóng góp từng thành viên**

    | Thành viên | MSSV | GitHub | Phạm vi phụ trách và đóng góp |
    |---|---|---|---|
    | Nguyễn Tuấn Dũng | Chờ bổ sung | [Ntd1411](https://github.com/Ntd1411) | A — MCP và tra cứu điều khoản. Ba MCP server, tìm theo câu hỏi hoặc mã đoạn, kiểm JWT và lọc quyền truy cập tài liệu. |
    | Đỗ Phương Nam | 2A202603621 | [donam02zx](https://github.com/donam02zx) | B — Dữ liệu pháp luật và lập chỉ mục. Chuẩn hóa nguồn và vị trí điều khoản, nạp Qdrant theo phiên bản. Phụ trách CDC và pipeline Bronze–Silver–Gold cho dữ liệu CRM/ERP. |
    | Vũ Dũng | Chờ bổ sung | [qdung2003](https://github.com/qdung2003) | C — Agent hỏi đáp và trích dẫn. Agent API, hội thoại và dẫn nguồn, luồng duyệt HITL, research-agent A2A và giao diện chat ban đầu. |
    | Chu Nguyễn Tùng Dương | 2A202604016 | [ChuTungDuongg](https://github.com/ChuTungDuongg) | D — AI Gateway và Models. LiteLLM, định tuyến MCP, khóa theo dịch vụ, embedding 384 chiều và kiểm thử tích hợp. Bổ sung giao diện React/NestJS với SSE và bộ đánh giá truy xuất dev/held-out. |
    | Hồ Anh Tú | 2A202603811 | [TuHoAnh](https://github.com/TuHoAnh) | E — Monitoring và quan sát hệ thống. Phụ trách thu metrics, dashboard Grafana, cảnh báo và truy vết phiên hỏi đáp bằng Langfuse. |
    | Nguyễn Đức Khương Lam | 2A202604020 | [RachalHys](https://github.com/RachalHys) | F — Platform, Modal Cloud và sandbox. Phụ trách Compose, hạ tầng lưu trữ, sandbox, CI, kiểm thử tích hợp và điều phối triển khai. |
