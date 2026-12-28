"""
One definition of "newest order first" for every store we write ourselves.

The fake store and the in-memory provider must agree, otherwise a unit test could
pass with an order the running system never shows.
"""


def newest_orders_first(orders: list[dict]) -> list[dict]:
    """
    Sort by the day the order was placed. The order id decides between two orders of the
    same day (and orders without a date come last), so the result never depends on luck.
    """
    return sorted(orders, key=lambda order: (order.get("placed_at") or "", order["order_id"]), reverse=True)
