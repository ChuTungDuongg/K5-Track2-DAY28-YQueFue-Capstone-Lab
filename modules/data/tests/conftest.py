from __future__ import annotations

import dataclasses
import hashlib
import json
import math
import re
import sys
import unicodedata
from pathlib import Path
from typing import Any

import pytest

MODULE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(MODULE))

from pipeline.config import Settings  # noqa: E402
from pipeline.lakehouse import CdcRecord  # noqa: E402
from pipeline.storage import Lake  # noqa: E402


class FakeSource:
    """Mô phỏng topic Debezium (JSON converter không schema)."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.topics: dict[str, list[CdcRecord]] = {}

    def emit(self, table: str, op: str, key_id: str, after: dict[str, Any] | None,
             ts_ms: int = 1_765_000_000_000) -> None:
        topic = self.settings.topic(table)
        log = self.topics.setdefault(topic, [])
        value = {"before": None, "after": after, "op": op, "source": {"ts_ms": ts_ms}, "ts_ms": ts_ms}
        log.append(CdcRecord(topic, len(log), json.dumps({"id": key_id}).encode(),
                             json.dumps(value).encode()))
        if op == "d":  # Debezium gửi tombstone sau delete
            log.append(CdcRecord(topic, len(log), json.dumps({"id": key_id}).encode(), None))

    def emit_raw(self, table: str, key: bytes | None, value: bytes | None) -> None:
        topic = self.settings.topic(table)
        log = self.topics.setdefault(topic, [])
        log.append(CdcRecord(topic, len(log), key, value))

    def fetch(self, start_offsets: dict[str, int], max_records: int) -> list[CdcRecord]:
        out = []
        for topic, start in start_offsets.items():
            out.extend(r for r in self.topics.get(topic, []) if r.offset >= start)
        return out[:max_records]


class FakeServing:
    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any]] = {}
        self.calls = 0

    def publish(self, rows, gold_version, published_at) -> None:
        self.calls += 1
        self.rows = {r["account_id"]: {**r, "gold_version": gold_version} for r in rows}


class FakeEmbedder:
    """Embedding giả: bag-of-words băm vào 384 chiều, chuẩn hóa L2. Xác định, không cần mạng."""

    dim = 384

    def __init__(self) -> None:
        self.calls = 0

    def embed(self, texts):
        self.calls += 1
        out = []
        for text in texts:
            vec = [0.0] * self.dim
            words = re.findall(r"\w+", unicodedata.normalize("NFC", text.lower()))
            for w in words + [f"{a}_{b}" for a, b in zip(words, words[1:])]:
                h = int(hashlib.md5(w.encode()).hexdigest(), 16)
                vec[h % self.dim] += 1.0
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            out.append([v / norm for v in vec])
        return out


@pytest.fixture
def settings(tmp_path) -> Settings:
    base = Settings.from_env()
    return dataclasses.replace(base, lake_uri=str(tmp_path / "lake"), pipeline_token="t" * 32,
                               documents_dir=MODULE / "documents", contracts_dir=MODULE / "contracts")


@pytest.fixture
def lake(settings) -> Lake:
    Path(settings.lake_uri).mkdir(parents=True, exist_ok=True)
    return Lake(settings.lake_uri)


@pytest.fixture
def qdrant():
    from qdrant_client import QdrantClient
    client = QdrantClient(":memory:")
    yield client
    client.close()
