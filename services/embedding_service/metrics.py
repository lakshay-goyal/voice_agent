"""Prometheus metrics for the embedding service (served on its own /metrics page)."""

from prometheus_client import Counter, Gauge, Histogram

# Every POST /v1/embeddings, split by outcome (ok / unauthorized / invalid / error).
EMBEDDING_SERVICE_REQUESTS_TOTAL = Counter(
    "embedding_service_requests_total",
    "Embedding requests answered by the embedding service",
    ["outcome"],
)

# How many texts were embedded in total (one request can carry many texts).
EMBEDDING_SERVICE_TEXTS_TOTAL = Counter(
    "embedding_service_texts_total",
    "Texts turned into vectors by the embedding service",
)

# How long the model needed for one request (the CPU-heavy part).
EMBEDDING_SERVICE_INFERENCE_SECONDS = Histogram(
    "embedding_service_inference_seconds",
    "Time the embedding model spent on one request",
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0),
)

# Number of texts per request (shows whether callers batch well).
EMBEDDING_SERVICE_BATCH_SIZE = Histogram(
    "embedding_service_batch_size",
    "Number of texts in one embedding request",
    buckets=(1, 2, 4, 8, 16, 32, 64, 128, 256),
)

# 1 once the model is loaded and the service can answer requests.
EMBEDDING_SERVICE_MODEL_LOADED = Gauge(
    "embedding_service_model_loaded",
    "1 when the embedding model is loaded, else 0",
)
