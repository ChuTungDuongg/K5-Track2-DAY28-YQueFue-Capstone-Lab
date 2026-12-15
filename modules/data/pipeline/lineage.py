"""Sự kiện OpenLineage RunEvent (START/COMPLETE/FAIL) ghi vào lineage/YYYYMMDD/*.json."""

from __future__ import annotations

import itertools
import uuid
from datetime import datetime, timezone
from typing import Any

from pipeline.storage import Lake

PRODUCER = "https://github.com/yquefue/day28/modules/data/pipeline"
SCHEMA_URL = "https://openlineage.io/spec/2-0-2/OpenLineage.json#/definitions/RunEvent"
NAMESPACE = "vin-day28"
# Đồng hồ Windows có thể trả cùng một thời điểm cho START và COMPLETE: thêm số thứ tự để
# tên file luôn tăng dần, recent_events sắp đúng thứ tự ghi.
_SEQ = itertools.count()


def _now() -> datetime:
    return datetime.now(timezone.utc)


class LineageRun:
    """Bao một bước: start() rồi complete()/fail(). runId xác định theo (airflow_run_id, step)."""

    def __init__(self, lake: Lake, step: str, airflow_run_id: str,
                 inputs: list[str], outputs: list[str]) -> None:
        self.lake = lake
        self.step = step
        self.airflow_run_id = airflow_run_id
        self.run_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{airflow_run_id}/{step}"))
        self.inputs = inputs
        self.outputs = outputs

    def _emit(self, event_type: str, output_rows: dict[str, int] | None = None,
              error: str | None = None) -> dict[str, Any]:
        now = _now()
        run_facets: dict[str, Any] = {
            "airflow": {"_producer": PRODUCER, "_schemaURL": SCHEMA_URL,
                        "airflow_run_id": self.airflow_run_id},
        }
        if error:
            run_facets["errorMessage"] = {"_producer": PRODUCER, "_schemaURL": SCHEMA_URL,
                                          "message": error[:2000], "programmingLanguage": "python"}
        outputs = []
        for name in self.outputs:
            ds: dict[str, Any] = {"namespace": "s3://lake", "name": name}
            if output_rows and name in output_rows:
                ds["outputFacets"] = {"outputStatistics": {
                    "_producer": PRODUCER, "_schemaURL": SCHEMA_URL, "rowCount": output_rows[name]}}
            outputs.append(ds)
        event = {
            "eventType": event_type,
            "eventTime": now.isoformat(),
            "producer": PRODUCER,
            "schemaURL": SCHEMA_URL,
            "run": {"runId": self.run_id, "facets": run_facets},
            "job": {"namespace": NAMESPACE, "name": f"pipeline.{self.step}"},
            "inputs": [{"namespace": "s3://lake", "name": n} for n in self.inputs],
            "outputs": outputs,
        }
        key = (f"lineage/{now:%Y%m%d}/{now:%H%M%S%f}-{next(_SEQ) % 1_000_000:06d}-{self.step}-{event_type}-"
               f"{self.run_id[:8]}.json")
        self.lake.write_json(key, event)
        return event

    def start(self) -> None:
        self._emit("START")

    def complete(self, output_rows: dict[str, int] | None = None) -> None:
        self._emit("COMPLETE", output_rows=output_rows)

    def fail(self, error: str) -> None:
        self._emit("FAIL", error=error)


def recent_events(lake: Lake, limit: int) -> list[dict[str, Any]]:
    """Sự kiện mới nhất trước. Quét ngày mới nhất trở về trước cho tới khi đủ limit."""
    days = sorted({k.split("/")[1] for k in lake.list_keys("lineage")}, reverse=True)
    events: list[dict[str, Any]] = []
    for day in days:
        for key in reversed(lake.list_keys(f"lineage/{day}")):
            ev = lake.read_json(key)
            if ev is not None:
                events.append(ev)
            if len(events) >= limit:
                return events
    return events
