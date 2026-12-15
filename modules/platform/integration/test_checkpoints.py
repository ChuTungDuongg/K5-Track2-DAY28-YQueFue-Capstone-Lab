"""CP1–CP5 trên các module thật, project riêng; không gọi provider LLM."""

import json
import socket
import subprocess
import time
from datetime import datetime, timezone

import httpx
import pytest
import yaml

from modules.platform.tests.test_data_integration import ROOT, core
from modules.platform.integration.test_local import (
    test_agent_auth_and_sandbox as check_agent,
    test_mcp_transport_and_denial as check_mcp,
    test_research_public_card_and_token as check_card,
)


@pytest.fixture(scope="module")
def system(core):
    work, env, base, sql, _ = core
    with socket.socket() as probe:
        try:
            probe.bind(("127.0.0.1", 28108))
        except OSError:
            pytest.fail("Cần cổng 28108 trống để kiểm gateway riêng; giữ nguyên dịch vụ hiện có", pytrace=False)
    subprocess.run(["tar", "xf", "-", "-C", str(work)], check=True,
                   input=subprocess.check_output(["git", "archive", "origin/main", "modules/mcp", "modules/agent"], cwd=ROOT))
    (work / "models").symlink_to(ROOT / "models", target_is_directory=True)
    # Chỉ để LiteLLM nạp alias llm; bộ test không gửi request chat.
    (work / ".llm.env").write_text("LLM_MODEL=gpt-4o-mini\nLLM_API_KEY=unused-no-provider-test\n")
    (work / ".llm.env").chmod(0o600)
    services = {name: {"ports": [f"127.0.0.1::{port}"]} for name, port in (
        ("mcp-data", 28112), ("mcp-knowledge", 28113), ("mcp-actions", 28114),
        ("agent-api", 8000), ("research-agent", 8000), ("pipeline", 28116),
        ("connect", 8083), ("airflow", 8080))}
    for name in ("airflow", "scheduler"):
        services.setdefault(name, {})["environment"] = {"AIRFLOW__CORE__DAGS_ARE_PAUSED_AT_CREATION": "true"}
    project = json.loads(base("config", "--format", "json"))["name"]
    override = work / "checkpoints.yaml"
    override.write_text(yaml.safe_dump({"services": services, "networks": {
        n: {"name": project + "_" + n} for n in ("core-net", "agents-net", "obs-net", "sandbox-net", "models")}}))
    text = override.read_text().replace("    ports:\n", "    ports: !override\n")
    for name in ("agent-api", "research-agent"):
        text = text.replace(f"  {name}:\n", f"  {name}:\n    container_name: !reset null\n")
    override.write_text(text)

    def command(*args, **kwargs):
        return base("-f", "modules/mcp/compose.yaml", "-f", "modules/agent/compose.yaml",
                    "-f", str(override), *args, **kwargs)

    def values():
        return dict(line.split("=", 1) for line in (work / ".env").read_text().splitlines()
                    if "=" in line and not line.startswith("#"))

    def url(service, port):
        return "http://" + command("port", service, str(port)).strip()

    try:
        command("up", "-d", "--no-deps", "--wait", "--wait-timeout", "180", "kafka", "litellm")
        result = subprocess.run(["python3", "modules/gateway-models/scripts/provision.py", "--metrics"],
                                cwd=work, env=env, capture_output=True, text=True)
        assert result.returncode == 0, "Gateway provisioning failed"
        command("up", "-d", "--no-deps", "--build", "--wait", "--wait-timeout", "240",
                "connect", "pipeline", "airflow", "sandbox-runner", "mcp-data", "mcp-knowledge",
                "mcp-actions", "agent-api", "research-agent")
        command("up", "-d", "--no-deps", "--wait", "--wait-timeout", "120", "scheduler")
        print(command("ps", "--all", "--format", "{{.Service}} {{.State}} {{.Health}}"))
        with httpx.Client(base_url=url("pipeline", 28116), timeout=90,
                          headers={"Authorization": "Bearer " + values()["PIPELINE_TOKEN"]}) as pipeline:
            yield work, env, command, sql, values(), url, pipeline
    finally:
        try:
            command("down", "--volumes")
            for name in ("sandbox-runner", "agent-api", "research-agent", "mcp-data", "mcp-knowledge", "mcp-actions"):
                subprocess.run(["docker", "image", "rm", project + "-" + name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        finally:
            override.unlink(missing_ok=True)


def step(api, name, run_id):
    result = api.post("/steps/" + name, json={"airflow_run_id": run_id})
    assert result.status_code == 200, result.text
    return result.json()


def run_dag(command, sql, name):
    date = datetime.now(timezone.utc).isoformat()
    command("exec", "-T", "airflow", "airflow", "dags", "test", name, date, check=False)
    states = sql(f"SELECT task_id || '|' || state FROM task_instance WHERE dag_id='{name}' AND run_id=(SELECT run_id FROM dag_run WHERE dag_id='{name}' AND execution_date='{date}'::timestamptz) ORDER BY task_id", "airflow")
    print("Airflow", name, states.replace("\n", "; "))
    return dict(row.split("|", 1) for row in states.splitlines())


def test_cp1_embedding_and_cp4_gateway(system):
    work, env, command, _, _, _, _ = system
    assert (ROOT / "models/e8f8c211226b894fcb81acc59f3b34ba3efd5f42/config.json").is_file(), "Run make models first"
    command("up", "-d", "--no-deps", "--wait", "--wait-timeout", "480", "vllm-embedding")
    result = subprocess.run([
        "uv", "run", "--no-project", "--with-requirements", "modules/gateway-models/requirements-test.txt",
        "python", "modules/gateway-models/scripts/smoke.py", "--env-file", str(work / ".env"), "--no-provider"],
        cwd=work, env=env, capture_output=True, text=True, timeout=180)
    print(result.stdout)
    assert result.returncode == 0, result.stderr
    print(command("ps", "--all", "--format", "{{.Service}} {{.State}} {{.Health}}"))


def test_cp2_snapshot_and_cp3_lakehouse(system):
    _, _, command, sql, _, _, api = system
    command("up", "-d", "--no-deps", "register-cdc")
    command("wait", "register-cdc")
    job = json.loads(command("ps", "--all", "--format", "json", "register-cdc"))
    assert job["State"] == "exited" and job["ExitCode"] == 0
    status = json.loads(command("exec", "-T", "connect", "curl", "-fsS", "http://localhost:8083/connectors/day28-postgres/status"))
    assert status["connector"]["state"] == "RUNNING"
    assert status["tasks"] and all(t["state"] == "RUNNING" for t in status["tasks"])
    topics = command("exec", "-T", "kafka", "/opt/kafka/bin/kafka-topics.sh", "--bootstrap-server", "localhost:9092", "--list")
    assert all("vin." + name in topics.splitlines() for name in ("crm.accounts", "erp.orders", "erp.credit_requests"))
    deadline = time.monotonic() + 120
    while True:
        step(api, "bronze", "platform-snapshot")
        step(api, "silver", "platform-snapshot")
        tables = {t["name"]: t["rows"] for t in api.get("/tables").json()["tables"]}
        if [tables.get("silver/" + t) for t in ("accounts", "orders", "credit_requests")] == [200, 2000, 300]:
            break
        assert time.monotonic() < deadline, tables
    for name in ("contract", "gold", "publish"):
        step(api, name, "platform-snapshot")
    assert sql("SELECT count(*) FROM serving.account_features") == "200"
    silver = json.loads(command("exec", "-T", "pipeline", "python", "-c", """
import json, duckdb
from pipeline.storage import Lake
from pipeline.config import Settings
orders = Lake.from_settings(Settings.from_env()).read('silver/orders')
db = duckdb.connect(); db.register('orders', orders)
print(json.dumps(dict(db.execute("SELECT account_id, coalesce(sum(amount_vnd),0) FROM orders WHERE status IN ('confirmed','paid') GROUP BY account_id").fetchall())))
"""))
    for account in ("C-1001", "C-1050", "C-1100"):
        expected = int(sql(f"SELECT coalesce(sum(amount_vnd),0) FROM erp.orders WHERE account_id='{account}' AND status IN ('confirmed','paid')"))
        assert silver[account] == expected
        assert api.get("/facts/" + account).json()["confirmed_total_vnd"] == expected
    before = api.get("/publication").json()["gold_version"]
    for _ in range(2):
        assert not step(api, "bronze", "platform-replay")["changed"]
        for name in ("silver", "contract", "gold", "publish"):
            step(api, name, "platform-replay")
    assert api.get("/publication").json()["gold_version"] == before
    print("PASS CP2 connector/tasks RUNNING; three topics; snapshot 200/2000/300; CP3 real MinIO Delta -> serving, SQL matches Gold, replay twice unchanged")

    def change(query):
        def offset():
            return int(command("exec", "-T", "kafka", "/opt/kafka/bin/kafka-get-offsets.sh",
                               "--bootstrap-server", "localhost:9092", "--topic", "vin.crm.accounts").strip().rsplit(":", 1)[1])
        before = offset()
        sql(query)
        deadline = time.monotonic() + 60
        while offset() <= before:
            assert time.monotonic() < deadline, "CDC update did not reach Kafka"
            time.sleep(1)

    change("UPDATE crm.accounts SET credit_vnd=credit_vnd+1, updated_at=now() WHERE id='C-1001'")
    assert set(run_dag(command, sql, "day28_lakehouse").values()) == {"success"}
    assert api.get("/publication").json()["gold_version"] > before
    assert api.get("/facts/C-1001").json()["credit_vnd"] == int(sql("SELECT credit_vnd FROM crm.accounts WHERE id='C-1001'"))
    stable = api.get("/publication").json()["gold_version"]
    change("UPDATE crm.accounts SET credit_vnd=2500000000, updated_at=now() WHERE id='C-1002'")
    states = run_dag(command, sql, "day28_lakehouse")
    assert states["contract_check"] == "failed"
    assert states["silver_to_gold"] == states["publish"] == "upstream_failed"
    assert api.get("/publication").json()["gold_version"] == stable
    print(command("exec", "-T", "pipeline", "python", "-c",
                  "from pipeline.storage import Lake; from pipeline.config import Settings; l=Lake.from_settings(Settings.from_env()); keys=l.list_keys('quarantine/silver'); assert keys; assert any('C-1002' in str(l.read_json(k)) for k in keys); print('PASS quarantine contains offending C-1002')"))
    change("UPDATE crm.accounts SET credit_vnd=390000000, updated_at=now() WHERE id='C-1002'")
    assert set(run_dag(command, sql, "day28_lakehouse").values()) == {"success"}
    assert api.get("/facts/C-1002").json()["credit_vnd"] == 390000000
    change("DELETE FROM crm.accounts WHERE id='C-1200'")
    assert set(run_dag(command, sql, "day28_lakehouse").values()) == {"success"}
    assert api.get("/facts/C-1200").status_code == 404
    assert sql("SELECT count(*) FROM serving.account_features WHERE account_id='C-1200'") == "0"
    events = api.get("/lineage/events?limit=100").json()["events"]
    assert {"START", "COMPLETE", "FAIL"} <= {e["eventType"] for e in events}
    print("PASS CP3 real Airflow DAG update, contract failure blocks Gold/publish, quarantine, recovery, cascading delete and lineage")


def test_cp3_documents(system):
    work, _, command, sql, values, url, _ = system
    ready = json.loads(command("ps", "--format", "json", "vllm-embedding") or "{}")
    if ready.get("Health") != "healthy":
        pytest.skip("Embedding service chưa healthy; không thay embedding giả")
    states = run_dag(command, sql, "day28_documents")
    assert len(states) == 8 and set(states.values()) == {"success"}
    with httpx.Client(base_url=url("agent-api", 8000), timeout=60) as agent:
        token = agent.post("/auth/login", json={"username": "analyst", "password": values["ANALYST_PASSWORD"]}).json()["access_token"]
        response = agent.post("/tools/call", headers={"Authorization": "Bearer " + token}, json={
            "tool": "search_documents", "args": {"query": "Ai được phê duyệt hạn mức tín dụng?", "top_k": 5}})
        assert response.status_code == 200, response.text
        policies = {row["id"]: row for row in json.loads((work / "modules/data/documents/policies.json").read_text())}
        hits = {row["doc_id"]: row for row in response.json()["result"]["results"]}
        assert hits["DOC-CREDIT-01"]["content"] == policies["DOC-CREDIT-01"]["content"]
    print("PASS CP3 B documents -> D local embeddings -> Qdrant -> C/gateway/A semantic credit-policy retrieval")


def test_cp4_cp5_without_chat(system):
    _, _, command, sql, values, url, pipeline = system
    stack = command, values, url, True
    check_mcp(stack)
    check_agent(stack)
    check_card(stack)
    with httpx.Client(base_url=url("agent-api", 8000), timeout=60) as api:
        token = api.post("/auth/login", json={"username": "analyst", "password": values["ANALYST_PASSWORD"]}).json()["access_token"]
        api.headers["Authorization"] = "Bearer " + token
        crm = api.post("/tools/call", json={"tool": "read_crm", "args": {"account_id": "C-1001"}})
        assert crm.status_code == 200, crm.text
        result = crm.json()["result"]
        assert result["rows"][0]["credit_vnd"] == int(sql("SELECT credit_vnd FROM crm.accounts WHERE id='C-1001'"))
        facts = pipeline.get("/facts/C-1001").json()
        for tool, args in (("query_gold", {"account_id": "C-1001"}), ("get_lineage", {"limit": 10})):
            response = api.post("/tools/call", json={"tool": tool, "args": args})
            assert response.status_code == 200, response.text
            result = response.json()["result"]
            assert result["gold_version"] == facts["gold_version"]
            if tool == "query_gold":
                assert result["data"] == facts
            else:
                assert result["events"]
        body = {"tool": "create_credit_request", "args": {"account_id": "C-1001", "requested_vnd": 1000000,
                "reason": "Platform integration test", "idempotency_key": "platform-cp4-idempotency"}}
        requests = []
        for _ in range(2):
            response = api.post("/tools/call", json=body)
            assert response.status_code == 200, response.text
            requests.append(response.json()["result"]["request_id"])
        assert requests[0] == requests[1] == sql("SELECT id FROM erp.credit_requests WHERE idempotency_key='platform-cp4-idempotency'")
        assert sql("SELECT count(*) FROM erp.credit_requests WHERE idempotency_key='platform-cp4-idempotency'") == "1"
    print("PASS CP4 CRM, Gold/lineage and idempotent action through Agent -> gateway -> MCP -> Data (direct tool endpoint, not HITL)")


def test_cp3_scheduled_publication(system):
    _, _, command, sql, _, _, api = system
    command("up", "-d", "--no-deps", "register-cdc")
    command("wait", "register-cdc")
    deadline = time.monotonic() + 120
    command("exec", "-T", "airflow", "airflow", "dags", "unpause", "day28_lakehouse")
    try:
        publication = api.get("/publication")
        while publication.status_code != 200:
            assert time.monotonic() < deadline, "Scheduled DAG did not publish the initial snapshot"
            time.sleep(2)
            publication = api.get("/publication")
        before = publication.json()["gold_version"]
        started = time.monotonic()
        expected = int(sql("UPDATE crm.accounts SET credit_vnd=credit_vnd+1, updated_at=now() WHERE id='C-1001' RETURNING credit_vnd"))
        while True:
            facts = api.get("/facts/C-1001")
            if facts.status_code == 200 and facts.json()["credit_vnd"] == expected and facts.json()["gold_version"] > before:
                seconds = time.monotonic() - started
                break
            assert time.monotonic() - started < 120, "Scheduled DAG did not publish the source update within 120s"
            time.sleep(2)
    finally:
        command("exec", "-T", "airflow", "airflow", "dags", "pause", "day28_lakehouse")
    print(f"PASS CP3 scheduler updates facts and increases Gold version in {seconds:.1f}s; no manual pipeline step")


def test_provider_chat_hitl_memory():
    pytest.skip("Theo phạm vi được duyệt: không gọi provider; chat, HITL, nhớ hội thoại và A2A tổng hợp chưa kiểm chứng")
