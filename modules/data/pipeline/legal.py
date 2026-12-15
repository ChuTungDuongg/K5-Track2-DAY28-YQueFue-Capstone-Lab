"""Tách văn bản pháp luật theo cấu trúc Điều -> Khoản (điểm giữ trong khoản) và chuẩn hóa.

Module thuần Python (chỉ thư viện chuẩn) để có thể chạy độc lập, kể cả trên Modal:

    python -m pipeline.legal modules/data/documents/legal > chunks.json

Nguyên tắc:
- `content` giữ NGUYÊN VĂN (chỉ bỏ khoảng trắng thừa ở đầu/cuối dòng). Đây là bản để đối chiếu.
- `search_text` mới chuẩn hóa Unicode NFC + gộp khoảng trắng, kèm tên văn bản/số hiệu/tên điều.
- Không có khoản thì `clause = None` (không gán mặc định khoản 1). Điểm nằm trong nội dung khoản.
- `doc_id` ổn định theo văn bản + vị trí: LAW-45-2019-QH14-D105-K2. Phiên bản ở trường `version`.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
import unicodedata
from pathlib import Path
from typing import Any

DOC_FIELDS = ["title", "document_no", "issuer", "issued_date", "effective_from", "effective_to",
              "effective_status", "version", "source_url", "source_type", "checked_at",
              "checked_by", "verification_note", "min_role"]


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFC", text)
    return re.sub(r"\s+", " ", text).strip()


def _clean_verbatim(text: str) -> str:
    text = unicodedata.normalize("NFC", text)
    return "\n".join(line.strip() for line in text.strip().splitlines())


def _clause_content(clause: dict[str, Any]) -> str:
    parts = []
    if clause.get("intro"):
        parts.append(clause["intro"])
    if clause.get("text"):
        parts.append(clause["text"])
    for point in clause.get("points", []) or []:
        parts.append(f"{point['point']}) {point['text']}")
    return _clean_verbatim("\n".join(parts))


def content_hash(chunk: dict[str, Any]) -> str:
    """Hash mọi trường nội dung + siêu dữ liệu (đổi URL/hiệu lực cũng là thay đổi)."""
    keys = sorted(k for k in chunk if k not in {"content_hash", "search_text"})
    canonical = json.dumps({k: chunk[k] for k in keys}, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def chunk_document(doc: dict[str, Any]) -> list[dict[str, Any]]:
    key = doc.get("document_key") or ""
    base = {f: doc.get(f) for f in DOC_FIELDS}
    base["category"] = "legal"
    chunks = []
    for art in doc.get("articles", []):
        article = str(art.get("article", "")).strip() or None
        heading = f"Điều {article}. {art.get('title', '')}".strip() if article else ""
        clauses = art.get("clauses") or []
        units = ([(str(c.get("clause")).strip() if c.get("clause") is not None else None,
                   _clause_content(c)) for c in clauses]
                 if clauses else [(None, _clean_verbatim(art.get("text", "")))])
        for clause, content in units:
            doc_id = f"{key}-D{article}" + (f"-K{clause}" if clause else "") if key and article else None
            chunk = {
                **base,
                "doc_id": doc_id,
                "document_key": key,
                "article": article,
                "article_title": art.get("title"),
                "clause": clause,
                "point": None,
                "heading": heading,
                "content": content,
            }
            location = f"{heading}" + (f", khoản {clause}" if clause else "")
            chunk["search_text"] = normalize(
                f"{doc.get('title', '')} số {doc.get('document_no', '')}. {location}. {content}")
            chunk["content_hash"] = content_hash(chunk)
            chunks.append(chunk)
    return chunks


def load_corpus(source: Path) -> list[dict[str, Any]]:
    files = sorted(source.glob("*.json")) if source.is_dir() else [source]
    chunks: list[dict[str, Any]] = []
    for path in files:
        with path.open(encoding="utf-8") as fh:
            doc = json.load(fh)
        for chunk in chunk_document(doc):
            chunk["source_file"] = path.name
            chunks.append(chunk)
    return chunks


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("documents/legal")
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    json.dump(load_corpus(target), sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")
