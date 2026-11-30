"""
Unit tests for AgentConfigCache ("load assistant config quickly").

A fake database counts how often the cache really asks it, and a fake clock
lets us jump forward in time without sleeping.
"""

import asyncio
from uuid import UUID

from services.api_service.agent_configs.cache import AgentConfigCache
from services.api_service.agent_configs.service import find_changed_fields

ACME = UUID("00000000-0000-0000-0000-000000000001")
GLOBEX = UUID("00000000-0000-0000-0000-000000000002")
ACME_CONFIG_ID = UUID("11111111-1111-1111-1111-111111111111")


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class FakeConfigDatabase:
    """Pretends to be Postgres: acme has one default config, globex has none."""

    def __init__(self):
        self.query_count = 0
        self.acme_prompt = "version 1"

    async def fetchrow(self, query: str, *args):
        self.query_count += 1
        tenant_id = args[0]
        if tenant_id != ACME:
            return None
        if len(args) == 2 and args[1] != ACME_CONFIG_ID:
            return None
        return {
            "id": ACME_CONFIG_ID,
            "tenant_id": ACME,
            "system_prompt": self.acme_prompt,
            "is_default": True,
        }


def make_cache(ttl_seconds: float = 30.0):
    database = FakeConfigDatabase()
    clock = FakeClock()
    return AgentConfigCache(database, ttl_seconds, clock=clock), database, clock


def test_second_read_inside_ttl_does_not_hit_the_database():
    cache, database, _ = make_cache()
    first = asyncio.run(cache.get_default_config(ACME))
    second = asyncio.run(cache.get_default_config(ACME))
    assert first["id"] == ACME_CONFIG_ID
    assert second == first
    assert database.query_count == 1


def test_entry_expires_after_ttl():
    cache, database, clock = make_cache(ttl_seconds=30)
    asyncio.run(cache.get_default_config(ACME))
    database.acme_prompt = "version 2"
    clock.now += 31
    refreshed = asyncio.run(cache.get_default_config(ACME))
    assert refreshed["system_prompt"] == "version 2"
    assert database.query_count == 2


def test_invalidate_forgets_only_that_tenant():
    cache, database, _ = make_cache()
    asyncio.run(cache.get_default_config(ACME))
    asyncio.run(cache.get_default_config(GLOBEX))
    assert database.query_count == 2

    database.acme_prompt = "version 2"
    cache.invalidate(ACME)

    assert asyncio.run(cache.get_default_config(ACME))["system_prompt"] == "version 2"
    asyncio.run(cache.get_default_config(GLOBEX))  # still cached
    assert database.query_count == 3


def test_missing_config_is_cached_as_none():
    cache, database, _ = make_cache()
    assert asyncio.run(cache.get_default_config(GLOBEX)) is None
    assert asyncio.run(cache.get_default_config(GLOBEX)) is None
    assert database.query_count == 1


def test_get_config_is_tenant_scoped_and_accepts_strings():
    cache, _, _ = make_cache()
    assert asyncio.run(cache.get_config(str(ACME), str(ACME_CONFIG_ID)))["id"] == ACME_CONFIG_ID
    # Globex asking for acme's config id gets nothing.
    assert asyncio.run(cache.get_config(GLOBEX, ACME_CONFIG_ID)) is None


def test_find_changed_fields_ignores_unchanged_values():
    existing = {"name": "A", "system_prompt": "old", "voice_id": "jennifer"}
    changes = {"name": "A", "system_prompt": "new", "voice_id": "Elliot"}
    assert find_changed_fields(existing, changes) == ["system_prompt", "voice_id"]
    assert find_changed_fields(existing, {"name": "A"}) == []
