from __future__ import annotations

import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from pydantic import BaseModel, Field

from agent_api.auth import TOOL_ROLES, allowed, current_user, issue
from agent_api.config import settings
from agent_api.graph import build_agent, run_turn
from agent_api.metrics import chat_seconds, chats_total, prometheus_body
from agent_api import mcp_client
from agent_api.sandbox import probe as sandbox_probe
from agent_api.tools import build_tools, idempotency_key

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with AsyncPostgresSaver.from_conn_string(settings.agent_database_url) as saver:
        await saver.setup()
        app.state.checkpointer = saver
        yield


app = FastAPI(title="agent-api", lifespan=lifespan)
if STATIC_DIR.is_dir():
    app.mount("/ui", StaticFiles(directory=str(STATIC_DIR), html=True), name="ui")


class LoginBody(BaseModel):
    username: str
    password: str


class ChatBody(BaseModel):
    message: str
    thread_id: str | None = None


class ResumeBody(BaseModel):
    thread_id: str
    approve: bool


class ToolsCallBody(BaseModel):
    tool: str
    args: dict[str, Any] = Field(default_factory=dict)


def _bearer_token(request: Request) -> str:
    auth = request.headers.get("authorization") or ""
    if auth.lower().startswith("bearer "):
        return auth.split(" ", 1)[1]
    return ""


def _thread_key(sub: str, thread_id: str) -> str:
    return f"{sub}:{thread_id}"


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/")
async def index() -> FileResponse:
    index_path = STATIC_DIR / "index.html"
    if not index_path.is_file():
        raise HTTPException(status_code=404, detail="ui missing")
    return FileResponse(index_path)


@app.get("/metrics")
async def metrics() -> Response:
    body, ctype = prometheus_body()
    return Response(content=body, media_type=ctype)


@app.post("/auth/login")
async def login(body: LoginBody) -> dict[str, str]:
    users = {
        "analyst": (settings.analyst_password, "analyst"),
        "viewer": (settings.viewer_password, "viewer"),
    }
    rec = users.get(body.username)
    if rec is None or rec[0] != body.password:
        raise HTTPException(status_code=401, detail="invalid credentials")
    token = issue(body.username, rec[1])
    return {"access_token": token, "token_type": "bearer", "role": rec[1]}


async def _run_chat(
    token: str,
    user: dict[str, Any],
    thread_id: str,
    thread_key: str,
    message: str | None,
    started: float,
    resume: dict | None,
) -> dict[str, Any]:
    try:
        agent = build_agent(token, user["role"], thread_key, app.state.checkpointer)
        out = await run_turn(agent, thread_key, message, resume)
    except Exception:
        chats_total.labels(outcome="error").inc()
        chat_seconds.observe(time.perf_counter() - started)
        raise HTTPException(status_code=502, detail="agent service unavailable") from None
    chats_total.labels(outcome=out["status"]).inc()
    chat_seconds.observe(time.perf_counter() - started)
    resp = {
        "thread_id": thread_id,
        "status": out["status"],
        "answer": out.get("answer") or "",
        "tool_calls": out.get("tool_calls") or [],
        "denied_tools": out.get("denied_tools") or [],
    }
    if out.get("interrupt"):
        resp["interrupt"] = out["interrupt"]
    return resp


@app.post("/chat")
async def chat(
    body: ChatBody,
    request: Request,
    user: dict[str, Any] = Depends(current_user),
) -> dict[str, Any]:
    started = time.perf_counter()
    token = _bearer_token(request)
    thread_id = body.thread_id or str(uuid.uuid4())
    thread_key = _thread_key(user["sub"], thread_id)
    return await _run_chat(token, user, thread_id, thread_key, body.message, started, None)


@app.post("/chat/resume")
async def resume_chat(
    body: ResumeBody,
    request: Request,
    user: dict[str, Any] = Depends(current_user),
) -> dict[str, Any]:
    if user["role"] not in {"analyst", "admin"}:
        raise HTTPException(status_code=403, detail="viewer cannot approve")
    started = time.perf_counter()
    token = _bearer_token(request)
    thread_key = _thread_key(user["sub"], body.thread_id)
    resume = {"approved": body.approve, "by": user["sub"]}
    return await _run_chat(token, user, body.thread_id, thread_key, None, started, resume)


@app.get("/threads/{thread_id}")
async def get_thread(thread_id: str, user: dict[str, Any] = Depends(current_user)) -> dict[str, Any]:
    thread_key = _thread_key(user["sub"], thread_id)
    config = {"configurable": {"thread_id": thread_key}}
    snap = await app.state.checkpointer.aget_tuple(config)
    if snap is None:
        raise HTTPException(status_code=404, detail="thread not found")
    checkpoint = snap.checkpoint if hasattr(snap, "checkpoint") else {}
    channel = checkpoint.get("channel_values") or {}
    messages = channel.get("messages") or []
    last = []
    for msg in messages[-8:]:
        role = getattr(msg, "type", type(msg).__name__)
        content = getattr(msg, "content", "")
        if not isinstance(content, str):
            content = str(content)
        last.append({"role": role, "content": content[:500]})
    meta = getattr(snap, "metadata", {}) or {}
    return {
        "thread_id": thread_id,
        "messages": len(messages),
        "checkpoint_id": str(checkpoint.get("id") or meta.get("step") or ""),
        "last": last,
    }


async def _call_mcp(tool: str, args: dict[str, Any], token: str) -> Any:
    try:
        return await mcp_client.mcp_call(tool, args, token)
    except mcp_client.MCPFailure as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from None
    except Exception:
        raise HTTPException(status_code=502, detail="MCP service unavailable") from None


@app.post("/tools/call")
async def tools_call(
    body: ToolsCallBody,
    request: Request,
    user: dict[str, Any] = Depends(current_user),
) -> dict[str, Any]:
    if body.tool not in TOOL_ROLES:
        raise HTTPException(status_code=404, detail="unknown tool")
    if not allowed(body.tool, user["role"]):
        raise HTTPException(status_code=403, detail="forbidden")
    token = _bearer_token(request)
    args = dict(body.args)
    if body.tool == "create_credit_request":
        key = args.get("idempotency_key") or idempotency_key(
            _thread_key(user["sub"], "direct"),
            str(args.get("account_id", "")),
            int(args.get("requested_vnd") or 0),
            str(args.get("reason", "")),
        )
        args["idempotency_key"] = key
        result = await _call_mcp(body.tool, args, token)
        return {"tool": body.tool, "result": result}
    if body.tool in {"run_python", "ask_research_agent"}:
        tools = {t.name: t for t in build_tools(token, user["role"], _thread_key(user["sub"], "direct"))}
        result = await tools[body.tool].ainvoke(args)
        return {"tool": body.tool, "result": result}
    result = await _call_mcp(body.tool, args, token)
    return {"tool": body.tool, "result": result}


@app.get("/sandbox/probe")
async def sandbox_probe_ep(user: dict[str, Any] = Depends(current_user)) -> dict[str, Any]:
    try:
        return await sandbox_probe()
    except Exception as exc:
        raise HTTPException(status_code=502, detail="sandbox service unavailable") from None
