"""Unit tests for mcp-actions idempotency, conflict detection, validation, and RBAC."""

from __future__ import annotations

import re

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from mcp_services.config import MCPSettings
from mcp_services.mcp_actions import build_mcp_actions_server, derive_request_id
from mcp_services.metrics import TOOL_DENIED_TOTAL
from tests.conftest import FakePostgresStore, make_jwt, parse_tool_json
from tests.test_mcp_data import HeaderScope


def test_derive_request_id_is_deterministic() -> None:
    rid1 = derive_request_id("thread-1-key-abc")
    rid2 = derive_request_id("thread-1-key-abc")
    rid3 = derive_request_id("thread-1-key-abd")
    assert rid1 == rid2
    assert rid1 != rid3
    assert re.match(r"^R-\d{10}$", rid1)


@pytest.mark.asyncio
async def test_create_credit_request_idempotent_replay_and_conflict(
    mcp_settings: MCPSettings,
) -> None:
    db = FakePostgresStore()
    initial_count = len(db.credit_requests)
    mcp, _ = build_mcp_actions_server(mcp_settings, db_store=db)
    analyst_jwt = make_jwt("analyst")

    payload = {
        "account_id": "C-1001",
        "requested_vnd": 1_200_000_000,
        "reason": "Tăng đơn hàng quý 4",
        "idempotency_key": "idem-key-12345678",
    }

    with HeaderScope({"Authorization": f"Bearer {analyst_jwt}"}):
        first = parse_tool_json(await mcp.call_tool("create_credit_request", payload))
        assert first["created"] is True
        assert first["idempotent_replay"] is False
        assert first["status"] == "submitted"
        assert re.match(r"^R-\d+$", first["request_id"])
        assert len(db.credit_requests) == initial_count + 1

        # Exact replay returns same request_id and does NOT insert a second row
        replay = parse_tool_json(await mcp.call_tool("create_credit_request", payload))
        assert replay["created"] is False
        assert replay["idempotent_replay"] is True
        assert replay["request_id"] == first["request_id"]
        assert len(db.credit_requests) == initial_count + 1

        # Reusing key with different payload raises IDEMPOTENCY_CONFLICT
        with pytest.raises(ToolError, match="IDEMPOTENCY_CONFLICT"):
            await mcp.call_tool(
                "create_credit_request",
                {**payload, "requested_vnd": 1_500_000_000},
            )
        assert len(db.credit_requests) == initial_count + 1


@pytest.mark.asyncio
async def test_create_credit_request_viewer_and_research_denied(
    mcp_settings: MCPSettings,
) -> None:
    db = FakePostgresStore()
    mcp, _ = build_mcp_actions_server(mcp_settings, db_store=db)
    payload = {
        "account_id": "C-1001",
        "requested_vnd": 500_000_000,
        "reason": "Yêu cầu thử quyền",
        "idempotency_key": "viewer-key-123456",
    }

    for role in ("viewer", "research"):
        before = TOOL_DENIED_TOTAL.labels(
            tool="create_credit_request", role=role
        )._value.get()
        token = make_jwt(role)
        with HeaderScope({"Authorization": f"Bearer {token}"}):
            with pytest.raises(ToolError, match="FORBIDDEN"):
                await mcp.call_tool("create_credit_request", payload)
        after = TOOL_DENIED_TOTAL.labels(
            tool="create_credit_request", role=role
        )._value.get()
        assert after == before + 1

    assert len(db.credit_requests) == 1


@pytest.mark.asyncio
async def test_create_credit_request_validation_and_missing_account(
    mcp_settings: MCPSettings,
) -> None:
    db = FakePostgresStore()
    mcp, _ = build_mcp_actions_server(mcp_settings, db_store=db)
    admin_jwt = make_jwt("admin")

    with HeaderScope({"Authorization": f"Bearer {admin_jwt}"}):
        with pytest.raises(ToolError, match="NOT_FOUND"):
            await mcp.call_tool(
                "create_credit_request",
                {
                    "account_id": "C-9999",
                    "requested_vnd": 100_000_000,
                    "reason": "Không tồn tại",
                    "idempotency_key": "missing-acct-key-1",
                },
            )

        bad_cases = [
            {
                "account_id": "X-1001",
                "requested_vnd": 100_000_000,
                "reason": "Sai mã khách",
                "idempotency_key": "bad-acct-key-123",
            },
            {
                "account_id": "C-1001",
                "requested_vnd": 0,
                "reason": "Số tiền <= 0",
                "idempotency_key": "bad-amount-key-1",
            },
            {
                "account_id": "C-1001",
                "requested_vnd": 5_000_000_001,
                "reason": "Vượt trần 5 tỷ",
                "idempotency_key": "bad-amount-key-2",
            },
            {
                "account_id": "C-1001",
                "requested_vnd": 100_000_000,
                "reason": "ok",  # < 3 chars
                "idempotency_key": "bad-reason-key-1",
            },
            {
                "account_id": "C-1001",
                "requested_vnd": 100_000_000,
                "reason": "Key quá ngắn",
                "idempotency_key": "short",
            },
        ]
        for args in bad_cases:
            with pytest.raises(ToolError, match="VALIDATION_ERROR"):
                await mcp.call_tool("create_credit_request", args)
