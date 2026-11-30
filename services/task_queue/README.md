# Task queue

Queue delayed dial commands and deliver them to the dispatcher with retries.

Read the [codebase guide](../../docs/CODEBASE_GUIDE.md) and
[service contracts](../../docs/CONTRACTS.md) before changing behavior.

## Start here

| Path | Responsibility |
| --- | --- |
| [commands.py](commands.py) | Turns call-job events into delayed "dial this job" commands. |
| [consumer.py](consumer.py) | TaskQueueConsumer - listens to call-job events and puts delayed tasks on the queue. |
| [delivery.py](delivery.py) | TaskDeliverer - delivers due tasks to the call dispatcher over HTTP. |
| [main.py](main.py) | Start the task queue worker ("Cloud Tasks"):  python -m services.task_queue.main |
| [metrics.py](metrics.py) | Prometheus metrics that only the task-queue worker uses. |
| [worker.py](worker.py) | TaskQueueWorker - one process that does both halves of "Cloud Tasks": |

## Run and verify

From the repository root: `python -m services.task_queue.main`.
Use the Compose service/port mapping in the contracts for a complete local runtime.

Run `python scripts/verify_repository.py` for the common checks.

Start with [test_task_queue.py](../../tests/test_task_queue.py).
See the [test navigation index](../../tests/README.md) for additional directly related tests.

Keep SQL in repositories, business decisions in services/handlers, and HTTP
translation in routes. Reuse `shared/` contracts and factories; preserve the
tenant, idempotency, and transaction rules in the contracts.
