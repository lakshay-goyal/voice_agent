"""
Payload of `billing.usage.accrued` - "this usage was just added to the open invoice".

After-call steps A5-A6 and step 28 during the call (ids from
docs/ARCHITECTURE_REVIEW.md section 8): billing adds
the rated usage to the ledger for the next invoice and tells everybody what
the business owes so far (`invoice_subtotal`).

Pure function, no database, so it is easy to test. Money is sent as decimal
STRINGS (see docs/CONTRACTS.md): JSON has no Decimal type and floats lose cents.
"""

from decimal import Decimal
from typing import Any, Mapping

from services.billing.schemas import RatedUsagePayload


def build_usage_accrued_payload(invoice: Mapping[str, Any], usage: RatedUsagePayload) -> dict[str, Any]:
    """
    `invoice` is the open invoice row AFTER the amount was added (id, subtotal,
    currency, period_start, period_end); `usage` is the usage.recorded payload.
    """
    return {
        "invoice_id": str(invoice["id"]),
        "usage_record_id": usage.usage_record_id,
        "source_key": usage.source_key,
        "usage_type": usage.usage_type,
        "amount": str(usage.total_cost),
        "currency": invoice["currency"],
        "invoice_subtotal": str(Decimal(invoice["subtotal"])),
        "period_start": invoice["period_start"].isoformat(),
        "period_end": invoice["period_end"].isoformat(),
    }
