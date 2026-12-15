"""Luồng tài liệu -> Qdrant: docs_bronze -> docs_silver -> docs_contract -> docs_embed.

Hai loại kho:
- policy (lab): collection `docs` cố định, cập nhật tăng dần, xóa point không còn trong silver.
- legal: mỗi lô hợp lệ thành MỘT collection có phiên bản `<alias>__v<hash>`; kiểm bằng bộ câu hỏi
  chuẩn rồi mới chuyển alias (nguyên tử). Giữ bản trước để rollback. Đoạn vi phạm bị cách ly.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any

import duckdb
import pyarrow as pa

from pipeline import legal as legal_mod
from pipeline.config import Corpus, Settings
from pipeline.contracts import ContractViolation, load_contract, run_contract
from pipeline.storage import Lake
from pipeline.vectors import (Embedder, alias_target, ensure_collection, role_filter,
                              scroll_all, switch_alias, upsert)

BRONZE_SCHEMA = pa.schema([("doc_id", pa.string()), ("content_hash", pa.string()),
                           ("payload_json", pa.string()), ("first_seen_at", pa.string()),
                           ("airflow_run_id", pa.string())])
POLICY_FIELDS = ["doc_id", "title", "category", "min_role", "content", "content_hash"]
LEGAL_FIELDS = ["doc_id", "document_key", "title", "document_no", "issuer", "issued_date",
                "effective_from", "effective_to", "effective_status", "version", "source_url",
                "source_type", "checked_at", "checked_by", "verification_note", "min_role",
                "category", "article", "article_title", "clause", "point", "heading", "content",
                "search_text", "source_file", "content_hash"]
ROLE_RANK = {"viewer": 0, "analyst": 1, "admin": 2}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def allowed_roles(role: str) -> list[str]:
    rank = ROLE_RANK.get(role, 0)
    return [r for r, k in ROLE_RANK.items() if k <= rank]


def _sha(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


class DocumentFlow:
    def __init__(self, settings: Settings, lake: Lake, embedder: Embedder | None = None,
                 qdrant: Any = None) -> None:
        self.settings = settings
        self.lake = lake
        self.embedder = embedder
        self.qdrant = qdrant

    # ---------------- paths
    @staticmethod
    def _prefix(corpus: Corpus) -> str:
        return "documents" if corpus.name == "policies" else f"{corpus.name}_documents"

    def bronze_path(self, c: Corpus) -> str:
        return f"bronze/{self._prefix(c)}"

    def silver_path(self, c: Corpus) -> str:
        return f"silver/{self._prefix(c)}"

    @staticmethod
    def _state(c: Corpus, what: str) -> str:
        return f"state/docs_{c.name}_{what}.json"

    def fields(self, c: Corpus) -> list[str]:
        return POLICY_FIELDS if c.kind == "policy" else LEGAL_FIELDS

    # ---------------- source
    def read_source(self, c: Corpus) -> list[dict[str, Any]]:
        if c.kind == "policy":
            with c.source.open(encoding="utf-8") as fh:
                raw = json.load(fh)
            rows = []
            for d in raw:
                row = {"doc_id": d.get("id"), "title": d.get("title"), "category": d.get("category"),
                       "min_role": d.get("min_role"), "content": d.get("content")}
                row["content_hash"] = _sha(row)
                rows.append(row)
            return rows
        return legal_mod.load_corpus(c.source)

    # ---------------- steps
    def docs_bronze(self, c: Corpus, run_id: str) -> dict[str, Any]:
        rows = self.read_source(c)
        snapshot = [[r.get("doc_id"), r["content_hash"]] for r in rows]
        existing = self.lake.read(self.bronze_path(c))
        known = set() if existing is None else set(
            zip(existing.column("doc_id").to_pylist(), existing.column("content_hash").to_pylist()))
        now = utcnow().isoformat()
        new_rows, seen = [], set()
        for r in rows:
            key = (r.get("doc_id"), r["content_hash"])
            if key in known or key in seen:
                continue
            seen.add(key)
            new_rows.append({"doc_id": r.get("doc_id"), "content_hash": r["content_hash"],
                             "payload_json": json.dumps(r, ensure_ascii=False),
                             "first_seen_at": now, "airflow_run_id": run_id})
        if new_rows:
            self.lake.append(self.bronze_path(c), pa.Table.from_pylist(new_rows, schema=BRONZE_SCHEMA))
        previous = self.lake.read_json(self._state(c, "source")) or {}
        snapshot_changed = previous.get("snapshot") != snapshot
        if snapshot_changed:
            self.lake.write_json(self._state(c, "source"),
                                 {"snapshot": snapshot, "at": now, "airflow_run_id": run_id})
        return {"corpus": c.name, "changed": bool(new_rows) or snapshot_changed,
                "new_revisions": len(new_rows), "source_items": len(rows),
                "outputs": {self.bronze_path(c): len(new_rows)}}

    def docs_silver(self, c: Corpus, run_id: str) -> dict[str, Any]:
        state = self.lake.read_json(self._state(c, "source"))
        bronze = self.lake.read(self.bronze_path(c))
        if state is None or bronze is None:
            raise RuntimeError(f"Chưa có bronze cho kho {c.name}: chạy docs_bronze trước")
        payloads = {(d, h): p for d, h, p in zip(bronze.column("doc_id").to_pylist(),
                                                 bronze.column("content_hash").to_pylist(),
                                                 bronze.column("payload_json").to_pylist())}
        fields = self.fields(c)
        rows = []
        for doc_id, chash in state["snapshot"]:
            payload = json.loads(payloads[(doc_id, chash)])
            rows.append({f: None if payload.get(f) is None else str(payload.get(f)) for f in fields})
        schema = pa.schema([(f, pa.string()) for f in fields])
        table = pa.Table.from_pylist(rows, schema=schema)
        current = self.lake.read(self.silver_path(c))
        if current is not None and _sha(current.to_pylist()) == _sha(table.to_pylist()):
            return {"corpus": c.name, "changed": False, "rows": table.num_rows,
                    "silver_version": self.lake.version(self.silver_path(c)),
                    "outputs": {self.silver_path(c): table.num_rows}}
        version = self.lake.overwrite(self.silver_path(c), table)
        return {"corpus": c.name, "changed": True, "rows": table.num_rows, "silver_version": version,
                "outputs": {self.silver_path(c): table.num_rows}}

    def docs_contract(self, c: Corpus, run_id: str) -> dict[str, Any]:
        silver = self.lake.read(self.silver_path(c))
        if silver is None:
            raise RuntimeError(f"Chưa có silver cho kho {c.name}")
        con = duckdb.connect()
        con.register("docs", silver)
        result = run_contract(load_contract(self.settings.contracts_dir / c.contract), con)
        now = utcnow()
        version = self.lake.version(self.silver_path(c))
        report = {**result.report(), "corpus": c.name, "silver_version": version,
                  "airflow_run_id": run_id, "checked_at": now.isoformat()}
        report_key = f"contracts/{c.name}/{now:%Y%m%d}/{now:%H%M%S%f}.json"
        self.lake.write_json(report_key, report)
        quarantined = result.row_violations
        if quarantined:
            by_id = {r["doc_id"]: r for r in silver.to_pylist()}
            self.lake.write_json(f"quarantine/documents/{c.name}/{now:%Y%m%d}/{now:%H%M%S%f}.json", {
                "corpus": c.name, "airflow_run_id": run_id, "at": now.isoformat(),
                "items": [{"doc_id": d, "reasons": reasons,
                           "source_file": (by_id.get(d) or {}).get("source_file")}
                          for d, reasons in sorted(quarantined.items())]})
        valid = silver.num_rows - sum(1 for d in silver.column("doc_id").to_pylist()
                                      if (d or "<null>") in quarantined)
        ok = result.ok and valid > 0
        self.lake.write_json(self._state(c, "contract"), {
            "ok": ok, "silver_version": version, "quarantined": quarantined,
            "valid_rows": valid, "report_key": report_key, "checked_at": now.isoformat()})
        if not ok:
            failed = result.failed or [{"check": "no_valid_rows", "violations": 1}]
            raise ContractViolation(f"Kho {c.name} vi phạm contract: "
                                    + ", ".join(f["check"] for f in failed), failed, report_key)
        return {"corpus": c.name, "changed": True, "ok": True, "checks": len(result.checks),
                "valid_rows": valid, "quarantined": len(quarantined),
                "quarantined_ids": sorted(quarantined), "report_key": report_key, "outputs": {}}

    def _valid_rows(self, c: Corpus) -> list[dict[str, Any]]:
        state = self.lake.read_json(self._state(c, "contract")) or {}
        version = self.lake.version(self.silver_path(c))
        if not state.get("ok") or state.get("silver_version") != version:
            raise ContractViolation(f"Silver kho {c.name} chưa qua contract (hoặc đã đổi): không nạp",
                                    [{"check": "contract_gate", "violations": 1}])
        quarantined = set(state.get("quarantined") or {})
        rows = self.lake.read(self.silver_path(c)).to_pylist()
        return [r for r in rows if r["doc_id"] not in quarantined]

    def docs_embed(self, c: Corpus, run_id: str) -> dict[str, Any]:
        if self.embedder is None or self.qdrant is None:
            raise RuntimeError("Chưa cấu hình embedder/Qdrant")
        rows = self._valid_rows(c)
        if c.kind == "policy":
            return self._embed_policy(c, rows)
        return self._embed_legal(c, rows, run_id)

    # ---------------- policy (collection cố định)
    def _embed_policy(self, c: Corpus, rows: list[dict[str, Any]]) -> dict[str, Any]:
        client, name = self.qdrant, c.collection
        ensure_collection(client, name, self.embedder.dim)
        existing = {r.payload.get("doc_id"): (r.id, r.payload.get("content_hash"))
                    for r in scroll_all(client, name)}
        todo = [r for r in rows if existing.get(r["doc_id"], (None, None))[1] != r["content_hash"]]
        if todo:
            texts = [f"{r['title']}\n{r['content']}" for r in todo]
            # `id` giữ tương thích với payload cũ mà MCP có thể lọc theo.
            payloads = [{**r, "id": r["doc_id"]} for r in todo]
            upsert(client, name, payloads, self.embedder.embed(texts))
        keep = {r["doc_id"] for r in rows}
        stale = [pid for doc_id, (pid, _) in existing.items() if doc_id not in keep]
        if stale:
            from qdrant_client import models
            client.delete(name, points_selector=models.PointIdsList(points=stale), wait=True)
        count = client.count(name, exact=True).count
        return {"corpus": c.name, "changed": bool(todo or stale), "collection": name,
                "embedded": len(todo), "deleted": len(stale), "points": count,
                "outputs": {f"qdrant/{name}": count}}

    # ---------------- legal (collection có phiên bản + alias)
    def index_version(self, rows: list[dict[str, Any]]) -> str:
        model = f"{self.settings.embed_model}:{self.embedder.dim}" if self.embedder else ""
        return "v" + _sha([model, "content-first-v1"] + sorted(r["content_hash"] for r in rows))[:12]

    def _embed_legal(self, c: Corpus, rows: list[dict[str, Any]], run_id: str) -> dict[str, Any]:
        client, alias = self.qdrant, c.collection
        version = self.index_version(rows)
        target = f"{alias}__{version}"
        current = alias_target(client, alias)
        pinned = (self.lake.read_json(self._state(c, "versions")) or {}).get("pinned")
        if pinned and current:
            # Đang ghim bản rollback: không tự chuyển alias cho tới khi gọi /legal/unpin.
            count = client.count(current, exact=True).count
            return {"corpus": c.name, "changed": False, "alias": alias, "pinned": pinned,
                    "candidate_version": version, "points": count,
                    "note": "alias đang ghim bản rollback, bỏ qua chuyển phiên bản",
                    "outputs": {f"qdrant/{current}": count}}
        if current == target:
            count = client.count(target, exact=True).count
            return {"corpus": c.name, "changed": False, "alias": alias, "index_version": version,
                    "points": count, "outputs": {f"qdrant/{target}": count}}
        if client.collection_exists(target):
            client.delete_collection(target)  # ứng viên dở dang từ lần lỗi trước
        ensure_collection(client, target, self.embedder.dim)
        payloads = [{**{k: v for k, v in r.items() if k != "search_text"},
                     "id": r["doc_id"], "index_version": version} for r in rows]
        # Số điều và văn bản đã có trong payload để tra cứu theo bộ lọc.
        texts = [f"{row['article_title']}\n{row['content']}\n{row['heading']}" for row in rows]
        upsert(client, target, payloads, self.embedder.embed(texts))
        count = client.count(target, exact=True).count
        if count != len(rows):
            client.delete_collection(target)
            raise RuntimeError(f"Ứng viên {target} có {count} điểm, cần {len(rows)}")
        evaluation = self.evaluate(target) if c.name == "legal" else {"skipped": True, "passed": True}
        if not evaluation["passed"]:
            client.delete_collection(target)
            raise ContractViolation(
                f"Phiên bản ứng viên {version} không qua bộ câu hỏi chuẩn "
                f"({evaluation['pass_count']}/{evaluation['total']})",
                [{"check": "legal_eval", "violations": evaluation["total"] - evaluation["pass_count"],
                  "details": evaluation["cases"]}])
        switch_alias(client, alias, target)
        history = self.lake.read_json(self._state(c, "versions")) or {"versions": []}
        history["versions"].append({"index_version": version, "collection": target, "points": count,
                                    "previous": current, "activated_at": utcnow().isoformat(),
                                    "airflow_run_id": run_id, "evaluation": evaluation,
                                    "embed_model": self.settings.embed_model})
        history["active"] = target
        self.lake.write_json(self._state(c, "versions"), history)
        self._prune(c, keep={target, current} - {None})
        return {"corpus": c.name, "changed": True, "alias": alias, "index_version": version,
                "collection": target, "previous": current, "points": count,
                "evaluation": {k: evaluation[k] for k in ("passed", "pass_count", "total")
                               if k in evaluation}, "outputs": {f"qdrant/{target}": count}}

    def _prune(self, c: Corpus, keep: set[str]) -> None:
        prefix = f"{c.collection}__v"
        names = sorted((col.name for col in self.qdrant.get_collections().collections
                        if col.name.startswith(prefix)), reverse=True)
        history = (self.lake.read_json(self._state(c, "versions")) or {}).get("versions", [])
        recent = [h["collection"] for h in reversed(history)][: self.settings.legal_keep_versions]
        for name in names:
            if name not in keep and name not in recent:
                self.qdrant.delete_collection(name)

    def evaluate(self, collection: str) -> dict[str, Any]:
        path = self.settings.documents_dir / "legal_eval.json"
        if not path.exists():
            return {"skipped": True, "passed": True}
        spec = json.loads(path.read_text(encoding="utf-8"))
        top_k = int(spec.get("top_k", 5))
        cases = spec.get("cases", [])
        vectors = self.embedder.embed([case["question"] for case in cases]) if cases else []
        results, leaked = [], []
        forbidden = set(spec.get("must_not_see_as_viewer", []))
        for case, vec in zip(cases, vectors):
            hits = self.qdrant.query_points(collection, query=vec, limit=top_k, with_payload=True,
                                            query_filter=role_filter(allowed_roles("viewer"))).points
            got = [h.payload.get("doc_id") for h in hits]
            leaked.extend(d for d in got if d in forbidden)
            results.append({"id": case["id"], "ok": any(e in got for e in case["expect_any"]),
                            "expected": case["expect_any"], "got": got})
        passed_n = sum(r["ok"] for r in results)
        ratio = passed_n / len(results) if results else 1.0
        return {"passed": ratio >= float(spec.get("min_pass_ratio", 1.0)) and not leaked,
                "pass_count": passed_n, "total": len(results), "ratio": round(ratio, 3),
                "leaked_restricted": leaked, "cases": results}

    def legal_versions(self, c: Corpus) -> dict[str, Any]:
        history = self.lake.read_json(self._state(c, "versions")) or {"versions": []}
        live = []
        if self.qdrant is not None:
            prefix = f"{c.collection}__v"
            live = sorted(col.name for col in self.qdrant.get_collections().collections
                          if col.name.startswith(prefix))
            history["alias_target"] = alias_target(self.qdrant, c.collection)
        history["available_collections"] = live
        return history

    def rollback(self, c: Corpus, index_version: str) -> dict[str, Any]:
        target = f"{c.collection}__{index_version}"
        if not self.qdrant.collection_exists(target):
            raise LookupError(f"Không còn collection {target} để quay lại")
        previous = alias_target(self.qdrant, c.collection)
        switch_alias(self.qdrant, c.collection, target)
        history = self.lake.read_json(self._state(c, "versions")) or {"versions": []}
        history["versions"].append({"index_version": index_version, "collection": target,
                                    "previous": previous, "activated_at": utcnow().isoformat(),
                                    "rollback": True})
        history["active"] = target
        history["pinned"] = index_version
        self.lake.write_json(self._state(c, "versions"), history)
        return {"corpus": c.name, "alias": c.collection, "active": target, "previous": previous}

    def unpin(self, c: Corpus) -> dict[str, Any]:
        history = self.lake.read_json(self._state(c, "versions")) or {"versions": []}
        pinned = history.pop("pinned", None)
        self.lake.write_json(self._state(c, "versions"), history)
        return {"corpus": c.name, "unpinned": pinned}
