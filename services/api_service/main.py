"""
API service - the only HTTP entry point of the system.

It does four jobs:
  1. Admin REST API          (/api/...)          -> manage customers, configs, calls, ...
  2. Vapi webhook ingress     (/webhooks/vapi)    -> turn provider webhooks into domain events
  3. Secure tool gateway      (tool-calls webhook) -> run the agent's tools during a live call
  4. MCP server               (/mcp)              -> the same tools for the context agent (Eve)

Run from the repo root:
    python -m services.api_service.main
"""

from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from prometheus_client import make_asgi_app

from services.api_service.admin.routes import router as admin_router
from services.api_service.billing.routes import router as billing_router
from services.api_service.payments.routes import router as payment_webhooks_router
from services.api_service.alerts.routes import router as alerts_router
from services.api_service.agent_configs.cache import AgentConfigCache
from services.api_service.agent_configs.routes import router as agent_configs_router
from services.api_service.artifacts.routes import router as artifacts_router
from services.api_service.auth.routes import router as auth_router
from services.api_service.campaigns.routes import router as campaigns_router
from services.api_service.dashboard.routes import router as dashboard_router
from services.api_service.tenants.routes import router as tenants_router
from services.api_service.call_jobs.routes import router as call_jobs_router
from services.api_service.commerce_webhooks.routes import router as commerce_webhooks_router
from services.api_service.calls.routes import router as calls_router
from services.api_service.customers.routes import router as customers_router
from services.api_service.email_webhooks.routes import router as email_webhooks_router
from services.api_service.health.routes import router as health_router
from services.api_service.knowledge.routes import router as knowledge_router
from services.api_service.knowledge.service import index_missing_knowledge_chunks
from services.api_service.mcp_server.routes import add_mcp_endpoint, run_mcp_server
from services.api_service.tools.gateway import ToolGateway
from services.api_service.tool_permissions.routes import router as tool_permissions_router
from services.api_service.tools.registry import create_tool_registry
from services.api_service.transfers.routes import router as transfers_router
from services.api_service.webhooks.routes import router as webhooks_router
from shared.config import get_settings
from shared.database.connection import Database
from shared.events import create_event_bus
from shared.security.secret_guard import ensure_secure_settings
from shared.telemetry import get_logger, setup_logging, setup_tracing, shutdown_tracing

API_PORT = 8010

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Open the database and event bus when the app starts, close them when it stops."""
    settings = get_settings()
    ensure_secure_settings(settings)

    database = Database(settings.database_url)
    await database.connect()
    event_bus = create_event_bus(settings)

    # Everything a request needs is stored on app.state (see dependencies.py).
    app.state.settings = settings
    app.state.database = database
    app.state.event_bus = event_bus
    # "Load assistant config quickly": live path reads configs through this TTL cache.
    app.state.agent_config_cache = AgentConfigCache(database, settings.config_cache_seconds)
    app.state.tool_gateway = ToolGateway(database, create_tool_registry(), settings)
    await index_missing_knowledge_chunks(database, settings)  # RAG: embed articles that have no chunks yet

    async with run_mcp_server(app):  # stopped before the database closes, its tools need it
        logger.info("API service started", extra={"port": API_PORT})
        yield

    await event_bus.close()
    await database.close()
    shutdown_tracing()
    logger.info("API service stopped")


def create_app() -> FastAPI:
    settings = get_settings()

    # Logging + tracing must be ready BEFORE we instrument the app,
    # because instrumenting adds a middleware (not allowed after start-up).
    setup_logging(settings.service_name, settings.log_level)
    setup_tracing(settings)

    app = FastAPI(title="Voice Agent API", version="1.0.0", lifespan=lifespan)

    app.include_router(health_router)
    app.include_router(webhooks_router)
    app.include_router(commerce_webhooks_router)
    app.include_router(email_webhooks_router)
    app.include_router(customers_router)
    app.include_router(agent_configs_router)
    app.include_router(tenants_router)
    app.include_router(campaigns_router)
    app.include_router(dashboard_router)
    app.include_router(knowledge_router)
    app.include_router(tool_permissions_router)
    app.include_router(call_jobs_router)
    app.include_router(calls_router)
    app.include_router(transfers_router)
    app.include_router(artifacts_router)
    app.include_router(admin_router)
    app.include_router(billing_router)
    app.include_router(payment_webhooks_router)
    app.include_router(alerts_router)
    app.include_router(auth_router)

    # The context agent (Eve) calls the live tools here
    add_mcp_endpoint(app)

    # Prometheus scrapes http://api:8010/metrics
    app.mount("/metrics", make_asgi_app())

    # One trace span per HTTP request (health + metrics are too noisy to trace)
    FastAPIInstrumentor.instrument_app(app, excluded_urls="health,metrics")
    return app


app = create_app()


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=API_PORT)
