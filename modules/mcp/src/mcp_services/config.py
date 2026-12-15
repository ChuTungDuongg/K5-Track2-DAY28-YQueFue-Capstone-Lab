"""Environment-backed configuration for the three MCP servers."""

from __future__ import annotations

import os
from dataclasses import dataclass

from mcp_services.errors import ValidationError

ALLOWED_DOC_MIN_ROLES = frozenset({"viewer", "analyst", "admin"})


def _parse_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw.strip())
    except ValueError as exc:
        raise ValidationError(f"Environment variable {name} must be an integer") from exc


def _parse_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return float(raw.strip())
    except ValueError as exc:
        raise ValidationError(f"Environment variable {name} must be a number") from exc


@dataclass(frozen=True)
class MCPSettings:
    """Configuration shared across mcp-data, mcp-knowledge, and mcp-actions."""

    jwt_secret: str = ""
    jwt_issuer: str = "vin-day28"

    database_url: str = "postgresql://agent_app:agent_app@postgres:5432/capstone"
    db_connect_timeout_seconds: int = 5
    db_statement_timeout_ms: int = 10_000

    pipeline_url: str = "http://pipeline:28116"
    pipeline_token: str = ""

    litellm_url: str = "http://litellm:4000"
    litellm_api_key: str = ""
    embed_model: str = "embed"
    embed_dim: int = 384

    qdrant_url: str = "http://qdrant:6333"
    qdrant_api_key: str = ""
    qdrant_collection: str = "docs"
    legal_alias: str = "legal_vn"
    research_allowed_min_roles_raw: str = "viewer"

    mcp_host: str = "0.0.0.0"
    mcp_port: int = 28112
    request_timeout_seconds: float = 15.0

    @classmethod
    def from_env(cls, default_port: int = 28112) -> MCPSettings:
        """Load settings from environment variables."""
        return cls(
            jwt_secret=os.getenv("JWT_SECRET", ""),
            jwt_issuer=os.getenv("JWT_ISSUER", "vin-day28").strip() or "vin-day28",
            database_url=os.getenv(
                "DATABASE_URL",
                "postgresql://agent_app:agent_app@postgres:5432/capstone",
            ),
            db_connect_timeout_seconds=_parse_int("DB_CONNECT_TIMEOUT_SECONDS", 5),
            db_statement_timeout_ms=_parse_int("DB_STATEMENT_TIMEOUT_MS", 10_000),
            pipeline_url=os.getenv("PIPELINE_URL", "http://pipeline:28116").rstrip("/"),
            pipeline_token=os.getenv("PIPELINE_TOKEN", ""),
            litellm_url=os.getenv("LITELLM_URL", "http://litellm:4000").rstrip("/"),
            litellm_api_key=os.getenv("LITELLM_API_KEY", ""),
            embed_model=os.getenv("EMBED_MODEL", "embed").strip() or "embed",
            embed_dim=_parse_int("EMBED_DIM", 384),
            qdrant_url=os.getenv("QDRANT_URL", "http://qdrant:6333").rstrip("/"),
            qdrant_api_key=os.getenv("QDRANT_API_KEY", ""),
            qdrant_collection=os.getenv("QDRANT_COLLECTION", "docs").strip() or "docs",
            legal_alias=os.getenv("LEGAL_ALIAS", "legal_vn").strip() or "legal_vn",
            research_allowed_min_roles_raw=os.getenv(
                "RESEARCH_ALLOWED_MIN_ROLES", "viewer"
            ),
            mcp_host=os.getenv("MCP_HOST", "0.0.0.0"),
            mcp_port=_parse_int("MCP_PORT", default_port),
            request_timeout_seconds=_parse_float("REQUEST_TIMEOUT_SECONDS", 15.0),
        )

    def research_allowed_min_roles(self) -> tuple[str, ...]:
        """Parse and validate allowed document min_roles for the research role."""
        parts = [
            item.strip().lower()
            for item in self.research_allowed_min_roles_raw.split(",")
            if item.strip()
        ]
        if not parts:
            return ("viewer",)
        invalid = [item for item in parts if item not in ALLOWED_DOC_MIN_ROLES]
        if invalid:
            raise ValidationError(
                f"Invalid RESEARCH_ALLOWED_MIN_ROLES entries: {', '.join(invalid)}"
            )
        deduped: list[str] = []
        for item in parts:
            if item not in deduped:
                deduped.append(item)
        return tuple(deduped)
