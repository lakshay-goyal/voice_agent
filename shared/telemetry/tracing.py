"""
Distributed tracing with OpenTelemetry -> exported to Jaeger (OTLP).

A "trace" follows one request across many services. When we put an
event on the event bus we also store the trace context inside the event
(see inject_trace_context) so the consumer can continue the same trace.
"""

from opentelemetry import propagate, trace
from opentelemetry.context import Context
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from shared.config import Settings

_tracing_ready = False


def setup_tracing(settings: Settings) -> None:
    """Call once when a service starts."""
    global _tracing_ready
    if _tracing_ready:
        return

    provider = TracerProvider(resource=Resource.create({"service.name": settings.service_name}))

    if settings.telemetry_enabled:
        exporter = OTLPSpanExporter(endpoint=settings.otel_exporter_endpoint, insecure=True)
        provider.add_span_processor(BatchSpanProcessor(exporter))

    trace.set_tracer_provider(provider)

    # Automatic spans for database, redis and outgoing HTTP calls
    from opentelemetry.instrumentation.asyncpg import AsyncPGInstrumentor
    from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
    from opentelemetry.instrumentation.redis import RedisInstrumentor

    AsyncPGInstrumentor().instrument()
    RedisInstrumentor().instrument()
    HTTPXClientInstrumentor().instrument()

    _tracing_ready = True


def shutdown_tracing() -> None:
    """Flush spans that are still in memory before the process exits."""
    provider = trace.get_tracer_provider()
    if hasattr(provider, "shutdown"):
        provider.shutdown()


def get_tracer(name: str) -> trace.Tracer:
    return trace.get_tracer(name)


def inject_trace_context() -> dict[str, str]:
    """Return the current trace context as a small dict (to store inside an event)."""
    carrier: dict[str, str] = {}
    propagate.inject(carrier)
    return carrier


def extract_trace_context(carrier: dict[str, str] | None) -> Context:
    """Turn the dict stored inside an event back into a trace context."""
    return propagate.extract(carrier or {})
