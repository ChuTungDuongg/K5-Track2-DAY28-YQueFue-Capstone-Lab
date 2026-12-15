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
            raise RuntimeError(f"a2a http {resp.status_code}: {resp.text[:400]}")
        data = resp.json()
        if isinstance(data, dict) and data.get("error"):
            a2a_tasks_total.labels(outcome="error").inc()
            raise RuntimeError(str(data["error"]))
        a2a_tasks_total.labels(outcome="ok").inc()
        return data.get("result", data)
