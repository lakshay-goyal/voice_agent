# Embedding service

Expose the local embedding model through an OpenAI-compatible HTTP API.

Read the [codebase guide](../../docs/CODEBASE_GUIDE.md) and
[service contracts](../../docs/CONTRACTS.md) before changing behavior.

## Start here

| Path | Responsibility |
| --- | --- |
| [main.py](main.py) | Embedding service (port 8140) - an OpenAI-compatible embeddings API, run locally. |
| [metrics.py](metrics.py) | Prometheus metrics for the embedding service (served on its own /metrics page). |
| [model.py](model.py) | The embedding MODEL behind the service. |
| [routes.py](routes.py) | HTTP endpoints of the embedding service. |
| [schemas.py](schemas.py) | Request / response models of POST /v1/embeddings - the OpenAI wire format. |

## Run and verify

From the repository root: `python -m services.embedding_service.main`.
Use the Compose service/port mapping in the contracts for a complete local runtime.

Run `python scripts/verify_repository.py` for the common checks.

Start with [test_embedding_service_api.py](../../tests/test_embedding_service_api.py).
See the [test navigation index](../../tests/README.md) for additional directly related tests.

Keep SQL in repositories, business decisions in services/handlers, and HTTP
translation in routes. Reuse `shared/` contracts and factories; preserve the
tenant, idempotency, and transaction rules in the contracts.
