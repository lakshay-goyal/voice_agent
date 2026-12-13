"""
Invoice totals - pure Decimal money math for invoices.

Line amounts are kept with 6 decimals (a single tool call can cost
0.001 USD). The amount we actually CHARGE must be whole cents, so the
invoice total is rounded once, at the end, with "round half up" (the rule
people learn at school: 0.005 -> 0.01).

Rounding once at the end (not per line) avoids losing or adding cents when
many tiny lines are summed.
"""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

LINE_PRECISION = Decimal("0.000001")
PAYMENT_PRECISION = Decimal("0.01")


@dataclass(frozen=True)
class InvoiceTotals:
    """The numbers written on an invoice when it is finalized."""

    subtotal: Decimal  # exact sum of the line amounts (6 decimals)
    total_amount: Decimal  # what we charge (whole cents)
    line_count: int


def parse_money(value: int | float | str | Decimal) -> Decimal:
    """Read a money value from JSON (string or number) without float noise."""
    if isinstance(value, Decimal):
        return value
    parsed = Decimal(str(value))
    if not parsed.is_finite():
        raise ValueError(f"money value must be a finite number, got {value!r}")
    return parsed


def round_for_payment(subtotal: Decimal) -> Decimal:
    """Round to whole cents, half up."""
    return subtotal.quantize(PAYMENT_PRECISION, rounding=ROUND_HALF_UP)


def calculate_invoice_totals(line_amounts: list[Decimal]) -> InvoiceTotals:
    """Sum the lines exactly, then round the total once for payment."""
    subtotal = Decimal(0)
    for amount in line_amounts:
        subtotal = subtotal + amount
    subtotal = subtotal.quantize(LINE_PRECISION)
    return InvoiceTotals(
        subtotal=subtotal, total_amount=round_for_payment(subtotal), line_count=len(line_amounts)
    )


def needs_payment(total_amount: Decimal) -> bool:
    """
    A provider cannot charge 0.00. Invoices that round to zero (e.g. one tool
    call costing 0.001) are marked paid without contacting the provider.
    """
    return total_amount > 0
