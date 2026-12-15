"""Metadata-only Agent tracing through the pinned Langfuse ingestion API."""

import asyncio
import json
from contextlib import asynccontextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from functools import wraps
from uuid import uuid4

import httpx
from langchain_core.callbacks import BaseCallbackHandler
from langgraph.errors import GraphInterrupt
from prometheus_client import Counter

from agent_api.config import settings

exports = Counter("day28_agent_trace_exports_total", "Agent trace export batches", ["outcome"])

def now():
    return datetime.now(UTC).isoformat()


class TurnTrace:
    def __init__(self, session, operation):
        self.id = uuid4().hex
        self.started = now()
        self.operation = operation
        self.outcome = "error"
        self.events = [self.event("trace-create", {
            "id": self.id, "name": "agent-chat", "sessionId": session,
            "timestamp": self.started,
        })]

    @staticmethod
    def event(kind, body):
        return {"id": uuid4().hex, "timestamp": now(), "type": kind, "body": body}

    def span(self, name, start, outcome, *, generation=False):
        body = {
            "id": uuid4().hex, "traceId": self.id, "name": name,
            "startTime": start, "endTime": now(),
            "level": "ERROR" if outcome == "error" else "DEFAULT",
            "metadata": {"outcome": outcome},
        }
        if generation:
            body["model"] = "llm"
        self.events.append(self.event("generation-create" if generation else "span-create", body))


active_trace = ContextVar("day28_trace", default=None)


async def export(trace):
    url = settings.langfuse_host.rstrip("/") + "/api/public/ingestion"
    try:
        async with asyncio.timeout(2):
            async with httpx.AsyncClient(trust_env=False) as client:
                response = await client.post(url, auth=(settings.langfuse_public_key, settings.langfuse_secret_key),
                                             json={"batch": trace.events})
                response.raise_for_status()
                outcome = "error" if response.status_code == 207 and response.json().get("errors") else "ok"
    except (TimeoutError, httpx.HTTPError, ValueError, AttributeError):
        outcome = "error"
    exports.labels(outcome=outcome).inc()


@asynccontextmanager
async def trace_turn(session, operation):
    if not settings.day28_tracing_enabled or not all(
        (settings.langfuse_host, settings.langfuse_public_key, settings.langfuse_secret_key)
    ):
        yield None
        return
    trace = TurnTrace(session, operation)
    token = active_trace.set(trace)
    try:
        yield trace
    except asyncio.CancelledError:
        trace.outcome = "cancelled"
        raise
    finally:
        active_trace.reset(token)
        trace.span(trace.operation, trace.started, trace.outcome)
        await export(trace)


def traced_tool(fn):
    @wraps(fn)
    async def execute(*args, **kwargs):
        trace = active_trace.get()
        if trace is None:
            return await fn(*args, **kwargs)
        started = now()
        outcome = "error"
        try:
            result = await fn(*args, **kwargs)
            outcome = "ok"
            if isinstance(result, str):
                if result.startswith("TỪ CHỐI:"):
                    outcome = "denied"
                elif result.startswith(("LỖI", "THAM SỐ KHÔNG HỢP LỆ")):
                    outcome = "error"
                elif result == "Người duyệt đã từ chối":
                    outcome = "rejected"
                elif fn.__name__ == "run_python" and json.loads(result).get("exit_code") != 0:
                    outcome = "error"
            return result
        except GraphInterrupt:
            outcome = "approval_required"
            raise
        except asyncio.CancelledError:
            outcome = "cancelled"
            raise
        finally:
            trace.span(fn.__name__, started, outcome)
    return execute


class ModelTrace(BaseCallbackHandler):
    run_inline = True

    def __init__(self, trace):
        self.trace = trace
        self.starts = {}

    def on_chat_model_start(self, serialized, messages, *, run_id, **kwargs):
        self.starts[run_id] = now()

    def on_llm_end(self, response, *, run_id, **kwargs):
        self.finish(run_id, "ok")

    def on_llm_error(self, error, *, run_id, **kwargs):
        self.finish(run_id, "error")

    def finish(self, run_id, outcome):
        started = self.starts.pop(run_id, None)
        if started:
            self.trace.span("llm", started, outcome, generation=True)
