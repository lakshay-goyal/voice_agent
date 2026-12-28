"""
Reads the company context at call start.

The caller is waiting (inbound) or a job is already marked 'dialing' (outbound),
so production code uses `load_company_context_or_none`: a slow or failing lookup
costs the call its context block, never the call itself.
"""

import asyncio
from uuid import UUID

import asyncpg

from shared.company_context import repository
from shared.company_context.metrics import COMPANY_CONTEXT_LOOKUPS_TOTAL
from shared.company_context.prompt_block import build_company_context_block
from shared.database.connection import Database
from shared.telemetry import get_logger

RECENT_MEMORIES = 3
LOOKUP_TIMEOUT_SECONDS = 1.0

logger = get_logger(__name__)


async def load_company_context(
    database_or_connection: Database | asyncpg.Connection,
    tenant_id: UUID,
    customer_id: UUID | None,
    max_chars: int,
) -> str | None:
    """Build the prompt block of one tenant for one caller (customer_id None = unknown caller)."""
    # One after the other: a single connection cannot run two queries at the same time.
    policies = await repository.list_policies(database_or_connection, tenant_id, max(max_chars, 1))
    memories = []
    if customer_id is not None:
        memories = await repository.list_recent_memories(
            database_or_connection, tenant_id, customer_id, RECENT_MEMORIES
        )
    return build_company_context_block(policies, memories, max_chars)


async def load_company_context_or_none(
    database: Database,
    tenant_id: UUID,
    customer_id: UUID | None,
    max_chars: int,
    timeout_seconds: float = LOOKUP_TIMEOUT_SECONDS,
) -> str | None:
    """Same block, but a failing or slow lookup answers None so that the call always goes on."""
    try:
        async with asyncio.timeout(timeout_seconds):
            context = await load_company_context(database, tenant_id, customer_id, max_chars)
    except Exception as error:  # noqa: BLE001 - no lookup problem may ever cost us the call
        COMPANY_CONTEXT_LOOKUPS_TOTAL.labels(outcome="failed").inc()
        # Only the type: a database error message can quote customer text.
        logger.warning(
            "Company context unavailable, the call goes on without it",
            extra={"tenant_id": str(tenant_id), "error_type": type(error).__name__},
        )
        return None
    COMPANY_CONTEXT_LOOKUPS_TOTAL.labels(outcome="loaded").inc()
    return context
