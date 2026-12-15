"""DAG tài liệu mỗi 10 phút: với mỗi kho (chính sách lab `docs`, pháp luật `legal_vn`)
chạy docs_bronze -> docs_silver -> docs_contract -> docs_embed. Mọi bước idempotent:
không có thay đổi thì trả changed=false, không gọi embedding.

Kho thử nghiệm `legal_test` (tài liệu chỉ thị lạ, L08) KHÔNG có trong DAG: nạp thủ công
bằng lệnh trong README khi chạy ca kiểm thử."""

from __future__ import annotations

from datetime import datetime, timedelta

from airflow import DAG
from airflow.operators.python import PythonOperator

from day28_common import call_step

STEPS = ["docs_bronze", "docs_silver", "docs_contract", "docs_embed"]


def _make(step: str, corpus: str):
    def run(run_id: str, **_):
        call_step(step, run_id, corpus=corpus)
    return run


with DAG(
    dag_id="day28_documents",
    description="Tài liệu JSON -> Bronze -> Silver -> contract -> embed (LiteLLM) -> Qdrant",
    schedule="*/10 * * * *",
    start_date=datetime(2026, 12, 1),
    catchup=False,
    max_active_runs=1,
    default_args={"retries": 2, "retry_delay": timedelta(seconds=30),
                  "execution_timeout": timedelta(minutes=15)},
    tags=["day28", "B-data"],
) as dag:
    for corpus in ("policies", "legal"):
        previous = None
        for step in STEPS:
            task = PythonOperator(task_id=f"{corpus}__{step}", python_callable=_make(step, corpus),
                                  op_kwargs={"run_id": "{{ run_id }}"})
            if previous is not None:
                previous >> task
            previous = task
