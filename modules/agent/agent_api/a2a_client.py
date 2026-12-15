from __future__ import annotations

from typing import Any

import httpx

from agent_api.config import settings
from agent_api.metrics import a2a_tasks_total


async def ask_research(question: str) -> dict[str, Any]:
    payload = {
        "jsonrpc": "2.0",
        "id": "1",
        "method": "message/send",
        "params": {
            "message": {
                "role": "user",
                "parts": [{"kind": "text", "text": question}],
            }
        },
    }
    async with httpx.AsyncClient(timeout=60.0) as client:
        resp = await client.post(
            settings.a2a_url.rstrip("/") + "/",
            json=payload,
            headers={
                "Authorization": f"Bearer {settings.a2a_token}",
                "Content-Type": "application/json",
            },
        )
        if resp.status_code >= 400:
            a2a_tasks_total.labels(outcome="error").inc()
            raise RuntimeError("a2a service unavailable")
        data = resp.json()
        result = data.get("result") if isinstance(data, dict) else None
        if (
            not isinstance(result, dict)
            or data.get("jsonrpc") != "2.0"
            or data.get("id") != payload["id"]
            or result.get("status") != "completed"
            or not isinstance(result.get("artifacts"), list)
            or not {"answer", "sources"} <= {
                artifact.get("name") for artifact in result["artifacts"]
                if isinstance(artifact, dict) and isinstance(artifact.get("name"), str)
            }
        ):
            a2a_tasks_total.labels(outcome="error").inc()
            raise RuntimeError("a2a service failed")
        a2a_tasks_total.labels(outcome="ok").inc()
        return result
