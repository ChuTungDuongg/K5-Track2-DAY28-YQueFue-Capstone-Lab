import json
import httpx
import pytest
from agent_api import mcp_client


@pytest.mark.asyncio
async def test_gateway_catalog_and_structured_result(monkeypatch):
    requests = []
    async def handler(request):
        requests.append(request)
        body = json.loads(request.content)
        result = {"tools": [{"name": "knowledge-search_documents"}]} if body["method"] == "tools/list" else {"structuredContent": {"results": [{"doc_id": "law.12", "url": "official"}]}}
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": result})
    real = httpx.AsyncClient
    monkeypatch.setattr(mcp_client.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    result = await mcp_client.mcp_call("search_documents", {}, "jwt-fixture", base_url="http://gateway", api_key="key-fixture")
    assert result["results"][0]["doc_id"] == "law.12"
    assert requests[0].url.path == "/mcp/knowledge"
    assert requests[0].headers["x-mcp-knowledge-authorization"] == "Bearer jwt-fixture"
    assert json.loads(requests[1].content)["params"]["name"] == "knowledge-search_documents"


def test_nested_permission_and_other_errors():
    with pytest.raises(PermissionError):
        mcp_client._unwrap({"isError": True, "content": [{"text": "FORBIDDEN: fixture"}]})
    with pytest.raises(PermissionError):
        mcp_client._unwrap({"isError": True, "content": [{"text": "Error: User not allowed to call this tool."}]})
    with pytest.raises(RuntimeError):
        mcp_client._unwrap({"isError": True, "content": [{"text": "unavailable"}]})
