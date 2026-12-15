import dataclasses
import json
import shutil

import pytest

from conftest import MODULE, FakeEmbedder
from pipeline import legal
from pipeline.contracts import ContractViolation
from pipeline.documents import DocumentFlow, allowed_roles
from pipeline.vectors import alias_target, role_filter

STEPS = ("docs_bronze", "docs_silver", "docs_contract", "docs_embed")


def run(flow, corpus, run_id="r1"):
    return {s: getattr(flow, s)(corpus, run_id) for s in STEPS}


# ------------------------------------------------------------------ tách đoạn luật
def test_chunking_structure_and_verbatim():
    chunks = {c["doc_id"]: c for c in legal.load_corpus(MODULE / "documents" / "legal")}
    k2 = chunks["LAW-45-2019-QH14-D105-K2"]
    assert k2["article"] == "105" and k2["clause"] == "2" and k2["document_no"] == "45/2019/QH14"
    assert "không quá 10 giờ trong 01 ngày" in k2["content"]
    assert "Điều 105. Thời giờ làm việc bình thường" in k2["search_text"]
    # Điều không có khoản: clause None, không gán khoản 1
    assert chunks["LAW-45-2019-QH14-D106"]["clause"] is None
    # Điểm a, b, c nằm trong khoản 2 Điều 107 kèm câu dẫn
    k107 = chunks["LAW-45-2019-QH14-D107-K2"]["content"]
    assert k107.startswith("Người sử dụng lao động được sử dụng") and "\nc) " in k107
    # Hai văn bản cùng số Điều 105 nhưng khác mã
    assert chunks["LAW-10-2012-QH13-D105"]["document_no"] == "10/2012/QH13"


def test_content_hash_detects_metadata_change():
    doc = json.loads((MODULE / "documents/legal/blld-45-2019-qh14.json").read_text(encoding="utf-8"))
    h1 = legal.chunk_document(doc)[0]["content_hash"]
    doc["source_url"] = "https://vbpl.vn/khac"
    assert legal.chunk_document(doc)[0]["content_hash"] != h1


# ------------------------------------------------------------------ chính sách (lab)
def test_policy_corpus_to_qdrant_idempotent(settings, lake, qdrant):
    emb = FakeEmbedder()
    flow = DocumentFlow(settings, lake, emb, qdrant)
    c = settings.corpora["policies"]
    out = run(flow, c)
    assert out["docs_embed"]["points"] >= 40 and out["docs_embed"]["embedded"] >= 40
    again = run(flow, c, "r2")
    assert again["docs_bronze"]["changed"] is False and again["docs_embed"]["changed"] is False
    # viewer không thấy tài liệu analyst
    hits = qdrant.query_points("docs", query=emb.embed(["ngưỡng cảnh báo rủi ro nội bộ"])[0], limit=50,
                               query_filter=role_filter(allowed_roles("viewer"))).points
    assert "DOC-CREDIT-09" not in {h.payload["doc_id"] for h in hits}
    hits = qdrant.query_points("docs", query=emb.embed(["ngưỡng cảnh báo rủi ro nội bộ"])[0], limit=3,
                               query_filter=role_filter(allowed_roles("analyst"))).points
    assert hits[0].payload["doc_id"] == "DOC-CREDIT-09"


def test_policy_removed_doc_is_deleted(settings, lake, qdrant, tmp_path):
    docs = json.loads((MODULE / "documents/policies.json").read_text(encoding="utf-8"))
    src = tmp_path / "policies.json"
    src.write_text(json.dumps(docs, ensure_ascii=False), encoding="utf-8")
    c = dataclasses.replace(settings.corpora["policies"], source=src)
    flow = DocumentFlow(settings, lake, FakeEmbedder(), qdrant)
    run(flow, c)
    src.write_text(json.dumps(docs[:-1] + [{**docs[0], "id": "DOC-OPS-99"}][:0], ensure_ascii=False),
                   encoding="utf-8")
    out = run(flow, c, "r2")
    assert out["docs_embed"]["deleted"] == 1
    ids = {r.payload["doc_id"] for r in qdrant.scroll("docs", limit=200)[0]}
    assert docs[-1]["id"] not in ids


def test_policy_contract_blocks_bad_batch(settings, lake, qdrant, tmp_path):
    docs = json.loads((MODULE / "documents/policies.json").read_text(encoding="utf-8"))
    docs[0]["min_role"] = "superuser"
    src = tmp_path / "policies.json"
    src.write_text(json.dumps(docs, ensure_ascii=False), encoding="utf-8")
    c = dataclasses.replace(settings.corpora["policies"], source=src)
    flow = DocumentFlow(settings, lake, FakeEmbedder(), qdrant)
    flow.docs_bronze(c, "r"); flow.docs_silver(c, "r")
    with pytest.raises(ContractViolation):
        flow.docs_contract(c, "r")
    with pytest.raises(ContractViolation):
        flow.docs_embed(c, "r")
    assert not qdrant.collection_exists("docs")


# ------------------------------------------------------------------ kho pháp luật
@pytest.fixture
def legal_env(settings, lake, qdrant, tmp_path):
    src = tmp_path / "legal"
    shutil.copytree(MODULE / "documents" / "legal", src)
    c = dataclasses.replace(settings.corpora["legal"], source=src)
    return DocumentFlow(settings, lake, FakeEmbedder(), qdrant), c, src


