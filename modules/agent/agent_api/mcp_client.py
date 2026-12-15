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


class MCPFailure(RuntimeError):
    """A sanitized failure suitable for translation at the API boundary."""

    status_code = 502
    detail = "MCP service unavailable"


class MCPUnauthorized(MCPFailure):
    status_code = 401
    detail = "MCP authentication failed"


class MCPForbidden(MCPFailure, PermissionError):
    status_code = 403
    detail = "MCP permission denied"


class MCPTimeout(MCPFailure):
    status_code = 504
    detail = "MCP service timed out"


def _parse_sse_or_json(text: str) -> Any:
    text = text.strip()
    if text.startswith("{"):
        return json.loads(text)
    # SSE data fields belonging to one event are joined with newlines.
    events = []
    for event in text.replace("\r\n", "\n").split("\n\n"):
        data = [line[5:].lstrip(" ") for line in event.splitlines() if line.startswith("data:")]
        if data:
            events.append(json.loads("\n".join(data)))
    if not events:
        raise ValueError("missing SSE data")
    return events[-1]


def _error_from_text(text: str) -> MCPFailure:
    upper = text.upper()
    if "UNAUTHORIZED" in upper:
        return MCPUnauthorized()
    if "FORBIDDEN" in upper or "USER NOT ALLOWED TO CALL THIS TOOL" in upper:
        return MCPForbidden()
    return MCPFailure()


def _unwrap(result: Any) -> Any:
    if not isinstance(result, dict):
        raise MCPFailure()
    if result.get("isError") is True or result.get("is_error") is True:
        raise _error_from_text(json.dumps(result, ensure_ascii=False))
    structured = result.get("structuredContent", result.get("structured_content"))
    if structured is not None:
        if isinstance(structured, dict) and (structured.get("isError") is True or structured.get("is_error") is True):
            return _unwrap(structured)
        return structured
    parts = result.get("content", [])
    if isinstance(parts, list) and len(parts) == 1 and isinstance(parts[0], dict):
        text = parts[0].get("text")
        if isinstance(text, str):
            try:
                value = json.loads(text)
            except json.JSONDecodeError:
                return text
            if isinstance(value, dict) and (value.get("isError") is True or value.get("is_error") is True):
                return _unwrap(value)
            return value
    return result


async def mcp_call(
    tool: str,
    args: dict[str, Any],
    user_jwt: str,
    *,
    base_url: str | None = None,
    api_key: str | None = None,
) -> Any:
    kind = SERVERS.get(tool)
    if kind is None:
        raise ValueError("unknown MCP tool")
    key = settings.litellm_api_key if api_key is None else api_key
    if not key or not user_jwt:
        raise MCPUnauthorized()
    url = (base_url or settings.litellm_base_url).rstrip("/") + "/mcp/" + kind
    headers = {
        "Authorization": f"Bearer {key}",
        f"x-mcp-{kind}-authorization": f"Bearer {user_jwt}",
        "Accept": "application/json, text/event-stream",
    }
    async with httpx.AsyncClient(timeout=30.0) as client:
        async def request(method: str, params: dict[str, Any]) -> Any:
            request_id = str(uuid.uuid4())
            try:
                response = await client.post(
                    url,
                    json={"jsonrpc": "2.0", "id": request_id, "method": method, "params": params},
                    headers=headers,
                )
                if response.status_code == 401:
                    raise MCPUnauthorized()
                if response.status_code == 403:
                    raise MCPForbidden()
                if response.status_code == 504:
                    raise MCPTimeout()
                if response.status_code >= 400:
                    raise MCPFailure()
                body = _parse_sse_or_json(response.text)
                if (not isinstance(body, dict) or body.get("jsonrpc") != "2.0"
                        or body.get("id") != request_id or body.get("error") is not None
                        or "result" not in body):
                    raise MCPFailure()
                return body["result"]
            except httpx.TimeoutException:
                raise MCPTimeout() from None
            except (httpx.HTTPError, ValueError, KeyError, IndexError):
                raise MCPFailure() from None

        listing = await request("tools/list", {})
        name = f"{kind}-{tool}"
        tools = listing.get("tools", []) if isinstance(listing, dict) else []
        if not isinstance(tools, list) or not any(
            isinstance(item, dict) and item.get("name") == name for item in tools
        ):
            raise MCPFailure()
        return _unwrap(await request("tools/call", {"name": name, "arguments": args or {}}))
