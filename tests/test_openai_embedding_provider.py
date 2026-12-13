"""Unit tests for OpenAIEmbeddingProvider (httpx.MockTransport: no network, no server)."""

import asyncio
import json

import httpx
import pytest

from shared.config import Settings
from shared.embeddings import create_embedding_provider
from shared.embeddings.hashing_provider import HashingEmbeddingProvider
from shared.embeddings.openai_provider import (
    EmbeddingAuthenticationError,
    EmbeddingProviderError,
    OpenAIEmbeddingProvider,
    split_into_batches,
)

DIMENSIONS = 4
BASE_URL = "http://embeddings.test/v1"


def vector_for(text: str) -> list[float]:
    """A recognisable fake vector: first number = text length."""
    return [float(len(text)), 0.0, 0.0, 1.0]


def ok_response(request: httpx.Request) -> httpx.Response:
    body = json.loads(request.content)
    # Return the items in REVERSE order to prove the provider sorts by `index`.
    items = [
        {"object": "embedding", "index": index, "embedding": vector_for(text)}
        for index, text in enumerate(body["input"])
    ]
    items.reverse()
    return httpx.Response(200, json={"object": "list", "data": items, "model": body["model"], "usage": {}})


def make_provider(handler, **overrides) -> OpenAIEmbeddingProvider:
    options = {
        "base_url": BASE_URL,
        "api_key": "secret-key",
        "model": "test-model",
        "dimensions": DIMENSIONS,
        "retry_base_seconds": 0.0,
        "transport": httpx.MockTransport(handler),
    }
    options.update(overrides)
    return OpenAIEmbeddingProvider(**options)


def test_request_format_and_auth_header():
    seen_requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append(request)
        return ok_response(request)

    vectors = asyncio.run(make_provider(handler).embed(["hello", "refund policy"]))

    assert vectors == [vector_for("hello"), vector_for("refund policy")]
    request = seen_requests[0]
    assert request.method == "POST"
    assert str(request.url) == "http://embeddings.test/v1/embeddings"
    assert request.headers["authorization"] == "Bearer secret-key"
    assert json.loads(request.content) == {
        "input": ["hello", "refund policy"],
        "model": "test-model",
        "dimensions": DIMENSIONS,
        "encoding_format": "float",
    }


def test_texts_are_sent_in_batches_and_keep_their_order():
    batch_sizes = []

    def handler(request: httpx.Request) -> httpx.Response:
        batch_sizes.append(len(json.loads(request.content)["input"]))
        return ok_response(request)

    texts = [f"text {'x' * number}" for number in range(5)]
    vectors = asyncio.run(make_provider(handler, max_batch_size=2).embed(texts))

    assert batch_sizes == [2, 2, 1]
    assert vectors == [vector_for(text) for text in texts]


def test_server_error_is_retried_then_succeeds():
    attempts = []

    def handler(request: httpx.Request) -> httpx.Response:
        attempts.append(1)
        if len(attempts) < 3:
            return httpx.Response(500, json={"error": {"message": "boom"}})
        return ok_response(request)

    vectors = asyncio.run(make_provider(handler).embed(["hello"]))
    assert len(attempts) == 3
    assert vectors == [vector_for("hello")]


def test_rate_limit_is_retried():
    attempts = []

    def handler(request: httpx.Request) -> httpx.Response:
        attempts.append(1)
        if len(attempts) == 1:
            return httpx.Response(429, headers={"Retry-After": "0"})
        return ok_response(request)

    asyncio.run(make_provider(handler).embed(["hello"]))
    assert len(attempts) == 2


def test_gives_up_after_max_attempts():
    attempts = []

    def handler(request: httpx.Request) -> httpx.Response:
        attempts.append(1)
        return httpx.Response(503)

    with pytest.raises(EmbeddingProviderError, match="failed 3 times"):
        asyncio.run(make_provider(handler, max_attempts=3).embed(["hello"]))
    assert len(attempts) == 3


def test_network_errors_are_retried():
    attempts = []

    def handler(request: httpx.Request) -> httpx.Response:
        attempts.append(1)
        if len(attempts) == 1:
            raise httpx.ConnectError("refused", request=request)
        return ok_response(request)

    asyncio.run(make_provider(handler).embed(["hello"]))
    assert len(attempts) == 2


def test_unauthorized_fails_at_once_with_a_clear_message():
    attempts = []

    def handler(request: httpx.Request) -> httpx.Response:
        attempts.append(1)
        return httpx.Response(401, json={"error": {"message": "bad key"}})

    with pytest.raises(EmbeddingAuthenticationError, match="OPENAI_API_KEY"):
        asyncio.run(make_provider(handler).embed(["hello"]))
    assert len(attempts) == 1


def test_other_client_errors_are_not_retried():
    attempts = []

    def handler(request: httpx.Request) -> httpx.Response:
        attempts.append(1)
        return httpx.Response(400, json={"error": {"message": "input too long"}})

    with pytest.raises(EmbeddingProviderError, match="input too long"):
        asyncio.run(make_provider(handler).embed(["hello"]))
    assert len(attempts) == 1


def test_wrong_vector_length_is_rejected():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": [{"index": 0, "embedding": [1.0, 2.0]}]})

    with pytest.raises(EmbeddingProviderError, match="4 numbers"):
        asyncio.run(make_provider(handler).embed(["hello"]))


def test_empty_input_makes_no_request():
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("no request expected")

    assert asyncio.run(make_provider(handler).embed([])) == []


def test_missing_api_key_is_a_configuration_error():
    with pytest.raises(EmbeddingAuthenticationError):
        OpenAIEmbeddingProvider(base_url=BASE_URL, api_key="", model="m", dimensions=4)


def test_split_into_batches():
    assert split_into_batches(["a", "b", "c", "d", "e"], 2) == [["a", "b"], ["c", "d"], ["e"]]


def test_factory_builds_openai_provider_from_settings():
    settings = Settings(
        embedding_provider="openai",
        openai_base_url="http://embedding-service:8140/v1/",
        openai_api_key="local-dev-key",
        embedding_model="sentence-transformers/all-MiniLM-L6-v2",
        embedding_dimensions=384,
    )
    provider = create_embedding_provider(settings)
    assert isinstance(provider, OpenAIEmbeddingProvider)
    assert provider.embeddings_url == "http://embedding-service:8140/v1/embeddings"
    assert provider.dimensions == 384
    assert provider.model_name == "sentence-transformers/all-MiniLM-L6-v2"


def test_factory_hashing_provider_follows_dimensions_setting():
    provider = create_embedding_provider(Settings(embedding_provider="hashing", embedding_dimensions=384))
    assert isinstance(provider, HashingEmbeddingProvider)
    assert provider.dimensions == 384
    assert provider.model_name == "hashing-384"
