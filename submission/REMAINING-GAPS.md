# Đối chiếu nghiệm thu Capstone

Mốc đánh giá ban đầu là `d414002` của nhóm và đặc tả chính thức
`f76d319af17f6efdf0cbc5b99dec22055831820b`. Đối chiếu theo
[rubric](../RUBRIC.md), [10 ca nghiệm thu](../tests/ACCEPTANCE.md) và
[hợp đồng tích hợp](../contracts/README.md).

PR #15 của người phụ trách Observability đã bổ sung fragment vào `main` tại
`441a534`. Nhánh nghiệm thu giữ nguyên mã module này. Cần xác minh đầy đủ
khả năng khởi động, thu metrics, SLO, dashboard và tương quan trace trên stack chuẩn.

| Phần | Hiện trạng tại mốc ban đầu | Kiểm tra của nhánh nghiệm thu |
|---|---|---|
| A · Hạ tầng | CP1 và CP5 đã kiểm riêng. Tại mốc ban đầu, `make up` và `make verify` thiếu fragment Observability. | Đã có lệnh dựng project với network, cổng và volume riêng. Cần kiểm lại cấp khóa, migration, seed, health và lần chạy đủ 22 service. |
| B · Data | Evidence CP2–CP3 xác nhận CDC snapshot, cập nhật và xóa, replay, contract, quarantine, Gold, lineage và truy xuất. | Kiểm tại bản tích hợp hiện tại, ưu tiên đối chiếu SQL độc lập và biến thể. |
| C · Gateway, MCP, A2A | Embedding 384 chiều, JWT và quyền MCP đã kiểm. A2A tổng hợp dùng provider và ngân sách thực tế còn thiếu evidence. | Chạy smoke Gateway và kiểm qua Agent. Giữ hạn mức trên từng khóa. |
| D · Agent và an toàn | Sandbox đã có kiểm thử. Chưa có runner chính thức, HITL và checkpoint qua restart chưa kiểm bằng provider tại mốc ban đầu. | Đã có runner 10 ca với kiểm tra an toàn ở ca 04, 07 và 10. Lượt chạy thật quyết định mức xác nhận của từng ca. |
| E · Quan sát | Chưa có fragment tại mốc ban đầu. | PR #15 thêm fragment. PR #16 ghi nhận baseline 6/10 target up, Grafana có 14 panel và một trace smoke với 0 observation. Các lượt functional-only ghi trace ở trạng thái `SKIP`. |
| F · Báo cáo | Có log checkpoint. Thiếu số liệu ba lượt chấm, chi phí và phân tích lỗi. | Bổ sung số đo từ lần chạy thực, phân biệt chi phí gateway ghi nhận và dữ liệu nhà cung cấp chưa có. |
| G · Cộng tác | Có nhánh theo vai và lịch sử merge. | Duy trì PR review, giữ thông tin thành viên hiện có. |

Khi ước tính điểm, đối chiếu từng hàng với mức điểm trong rubric và các log thực
chạy tại revision tương ứng. Mã đã triển khai có thể giúp tái lập kiểm thử, còn
điểm cho một tiêu chí thực nghiệm cần kết quả của lần chạy đó. Các lượt bỏ qua
trace, thử nghiệm gVisor hoặc thử tải chưa có số đo chưa đủ bằng chứng cho nhóm
tiêu chí tương ứng hoặc điểm cộng.

Kết quả từng lần chạy được ghi trong [báo cáo](REPORT.md) và thư mục `evidence/`.

## Ước tính theo rubric

Điểm dưới đây là ước tính của nhóm dựa trên bằng chứng đã chạy.

| Phần | Tối đa | Ban đầu | Sau nghiệm thu | Căn cứ |
|---|---:|---:|---:|---|
| A · Hạ tầng | 10 | 5 | 6 | Compose đủ 22 service theo cấu hình, kiểm Linux sạch cho các cụm chức năng. Còn lượt chạy đủ 22 service. |
| B · Data | 22 | 19 | 21 | Kiểm lại CDC, replay, đối soát SQL, contract, recovery, xóa, scheduler và Qdrant trên Linux. |
| C · Gateway, MCP, A2A | 16 | 11 | 15 | JWT và tra cứu qua Gateway, tổng hợp A2A với provider, thử hạn mức và ngân sách bằng khóa riêng. |
| D · Agent và an toàn | 20 | 7 | 18 | Nghiệm thu ba lượt chức năng trung bình 9,67/10, các ca an toàn đạt cả ba, có kiểm biến thể và sandbox thật. |
| E · Quan sát | 12 | 0 | 0 | Runtime, dashboard và trace phiên cần được xác minh với người phụ trách Observability. |
| F · Báo cáo và demo | 12 | 6 | 9 | Log theo revision và ca kiểm, FinOps, phân tích lỗi và tái lập. Demo có trace còn chờ xác minh. |
| G · Cộng tác | 8 | 7 | 7 | Duy trì nhánh và PR theo phân công, thông tin thành viên và lịch sử bàn giao. |
| **Tổng** | **100** | **55** | **76** | Điểm cộng để giảng viên xác nhận sau khi có phép đo tương ứng. |
