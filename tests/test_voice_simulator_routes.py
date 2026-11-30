"""Prove provider status contracts using local transports; no Docker needed."""

import asyncio
import os
import httpx

os.environ.setdefault("TELEMETRY_ENABLED", "false")

from fastapi import FastAPI
from services.voice_simulator import routes
from services.voice_simulator.call_registry import CallRegistry
from services.voice_simulator.call_session import CallSession, OUTBOUND_CALL_TYPE


def simulator_app():
    app = FastAPI()
    app.include_router(routes.router)
    app.state.call_registry = CallRegistry()
    app.state.webhook_client = None
    session = CallSession(
        provider_call_id="sim-1",
        call_type=OUTBOUND_CALL_TYPE,
        customer_phone="+1",
        metadata={"dial_idempotency_key": "key"},
    )
    app.state.call_registry.register(session)
    return app, session


def test_t10_tp05_status_view():
    async def scenario():
        app, session = simulator_app()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://sim") as client:
            for status in ["in-progress", "forwarding", "ended", "ringing", "queued"]:
                session.status = status
                response = await client.get("/calls/sim-1")
                assert response.status_code == 200
                assert response.json() == dict(
                    id="sim-1",
                    status=status,
                    endedReason=None,
                    endedAt=None,
                    metadata=session.metadata,
                    startedAt=session.started_at.isoformat()
                    if status in ["in-progress", "forwarding", "ended"]
                    else None,
                )

    asyncio.run(scenario())


def test_t10_tp06_unknown_id_and_dial_lookup():
    async def scenario():
        app, session = simulator_app()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://sim") as client:
            response = await client.get("/calls/sim-unknown")
            assert response.status_code == 404 and response.json() == {"detail": "Call not found"}
            response = await client.get("/calls", params={"dial_idempotency_key": "key"})
            assert response.json() == {
                "calls": [dict(id="sim-1", status=session.status, metadata=session.metadata)]
            }

    asyncio.run(scenario())
