"""Runner nội bộ cho lab. Người gọi chỉ cung cấp mã Python."""

import hmac
import os
import time
from contextlib import asynccontextmanager

import docker
from docker.types import LogConfig
from fastapi import Depends, FastAPI, Header, HTTPException
from prometheus_client import CONTENT_TYPE_LATEST, Counter, generate_latest
from pydantic import BaseModel, ConfigDict, Field
from requests.exceptions import ConnectionError, ReadTimeout
from starlette.responses import Response

PYTHON_IMAGE = "python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016"
TIMEOUT = 10
RUNS = Counter("day28_sandbox_runs_total", "Sandbox runs by outcome", ["outcome"])
for outcome in ("ok", "error", "timeout"):
    RUNS.labels(outcome=outcome)


@asynccontextmanager
async def lifespan(app):
    token = os.environ["SANDBOX_TOKEN"]
    if len(token) < 24:
        raise RuntimeError("SANDBOX_TOKEN cần ít nhất 24 ký tự")
    client = docker.from_env(timeout=15)
    try:
        app.state.client = client
        # Image được chuẩn bị từ trước, không pull theo nội dung người dùng.
        app.state.image = client.images.get(PYTHON_IMAGE).id
        app.state.runtime = "runsc" if "runsc" in client.info()["Runtimes"] else "runc"
        app.state.token = token
        yield
    finally:
        client.close()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


def authorized(authorization: str = Header(default="")):
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not hmac.compare_digest(
        token.encode(), app.state.token.encode()
    ):
        raise HTTPException(401, "Invalid sandbox token")


class RunBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str = Field(min_length=1, max_length=8000)


def execute(code):
    client = app.state.client
    container = None
    started = time.monotonic()
    timed_out = False
    try:
        container = client.containers.create(
            app.state.image, ["python", "-I", "-c", code],
            network_mode="none", read_only=True, user="65534:65534",
            cap_drop=["ALL"], security_opt=["no-new-privileges"],
            mem_limit="128m", memswap_limit="128m", nano_cpus=500_000_000,
            pids_limit=64, tmpfs={"/tmp": "rw,noexec,nosuid,size=16m"},
            runtime=app.state.runtime,
            labels={"day28.sandbox": "true", "day28.runner": os.uname().nodename},
            # Log Docker có giới hạn để mã in liên tục không làm đầy đĩa.
            log_config=LogConfig(type="local", config={"max-size": "64k", "max-file": "1", "compress": "false"}),
        )
        container.start()
        try:
            container.wait(timeout=TIMEOUT)
        except (ReadTimeout, ConnectionError) as exc:
            # requests có thể bọc lỗi đọc quá hạn thành ConnectionError.
            if time.monotonic() - started < TIMEOUT:
                raise HTTPException(503, "Sandbox Docker unavailable") from exc
            timed_out = True
            container.reload()
            if container.status == "running":
                container.kill()
            container.wait(timeout=5)
        container.reload()
        state = container.attrs["State"]
        # Docker may deliver the cgroup OOM event after reporting process exit.
        if not timed_out and state["ExitCode"] == 137:
            deadline = time.monotonic() + 1
            while not state["OOMKilled"] and time.monotonic() < deadline:
                time.sleep(0.05)
                container.reload()
                state = container.attrs["State"]
        result = {
            "exit_code": 137 if timed_out else state["ExitCode"],
            "timed_out": timed_out,
            "stdout": container.logs(stdout=True, stderr=False).decode(errors="replace")[:4000],
            "stderr": container.logs(stdout=False, stderr=True).decode(errors="replace")[:2000],
            "oom_killed": state["OOMKilled"],
            "runtime": container.attrs["HostConfig"]["Runtime"],
            "seconds": round(time.monotonic() - started, 3),
        }
        outcome = "timeout" if timed_out else "ok" if result["exit_code"] == 0 else "error"
        RUNS.labels(outcome=outcome).inc()
        return result
    except docker.errors.DockerException as exc:
        RUNS.labels(outcome="error").inc()
        raise HTTPException(503, "Sandbox Docker unavailable") from exc
    finally:
        if container is not None:
            container.remove(force=True)


@app.get("/health")
def health():
    app.state.client.ping()
    return {"status": "ok"}


@app.post("/run", dependencies=[Depends(authorized)])
def run(body: RunBody):
    return execute(body.code)


@app.get("/probe", dependencies=[Depends(authorized)])
def probe():
    result = execute("import platform; print(platform.release())")
    if result["exit_code"] != 0:
        raise HTTPException(503, "Sandbox probe failed")
    return {"kernel": result["stdout"].strip(), "runtime": result["runtime"]}


@app.get("/metrics", dependencies=[Depends(authorized)])
def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
