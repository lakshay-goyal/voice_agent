"""Prove sweep HTTP authentication, failure response and composition; no Docker."""

import os
from importlib import import_module

from fastapi import FastAPI
from fastapi.testclient import TestClient

os.environ.setdefault("TELEMETRY_ENABLED", "false")
from shared.config import Settings, get_settings
from services.notification_service.consumer import NotificationConsumer


class FakeSweeper:
    """Expose remaining work as observable state behind the HTTP route."""

    def __init__(self, failing=False):
        self.stuck = 3
        self.failing = failing

    async def sweep(self):
        if self.failing:
            raise OSError("database unavailable")
        repaired = self.stuck
        self.stuck = 0
        return repaired


def client(sweeper):
    app = FastAPI()
    app.include_router(
        import_module("services.notification_service.routes").build_notification_jobs_router(sweeper)
    )
    return TestClient(app, raise_server_exceptions=False)


def test_tp33_authenticated_sweep_returns_repaired_count():
    sweeper = FakeSweeper()
    response = client(sweeper).post(
        "/jobs/sweep-stuck-notifications", headers={"X-Internal-Token": get_settings().internal_api_token}
    )
    assert response.status_code == 200 and response.json() == {"repaired": 3}
    assert sweeper.stuck == 0


def test_tp34_unauthorized_calls_do_no_work_and_sweep_errors_surface():
    sweeper = FakeSweeper()
    test_client = client(sweeper)
    for headers in ({}, {"X-Internal-Token": "wrong"}):
        response = test_client.post("/jobs/sweep-stuck-notifications", headers=headers)
        assert response.status_code == 401
        assert sweeper.stuck == 3
    failed = client(FakeSweeper(failing=True)).post(
        "/jobs/sweep-stuck-notifications", headers={"X-Internal-Token": get_settings().internal_api_token}
    )
    assert failed.status_code == 500


def test_tp35_worker_composition_mounts_guarded_sweep_route():
    worker = import_module("services.notification_service.main").create_notification_worker(
        object(), object(), Settings(_env_file=None)
    )
    assert isinstance(worker, NotificationConsumer)
    app = FastAPI()
    app.include_router(worker.http_router)
    assert TestClient(app).post("/jobs/sweep-stuck-notifications").status_code == 401
