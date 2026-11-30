"""
Starts a background worker service (consumer, relay, dispatcher ...).

Every worker's main.py is tiny:

    from shared.worker_runner import run_worker
    from services.audit_writer.consumer import AuditWriterConsumer

    if __name__ == "__main__":
        run_worker(lambda database, event_bus, settings: AuditWriterConsumer(database, event_bus, settings))

The factory function must return an object with:
    async def run_forever(self)    and    def stop(self)

It MAY also have an attribute `http_router` (a FastAPI APIRouter). Those
routes are served next to the health endpoints. This is how the scheduler
("Cloud Scheduler") and the task queue ("Cloud Tasks") reach a worker over
"scheduled HTTP", e.g. POST http://call-dispatcher:8080/tasks/dial-call-job.

run_worker handles: logging, startup secret validation, tracing, metrics endpoint, DB + Redis
connections, a small HTTP server (/health/live, /health/ready + optional
routes) and graceful shutdown on Ctrl+C / docker stop (SIGTERM).
"""

import asyncio
import contextlib
import signal
from typing import Callable, Protocol

import uvicorn
from fastapi import APIRouter, FastAPI
from fastapi.responses import JSONResponse
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

from shared.config import Settings, get_settings
from shared.database.connection import Database
from shared.events.event_bus import EventBus, create_event_bus
from shared.security.secret_guard import ensure_secure_settings
from shared.telemetry.logging_setup import get_logger, setup_logging
from shared.telemetry.metrics import start_metrics_server
from shared.telemetry.tracing import setup_tracing, shutdown_tracing

logger = get_logger(__name__)


class Worker(Protocol):
    """Define the run and stop methods required by the shared worker launcher."""

    async def run_forever(self) -> None: ...
    def stop(self) -> None: ...


WorkerFactory = Callable[[Database, EventBus, Settings], Worker]


class _QuietUvicornServer(uvicorn.Server):
    """
    Uvicorn normally grabs Ctrl+C / SIGTERM for itself. Here the worker owns
    shutdown (see _main), so we switch that behaviour off.
    """

    @contextlib.contextmanager
    def capture_signals(self):
        yield


def build_worker_http_app(database: Database, event_bus: EventBus, extra_router: APIRouter | None) -> FastAPI:
    """Health endpoints for every worker, plus the worker's own routes (if it has any)."""
    app = FastAPI(title="worker", docs_url=None, redoc_url=None)

    @app.get("/health/live")
    async def live() -> dict:
        return {"status": "alive"}

    @app.get("/health/ready")
    async def ready() -> JSONResponse:
        database_ok = await database.is_healthy()
        event_bus_ok = await event_bus.is_healthy()
        is_ready = database_ok and event_bus_ok
        return JSONResponse(
            status_code=200 if is_ready else 503,
            content={"database": database_ok, "event_bus": event_bus_ok, "ready": is_ready},
        )

    if extra_router is not None:
        app.include_router(extra_router)

    # One trace span per incoming scheduled-HTTP call (health checks are too noisy to trace).
    FastAPIInstrumentor.instrument_app(app, excluded_urls="health")
    return app


async def _main(build_worker: WorkerFactory) -> None:
    settings = get_settings()
    setup_logging(settings.service_name, settings.log_level)
    ensure_secure_settings(settings)
    setup_tracing(settings)
    start_metrics_server(settings.metrics_port)

    database = Database(settings.database_url)
    await database.connect()
    event_bus = create_event_bus(settings)

    worker = build_worker(database, event_bus, settings)

    http_app = build_worker_http_app(database, event_bus, getattr(worker, "http_router", None))
    http_server = _QuietUvicornServer(
        uvicorn.Config(
            http_app, host="0.0.0.0", port=settings.http_port, log_level="warning", access_log=False
        )
    )

    def request_shutdown() -> None:
        logger.info("shutdown requested")
        worker.stop()
        http_server.should_exit = True

    loop = asyncio.get_running_loop()
    for signal_name in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(signal_name, request_shutdown)

    logger.info(
        "worker starting", extra={"metrics_port": settings.metrics_port, "http_port": settings.http_port}
    )
    http_task = asyncio.create_task(http_server.serve())
    try:
        await worker.run_forever()
    finally:
        http_server.should_exit = True
        await http_task
        await event_bus.close()
        await database.close()
        shutdown_tracing()
        logger.info("worker shut down cleanly")


def run_worker(build_worker: WorkerFactory) -> None:
    asyncio.run(_main(build_worker))
