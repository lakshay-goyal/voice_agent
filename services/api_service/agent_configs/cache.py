"""
In-memory cache for agent configs ("load assistant config quickly").

WHY: during a live call Vapi waits for our answer to `assistant-request`.
Going to Postgres on every call is usually fast, but a busy database must not
make callers hear silence. So we keep each tenant's configs in memory for
`ttl_seconds` (settings.config_cache_seconds).

Staleness rules:
  - Every config write in THIS process calls `invalidate(tenant_id)`, so the
    api that saved the change sees it immediately.
  - Other api processes see it at the latest after `ttl_seconds`.

We also cache "nothing found" (None), so a tenant without a default config
does not cause one query per call - the caller then uses the fallback config.
"""

import time
from collections.abc import Callable
from uuid import UUID

from services.api_service.agent_configs import repository
from shared.database.connection import Database
from shared.telemetry import get_logger

logger = get_logger(__name__)

DEFAULT_CONFIG_KEY = "default"


class CachedValue:
    """One cache entry: the config (or None) and when it stops being valid."""

    def __init__(self, value: dict | None, expires_at: float):
        self.value = value
        self.expires_at = expires_at


class AgentConfigCache:
    """Tenant-aware TTL cache in front of the agent_configs table."""

    def __init__(self, database: Database, ttl_seconds: float, clock: Callable[[], float] = time.monotonic):
        self.database = database
        self.ttl_seconds = ttl_seconds
        # The clock is a parameter so tests can move time forward without sleeping.
        self.clock = clock
        # Key: (tenant_id, "default" or agent_config_id) -> CachedValue
        self._entries: dict[tuple[str, str], CachedValue] = {}

    async def get_default_config(self, tenant_id: UUID | str) -> dict | None:
        """The tenant's active assistant config, or None if the tenant has none."""
        cache_key = (str(tenant_id), DEFAULT_CONFIG_KEY)
        cached = self._read(cache_key)
        if cached is not None:
            return cached.value

        row = await repository.get_default_agent_config(self.database, _as_uuid(tenant_id))
        return self._store(cache_key, row)

    async def get_config(self, tenant_id: UUID | str, agent_config_id: UUID | str) -> dict | None:
        """One specific config of this tenant, or None (also None if it belongs to another tenant)."""
        cache_key = (str(tenant_id), str(agent_config_id))
        cached = self._read(cache_key)
        if cached is not None:
            return cached.value

        row = await repository.get_agent_config(self.database, _as_uuid(tenant_id), _as_uuid(agent_config_id))
        return self._store(cache_key, row)

    def invalidate(self, tenant_id: UUID | str) -> None:
        """Forget every cached config of this tenant (call after every config write)."""
        tenant_key = str(tenant_id)
        keys_to_remove = [key for key in self._entries if key[0] == tenant_key]
        for key in keys_to_remove:
            del self._entries[key]
        logger.info(
            "Agent config cache invalidated", extra={"tenant_id": tenant_key, "entries": len(keys_to_remove)}
        )

    def _read(self, cache_key: tuple[str, str]) -> CachedValue | None:
        """Return the entry if it is still fresh, else None (and drop it)."""
        entry = self._entries.get(cache_key)
        if entry is None:
            return None
        if entry.expires_at <= self.clock():
            del self._entries[cache_key]
            return None
        return entry

    def _store(self, cache_key: tuple[str, str], row) -> dict | None:
        value = dict(row) if row is not None else None
        self._entries[cache_key] = CachedValue(value, self.clock() + self.ttl_seconds)
        return value


def _as_uuid(value: UUID | str) -> UUID:
    if isinstance(value, UUID):
        return value
    return UUID(str(value))
