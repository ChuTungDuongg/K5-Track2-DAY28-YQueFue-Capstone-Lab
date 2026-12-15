"""Opt-in, metadata-only Langfuse 3 ingestion. Uses LiteLLM image dependencies."""

import math
import os
import uuid
from datetime import UTC, datetime

import httpx
from litellm.integrations.custom_logger import CustomLogger

INGEST = "http://langfuse-web:3000/api/public/ingestion"


def batch(payload, failed):
    # Never forward request metadata, provider responses, error text or caller IDs.
    alias = payload.get("model_group")
    if alias not in ("llm", "embed"):
        return None
    trace = uuid.uuid4().hex
    start = datetime.fromtimestamp(payload["startTime"], UTC).isoformat()
    end = datetime.fromtimestamp(payload["endTime"], UTC).isoformat()
    generation = {
        "traceId": trace,
        "id": uuid.uuid4().hex,
        "name": alias,
        "model": os.environ["LLM_MODEL"] if alias == "llm" else "embed",
        "startTime": start,
        "endTime": end,
        "level": "ERROR" if failed else "DEFAULT",
        "usageDetails": {
            label: payload[key]
            for label, key in (("input", "prompt_tokens"), ("output", "completion_tokens"))
            if type(payload.get(key)) is int and payload[key] >= 0
        },
    }
    cost = payload.get("response_cost")
    if type(cost) in (float, int) and math.isfinite(cost) and cost >= 0:
        generation["costDetails"] = {"total": cost}
    return {"batch": [
        {"id": uuid.uuid4().hex, "timestamp": start, "type": "trace-create",
         "body": {"id": trace, "name": "gateway", "timestamp": start}},
        {"id": uuid.uuid4().hex, "timestamp": end, "type": "generation-create",
         "body": generation},
    ]}


class GatewayTelemetry(CustomLogger):
    async def emit(self, kwargs, failed):
        if os.getenv("DAY28_TRACING_ENABLED", "").lower() not in {"true", "1"}:
            return
        public = os.getenv("GATEWAY_LANGFUSE_PUBLIC_KEY")
        secret = os.getenv("GATEWAY_LANGFUSE_SECRET_KEY")
        if not public or not secret:
            return
        try:
            events = batch(kwargs.get("standard_logging_object") or {}, failed)
            if events:
                async with httpx.AsyncClient(timeout=2, trust_env=False) as client:
                    await client.post(INGEST, auth=(public, secret), json=events)
        except (httpx.HTTPError, KeyError, ValueError, TypeError, OverflowError, OSError):
            # Telemetry is best effort. Never log the request, response or exception.
            return

    async def async_log_success_event(self, kwargs, response_obj, start_time, end_time):
        await self.emit(kwargs, False)

    async def async_log_failure_event(self, kwargs, response_obj, start_time, end_time):
        await self.emit(kwargs, True)


handler = GatewayTelemetry()
