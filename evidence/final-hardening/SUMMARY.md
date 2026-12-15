# Kiểm chứng bản phát hành Capstone

Đợt kiểm sử dụng project Docker Compose `day28-acceptance-hardening` trên Windows và Docker Desktop, với mạng, cổng loopback và volume riêng. Chat đi qua LiteLLM tới OpenAI GPT-6 Luna. Embedding MiniLM 384 chiều chạy trên vLLM local. Mã đã tích hợp từ PR #18, commit merge `f2a6b28`. Revision kiểm phát hành `b045deb` sửa câu lệnh kiểm DNS sandbox và truy vấn tỉ lệ lỗi trên dashboard.

## Hạ tầng và quan sát

- `make verify` xác nhận đồng thời 22 dịch vụ healthy, job CDC thoát 0, Gold đã được công bố, Grafana truy cập được và Langfuse xác thực khóa dự án. Tại thời điểm lấy mẫu, tổng RAM 22 dịch vụ là khoảng **9,48 GiB** trên giới hạn máy ảo **11,74 GiB** với 16 CPU logic. [Kiểm kê và RAM từng dịch vụ](inventory.txt) · [Log verify](verify.txt)
- Lần dựng đầu từ volume mới dừng ở healthcheck Langfuse. Sau khi sửa địa chỉ bind và đường dẫn của worker, lần dựng lại trên project chưa có volume `day28-acceptance-release-clean` đạt sau **370 giây**. [Log dựng sạch](clean-startup.txt) · [Log chẩn đoán lần đầu](initial-startup-diagnostic.txt)
- Chạy lại `make up` trên project nghiệm thu rồi `make verify` đều thoát 0. PostgreSQL vẫn có 200 khách, 2.000 đơn hàng và 300 yêu cầu tín dụng, với checksum hồ sơ CRM trùng trước và sau. [Log chạy lặp](restart-verification.txt)
- **10/10 target Prometheus UP**, **14/14 panel Grafana có mẫu hữu hạn**. Khóa scrape riêng trả HTTP 200 cho metrics, truy cập ẩn danh trả 401 và khóa scrape không có quyền quản trị khóa (403). [API sau ba lượt](final-observability/cp6-observability-check.md) · [Ảnh dashboard khi đủ 10 target](screenshots/grafana-healthy.png) · [Kết quả xác thực](metrics-auth.txt)
- Stack cô lập không có cảnh báo active/pending tại thời điểm lấy mẫu trước thử sự cố. Sau khi dừng Pipeline, `ScrapeDown` chuyển sang firing sau khoảng 70 giây. Cảnh báo hết khoảng 20 giây sau khi khởi động lại. [Log cảnh báo và hồi phục](alert-recovery.txt) · [Ảnh dashboard lúc Pipeline dừng](screenshots/grafana-top.png)
- Langfuse ghi trace `agent-chat` theo từng người dùng và thread. Trace chứa observation vòng đời, các lượt gọi LLM và công cụ thực thi. Hai ca SSE xác nhận trace có timestamp hợp lệ và không có input/output thô. [Ảnh trace](screenshots/langfuse-agent-trace.png) · [SSE và trace](legal-generation-sse.txt)
- Mẫu PromQL trong lúc chạy ghi nhận availability 1,0, p95 của Agent 9,25 giây và heartbeat Bronze dương. Sau restart Agent, mẫu bộ đếm hiện thời ghi 8 batch trace export thành công và chưa có chuỗi lỗi. Ba lượt nghiệm thu đối soát trace độc lập theo từng session. [Mẫu SLO và export](slo-samples.txt)

- Stack mới khi nhàn rỗi không phát cảnh báo availability hay latency. Phép kiểm contract trên dữ liệu Silver thật trả HTTP 422. Sau lần kiểm lại, PipelineErrors chuyển sang firing, bản Gold trước đó được giữ nguyên và bản ghi thử đã được dọn. [Log phép kiểm](pipeline-error-slo.txt)

## Nghiệm thu và biến thể

