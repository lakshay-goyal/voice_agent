"""
Commerce mock service (port 8130) - the diagram box "Commerce / CRM APIs".

A small fake online store so the whole platform runs locally with no accounts:
  - answers order / product / customer lookups (the agent's "Live API lookup")
  - sends signed commerce webhooks to the API (the "Business envelope")

Run with:  python -m services.commerce_mock.main
"""

import os

# Give this service its own name in logs and traces (unless the environment says otherwise).
os.environ.setdefault("SERVICE_NAME", "commerce-mock")

from contextlib import asynccontextmanager  # noqa: E402

import uvicorn  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor  # noqa: E402
from prometheus_client import make_asgi_app  # noqa: E402

from services.commerce_mock.routes import router  # noqa: E402
from services.commerce_mock.store_data import StoreData  # noqa: E402
from services.commerce_mock.webhook_sender import CommerceWebhookSender  # noqa: E402
from shared.config import get_settings  # noqa: E402
from shared.telemetry import get_logger, setup_logging, setup_tracing, shutdown_tracing  # noqa: E402

COMMERCE_MOCK_PORT = 8130

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Start-up: fresh store data and the webhook sender. Shut-down: flush traces."""
    settings = get_settings()
    app.state.store_data = StoreData()
    app.state.webhook_sender = CommerceWebhookSender(settings)
    logger.info(
        "Commerce mock started", extra={"port": COMMERCE_MOCK_PORT, "api_base_url": settings.api_base_url}
    )
    yield
    shutdown_tracing()


def create_app() -> FastAPI:
    settings = get_settings()

    # Logging + tracing must be ready BEFORE we instrument the app (instrumenting adds a middleware).
    setup_logging(settings.service_name, settings.log_level)
    setup_tracing(settings)

    app = FastAPI(title="Commerce Mock (fake store)", lifespan=lifespan)
    app.include_router(router)
    app.mount("/metrics", make_asgi_app())
    FastAPIInstrumentor.instrument_app(app, excluded_urls="health,metrics")
    return app


app = create_app()


if __name__ == "__main__":
    # access_log=False: lookup URLs contain customer phone numbers (PII) in the query string.
    uvicorn.run(app, host="0.0.0.0", port=COMMERCE_MOCK_PORT, access_log=False)
