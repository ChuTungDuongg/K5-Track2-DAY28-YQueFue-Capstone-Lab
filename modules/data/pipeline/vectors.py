"""Embedding qua LiteLLM (alias `embed`) và ghi Qdrant."""

from __future__ import annotations

import math
import uuid
from typing import Any, Protocol, Sequence

import httpx
from qdrant_client import QdrantClient, models

from pipeline.config import Settings

POINT_NS = uuid.UUID("6f0b8c1e-2c1f-4c8e-9b7a-28d0a7a5e028")


def point_id(doc_id: str) -> str:
    """ID point xác định từ doc_id -> nạp lại không tạo point trùng."""
    return str(uuid.uuid5(POINT_NS, doc_id))


class EmbeddingError(RuntimeError):
    pass


class Embedder(Protocol):
    dim: int

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


class LiteLLMEmbedder:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.dim = settings.embed_dim

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        out: list[list[float]] = []
        headers = {"Authorization": f"Bearer {self.settings.litellm_api_key}"} \
            if self.settings.litellm_api_key else {}
        with httpx.Client(base_url=self.settings.litellm_url, timeout=60) as client:
            for i in range(0, len(texts), self.settings.embed_batch):
                batch = list(texts[i:i + self.settings.embed_batch])
                try:
                    resp = client.post("/v1/embeddings", headers=headers,
                                       json={"model": self.settings.embed_model, "input": batch})
                except httpx.HTTPError as exc:
                    raise EmbeddingError(f"LiteLLM không kết nối được: {type(exc).__name__}") from exc
                if resp.status_code >= 400:
                    raise EmbeddingError(f"LiteLLM /v1/embeddings trả HTTP {resp.status_code}")
                data = sorted(resp.json().get("data", []), key=lambda d: d.get("index", 0))
                out.extend(validate_vectors(batch, [d.get("embedding") for d in data], self.dim))
        return out


def validate_vectors(batch: Sequence[str], vectors: list[Any], dim: int) -> list[list[float]]:
    if len(vectors) != len(batch):
        raise EmbeddingError(f"Số vector {len(vectors)} khác số câu {len(batch)}")
    result = []
    for vec in vectors:
        if not isinstance(vec, list) or len(vec) != dim:
            got = len(vec) if isinstance(vec, list) else type(vec).__name__
            raise EmbeddingError(f"Vector sai số chiều: cần {dim}, nhận {got}")
        floats = [float(x) for x in vec]
        if not all(math.isfinite(x) for x in floats):
            raise EmbeddingError("Vector chứa giá trị không hữu hạn")
        result.append(floats)
    return result


def make_qdrant(settings: Settings) -> QdrantClient:
    return QdrantClient(url=settings.qdrant_url, api_key=settings.qdrant_api_key or None, timeout=30)


KEYWORD_INDEXES = ["doc_id", "id", "category", "min_role", "document_no", "article", "clause",
                   "effective_status", "version", "content_hash"]


def ensure_collection(client: QdrantClient, name: str, dim: int) -> None:
    if not client.collection_exists(name):
        client.create_collection(
            collection_name=name,
            vectors_config=models.VectorParams(size=dim, distance=models.Distance.COSINE))
    for field in KEYWORD_INDEXES:
        try:
            client.create_payload_index(name, field_name=field,
                                        field_schema=models.PayloadSchemaType.KEYWORD)
        except Exception:  # đã có index, hoặc chế độ local không hỗ trợ
            pass


def scroll_all(client: QdrantClient, name: str) -> list[models.Record]:
    records, offset = [], None
    while True:
        batch, offset = client.scroll(name, limit=256, offset=offset, with_payload=True,
                                      with_vectors=False)
        records.extend(batch)
        if offset is None:
            return records


def upsert(client: QdrantClient, name: str, docs: list[dict[str, Any]],
           vectors: list[list[float]]) -> None:
    for i in range(0, len(docs), 128):
        client.upsert(name, wait=True, points=[
            models.PointStruct(id=point_id(d["doc_id"]), vector=v, payload=d)
            for d, v in zip(docs[i:i + 128], vectors[i:i + 128])])


def alias_target(client: QdrantClient, alias: str) -> str | None:
    for item in client.get_aliases().aliases:
        if item.alias_name == alias:
            return item.collection_name
    return None


def switch_alias(client: QdrantClient, alias: str, collection: str) -> None:
    """Chuyển alias nguyên tử: xóa + tạo trong MỘT lệnh."""
    ops: list[Any] = []
    if alias_target(client, alias) is not None:
        ops.append(models.DeleteAliasOperation(delete_alias=models.DeleteAlias(alias_name=alias)))
    ops.append(models.CreateAliasOperation(
        create_alias=models.CreateAlias(collection_name=collection, alias_name=alias)))
    client.update_collection_aliases(change_aliases_operations=ops)


def role_filter(allowed_roles: Sequence[str]) -> models.Filter:
    return models.Filter(must=[models.FieldCondition(
        key="min_role", match=models.MatchAny(any=list(allowed_roles)))])
