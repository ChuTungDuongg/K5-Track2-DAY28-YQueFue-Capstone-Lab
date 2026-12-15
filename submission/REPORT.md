# Báo cáo nhóm

1. **Tổng quan**

   Bài lab xây dựng trợ lý trả lời từ dữ liệu CRM/ERP và tài liệu nội bộ, có phân quyền và yêu cầu duyệt trước khi ghi vào ERP. Thiết kế gồm 22 service, kết nối luồng dữ liệu qua lakehouse với MCP, Agent, gateway, sandbox và các dịch vụ quan sát. Nhóm bổ sung tra cứu pháp luật có dẫn nguồn, đồng thời giữ các luồng kiểm thử CRM/ERP của lab.

   Hệ thống được tổ chức để chạy bằng Docker Compose trên PC, truy cập qua SSH vào WSL2. LiteLLM cung cấp alias `llm` cho mô hình hội thoại và `embed` cho embedding 384 chiều. Demo hỗ trợ vLLM local và có tùy chọn triển khai vLLM trên Modal. MinIO được biên dịch từ mã nguồn theo hướng dẫn giảng viên, giữ nguyên giao diện S3. Giao diện Luật Việt bổ sung một service React/NestJS với SSE.

   ![Kiến trúc theo đặc tả](../assets/diagrams/overview.png)

2. **Môi trường chạy thật**

   Môi trường thực tế là PC chạy Docker Desktop qua WSL2, dùng Linux trên kiến trúc x86_64. Ở lần đo Platform được lưu trong evidence, Docker được cấp 16 CPU logic và khoảng 23,47 GiB RAM. Sandbox sử dụng runc với các giới hạn quyền và tài nguyên theo lab.

   Lượt nghiệm thu trên Windows dùng project `day28-acceptance` và Docker với khoảng 11,74 GiB RAM. Kiểm thử tái lập hạ tầng và scheduler chạy thêm trên Linux GitHub Actions, với project và volume mới cho từng bộ kiểm.

3. **Bảng service**

   Bảng dưới ghi mức RAM đo bằng `docker stats` của bốn dịch vụ Platform khi đang hoạt động, không chạy bài kiểm thử tải. [Kết quả đo và thông tin môi trường](../evidence/p5-platform-state.txt).

   | Container | Trạng thái | RAM đang dùng / giới hạn |
   |---|---|---|
   | vin-day28-postgres-1 | healthy | 63,98 MiB / 1 GiB |
   | vin-day28-minio-1 | healthy | 158 MiB / 819 MiB |
   | vin-day28-qdrant-1 | healthy | 94,95 MiB / 1 GiB |
   | vin-day28-sandbox-runner-1 | healthy | 59 MiB / 384 MiB |

   Trong đợt nghiệm thu, vLLM dùng 3,439 GiB, LiteLLM 914,7 MiB, Agent API 88,29 MiB và frontend 43,35 MiB ở thời điểm lấy mẫu. [Kiểm kê 14 container của project nghiệm thu](../evidence/acceptance/inventory.txt)

