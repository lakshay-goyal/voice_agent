"""Map usage rows to the existing numeric summary API without changing its response contract.

This legacy endpoint predates decimal-string money responses. Keep its final
presentation conversion here; pricing and billing continue to use Decimal.
"""

from collections.abc import Mapping, Sequence
from typing import Any
from uuid import UUID


def build_usage_summary_response(tenant_id: UUID, rows: Sequence[Mapping[str, Any]]) -> dict:
    """Preserve the numeric fields and six-place total expected by existing clients."""
    by_type = [
        {
            "usage_type": row["usage_type"],
            "records": row["records"],
            "total_quantity": float(row["total_quantity"] or 0),
            "total_cost": float(row["total_cost"] or 0),
        }
        for row in rows
    ]
    grand_total = sum(item["total_cost"] for item in by_type)
    return {"tenant_id": str(tenant_id), "by_type": by_type, "total_cost": round(grand_total, 6)}
