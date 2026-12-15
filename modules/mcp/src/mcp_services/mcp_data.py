"""mcp-data: Read-only MCP server for CRM, ERP, Gold facts, dataset schemas, and lineage."""

from __future__ import annotations

import logging
import re
from typing import Any, Protocol

import httpx
import uvicorn
from mcp.server.mcpserver import MCPServer
from starlette.applications import Starlette

from mcp_services.config import MCPSettings
from mcp_services.db import PostgresStore, PsycopgStore
from mcp_services.errors import NotFoundError, UpstreamError, ValidationError
from mcp_services.server_base import (
    create_mcp_app,
    create_mcp_server,
    run_authorized_tool,
)

logger = logging.getLogger(__name__)

SERVER_NAME = "mcp-data"
ACCOUNT_ID_RE = re.compile(r"^C-\d+$")
VALID_SEGMENTS = frozenset({"sme", "mid", "enterprise"})
VALID_ERP_KINDS = frozenset({"orders", "credit_requests"})
VALID_ORDER_STATUSES = frozenset({"draft", "confirmed", "paid"})
VALID_CREDIT_STATUSES = frozenset({"submitted", "approved", "rejected"})
VALID_GOLD_VIEWS = frozenset({"account_facts", "region_summary"})

DATASET_CATALOG: dict[str, dict[str, Any]] = {
    "crm.accounts": {
        "layer": "source_postgres",
        "description": "Khách hàng doanh nghiệp trong CRM (bắt buộc làm nguồn đối chiếu mã khách hàng).",
        "columns": [
            "id (PK, C-xxxx)",
            "display_name",
            "region",
            "segment (sme|mid|enterprise)",
            "status (active|paused|pending)",
            "credit_vnd (bigint >= 0)",
            "updated_at",
        ],
        "constraints": {
            "segment_credit_ceilings_vnd": {
                "sme": 400_000_000,
                "mid": 2_000_000_000,
                "enterprise": 10_000_000_000,
            }
        },
        "allowed_roles": ["viewer", "analyst", "admin"],
    },
    "erp.orders": {
        "layer": "source_postgres",
        "description": "Đơn hàng thiết bị văn phòng trong ERP (dữ liệu nhạy cảm, không cấp cho viewer).",
        "columns": [
            "id (PK, O-...)",
            "account_id (FK -> crm.accounts.id)",
            "amount_vnd (bigint >= 0)",
            "status (draft|confirmed|paid)",
            "updated_at",
        ],
        "allowed_roles": ["analyst", "admin"],
    },
    "erp.credit_requests": {
        "layer": "source_postgres",
        "description": "Yêu cầu nâng hạn mức tín dụng trong ERP (dữ liệu nhạy cảm, không cấp cho viewer).",
        "columns": [
            "id (PK, R-<số>)",
            "account_id (FK -> crm.accounts.id)",
            "requested_vnd (bigint > 0)",
            "reason",
            "status (submitted|approved|rejected)",
            "idempotency_key (UNIQUE)",
            "updated_at",
        ],
        "allowed_roles": ["analyst", "admin"],
    },
    "gold.account_facts": {
        "layer": "lakehouse_gold",
        "description": "Tổng hợp theo từng khách hàng tại phiên bản Gold đã công bố (kèm gold_version).",
        "columns": [
            "account_id",
            "display_name",
            "region",
            "segment",
            "credit_vnd",
            "confirmed_orders_count",
            "confirmed_total_vnd",
            "open_credit_requests_count",
            "gold_version",
        ],
        "allowed_roles": ["viewer", "analyst", "admin"],
    },
    "gold.region_summary": {
        "layer": "lakehouse_gold",
        "description": "Tổng hợp doanh thu xác nhận và hạn mức theo vùng địa lý từ Gold.",
        "columns": [
            "region",
            "accounts_count",
            "confirmed_orders_count",
            "confirmed_total_vnd",
            "total_credit_vnd",
        ],
        "allowed_roles": ["viewer", "analyst", "admin"],
    },
    "docs": {
        "layer": "qdrant_vector",
        "description": "Kho tài liệu chính sách nội bộ tiếng Việt trong Qdrant (lọc theo min_role).",
        "fields": ["doc_id", "title", "category", "min_role", "content"],
        "allowed_roles": ["viewer", "analyst", "admin", "research"],
    },
}

