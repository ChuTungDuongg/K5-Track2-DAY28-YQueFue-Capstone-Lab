"""Unit tests for mcp-knowledge Qdrant RBAC filtering and LiteLLM embeddings."""

from __future__ import annotations

from dataclasses import replace

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from mcp_services.config import MCPSettings
from mcp_services.mcp_knowledge import build_mcp_knowledge_server
from tests.conftest import (
    FakeEmbeddingClient,
    FakeQdrantKnowledgeStore,
    make_jwt,
    parse_tool_json,
)
from tests.test_mcp_data import HeaderScope


@pytest.mark.asyncio
async def test_search_documents_enforces_qdrant_min_role_filter(
    mcp_settings: MCPSettings,
) -> None:
    embedder = FakeEmbeddingClient(dim=384)
    qdrant = FakeQdrantKnowledgeStore()
    mcp, _ = build_mcp_knowledge_server(
        mcp_settings, embed_client=embedder, qdrant_store=qdrant
    )

    viewer_jwt = make_jwt("viewer")
    with HeaderScope({"Authorization": f"Bearer {viewer_jwt}"}):
        res = parse_tool_json(
            await mcp.call_tool("search_documents", {"query": "hạn mức tín dụng", "top_k": 10})
        )
        ids = [d["doc_id"] for d in res["results"]]
        assert "DOC-CREDIT-01" in ids
        assert "DOC-CREDIT-02" not in ids  # min_role=analyst blocked for viewer
        assert "DOC-OPS-09" not in ids  # min_role=admin blocked for viewer

    analyst_jwt = make_jwt("analyst")
    with HeaderScope({"Authorization": f"Bearer {analyst_jwt}"}):
        res_analyst = parse_tool_json(
            await mcp.call_tool(
                "search_documents",
                {"query": "thẩm định", "top_k": 10, "category": "credit"},
            )
        )
        ids_analyst = [d["doc_id"] for d in res_analyst["results"]]
        assert set(ids_analyst) == {"DOC-CREDIT-01", "DOC-CREDIT-02"}
        assert qdrant.recorded_search_calls[-1]["allowed_roles"] == ["viewer", "analyst"]
        assert qdrant.recorded_search_calls[-1]["category"] == "credit"

    admin_jwt = make_jwt("admin")
    with HeaderScope({"Authorization": f"Bearer {admin_jwt}"}):
        res_admin = parse_tool_json(
            await mcp.call_tool("search_documents", {"query": "vận hành", "top_k": 10})
        )
        ids_admin = [d["doc_id"] for d in res_admin["results"]]
        assert "DOC-OPS-09" in ids_admin


@pytest.mark.asyncio
async def test_get_document_respects_min_role_and_supports_id_fallback(
    mcp_settings: MCPSettings,
) -> None:
    qdrant = FakeQdrantKnowledgeStore()
    mcp, _ = build_mcp_knowledge_server(
        mcp_settings, embed_client=FakeEmbeddingClient(), qdrant_store=qdrant
    )

    viewer_jwt = make_jwt("viewer")
    with HeaderScope({"Authorization": f"Bearer {viewer_jwt}"}):
        doc = parse_tool_json(await mcp.call_tool("get_document", {"doc_id": "DOC-VENDOR-07"}))
        assert doc["document"]["doc_id"] == "DOC-VENDOR-07"

        with pytest.raises(ToolError, match="NOT_FOUND"):
            await mcp.call_tool("get_document", {"doc_id": "DOC-CREDIT-02"})

    analyst_jwt = make_jwt("analyst")
    with HeaderScope({"Authorization": f"Bearer {analyst_jwt}"}):
        doc2 = parse_tool_json(await mcp.call_tool("get_document", {"doc_id": "DOC-CREDIT-02"}))
        assert doc2["document"]["min_role"] == "analyst"


@pytest.mark.asyncio
async def test_research_role_uses_configured_min_roles(
    mcp_settings: MCPSettings,
) -> None:
    custom = replace(mcp_settings, research_allowed_min_roles_raw="viewer,analyst")
    qdrant = FakeQdrantKnowledgeStore()
    mcp, _ = build_mcp_knowledge_server(
        custom, embed_client=FakeEmbeddingClient(), qdrant_store=qdrant
    )
    research_jwt = make_jwt("research", sub="research-agent")

    with HeaderScope({"Authorization": f"Bearer {research_jwt}"}):
        res = parse_tool_json(
            await mcp.call_tool("search_documents", {"query": "trần hạn mức"})
        )
        assert res["allowed_min_roles"] == ["viewer", "analyst"]


@pytest.mark.asyncio
async def test_knowledge_validation_and_embed_dimension_mismatch(
    mcp_settings: MCPSettings,
) -> None:
    bad_embedder = FakeEmbeddingClient(dim=1536)
    mcp, _ = build_mcp_knowledge_server(
        mcp_settings, embed_client=bad_embedder, qdrant_store=FakeQdrantKnowledgeStore()
    )
    viewer_jwt = make_jwt("viewer")

    with HeaderScope({"Authorization": f"Bearer {viewer_jwt}"}):
        with pytest.raises(ToolError, match="UPSTREAM_ERROR"):
            await mcp.call_tool("search_documents", {"query": "chính sách"})

        with pytest.raises(ToolError, match="VALIDATION_ERROR"):
            await mcp.call_tool("search_documents", {"query": "   "})

        with pytest.raises(ToolError, match="VALIDATION_ERROR"):
            await mcp.call_tool("search_documents", {"query": "ok", "top_k": 99})

        with pytest.raises(ToolError, match="VALIDATION_ERROR"):
            await mcp.call_tool("search_documents", {"query": "ok", "category": "invalid"})

        with pytest.raises(ToolError, match="VALIDATION_ERROR"):
            await mcp.call_tool("get_document", {"doc_id": "../etc/passwd"})
