"""
Embedding service (port 8140) - an OpenAI-compatible embeddings API, run locally.

WHY a separate service instead of loading the model inside the API?
  - the model (~90 MB, CPU heavy) is loaded ONCE, not in every API process;
  - the API talks to it exactly like it would talk to api.openai.com, so moving
    to a hosted model is a configuration change (OPENAI_BASE_URL / key / model);
  - it can be scaled and monitored on its own.

Model: sentence-transformers/all-MiniLM-L6-v2 (384 dimensions) through fastembed
(ONNX runtime, no PyTorch), baked into the Docker image at build time.

Run with:  python -m services.embedding_service.main
"""

import os

# Give this service its own name in logs and traces (unless the environment says otherwise).
os.environ.setdefault("SERVICE_NAME", "embedding-service")

import asyncio  # noqa: E402
from collections.abc import Callable  # noqa: E402
from contextlib import asynccontextmanager  # noqa: E402

import uvicorn  # noqa: E402
from fastapi import FastAPI, Request  # noqa: E402
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor  # noqa: E402
from prometheus_client import make_asgi_app  # noqa: E402

from services.embedding_service.metrics import EMBEDDING_SERVICE_MODEL_LOADED  # noqa: E402
from services.embedding_service.model import EmbeddingModel, FastEmbedModel  # noqa: E402
from services.embedding_service.routes import EmbeddingApiError, build_error_response, router  # noqa: E402
from shared.config import Settings, get_settings  # noqa: E402
from shared.telemetry import get_logger, setup_logging, setup_tracing, shutdown_tracing  # noqa: E402

EMBEDDING_SERVICE_PORT = 8140
# At most this many requests run the model at the same time (CPU bound work).
MAX_CONCURRENT_INFERENCES = 2

logger = get_logger(__name__)

ModelLoader = Callable[[Settings], EmbeddingModel]


def load_fastembed_model(settings: Settings) -> EmbeddingModel:
    """The real model loader (blocking: reads ~90 MB of ONNX weights)."""
    return FastEmbedModel(settings.embedding_model)


def create_app(settings: Settings | None = None, model_loader: ModelLoader = load_fastembed_model) -> FastAPI:
    """
    Build the app. Tests pass `model_loader` returning a fake model, so no model
    is downloaded or loaded in unit tests.
    """
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        """Start-up: load the model once (in a thread). Shut-down: flush traces."""
        app.state.embedding_model = None
        app.state.inference_semaphore = asyncio.Semaphore(MAX_CONCURRENT_INFERENCES)
        if not settings.openai_api_key:
            logger.warning("OPENAI_API_KEY is empty: every embedding request will be rejected")
        model = await asyncio.to_thread(model_loader, settings)
        app.state.embedding_model = model
        EMBEDDING_SERVICE_MODEL_LOADED.set(1)
        logger.info(
            "Embedding service started",
            extra={"port": EMBEDDING_SERVICE_PORT, "model": model.name, "dimensions": model.dimensions},
        )
        yield
        EMBEDDING_SERVICE_MODEL_LOADED.set(0)
        shutdown_tracing()

    # Logging + tracing must be ready BEFORE we instrument the app (instrumenting adds a middleware).
    setup_logging(settings.service_name, settings.log_level)
    setup_tracing(settings)

    app = FastAPI(title="Embedding Service (OpenAI-compatible)", lifespan=lifespan)
    app.state.settings = settings
    app.state.embedding_model = None
    app.include_router(router)
    app.mount("/metrics", make_asgi_app())

    @app.exception_handler(EmbeddingApiError)
    async def handle_embedding_api_error(request: Request, error: EmbeddingApiError):
        return build_error_response(error)

    FastAPIInstrumentor.instrument_app(app, excluded_urls="health,metrics")
    return app


if __name__ == "__main__":
    # access_log=False: health checks every few seconds would flood the logs.
    uvicorn.run(create_app(), host="0.0.0.0", port=EMBEDDING_SERVICE_PORT, access_log=False)
