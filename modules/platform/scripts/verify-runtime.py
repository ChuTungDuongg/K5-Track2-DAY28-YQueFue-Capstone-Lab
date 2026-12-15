"""Check authenticated readiness through the deployed services."""

import base64
import json
import re
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener


def compose(*args):
    return subprocess.check_output([*sys.argv[1:], *args], text=True, timeout=20).strip()


def endpoint(service, port):
    binding = compose("port", service, str(port))
    if not re.fullmatch(r"127\.0\.0\.1:\d+", binding):
        raise ValueError(f"{service}: expected a loopback binding")
    return "http://" + binding


opener = build_opener(ProxyHandler({}))


def get(base, path, authorization=None):
    headers = {"Authorization": authorization} if authorization else {}
    with opener.open(Request(base + path, headers=headers), timeout=5) as response:
        return json.load(response)


def main():
    pipeline = endpoint("pipeline", 28116)
    prometheus = endpoint("prometheus", 9090)
    langfuse = endpoint("langfuse-web", 3000)
    grafana = endpoint("grafana", 3000)
    token = compose("exec", "-T", "pipeline", "printenv", "PIPELINE_TOKEN")
    public, secret = compose("exec", "-T", "agent-api", "printenv",
                             "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY").splitlines()
    if not all((public, secret, token)):
        raise ValueError("missing credentials for deployment readiness")
    basic = "Basic " + base64.b64encode(f"{public}:{secret}".encode()).decode()
    expected = {"prometheus", "agent-api", "research-agent", "litellm", "mcp-data",
                "mcp-knowledge", "mcp-actions", "pipeline", "sandbox-runner", "qdrant"}
    deadline = time.monotonic() + 150
    while True:
        pending = []
        for name, base, path, auth in (
            ("Gold publication", pipeline, "/publication", f"Bearer {token}"),
            ("Grafana", grafana, "/api/health", None),
            ("Langfuse project", langfuse, "/api/public/projects", basic),
        ):
            try:
                response = get(base, path, auth)
                if (name == "Gold publication" and type(response.get("gold_version")) is not int
                        or name == "Grafana" and response.get("database") != "ok"
                        or name == "Langfuse project" and not response.get("data")):
                    pending.append(name)
            except (URLError, TimeoutError, ValueError):
                pending.append(name)
        try:
            targets = get(prometheus, "/api/v1/targets")["data"]["activeTargets"]
            up = {target["labels"]["job"] for target in targets if target["health"] == "up"}
            pending.extend(sorted(expected - up))
        except (URLError, TimeoutError, ValueError, KeyError):
            pending.append("Prometheus API")
        if not pending:
            print("Gold published; Grafana and authenticated Langfuse ready; Prometheus 10/10 UP")
            return
        if time.monotonic() >= deadline:
            raise ValueError("not ready: " + ", ".join(pending))
        time.sleep(5)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, subprocess.SubprocessError) as exc:
        # Failed subprocess details may include local configuration. Keep output bounded.
        detail = str(exc) if isinstance(exc, ValueError) else "Docker Compose query failed"
        raise SystemExit(f"Runtime verification failed: {detail}") from None
