"""Cấu hình đọc từ biến môi trường. Không có giá trị bí mật mặc định."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

MODULE_DIR = Path(__file__).resolve().parent.parent

# Trần hạn mức theo phân khúc (DATA-SPEC, DOC-CREDIT-02).
SEGMENT_CAP_VND = {"sme": 400_000_000, "mid": 2_000_000_000, "enterprise": 10_000_000_000}

# Topic Debezium: <topic.prefix>.<schema>.<table>
SOURCE_TABLES = {
    "accounts": "crm.accounts",
    "orders": "erp.orders",
    "credit_requests": "erp.credit_requests",
}


@dataclass(frozen=True)
class Corpus:
    """Một kho tài liệu nạp vào Qdrant."""

    name: str
    kind: str                 # "policy" (lab, collection cố định) | "legal" (có phiên bản + alias)
    source: Path              # file JSON (policy) hoặc thư mục JSON (legal)
    collection: str           # collection (policy) hoặc alias (legal)
    contract: str             # file YAML trong contracts/


def _env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


@dataclass(frozen=True)
class Settings:
    pipeline_token: str = ""
    lake_uri: str = "s3://lake"
    s3_endpoint: str = "http://minio:9000"
    s3_access_key: str = ""
    s3_secret_key: str = ""
    s3_region: str = "us-east-1"

    kafka_bootstrap: str = "kafka:9092"
    topic_prefix: str = "vin"
    bronze_max_records: int = 50_000
    bronze_poll_seconds: float = 5.0

    serving_dsn: str = ""

    litellm_url: str = "http://litellm:4000"
    litellm_api_key: str = ""
    embed_model: str = "embed"
    embed_dim: int = 384
    embed_batch: int = 16

    qdrant_url: str = "http://qdrant:6333"
    qdrant_api_key: str = ""
    legal_keep_versions: int = 3

    documents_dir: Path = MODULE_DIR / "documents"
    contracts_dir: Path = MODULE_DIR / "contracts"
    corpora: dict[str, Corpus] = field(default_factory=dict)

    @classmethod
    def from_env(cls) -> "Settings":
        docs_dir = Path(_env("DOCUMENTS_DIR") or MODULE_DIR / "documents")
        contracts_dir = Path(_env("CONTRACTS_DIR") or MODULE_DIR / "contracts")
        corpora = {
            "policies": Corpus("policies", "policy", docs_dir / "policies.json",
                               _env("QDRANT_COLLECTION", "docs") or "docs", "documents.yaml"),
            "legal": Corpus("legal", "legal", docs_dir / "legal",
                            _env("LEGAL_ALIAS", "legal_vn") or "legal_vn", "legal.yaml"),
            # Tập kiểm thử riêng (L08): không bao giờ trộn vào alias đang phục vụ.
            "legal_test": Corpus("legal_test", "legal", docs_dir / "legal_test",
                                 _env("LEGAL_TEST_ALIAS", "legal_vn_test") or "legal_vn_test", "legal.yaml"),
        }
        return cls(
            pipeline_token=_env("PIPELINE_TOKEN"),
            lake_uri=_env("LAKE_URI", "s3://lake").rstrip("/"),
            s3_endpoint=_env("S3_ENDPOINT", "http://minio:9000"),
            s3_access_key=_env("S3_ACCESS_KEY"),
            s3_secret_key=_env("S3_SECRET_KEY"),
            s3_region=_env("S3_REGION", "us-east-1"),
            kafka_bootstrap=_env("KAFKA_BOOTSTRAP", "kafka:9092"),
            topic_prefix=_env("CDC_TOPIC_PREFIX", "vin"),
            bronze_max_records=int(_env("BRONZE_MAX_RECORDS", "50000")),
            bronze_poll_seconds=float(_env("BRONZE_POLL_SECONDS", "5")),
            serving_dsn=_env("SERVING_DSN"),
            litellm_url=_env("LITELLM_URL", "http://litellm:4000").rstrip("/"),
            litellm_api_key=_env("LITELLM_API_KEY"),
            embed_model=_env("EMBED_MODEL", "embed"),
            embed_dim=int(_env("EMBED_DIM", "384")),
            embed_batch=int(_env("EMBED_BATCH", "16")),
            qdrant_url=_env("QDRANT_URL", "http://qdrant:6333").rstrip("/"),
            qdrant_api_key=_env("QDRANT_API_KEY"),
            legal_keep_versions=int(_env("LEGAL_KEEP_VERSIONS", "3")),
            documents_dir=docs_dir,
            contracts_dir=contracts_dir,
            corpora=corpora,
        )

    def topic(self, table: str) -> str:
        return f"{self.topic_prefix}.{SOURCE_TABLES[table]}"
