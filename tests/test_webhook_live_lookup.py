"""Prove tenant-scoped assistant selection and read failures; no Docker needed."""

import asyncio
import logging
import os
from uuid import uuid4

import pytest

os.environ.setdefault("TELEMETRY_ENABLED", "false")

from services.api_service.webhooks.live_lookup import LiveLookupHandler  # noqa: E402
from shared.config import Settings  # noqa: E402

TENANT = uuid4()
A = {"id": uuid4(), "tenant_id": TENANT, "name": "A"}
B = {"id": uuid4(), "tenant_id": TENANT, "name": "B"}


class FakeConfigDatabase:
    """Answer tenant-scoped config queries, including inaccessible ids."""

    async def fetchrow(self, query, *args):
        if args[0] != TENANT:
            return None
        if len(args) == 1:
            return dict(A)
        return next((dict(row) for row in (A, B) if row["id"] == args[1]), None)


class FakeConfigCache:
    """Return cached data or an injected read error without database access."""

    def __init__(self, default=A, *, error=None):
        self.default = default
        self.error = error

    async def get_default_config(self, tenant_id):
        if self.error:
            raise self.error
        return self.default if tenant_id == TENANT else None

    async def get_config(self, tenant_id, config_id):
        if self.error:
            raise self.error
        return next(
            (dict(row) for row in (A, B) if row["tenant_id"] == tenant_id and row["id"] == config_id),
            None,
        )


def lookup(cache=None):
    return LiveLookupHandler(Settings(telemetry_enabled=False), cache)


def test_tp01_no_cache_reads_database_default():
    assert asyncio.run(lookup().load_config_for_call(FakeConfigDatabase(), TENANT, None)) == A


def test_tp02_cached_no_default_returns_fallback():
    result = asyncio.run(lookup(FakeConfigCache(None)).load_config_for_call(None, TENANT, None))
    assert result["id"] is None
    assert result["name"] == "Default Support Agent"


def test_tp03_stored_config_wins_over_cached_default():
    result = asyncio.run(
        lookup(FakeConfigCache()).load_config_for_call(None, TENANT, {"agent_config_id": B["id"]})
    )
    assert result == B


def test_tp04_inaccessible_config_warns_without_customer_data(caplog):
    foreign_id = uuid4()
    with caplog.at_level(logging.WARNING):
        result = asyncio.run(
            lookup(FakeConfigCache()).load_config_for_call(
                None, TENANT, {"agent_config_id": foreign_id, "customer_phone": "+15551234567"}
            )
        )
    assert result == A
    records = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(records) == 1
    assert records[0].tenant_id == str(TENANT)
    assert records[0].agent_config_id == str(foreign_id)
    assert "+15551234567" not in str(vars(records[0]))


def test_tp05_stored_null_uses_default_chain():
    result = asyncio.run(
        lookup(FakeConfigCache()).load_config_for_call(None, TENANT, {"agent_config_id": None})
    )
    assert result == A


def test_tp06_default_read_error_propagates():
    with pytest.raises(RuntimeError, match="default unavailable"):
        asyncio.run(
            lookup(FakeConfigCache(error=RuntimeError("default unavailable"))).load_config_for_call(
                None, TENANT, None
            )
        )


def test_tp07_stored_config_read_error_propagates():
    with pytest.raises(RuntimeError, match="config unavailable"):
        asyncio.run(
            lookup(FakeConfigCache(error=RuntimeError("config unavailable"))).load_config_for_call(
                None, TENANT, {"agent_config_id": B["id"]}
            )
        )
