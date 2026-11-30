"""
HashingEmbeddingProvider - a local embedding that needs no account and no model.

How it works (the "hashing trick"):
  1. Lowercase the text and split it into words. Very common words ("the", "is")
     are dropped because they appear everywhere and would make every text look alike.
  2. Every word AND every pair of neighbouring words (a "bigram", e.g. "refund policy")
     is hashed into one of `dimensions` buckets. The bucket's count goes up by one.
  3. The vector is L2-normalized (its length becomes 1), so cosine distance only
     looks at WHICH words appear, not how long the text is.

It does not understand synonyms like a real model would, but it is deterministic,
fast, pure Python, and good enough to find the article that shares the caller's words.
"""

import hashlib
import math
import re

from shared.embeddings.base import EmbeddingProvider

WORD_PATTERN = re.compile(r"[a-z0-9]+")

# Words that carry almost no meaning. Kept short on purpose (easy to read and change).
STOP_WORDS = {
    "a",
    "an",
    "and",
    "are",
    "as",
    "at",
    "be",
    "by",
    "can",
    "do",
    "does",
    "for",
    "from",
    "how",
    "i",
    "if",
    "in",
    "is",
    "it",
    "me",
    "my",
    "of",
    "on",
    "or",
    "our",
    "so",
    "that",
    "the",
    "this",
    "to",
    "was",
    "we",
    "what",
    "when",
    "where",
    "which",
    "will",
    "with",
    "you",
    "your",
}


def split_into_words(text: str) -> list[str]:
    """Lowercase words without punctuation and without stop words."""
    words = WORD_PATTERN.findall(text.lower())
    return [word for word in words if word not in STOP_WORDS]


def build_features(text: str) -> list[str]:
    """Single words plus pairs of neighbouring words ("bigrams")."""
    words = split_into_words(text)
    features = list(words)
    for index in range(len(words) - 1):
        features.append(f"{words[index]} {words[index + 1]}")
    return features


def bucket_for_feature(feature: str, dimensions: int) -> int:
    """
    Pick a bucket with a STABLE hash.

    We use md5 instead of Python's built-in hash(), because hash() changes every
    time Python starts - the same text would get a different vector after a restart.
    """
    digest = hashlib.md5(feature.encode("utf-8")).digest()
    number = int.from_bytes(digest[:8], "big")
    return number % dimensions


def l2_normalize(vector: list[float]) -> list[float]:
    """Scale the vector to length 1. An all-zero vector stays all zeros."""
    length = math.sqrt(sum(value * value for value in vector))
    if length == 0:
        return vector
    return [value / length for value in vector]


class HashingEmbeddingProvider(EmbeddingProvider):
    """Local, deterministic embeddings (see the module docstring)."""

    def __init__(self, dimensions: int = 384):
        if dimensions <= 0:
            raise ValueError("dimensions must be a positive number")
        self._dimensions = dimensions

    @property
    def dimensions(self) -> int:
        return self._dimensions

    @property
    def model_name(self) -> str:
        # The bucket count changes every vector, so it is part of the "model" name.
        return f"hashing-{self._dimensions}"

    def embed_one(self, text: str) -> list[float]:
        vector = [0.0] * self._dimensions
        for feature in build_features(text):
            vector[bucket_for_feature(feature, self._dimensions)] += 1.0
        return l2_normalize(vector)

    async def embed(self, texts: list[str]) -> list[list[float]]:
        return [self.embed_one(text) for text in texts]
