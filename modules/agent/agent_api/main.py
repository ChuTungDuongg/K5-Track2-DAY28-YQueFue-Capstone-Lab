from __future__ import annotations

import asyncio
import json
import time
import uuid
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langchain_core.messages import AIMessageChunk
from openai import APIStatusError
from pydantic import BaseModel, Field, ValidationError

from agent_api.auth import TOOL_ROLES, allowed, current_user, issue
from agent_api.config import settings
from agent_api.graph import ThreadNotFound, TurnConflict, build_agent, run_turn
from agent_api.metrics import chat_seconds, chats_total, prometheus_body, tool_denied_total
from agent_api import mcp_client
from agent_api.sandbox import probe as sandbox_probe
from agent_api.tools import build_tools, idempotency_key
from agent_api.tracing import trace_turn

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


def _provider_limit_status(exc: Exception) -> int | None:
    if isinstance(exc, APIStatusError):
        if exc.status_code in {402, 429}:
            return exc.status_code
        if exc.status_code == 422 and exc.type == "budget_exceeded":
            return 402
    return None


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
        async with trace_turn(thread_key, "resume" if resume is not None else "chat") as trace:
            agent = build_agent(token, user["role"], thread_key, app.state.checkpointer, message)
            out = await run_turn(agent, thread_key, message, resume)
            if trace:
                trace.outcome = out["status"]
    except ThreadNotFound:
        raise HTTPException(status_code=404, detail="thread not found") from None
    except TurnConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except Exception as exc:
        chats_total.labels(outcome="error").inc()
        chat_seconds.observe(time.perf_counter() - started)
        if status := _provider_limit_status(exc):
            raise HTTPException(status_code=status, detail="LLM quota or rate limit reached") from None
        raise HTTPException(status_code=502, detail="agent service unavailable") from None
    chats_total.labels(outcome=out["status"]).inc()
    chat_seconds.observe(time.perf_counter() - started)
    return _turn_response(thread_id, out)


def _turn_response(thread_id: str, out: dict[str, Any]) -> dict[str, Any]:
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


def _stream_chat(request, user, thread_id, message=None, resume=None):
    async def events():
        queue = asyncio.Queue(maxsize=32)
        started = time.perf_counter()

        async def run():
            try:
                token = _bearer_token(request)
                thread_key = _thread_key(user["sub"], thread_id)
                async def invoke(graph_input, config):
                    state = {}
                    interrupts = ()
                    async for mode, data in agent.astream(
                        graph_input, config, stream_mode=["messages", "values", "updates"]
                    ):
                        if mode == "values":
                            state = data
                        elif mode == "updates":
                            interrupts = data.get("__interrupt__") or interrupts
                            if "tools" in data:
                                await queue.put(("reset", {}))
                        else:
                            chunk, metadata = data
                            if (isinstance(chunk, AIMessageChunk)
                                    and metadata.get("langgraph_node") == "agent"
                                    and not chunk.tool_call_chunks):
                                content = chunk.content
                                if isinstance(content, list):
                                    content = "".join(
                                        item.get("text", "") for item in content
                                        if isinstance(item, dict) and item.get("type") == "text"
                                    )
                                if content:
                                    await queue.put(("delta", {"text": content}))
                    return {**state, "__interrupt__": interrupts or state.get("__interrupt__")}

                async with trace_turn(thread_key, "resume" if resume is not None else "chat") as trace:
                    agent = build_agent(token, user["role"], thread_key, app.state.checkpointer, message)
                    out = await run_turn(agent, thread_key, message, resume, invoke=invoke)
                    if trace:
                        trace.outcome = out["status"]
                chats_total.labels(outcome=out["status"]).inc()
                await queue.put(("done", _turn_response(thread_id, out)))
            except ThreadNotFound:
                await queue.put(("error", {"message": "Không tìm thấy hội thoại."}))
            except TurnConflict as exc:
                await queue.put(("error", {"message": str(exc)}))
            except Exception as exc:
                chats_total.labels(outcome="error").inc()
                if status := _provider_limit_status(exc):
                    await queue.put(("error", {"message": "Đã chạm giới hạn sử dụng mô hình.", "status": status}))
                else:
                    await queue.put(("error", {"message": "Agent tạm thời không phản hồi."}))
            finally:
                chat_seconds.observe(time.perf_counter() - started)

        task = asyncio.create_task(run())
        try:
            yield f"event: start\ndata: {json.dumps({'thread_id': thread_id})}\n\n"
            while True:
                try:
                    event, data = await asyncio.wait_for(queue.get(), timeout=12)
                except asyncio.TimeoutError:
                    yield ": heartbeat\n\n"
                    continue
                yield f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
                if event in {"done", "error"}:
                    break
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    return StreamingResponse(
        events(), media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )


@app.post("/chat/stream")
async def stream_chat(body: ChatBody, request: Request, user: dict[str, Any] = Depends(current_user)):
    return _stream_chat(request, user, body.thread_id or str(uuid.uuid4()), message=body.message)


@app.post("/chat/resume/stream")
async def stream_resume(body: ResumeBody, request: Request, user: dict[str, Any] = Depends(current_user)):
    if user["role"] not in {"analyst", "admin"}:
        raise HTTPException(status_code=403, detail="viewer cannot approve")
    return _stream_chat(
        request, user, body.thread_id, resume={"approved": body.approve, "by": user["sub"]},
    )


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
        tool_denied_total.labels(tool=body.tool, role=user["role"]).inc()
        raise HTTPException(status_code=403, detail="forbidden")
    token = _bearer_token(request)
    args = dict(body.args)
    if body.tool == "create_credit_request":
        if not settings.agent_allow_verification_writes:
            raise HTTPException(status_code=403, detail="credit requests require chat approval")
        account_id = args.get("account_id")
        amount = args.get("requested_vnd")
        reason = args.get("reason")
        if not isinstance(account_id, str) or type(amount) is not int or not isinstance(reason, str):
            raise HTTPException(status_code=422, detail="invalid credit request arguments")
        key = args.get("idempotency_key") or idempotency_key(
            _thread_key(user["sub"], "direct"),
            account_id, amount, reason,
        )
        args["idempotency_key"] = key
        result = await _call_mcp(body.tool, args, token)
        return {"tool": body.tool, "result": result}
    if body.tool in {"run_python", "ask_research_agent"}:
        tools = {t.name: t for t in build_tools(token, user["role"], _thread_key(user["sub"], "direct"))}
        try:
            result = await tools[body.tool].ainvoke(args)
        except ValidationError:
            raise HTTPException(status_code=422, detail="invalid tool arguments") from None
        if isinstance(result, str) and result.startswith(("LỖI SANDBOX:", "LỖI A2A:")):
            raise HTTPException(status_code=502, detail="tool service unavailable")
        return {"tool": body.tool, "result": result}
    result = await _call_mcp(body.tool, args, token)
    return {"tool": body.tool, "result": result}


@app.get("/sandbox/probe")
async def sandbox_probe_ep(user: dict[str, Any] = Depends(current_user)) -> dict[str, Any]:
    try:
        return await sandbox_probe()
    except Exception:
        raise HTTPException(status_code=502, detail="sandbox service unavailable") from None
