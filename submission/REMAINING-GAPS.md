# Đối chiếu rubric và phần còn lại

Đánh giá dựa trên đặc tả chính thức tại revision `f76d319`, commit merge PR #18 `f2a6b28` và phép kiểm phát hành trên `b045deb`. Bảng là ước tính của nhóm theo bằng chứng đã chạy. Điểm cộng được tính riêng. [Rubric](../RUBRIC.md) · [Bộ ca chính thức](../tests/ACCEPTANCE.md) · [Bằng chứng phát hành](../evidence/final-hardening/SUMMARY.md)

| Tiêu chí | Tối đa | Đã kiểm chứng | Bằng chứng và giới hạn |
|---|---:|---:|---|
| A. Hạ tầng và khởi động | 10 | 10 | Dựng từ project chưa có container hay volume trong 370 giây, 22 dịch vụ healthy, CDC thoát 0 và Gold sẵn sàng. Chạy lại giữ nguyên số dòng và checksum CRM. |
| B. Dữ liệu và lakehouse | 22 | 22 | CP2–CP3 kiểm CDC snapshot, đồng bộ SQL, replay, delete, quarantine, phục hồi, lineage và Qdrant phân quyền. Bản phát hành xác nhận cập nhật CRM lên Gold theo lịch với nguồn thật. |
| C. Gateway, MCP và A2A | 16 | 16 | MCP ba dịch vụ, JWT hai lớp, đúng quyền, replay ghi ERP idempotent, embedding 384 chiều và A2A qua Research Agent thật. |
| D. Agent và an toàn | 20 | 19 | Kiểm tra HITL, viewer, prompt injection, restart có checkpoint, sandbox runc. Bộ biến thể repo đạt 10/10. Đề ẩn chính thức do giảng viên giữ. |
| E. Quan sát | 12 | 11 | Prometheus 10/10, Grafana 14/14 có mẫu, Langfuse ghi observation chat, LLM, công cụ và API kiểm trace. ScrapeDown đã báo lỗi và tự hồi phục. Còn thiếu xác minh ngưỡng lỗi Agent dưới tải. |
| F. Báo cáo và demo | 12 | 11 | Demo CRM tới Gold, Agent, HITL, ERP và trace đạt, có log thật theo revision và FinOps. Chi phí là số LiteLLM ghi nhận, chưa đối chiếu hóa đơn. |
| G. Cộng tác | 8 | 6 | Team có phân công, PR và dấu vết đóng góp theo module. Hai MSSV do chủ sở hữu bổ sung. Mức cân bằng review chính thức để người chấm xác nhận. |
| **Tổng trước bonus** | **100** | **95** | Ước tính kỹ thuật, chưa cộng bonus. |

Giới hạn riêng gồm W3C traceparent giữa Agent và LiteLLM, thử tải đồng thời, gVisor và inference Qwen local. Các mục này chưa ghi điểm bonus. Kết quả của đề kiểm tra ẩn chính thức chưa có.
