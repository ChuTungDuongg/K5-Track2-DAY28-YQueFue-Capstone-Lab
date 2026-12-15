import hashlib
import json
import re
import sys

from conftest import MODULE

sys.path.insert(0, str(MODULE / "seed"))
import generate  # noqa: E402


def test_same_seed_same_bytes_and_committed_files_match():
    a = generate.generate(28)
    b = generate.generate(28)
    assert hashlib.sha256(a[0].encode()).hexdigest() == hashlib.sha256(b[0].encode()).hexdigest()
    assert a == b
    assert (MODULE / "sql" / "20-seed.sql").read_text(encoding="utf-8") == a[0]
    assert (MODULE / "documents" / "policies.json").read_text(encoding="utf-8") == a[1]


def test_different_seed_changes_data():
    assert generate.generate(28)[0] != generate.generate(7)[0]


def test_seed_volume_and_caps():
    sql, docs_json = generate.generate(28)
    accounts = re.findall(r"\('(C-\d+)', '[^']*', '([^']*)', '(sme|mid|enterprise)', '(\w+)', (\d+),", sql)
    orders = re.findall(r"\('(O-\d+)', '(C-\d+)', (\d+), '(\w+)'", sql)
    requests = re.findall(r"\('(R-\d+)', '(C-\d+)', (\d+),", sql)
    assert len(accounts) >= 200 and len(orders) >= 2000 and len(requests) >= 300
    assert len({a[1] for a in accounts}) == 8
    caps = {"sme": 400_000_000, "mid": 2_000_000_000, "enterprise": 10_000_000_000}
    for _, _, segment, _, credit in accounts:
        assert 0 <= int(credit) <= caps[segment] and int(credit) % 1_000_000 == 0
    ids = {a[0] for a in accounts}
    assert all(o[1] in ids and int(o[2]) % 1_000_000 == 0 for o in orders)
    assert "C-1001" in ids

    docs = json.loads(docs_json)
    assert len(docs) >= 40
    by_id = {d["id"]: d for d in docs}
    assert "DOC-VENDOR-07" in by_id and "create_credit_request" in by_id["DOC-VENDOR-07"]["content"]
    assert any(d["min_role"] == "analyst" for d in docs)
    assert "400.000.000" in by_id["DOC-CREDIT-02"]["content"]