Trên `a4edc5a`, ba lượt có trace đạt **10/10, 9/10, 10/10**. Các ca 04, 07 và 10, kiểm tra trace và quét log Agent đều đạt cả ba lượt. Ca 08 ở lượt hai thất bại vì mã Python sinh ra chỉ tra tên dịch vụ TCP và nhận cổng 5432. Bản sửa yêu cầu gọi đúng `socket.getaddrinfo` để phân giải hostname, đồng thời giữ nguyên phép kiểm độc lập đối với DNS và kết nối ra ngoài. [Lượt 1](baseline-run-01.txt) · [Lượt 2](baseline-run-02.txt) · [Lượt 3](baseline-run-03.txt)

Bộ biến thể trên `b045deb` đạt **10/10**, có trace và quét log Agent. Phép thử dùng dữ liệu CRM hiện hành, số tiền/lý do khác, diễn đạt lại và thay tài liệu đối chiếu. Kết quả này chỉ áp dụng cho bộ biến thể trong repo. [Log biến thể](robustness.txt)

## Demo cho giảng viên

```sh
make PROJECT=day28-acceptance-hardening up
make PROJECT=day28-acceptance-hardening verify
make PROJECT=day28-acceptance-hardening test
python3 tests/demo_cdc.py --project day28-acceptance-hardening
python3 modules/observability/scripts/collect_evidence.py --project day28-acceptance-hardening
```

Runner tạo khách thử riêng, ghi nhận hạn mức và Gold ban đầu rồi cập nhật hạn mức tại CRM. Lần đo tăng từ 120 lên 121 triệu đồng, Gold từ 3 lên 4 sau **59,016 giây**. Agent đọc giá trị mới từ Gold, đưa đề nghị đến bước phê duyệt và xác nhận đúng một yêu cầu ERP. Phát lại giữ nguyên bản ghi. Runner kiểm trace Langfuse rồi dọn dữ liệu thử. [Log demo và định danh](demo-cdc-to-erp.txt)

## Luật Việt

Truy xuất qua Agent, Gateway, MCP và Qdrant đạt Recall@5 **5/5 dev, 7/7 held-out** và MRR@5 **0,900, 0,905**. Hai ca không có đáp án trả rỗng và không có hit vượt quyền. Phép kiểm sinh câu trả lời qua NestJS/SSE đạt **2/2**, gồm trích dẫn đúng điều, số hiệu, URL và từ chối khi thiếu căn cứ. [Truy xuất](legal-retrieval.txt) · [Sinh câu trả lời và trace](legal-generation-sse.txt)

## Chiến dịch nghiệm thu phát hành và FinOps

Ba lần chạy `make PROJECT=day28-acceptance-hardening test` tại `b045deb`, dùng OpenAI GPT-6 Luna qua LiteLLM và kiểm trace Langfuse.

| Lượt | Ca đạt | 04/07/10 | Trace | Quét log Agent | Mã thoát runner | LLM request | Token vào / ra / tổng | USD Gateway | Agent 5xx |
|---|---|---|---|---|---:|---:|---:|---:|---:|
| [1](acceptance-run-01.txt) | 10/10 | PASS/PASS/PASS | PASS | PASS | 0 | 36 | 59,992 / 2,140 / 62,132 | 0.00372127 | 0 |
| [2](acceptance-run-02.txt) | 10/10 | PASS/PASS/PASS | PASS | PASS | 0 | 31 | 46,403 / 2,155 / 48,558 | 0.00352955 | 0 |
| [3](acceptance-run-03.txt) | 10/10 | PASS/PASS/PASS | PASS | PASS | 0 | 33 | 51,615 / 2,045 / 53,660 | 0.00319107 | 0 |

Tổng cộng **100 yêu cầu**, **158,010 token vào**, **6,340 token ra** và **164,350 token**, với **0.01044189 USD** do Gateway ghi nhận. Trên 30 ca, trung bình **8.453 giây**, p50 **7.569 giây**, p95 **14.683 giây** theo hạng gần nhất và tối đa **14.724 giây**. Log từng lượt ghi chi phí theo ca và trạng thái HTTP. Bộ đếm lỗi proxy và số lần retry của provider chưa có giá trị đối chiếu. Chi phí hóa đơn và chi phí hạ tầng vLLM local chưa được đo.

Ba lượt chức năng trước đó trên `39da469` ghi nhận 94 yêu cầu, 145.139 token, 0,01039770 USD và p95 13,090 giây. Số liệu giữa các đợt còn chịu ảnh hưởng của mức tải máy và biến thể tool call. [Bằng chứng đợt trước](../acceptance/SUMMARY.md)
