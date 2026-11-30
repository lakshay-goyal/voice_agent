"""
Database helper - wraps an asyncpg connection pool.

Usage:
    database = Database(settings.database_url)
    await database.connect()

    rows = await database.fetch("SELECT * FROM customers")

    async with database.transaction() as conn:   # all-or-nothing
        await conn.execute("INSERT ...")
        await conn.execute("UPDATE ...")
"""

import json
from contextlib import asynccontextmanager
from typing import AsyncIterator

import asyncpg


async def _setup_connection(connection: asyncpg.Connection) -> None:
    """Teach asyncpg to turn JSONB columns into Python dicts automatically."""
    for type_name in ("json", "jsonb"):
        await connection.set_type_codec(
            type_name,
            encoder=lambda value: json.dumps(value, default=str),
            decoder=json.loads,
            schema="pg_catalog",
        )


class Database:
    """Share a PostgreSQL connection pool and provide transactional query access."""

    def __init__(self, database_url: str, min_size: int = 1, max_size: int = 10):
        self.database_url = database_url
        self.min_size = min_size
        self.max_size = max_size
        self._pool: asyncpg.Pool | None = None

    async def connect(self) -> None:
        self._pool = await asyncpg.create_pool(
            self.database_url,
            min_size=self.min_size,
            max_size=self.max_size,
            init=_setup_connection,
        )

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()

    @property
    def pool(self) -> asyncpg.Pool:
        if self._pool is None:
            raise RuntimeError("Database is not connected. Call connect() first.")
        return self._pool

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[asyncpg.Connection]:
        """Give a connection inside a transaction. Commits at the end, rolls back on error."""
        async with self.pool.acquire() as connection:
            async with connection.transaction():
                yield connection

    # Small shortcuts for single queries (no transaction needed)
    async def fetch(self, query: str, *args) -> list[asyncpg.Record]:
        return await self.pool.fetch(query, *args)

    async def fetchrow(self, query: str, *args) -> asyncpg.Record | None:
        return await self.pool.fetchrow(query, *args)

    async def fetchval(self, query: str, *args):
        return await self.pool.fetchval(query, *args)

    async def execute(self, query: str, *args) -> str:
        return await self.pool.execute(query, *args)

    async def is_healthy(self) -> bool:
        try:
            return await self.fetchval("SELECT 1") == 1
        except Exception:
            return False
