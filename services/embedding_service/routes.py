"""
HTTP endpoints of the embedding service.

    GET  /health/live      process is up
    GET  /health/ready     the model is loaded (compose waits for this before starting the API)
    POST /v1/embeddings    OpenAI-compatible embeddings (needs `Authorization: Bearer <OPENAI_API_KEY>`)

Errors use OpenAI's shape `{"error": {"message", "type", "code"}}` so OpenAI
clients show a useful message.
"""

import asyncio
import base64
import hmac
import struct
import time

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from services.embedding_service.metrics import (
    EMBEDDING_SERVICE_BATCH_SIZE,
    EMBEDDING_SERVICE_INFERENCE_SECONDS,
    EMBEDDING_SERVICE_REQUESTS_TOTAL,
    EMBEDDING_SERVICE_TEXTS_TOTAL,
)
from services.embedding_service.model import EmbeddingModel
from services.embedding_service.schemas import (
    EmbeddingItem,
    EmbeddingRequest,
    EmbeddingResponse,
    EmbeddingUsage,
)
from shared.config import Settings
from shared.telemetry import get_logger, get_tracer

logger = get_logger(__name__)
tracer = get_tracer(__name__)

router = APIRouter()


class EmbeddingApiError(Exception):
    """An error answered in the OpenAI error format (see main.py exception handler)."""

    def __init__(self, status_code: int, message: str, error_type: str, code: str):
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.error_type = error_type
        self.code = code


def build_error_response(error: EmbeddingApiError) -> JSONResponse:
    body = {"error": {"message": error.message, "type": error.error_type, "code": error.code}}
    return JSONResponse(status_code=error.status_code, content=body)


def is_api_key_valid(authorization_header: str | None, configured_api_key: str) -> bool:
    """
    True when the header is exactly `Bearer <configured key>`.

    - An EMPTY configured key rejects everything (a missing secret must never mean "open").
    - hmac.compare_digest takes the same time for every wrong key, so an attacker
      cannot guess the key character by character from response times.
    """
    if not configured_api_key or not authorization_header:
        return False
    scheme, _, presented_key = authorization_header.partition(" ")
    if scheme.lower() != "bearer" or not presented_key:
        return False
    return hmac.compare_digest(presented_key.strip().encode("utf-8"), configured_api_key.encode("utf-8"))


def estimate_token_count(texts: list[str]) -> int:
    """
    Rough token count for the `usage` field (about one token per word piece).

    OpenAI bills by tokens; we do not bill, so an estimate is enough and keeps
    us independent of the model's tokenizer internals.
    """
    return sum(max(1, len(text.split())) for text in texts)


def encode_vector_as_base64(vector: list[float]) -> str:
    """OpenAI's base64 format: the float32 values as little-endian bytes."""
    packed = struct.pack(f"<{len(vector)}f", *vector)
    return base64.b64encode(packed).decode("ascii")


def get_settings_from_app(request: Request) -> Settings:
    return request.app.state.settings


def get_model_from_app(request: Request) -> EmbeddingModel | None:
    return getattr(request.app.state, "embedding_model", None)


async def require_api_key(request: Request) -> None:
    """FastAPI dependency: reject requests without the right Bearer key."""
    settings = get_settings_from_app(request)
    if not is_api_key_valid(request.headers.get("authorization"), settings.openai_api_key):
        EMBEDDING_SERVICE_REQUESTS_TOTAL.labels(outcome="unauthorized").inc()
        raise EmbeddingApiError(401, "Invalid or missing API key", "invalid_request_error", "invalid_api_key")


@router.get("/health/live")
async def health_live() -> dict:
    return {"status": "ok"}


@router.get("/health/ready")
async def health_ready(request: Request) -> JSONResponse:
    model = get_model_from_app(request)
    if model is None:
        return JSONResponse(status_code=503, content={"status": "loading"})
    return JSONResponse(content={"status": "ok", "model": model.name, "dimensions": model.dimensions})


@router.post("/v1/embeddings", dependencies=[Depends(require_api_key)])
async def create_embeddings(body: EmbeddingRequest, request: Request) -> EmbeddingResponse:
    model = get_model_from_app(request)
    if model is None:
        EMBEDDING_SERVICE_REQUESTS_TOTAL.labels(outcome="error").inc()
        raise EmbeddingApiError(
            503, "The embedding model is still loading", "server_error", "model_not_ready"
        )
    check_request_matches_model(body, model)

    texts = body.texts()
    with tracer.start_as_current_span("embedding_service embed") as span:
        span.set_attribute("embedding.model", model.name)
        span.set_attribute("embedding.text_count", len(texts))
        started_at = time.perf_counter()
        # The model is CPU work that blocks: run it in a worker thread so the event
        # loop keeps answering health checks. The semaphore stops many parallel
        # requests from fighting over the same CPU cores.
        async with request.app.state.inference_semaphore:
            vectors = await asyncio.to_thread(model.embed_texts, texts)
        elapsed_seconds = time.perf_counter() - started_at

    EMBEDDING_SERVICE_INFERENCE_SECONDS.observe(elapsed_seconds)
    EMBEDDING_SERVICE_BATCH_SIZE.observe(len(texts))
    EMBEDDING_SERVICE_TEXTS_TOTAL.inc(len(texts))
    EMBEDDING_SERVICE_REQUESTS_TOTAL.labels(outcome="ok").inc()

    items = []
    for index, vector in enumerate(vectors):
        embedding = encode_vector_as_base64(vector) if body.encoding_format == "base64" else vector
        items.append(EmbeddingItem(index=index, embedding=embedding))
    token_count = estimate_token_count(texts)
    return EmbeddingResponse(
        data=items,
        model=model.name,
        usage=EmbeddingUsage(prompt_tokens=token_count, total_tokens=token_count),
    )


def check_request_matches_model(body: EmbeddingRequest, model: EmbeddingModel) -> None:
    """We serve exactly one model with a fixed vector length; say so clearly otherwise."""
    if body.model != model.name:
        EMBEDDING_SERVICE_REQUESTS_TOTAL.labels(outcome="invalid").inc()
        raise EmbeddingApiError(
            404,
            f"The model '{body.model}' does not exist here (served: '{model.name}')",
            "invalid_request_error",
            "model_not_found",
        )
    if body.dimensions is not None and body.dimensions != model.dimensions:
        EMBEDDING_SERVICE_REQUESTS_TOTAL.labels(outcome="invalid").inc()
        raise EmbeddingApiError(
            400,
            f"This model only returns {model.dimensions} dimensions",
            "invalid_request_error",
            "unsupported_dimensions",
        )
