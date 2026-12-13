"""SQL for the usage ledger (`usage_records`) and the tenant price lists (`rate_cards`). SQL only, no logic."""

import asyncpg

from services.usage_metering.pricing import UsageCharge
from services.usage_metering.rate_card import StoredRateCard


async def list_rate_cards(connection: asyncpg.Connection, tenant_id: str) -> list[StoredRateCard]:
    """All price lists of one tenant (a tenant has only a handful, so we load them all)."""
    rows = await connection.fetch(
        """
        SELECT id, currency, price_per_voice_minute, price_per_tool_call, effective_from
        FROM rate_cards
        WHERE tenant_id = $1
        ORDER BY effective_from
        """,
        tenant_id,
    )
    return [
        StoredRateCard(
            rate_card_id=str(row["id"]),
            currency=row["currency"],
            price_per_voice_minute=row["price_per_voice_minute"],
            price_per_tool_call=row["price_per_tool_call"],
            effective_from=row["effective_from"],
        )
        for row in rows
    ]


async def insert_usage_record(
    connection: asyncpg.Connection,
    tenant_id: str,
    call_id: str | None,
    charge: UsageCharge,
    source_key: str,
) -> int | None:
    """
    Insert one rated usage row and return its id.

    Returns None when a row with the same source_key already exists.
    WHY: source_key (e.g. "voice:<call_id>") is UNIQUE, so even if the same
    thing is reported twice we never bill it twice.
    """
    return await connection.fetchval(
        """
        INSERT INTO usage_records
            (tenant_id, call_id, usage_type, quantity, unit, unit_cost, total_cost, currency, rate_card_id, source_key)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)
        ON CONFLICT (source_key) DO NOTHING
        RETURNING id
        """,
        tenant_id,
        call_id,
        charge.usage_type,
        charge.quantity,
        charge.unit,
        charge.unit_cost,
        charge.total_cost,
        charge.currency,
        charge.rate_card_id,
        source_key,
    )
