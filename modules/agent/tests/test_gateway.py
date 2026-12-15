import json

import httpx
import pytest
from agent_api import mcp_client


@pytest.mark.asyncio
@pytest.mark.parametrize("sse", [False, True])
async def test_gateway_catalog_and_sdk_result(monkeypatch, sse):
    requests = []

    async def handler(request):
        requests.append(request)
        body = json.loads(request.content)
        if body["method"] == "tools/list":
            result = {"tools": [{"name": "knowledge-search_documents"}]}
        else:
            # Wire shape from installed MCP SDK 2.3.0 CallToolResult.
            result = {"content": [{"type": "text", "text": "{}"}],
                      "structuredContent": {"results": [{"doc_id": "LAW.1", "url": "official"}]},
                      "isError": False, "resultType": "complete"}
        payload = {"jsonrpc": "2.0", "id": body["id"], "result": result}
        if sse:
            return httpx.Response(200, text="event: message\ndata: " + json.dumps(payload) + "\n\n")
        return httpx.Response(200, json=payload)

    real = httpx.AsyncClient
    monkeypatch.setattr(mcp_client.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    result = await mcp_client.mcp_call("search_documents", {}, "jwt-fixture", base_url="http://gateway", api_key="key-fixture")
    assert result["results"][0] == {"doc_id": "LAW.1", "url": "official"}
    assert requests[0].url.path == "/mcp/knowledge"
    assert requests[0].headers["authorization"] == "Bearer key-fixture"
    assert requests[0].headers["x-mcp-knowledge-authorization"] == "Bearer jwt-fixture"
    assert [json.loads(r.content)["method"] for r in requests] == ["tools/list", "tools/call"]
    assert json.loads(requests[1].content)["params"]["name"] == "knowledge-search_documents"


@pytest.mark.parametrize("error,exception", [
    ("FORBIDDEN: fixture", mcp_client.MCPForbidden),
    ("UNAUTHORIZED: fixture", mcp_client.MCPUnauthorized),
    ("Error executing tool read_erp: FORBIDDEN: fixture", mcp_client.MCPForbidden),
    ("Error: Error executing tool read_erp: FORBIDDEN: fixture", mcp_client.MCPForbidden),
    ("Error executing tool read_erp: UNAUTHORIZED: fixture", mcp_client.MCPUnauthorized),
    ("Error: Error executing tool read_erp: UNAUTHORIZED: fixture", mcp_client.MCPUnauthorized),
    ("Error: User not allowed to call this tool.", mcp_client.MCPForbidden),
    ("upstream secret", mcp_client.MCPFailure),
])
def test_sdk_error_and_nested_error(error, exception):
    sdk_error = {"content": [{"type": "text", "text": error}], "isError": True, "resultType": "complete"}
    for result in (sdk_error, {"content": [{"type": "text", "text": json.dumps(sdk_error)}]}):
        with pytest.raises(exception):
            mcp_client._unwrap(result)


@pytest.mark.asyncio
@pytest.mark.parametrize("failure,expected", [(401, mcp_client.MCPUnauthorized), (403, mcp_client.MCPForbidden), (504, mcp_client.MCPTimeout), (500, mcp_client.MCPFailure), ("timeout", mcp_client.MCPTimeout), ("rpc", mcp_client.MCPFailure), ("empty", mcp_client.MCPFailure)])
async def test_transport_failure_is_not_a_denial(monkeypatch, failure, expected):
    async def handler(request):
        if failure == "timeout":
            raise httpx.ReadTimeout("sensitive", request=request)
        body = json.loads(request.content)
        if failure == "rpc":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "error": {"message": "sensitive"}})
        if failure == "empty":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": {"tools": []}})
        return httpx.Response(failure, text="sensitive")
    real = httpx.AsyncClient
    monkeypatch.setattr(mcp_client.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    with pytest.raises(expected) as exc:
        await mcp_client.mcp_call("search_documents", {}, "jwt", base_url="http://gateway", api_key="key")
    assert "sensitive" not in str(exc.value)

@pytest.mark.asyncio
async def test_sse_nested_sdk_unauthorized(monkeypatch):
    async def handler(request):
        body = json.loads(request.content)
        if body["method"] == "tools/list":
            result = {"tools": [{"name": "knowledge-search_documents"}]}
        else:
            result = {"content": [{"type": "text", "text": "UNAUTHORIZED: fixture"}], "isError": True}
        wire = {"jsonrpc": "2.0", "id": body["id"], "result": result}
        return httpx.Response(200, text="event: message\ndata: " + json.dumps(wire) + "\n\n")
    real = httpx.AsyncClient
    monkeypatch.setattr(mcp_client.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    with pytest.raises(mcp_client.MCPUnauthorized):
        await mcp_client.mcp_call("search_documents", {}, "jwt", base_url="http://gateway", api_key="key")

@pytest.mark.asyncio
@pytest.mark.parametrize("wire_format", ["json", "sse"])
@pytest.mark.parametrize("source,message,expected", [
    ("result", "Error executing tool read_erp: FORBIDDEN: fixture", mcp_client.MCPForbidden),
    ("result", "Error: Error executing tool read_erp: UNAUTHORIZED: fixture", mcp_client.MCPUnauthorized),
    ("result", "Error: upstream authentication required (HTTP 401)", mcp_client.MCPUnauthorized),
    ("result", "Error: upstream authentication required (HTTP 403)", mcp_client.MCPForbidden),
    ("rpc", "User not allowed to call this tool.", mcp_client.MCPForbidden),
    ("rpc", "UNAUTHORIZED: expired", mcp_client.MCPUnauthorized),
    ("rpc", "FORBIDDEN: denied", mcp_client.MCPForbidden),
    ("rpc", "The key is not allowed to access the requested MCP servers: knowledge", mcp_client.MCPForbidden),
    ("rpc", "Permission denied", mcp_client.MCPForbidden),
    ("rpc", "protocol failed while handling FORBIDDEN data", mcp_client.MCPFailure),
    ("result", "upstream says HTTP 403 but transport failed", mcp_client.MCPFailure),
    ("result", "Error: upstream authentication required (HTTP 503)", mcp_client.MCPFailure),
])
async def test_precise_gateway_denials(monkeypatch, wire_format, source, message, expected):
    calls = []
    async def handler(request):
        body = json.loads(request.content)
        calls.append(body["method"])
        if body["method"] == "tools/list":
            wire = {"jsonrpc": "2.0", "id": body["id"], "result": {"tools": [{"name": "knowledge-search_documents"}]}}
        elif source == "rpc":
            wire = {"jsonrpc": "2.0", "id": body["id"], "error": {"code": -32603, "message": message, "data": "sensitive fixture"}}
        else:
            wire = {"jsonrpc": "2.0", "id": body["id"], "result": {"isError": True, "content": [{"type": "text", "text": message}]}}
        if wire_format == "sse":
            return httpx.Response(200, text="event: message\ndata: " + json.dumps(wire) + "\n\n")
        return httpx.Response(200, json=wire)
    real = httpx.AsyncClient
    monkeypatch.setattr(mcp_client.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    with pytest.raises(expected) as exc:
        await mcp_client.mcp_call("search_documents", {}, "jwt", base_url="http://gateway", api_key="key")
    assert type(exc.value) is expected
    assert "sensitive fixture" not in str(exc.value)
    assert calls == ["tools/list", "tools/call"]


def test_error_metadata_does_not_turn_failure_into_denial():
    with pytest.raises(mcp_client.MCPFailure) as exc:
        mcp_client._unwrap({"isError": True, "content": [{"type": "text", "text": "internal failure"}], "metadata": {"note": "FORBIDDEN"}})
    assert type(exc.value) is mcp_client.MCPFailure


@pytest.mark.parametrize("message", [
    "Error executing tool read_erp: upstream failed, FORBIDDEN data",
    "Error executing tool read_erp: UNAUTHORIZEDNESS: fixture",
    "Unrelated Error executing tool read_erp: FORBIDDEN: fixture",
    "Error executing tool read erp: FORBIDDEN: fixture",
])
def test_sdk_wrapper_unrelated_errors_are_not_denials(message):
    with pytest.raises(mcp_client.MCPFailure) as exc:
        mcp_client._unwrap({"isError": True, "content": [{"type": "text", "text": message}]})
    assert type(exc.value) is mcp_client.MCPFailure
