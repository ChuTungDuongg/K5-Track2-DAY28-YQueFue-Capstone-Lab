"""Lớp lưu trữ lakehouse: bảng Delta + file JSON trên MinIO (s3://lake) hoặc thư mục cục bộ (test).

Mọi trạng thái của pipeline nằm ở đây (Delta/MinIO), container pipeline không giữ trạng thái.
"""

from __future__ import annotations

import json
from typing import Any

import pyarrow as pa
import pyarrow.fs as pafs
from deltalake import DeltaTable, write_deltalake

from pipeline.config import Settings


class Lake:
    def __init__(self, root: str, *, settings: Settings | None = None) -> None:
        self.root = root.rstrip("/")
        self.is_s3 = self.root.startswith("s3://")
        if self.is_s3:
            assert settings is not None
            endpoint = settings.s3_endpoint
            scheme = "https" if endpoint.startswith("https") else "http"
            self.fs = pafs.S3FileSystem(
                access_key=settings.s3_access_key,
                secret_key=settings.s3_secret_key,
                endpoint_override=endpoint.split("://", 1)[-1],
                scheme=scheme,
                region=settings.s3_region,
            )
            self._fs_root = self.root[len("s3://"):]
            self.storage_options: dict[str, str] = {
                "AWS_ENDPOINT_URL": endpoint,
                "AWS_ACCESS_KEY_ID": settings.s3_access_key,
                "AWS_SECRET_ACCESS_KEY": settings.s3_secret_key,
                "AWS_REGION": settings.s3_region,
                "AWS_ALLOW_HTTP": "true" if scheme == "http" else "false",
                # MinIO một node: không có DynamoDB lock; pipeline chạy tuần tự (max_active_runs=1).
                "AWS_S3_ALLOW_UNSAFE_RENAME": "true",
            }
        else:
            self.fs = pafs.LocalFileSystem()
            self._fs_root = self.root
            self.storage_options = {}

    @classmethod
    def from_settings(cls, settings: Settings) -> "Lake":
        return cls(settings.lake_uri, settings=settings)

    # ---------------- Delta ----------------
    def uri(self, path: str) -> str:
        return f"{self.root}/{path.strip('/')}"

    def exists(self, path: str) -> bool:
        return DeltaTable.is_deltatable(self.uri(path), storage_options=self.storage_options or None)

    def _table(self, path: str, version: int | None = None) -> DeltaTable | None:
        if not self.exists(path):
            return None
        return DeltaTable(self.uri(path), version=version,
                          storage_options=self.storage_options or None)

    def version(self, path: str) -> int | None:
        table = self._table(path)
        return None if table is None else table.version()

    def read(self, path: str, version: int | None = None) -> pa.Table | None:
        table = self._table(path, version)
        return None if table is None else table.to_pyarrow_table()

    def append(self, path: str, data: pa.Table) -> int:
        write_deltalake(self.uri(path), data, mode="append",
                        storage_options=self.storage_options or None)
        return self.version(path)  # type: ignore[return-value]

    def overwrite(self, path: str, data: pa.Table) -> int:
        write_deltalake(self.uri(path), data, mode="overwrite", schema_mode="overwrite",
                        storage_options=self.storage_options or None)
        return self.version(path)  # type: ignore[return-value]

    # ---------------- JSON objects ----------------
    def _p(self, key: str) -> str:
        return f"{self._fs_root}/{key.strip('/')}"

    def write_json(self, key: str, obj: Any) -> None:
        path = self._p(key)
        if not self.is_s3:
            self.fs.create_dir(path.rsplit("/", 1)[0], recursive=True)
        data = json.dumps(obj, ensure_ascii=False, indent=2, default=str).encode("utf-8")
        with self.fs.open_output_stream(path) as out:
            out.write(data)

    def read_json(self, key: str) -> Any | None:
        path = self._p(key)
        info = self.fs.get_file_info(path)
        if info.type != pafs.FileType.File:
            return None
        with self.fs.open_input_stream(path) as inp:
            return json.loads(inp.read().decode("utf-8"))

    def list_keys(self, prefix: str) -> list[str]:
        """Liệt kê key (tương đối với root) dưới prefix, sắp xếp tăng dần."""
        base = self._p(prefix)
        info = self.fs.get_file_info(base)
        if info.type == pafs.FileType.NotFound:
            return []
        selector = pafs.FileSelector(base, recursive=True, allow_not_found=True)
        root_len = len(self._fs_root) + 1
        keys = [i.path.replace("\\", "/")[root_len:] for i in self.fs.get_file_info(selector)
                if i.type == pafs.FileType.File]
        return sorted(keys)
