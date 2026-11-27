"""
The embedding MODEL behind the service.

`EmbeddingModel` is a tiny interface so the HTTP code never touches the model
library directly. That has two benefits:
  - unit tests inject a fake model (no 90 MB download, no ONNX runtime needed);
  - swapping fastembed for another library later only changes this file.

`FastEmbedModel` uses fastembed: the sentence-transformer model exported to
ONNX, so it runs on a plain CPU without PyTorch. The Docker image downloads the
model at BUILD time into FASTEMBED_CACHE_PATH (see Dockerfile), so the running
container never needs the internet.
"""

import os
from abc import ABC, abstractmethod

from shared.telemetry import get_logger

logger = get_logger(__name__)


class EmbeddingModel(ABC):
    """Turns texts into vectors. Methods are BLOCKING (CPU work): call them in a thread."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Model id, e.g. 'sentence-transformers/all-MiniLM-L6-v2'."""

    @property
    @abstractmethod
    def dimensions(self) -> int:
        """Length of every vector this model returns."""

    @abstractmethod
    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        """One vector per text, same order as `texts`."""


class FastEmbedModel(EmbeddingModel):
    """A sentence-transformer model run with fastembed (ONNX runtime, no torch)."""

    # Texts per ONNX run. Bigger batches are faster but need more memory.
    INFERENCE_BATCH_SIZE = 32

    def __init__(self, model_name: str, cache_dir: str | None = None):
        # Imported here so the rest of the code base (and its tests) never needs fastembed.
        from fastembed import TextEmbedding

        self._model_name = model_name
        self._dimensions = find_model_dimensions(model_name)
        cache_dir = cache_dir or os.environ.get("FASTEMBED_CACHE_PATH")
        try:
            # The image ships the model already, so first try WITHOUT the network.
            self._model = TextEmbedding(model_name=model_name, cache_dir=cache_dir, local_files_only=True)
        except Exception:
            logger.info("Embedding model not cached yet, downloading it", extra={"model": model_name})
            self._model = TextEmbedding(model_name=model_name, cache_dir=cache_dir)

    @property
    def name(self) -> str:
        return self._model_name

    @property
    def dimensions(self) -> int:
        return self._dimensions

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        vectors = self._model.embed(texts, batch_size=self.INFERENCE_BATCH_SIZE)
        # fastembed returns numpy arrays (float32); JSON needs plain Python floats.
        return [vector.tolist() for vector in vectors]


def find_model_dimensions(model_name: str) -> int:
    """Look the vector length up in fastembed's model list (fails early for unknown models)."""
    from fastembed import TextEmbedding

    for model_description in TextEmbedding.list_supported_models():
        if model_description["model"] == model_name:
            return int(model_description["dim"])
    raise ValueError(f"fastembed does not support the embedding model '{model_name}'")
