import json
from uuid import uuid4

import pytest

from agent_api import tracing


@pytest.mark.asyncio
async def test_turn_exports_execution_timing_without_tool_arguments(monkeypatch):
    for name in ("langfuse_host", "langfuse_public_key", "langfuse_secret_key"):
        monkeypatch.setattr(tracing.settings, name, "private")
    monkeypatch.setattr(tracing.settings, "day28_tracing_enabled", True)
    batches = []

    async def capture(trace):
        batches.append(trace.events)

    monkeypatch.setattr(tracing, "export", capture)

    @tracing.traced_tool
    async def read_crm(account_id):
        return account_id

    async with tracing.trace_turn("analyst:fixture", "chat") as trace:
        callback = tracing.ModelTrace(trace)
        call_id = uuid4()
        callback.on_chat_model_start({}, ["private"], run_id=call_id)
        callback.on_llm_end("private", run_id=call_id)
        assert await read_crm("private") == "private"
        trace.outcome = "done"

    assert tracing.active_trace.get() is None
    assert "private" not in json.dumps(batches)
    assert batches[0][0]["body"]["sessionId"] == "analyst:fixture"
    hosts = {event["body"]["traceId"] for event in batches[0][1:]}
    assert hosts == {trace.id}
    assert {event["body"]["name"] for event in batches[0]} == {"agent-chat", "llm", "read_crm", "chat"}
    assert all(event["body"]["endTime"] >= event["body"]["startTime"] for event in batches[0][1:])
