"""One CRM read/write seam for live contact tools and post-call outcome recording.

The caller resolves store_id from trusted tenant integrations; tenant_id supplies
observability context and lets future adapters select tenant credentials.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from uuid import UUID


class CrmUnavailableError(Exception):
    """The CRM is unreachable or returned an unusable answer; callers may retry."""


@dataclass(frozen=True)
class CrmContact:
    """The small contact snapshot needed by a live-call tool; callers mask email."""

    external_id: str
    name: str | None
    email: str | None
    tags: tuple[str, ...]
    last_outcome: str | None


@dataclass(frozen=True)
class CallOutcomeRecord:
    """A completed call's CRM update, keyed by our call id for safe redelivery."""

    call_id: str
    customer_phone: str
    intent: str
    resolution_status: str
    summary: str


class CrmProvider(ABC):
    """The CRM operations shared by live tools and post-call processing."""

    @abstractmethod
    async def find_contact(self, tenant_id: UUID, store_id: str, phone: str) -> CrmContact | None:
        """Return the store's contact, None for absence, or raise on CRM failure."""

    @abstractmethod
    async def record_call_outcome(self, tenant_id: UUID, store_id: str, record: CallOutcomeRecord) -> bool:
        """Return True if saved; False for an unknown contact or permanent rejection."""
