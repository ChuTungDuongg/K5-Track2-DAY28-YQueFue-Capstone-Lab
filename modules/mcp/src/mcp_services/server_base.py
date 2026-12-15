"""Shared Streamable HTTP base app, ContextVar header propagation, and RBAC wrapper."""

from __future__ import annotations

import inspect
import logging
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from contextvars import ContextVar
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from mcp_services.auth import (
    AuthClaims,
    check_tool_permission,
    extract_bearer_token,
    verify_token,
)
from mcp_services.config import MCPSettings
from mcp_services.errors import (
    AuthError,
    IdempotencyConflictError,
    MCPError,
    NotFoundError,
    PermissionDeniedError,
    UpstreamError,
    ValidationError,
)
from mcp_services.metrics import (
    MCP_AUTH_ERRORS_TOTAL,
    MCP_TOOL_CALLS_TOTAL,
    MCP_TOOL_DURATION_SECONDS,
    TOOL_DENIED_TOTAL,
)

logger = logging.getLogger(__name__)

_request_headers_var: ContextVar[dict[str, str]] = ContextVar(
    "mcp_request_headers", default={}
)
_traceparent_var: ContextVar[str | None] = ContextVar("mcp_traceparent", default=None)

SENSITIVE_HEADER_SUBSTRINGS = ("authorization", "api-key", "token", "secret", "cookie")


class RequestHeadersMiddleware:
    """Pure ASGI middleware capturing HTTP headers into ContextVars without logging secrets."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        headers: dict[str, str] = {}
        for raw_key, raw_val in scope.get("headers", ()):
            key = raw_key.decode("latin-1").lower()
            val = raw_val.decode("latin-1")
            headers[key] = val

        hdr_token = _request_headers_var.set(headers)
        tp_token = _traceparent_var.set(headers.get("traceparent"))
        try:
            await self.app(scope, receive, send)
        finally:
            _traceparent_var.reset(tp_token)
            _request_headers_var.reset(hdr_token)


def get_current_headers() -> Mapping[str, str]:
    """Return HTTP headers of the current MCP request."""
    return _request_headers_var.get()


def get_current_traceparent() -> str | None:
    """Return W3C traceparent header of the current MCP request, if present."""
    return _traceparent_var.get()


def _error_outcome(exc: MCPError) -> str:
    if isinstance(exc, (AuthError, PermissionDeniedError)):
        return "denied"
    if isinstance(exc, ValidationError):
        return "validation_error"
    if isinstance(exc, NotFoundError):
        return "not_found"
    if isinstance(exc, IdempotencyConflictError):
        return "conflict"
    if isinstance(exc, UpstreamError):
        return "upstream_error"
    return "error"


def _auth_failure_reason(exc: AuthError) -> str:
    msg = exc.message.lower()
    if "expired" in msg:
        return "expired"
    if "missing" in msg:
        return "missing"
    if "algorithm" in msg:
        return "bad_alg"
    return "invalid"


async def run_authorized_tool(
    *,
    server_name: str,
    tool_name: str,
    settings: MCPSettings,
    fn: Callable[[AuthClaims, str | None], Awaitable[dict[str, Any]] | dict[str, Any]],
    headers: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Verify JWT from HTTP request headers, enforce RBAC, record metrics, and run tool logic."""
    req_headers = headers if headers is not None else get_current_headers()
    traceparent = (
        req_headers.get("traceparent")
        if headers is not None
        else get_current_traceparent()
    )

    try:
        token = extract_bearer_token(req_headers, server_name=server_name)
        claims = verify_token(token, settings.jwt_secret, issuer=settings.jwt_issuer)
    except AuthError as exc:
        MCP_AUTH_ERRORS_TOTAL.labels(
            server=server_name, reason=_auth_failure_reason(exc)
        ).inc()
        TOOL_DENIED_TOTAL.labels(tool=tool_name, role="unauthenticated").inc()
        MCP_TOOL_CALLS_TOTAL.labels(
            server=server_name, tool=tool_name, outcome="denied"
        ).inc()
        raise ToolError(str(exc)) from exc
    except PermissionDeniedError as exc:
        TOOL_DENIED_TOTAL.labels(tool=tool_name, role="unknown").inc()
        MCP_TOOL_CALLS_TOTAL.labels(
            server=server_name, tool=tool_name, outcome="denied"
        ).inc()
        raise ToolError(str(exc)) from exc

    try:
        check_tool_permission(claims, tool_name)
    except PermissionDeniedError as exc:
        TOOL_DENIED_TOTAL.labels(tool=tool_name, role=claims.role).inc()
        MCP_TOOL_CALLS_TOTAL.labels(
            server=server_name, tool=tool_name, outcome="denied"
        ).inc()
        raise ToolError(str(exc)) from exc

    start = time.perf_counter()
    outcome = "ok"
    try:
        result = fn(claims, traceparent)
        if inspect.isawaitable(result):
            result = await result
        return result
    except MCPError as exc:
        outcome = _error_outcome(exc)
        raise ToolError(str(exc)) from exc
    except Exception as exc:
        outcome = "error"
        logger.exception("Unhandled error in MCP tool %s/%s", server_name, tool_name)
        raise ToolError("INTERNAL_ERROR: Unexpected error while executing tool") from exc
    finally:
        elapsed = time.perf_counter() - start
        MCP_TOOL_DURATION_SECONDS.labels(server=server_name, tool=tool_name).observe(
            elapsed
        )
        MCP_TOOL_CALLS_TOTAL.labels(
            server=server_name, tool=tool_name, outcome=outcome
        ).inc()


def create_mcp_server(server_name: str, instructions: str) -> MCPServer:
    """Create a configured MCPServer instance."""
    return MCPServer(name=server_name, instructions=instructions)


def create_mcp_app(
    server_name: str,
    mcp_server: MCPServer,
    *,
    on_shutdown: Sequence[Callable[[], Awaitable[None] | None]] = (),
) -> Starlette:
    """Build Starlette app exposing /mcp (Streamable HTTP), /health, and /metrics."""

    async def health(request: Request) -> JSONResponse:
        return JSONResponse({"status": "ok", "service": server_name})

    async def metrics(request: Request) -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    inner_app = mcp_server.streamable_http_app(
        streamable_http_path="/mcp",
        json_response=True,
        stateless_http=True,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=False
        ),
        host="0.0.0.0",
    )

    routes = [
        Route("/health", endpoint=health, methods=["GET"]),
        Route("/metrics", endpoint=metrics, methods=["GET"]),
        *inner_app.routes,
    ]

    @asynccontextmanager
    async def lifespan(_app: Starlette):
        async with mcp_server.session_manager.run():
            try:
                yield
            finally:
                for cb in on_shutdown:
                    try:
                        res = cb()
                        if inspect.isawaitable(res):
                            await res
                    except Exception:
                        logger.exception("Error during shutdown cleanup in %s", server_name)

    app = Starlette(routes=routes, lifespan=lifespan)
    app.add_middleware(RequestHeadersMiddleware)
    return app
