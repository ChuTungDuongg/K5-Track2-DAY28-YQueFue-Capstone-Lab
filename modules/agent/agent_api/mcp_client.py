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


def _parse_sse_or_json(text: str) -> Any:
    text = text.strip()
    if text.startswith("{"):
        return json.loads(text)
    return json.loads([line[5:].strip() for line in text.splitlines() if line.startswith("data:")][-1])


def _unwrap(result: Any) -> Any:
    if not isinstance(result, dict):
        raise RuntimeError("invalid MCP response")
    if result.get("isError") or result.get("is_error"):
        if any(code in json.dumps(result).upper() for code in ("FORBIDDEN", "UNAUTHORIZED", "USER NOT ALLOWED TO CALL THIS TOOL")):
            raise PermissionError("MCP permission denied")
        raise RuntimeError("MCP tool failed")
    if "structuredContent" in result:
        return result["structuredContent"]
    parts = result.get("content", [])
    if isinstance(parts, list) and len(parts) == 1 and isinstance(parts[0], dict):
        text = parts[0].get("text")
        if isinstance(text, str):
            try:
                value = json.loads(text)
            except json.JSONDecodeError:
                return text
            if isinstance(value, dict) and (value.get("isError") or value.get("is_error")):
                return _unwrap(value)
            return value
    return result


async def mcp_call(tool: str, args: dict[str, Any], user_jwt: str, *, base_url: str | None = None, api_key: str | None = None) -> Any:
    kind = SERVERS.get(tool)
    if kind is None:
        raise ValueError("unknown MCP tool")
    key = settings.litellm_api_key if api_key is None else api_key
    if not key or not user_jwt:
        raise RuntimeError("MCP credentials missing")
    url = (base_url or settings.litellm_base_url).rstrip("/") + "/mcp/" + kind
    headers = {"Authorization": f"Bearer {key}", f"x-mcp-{kind}-authorization": f"Bearer {user_jwt}", "Accept": "application/json, text/event-stream"}
    async with httpx.AsyncClient(timeout=30.0) as client:
        async def request(method: str, params: dict[str, Any]) -> Any:
            try:
                resp = await client.post(url, json={"jsonrpc": "2.0", "id": str(uuid.uuid4()), "method": method, "params": params}, headers=headers)
                if resp.status_code in (401, 403):
                    raise PermissionError("MCP permission denied")
                if resp.status_code >= 400:
                    raise RuntimeError("MCP transport failed")
                body = _parse_sse_or_json(resp.text)
                if not isinstance(body, dict) or body.get("error") or "result" not in body:
                    raise RuntimeError("MCP protocol failed")
                return body["result"]
            except (httpx.HTTPError, ValueError, KeyError, IndexError):
                raise RuntimeError("MCP transport or protocol failed") from None
        listing = await request("tools/list", {})
        name = f"{kind}-{tool}"
        tools = listing.get("tools", []) if isinstance(listing, dict) else []
        if not any(isinstance(item, dict) and item.get("name") == name for item in tools):
            raise RuntimeError("MCP tool unavailable")
        return _unwrap(await request("tools/call", {"name": name, "arguments": args or {}}))
