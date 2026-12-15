import duckdb
import pytest

from conftest import FakeServing, FakeSource
from pipeline.contracts import ContractViolation
from pipeline.lakehouse import BRONZE, MANIFEST, Lakehouse, SILVER


def acc(i, segment="sme", credit=100_000_000, region="Hà Nội", status="active"):
    return {"id": f"C-{i}", "display_name": f"Công ty TNHH Thử {i}", "region": region,
            "segment": segment, "status": status, "credit_vnd": credit,
            "updated_at": "2026-12-01T08:00:00Z"}


def order(i, account, amount, status):
    return {"id": f"O-{i}", "account_id": account, "amount_vnd": amount, "status": status,
            "updated_at": "2026-12-01T08:00:00Z"}


def req(i, account, status="submitted"):
    return {"id": f"R-{i}", "account_id": account, "requested_vnd": 50_000_000, "reason": "Mở rộng",
            "status": status, "idempotency_key": f"seed-key-{i:05d}",
            "updated_at": "2026-12-01T08:00:00Z"}


@pytest.fixture
def env(settings, lake):
    src, serving = FakeSource(settings), FakeServing()
    src.emit("accounts", "r", "C-1001", acc(1001))
    src.emit("accounts", "r", "C-1002", acc(1002, "mid", 1_500_000_000, "Đà Nẵng"))
    src.emit("orders", "r", "O-1", order(1, "C-1001", 10_000_000, "confirmed"))
    src.emit("orders", "r", "O-2", order(2, "C-1001", 20_000_000, "paid"))
    src.emit("orders", "r", "O-3", order(3, "C-1001", 99_000_000, "draft"))
    src.emit("orders", "r", "O-4", order(4, "C-1002", 7_000_000, "paid"))
    src.emit("credit_requests", "r", "R-1", req(1, "C-1001"))
    src.emit("credit_requests", "r", "R-2", req(2, "C-1002", "approved"))
    return Lakehouse(settings, lake, source=src, serving=serving), src, serving


def run_all(lh, run="run-1"):
    out = {"bronze": lh.bronze(run)}
    if not out["bronze"]["changed"]:
        return out
    for step in ("silver", "contract", "gold", "publish"):
        out[step] = getattr(lh, step)(run)
    return out


def facts(lh):
    manifest, table = lh.published_facts()
    return manifest, {r["account_id"]: r for r in table.to_pylist()}


def test_full_run_and_definition(env):
    lh, _, serving = env
    out = run_all(lh)
    assert out["bronze"]["rows"] == 8
    manifest, f = facts(lh)
    # confirmed_total = confirmed + paid (không tính draft)
    assert f["C-1001"]["confirmed_total_vnd"] == 30_000_000
    assert f["C-1001"]["confirmed_orders"] == 2 and f["C-1001"]["open_requests"] == 1
    assert f["C-1002"]["confirmed_total_vnd"] == 7_000_000 and f["C-1002"]["open_requests"] == 0
    assert serving.rows["C-1001"]["gold_version"] == manifest["gold_version"]
    # Gold khớp SQL trực tiếp trên Silver
    orders = lh.lake.read(SILVER["orders"])
    con = duckdb.connect(); con.register("orders", orders)
    direct = con.execute("SELECT sum(amount_vnd) FROM orders WHERE account_id='C-1001' "
                         "AND status IN ('confirmed','paid')").fetchone()[0]
    assert direct == f["C-1001"]["confirmed_total_vnd"]


def test_replay_no_duplicates_gold_unchanged(env):
    lh, _, serving = env
    run_all(lh)
    v1 = lh.publication()["gold_version"]
    rows_before = lh.lake.read(BRONZE).num_rows
    assert lh.bronze("run-1")["changed"] is False          # cùng lượt, không sự kiện mới
    assert lh.lake.read(BRONZE).num_rows == rows_before
    for step in ("silver", "contract", "gold", "publish"):  # replay toàn bộ
        getattr(lh, step)("run-1")
    assert lh.publication()["gold_version"] == v1
    assert serving.calls == 1


def test_change_source_publishes_new_version(env):
    lh, src, _ = env
    run_all(lh)
    v1 = lh.publication()["gold_version"]
    src.emit("accounts", "u", "C-1001", acc(1001, credit=200_000_000))
    run_all(lh, "run-2")
    manifest, f = facts(lh)
    assert manifest["gold_version"] > v1 and f["C-1001"]["credit_vnd"] == 200_000_000


def test_cap_violation_keeps_published_gold_then_recovers(env):
    lh, src, _ = env
    run_all(lh)
    v1 = lh.publication()["gold_version"]
    src.emit("accounts", "u", "C-1001", acc(1001, credit=500_000_000))  # sme > 400 triệu
    lh.bronze("bad"); lh.silver("bad")
    with pytest.raises(ContractViolation) as exc:
        lh.contract("bad")
    assert any(c["check"] == "accounts_credit_within_segment_cap" for c in exc.value.failed)
    with pytest.raises(ContractViolation):  # gold bị chặn kể cả khi gọi thẳng
        lh.gold("bad")
    assert lh.publication()["gold_version"] == v1
    assert facts(lh)[1]["C-1001"]["credit_vnd"] == 100_000_000
    assert lh.lake.list_keys("quarantine/silver")
    src.emit("accounts", "u", "C-1001", acc(1001, credit=390_000_000))
    run_all(lh, "fixed")
    manifest, f = facts(lh)
    assert manifest["gold_version"] > v1 and f["C-1001"]["credit_vnd"] == 390_000_000


def test_delete_account_disappears(env):
    lh, src, serving = env
    run_all(lh)
    src.emit("credit_requests", "d", "R-2", None)
    src.emit("orders", "d", "O-4", None)
    src.emit("accounts", "d", "C-1002", None)
    run_all(lh, "del")
    _, f = facts(lh)
    assert "C-1002" not in f and "C-1002" not in serving.rows
    region = {r["region"] for r in lh.published_region()[1].to_pylist()}
    assert "Đà Nẵng" not in region


def test_bad_envelope_is_quarantined_not_reread(env):
    lh, src, _ = env
    src.emit_raw("accounts", b'{"id":"X-1"}', b'{"op":"c","after":{"id":"X-1"}}')
    src.emit_raw("accounts", b"not json", b"{}")
    out = lh.bronze("q")
    assert out["quarantined"] == 2 and out["rows"] == 8
    assert lh.lake.read("quarantine/cdc").num_rows == 2
    again = lh.bronze("q2")
    assert again["changed"] is False and again["quarantined"] == 0


def test_lineage_and_manifest(env, lake):
    from pipeline.lineage import LineageRun, recent_events
    lh, _, _ = env
    run_all(lh)
    run = LineageRun(lake, "gold", "run-1", ["silver/accounts"], ["gold/account_facts"])
    run.start(); run.complete({"gold/account_facts": 2})
    events = recent_events(lake, 10)
    assert events[0]["eventType"] == "COMPLETE"
    assert events[0]["outputs"][0]["outputFacets"]["outputStatistics"]["rowCount"] == 2
    assert lake.read_json(MANIFEST)["cdc_delay_seconds"] is not None
