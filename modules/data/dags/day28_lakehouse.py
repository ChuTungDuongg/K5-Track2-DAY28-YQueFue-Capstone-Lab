"""DAG CDC mỗi phút: cdc_to_bronze (dừng sớm nếu không có sự kiện) -> bronze_to_silver
-> contract_check -> silver_to_gold -> publish."""

from __future__ import annotations

from datetime import datetime, timedelta

from airflow import DAG
from airflow.operators.python import PythonOperator, ShortCircuitOperator

from day28_common import call_step


def _bronze(run_id: str, **_):
    return bool(call_step("bronze", run_id).get("changed"))


def _step(step: str):
    def run(run_id: str, **_):
        call_step(step, run_id)
    return run


with DAG(
    dag_id="day28_lakehouse",
    description="CDC Debezium -> Bronze -> Silver -> contract -> Gold -> publish",
    schedule="* * * * *",
    start_date=datetime(2026, 12, 1),
    catchup=False,
    max_active_runs=1,
    default_args={"retries": 2, "retry_delay": timedelta(seconds=10),
                  "execution_timeout": timedelta(minutes=5)},
    tags=["day28", "B-data"],
) as dag:
    bronze = ShortCircuitOperator(task_id="cdc_to_bronze", python_callable=_bronze,
                                  op_kwargs={"run_id": "{{ run_id }}"})
    silver = PythonOperator(task_id="bronze_to_silver", python_callable=_step("silver"),
                            op_kwargs={"run_id": "{{ run_id }}"})
    contract = PythonOperator(task_id="contract_check", python_callable=_step("contract"),
                              op_kwargs={"run_id": "{{ run_id }}"})
    gold = PythonOperator(task_id="silver_to_gold", python_callable=_step("gold"),
                          op_kwargs={"run_id": "{{ run_id }}"})
    publish = PythonOperator(task_id="publish", python_callable=_step("publish"),
                             op_kwargs={"run_id": "{{ run_id }}"})
    bronze >> silver >> contract >> gold >> publish
