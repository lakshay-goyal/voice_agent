"""Customer operations keep tenant checks and consent logging out of HTTP routes."""

from uuid import UUID, uuid4

import asyncpg

from services.api_service.calls import repository as calls_repository
from services.api_service.customers import repository
from services.api_service.customers.schemas import ConsentUpdate, CustomerCreate
from shared.config import Settings
from shared.customer_memory import memory_repository
from shared.database.connection import Database
from shared.embeddings import embed_live_text
from shared.telemetry import get_logger

logger = get_logger(__name__)


class CustomerNotFoundError(LookupError):
    """A customer is missing or belongs to another tenant."""


class MemoryNotFoundError(LookupError):
    """This customer has no such memory (or it belongs to another customer or tenant)."""


class CustomerAlreadyExistsError(ValueError):
    """The tenant already has a customer with this phone number."""


async def create_customer(database: Database, tenant_id: UUID, customer: CustomerCreate) -> dict:
    try:
        row = await repository.insert_customer(database, tenant_id, customer.model_dump())
    except asyncpg.UniqueViolationError as error:
        raise CustomerAlreadyExistsError("A customer with this phone number already exists") from error
    return dict(row)


async def list_customers(database: Database, tenant_id: UUID, limit: int) -> list[dict]:
    rows = await repository.list_customers(database, tenant_id, limit)
    return [dict(row) for row in rows]


async def get_customer(database: Database, tenant_id: UUID, customer_id: UUID) -> dict:
    row = await repository.get_tenant_customer(database, tenant_id, customer_id)
    if row is None:
        raise CustomerNotFoundError("Customer not found")
    return dict(row)


async def update_consent(
    database: Database, tenant_id: UUID, customer_id: UUID, changes: ConsentUpdate
) -> dict:
    """Save consent before logging the values that the dispatcher will enforce."""
    row = await repository.update_consent(
        database, tenant_id, customer_id, changes.do_not_call, changes.consent_status
    )
    if row is None:
        raise CustomerNotFoundError("Customer not found")
    logger.info(
        "Customer consent updated",
        extra={
            "tenant_id": str(tenant_id),
            "customer_id": str(customer_id),
            "do_not_call": row["do_not_call"],
            "consent_status": row["consent_status"],
        },
    )
    return dict(row)


async def list_customer_calls(
    database: Database, tenant_id: UUID, customer_id: UUID, limit: int
) -> list[dict]:
    # Check ownership first so missing customers and other tenants' customers both answer 404.
    await get_customer(database, tenant_id, customer_id)
    rows = await calls_repository.list_calls(
        database, tenant_id, status=None, limit=limit, customer_id=customer_id
    )
    return [dict(row) for row in rows]


async def list_memories(database: Database, tenant_id: UUID, customer_id: UUID, limit: int) -> list[dict]:
    await get_customer(database, tenant_id, customer_id)
    rows = await memory_repository.list_recent_memories(database, tenant_id, customer_id, limit)
    return [dict(row) for row in rows]


async def add_note(
    database: Database, settings: Settings, tenant_id: UUID, customer_id: UUID, content: str
) -> dict:
    """Save a note. Without a vector (embedding service down) it is still found by date."""
    await get_customer(database, tenant_id, customer_id)
    embedding = await embed_live_text(settings, content)
    row = await memory_repository.insert_memory(
        database,
        tenant_id,
        customer_id,
        memory_repository.KIND_NOTE,
        content,
        source_key=f"note:{uuid4()}",
        embedding_literal=embedding.vector_literal if embedding else None,
        embedding_model=embedding.model_name if embedding else None,
    )
    return dict(row)


async def delete_memory(database: Database, tenant_id: UUID, customer_id: UUID, memory_id: UUID) -> None:
    if not await memory_repository.delete_memory(database, tenant_id, customer_id, memory_id):
        raise MemoryNotFoundError("Memory not found")
    logger.info(
        "Customer memory deleted",
        extra={"tenant_id": str(tenant_id), "customer_id": str(customer_id), "memory_id": str(memory_id)},
    )
