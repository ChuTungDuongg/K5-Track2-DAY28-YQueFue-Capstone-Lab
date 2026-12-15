"""Kiểm thử Docker thật, project và token riêng, chỉ restart/dọn tài nguyên thử."""

import concurrent.futures
import importlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import uuid

import docker
import httpx
import pytest

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture(scope="module")
def runner(tmp_path_factory):
    work = tmp_path_factory.mktemp("sandbox")
    project = "p2-" + uuid.uuid4().hex[:12]
    template = ROOT / ".env.example"
    shutil.copy(template, work)
    env = os.environ.copy()
    for line in template.read_text().splitlines():
        if line.endswith("=") and not line.startswith("#"):
            env.pop(line[:-1], None)
    subprocess.run(
        [sys.executable, ROOT / "modules/platform/scripts/init-env.py"],
        cwd=work, env=env, check=True,
    )
    values = dict(line.split("=", 1) for line in (work / ".env").read_text().splitlines())
    token = values["SANDBOX_TOKEN"]
    override = work / "compose.yaml"
    override.write_text(
        'services:\n  sandbox-runner:\n    ports: ["127.0.0.1::8000"]\n'
    )
    dc = ["docker", "compose", "-p", project, "--env-file", str(work / ".env"),
          "-f", str(ROOT / "compose.yaml"),
          "-f", str(ROOT / "modules/platform/compose.yaml"), "-f", str(override)]
    # Các service P1 không được khởi động hoặc thay đổi trong suite này.
    def command(*args):
        return subprocess.check_output(dc + list(args), cwd=ROOT, env=env, text=True)
    client = docker.from_env()
    try:
        command("up", "-d", "--build", "--wait", "--wait-timeout", "90", "sandbox-runner")
        container = client.containers.get(command("ps", "-q", "sandbox-runner").strip())
        host = command("port", "sandbox-runner", "8000").strip()
        with httpx.Client(base_url="http://" + host, timeout=20,
                          headers={"Authorization": "Bearer " + token}) as api:
            yield api, client, container
        assert token not in container.logs().decode()
    finally:
        try:
            command("down", "--volumes")
            image = project + "-sandbox-runner"
            if client.images.list(name=image):
                client.images.remove(image)
        finally:
            client.close()
            for name in (".env", ".llm.env"):
                (work / name).unlink(missing_ok=True)


@pytest.fixture
def api(runner):
    api, client, container = runner
    yield api
    children = client.containers.list(all=True, filters={
        "label": "day28.runner=" + container.attrs["Config"]["Hostname"]
    })
    assert not children, "Container tạm chưa được dọn"


def run(api, code):
    response = api.post("/run", json={"code": code})
    assert response.status_code == 200, response.text
    result = response.json()
    assert set(result) == {
        "exit_code", "timed_out", "stdout", "stderr", "oom_killed", "runtime", "seconds"
    }
    return result