DATASET_ALIASES: dict[str, str] = {
    "accounts": "crm.accounts",
    "orders": "erp.orders",
    "credit_requests": "erp.credit_requests",
    "account_facts": "gold.account_facts",
    "gold/account_facts": "gold.account_facts",
    "region_summary": "gold.region_summary",
    "gold/region_summary": "gold.region_summary",
}


class PipelineClient(Protocol):
    """Protocol for calling the Lakehouse Pipeline HTTP API."""

    async def get_publication(self, traceparent: str | None = None) -> dict[str, Any]: ...

    async def get_facts(
        self, account_id: str, traceparent: str | None = None
    ) -> dict[str, Any]: ...

    async def get_region_summary(
        self, traceparent: str | None = None
    ) -> dict[str, Any] | list[dict[str, Any]]: ...

    async def get_tables(
        self, traceparent: str | None = None
    ) -> dict[str, Any] | list[dict[str, Any]]: ...

    async def get_lineage_events(
        self, limit: int, traceparent: str | None = None
    ) -> dict[str, Any] | list[dict[str, Any]]: ...

    async def aclose(self) -> None: ...


class HttpPipelineClient:
    """Async HTTP client for Pipeline API."""

    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        timeout_seconds: float = 15.0,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._token = token
        self._client = httpx.AsyncClient(
            base_url=self._base_url,
            timeout=timeout_seconds,
        )

    def _headers(self, traceparent: str | None = None) -> dict[str, str]:
        headers: dict[str, str] = {}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        if traceparent:
            headers["traceparent"] = traceparent
        return headers

    async def _get_json(
        self,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        traceparent: str | None = None,
        not_found_message: str | None = None,
    ) -> Any:
        try:
            resp = await self._client.get(
                path,
                params=params,
                headers=self._headers(traceparent),
            )
        except httpx.HTTPError as exc:
            logger.warning("Pipeline HTTP error on GET %s: %s", path, type(exc).__name__)
            raise UpstreamError("Pipeline service is unreachable") from exc

        if resp.status_code == 404:
            raise NotFoundError(not_found_message or f"Resource not found on pipeline: {path}")
        if resp.status_code >= 400:
            raise UpstreamError(f"Pipeline API returned HTTP {resp.status_code} on {path}")
        try:
            return resp.json()
        except ValueError as exc:
            raise UpstreamError(f"Pipeline API returned invalid JSON on {path}") from exc

    async def get_publication(self, traceparent: str | None = None) -> dict[str, Any]:
        data = await self._get_json("/publication", traceparent=traceparent)
        if not isinstance(data, dict):
            raise UpstreamError("Pipeline /publication returned unexpected payload")
        return data

    async def get_facts(
        self, account_id: str, traceparent: str | None = None
    ) -> dict[str, Any]:
        data = await self._get_json(
            f"/facts/{account_id}",
            traceparent=traceparent,
            not_found_message=f"Gold facts not found for account '{account_id}'",
        )
        if not isinstance(data, dict):
            raise UpstreamError("Pipeline /facts returned unexpected payload")
        return data

    async def get_region_summary(
        self, traceparent: str | None = None
    ) -> dict[str, Any] | list[dict[str, Any]]:
        return await self._get_json("/gold/region_summary", traceparent=traceparent)

    async def get_tables(
        self, traceparent: str | None = None
    ) -> dict[str, Any] | list[dict[str, Any]]:
        return await self._get_json("/tables", traceparent=traceparent)

    async def get_lineage_events(
        self, limit: int, traceparent: str | None = None
    ) -> dict[str, Any] | list[dict[str, Any]]:
        return await self._get_json(
            "/lineage/events",
            params={"limit": limit},
            traceparent=traceparent,
        )

    async def aclose(self) -> None:
        await self._client.aclose()


