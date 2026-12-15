"""Runtime smoke check for Prometheus, Grafana, and Langfuse.

Run manually when the observability stack is up:
    python modules/observability/tests/smoke_runtime.py
"""

from __future__ import annotations

import base64
import json
import os
import sys
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone

PROM_URL = os.environ.get("PROMETHEUS_URL", "http://127.0.0.1:28106")
GRAFANA_URL = os.environ.get("GRAFANA_URL", "http://127.0.0.1:28105")
GRAFANA_USER = os.environ.get("GRAFANA_ADMIN_USER", "admin")
GRAFANA_PASS = os.environ.get("GRAFANA_ADMIN_PASSWORD", "admin")
LANGFUSE_URL = os.environ.get("LANGFUSE_URL", "http://127.0.0.1:28109")
LANGFUSE_PK = os.environ.get("LANGFUSE_PUBLIC_KEY", "pk-lf-day28-local")
LANGFUSE_SK = os.environ.get("LANGFUSE_SECRET_KEY", "sk-lf-day28-local")


def _get_json(url: str, headers: dict[str, str] | None = None) -> tuple[int, dict | list]:
    req = urllib.request.Request(url, headers=headers or {}, method="GET")
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def _post_json(
    url: str, payload: dict, headers: dict[str, str] | None = None
) -> tuple[int, str]:
    body = json.dumps(payload).encode("utf-8")
    merged_headers = {"Content-Type": "application/json", **(headers or {})}
    req = urllib.request.Request(url, data=body, headers=merged_headers, method="POST")
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.status, resp.read().decode("utf-8")


def _basic_auth(user: str, password: str) -> str:
    token = base64.b64encode(f"{user}:{password}".encode("utf-8")).decode("ascii")
    return f"Basic {token}"


def check_prometheus() -> None:
    status, targets_data = _get_json(f"{PROM_URL}/api/v1/targets")
    assert status == 200, f"Prometheus targets HTTP {status}"
    active = targets_data["data"]["activeTargets"]
    by_job = {t["labels"]["job"]: t["health"] for t in active}
    print(f"[Prometheus] Active jobs ({len(by_job)}): {by_job}")
    for required_up in ("prometheus", "qdrant"):
        assert by_job.get(required_up) == "up", f"Expected {required_up} up, got {by_job.get(required_up)}"

    status, rules_data = _get_json(f"{PROM_URL}/api/v1/rules")
    assert status == 200, f"Prometheus rules HTTP {status}"
    rule_names = {
        r["name"]
        for g in rules_data["data"]["groups"]
        for r in g["rules"]
    }
    expected_rules = {
        "day28:agent_availability_1h",
        "day28:agent_latency_p95_5m",
        "Availability",
        "Latency",
        "PipelineStalled",
        "PipelineErrors",
        "ScrapeDown",
    }
    missing = expected_rules - rule_names
    assert not missing, f"Missing Prometheus rules: {missing}"
    print(f"[Prometheus] Loaded all {len(expected_rules)} expected rules.")


def check_grafana() -> None:
    status, health = _get_json(f"{GRAFANA_URL}/api/health")
    assert status == 200 and health.get("database") == "ok", f"Grafana health failed: {health}"

    auth = {"Authorization": _basic_auth(GRAFANA_USER, GRAFANA_PASS)}
    status, ds = _get_json(f"{GRAFANA_URL}/api/datasources", headers=auth)
    assert status == 200 and any(d.get("type") == "prometheus" for d in ds), "Prometheus datasource missing"

    status, boards = _get_json(f"{GRAFANA_URL}/api/search?query=Day%2028", headers=auth)
    assert status == 200 and any(b.get("uid") == "day28-overview" for b in boards), "day28-overview dashboard missing"
    print("[Grafana] Health OK, Prometheus datasource & day28-overview dashboard present.")


def check_langfuse() -> None:
    status, health = _get_json(f"{LANGFUSE_URL}/api/public/health")
    assert status == 200, f"Langfuse health HTTP {status}: {health}"

    now = datetime.now(timezone.utc).isoformat()
    trace_id = str(uuid.uuid4())
    payload = {
        "batch": [
            {
                "id": str(uuid.uuid4()),
                "timestamp": now,
                "type": "trace-create",
                "body": {
                    "id": trace_id,
                    "name": "agent-chat",
                    "sessionId": "smoke-user:smoke-thread",
                    "userId": "smoke-user",
                    "metadata": {"source": "smoke_runtime"},
                },
            }
        ]
    }
    auth = {"Authorization": _basic_auth(LANGFUSE_PK, LANGFUSE_SK)}
    status, _ = _post_json(f"{LANGFUSE_URL}/api/public/ingestion", payload, headers=auth)
    assert status in (200, 207), f"Langfuse ingestion unexpected HTTP {status}"
    print(f"[Langfuse] Health OK, test trace ingested (HTTP {status}).")


def main() -> int:
    try:
        check_prometheus()
        check_grafana()
        check_langfuse()
    except (AssertionError, urllib.error.URLError, KeyError) as exc:
        print(f"SMOKE CHECK FAILED: {exc}", file=sys.stderr)
        return 1
    print("ALL OBSERVABILITY SMOKE CHECKS PASSED.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