def test_auth_and_schema(api):
    assert api.get("/health", headers={"Authorization": ""}).json()["status"] == "ok"
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert api.get(path).status_code == 404
    for path in ("/probe", "/metrics"):
        assert api.get(path, headers={"Authorization": ""}).status_code == 401
        assert api.get(path, headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert api.post("/run", json={"code": "print(1)"},
                    headers={"Authorization": ""}).status_code == 401
    for body in ({"code": ""}, {"code": "x" * 8001}, {"code": "print(1)", "image": "other"}):
        assert api.post("/run", json=body).status_code == 422


def test_calculation(api):
    n, m = 137, 97
    code = f"""n,m={n},{m}
print(sum(range(1,n+1)))
print(sum(all(x%d for d in range(2,x)) for x in range(2,m)))"""
    result = run(api, code)
    expected = sum(not any(x % d == 0 for d in range(2, int(x ** .5) + 1))
                   for x in range(2, m))
    assert result["exit_code"] == 0
    assert list(map(int, result["stdout"].split())) == [n * (n + 1) // 2, expected]


@pytest.mark.parametrize("code,error", [
    ("raise ValueError('test failure')", "ValueError"),
    ("open('/blocked','w').write('x')", "Read-only"),
    ("import socket; socket.create_connection(('1.1.1.1',80),timeout=1)", "unreachable"),
])
def test_errors(api, code, error):
    result = run(api, code)
    assert result["exit_code"] != 0
    assert error.lower() in result["stderr"].lower()


def test_tmpfs_noexec_and_no_secrets(api):
    result = run(api, """import os,subprocess
assert os.getuid()==65534
assert 'SANDBOX_TOKEN' not in os.environ
assert not os.path.exists('/var/run/docker.sock')
open('/tmp/probe','w').write('#!/bin/sh\\necho bad\\n')
os.chmod('/tmp/probe',0o755)
subprocess.run(['/tmp/probe'],check=True)""")
    assert result["exit_code"] != 0
    assert "Permission denied" in result["stderr"]


def test_output_limits(api):
    result = run(api, "import sys; print('x'*5000); print('y'*3000,file=sys.stderr)")
    assert result["exit_code"] == 0
    assert len(result["stdout"]) == 4000
    assert len(result["stderr"]) == 2000


def test_timeout(api):
    result = run(api, "while True: pass")
    assert result["timed_out"] and result["exit_code"] == 137
    assert 9 <= result["seconds"] < 16


def test_oom(api):
    result = run(api, "x=bytearray(512*1024*1024)")
    assert result["oom_killed"] and result["exit_code"] != 0


def test_container_settings(api, runner):
    _, client, owner = runner
    with concurrent.futures.ThreadPoolExecutor() as pool:
        task = pool.submit(run, api, "import time; time.sleep(3)")
        child = None
        for _ in range(40):
            children = client.containers.list(filters={
                "label": "day28.runner=" + owner.attrs["Config"]["Hostname"]})
            if children:
                child = children[0]
                break
            time.sleep(.05)
        assert child is not None
        config, host = child.attrs["Config"], child.attrs["HostConfig"]
        assert config["User"] == "65534:65534"
        assert host["NetworkMode"] == "none" and host["ReadonlyRootfs"]
        assert host["CapDrop"] == ["ALL"] and "no-new-privileges" in host["SecurityOpt"]
        assert host["Memory"] == host["MemorySwap"] == 128 * 1024 ** 2
        assert host["NanoCpus"] == 500_000_000 and host["PidsLimit"] == 64
        assert "noexec" in host["Tmpfs"]["/tmp"]
        assert not host["Binds"]
        result = task.result()
        assert result["runtime"] == host["Runtime"] and result["exit_code"] == 0


def test_probe_and_metrics(api):
    probe = api.get("/probe").json()
    assert probe["kernel"] and probe["runtime"] in ("runc", "runsc")
    metrics = api.get("/metrics").text
    for outcome in ("ok", "error", "timeout"):
        assert f'outcome="{outcome}"' in metrics


def test_agent_adapter(api, tmp_path):
    # Dùng nguyên source adapter/config của C; không khởi động LLM hoặc Agent.
    package = tmp_path / "agent_api"
    package.mkdir()
    (package / "__init__.py").touch()
    for filename in ("config.py", "sandbox.py"):
        source = ROOT / "modules/agent/agent_api" / filename
        if source.exists():
            content = source.read_bytes()
        else:
            ref = "origin/main:modules/agent/agent_api/" + filename
            content = subprocess.check_output(["git", "show", ref], cwd=ROOT)
        (package / filename).write_bytes(content)
    sys.path.insert(0, str(tmp_path))
    try:
        adapter = importlib.import_module("agent_api.sandbox")
        settings = importlib.import_module("agent_api.config").settings
        settings.sandbox_url = str(api.base_url).rstrip("/")
        settings.sandbox_token = api.headers["Authorization"].split(" ", 1)[1]
        import asyncio
        result = asyncio.run(adapter.run_python("print(2+3)"))
        assert result["exit_code"] == 0 and result["stdout"].strip() == "5"
        assert asyncio.run(adapter.probe())["runtime"] == result["runtime"]
    finally:
        sys.path.remove(str(tmp_path))
        for name in ("agent_api.sandbox", "agent_api.config", "agent_api"):
            sys.modules.pop(name, None)
