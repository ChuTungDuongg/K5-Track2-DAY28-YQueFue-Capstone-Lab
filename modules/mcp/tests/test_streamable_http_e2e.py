"""End-to-end Streamable HTTP tests using the official MCP client against real uvicorn servers."""

from __future__ import annotations

import asyncio
import json
import socket
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
import pytest
import uvicorn
from mcp import ClientSession
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

from mcp_services.config import MCPSettings
from mcp_services.mcp_actions import build_mcp_actions_server
from mcp_services.mcp_data import build_mcp_data_server
from mcp_services.mcp_knowledge import build_mcp_knowledge_server
from tests.conftest import (
    FakeEmbeddingClient,
    FakePipelineClient,
    FakePostgresStore,
    FakeQdrantKnowledgeStore,
    make_jwt,
)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@asynccontextmanager
async def run_asgi_server(app) -> AsyncIterator[str]:
    """Run a Starlette ASGI app on an ephemeral localhost port via uvicorn."""
    port = _free_port()
    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        log_level="warning",
        lifespan="on",
    )
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve())
    base_url = f"http://127.0.0.1:{port}"

    async with httpx.AsyncClient() as client:
        for _ in range(50):
            try:
                resp = await client.get(f"{base_url}/health")
                if resp.status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            await asyncio.sleep(0.05)
        else:
            server.should_exit = True
            await task
            raise RuntimeError(f"Server at {base_url} failed to become healthy")

    try:
        yield base_url
    finally:
        server.should_exit = True
        await task


@asynccontextmanager
async def open_mcp_session(
    base_url: str, headers: dict[str, str] | None = None
) -> AsyncIterator[ClientSession]:
    """Open a real MCP ClientSession over Streamable HTTP (/mcp)."""
    async with create_mcp_http_client(headers=headers) as http_client:
        async with streamable_http_client(
            f"{base_url}/mcp", http_client=http_client
        ) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                yield session


