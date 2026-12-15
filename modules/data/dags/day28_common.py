"""Gọi API pipeline từ Airflow. 422 (vi phạm contract) -> AirflowFailException: KHÔNG retry."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

from airflow.exceptions import AirflowFailException

PIPELINE_URL = os.environ.get("PIPELINE_URL", "http://pipeline:28116").rstrip("/")


def call_step(step: str, run_id: str, corpus: str | None = None, timeout: int = 600) -> dict:
    body = {"airflow_run_id": run_id}
    if corpus:
        body["corpus"] = corpus
    req = urllib.request.Request(
        f"{PIPELINE_URL}/steps/{step}", data=json.dumps(body).encode(), method="POST",
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {os.environ['PIPELINE_TOKEN']}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            result = json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")[:2000]
        if exc.code in (401, 422):
            # Vi phạm contract / sai token: thử lại không giúp gì -> fail ngay, không retry.
            raise AirflowFailException(f"{step} HTTP {exc.code}: {detail}") from exc
        raise RuntimeError(f"{step} HTTP {exc.code}: {detail}") from exc
    print(json.dumps({k: v for k, v in result.items() if k != "evaluation"}, ensure_ascii=False))
    return result
