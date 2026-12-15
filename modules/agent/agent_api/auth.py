from __future__ import annotations

import time
from typing import Any

import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from agent_api.config import settings

ROLES = frozenset({"viewer", "analyst", "admin", "research"})
ROLE_RANK = {"viewer": 0, "analyst": 1, "admin": 2, "research": 1}

TOOL_ROLES: dict[str, frozenset[str]] = {
    "describe_dataset": frozenset(ROLES),
    "read_crm": frozenset({"viewer", "analyst", "admin"}),
    "read_erp": frozenset({"analyst", "admin"}),
    "query_gold": frozenset({"viewer", "analyst", "admin"}),
    "get_lineage": frozenset({"viewer", "analyst", "admin"}),
    "search_documents": frozenset(ROLES),
    "get_document": frozenset(ROLES),
    "create_credit_request": frozenset({"analyst", "admin"}),
    "run_python": frozenset({"viewer", "analyst", "admin"}),
    "ask_research_agent": frozenset({"analyst", "admin"}),
}

_bearer = HTTPBearer(auto_error=False)


def issue(sub: str, role: str, ttl: int = 3600) -> str:
    if role not in ROLES:
        raise ValueError("unknown role")
    now = int(time.time())
    payload = {
        "iss": settings.jwt_iss,
        "sub": sub,
        "role": role,
        "iat": now,
        "exp": now + ttl,
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm="HS256")


def verify(token: str) -> dict[str, Any]:
    try:
        claims = jwt.decode(
            token,
            settings.jwt_secret,
            algorithms=["HS256"],
            issuer=settings.jwt_iss,
            options={"require": ["exp", "sub", "role", "iss"]},
        )
    except jwt.PyJWTError as exc:
        raise HTTPException(status_code=401, detail="invalid token") from exc
    if claims.get("role") not in ROLES:
        raise HTTPException(status_code=403, detail="unknown role")
    return claims


def allowed(tool: str, role: str) -> bool:
    allowed_roles = TOOL_ROLES.get(tool)
    if allowed_roles is None:
        return False
    return role in allowed_roles


async def current_user(
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> dict[str, Any]:
    if creds is None or creds.scheme.lower() != "bearer":
        raise HTTPException(status_code=401, detail="missing token")
    return verify(creds.credentials)
