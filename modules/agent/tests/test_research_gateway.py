import httpx
import jwt
import pytest
from agent_api import main, mcp_client
from agent_api.auth import issue
from research_agent import main as research


@pytest.mark.asyncio
@pytest.mark.parametrize("failure,status", [(mcp_client.MCPUnauthorized(), 401), (mcp_client.MCPForbidden(), 403), (mcp_client.MCPFailure(), 502), (mcp_client.MCPTimeout(), 504), (RuntimeError("secret"), 502)])
async def test_direct_tool_failure_mapping(monkeypatch, failure, status):
    async def fail(*args, **kwargs):
        raise failure
    monkeypatch.setattr(mcp_client, "mcp_call", fail)
    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post("/tools/call", headers={"Authorization": "Bearer " + issue("analyst", "analyst")}, json={"tool": "read_crm", "args": {}})
    assert response.status_code == status
    assert "secret" not in response.text


@pytest.mark.asyncio
async def test_research_a2a_jwt_and_citations(monkeypatch):
    document = {"doc_id": "law.2024/12", "title": "Clause", "url": "https://example.test/law", "article": "12", "content": "fixture"}
    async def search(question, token):
        claims = jwt.decode(token, research.JWT_SECRET, algorithms=["HS256"], issuer=research.JWT_ISS)
        assert claims["role"] == "research" and claims["sub"] == "research-agent"
        assert claims["exp"] - claims["iat"] == 120
        return {"results": [document]}
    async def summarize(question, hits):
        assert hits["results"] == [document]
        return "Answer [law.2024/12]"
    monkeypatch.setattr(research, "_search_docs", search)
    monkeypatch.setattr(research, "_summarize", summarize)
    transport = httpx.ASGITransport(app=research.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post("/", headers={"Authorization": "Bearer " + research.A2A_TOKEN}, json={"jsonrpc": "2.0", "id": "1", "method": "message/send", "params": {"question": "question"}})
    result = response.json()["result"]
    assert result["status"] == "completed"
    sources = result["artifacts"][1]["parts"][0]["data"]
    assert sources == {"doc_ids": [document["doc_id"]], "documents": [document]}


@pytest.mark.asyncio
@pytest.mark.parametrize("hits", [{"results": [None]}, {"results": [{"title": "missing id"}]}, {"bad": []}])
async def test_research_invalid_hits_never_summarized(monkeypatch, hits):
    async def search(*args):
        return hits
    async def summarize(*args):
        pytest.fail("invalid hits were sent to model")
    monkeypatch.setattr(research, "_search_docs", search)
    monkeypatch.setattr(research, "_summarize", summarize)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=research.app), base_url="http://test") as client:
        response = await client.post("/", headers={"Authorization": "Bearer " + research.A2A_TOKEN}, json={"id": "1", "method": "execute", "params": {"question": "q"}})
    assert response.json()["result"]["status"] == "failed"

@pytest.mark.asyncio
async def test_research_auth_and_failure_are_safe(monkeypatch):
    calls = []
    async def search(*args):
        calls.append(True)
        raise RuntimeError("sensitive upstream detail")
    monkeypatch.setattr(research, "_search_docs", search)
    payload = {"id": "1", "method": "execute", "params": {"question": "q"}}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=research.app), base_url="http://test") as client:
        denied = await client.post("/", json=payload)
        assert denied.status_code == 401 and not calls
        failed = await client.post("/", headers={"Authorization": "Bearer " + research.A2A_TOKEN}, json=payload)
    assert failed.json()["result"] == {"status": "failed", "message": "research service failed"}
    assert "sensitive" not in failed.text


@pytest.mark.asyncio
async def test_research_empty_results_do_not_call_model(monkeypatch):
    async def search(*args):
        return {"results": []}
    async def summarize(*args):
        pytest.fail("empty search should not call model")
    monkeypatch.setattr(research, "_search_docs", search)
    monkeypatch.setattr(research, "_summarize", summarize)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=research.app), base_url="http://test") as client:
        response = await client.post("/", headers={"Authorization": "Bearer " + research.A2A_TOKEN}, json={"id": "1", "method": "execute", "params": {"question": "q"}})
    result = response.json()["result"]
    assert result["status"] == "completed"
    assert result["artifacts"][1]["parts"][0]["data"] == {"doc_ids": [], "documents": []}


@pytest.mark.asyncio
async def test_research_reports_malformed_rpc_and_unknown_citation(monkeypatch):
    async def search(*args):
        return {"results": [{"doc_id": "DOC-SOURCE-01"}]}

    async def summarize(*args):
        return "Kết luận [DOC-UNKNOWN-01]"

    monkeypatch.setattr(research, "_search_docs", search)
    monkeypatch.setattr(research, "_summarize", summarize)
    headers = {"Authorization": "Bearer " + research.A2A_TOKEN}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=research.app), base_url="http://test",
    ) as client:
        invalid = await client.post("/", headers=headers, json=["request"])
        failed = await client.post("/", headers=headers, json={
            "jsonrpc": "2.0", "id": "1", "method": "execute", "params": {"question": "q"},
        })
    assert invalid.json()["error"]["code"] == -32600
    assert failed.json()["result"]["status"] == "failed"


def test_chat_rejects_missing_litellm_key_even_with_provider_env(monkeypatch):
    from agent_api import graph
    monkeypatch.setenv("OPENAI_API_KEY", "provider-fixture")
    monkeypatch.setattr(graph.settings, "litellm_api_key", "")
    def unexpected(**kwargs):
        pytest.fail("ChatOpenAI must not receive a missing virtual key")
    monkeypatch.setattr(graph, "ChatOpenAI", unexpected)
    with pytest.raises(RuntimeError, match="LiteLLM key missing"):
        graph._llm()

@pytest.mark.asyncio
async def test_chat_endpoint_rejects_empty_virtual_key(monkeypatch):
    from agent_api import graph
    monkeypatch.setenv("OPENAI_API_KEY", "provider-fixture")
    monkeypatch.setattr(graph.settings, "litellm_api_key", "")
    monkeypatch.setattr(main.app.state, "checkpointer", None, raising=False)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test") as client:
        response = await client.post("/chat", headers={"Authorization": "Bearer " + issue("analyst", "analyst")}, json={"message": "fixture"})
    assert response.status_code == 502
    assert response.json()["detail"] == "agent service unavailable"
