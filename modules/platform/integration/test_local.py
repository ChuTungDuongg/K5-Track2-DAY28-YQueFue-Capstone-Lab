"""Smoke test trên service thật. Không gọi LLM, không thay migration của Data."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import uuid

import docker
import httpx
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture(scope="module")
def stack(tmp_path_factory):
    work = tmp_path_factory.mktemp("local-integration")
    project = "p4-" + uuid.uuid4().hex[:12]
    subprocess.run(
        ["tar", "xf", "-", "-C", str(work)],
        input=subprocess.check_output(["git", "archive", "origin/main", "modules/mcp", "modules/agent"]),
        check=True, cwd=ROOT,
    )
    for name in ("compose.yaml", ".env.example"):
        shutil.copy(ROOT / name, work)
    shutil.copytree(ROOT / "modules/platform", work / "modules/platform")
    env = os.environ.copy()
    for line in (work / ".env.example").read_text().splitlines():
        if line.endswith("=") and not line.startswith("#"):
            env.pop(line[:-1], None)
    subprocess.run(
        ["python3", str(work / "modules/platform/scripts/init-env.py")],
        cwd=work, env=env, check=True,
    )
    values = dict(line.split("=", 1) for line in (work / ".env").read_text().splitlines())
    override = work / "integration.yaml"
    services = {}
    for service, port in (("mcp-data", 28112), ("mcp-knowledge", 28113),
                          ("mcp-actions", 28114), ("agent-api", 8000),
                          ("research-agent", 8000), ("sandbox-runner", 8000)):
        services[service] = {"ports": [f"127.0.0.1::{port}"]}
    for name in ("mcp-data", "mcp-actions"):
        services[name]["environment"] = {
            "DATABASE_URL": "postgresql://agent_app:" + values["APP_DB_PASSWORD"] + "@postgres:5432/capstone"
        }
    # Gỡ tên container cố định trong cấu hình thử.
    override.write_text(yaml.safe_dump({
        "services": services,
        "networks": {n: {"name": project + "_" + n} for n in ("core-net", "agents-net", "obs-net", "sandbox-net")},
    },sort_keys=False))
    text = override.read_text()
    for name in ("agent-api", "research-agent"):
        text = text.replace(f"  {name}:\n", f"  {name}:\n    container_name: !reset null\n")
    # Thay cổng host của fragment gốc, không thêm cổng đang dùng.
    text = text.replace("    ports:\n", "    ports: !override\n")
    override.write_text(text)
    override.chmod(0o600)
    dc = ["docker", "compose", "-p", project, "--env-file", str(work / ".env"),
          "-f", "compose.yaml", "-f", "modules/platform/compose.yaml",
          "-f", "modules/mcp/compose.yaml", "-f", "modules/agent/compose.yaml",
          "-f", str(override)]
    def command(*args, data=None):
        return subprocess.check_output(dc + list(args), cwd=work, env=env, input=data, text=True)
    client = docker.from_env()
    existing = {c.id: c.attrs["State"]["StartedAt"] for c in client.containers.list()}
    try:
        command("up", "-d", "--build", "--wait", "--wait-timeout", "120",
                "postgres", "sandbox-runner", "mcp-data", "mcp-knowledge", "mcp-actions")
        agent_ready = True
        try:
            command("up", "-d", "--build", "--wait", "--wait-timeout", "90", "agent-api", "research-agent")
        except subprocess.CalledProcessError:
            agent_ready = False
            print("Agent startup failed. C cần kiểm source và logs.")
            print(command("logs", "--no-color", "--tail", "35", "agent-api"))
        def url(name, port):
            return "http://" + command("port", name, str(port)).strip()
        print("Source A/C:", subprocess.check_output(
            ["git", "rev-parse", "--short", "origin/main"],cwd=ROOT,text=True).strip())
        print(command("ps", "--all", "--format", "{{.Service}} {{.State}} {{.Health}}"))
        yield command, values, url, agent_ready
        for service in ("postgres", "sandbox-runner", "mcp-data", "mcp-actions", "mcp-knowledge", "agent-api", "research-agent"):
            logs = command("logs", "--no-color", service)
            assert not any(v in logs for v in values.values() if v)
        print("PASS no test secrets in service logs")
    finally:
        try:
            command("down", "--volumes")
            for c in client.containers.list(all=True, filters={"label": "com.docker.compose.project=" + project}):
                raise AssertionError("Test container chưa được dọn")
            for service in services:
                name = project + "-" + service
                if client.images.list(name=name):
                    client.images.remove(name)
            for cid, started in existing.items():
                c = client.containers.get(cid)
                assert c.attrs["State"]["StartedAt"] == started
        finally:
            client.close()
            for name in (".env", ".llm.env", "integration.yaml"):
                (work / name).unlink(missing_ok=True)
        print("PASS cleanup, test credentials removed and existing services unchanged")


def test_mcp_transport_and_denial(stack):
    command, _, _, _ = stack
    # Official MCP client nằm sẵn trong image của A, không sửa implementation.
    script = r"""
