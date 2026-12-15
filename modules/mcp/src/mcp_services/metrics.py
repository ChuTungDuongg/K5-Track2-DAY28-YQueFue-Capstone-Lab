"""Prometheus metrics for the MCP servers."""

from __future__ import annotations

from prometheus_client import Counter, Histogram

# Required metric name from docs/API-SPEC.md
TOOL_DENIED_TOTAL = Counter(
    "day28_agent_tool_denied_total",
    "Total denied tool calls by tool and role",
    ["tool", "role"],
)

MCP_TOOL_CALLS_TOTAL = Counter(
    "day28_mcp_tool_calls_total",
    "Total MCP tool invocations by server, tool, and outcome",
    ["server", "tool", "outcome"],
)

MCP_TOOL_DURATION_SECONDS = Histogram(
    "day28_mcp_tool_duration_seconds",
    "MCP tool execution duration in seconds",
    ["server", "tool"],
)

MCP_AUTH_ERRORS_TOTAL = Counter(
    "day28_mcp_auth_errors_total",
    "Total MCP JWT authentication failures by server and reason",
    ["server", "reason"],
)
