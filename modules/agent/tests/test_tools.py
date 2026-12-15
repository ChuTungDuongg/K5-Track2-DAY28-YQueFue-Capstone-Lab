import hashlib

from agent_api.tools import ACCOUNT_RE, idempotency_key, short_name


def test_account_id_shape():
    assert ACCOUNT_RE.match("C-1001")
    assert not ACCOUNT_RE.match("N/A")
    assert not ACCOUNT_RE.match("c-1001")


def test_idempotency_stable():
    a = idempotency_key("analyst:t1", "C-1", 100, "ly do")
    b = idempotency_key("analyst:t1", "C-1", 100, "ly do")
    c = idempotency_key("analyst:t1", "C-1", 101, "ly do")
    assert a == b
    assert a != c
    assert 8 <= len(a) <= 80
    raw = "analyst:t1|C-1|100|ly do"
    assert a == hashlib.sha256(raw.encode()).hexdigest()[:32]


def test_short_tool_names():
    assert short_name("read_crm") == "read_crm"
    assert short_name("mcp_data-read_crm") == "read_crm"
