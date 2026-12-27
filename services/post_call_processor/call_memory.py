"""
Remember a finished conversation, so the next call can start where this one stopped.

One memory per call (source key "call:<call id>"), only when the caller is a known
customer and really talked with us: "nobody answered" is not worth remembering, and a
voicemail greeting is not something the customer said.

The text is PII-masked, because it is later written into an assistant's prompt.
The vector is computed in the consumer's prepare step, so no transaction is open while
we wait for the embedding service. We wait only briefly: after 60 seconds another worker
may take over the event, and the analyzer already needs most of that time. A memory
without a vector is still found by date.
"""

from dataclasses import dataclass
from datetime import datetime

import asyncpg

from shared.config import Settings
from shared.customer_memory import memory_repository
from shared.embeddings import LiveEmbedding, embed_live_text
from shared.security.redaction import mask_pii_text

from services.post_call_processor.analysis.base import OUTCOME_FAILED, ROLE_CUSTOMER, ConversationLine
from services.post_call_processor.callbacks import NO_ANSWER_ENDED_REASONS


@dataclass(frozen=True)
class PreparedMemory:
    """Masked text plus its vector (None when the embedding service did not answer)."""

    content: str
    embedding: LiveEmbedding | None


def had_real_conversation(
    outcome: str, ended_reason: str | None, lines: tuple[ConversationLine, ...]
) -> bool:
    """True when the call connected to a person and that person said something."""
    if outcome == OUTCOME_FAILED:
        return False
    if (ended_reason or "").strip().lower() in NO_ANSWER_ENDED_REASONS:
        return False
    return any(line.role == ROLE_CUSTOMER and line.content.strip() for line in lines)


async def prepare_call_memory(settings: Settings, summary: str) -> PreparedMemory:
    """Mask first, so personal data is not sent to the embedding service either."""
    content = mask_pii_text(summary)
    return PreparedMemory(content, await embed_live_text(settings, content))


async def save_call_memory(
    connection: asyncpg.Connection,
    tenant_id: str,
    call_id: str,
    customer_id,
    call_ended_at: datetime | None,
    memory: PreparedMemory,
) -> None:
    """Uses the caller's transaction. A replay finds the source key taken and changes nothing."""
    await memory_repository.insert_memory(
        connection,
        tenant_id,
        customer_id,
        memory_repository.KIND_CALL_SUMMARY,
        memory.content,
        memory_repository.call_source_key(call_id),
        memory.embedding.vector_literal if memory.embedding else None,
        memory.embedding.model_name if memory.embedding else None,
        call_ended_at,
    )


async def correct_call_memory(
    connection: asyncpg.Connection,
    tenant_id: str,
    call_id: str,
    customer_id,
    call_ended_at: datetime | None,
    summary: str,
) -> None:
    """
    Replace the text after a late report (its summary is better than our generated one).

    Creates the memory when there is none: without the report the call looked empty, so
    nothing was remembered yet.
    """
    await memory_repository.upsert_memory_without_vector(
        connection,
        tenant_id,
        customer_id,
        memory_repository.KIND_CALL_SUMMARY,
        mask_pii_text(summary),
        memory_repository.call_source_key(call_id),
        call_ended_at,
    )
