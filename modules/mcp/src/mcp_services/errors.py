"""Structured error types for MCP tool execution."""

from __future__ import annotations


class MCPError(Exception):
    """Base error with a machine-readable code and safe human-readable message."""

    code: str = "INTERNAL_ERROR"

    def __init__(self, message: str, *, code: str | None = None) -> None:
        if code is not None:
            self.code = code
        self.message = message
        super().__init__(f"{self.code}: {message}")


class AuthError(MCPError):
    """Missing, malformed, expired, or invalid JWT."""

    code = "UNAUTHORIZED"


class PermissionDeniedError(MCPError):
    """Authenticated caller lacks permission for the requested tool or resource."""

    code = "FORBIDDEN"


class ValidationError(MCPError):
    """Invalid tool argument format, range, or enum value."""

    code = "VALIDATION_ERROR"


class NotFoundError(MCPError):
    """Requested account, fact, or document was not found (or inaccessible)."""

    code = "NOT_FOUND"


class IdempotencyConflictError(MCPError):
    """Idempotency key was reused with a different payload."""

    code = "IDEMPOTENCY_CONFLICT"


class UpstreamError(MCPError):
    """Downstream Postgres, Pipeline, LiteLLM, or Qdrant error."""

    code = "UPSTREAM_ERROR"