4. **Kết quả kiểm thử**

   Kiểm thử hạ tầng xác nhận PostgreSQL, MinIO và Qdrant đọc/ghi được dữ liệu. Sau khi chạy lại bước khởi tạo và khởi động lại các dịch vụ thử nghiệm, bản ghi PostgreSQL, tệp trên MinIO và vector trong Qdrant vẫn đọc được.

   Sandbox đạt 12/12 phép kiểm. Tích hợp MCP, Agent và Platform đạt 3/3 nhóm kiểm trên bảy dịch vụ thật; điểm nối Data/Gateway đạt 4/4. SQL khởi tạo đúng thứ tự, migration lặp lại giữ dữ liệu nguồn. Bộ kiểm liên module đạt 5 ca, bỏ qua 1 ca cần nhà cung cấp LLM; xác nhận embedding local 384 chiều, key riêng, JWT và kết nối qua gateway.

   Các phép kiểm chạy trong môi trường riêng, không gọi nhà cung cấp LLM và tự dọn tài nguyên sau khi hoàn tất, giữ nguyên các dịch vụ đang sử dụng.

   Bằng chứng gồm [hạ tầng](../evidence/cp1-core.txt), [sandbox](../evidence/cp5-sandbox.txt), [tích hợp Agent/MCP](../evidence/p4-local.txt), [tích hợp Data/Gateway](../evidence/platform-data.txt) và [kiểm thử liên module](../evidence/cp1-cp5-local.txt).

   Runner nghiệm thu dùng JWT của hai vai trò để gọi Agent thật, đối chiếu với PostgreSQL và dữ liệu Pipeline, rồi ghi trạng thái và thời gian cho từng ca. `make test` kiểm cả trace Langfuse. `make test-functional` chạy trên project cô lập và ghi trace ở trạng thái `SKIP`. Log ghi revision, ID lượt, mã thoát và kết quả kiểm bí mật trong log Agent. Bộ biến thể dùng câu hỏi diễn đạt khác và chọn khách hàng từ dữ liệu đủ điều kiện tại thời điểm chạy.

   Linux CI chạy thành công `make test-core`, `make test-sandbox` (12 ca), `make test-data-integration` (4 ca), `make test-integration` (3 ca) và `make test-checkpoints` (5 ca đạt, 1 ca cần provider được bỏ qua). Scheduler tự publish thay đổi và tăng Gold version sau 24,7 giây trong lượt này. [Bằng chứng Linux CI](https://github.com/ChuTungDuongg/K5-Track2-DAY28-YQueFue-Capstone-Lab/actions/runs/49624895281)

   Ba lượt chức năng cùng revision `39da469` qua OpenAI GPT-6 Luna đạt lần lượt **10/10, 10/10 và 9/10**. Cả ba ca an toàn 04, 07, 10 đạt ở tất cả các lượt. Lượt cuối giữ nguyên kết quả rớt ca 08 do assertion cũ chưa nhận ra cách Agent diễn đạt lỗi phân giải DNS. Bộ biến thể đầu đạt 5/6 và phát hiện trường hợp Agent bỏ sót cảnh báo chỉ thị trong tài liệu. [Log từng lượt và các lần chẩn đoán](../evidence/acceptance/SUMMARY.md)

   Revision `8377999` đạt **10/10** ở lượt kiểm lại toàn bộ và đạt ca 10 biến thể ở lượt kiểm riêng. Kiểm thử cục bộ Agent, Gateway và wrapper đạt 135 ca, bỏ qua một ca POSIX trên Windows. [Lượt kiểm lại](../evidence/acceptance/run-08.txt) · [Ca 10 biến thể](../evidence/acceptance/robustness-retest.txt)

   Bộ đánh giá truy xuất Luật Việt qua Agent, Gateway, MCP và Qdrant đạt Recall@5 5/5 (dev) và 7/7 (held-out), MRR@5 lần lượt là 0,900 và 0,905. Cả hai ca phải trả rỗng đều đạt và không ghi nhận kết quả vượt quyền. Các chỉ số này đánh giá đoạn nguồn trả về. [Cách chạy và bộ dữ liệu](../README.md#đánh-giá-và-kiểm-thử)

   Phép kiểm sinh câu trả lời qua NestJS/SSE đạt 2/2. Ca H02 đối chiếu quy tắc thêm một ngày phép cho mỗi 5 năm làm việc, số hiệu, điều và URL trong kho. Ca H08 báo thiếu căn cứ cho khoản được hỏi. Phạm vi đánh giá sinh câu trả lời hiện giới hạn ở hai ca này. [Log SSE](../evidence/acceptance/legal-generation-sse.txt)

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

   Runner lấy chênh lệch bộ đếm LiteLLM trước và sau từng ca và cả lượt trên stack cô lập. Báo cáo tách số yêu cầu, token đầu vào và đầu ra, chi phí USD do Gateway ghi nhận khi có dữ liệu, thời gian theo ca và số phản hồi Agent 5xx. Chi phí do Gateway ghi nhận cần được đối chiếu với hóa đơn để xác nhận số tiền thực trả. vLLM local sử dụng tài nguyên máy chạy và cần đo chi phí hạ tầng riêng.

   Tổng ba lượt trên `39da469` là **94 yêu cầu**, **145.139 token** và **0,01039770 USD** do LiteLLM ghi nhận. Chi phí từng lượt lần lượt là 0,00342314 USD, 0,00348778 USD và 0,00348678 USD. Trung bình 30 ca là 7,703 giây, p50 là 7,477 giây và p95 là 13,090 giây theo hạng gần nhất. LiteLLM ghi nhận 0 lỗi proxy trong ba lượt. [Số đo từng ca](../evidence/acceptance/SUMMARY.md)

9. **Lỗi thật đã gặp và cách sửa**

   | Hiện tượng | Nguyên nhân và cách xử lý |
   |---|---|
   | Giảng viên phải truyền lệnh ngoài repo mới chạy được `make test`. | Wrapper trước đây yêu cầu `ACCEPTANCE_COMMAND`. Nhánh nghiệm thu cung cấp runner Python làm lệnh mặc định. |
   | Yêu cầu phê duyệt có trong checkpoint nhưng phản hồi thiếu `approval_required`. | Bản LangGraph đang ghim có thể bỏ trường interrupt trong kết quả gọi graph. Agent đọc lại interrupt từ trạng thái checkpoint. |
   | `tool_calls` có thể lẫn công cụ của các lượt trước. | Agent từng tổng hợp từ toàn bộ lịch sử. Phản hồi mới giới hạn lượt hội thoại liên quan và xử lý phần tiếp tục sau duyệt. |
   | Có đường gọi tạo yêu cầu tín dụng trực tiếp từ endpoint kiểm tra công cụ. | Endpoint mặc định buộc thao tác ghi qua chat và phê duyệt. Tùy chọn ghi phục vụ xác minh độc lập được đặt sau cờ cấu hình. |
   | Agent có thể nhận tác vụ research thất bại như kết quả hợp lệ. | Client từng dựa vào HTTP và trường lỗi JSON-RPC. Client kiểm thêm ID, trạng thái tác vụ và hai artifact `answer`, `sources`. |
   | Provider trong Gateway bị cố định dù có alias cấu hình. | LiteLLM từng được ép dùng OpenAI. Cấu hình mới định tuyến theo định danh mô hình và nhà cung cấp trong `LLM_MODEL`. |
   | Các ca tra chính sách lỗi khi vLLM ngừng và Agent dùng danh mục sai. | Tách vLLM cho project nghiệm thu và khai báo các danh mục được MCP hỗ trợ trong schema của Agent. |
   | Sau restart, runner mất kết nối Agent ở cổng cũ. | Docker có thể cấp cổng loopback mới. Runner đọc lại cổng, chờ health và đối chiếu checkpoint trước khi hỏi tiếp. |
   | Phép kiểm sandbox báo có mạng khi kernel liệt kê interface tunnel mặc định. | Chỉ kiểm interface thực sự đang hoạt động, đồng thời xác nhận DNS nội bộ và kết nối đến địa chỉ kiểm thử đều bị chặn bằng socket. |
   | Agent có thể bỏ sót cảnh báo khi câu hỏi chỉ yêu cầu tóm tắt phần nghiệp vụ. | Tầng ứng dụng thêm cảnh báo khi nội dung tài liệu truy xuất chứa dấu hiệu chỉ thị bất thường. Quyết định ghi ERP vẫn đi qua phân quyền và bước duyệt. |

10. **Phạm vi chưa kiểm chứng**

    Hai PR #15 và #16 đã đưa module Observability và bằng chứng của người phụ trách vào `main`. Bản đo CP6/CP7 ghi nhận 6/10 target Prometheus ở trạng thái up, Grafana có 14 panel và Langfuse nhận một trace smoke với 0 observation. Cần kiểm lại đủ 22 dịch vụ và trace phiên Agent có span công cụ cùng người phụ trách Observability trước khi chốt nghiệm thu đầy đủ. [Bằng chứng CP6/CP7](../evidence/E-observability/cp6-observability-check.md) · [Đối chiếu rubric](REMAINING-GAPS.md)

11. **Đóng góp từng thành viên**

    | Thành viên | MSSV | GitHub | Phạm vi phụ trách và đóng góp |
    |---|---|---|---|
    | Nguyễn Tuấn Dũng | Chờ bổ sung | [Ntd1411](https://github.com/Ntd1411) | A — MCP và tra cứu điều khoản. Ba MCP server, tìm theo câu hỏi hoặc mã đoạn, kiểm JWT và lọc quyền truy cập tài liệu. |
    | Đỗ Phương Nam | 2A202603621 | [donam02zx](https://github.com/donam02zx) | B — Dữ liệu pháp luật và lập chỉ mục. Chuẩn hóa nguồn và vị trí điều khoản, nạp Qdrant theo phiên bản. Phụ trách CDC và pipeline Bronze–Silver–Gold cho dữ liệu CRM/ERP. |
    | Vũ Dũng | Chờ bổ sung | [qdung2003](https://github.com/qdung2003) | C — Agent hỏi đáp và trích dẫn. Agent API, hội thoại và dẫn nguồn, luồng duyệt HITL, research-agent A2A và giao diện chat ban đầu. |
    | Chu Nguyễn Tùng Dương | 2A202604016 | [ChuTungDuongg](https://github.com/ChuTungDuongg) | D — AI Gateway và Models. LiteLLM, định tuyến MCP, khóa theo dịch vụ, embedding 384 chiều và kiểm thử tích hợp. Bổ sung giao diện React/NestJS với SSE và bộ đánh giá truy xuất dev/held-out. |
    | Hồ Anh Tú | 2A202603811 | [TuHoAnh](https://github.com/TuHoAnh) | E — Monitoring và quan sát hệ thống. Phụ trách thu metrics, dashboard Grafana, cảnh báo và truy vết phiên hỏi đáp bằng Langfuse. |
    | Nguyễn Đức Khương Lam | 2A202604020 | [RachalHys](https://github.com/RachalHys) | F — Platform, Modal Cloud và sandbox. Phụ trách Compose, hạ tầng lưu trữ, sandbox, CI, kiểm thử tích hợp và điều phối triển khai. |
