"""Reference Prometheus & Langfuse instrumentation for Day 28 teammates.

Copy the relevant metric definitions or Langfuse helpers into:
- C (`agent-api`, `research-agent`)
- A (`mcp-data`, `mcp-knowledge`, `mcp-actions`)
- B (`pipeline`)
"""

from __future__ import annotations

import os
from typing import Any

from prometheus_client import Counter, Gauge, Histogram

FORBIDDEN_PROMETHEUS_LABELS = frozenset(
    {"user_id", "thread_id", "session_id", "prompt", "trace_id", "token", "password"}
)


def assert_safe_labels(label_names: list[str] | tuple[str, ...]) -> None:
    """Reject high-cardinality or sensitive Prometheus label names."""
    bad = FORBIDDEN_PROMETHEUS_LABELS.intersection(label_names)
    if bad:
        raise ValueError(f"Forbidden Prometheus label(s): {sorted(bad)}")


# ---------------------------------------------------------------------------
# Mandatory Prometheus metrics (docs/API-SPEC.md)
# ---------------------------------------------------------------------------

AGENT_CHATS_TOTAL = Counter(
    "day28_agent_chats_total",
    "Total agent chat completions by outcome (done, approval_required, error)",
    ["outcome"],
)

AGENT_CHAT_SECONDS = Histogram(
    "day28_agent_chat_seconds",
    "Agent chat end-to-end latency in seconds",
    buckets=(0.5, 1, 2, 5, 10, 20, 40, 80),
)

AGENT_TOOL_DENIED_TOTAL = Counter(
    "day28_agent_tool_denied_total",
    "Total tool calls denied by RBAC",
    ["tool", "role"],
)

PIPELINE_STEPS_TOTAL = Counter(
    "day28_pipeline_steps_total",
    "Total pipeline step executions by step and outcome",
    ["step", "outcome"],
)

PIPELINE_GOLD_VERSION = Gauge(
    "day28_pipeline_gold_version",
    "Current published Gold dataset version",
)

PIPELINE_PUBLISHED_SECONDS = Gauge(
    "day28_pipeline_published_seconds",
    "Unix timestamp of the latest Gold publication",
)

PIPELINE_CDC_DELAY_SECONDS = Gauge(
    "day28_pipeline_cdc_delay_seconds",
    "Observed CDC replication/ingestion delay in seconds",
)

SANDBOX_RUNS_TOTAL = Counter(
    "day28_sandbox_runs_total",
    "Total sandbox executions by outcome (ok, error, timeout)",
    ["outcome"],
)

A2A_TASKS_TOTAL = Counter(
    "day28_a2a_tasks_total",
    "Total A2A research tasks by outcome (ok, error)",
    ["outcome"],
)

# Optional legal-grounding counters for RAG quality checks
LEGAL_EMPTY_GROUNDING_TOTAL = Counter(
    "day28_legal_empty_grounding_total",
    "Responses where no supporting legal documents were retrieved",
    ["role"],
)

LEGAL_UNGROUNDED_CITATION_TOTAL = Counter(
    "day28_legal_ungrounded_citation_total",
    "Responses containing doc citations not present in retrieved results",
    ["role"],
)


# ---------------------------------------------------------------------------
# Langfuse v3 trace/span helper (one 'agent-chat' trace per turn)
# ---------------------------------------------------------------------------


def build_langfuse_client() -> Any | None:
    """Return a Langfuse client if env vars are configured, else None."""
    host = os.environ.get("LANGFUSE_HOST", "").strip()
    public_key = os.environ.get("LANGFUSE_PUBLIC_KEY", "").strip()
    secret_key = os.environ.get("LANGFUSE_SECRET_KEY", "").strip()
    if not (host and public_key and secret_key):
        return None

    from langfuse import Langfuse  # lazy import so services without SDK can still use metrics

    return Langfuse(host=host, public_key=public_key, secret_key=secret_key)


def record_agent_turn(
    client: Any | None,
    *,
    user_id: str,
    thread_id: str,
    outcome: str,
    model: str = "llm",
    tool_spans: list[dict[str, Any]] | None = None,
    doc_ids: list[str] | None = None,
) -> str | None:
    """Create one 'agent-chat' trace with CHAT and TOOL spans (no secrets/PII)."""
    if client is None:
        return None

    session_id = f"{user_id}:{thread_id}"
    trace = client.trace(
        name="agent-chat",
        session_id=session_id,
        user_id=user_id,
        metadata={"outcome": outcome, "doc_ids": doc_ids or []},
    )
    trace.generation(
        name="CHAT",
        model=model,
        metadata={"outcome": outcome},
    )
    for span in tool_spans or []:
        trace.span(
            name=f"TOOL:{span.get('name', 'unknown')}",
            metadata={
                "outcome": span.get("outcome", "ok"),
                "doc_ids": span.get("doc_ids", []),
            },
        )
    client.flush()
    return getattr(trace, "id", None)
