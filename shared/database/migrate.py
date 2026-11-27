"""
Very small migration runner.

Runs every .sql file in db/migrations (in name order) exactly once and
remembers which ones already ran in the table `schema_migrations`.

Run it with:  python -m shared.database.migrate
"""

import asyncio
from pathlib import Path

import asyncpg

from shared.config import get_settings
from shared.telemetry.logging_setup import get_logger, setup_logging

MIGRATIONS_FOLDER = Path(__file__).resolve().parents[2] / "db" / "migrations"

logger = get_logger(__name__)


async def run_migrations() -> None:
    settings = get_settings()
    connection = await asyncpg.connect(settings.database_url)
    try:
        await connection.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                file_name  TEXT PRIMARY KEY,
                applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
            )
            """
        )
        already_applied = {
            row["file_name"]
            for row in await connection.fetch("SELECT file_name FROM schema_migrations")
        }

        for sql_file in sorted(MIGRATIONS_FOLDER.glob("*.sql")):
            if sql_file.name in already_applied:
                continue
            logger.info("applying migration", extra={"file": sql_file.name})
            async with connection.transaction():
                await connection.execute(sql_file.read_text())
                await connection.execute(
                    "INSERT INTO schema_migrations (file_name) VALUES ($1)", sql_file.name
                )
        logger.info("migrations finished")
    finally:
        await connection.close()


if __name__ == "__main__":
    setup_logging("migrate", get_settings().log_level)
    asyncio.run(run_migrations())
