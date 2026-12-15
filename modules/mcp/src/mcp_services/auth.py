"""JWT verification, RBAC tool matrix, and Qdrant role filtering helpers."""

from __future__ import annotations

import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import jwt
from jwt import InvalidTokenError

from mcp_services.errors import AuthError, PermissionDeniedError

VALID_ROLES: frozenset[str] = frozenset({"viewer", "analyst", "admin", "research"})

TOOL_ROLES: dict[str, frozenset[str]] = {
    "describe_dataset": frozenset({"viewer", "analyst", "admin", "research"}),
    "read_crm": frozenset({"viewer", "analyst", "admin"}),
    "read_erp": frozenset({"analyst", "admin"}),
    "query_gold": frozenset({"viewer", "analyst", "admin"}),
    "get_lineage": frozenset({"viewer", "analyst", "admin"}),
    "search_documents": frozenset({"viewer", "analyst", "admin", "research"}),
    "get_document": frozenset({"viewer", "analyst", "admin", "research"}),
    "create_credit_request": frozenset({"analyst", "admin"}),
}


@dataclass(frozen=True)
class AuthClaims:
    """Verified JWT claims extracted from the MCP HTTP Authorization header."""

    sub: str
    role: str
    iss: str
    iat: int | None
    exp: int


def issue_token(
    sub: str,
    role: str,
    secret: str,
    *,
    ttl: int = 3600,
    issuer: str = "vin-day28",
    now: int | None = None,
) -> str:
    """Issue an HS256 JWT matching the Day 28 API-SPEC contract."""
    if not secret:
        raise ValueError("JWT secret must not be empty")
    if not sub or not sub.strip():
        raise ValueError("sub must not be empty")
    if role not in VALID_ROLES:
        raise ValueError(f"Unsupported role: {role}")
    if ttl <= 0:
        raise ValueError("ttl must be positive")

    issued_at = int(time.time()) if now is None else int(now)
    payload = {
        "iss": issuer,
        "sub": sub.strip(),
        "role": role,
        "iat": issued_at,
        "exp": issued_at + int(ttl),
    }
    token = jwt.encode(payload, secret, algorithm="HS256")
    return token if isinstance(token, str) else token.decode("utf-8")


def verify_token(
    token: str,
    secret: str,
    *,
    issuer: str = "vin-day28",
) -> AuthClaims:
    """Verify an HS256 JWT strictly (rejects alg=none, missing claims, unknown role)."""
    if not secret:
        raise AuthError("JWT secret is not configured on MCP server")
    if not token or not token.strip():
        raise AuthError("Missing bearer token")

    raw_token = token.strip()
    try:
        header = jwt.get_unverified_header(raw_token)
    except InvalidTokenError as exc:
        raise AuthError("Malformed JWT header") from exc

    # Explicitly reject "none" or any algorithm other than HS256 before decoding.
    if header.get("alg") != "HS256":
        raise AuthError("Unsupported JWT algorithm; HS256 is required")

    try:
        payload = jwt.decode(
            raw_token,
            secret,
            algorithms=["HS256"],
            issuer=issuer,
            options={"require": ["exp", "sub", "role", "iss"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise AuthError("JWT token has expired") from exc
    except InvalidTokenError as exc:
        raise AuthError("Invalid JWT token") from exc

    sub = payload.get("sub")
    if not isinstance(sub, str) or not sub.strip():
        raise AuthError("JWT missing valid sub claim")

    role = payload.get("role")
    if not isinstance(role, str) or role not in VALID_ROLES:
        raise PermissionDeniedError(f"Unknown role in JWT: {role!r}")

    exp = payload.get("exp")
    if not isinstance(exp, int):
        raise AuthError("JWT exp claim must be an integer")

    iat = payload.get("iat")
    if iat is not None and not isinstance(iat, int):
        raise AuthError("JWT iat claim must be an integer")

    return AuthClaims(
        sub=sub.strip(),
        role=role,
        iss=str(payload["iss"]),
        iat=iat,
        exp=exp,
    )


def _candidate_forwarded_headers(server_name: str | None) -> tuple[str, ...]:
    if not server_name:
        return ()
    norm_hyphen = server_name.strip().lower().replace("_", "-")
    norm_under = norm_hyphen.replace("-", "_")
    short_hyphen = norm_hyphen.removeprefix("mcp-")
    short_under = norm_under.removeprefix("mcp_")
    candidates = [
        f"x-mcp-{norm_hyphen}-authorization",
        f"x-mcp-{norm_under}-authorization",
        f"x-mcp-{short_hyphen}-authorization",
        f"x-mcp-{short_under}-authorization",
    ]
    deduped: list[str] = []
    for item in candidates:
        if item not in deduped:
            deduped.append(item)
    return tuple(deduped)


def _strip_bearer_prefix(value: str, *, allow_raw: bool) -> str:
    stripped = value.strip()
    if not stripped:
        raise AuthError("Empty authorization header")
    parts = stripped.split(None, 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        token = parts[1].strip()
        if not token:
            raise AuthError("Empty bearer token")
        return token
    if allow_raw and " " not in stripped:
        return stripped
    raise AuthError("Authorization header must use Bearer <token> format")


def extract_bearer_token(
    headers: Mapping[str, str],
    server_name: str | None = None,
) -> str:
    """Extract JWT from Authorization header or LiteLLM x-mcp-<server>-authorization."""
    lowered = {k.lower(): v for k, v in headers.items() if isinstance(v, str)}

    auth_val = lowered.get("authorization")
    if auth_val is not None and auth_val.strip():
        return _strip_bearer_prefix(auth_val, allow_raw=False)

    for header_name in _candidate_forwarded_headers(server_name):
        fwd_val = lowered.get(header_name)
        if fwd_val is not None and fwd_val.strip():
            return _strip_bearer_prefix(fwd_val, allow_raw=True)

    raise AuthError("Missing Authorization Bearer token")


def check_tool_permission(claims: AuthClaims, tool_name: str) -> None:
    """Verify that the caller's role is permitted to call the named MCP tool."""
    allowed = TOOL_ROLES.get(tool_name)
    if allowed is None:
        raise PermissionDeniedError(f"Unknown tool '{tool_name}'")
    if claims.role not in allowed:
        raise PermissionDeniedError(
            f"Role '{claims.role}' is not allowed to call '{tool_name}'"
        )


def allowed_doc_roles(
    role: str,
    research_roles: Sequence[str] = ("viewer",),
) -> list[str]:
    """Return all document min_role values visible to the given caller role."""
    if role == "viewer":
        return ["viewer"]
    if role == "analyst":
        return ["viewer", "analyst"]
    if role == "admin":
        return ["viewer", "analyst", "admin"]
    if role == "research":
        return [r for r in research_roles]
    raise PermissionDeniedError(f"Unsupported role for document access: {role!r}")
