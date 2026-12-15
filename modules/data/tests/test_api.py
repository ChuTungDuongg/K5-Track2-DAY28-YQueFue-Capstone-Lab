import pytest
from fastapi.testclient import TestClient

from conftest import FakeEmbedder, FakeServing, FakeSource
from pipeline.app import create_app
from pipeline.documents import DocumentFlow
from pipeline.lakehouse import Lakehouse
from test_lakehouse import acc, order, req


@pytest.fixture
def client(settings, lake, qdrant):
    src = FakeSource(settings)
    src.emit("accounts", "r", "C-1001", acc(1001))
    src.emit("orders", "r", "O-1", order(1, "C-1001", 10_000_000, "paid"))
    src.emit("credit_requests", "r", "R-1", req(1, "C-1001"))
    lh = Lakehouse(settings, lake, source=src, serving=FakeServing())
    app = create_app(settings, lake=lake, lakehouse=lh,
                     docs=DocumentFlow(settings, lake, FakeEmbedder(), qdrant))
    c = TestClient(app)
    c.src = src
    return c


def auth(settings):
    return {"Authorization": f"Bearer {settings.pipeline_token}"}


def test_auth_required(client, settings):
    assert client.get("/health").status_code == 200
    assert client.get("/metrics").status_code == 200
    assert client.post("/steps/bronze", json={"airflow_run_id": "x"}).status_code == 401
    assert client.get("/publication", headers={"Authorization": "Bearer sai"}).status_code == 401


def test_steps_facts_lineage_and_422(client, settings):
    h = auth(settings)
    assert client.get("/publication", headers=h).status_code == 503
    for step in ("bronze", "silver", "contract", "gold", "publish"):
        r = client.post(f"/steps/{step}", json={"airflow_run_id": "demo-01"}, headers=h)
        assert r.status_code == 200, r.text
    assert client.post("/steps/bronze", json={"airflow_run_id": "demo-01"}, headers=h).json()["changed"] is False
    f = client.get("/facts/C-1001", headers=h).json()
    pub = client.get("/publication", headers=h).json()
    assert f["gold_version"] == pub["gold_version"] and f["confirmed_total_vnd"] == 10_000_000
    assert client.get("/facts/C-9999", headers=h).status_code == 404
    assert client.get("/gold/region_summary", headers=h).json()["rows"][0]["region"] == "Hà Nội"
    tables = {t["name"]: t for t in client.get("/tables", headers=h).json()["tables"]}
    assert tables["gold/account_facts"]["rows"] == 1
    events = client.get("/lineage/events?limit=5", headers=h).json()["events"]
    assert len(events) == 5 and events[0]["job"]["name"] == "pipeline.bronze"
    assert "pipeline.publish" in {e["job"]["name"] for e in events}

    client.src.emit("accounts", "u", "C-1001", acc(1001, credit=999_000_000))
    for step in ("bronze", "silver"):
        client.post(f"/steps/{step}", json={"airflow_run_id": "bad"}, headers=h)
    r = client.post("/steps/contract", json={"airflow_run_id": "bad"}, headers=h)
    assert r.status_code == 422 and r.json()["failed"]
    assert client.post("/steps/gold", json={"airflow_run_id": "bad"}, headers=h).status_code == 422
    assert client.get("/publication", headers=h).json()["gold_version"] == pub["gold_version"]
    metrics = client.get("/metrics").text
    assert 'day28_pipeline_steps_total{outcome="failed",step="contract"} 1.0' in metrics
    assert "day28_pipeline_gold_version" in metrics


def test_docs_steps_and_legal_versions(client, settings):
    h = auth(settings)
    for step in ("docs_bronze", "docs_silver", "docs_contract", "docs_embed"):
        r = client.post(f"/steps/{step}", json={"airflow_run_id": "d1", "corpus": "legal"}, headers=h)
        assert r.status_code == 200, r.text
    versions = client.get("/legal/versions", headers=h).json()
    assert versions["alias_target"].startswith("legal_vn__v")
    assert client.post("/legal/rollback", json={"corpus": "legal", "index_version": "v000000000000"},
                       headers=h).status_code == 404
    assert client.post("/steps/docs_bronze", json={"airflow_run_id": "d1", "corpus": "khac"},
                       headers=h).status_code == 400