import asyncio, os
from mcp import ClientSession
from mcp.client.streamable_http import create_mcp_http_client,streamable_http_client
from mcp_services.auth import issue_token
async def check():
 expected_tools = {
  'mcp-data': {'describe_dataset','read_crm','read_erp','query_gold','get_lineage'},
  'mcp-knowledge': {'search_documents','get_document'},
  'mcp-actions': {'create_credit_request'},
 }
 for server,port,tool,args in [
  ('mcp-data',28112,'read_erp',{'account_id':'C-1001'}),
  ('mcp-actions',28114,'create_credit_request',{'account_id':'C-1001','requested_vnd':1000000,'reason':'integration test','idempotency_key':'p4-test-123'}),
  ('mcp-knowledge',28113,'search_documents',{'query':'policy'})]:
  token=issue_token('viewer','viewer',os.environ['JWT_SECRET'])
  headers={'Authorization':'Bearer '+token}
  async with create_mcp_http_client(headers=headers) as http:
   async with streamable_http_client(f'http://{server}:{port}/mcp',http_client=http) as (r,w):
    async with ClientSession(r,w) as session:
     await session.initialize()
     tools=await session.list_tools()
     assert {t.name for t in tools.tools} == expected_tools[server]
     assert len(tools.tools) == len(expected_tools[server])
     print(server,'tools/list',len(tools.tools))
     if server!='mcp-knowledge':
      result=await session.call_tool(tool,args)
      assert result.is_error
      text=' '.join(getattr(x,'text','') for x in result.content)
      assert 'FORBIDDEN' in text
      print(server,'viewer denied before DB access')
 for token in ['invalid',issue_token('viewer','viewer',os.environ['JWT_SECRET'],now=1,ttl=60)]:
  async with create_mcp_http_client(headers={'Authorization':'Bearer '+token}) as http:
   async with streamable_http_client('http://mcp-data:28112/mcp',http_client=http) as (r,w):
    async with ClientSession(r,w) as session:
     await session.initialize()
     result=await session.call_tool('read_crm',{})
     assert result.is_error and 'UNAUTHORIZED' in result.content[0].text
 print('PASS MCP rejects invalid and expired JWT')
asyncio.run(check())
"""
    print(command("exec", "-T", "mcp-data", "python", data=script))


def test_agent_auth_and_sandbox(stack):
    _, values, url, ready = stack
    assert ready, "C Agent chưa healthy"
    with httpx.Client(base_url=url("agent-api",8000),timeout=20) as api:
        assert api.get("/health").json()["status"]=="ok"
        assert api.get("/threads/unknown").status_code==401
        assert api.post("/auth/login",json={"username":"viewer","password":"wrong"}).status_code==401
        auth=api.post("/auth/login",json={"username":"viewer","password":values["VIEWER_PASSWORD"]})
        assert auth.status_code==200
        api.headers["Authorization"]="Bearer "+auth.json()["access_token"]
        for tool in ("read_erp","create_credit_request","ask_research_agent"):
            assert api.post("/tools/call",json={"tool":tool,"args":{}}).status_code==403
        assert api.post("/chat/resume",json={"thread_id":"unknown","approve":True}).status_code==403
        assert api.get("/threads/unknown").status_code==404
        result=api.post("/tools/call",json={"tool":"run_python","args":{"code":"print(sum(range(1,101)))"}})
        assert result.status_code==200, result.text
        body=result.json()["result"]
        data=json.loads(body) if isinstance(body,str) else body
        assert data["stdout"].strip()=="5050" and data["exit_code"]==0
        assert api.get("/sandbox/probe").json()["runtime"]==data["runtime"]
        failure=api.post("/tools/call",json={"tool":"run_python","args":{
            "code":"import socket; socket.create_connection(('1.1.1.1',80),timeout=1)"}})
        assert failure.status_code==200
        error=json.loads(failure.json()["result"])
        assert error["exit_code"]!=0 and error["stderr"] and error["runtime"]==data["runtime"]
        print("PASS real Agent login, RBAC, threads lookup, run_python, blocked network and sandbox/probe")


def test_research_public_card_and_token(stack):
    _, _, url, ready=stack
    assert ready, "C research-agent chưa healthy"
    with httpx.Client(base_url=url("research-agent",8000),timeout=10) as api:
        card=api.get("/.well-known/agent-card.json")
        assert card.status_code==200 and card.json()["name"]=="research-agent"
        assert api.post("/",json={}).status_code==401
        print("PASS research Agent Card public, POST requires token")
