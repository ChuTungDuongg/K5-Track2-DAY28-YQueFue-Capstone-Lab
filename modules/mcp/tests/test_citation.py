from mcp_services.mcp_knowledge import _normalize_doc_payload


def test_citation_roundtrip_for_search_and_lookup():
    citation = {"document_number": "TEST-09", "article": "7", "clause": "1"}
    payload = {"doc_id": "DOC-TEST", "citation": citation, "private": "excluded"}
    for score in (None, 0.81):
        document = _normalize_doc_payload(payload, score=score)
        assert document["citation"] == citation
        assert "private" not in document
    assert "citation" not in _normalize_doc_payload({"doc_id": "DOC-TEST"})
