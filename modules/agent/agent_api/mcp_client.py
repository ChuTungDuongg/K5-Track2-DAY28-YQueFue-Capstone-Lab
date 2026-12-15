from __future__ import annotations

import json
import uuid
from typing import Any

import httpx

from agent_api.config import settings

SERVERS = {
    "describe_dataset": "data",
    "read_crm": "data",
    "read_erp": "data",
    "query_gold": "data",
    "get_lineage": "data",
    "search_documents": "knowledge",
    "get_document": "knowledge",
    "create_credit_request": "actions",
}


def _url(kind: str) -> str:
    return {
        "data": settings.mcp_data_url,
        "knowledge": settings.mcp_knowledge_url,
        "actions": settings.mcp_actions_url,
    }[kind]


def _parse_sse_or_json(text: str) -> Any:
    text = text.strip()
    if not text:
        return None
    if text.startswith("{") or text.startswith("["):
        return json.loads(text)
    data_lines = []
    for line in text.splitlines():
        if line.startswith("data:"):
            data_lines.append(line[5:].strip())
    if data_lines:
        return json.loads(data_lines[-1])
    return json.loads(text)


async def mcp_call(tool: str, args: dict[str, Any], user_jwt: str) -> Any:
    kind = SERVERS.get(tool)
    if kind is None:
        raise ValueError(f"unknown mcp tool {tool}")
    url = _url(kind)
    req_id = str(uuid.uuid4())
    payload = {
        "jsonrpc": "2.0",
        "id": req_id,
        "method": "tools/call",
        "params": {"name": tool, "arguments": args or {}},
    }
    headers = {
        "Authorization": f"Bearer {user_jwt}",
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(url, json=payload, headers=headers)
        body = _parse_sse_or_json(resp.text) if resp.text else {}
        if resp.status_code == 403:
            raise PermissionError(str(body) or "forbidden")
        if resp.status_code >= 400:
            raise RuntimeError(f"mcp {tool} http {resp.status_code}: {resp.text[:500]}")
        if isinstance(body, dict) and body.get("error"):
            err = body["error"]
            msg = err.get("message") if isinstance(err, dict) else str(err)
            raise RuntimeError(msg)
        if isinstance(body, dict) and "result" in body:
            result = body["result"]
            if isinstance(result, dict) and "content" in result:
                parts = result["content"]
                texts = []
                for part in parts if isinstance(parts, list) else []:
                    if isinstance(part, dict) and part.get("text"):
                        texts.append(part["text"])
                if texts:
                    return "\n".join(texts)
            return result
        return body
