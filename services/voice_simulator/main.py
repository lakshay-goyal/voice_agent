"""
Voice simulator service (port 8100).

Run with:  python -m services.voice_simulator.main
"""

import os

# Give this service its own name in logs and traces (unless the environment says otherwise).
os.environ.setdefault("SERVICE_NAME", "voice-simulator")

from contextlib import asynccontextmanager  # noqa: E402

import uvicorn  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor  # noqa: E402
from prometheus_client import make_asgi_app  # noqa: E402

from services.voice_simulator.call_registry import CallRegistry  # noqa: E402
from services.voice_simulator.routes import router  # noqa: E402
from services.voice_simulator.webhook_client import create_webhook_client  # noqa: E402
from shared.config import get_settings  # noqa: E402
from shared.telemetry import get_logger, setup_logging, setup_tracing, shutdown_tracing  # noqa: E402

SIMULATOR_PORT = 8100

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Start-up: logging, tracing, webhook client. Shut-down: close them again."""
    settings = get_settings()
    setup_logging(settings.service_name, settings.log_level)
    setup_tracing(settings)
    app.state.webhook_client = create_webhook_client(settings)
    app.state.call_registry = CallRegistry()  # in-memory: dial idempotency + reconciliation lookups
    logger.info("Voice simulator started", extra={"api_base_url": settings.api_base_url})
    yield
    await app.state.webhook_client.close()
    shutdown_tracing()


def create_app() -> FastAPI:
    app = FastAPI(title="Voice Simulator (fake Vapi)", lifespan=lifespan)
    app.include_router(router)
    app.mount("/metrics", make_asgi_app())
    FastAPIInstrumentor.instrument_app(app)
    return app


app = create_app()


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=SIMULATOR_PORT)
