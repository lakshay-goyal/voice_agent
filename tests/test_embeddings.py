"""Unit tests for the local hashing embedding provider and the pgvector text format."""

import asyncio
import math

from shared.config import Settings
from shared.embeddings import create_embedding_provider, to_pgvector_literal
from shared.embeddings.hashing_provider import HashingEmbeddingProvider, build_features


def cosine_similarity(first: list[float], second: list[float]) -> float:
    return sum(a * b for a, b in zip(first, second))  # both vectors have length 1


def embed(texts: list[str]) -> list[list[float]]:
    return asyncio.run(HashingEmbeddingProvider(dimensions=384).embed(texts))


def test_same_text_gives_the_same_vector_every_time():
    first = embed(["How do I get a refund?"])[0]
    second = asyncio.run(HashingEmbeddingProvider(dimensions=384).embed(["How do I get a refund?"]))[0]
    assert first == second


def test_vectors_have_the_configured_length_and_unit_norm():
    vectors = embed(["Refund policy for damaged items", "Shipping takes three days"])
    for vector in vectors:
        assert len(vector) == 384
        assert math.isclose(math.sqrt(sum(value * value for value in vector)), 1.0, rel_tol=1e-9)


def test_text_with_only_stop_words_gives_a_zero_vector():
    vector = embed(["how do I"])[0]
    assert all(value == 0.0 for value in vector)


def test_similar_text_is_closer_than_unrelated_text():
    question, refund_article, shipping_article = embed(
        [
            "can I get a refund for a damaged order",
            "Refund policy: damaged orders get a full refund within 30 days.",
            "Shipping: parcels are delivered by courier within three working days.",
        ]
    )
    assert cosine_similarity(question, refund_article) > cosine_similarity(question, shipping_article)


def test_features_include_words_and_bigrams_without_stop_words():
    assert build_features("The Refund Policy") == ["refund", "policy", "refund policy"]


def test_factory_creates_hashing_provider_with_settings_dimensions():
    provider = create_embedding_provider(Settings(embedding_provider="hashing", embedding_dimensions=64))
    assert isinstance(provider, HashingEmbeddingProvider)
    assert provider.dimensions == 64


def test_pgvector_literal_format():
    assert to_pgvector_literal([0.5, -0.25, 0.0]) == "[0.500000,-0.250000,0.000000]"


def test_hashing_provider_defaults_to_384_dimensions_and_names_its_model():
    provider = HashingEmbeddingProvider()
    assert provider.dimensions == 384
    assert provider.model_name == "hashing-384"


def test_settings_default_dimensions_match_the_pgvector_column():
    assert Settings().embedding_dimensions == 384  # knowledge_chunks.embedding is vector(384) (migration 012)
