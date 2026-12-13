"""SQL for users. Every query is scoped by tenant (login resolves the tenant from its slug)."""

from uuid import UUID

import asyncpg

from shared.database.connection import Database

# Never SELECT password_hash into anything that could be returned to a client.
PUBLIC_USER_COLUMNS = "id, tenant_id, email, role, active, created_at, last_login_at"


async def find_active_user_for_login(
    database: Database, tenant_slug: str, email: str
) -> asyncpg.Record | None:
    """The one place that reads password_hash: active user, in an active tenant, by slug + email."""
    return await database.fetchrow(
        """
        SELECT u.id, u.tenant_id, u.role, u.password_hash
        FROM users u
        JOIN tenants t ON t.id = u.tenant_id
        WHERE t.slug = $1
          AND lower(u.email) = lower($2)
          AND u.active
          AND t.status = 'active'
        """,
        tenant_slug,
        email,
    )


async def record_successful_login(database: Database, tenant_id: UUID, user_id: UUID) -> None:
    await database.execute(
        "UPDATE users SET last_login_at = now() WHERE id = $1 AND tenant_id = $2",
        user_id,
        tenant_id,
    )


async def get_active_user_role(database: Database, tenant_id: UUID, user_id: UUID) -> str | None:
    """Role of a token's user, or None when the user or the tenant was deactivated since login."""
    return await database.fetchval(
        """
        SELECT u.role
        FROM users u
        JOIN tenants t ON t.id = u.tenant_id
        WHERE u.id = $1 AND u.tenant_id = $2 AND u.active AND t.status = 'active'
        """,
        user_id,
        tenant_id,
    )


async def get_user(database: Database, tenant_id: UUID, user_id: UUID) -> asyncpg.Record | None:
    return await database.fetchrow(
        f"SELECT {PUBLIC_USER_COLUMNS} FROM users WHERE id = $1 AND tenant_id = $2",
        user_id,
        tenant_id,
    )


async def list_users(database: Database, tenant_id: UUID) -> list[asyncpg.Record]:
    return await database.fetch(
        f"SELECT {PUBLIC_USER_COLUMNS} FROM users WHERE tenant_id = $1 ORDER BY created_at",
        tenant_id,
    )


async def insert_user(
    database: Database, tenant_id: UUID, email: str, password_hash: str, role: str
) -> asyncpg.Record:
    """Raises asyncpg.UniqueViolationError when the email already exists in this tenant."""
    return await database.fetchrow(
        f"""
        INSERT INTO users (tenant_id, email, password_hash, role)
        VALUES ($1, $2, $3, $4)
        RETURNING {PUBLIC_USER_COLUMNS}
        """,
        tenant_id,
        email,
        password_hash,
        role,
    )