@pytest.mark.asyncio
async def test_e2e_streamable_http_all_three_servers(
    mcp_settings: MCPSettings,
) -> None:
    db = FakePostgresStore()
    pipeline = FakePipelineClient(gold_version=11)
    embedder = FakeEmbeddingClient(dim=384)
    qdrant = FakeQdrantKnowledgeStore()

    _, data_app = build_mcp_data_server(
        mcp_settings, db_store=db, pipeline_client=pipeline
    )
    _, knowledge_app = build_mcp_knowledge_server(
        mcp_settings, embed_client=embedder, qdrant_store=qdrant
    )
    _, actions_app = build_mcp_actions_server(mcp_settings, db_store=db)

    analyst_jwt = make_jwt("analyst")
    viewer_jwt = make_jwt("viewer")

    async with (
        run_asgi_server(data_app) as data_url,
        run_asgi_server(knowledge_app) as knowledge_url,
        run_asgi_server(actions_app) as actions_url,
    ):
        # 1. Verify /health and /metrics on all 3 servers
        async with httpx.AsyncClient() as client:
            for name, url in [
                ("mcp-data", data_url),
                ("mcp-knowledge", knowledge_url),
                ("mcp-actions", actions_url),
            ]:
                health_resp = await client.get(f"{url}/health")
                assert health_resp.status_code == 200
                assert health_resp.json() == {"status": "ok", "service": name}

        # 2. Verify tools/list & analyst calls across all 3 servers via Streamable HTTP
        analyst_headers = {"Authorization": f"Bearer {analyst_jwt}"}

        async with open_mcp_session(data_url, headers=analyst_headers) as session:
            tools_res = await session.list_tools()
            names = {t.name for t in tools_res.tools}
            assert names == {
                "describe_dataset",
                "read_crm",
                "read_erp",
                "query_gold",
                "get_lineage",
            }
            for t in tools_res.tools:
                assert t.description and len(t.description.strip()) > 10

            crm_res = await session.call_tool("read_crm", {"account_id": "C-1001"})
            assert not crm_res.is_error
            assert json.loads(crm_res.content[0].text)["rows"][0]["id"] == "C-1001"

            gold_res = await session.call_tool(
                "query_gold", {"view": "account_facts", "account_id": "C-1001"}
            )
            assert not gold_res.is_error
            assert json.loads(gold_res.content[0].text)["gold_version"] == 11

        async with open_mcp_session(knowledge_url, headers=analyst_headers) as session:
            tools_res = await session.list_tools()
            assert {t.name for t in tools_res.tools} == {
                "search_documents",
                "get_document",
            }
            search_res = await session.call_tool(
                "search_documents", {"query": "hạn mức tín dụng", "top_k": 5}
            )
            assert not search_res.is_error
            doc_ids = {
                d["doc_id"] for d in json.loads(search_res.content[0].text)["results"]
            }
            assert "DOC-CREDIT-01" in doc_ids
            assert "DOC-CREDIT-02" in doc_ids
            assert "DOC-OPS-09" not in doc_ids

        async with open_mcp_session(actions_url, headers=analyst_headers) as session:
            tools_res = await session.list_tools()
            assert [t.name for t in tools_res.tools] == ["create_credit_request"]

            req_args = {
                "account_id": "C-1002",
                "requested_vnd": 900_000_000,
                "reason": "Bổ sung hạn mức hợp đồng mới",
                "idempotency_key": "e2e-idem-key-0001",
            }
            first = await session.call_tool("create_credit_request", req_args)
            assert not first.is_error
            first_data = json.loads(first.content[0].text)
            assert first_data["created"] is True

            replay = await session.call_tool("create_credit_request", req_args)
            assert not replay.is_error
            replay_data = json.loads(replay.content[0].text)
            assert replay_data["created"] is False
            assert replay_data["idempotent_replay"] is True
            assert replay_data["request_id"] == first_data["request_id"]

            conflict = await session.call_tool(
                "create_credit_request", {**req_args, "requested_vnd": 999_000_000}
            )
            assert conflict.is_error
            assert "IDEMPOTENCY_CONFLICT" in conflict.content[0].text

        # 3. Verify viewer denied on ERP & Actions over real HTTP and LiteLLM forwarded header works
        viewer_headers = {"Authorization": f"Bearer {viewer_jwt}"}
        async with open_mcp_session(data_url, headers=viewer_headers) as session:
            ok_crm = await session.call_tool("read_crm", {"limit": 1})
            assert not ok_crm.is_error

            denied_erp = await session.call_tool("read_erp", {"kind": "orders"})
            assert denied_erp.is_error
            assert "FORBIDDEN" in denied_erp.content[0].text

        # 4. Unauthenticated request denied cleanly
        async with open_mcp_session(actions_url, headers={}) as session:
            unauth = await session.call_tool(
                "create_credit_request",
                {
                    "account_id": "C-1001",
                    "requested_vnd": 100_000_000,
                    "reason": "No auth",
                    "idempotency_key": "no-auth-key-1234",
                },
            )
            assert unauth.is_error
            assert "UNAUTHORIZED" in unauth.content[0].text

        # 5. LiteLLM x-mcp-<server>-authorization forwarded header works
        fwd_headers = {"x-mcp-mcp-data-authorization": f"Bearer {viewer_jwt}"}
        async with open_mcp_session(data_url, headers=fwd_headers) as session:
            res = await session.call_tool("read_crm", {"account_id": "C-1001"})
            assert not res.is_error

        # 6. Verify Prometheus /metrics contains required metric names & denied count
        async with httpx.AsyncClient() as client:
            metrics_resp = await client.get(f"{data_url}/metrics")
            assert metrics_resp.status_code == 200
            body = metrics_resp.text
            assert "day28_agent_tool_denied_total" in body
            assert "day28_mcp_tool_calls_total" in body
            assert 'role="viewer",tool="read_erp"' in body
