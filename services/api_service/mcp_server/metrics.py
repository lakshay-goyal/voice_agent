"""Prometheus metrics for the MCP server. Tool calls themselves are counted by the tool gateway."""

from prometheus_client import Counter

MCP_ACCESS_DENIED_TOTAL = Counter(
    "mcp_access_denied_total",
    "MCP requests answered with 401",
    ["reason"],  # invalid_token | unknown_call | closed_call
)
