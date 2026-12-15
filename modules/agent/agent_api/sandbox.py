from __future__ import annotations

from typing import Any

import httpx

from agent_api.config import settings


async def run_python(code: str) -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.post(
            f"{settings.sandbox_url.rstrip('/')}/run",
            json={"code": code},
            headers={"Authorization": f"Bearer {settings.sandbox_token}"},
        )
        resp.raise_for_status()
        return resp.json()


async def probe() -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=5.0) as client:
        resp = await client.get(
            f"{settings.sandbox_url.rstrip('/')}/probe",
            headers={"Authorization": f"Bearer {settings.sandbox_token}"},
        )
        resp.raise_for_status()
        return resp.json()