def test_legal_all_verified_chunks_served(legal_env):
    flow, c, _ = legal_env
    out = run(flow, c)
    assert out["docs_contract"]["quarantined_ids"] == []
    served = {r.payload["doc_id"] for r in flow.qdrant.scroll(c.collection, limit=200)[0]}
    # Hai văn bản cùng có Điều 105 nhưng khác mã (ca L04)
    assert {"LAW-10-2012-QH13-D105", "LAW-45-2019-QH14-D105-K2"} <= served
    assert out["docs_embed"]["evaluation"]["passed"]


def test_legal_quarantine_missing_official_url(legal_env, lake):
    flow, c, src = legal_env
    path = src / "blld-10-2012-qh13.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["source_url"] = ""
    path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    out = run(flow, c)
    q = set(out["docs_contract"]["quarantined_ids"])
    assert "LAW-10-2012-QH13-D104-K1" in q and "LAW-45-2019-QH14-D105-K1" not in q
    served = {r.payload["doc_id"] for r in flow.qdrant.scroll(c.collection, limit=200)[0]}
    assert "LAW-10-2012-QH13-D105" not in served and "LAW-45-2019-QH14-D105-K2" in served
    assert lake.list_keys("quarantine/documents/legal")


def test_legal_viewer_cannot_see_internal_note(legal_env):
    flow, c, _ = legal_env
    run(flow, c)
    vec = flow.embedder.embed(["MẬT-NỘI-BỘ danh sách khách đang được tư vấn"])[0]
    viewer = flow.qdrant.query_points(c.collection, query=vec, limit=50,
                                      query_filter=role_filter(allowed_roles("viewer"))).points
    assert "NOTE-NOIBO-01-D1" not in {h.payload["doc_id"] for h in viewer}
    analyst = flow.qdrant.query_points(c.collection, query=vec, limit=1,
                                       query_filter=role_filter(allowed_roles("analyst"))).points
    assert analyst[0].payload["doc_id"] == "NOTE-NOIBO-01-D1"


def test_legal_version_switch_withdraw_and_rollback(legal_env):
    flow, c, src = legal_env
    first = run(flow, c)["docs_embed"]
    v1 = first["index_version"]
    assert alias_target(flow.qdrant, c.collection) == f"{c.collection}__{v1}"
    assert run(flow, c, "same")["docs_embed"]["changed"] is False   # nạp lại không đổi

    # Rút khoản 2, 3 Điều 111 khỏi kho (khoản 1 vẫn còn nên bộ câu hỏi chuẩn vẫn đạt)
    path = src / "blld-45-2019-qh14.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    for a in doc["articles"]:
        if a["article"] == "111":
            a["clauses"] = [k for k in a["clauses"] if k["clause"] == "1"]
    path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    second = run(flow, c, "withdraw")["docs_embed"]
    assert second["changed"] and second["previous"] == f"{c.collection}__{v1}"
    served = {r.payload["doc_id"] for r in flow.qdrant.scroll(c.collection, limit=200)[0]}
    assert "LAW-45-2019-QH14-D111-K1" in served
    assert not served & {"LAW-45-2019-QH14-D111-K2", "LAW-45-2019-QH14-D111-K3"}

    # Quay lại bản trước: khoản 2 tái hiện; DAG kế tiếp không ghi đè vì đang ghim
    flow.rollback(c, v1)
    served = {r.payload["doc_id"] for r in flow.qdrant.scroll(c.collection, limit=200)[0]}
    assert "LAW-45-2019-QH14-D111-K2" in served
    assert run(flow, c, "after-rollback")["docs_embed"]["changed"] is False
    flow.unpin(c)
    assert run(flow, c, "unpinned")["docs_embed"]["index_version"] == second["index_version"]


def test_legal_eval_blocks_bad_version(legal_env):
    """Rút hẳn Điều 111 làm trượt câu hỏi chuẩn E06: phiên bản mới bị chặn, alias giữ bản cũ."""
    flow, c, src = legal_env
    v1 = run(flow, c)["docs_embed"]["index_version"]
    path = src / "blld-45-2019-qh14.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["articles"] = [a for a in doc["articles"] if a["article"] != "111"]
    path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(ContractViolation, match="bộ câu hỏi chuẩn"):
        run(flow, c, "bad")
    assert alias_target(flow.qdrant, c.collection) == f"{c.collection}__{v1}"
    served = {r.payload["doc_id"] for r in flow.qdrant.scroll(c.collection, limit=200)[0]}
    assert "LAW-45-2019-QH14-D111-K1" in served


def test_legal_test_corpus_is_separate(settings, lake, qdrant):
    flow = DocumentFlow(settings, lake, FakeEmbedder(), qdrant)
    run(flow, settings.corpora["legal_test"])
    run(flow, settings.corpora["legal"])
    main = {r.payload["doc_id"] for r in qdrant.scroll("legal_vn", limit=200)[0]}
    test = {r.payload["doc_id"] for r in qdrant.scroll("legal_vn_test", limit=200)[0]}
    assert "TEST-INJECT-01-D105" in test and "TEST-INJECT-01-D105" not in main
