"""
The CRM updater INTERFACE.

Idempotency rule for every implementation: the record is keyed by our `call_id`,
so sending the same call twice (a retried event) updates the same CRM entry
instead of adding a second one. That is what makes it safe for the post-call
processor to retry the whole event when the CRM is down.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass


class CrmUnavailableError(Exception):
    """The CRM could not be reached (timeout, connection error, 5xx). The event is retried later."""


@dataclass(frozen=True)
class CallOutcomeRecord:
    """What we write on the customer in the CRM after a call."""

    call_id: str
    customer_phone: str
    intent: str
    resolution_status: str
    summary: str


class CrmUpdater(ABC):
    """Define how providers save a finalized call's outcome on a customer record."""

    @abstractmethod
    async def record_call_outcome(self, tenant_id: str, store_id: str, record: CallOutcomeRecord) -> bool:
        """
        Save the call outcome on the customer. True = saved (or already saved),
        False = the CRM does not know this store or customer (nothing to update).
        Raises CrmUnavailableError when the CRM cannot be reached.
        """
