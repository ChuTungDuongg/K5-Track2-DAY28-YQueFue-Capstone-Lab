"""mcp-actions: Idempotent ERP write actions (credit limit increase requests)."""

from __future__ import annotations

import hashlib
import logging
import re
from typing import Any

import uvicorn
from mcp.server.mcpserver import MCPServer
from starlette.applications import Starlette

from mcp_services.config import MCPSettings
from mcp_services.db import PostgresStore, PsycopgStore
from mcp_services.errors import ValidationError
from mcp_services.server_base import (
    create_mcp_app,
    create_mcp_server,
    run_authorized_tool,
)

logger = logging.getLogger(__name__)

SERVER_NAME = "mcp-actions"
ACCOUNT_ID_RE = re.compile(r"^C-\d+$")
MAX_REQUESTED_VND = 5_000_000_000


def derive_request_id(idempotency_key: str) -> str:
    """Deterministically derive an `R-<10-digit>` request ID from an idempotency key."""
    digest = hashlib.sha256(idempotency_key.encode("utf-8")).hexdigest()
    numeric = int(digest[:12], 16) % 10_000_000_000
    return f"R-{numeric:010d}"


def build_mcp_actions_server(
    settings: MCPSettings,
    *,
    db_store: PostgresStore | None = None,
) -> tuple[MCPServer, Starlette]:
    """Create the mcp-actions MCPServer and Starlette ASGI app."""
    owns_db = db_store is None
    store: PostgresStore = db_store or PsycopgStore(
        settings.database_url,
        connect_timeout_seconds=settings.db_connect_timeout_seconds,
        statement_timeout_ms=settings.db_statement_timeout_ms,
    )

    mcp = create_mcp_server(
        SERVER_NAME,
        instructions=(
            "Controlled, idempotent ERP write actions. Only analyst and admin roles "
            "may create credit limit increase requests after human approval."
        ),
    )

    @mcp.tool()
    async def create_credit_request(
        account_id: str,
        requested_vnd: int,
        reason: str,
        idempotency_key: str,
    ) -> dict[str, Any]:
        """Create an idempotent credit limit increase request in ERP (`erp.credit_requests`).

        Allowed roles: analyst, admin ONLY (denied for viewer and research).
        Only invoke after human approval for explicit customer requests.
        Replaying with the exact same `idempotency_key` and payload returns the existing
        request without inserting a duplicate row (`idempotent_replay=True`).
        Reusing an `idempotency_key` with a different payload raises IDEMPOTENCY_CONFLICT.
        Args:
            account_id: Target CRM customer ID (`C-<digits>`, must exist in `crm.accounts`).
            requested_vnd: Requested new/increase amount in VND (integer, `0 < amount <= 5_000_000_000`).
            reason: Business justification (3..500 characters).
            idempotency_key: Stable idempotency key (8..80 characters).
        Returns:
            `{"request_id": "R-...", "status": "submitted", "created": bool, "idempotent_replay": bool}`.
        """

        async def _impl(_claims, _traceparent: str | None) -> dict[str, Any]:
            if not isinstance(account_id, str):
                raise ValidationError("account_id must be a string")
            clean_account_id = account_id.strip()
            if not ACCOUNT_ID_RE.match(clean_account_id):
                raise ValidationError(
                    "account_id must match pattern 'C-<digits>' (e.g. C-1001)"
                )

            if isinstance(requested_vnd, bool) or not isinstance(requested_vnd, int):
                raise ValidationError("requested_vnd must be an integer")
            if requested_vnd <= 0 or requested_vnd > MAX_REQUESTED_VND:
                raise ValidationError(
                    f"requested_vnd must be between 1 and {MAX_REQUESTED_VND}"
                )

            if not isinstance(reason, str):
                raise ValidationError("reason must be a string")
            clean_reason = reason.strip()
            if len(clean_reason) < 3 or len(clean_reason) > 500:
                raise ValidationError("reason must be between 3 and 500 characters")

            if not isinstance(idempotency_key, str):
                raise ValidationError("idempotency_key must be a string")
            clean_key = idempotency_key.strip()
            if len(clean_key) < 8 or len(clean_key) > 80:
                raise ValidationError(
                    "idempotency_key must be between 8 and 80 characters"
                )

            request_id = derive_request_id(clean_key)
            return store.create_credit_request(
                request_id=request_id,
                account_id=clean_account_id,
                requested_vnd=requested_vnd,
                reason=clean_reason,
                idempotency_key=clean_key,
            )

        return await run_authorized_tool(
            server_name=SERVER_NAME,
            tool_name="create_credit_request",
            settings=settings,
            fn=_impl,
        )

    shutdown_hooks = [store.close] if owns_db else []
    app = create_mcp_app(SERVER_NAME, mcp, on_shutdown=shutdown_hooks)
    return mcp, app


def create_app() -> Starlette:
    """ASGI factory configured from environment variables."""
    settings = MCPSettings.from_env(default_port=28114)
    _, app = build_mcp_actions_server(settings)
    return app


def main() -> None:
    """Run mcp-actions HTTP server."""
    logging.basicConfig(level=logging.INFO)
    settings = MCPSettings.from_env(default_port=28114)
    _, app = build_mcp_actions_server(settings)
    uvicorn.run(app, host=settings.mcp_host, port=settings.mcp_port, log_level="info")


if __name__ == "__main__":
    main()
