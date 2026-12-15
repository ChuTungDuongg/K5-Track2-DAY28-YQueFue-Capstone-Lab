"""Unit tests for JWT verification, header extraction, and RBAC matrix."""

from __future__ import annotations

import base64
import json
import time

import jwt
import pytest

from mcp_services.auth import (
    TOOL_ROLES,
    VALID_ROLES,
    allowed_doc_roles,
    check_tool_permission,
    extract_bearer_token,
    issue_token,
    verify_token,
)
from mcp_services.errors import AuthError, PermissionDeniedError

SECRET = "test-only-jwt-secret-key-at-least-32-bytes"


def test_issue_and_verify_hs256_token() -> None:
    token = issue_token("alice", "analyst", SECRET, ttl=120, now=1_700_000_000)
    # Note: issue_token sets exp = 1_700_000_120 which would be expired relative to current time,
    # so use current time for live verify check.
    live_token = issue_token("alice", "analyst", SECRET, ttl=120)
    claims = verify_token(live_token, SECRET)
    assert claims.sub == "alice"
    assert claims.role == "analyst"
    assert claims.iss == "vin-day28"
    assert claims.exp > int(time.time())
    assert isinstance(token, str)


def test_reject_alg_none_token() -> None:
    header = base64.urlsafe_b64encode(
        json.dumps({"alg": "none", "typ": "JWT"}).encode()
    ).rstrip(b"=").decode()
    payload = base64.urlsafe_b64encode(
        json.dumps(
            {
                "iss": "vin-day28",
                "sub": "attacker",
                "role": "admin",
                "exp": int(time.time()) + 3600,
            }
        ).encode()
    ).rstrip(b"=").decode()
    unsigned = f"{header}.{payload}."
    with pytest.raises(AuthError, match="HS256"):
        verify_token(unsigned, SECRET)


def test_reject_hs512_token() -> None:
    hs512_secret = SECRET + "-padded-to-64-bytes-for-hs512-test-check"
    token = jwt.encode(
        {
            "iss": "vin-day28",
            "sub": "alice",
            "role": "admin",
            "exp": int(time.time()) + 300,
        },
        hs512_secret,
        algorithm="HS512",
    )
    with pytest.raises(AuthError, match="HS256"):
        verify_token(token, hs512_secret)


def test_reject_expired_wrong_secret_wrong_issuer() -> None:
    expired = issue_token("alice", "viewer", SECRET, ttl=1, now=int(time.time()) - 10)
    with pytest.raises(AuthError, match="expired"):
        verify_token(expired, SECRET)

    good = issue_token("alice", "viewer", SECRET, ttl=120)
    with pytest.raises(AuthError):
        verify_token(good, "wrong-secret-key-0123456789012345")

    wrong_iss = issue_token("alice", "viewer", SECRET, ttl=120, issuer="other-iss")
    with pytest.raises(AuthError):
        verify_token(wrong_iss, SECRET, issuer="vin-day28")


@pytest.mark.parametrize("missing_claim", ["exp", "sub", "role", "iss"])
def test_reject_missing_required_claims(missing_claim: str) -> None:
    payload = {
        "iss": "vin-day28",
        "sub": "alice",
        "role": "viewer",
        "exp": int(time.time()) + 300,
    }
    del payload[missing_claim]
    token = jwt.encode(payload, SECRET, algorithm="HS256")
    with pytest.raises(AuthError):
        verify_token(token, SECRET)


def test_reject_unknown_role() -> None:
    token = jwt.encode(
        {
            "iss": "vin-day28",
            "sub": "alice",
            "role": "superadmin",
            "exp": int(time.time()) + 300,
        },
        SECRET,
        algorithm="HS256",
    )
    with pytest.raises(PermissionDeniedError, match="Unknown role"):
        verify_token(token, SECRET)


def test_extract_bearer_token_variants() -> None:
    assert (
        extract_bearer_token({"Authorization": "Bearer abc.def.ghi"}) == "abc.def.ghi"
    )
    assert (
        extract_bearer_token(
            {"X-MCP-Mcp-Data-Authorization": "Bearer xyz.123"},
            server_name="mcp-data",
        )
        == "xyz.123"
    )
    assert (
        extract_bearer_token(
            {"x-mcp-data-authorization": "raw.jwt.token"},
            server_name="mcp-data",
        )
        == "raw.jwt.token"
    )
    with pytest.raises(AuthError):
        extract_bearer_token({})
    with pytest.raises(AuthError):
        extract_bearer_token({"Authorization": "Basic dXNlcjpwYXNz"})


def test_rbac_matrix_all_8_tools_and_4_roles() -> None:
    expected = {
        "describe_dataset": {"viewer", "analyst", "admin", "research"},
        "read_crm": {"viewer", "analyst", "admin"},
        "read_erp": {"analyst", "admin"},
        "query_gold": {"viewer", "analyst", "admin"},
        "get_lineage": {"viewer", "analyst", "admin"},
        "search_documents": {"viewer", "analyst", "admin", "research"},
        "get_document": {"viewer", "analyst", "admin", "research"},
        "create_credit_request": {"analyst", "admin"},
    }
    assert set(TOOL_ROLES.keys()) == set(expected.keys())

    for tool_name, allowed_roles in expected.items():
        for role in VALID_ROLES:
            token = issue_token(f"{role}-1", role, SECRET)
            claims = verify_token(token, SECRET)
            if role in allowed_roles:
                check_tool_permission(claims, tool_name)
            else:
                with pytest.raises(PermissionDeniedError):
                    check_tool_permission(claims, tool_name)


def test_allowed_doc_roles_hierarchy() -> None:
    assert allowed_doc_roles("viewer") == ["viewer"]
    assert allowed_doc_roles("analyst") == ["viewer", "analyst"]
    assert allowed_doc_roles("admin") == ["viewer", "analyst", "admin"]
    assert allowed_doc_roles("research", research_roles=("viewer", "analyst")) == [
        "viewer",
        "analyst",
    ]
