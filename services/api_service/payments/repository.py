"""SQL for the payment webhook: find which tenant owns a payment account."""

import asyncpg


async def find_tenant_by_payment_account(connection: asyncpg.Connection, account_id: str):
    """
    The tenant comes from OUR table tenant_integrations (trusted), never from
    the webhook body itself. Returns None for an unknown account.
    """
    return await connection.fetchval(
        """
        SELECT tenant_id FROM tenant_integrations
        WHERE provider = 'payment' AND external_account_id = $1
        """,
        account_id,
    )
