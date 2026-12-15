"""Metric Prometheus bắt buộc (tên cố định theo API-SPEC) + vài metric bổ sung của B.

Nhãn chỉ có tập giá trị hữu hạn (step, outcome, corpus). Không dùng run_id/doc_id làm nhãn.
"""

from prometheus_client import Counter, Gauge, Histogram

STEPS_TOTAL = Counter(
    "day28_pipeline_steps_total", "Số lần chạy bước pipeline theo kết quả",
    ["step", "outcome"],  # outcome: ok | failed (vi phạm contract, 422) | error (lỗi kỹ thuật)
)
GOLD_VERSION = Gauge("day28_pipeline_gold_version", "Phiên bản Gold đã công bố")
PUBLISHED_SECONDS = Gauge("day28_pipeline_published_seconds", "Unix time lần công bố Gold gần nhất")
CDC_DELAY = Gauge("day28_pipeline_cdc_delay_seconds",
                  "Độ trễ từ thay đổi nguồn mới nhất đã xử lý tới lúc công bố")

STEP_SECONDS = Histogram("day28_pipeline_step_seconds", "Thời gian chạy từng bước", ["step"],
                         buckets=(0.1, 0.5, 1, 2, 5, 10, 30, 60, 120, 300))
CONTRACT_FAILURES = Counter("day28_pipeline_contract_failures_total",
                            "Số kiểm tra/bản ghi vi phạm contract", ["dataset"])
DOCS_INDEXED = Gauge("day28_docs_indexed_points", "Số điểm đang phục vụ trong Qdrant", ["corpus"])
DOCS_QUARANTINED = Gauge("day28_docs_quarantined", "Số đoạn bị cách ly ở lần chạy gần nhất", ["corpus"])
