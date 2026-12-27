"""
Keeps the MCP SDK's routine noise out of our logs.

A stateless server opens and closes a small session for every request. SDK 1.12 closes that
session while its message router is still listening, and then logs the closed stream as an
ERROR with a traceback, although the answer was already sent. Without this filter every
successful request would look like a failure. Any other SDK error is still logged.
"""

import logging

import anyio

SDK_LOGGER_NAME = "mcp"
TRANSPORT_LOGGER_NAME = "mcp.server.streamable_http"


class NormalSessionEndFilter(logging.Filter):
    """Drop only "the stream was closed" reports of the message router."""

    def filter(self, record: logging.LogRecord) -> bool:
        error = record.exc_info[1] if record.exc_info else None
        is_normal_end = (
            isinstance(error, anyio.ClosedResourceError) and "message router" in record.getMessage()
        )
        return not is_normal_end


_normal_session_end_filter = NormalSessionEndFilter()


def quiet_mcp_sdk_logs() -> None:
    """Safe to call at every start: a logger keeps the same filter object only once."""
    logging.getLogger(SDK_LOGGER_NAME).setLevel(logging.WARNING)
    logging.getLogger(TRANSPORT_LOGGER_NAME).addFilter(_normal_session_end_filter)
