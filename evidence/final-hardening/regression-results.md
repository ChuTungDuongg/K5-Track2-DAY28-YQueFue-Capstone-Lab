# Kiểm thử hồi quy và CI

Run GitHub Actions `49636798757` trên `origin/main` tại `f2a6b28` đã hoàn thành với cả hai job **success**. [GitHub Actions](https://github.com/ChuTungDuongg/K5-Track2-DAY28-YQueFue-Capstone-Lab/actions/runs/49636798757)

| Phép kiểm | Kết quả |
|---|---|
| `make test-core` | Đạt trên Linux CI |
| `make test-sandbox` | 12/12 trên Linux CI |
| `make test-data-integration` | 4/4 trong 105,53 giây |
| `make test-integration` | 3/3 trong 64,69 giây |
| `make test-checkpoints` | 5 đạt, 1 bỏ qua vì yêu cầu provider, trong 416,02 giây |

Run đỏ `49633143954` trên `3e29175` thất bại ở `test_cp3_scheduled_publication`. Fixture đã gọi lại job đăng ký CDC và `docker compose wait register-cdc` nhận mã thoát 1. PR #18 chuyển việc đăng ký sang một lần trước khi chạy scheduler và thêm retry hữu hạn cho lỗi Kafka Connect tạm thời. Run xanh trên `f2a6b28` xác nhận lịch tự cập nhật Gold sau 32,8 giây. [Run thất bại](https://github.com/ChuTungDuongg/K5-Track2-DAY28-YQueFue-Capstone-Lab/actions/runs/49633143954) · [Bản sửa](https://github.com/ChuTungDuongg/K5-Track2-DAY28-YQueFue-Capstone-Lab/pull/18)

Tại cây làm việc của bản phát hành, hai thay đổi sau `f2a6b28` nằm ở runner nghiệm thu và dashboard. Mã runtime các module được giữ nguyên. Kết quả kiểm cục bộ trên Windows gồm 132 bài Agent/Gateway/Observability đạt, 1 bài yêu cầu POSIX bỏ qua, 27 bài MCP đạt, 24 bài Data đạt và `npm run build` của frontend thoát 0. Ba lượt dùng provider được ghi riêng trong log nghiệm thu. [Kết quả theo revision](SUMMARY.md)
