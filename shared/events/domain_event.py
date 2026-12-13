"""
The DomainEvent "envelope" - every event in the system has this shape.

EVENT CONTRACT (from the architecture):
    event_id, tenant_id, call_id, tool_invocation_id, correlation_id,
    causation_id, event_type, occurred_at, schema_version  (+ payload)

- tenant_id      : which customer company (tenant) the event belongs to.
                   Every consumer uses it to keep tenants apart.
- correlation_id : same for ALL events that belong to one story (one call)
- causation_id   : the event_id of the event that caused this one

Schema versions:
    1 = first version, had no tenant_id
    2 = tenant_id added (current)
Old events (still waiting in Redis or in the dead-letter table) are upgraded
when they are read, see `upgrade_envelope()`.
"""

import json
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field

from shared.tenancy import DEFAULT_TENANT_ID

CURRENT_SCHEMA_VERSION = 2


def _new_id() -> str:
    return str(uuid4())


def _now() -> datetime:
    return datetime.now(timezone.utc)


def upgrade_envelope(raw_envelope: dict[str, Any]) -> dict[str, Any]:
    """
    Bring an old event envelope up to CURRENT_SCHEMA_VERSION.

    Version 1 events were written before multi-tenancy existed. All data from
    that time belongs to the first tenant, so we fill that tenant in.
    """
    upgraded = dict(raw_envelope)
    version = int(upgraded.get("schema_version") or 1)

    if version < 2:
        if not upgraded.get("tenant_id"):
            upgraded["tenant_id"] = DEFAULT_TENANT_ID
        version = 2

    upgraded["schema_version"] = version
    return upgraded


class DomainEvent(BaseModel):
    """Carry business data with tenant, tracing, and causation details across services."""

    event_id: str = Field(default_factory=_new_id)
    event_type: str
    schema_version: int = CURRENT_SCHEMA_VERSION
    occurred_at: datetime = Field(default_factory=_now)
    source_service: str = "unknown"

    # Every producer MUST set tenant_id. It is only optional here so that a
    # broken event can still be parsed and sent to the dead-letter table.
    tenant_id: str | None = None
    call_id: str | None = None
    tool_invocation_id: str | None = None
    correlation_id: str = Field(default_factory=_new_id)
    causation_id: str | None = None

    trace_context: dict[str, str] = Field(default_factory=dict)
    payload: dict[str, Any] = Field(default_factory=dict)

    def create_follow_up(
        self, event_type: str, payload: dict[str, Any], source_service: str
    ) -> "DomainEvent":
        """Make a new event that was CAUSED by this one (keeps tenant, correlation id and call id)."""
        return DomainEvent(
            event_type=event_type,
            source_service=source_service,
            tenant_id=self.tenant_id,
            call_id=self.call_id,
            tool_invocation_id=self.tool_invocation_id,
            correlation_id=self.correlation_id,
            causation_id=self.event_id,
            payload=payload,
        )

    def to_json(self) -> str:
        return self.model_dump_json()

    @classmethod
    def from_json(cls, raw: str | bytes) -> "DomainEvent":
        """Parse an event, upgrading old schema versions first."""
        return cls.from_dict(json.loads(raw))

    @classmethod
    def from_dict(cls, raw_envelope: dict[str, Any]) -> "DomainEvent":
        """Parse an event stored as a dict (outbox / dead-letter rows), upgrading old versions."""
        return cls.model_validate(upgrade_envelope(raw_envelope))
