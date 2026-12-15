from unittest.mock import Mock

from mcp_services.mcp_knowledge import QdrantClientStore, _normalize_doc_payload


def test_citation_roundtrip_for_search_and_lookup():
    citation = {"document_number": "TEST-09", "article": "7", "clause": "1"}
    payload = {"doc_id": "DOC-TEST", "citation": citation, "private": "excluded"}
    for score in (None, 0.81):
        document = _normalize_doc_payload(payload, score=score)
        assert document["citation"] == citation
        assert "private" not in document
    assert "citation" not in _normalize_doc_payload({"doc_id": "DOC-TEST"})


def test_legal_search_and_lookup_use_versioned_alias_and_role_filter(monkeypatch):
    payload = {"doc_id": "LAW-TEST-D7-K1", "category": "legal", "min_role": "viewer",
               "document_no": "TEST-09", "article": "7", "clause": "1", "index_version": "revision"}
    point = Mock(payload=payload, score=0.81)
    client = Mock()
    client.query_points.return_value = Mock(points=[point])
    client.scroll.side_effect = [([], None), ([point], None)]
    store = QdrantClientStore("http://qdrant", collection="docs", legal_alias="law-alias")
    monkeypatch.setattr(store, "_get_client", lambda: client)

    hit, = store.search([0.1], allowed_roles=("viewer",), top_k=1, category="legal",
                        query_text="Điều 7 khoản 1 văn bản 45/2019/qh14")
    query = client.query_points.call_args.kwargs
    assert query["collection_name"] == "law-alias"
    assert query["query_filter"].must[0].match.any == ["viewer"]
    assert {condition.key: condition.match.value for condition in query["query_filter"].must[1:]} == {
        "category": "legal", "document_no": "45/2019/QH14", "article": "7", "clause": "1",
    }

    doc = store.get_by_doc_id(payload["doc_id"], allowed_roles=("viewer",))
    assert doc["citation"] == hit["citation"]
    assert doc["citation"]["document_number"] == "TEST-09"
    assert doc["citation"]["index_version"] == "revision"
    lookups = [call.kwargs for call in client.scroll.call_args_list]
    assert [lookup["collection_name"] for lookup in lookups] == ["docs", "law-alias"]
    assert all(lookup["scroll_filter"].must[0].match.any == ["viewer"] for lookup in lookups)
