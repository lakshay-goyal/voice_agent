"""
Structured (JSON) logging.

Every log line is one JSON object, and it automatically contains the
current trace_id / span_id so you can jump from a log line to the trace
in Jaeger.

Usage:
    logger = get_logger(__name__)
    logger.info("call started", extra={"call_id": call_id})
"""

import json
import logging
import sys
from datetime import datetime, timezone

from opentelemetry import trace

# Fields that every LogRecord has by default - we don't want to repeat them.
_STANDARD_FIELDS = set(logging.LogRecord("", 0, "", 0, "", None, None).__dict__.keys()) | {
    "message",
    "asctime",
}


class JsonFormatter(logging.Formatter):
    """Render log records as JSON with service identity and available trace details."""

    def __init__(self, service_name: str):
        super().__init__()
        self.service_name = service_name

    def format(self, record: logging.LogRecord) -> str:
        log_line = {
            "time": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "service": self.service_name,
            "logger": record.name,
            "message": record.getMessage(),
        }

        # Add trace ids from OpenTelemetry (if we are inside a span)
        span_context = trace.get_current_span().get_span_context()
        if span_context.is_valid:
            log_line["trace_id"] = format(span_context.trace_id, "032x")
            log_line["span_id"] = format(span_context.span_id, "016x")

        # Add anything passed through extra={...}
        for key, value in record.__dict__.items():
            if key not in _STANDARD_FIELDS and not key.startswith("_"):
                log_line[key] = value

        if record.exc_info:
            log_line["exception"] = self.formatException(record.exc_info)

        return json.dumps(log_line, default=str)


def setup_logging(service_name: str, level: str = "INFO") -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter(service_name))

    root_logger = logging.getLogger()
    root_logger.handlers = [handler]
    root_logger.setLevel(level.upper())

    # These libraries are very chatty - keep them quiet.
    for noisy in ("httpx", "httpcore", "uvicorn.access"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
