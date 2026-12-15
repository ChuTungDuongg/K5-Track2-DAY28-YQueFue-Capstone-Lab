from prometheus_client import Counter, Histogram, generate_latest, CONTENT_TYPE_LATEST

chats_total = Counter(
    "day28_agent_chats_total",
    "Chat completions by outcome",
    ["outcome"],
)
chat_seconds = Histogram(
    "day28_agent_chat_seconds",
    "Chat latency seconds",
    buckets=(0.5, 1, 2, 5, 10, 20, 40, 80),
)
tool_denied_total = Counter(
    "day28_agent_tool_denied_total",
    "Tool denied by RBAC",
    ["tool", "role"],
)
a2a_tasks_total = Counter(
    "day28_a2a_tasks_total",
    "A2A tasks by outcome",
    ["outcome"],
)


def prometheus_body() -> tuple[bytes, str]:
    return generate_latest(), CONTENT_TYPE_LATEST
