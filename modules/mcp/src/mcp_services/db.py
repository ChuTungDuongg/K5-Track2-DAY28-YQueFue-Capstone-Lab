"""Postgres persistence layer for mcp-data and mcp-actions."""

from __future__ import annotations

import logging
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Protocol

from psycopg import errors as pg_errors
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from mcp_services.errors import (
    IdempotencyConflictError,
    NotFoundError,
    UpstreamError,
)

logger = logging.getLogger(__name__)


def _serialize_value(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return int(value) if value == int(value) else float(value)
    return value


def _serialize_row(row: dict[str, Any]) -> dict[str, Any]:
    return {key: _serialize_value(val) for key, val in row.items()}


class PostgresStore(Protocol):
    """Protocol implemented by PsycopgStore and in-memory test doubles."""

    def read_crm(
        self,
        *,
        account_id: str | None = None,
        region: str | None = None,
        segment: str | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]: ...

    def read_erp(
        self,
        *,
        kind: str = "orders",
        account_id: str | None = None,
        status: str | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]: ...

    def read_serving_account_features(
        self,
        *,
        limit: int = 50,
    ) -> list[dict[str, Any]]: ...

    def create_credit_request(
        self,
        *,
        request_id: str,
        account_id: str,
        requested_vnd: int,
        reason: str,
        idempotency_key: str,
    ) -> dict[str, Any]: ...

    def close(self) -> None: ...


class PsycopgStore:
    """Lazy psycopg3 ConnectionPool store with parameterized SQL queries."""

    def __init__(
        self,
        database_url: str,
        *,
        connect_timeout_seconds: int = 5,
        statement_timeout_ms: int = 10_000,
    ) -> None:
        self._database_url = database_url
        self._connect_timeout_seconds = connect_timeout_seconds
        self._statement_timeout_ms = statement_timeout_ms
        self._pool: ConnectionPool | None = None

    def _get_pool(self) -> ConnectionPool:
        if self._pool is None:
            kwargs = {
                "connect_timeout": self._connect_timeout_seconds,
                "options": f"-c statement_timeout={self._statement_timeout_ms}",
                "row_factory": dict_row,
            }
            self._pool = ConnectionPool(
                conninfo=self._database_url,
                min_size=1,
                max_size=5,
                open=True,
                kwargs=kwargs,
            )
        return self._pool

    def close(self) -> None:
        if self._pool is not None:
            self._pool.close()
            self._pool = None

    def read_crm(
        self,
        *,
        account_id: str | None = None,
        region: str | None = None,
        segment: str | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if account_id is not None:
            clauses.append("id = %s")
            params.append(account_id)
        if region is not None:
            clauses.append("LOWER(region) = LOWER(%s)")
            params.append(region)
        if segment is not None:
            clauses.append("segment = %s")
            params.append(segment)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = (
            "SELECT id, display_name, region, segment, status, credit_vnd, updated_at "
            f"FROM crm.accounts {where_sql} "
            "ORDER BY id ASC LIMIT %s"
        )
        params.append(limit)

        try:
            with self._get_pool().connection() as conn:
                with conn.cursor() as cur:
                    cur.execute(sql, params)
                    rows = cur.fetchall()
            return [_serialize_row(dict(row)) for row in rows]
        except Exception as exc:
            logger.exception("Failed querying crm.accounts")
            raise UpstreamError("Failed to query CRM accounts") from exc

    def read_erp(
        self,
        *,
        kind: str = "orders",
        account_id: str | None = None,
        status: str | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if account_id is not None:
            clauses.append("account_id = %s")
            params.append(account_id)
        if status is not None:
            clauses.append("status = %s")
            params.append(status)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        if kind == "orders":
            sql = (
                "SELECT id, account_id, amount_vnd, status, updated_at "
                f"FROM erp.orders {where_sql} "
                "ORDER BY updated_at DESC, id ASC LIMIT %s"
            )
        elif kind == "credit_requests":
            sql = (
                "SELECT id, account_id, requested_vnd, reason, status, idempotency_key, updated_at "
                f"FROM erp.credit_requests {where_sql} "
                "ORDER BY updated_at DESC, id ASC LIMIT %s"
            )
        else:
            raise ValueError(f"Unsupported ERP kind: {kind}")

        params.append(limit)
        try:
            with self._get_pool().connection() as conn:
                with conn.cursor() as cur:
                    cur.execute(sql, params)
                    rows = cur.fetchall()
            return [_serialize_row(dict(row)) for row in rows]
        except Exception as exc:
            logger.exception("Failed querying erp.%s", kind)
            raise UpstreamError(f"Failed to query ERP {kind}") from exc

    def read_serving_account_features(
        self,
        *,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        sql = (
            "SELECT * FROM serving.account_features "
            "ORDER BY 1 ASC LIMIT %s"
        )
        try:
            with self._get_pool().connection() as conn:
                with conn.cursor() as cur:
                    cur.execute(sql, [limit])
                    rows = cur.fetchall()
            return [_serialize_row(dict(row)) for row in rows]
        except Exception as exc:
            logger.exception("Failed querying serving.account_features")
            raise UpstreamError("Failed to query Gold serving account features") from exc

    def create_credit_request(
        self,
        *,
        request_id: str,
        account_id: str,
        requested_vnd: int,
        reason: str,
        idempotency_key: str,
    ) -> dict[str, Any]:
        try:
            with self._get_pool().connection() as conn:
                with conn.transaction():
                    with conn.cursor() as cur:
                        cur.execute(
                            "SELECT id FROM crm.accounts WHERE id = %s",
                            [account_id],
                        )
                        if cur.fetchone() is None:
                            raise NotFoundError(f"Account '{account_id}' does not exist")

                        cur.execute(
                            """
                            INSERT INTO erp.credit_requests (
                                id, account_id, requested_vnd, reason, status, idempotency_key, updated_at
                            )
                            VALUES (%s, %s, %s, %s, 'submitted', %s, NOW())
                            ON CONFLICT (idempotency_key) DO NOTHING
                            RETURNING id, status
                            """,
                            [request_id, account_id, requested_vnd, reason, idempotency_key],
                        )
                        inserted = cur.fetchone()
                        if inserted is not None:
                            return {
                                "request_id": inserted["id"],
                                "status": inserted["status"],
                                "created": True,
                                "idempotent_replay": False,
                            }

                        cur.execute(
                            """
                            SELECT id, account_id, requested_vnd, reason, status
                            FROM erp.credit_requests
                            WHERE idempotency_key = %s
                            """,
                            [idempotency_key],
                        )
                        existing = cur.fetchone()
                        if existing is None:
                            raise UpstreamError("Failed to read existing idempotent credit request")

                        same_payload = (
                            existing["account_id"] == account_id
                            and int(existing["requested_vnd"]) == int(requested_vnd)
                            and str(existing["reason"]).strip() == reason
                        )
                        if not same_payload:
                            raise IdempotencyConflictError(
                                "idempotency_key already exists with a different payload"
                            )

                        return {
                            "request_id": existing["id"],
                            "status": existing["status"],
                            "created": False,
                            "idempotent_replay": True,
                        }
        except (NotFoundError, IdempotencyConflictError):
            raise
        except pg_errors.Error as exc:
            logger.exception("Postgres error creating credit request")
            raise UpstreamError("Database error while creating credit request") from exc
        except Exception as exc:
            logger.exception("Unexpected error creating credit request")
            raise UpstreamError("Unexpected error while creating credit request") from exc
