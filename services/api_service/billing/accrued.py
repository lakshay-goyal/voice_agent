"""
"What does the business owe so far?" - the accrued charges shown on the dashboard.

Accrued charges = the subtotal of the tenant's OPEN invoices (usage that billing
already put on the ledger for the next invoice, see billing.usage.accrued).
Next to it we show this month's usage per type, straight from the usage ledger.

Pure functions, no database, so they are easy to test. Money is returned as
decimal STRINGS, like in the events, so no cents are lost to float rounding.
"""

from datetime import datetime
from decimal import Decimal
from typing import Any, Mapping


def sum_by_currency(rows: list[Mapping[str, Any]], amount_field: str) -> list[dict[str, str]]:
    """Add up one money column per currency (we never add USD to EUR)."""
    totals: dict[str, Decimal] = {}
    for row in rows:
        currency = row["currency"]
        amount = Decimal(row[amount_field] or 0)
        totals[currency] = totals.get(currency, Decimal(0)) + amount
    return [{"currency": currency, "amount": str(totals[currency])} for currency in sorted(totals)]


def open_invoice_view(invoice: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "invoice_id": str(invoice["id"]),
        "period_start": invoice["period_start"].isoformat(),
        "period_end": invoice["period_end"].isoformat(),
        "subtotal": str(invoice["subtotal"]),
        "line_count": invoice["line_count"],
        "currency": invoice["currency"],
    }


def usage_view(usage_row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "usage_type": usage_row["usage_type"],
        "currency": usage_row["currency"],
        "records": usage_row["records"],
        "total_quantity": str(usage_row["total_quantity"] or 0),
        "total_cost": str(usage_row["total_cost"] or 0),
    }


def build_accrued_charges(
    period_start: datetime,
    period_end: datetime,
    open_invoices: list[Mapping[str, Any]],
    usage_this_period: list[Mapping[str, Any]],
) -> dict[str, Any]:
    """The response of GET /api/billing/accrued."""
    return {
        "period_start": period_start.isoformat(),
        "period_end": period_end.isoformat(),
        "accrued": sum_by_currency(open_invoices, "subtotal"),
        "open_invoices": [open_invoice_view(invoice) for invoice in open_invoices],
        "usage_this_period": [usage_view(row) for row in usage_this_period],
    }