def _validate_account_id(account_id: str) -> str:
    cleaned = account_id.strip()
    if not ACCOUNT_ID_RE.match(cleaned):
        raise ValidationError("account_id must match pattern 'C-<digits>' (e.g. C-1001)")
    return cleaned


def _validate_limit(limit: int, *, minimum: int = 1, maximum: int = 100) -> int:
    if isinstance(limit, bool) or not isinstance(limit, int):
        raise ValidationError("limit must be an integer")
    if limit < minimum or limit > maximum:
        raise ValidationError(f"limit must be between {minimum} and {maximum}")
    return limit


def _extract_list(payload: Any, candidate_keys: tuple[str, ...]) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        for key in candidate_keys:
            value = payload.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
    raise UpstreamError("Pipeline returned unexpected list format")


def build_mcp_data_server(
    settings: MCPSettings,
    *,
    db_store: PostgresStore | None = None,
    pipeline_client: PipelineClient | None = None,
) -> tuple[MCPServer, Starlette]:
    """Create the mcp-data MCPServer and Starlette ASGI app."""
    owns_db = db_store is None
    owns_pipeline = pipeline_client is None
    store: PostgresStore = db_store or PsycopgStore(
        settings.database_url,
        connect_timeout_seconds=settings.db_connect_timeout_seconds,
        statement_timeout_ms=settings.db_statement_timeout_ms,
    )
    pipeline: PipelineClient = pipeline_client or HttpPipelineClient(
        settings.pipeline_url,
        settings.pipeline_token,
        timeout_seconds=settings.request_timeout_seconds,
    )

    mcp = create_mcp_server(
        SERVER_NAME,
        instructions=(
            "Read-only access to CRM accounts, ERP orders/credit requests, "
            "published Gold lakehouse metrics, dataset schemas, and OpenLineage events."
        ),
    )

    @mcp.tool()
    async def describe_dataset(name: str | None = None) -> dict[str, Any]:
        """Describe available CRM, ERP, Gold, and policy document datasets.

        Allowed roles: viewer, analyst, admin, research.
        Args:
            name: Optional dataset name (e.g. 'crm.accounts', 'erp.orders',
                'erp.credit_requests', 'gold.account_facts', 'gold.region_summary', 'docs').
                Omit to list all datasets.
        Returns:
            Schema catalog and live Lakehouse table/publication status when available.
        """

        async def _impl(_claims, traceparent: str | None) -> dict[str, Any]:
            resolved_name: str | None = None
            if name is not None:
                cleaned = name.strip()
                if not cleaned:
                    raise ValidationError("name must not be empty when provided")
                resolved_name = DATASET_ALIASES.get(cleaned, cleaned)
                if resolved_name not in DATASET_CATALOG:
                    raise ValidationError(
                        f"Unknown dataset '{name}'. Valid datasets: {', '.join(sorted(DATASET_CATALOG))}"
                    )

            live_tables: Any = None
            publication: dict[str, Any] | None = None
            pipeline_status = "ok"
            try:
                live_tables = await pipeline.get_tables(traceparent=traceparent)
                publication = await pipeline.get_publication(traceparent=traceparent)
            except UpstreamError:
                pipeline_status = "unavailable"

            datasets = (
                {resolved_name: DATASET_CATALOG[resolved_name]}
                if resolved_name is not None
                else DATASET_CATALOG
            )
            return {
                "datasets": datasets,
                "pipeline_status": pipeline_status,
                "publication": publication,
                "live_tables": live_tables,
            }

        return await run_authorized_tool(
            server_name=SERVER_NAME,
            tool_name="describe_dataset",
            settings=settings,
            fn=_impl,
        )

    @mcp.tool()
    async def read_crm(
        account_id: str | None = None,
        region: str | None = None,
        segment: str | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        """Read customer account records from CRM (`crm.accounts`).

        Allowed roles: viewer, analyst, admin.
        Args:
            account_id: Optional exact customer ID (`C-<digits>`, e.g. `C-1001`).
            region: Optional region filter (case-insensitive exact match).
            segment: Optional customer segment (`sme`, `mid`, or `enterprise`).
            limit: Maximum rows to return (1..100, default 20).
        Returns:
            Matching CRM account rows with display_name, region, segment, status, credit_vnd.
        """

        async def _impl(_claims, _traceparent: str | None) -> dict[str, Any]:
            clean_id = _validate_account_id(account_id) if account_id is not None else None
            clean_region: str | None = None
            if region is not None:
                clean_region = region.strip()
                if not clean_region or len(clean_region) > 100:
                    raise ValidationError("region must be 1..100 characters")
            clean_segment: str | None = None
            if segment is not None:
                clean_segment = segment.strip().lower()
                if clean_segment not in VALID_SEGMENTS:
                    raise ValidationError(
                        f"segment must be one of: {', '.join(sorted(VALID_SEGMENTS))}"
                    )
            clean_limit = _validate_limit(limit)

            rows = store.read_crm(
                account_id=clean_id,
                region=clean_region,
                segment=clean_segment,
                limit=clean_limit,
            )
            return {
                "source": "crm.accounts",
                "count": len(rows),
                "rows": rows,
            }

        return await run_authorized_tool(
            server_name=SERVER_NAME,
            tool_name="read_crm",
            settings=settings,
            fn=_impl,
        )

    @mcp.tool()
    async def read_erp(
        account_id: str | None = None,
        kind: str = "orders",
        status: str | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        """Read ERP orders (`erp.orders`) or credit limit requests (`erp.credit_requests`).

        Allowed roles: analyst, admin ONLY (denied for viewer and research).
        Args:
            account_id: Optional customer ID filter (`C-<digits>`).
            kind: ERP table to query: `'orders'` (default) or `'credit_requests'`.
            status: Optional status filter (`draft|confirmed|paid` for orders;
                `submitted|approved|rejected` for credit_requests).
            limit: Maximum rows to return (1..100, default 20).
        Returns:
            Matching ERP rows ordered by most recently updated.
        """

        async def _impl(_claims, _traceparent: str | None) -> dict[str, Any]:
            clean_kind = kind.strip().lower() if isinstance(kind, str) else ""
            if clean_kind not in VALID_ERP_KINDS:
                raise ValidationError("kind must be 'orders' or 'credit_requests'")

            clean_id = _validate_account_id(account_id) if account_id is not None else None
            clean_status: str | None = None
            if status is not None:
                clean_status = status.strip().lower()
                allowed_statuses = (
                    VALID_ORDER_STATUSES
                    if clean_kind == "orders"
                    else VALID_CREDIT_STATUSES
                )
                if clean_status not in allowed_statuses:
                    raise ValidationError(
                        f"Invalid status '{status}' for kind '{clean_kind}'. "
                        f"Expected one of: {', '.join(sorted(allowed_statuses))}"
                    )
            clean_limit = _validate_limit(limit)

            rows = store.read_erp(
                kind=clean_kind,
                account_id=clean_id,
                status=clean_status,
                limit=clean_limit,
            )
            return {
                "source": f"erp.{clean_kind}",
                "kind": clean_kind,
                "count": len(rows),
                "rows": rows,
            }

        return await run_authorized_tool(
            server_name=SERVER_NAME,
            tool_name="read_erp",
            settings=settings,
            fn=_impl,
        )

    @mcp.tool()
    async def query_gold(
        view: str = "account_facts",
        account_id: str | None = None,
    ) -> dict[str, Any]:
        """Query published Gold lakehouse metrics (`account_facts` or `region_summary`).

        Allowed roles: viewer, analyst, admin. Always includes `gold_version` from the
        published manifest so answers can cite the exact Gold version.
        Args:
            view: `'account_facts'` (default) or `'region_summary'`.
            account_id: Customer ID (`C-<digits>`). Required for single-customer facts lookup;
                when omitted on `account_facts`, returns top published serving rows.
        Returns:
            Published Gold data alongside `gold_version` and `published_at`.
        """

        async def _impl(_claims, traceparent: str | None) -> dict[str, Any]:
            clean_view = view.strip().lower() if isinstance(view, str) else ""
            if clean_view not in VALID_GOLD_VIEWS:
                raise ValidationError("view must be 'account_facts' or 'region_summary'")

            clean_id = _validate_account_id(account_id) if account_id is not None else None
            publication = await pipeline.get_publication(traceparent=traceparent)
            gold_version = publication.get("gold_version")
            published_at = publication.get("published_at")

            if clean_view == "account_facts":
                if clean_id is not None:
                    facts = await pipeline.get_facts(clean_id, traceparent=traceparent)
                    effective_version = (
                        gold_version
                        if gold_version is not None
                        else facts.get("gold_version")
                    )
                    return {
                        "view": "account_facts",
                        "gold_version": effective_version,
                        "published_at": published_at,
                        "data": facts,
                    }

                rows = store.read_serving_account_features(limit=50)
                return {
                    "view": "account_facts",
                    "gold_version": gold_version,
                    "published_at": published_at,
                    "count": len(rows),
                    "rows": rows,
                }

            summary_payload = await pipeline.get_region_summary(traceparent=traceparent)
            rows = _extract_list(summary_payload, ("rows", "regions", "items", "data"))
            return {
                "view": "region_summary",
                "gold_version": gold_version,
                "published_at": published_at,
                "count": len(rows),
                "rows": rows,
            }

        return await run_authorized_tool(
            server_name=SERVER_NAME,
            tool_name="query_gold",
            settings=settings,
            fn=_impl,
        )

    @mcp.tool()
    async def get_lineage(limit: int = 10) -> dict[str, Any]:
        """Get recent OpenLineage pipeline run events and current published Gold version.

        Allowed roles: viewer, analyst, admin.
        Args:
            limit: Maximum number of recent lineage events to return (1..100, default 10).
        Returns:
            Current `gold_version`, `published_at`, and recent lineage events.
        """

        async def _impl(_claims, traceparent: str | None) -> dict[str, Any]:
            clean_limit = _validate_limit(limit)
            publication = await pipeline.get_publication(traceparent=traceparent)
            events_payload = await pipeline.get_lineage_events(
                clean_limit, traceparent=traceparent
            )
            events = _extract_list(events_payload, ("events", "items", "rows", "data"))
            return {
                "gold_version": publication.get("gold_version"),
                "published_at": publication.get("published_at"),
                "count": len(events),
                "events": events,
            }

        return await run_authorized_tool(
            server_name=SERVER_NAME,
            tool_name="get_lineage",
            settings=settings,
            fn=_impl,
        )

    shutdown_hooks = []
    if owns_pipeline:
        shutdown_hooks.append(pipeline.aclose)
    if owns_db:
        shutdown_hooks.append(store.close)

    app = create_mcp_app(SERVER_NAME, mcp, on_shutdown=shutdown_hooks)
    return mcp, app


def create_app() -> Starlette:
    """ASGI factory configured from environment variables."""
    settings = MCPSettings.from_env(default_port=28112)
    _, app = build_mcp_data_server(settings)
    return app


def main() -> None:
    """Run mcp-data HTTP server."""
    logging.basicConfig(level=logging.INFO)
    settings = MCPSettings.from_env(default_port=28112)
    _, app = build_mcp_data_server(settings)
    uvicorn.run(app, host=settings.mcp_host, port=settings.mcp_port, log_level="info")


if __name__ == "__main__":
    main()
