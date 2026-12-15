"""Unit tests for mcp-data tools, RBAC enforcement, metrics, and Gold versioning."""

from __future__ import annotations

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from mcp_services.config import MCPSettings
from mcp_services.mcp_data import build_mcp_data_server
from mcp_services.metrics import TOOL_DENIED_TOTAL
from mcp_services.server_base import _request_headers_var, _traceparent_var
from tests.conftest import FakePipelineClient, FakePostgresStore, make_jwt, parse_tool_json


class HeaderScope:
    """Test helper setting request headers ContextVar like RequestHeadersMiddleware."""

    def __init__(self, headers: dict[str, str]) -> None:
        self._headers = {k.lower(): v for k, v in headers.items()}
        self._tok_h = None
        self._tok_t = None

    def __enter__(self) -> None:
        self._tok_h = _request_headers_var.set(self._headers)
        self._tok_t = _traceparent_var.set(self._headers.get("traceparent"))

    def __exit__(self, *args) -> None:
        _traceparent_var.reset(self._tok_t)
        _request_headers_var.reset(self._tok_h)


@pytest.mark.asyncio
async def test_mcp_data_happy_paths_for_analyst(mcp_settings: MCPSettings) -> None:
    db = FakePostgresStore()
    pipeline = FakePipelineClient(gold_version=9)
    mcp, _ = build_mcp_data_server(mcp_settings, db_store=db, pipeline_client=pipeline)
    token = make_jwt("analyst")
    tp = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"

    with HeaderScope({"Authorization": f"Bearer {token}", "traceparent": tp}):
        desc = parse_tool_json(await mcp.call_tool("describe_dataset", {"name": "crm.accounts"}))
        assert "crm.accounts" in desc["datasets"]
        assert desc["pipeline_status"] == "ok"

        crm = parse_tool_json(await mcp.call_tool("read_crm", {"account_id": "C-1001"}))
        assert crm["count"] == 1
        assert crm["rows"][0]["region"] == "Hà Nội"

        erp_orders = parse_tool_json(
            await mcp.call_tool("read_erp", {"account_id": "C-1001", "kind": "orders"})
        )
        assert erp_orders["count"] == 2
        assert erp_orders["source"] == "erp.orders"

        gold_fact = parse_tool_json(
            await mcp.call_tool("query_gold", {"view": "account_facts", "account_id": "C-1001"})
        )
        assert gold_fact["gold_version"] == 9
        assert gold_fact["data"]["confirmed_total_vnd"] == 200_000_000

        gold_region = parse_tool_json(
            await mcp.call_tool("query_gold", {"view": "region_summary"})
        )
        assert gold_region["gold_version"] == 9
        assert gold_region["count"] == 1

        lineage = parse_tool_json(await mcp.call_tool("get_lineage", {"limit": 1}))
        assert lineage["gold_version"] == 9
        assert lineage["count"] == 1

    assert tp in pipeline.seen_traceparents


@pytest.mark.asyncio
async def test_viewer_allowed_crm_gold_denied_erp_with_metric(
    mcp_settings: MCPSettings,
) -> None:
    db = FakePostgresStore()
    pipeline = FakePipelineClient()
    mcp, _ = build_mcp_data_server(mcp_settings, db_store=db, pipeline_client=pipeline)
    viewer_jwt = make_jwt("viewer")

    before = TOOL_DENIED_TOTAL.labels(tool="read_erp", role="viewer")._value.get()
    with HeaderScope({"Authorization": f"Bearer {viewer_jwt}"}):
        crm = parse_tool_json(await mcp.call_tool("read_crm", {"limit": 5}))
        assert crm["count"] == 3

        gold = parse_tool_json(
            await mcp.call_tool("query_gold", {"view": "account_facts"})
        )
        assert gold["gold_version"] == 7
        assert gold["count"] == 1

        with pytest.raises(ToolError, match="FORBIDDEN"):
            await mcp.call_tool("read_erp", {"kind": "orders"})

    after = TOOL_DENIED_TOTAL.labels(tool="read_erp", role="viewer")._value.get()
    assert after == before + 1


@pytest.mark.asyncio
async def test_research_role_only_describe_dataset(mcp_settings: MCPSettings) -> None:
    mcp, _ = build_mcp_data_server(
        mcp_settings,
        db_store=FakePostgresStore(),
        pipeline_client=FakePipelineClient(),
    )
    research_jwt = make_jwt("research", sub="research-agent")

    with HeaderScope({"Authorization": f"Bearer {research_jwt}"}):
        desc = parse_tool_json(await mcp.call_tool("describe_dataset", {}))
        assert "crm.accounts" in desc["datasets"]

        for forbidden_tool, args in [
            ("read_crm", {}),
            ("read_erp", {}),
            ("query_gold", {}),
            ("get_lineage", {}),
        ]:
            with pytest.raises(ToolError, match="FORBIDDEN"):
                await mcp.call_tool(forbidden_tool, args)


@pytest.mark.asyncio
async def test_mcp_data_validation_and_pipeline_fallback(
    mcp_settings: MCPSettings,
) -> None:
    pipeline = FakePipelineClient(reachable=False)
    mcp, _ = build_mcp_data_server(
        mcp_settings, db_store=FakePostgresStore(), pipeline_client=pipeline
    )
    analyst_jwt = make_jwt("analyst")

    with HeaderScope({"Authorization": f"Bearer {analyst_jwt}"}):
        desc = parse_tool_json(await mcp.call_tool("describe_dataset", {}))
        assert desc["pipeline_status"] == "unavailable"

        with pytest.raises(ToolError, match="VALIDATION_ERROR"):
            await mcp.call_tool("read_crm", {"account_id": "BAD-ID"})

        with pytest.raises(ToolError, match="VALIDATION_ERROR"):
            await mcp.call_tool("read_crm", {"segment": "vip"})

        with pytest.raises(ToolError, match="VALIDATION_ERROR"):
            await mcp.call_tool("read_erp", {"kind": "orders", "status": "approved"})

        with pytest.raises(ToolError, match="VALIDATION_ERROR"):
            await mcp.call_tool("read_crm", {"limit": 500})

        with pytest.raises(ToolError, match="VALIDATION_ERROR"):
            await mcp.call_tool("query_gold", {"view": "unknown_view"})
