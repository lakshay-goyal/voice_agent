"""Expose the logging and tracing setup used by every service."""

from shared.telemetry.logging_setup import get_logger, setup_logging
from shared.telemetry.tracing import (
    extract_trace_context,
    get_tracer,
    inject_trace_context,
    setup_tracing,
    shutdown_tracing,
)

__all__ = [
    "get_logger",
    "setup_logging",
    "setup_tracing",
    "shutdown_tracing",
    "get_tracer",
    "inject_trace_context",
    "extract_trace_context",
]
