"""Unit tests for the embedding service HTTP API (a fake model is injected: no download, no ONNX)."""

import base64
import struct

import pytest
from fastapi.testclient import TestClient

from services.embedding_service.main import create_app
from services.embedding_service.model import EmbeddingModel
from services.embedding_service.routes import estimate_token_count, is_api_key_valid
from services.embedding_service.schemas import MAX_TEXTS_PER_REQUEST
from shared.config import Settings

MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"
API_KEY = "local-dev-key"
AUTH_HEADERS = {"Authorization": f"Bearer {API_KEY}"}


class FakeEmbeddingModel(EmbeddingModel):
    """Returns [len(text), 0.5, -1.0] for every text."""

    def __init__(self):
        self.calls: list[list[str]] = []

    @property
    def name(self) -> str:
        return MODEL_NAME

    @property
    def dimensions(self) -> int:
        return 3

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        return [[float(len(text)), 0.5, -1.0] for text in texts]


@pytest.fixture
def fake_model() -> FakeEmbeddingModel:
    return FakeEmbeddingModel()


def make_client(fake_model: FakeEmbeddingModel, api_key: str = API_KEY) -> TestClient:
    settings = Settings(openai_api_key=api_key, embedding_model=MODEL_NAME)
    app = create_app(settings=settings, model_loader=lambda _settings: fake_model)
    return TestClient(app)


def test_embeddings_in_openai_format(fake_model):
    with make_client(fake_model) as client:
        response = client.post(
            "/v1/embeddings",
            json={"input": ["hi", "refund policy"], "model": MODEL_NAME},
            headers=AUTH_HEADERS,
        )
    assert response.status_code == 200
    body = response.json()
    assert body["object"] == "list"
    assert body["model"] == MODEL_NAME
    assert body["data"] == [
        {"object": "embedding", "index": 0, "embedding": [2.0, 0.5, -1.0]},
        {"object": "embedding", "index": 1, "embedding": [13.0, 0.5, -1.0]},
    ]
    assert body["usage"] == {"prompt_tokens": 3, "total_tokens": 3}
    assert fake_model.calls == [["hi", "refund policy"]]


def test_single_string_input(fake_model):
    with make_client(fake_model) as client:
        response = client.post(
            "/v1/embeddings", json={"input": "hello", "model": MODEL_NAME}, headers=AUTH_HEADERS
        )
    assert response.status_code == 200
    assert len(response.json()["data"]) == 1


def test_base64_encoding_format(fake_model):
    with make_client(fake_model) as client:
        response = client.post(
            "/v1/embeddings",
            json={"input": "hello", "model": MODEL_NAME, "encoding_format": "base64"},
            headers=AUTH_HEADERS,
        )
    encoded = response.json()["data"][0]["embedding"]
    assert list(struct.unpack("<3f", base64.b64decode(encoded))) == [5.0, 0.5, -1.0]


def test_missing_or_wrong_key_is_rejected(fake_model):
    with make_client(fake_model) as client:
        missing = client.post("/v1/embeddings", json={"input": "hi", "model": MODEL_NAME})
        wrong = client.post(
            "/v1/embeddings",
            json={"input": "hi", "model": MODEL_NAME},
            headers={"Authorization": "Bearer nope"},
        )
    assert missing.status_code == 401
    assert wrong.status_code == 401
    assert wrong.json()["error"]["code"] == "invalid_api_key"
    assert fake_model.calls == []


def test_empty_configured_key_rejects_everything(fake_model):
    with make_client(fake_model, api_key="") as client:
        response = client.post(
            "/v1/embeddings", json={"input": "hi", "model": MODEL_NAME}, headers={"Authorization": "Bearer "}
        )
    assert response.status_code == 401


def test_unknown_model_and_wrong_dimensions(fake_model):
    with make_client(fake_model) as client:
        unknown = client.post("/v1/embeddings", json={"input": "hi", "model": "other"}, headers=AUTH_HEADERS)
        wrong_size = client.post(
            "/v1/embeddings",
            json={"input": "hi", "model": MODEL_NAME, "dimensions": 99},
            headers=AUTH_HEADERS,
        )
        right_size = client.post(
            "/v1/embeddings", json={"input": "hi", "model": MODEL_NAME, "dimensions": 3}, headers=AUTH_HEADERS
        )
    assert unknown.status_code == 404
    assert unknown.json()["error"]["code"] == "model_not_found"
    assert wrong_size.status_code == 400
    assert right_size.status_code == 200


def test_validation_limits(fake_model):
    too_many = ["text"] * (MAX_TEXTS_PER_REQUEST + 1)
    with make_client(fake_model) as client:
        batch_too_big = client.post(
            "/v1/embeddings", json={"input": too_many, "model": MODEL_NAME}, headers=AUTH_HEADERS
        )
        empty_list = client.post(
            "/v1/embeddings", json={"input": [], "model": MODEL_NAME}, headers=AUTH_HEADERS
        )
        blank_text = client.post(
            "/v1/embeddings", json={"input": ["  "], "model": MODEL_NAME}, headers=AUTH_HEADERS
        )
    assert batch_too_big.status_code == 422
    assert empty_list.status_code == 422
    assert blank_text.status_code == 422
    assert fake_model.calls == []


def test_health_endpoints(fake_model):
    with make_client(fake_model) as client:
        assert client.get("/health/live").json() == {"status": "ok"}
        ready = client.get("/health/ready")
        assert ready.status_code == 200
        assert ready.json() == {"status": "ok", "model": MODEL_NAME, "dimensions": 3}
        assert client.get("/metrics/").status_code == 200


def test_ready_is_503_before_the_model_is_loaded(fake_model):
    client = make_client(fake_model)  # no `with`: the start-up (model loading) has not run
    assert client.get("/health/ready").status_code == 503


def test_is_api_key_valid():
    assert is_api_key_valid("Bearer abc", "abc") is True
    assert is_api_key_valid("bearer abc", "abc") is True
    assert is_api_key_valid("Bearer abd", "abc") is False
    assert is_api_key_valid("Basic abc", "abc") is False
    assert is_api_key_valid(None, "abc") is False
    assert is_api_key_valid("Bearer ", "") is False


def test_estimate_token_count():
    assert estimate_token_count(["one two", "three"]) == 3
