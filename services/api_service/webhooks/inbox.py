"""
Inbox - every webhook is stored once, before we act on it.

The UNIQUE (provider, provider_event_key) constraint makes webhook
handling idempotent: a provider may retry a webhook, but we only act once.
Secrets are removed before storing (the raw body may contain secrets).

Used by every webhook ingress: Vapi (call + tool envelopes), commerce and
payments (business envelopes).
"""

from uuid import UUID

import asyncpg

from shared.security.redaction import redact_secrets

VAPI_PROVIDER = "vapi"


async def save_to_inbox(
    connection: asyncpg.Connection,
    provider_event_key: str,
    message_type: str,
    raw_payload: dict,
    tenant_id: UUID | None,
    provider: str = VAPI_PROVIDER,
) -> bool:
    """Returns True if this webhook is new, False if we already received it."""
    inserted_id = await connection.fetchval(
        """
        INSERT INTO inbox_events (provider, provider_event_key, message_type, raw_payload, tenant_id)
        VALUES ($1, $2, $3, $4, $5)
        ON CONFLICT (provider, provider_event_key) DO NOTHING
        RETURNING id
        """,
        provider, provider_event_key, message_type, redact_secrets(raw_payload), tenant_id,
    )
    return inserted_id is not None
