"""
SMS gateway mock (port 8150) - a local twin of Twilio's Messages API.

Why it exists: with SMS_PROVIDER=twilio the notification service uses the
REAL Twilio adapter (TwilioSmsSender). Pointing it at this mock means every
SMS really travels over HTTP with Twilio's request/response format, and the
demo can list what was sent - with no Twilio account and no real phones.

Run with:  python -m services.sms_gateway_mock.main
"""

import os

# Give this service its own name in logs and traces (unless the environment says otherwise).
os.environ.setdefault("SERVICE_NAME", "sms-gateway-mock")

from contextlib import asynccontextmanager  # noqa: E402

import uvicorn  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor  # noqa: E402
from prometheus_client import make_asgi_app  # noqa: E402

from services.sms_gateway_mock.message_store import MessageStore  # noqa: E402
from services.sms_gateway_mock.routes import router  # noqa: E402
from shared.config import get_settings  # noqa: E402
from shared.telemetry import get_logger, setup_logging, setup_tracing, shutdown_tracing  # noqa: E402

SMS_GATEWAY_MOCK_PORT = 8150

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Start-up: an empty inbox. Shut-down: flush traces."""
    app.state.message_store = MessageStore()
    logger.info("SMS gateway mock started", extra={"port": SMS_GATEWAY_MOCK_PORT})
    yield
    shutdown_tracing()


def create_app() -> FastAPI:
    settings = get_settings()

    # Logging + tracing must be ready BEFORE we instrument the app (instrumenting adds a middleware).
    setup_logging(settings.service_name, settings.log_level)
    setup_tracing(settings)

    app = FastAPI(title="SMS Gateway Mock (Twilio-compatible)", lifespan=lifespan)
    app.state.settings = settings
    app.include_router(router)
    app.mount("/metrics", make_asgi_app())
    FastAPIInstrumentor.instrument_app(app, excluded_urls="health,metrics")
    return app


app = create_app()


if __name__ == "__main__":
    # access_log=False: keep the log focused on our own (PII-masked) lines.
    uvicorn.run(app, host="0.0.0.0", port=SMS_GATEWAY_MOCK_PORT, access_log=False)
