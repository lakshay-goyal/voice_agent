"""
retention_cleanup - delete data we are no longer allowed (or need) to keep.

Per tenant (each tenant chooses its own retention in the `tenants` table):
    audit_log        older than tenants.audit_retention_days
    call_artifacts   older than tenants.artifact_retention_days (only once the table exists)
    customer_emails    older than tenants.artifact_retention_days
    customer_memories  older than tenants.memory_retention_days
    tool_invocations   only the result text of tools that read e-mails or memories, after a day
                       (a repeated webhook may ask for the stored answer until then)
Platform bookkeeping (fixed 30 days):
    inbox_events, processed_events, scheduled_job_runs
    (job runs that other code still reads are kept, see repository.delete_old_job_runs)

Why 30 days for processed_events is safe: consumers only need it to skip
REDELIVERED events, and the event bus never redelivers anything that old.

The deleted row counts are returned and stored in scheduled_job_runs.details
("retention bookkeeping"), so an auditor can see what was removed and when.
Stored objects go first: retaining their rows after a failure lets the next
run retry safely without leaving unreferenced objects behind.
"""

import asyncio
from dataclasses import dataclass
from uuid import UUID

from shared.config import Settings
from shared.database.connection import Database
from shared.storage.base import StorageProvider
from shared.storage.factory import create_storage_provider
from shared.telemetry import get_logger, get_tracer
from shared.voice.tool_catalog import PRIVATE_RESULT, PRIVATE_RESULT_TOOL_NAMES

from services.scheduler import repository
from services.scheduler.jobs.base import JobContext, ScheduledJob
from services.scheduler.jobs.dead_letter_alerts import DeadLetterAlertsJob
from services.scheduler.metrics import SCHEDULER_RETENTION_ROWS_DELETED

logger = get_logger(__name__)
tracer = get_tracer(__name__)

INBOX_RETENTION_DAYS = 30
PROCESSED_EVENTS_RETENTION_DAYS = 30
JOB_RUNS_RETENTION_DAYS = 30
PRIVATE_TOOL_RESULT_HOURS = 24
MAX_ARTIFACTS_PER_TENANT_PER_RUN = 500
OBJECT_DELETE_TIMEOUT_SECONDS = 10.0
MAX_CONSECUTIVE_OBJECT_FAILURES = 5
KEY_OUTSIDE_TENANT = "key_outside_tenant"


@dataclass(frozen=True)
class ArtifactCleanupResult:
    """Report actual deletions and whether storage failures stopped this batch."""

    rows_deleted: int
    objects_failed: int
    aborted: bool


def storage_key_belongs_to_tenant(storage_key: str, tenant_id: UUID | str) -> bool:
    """Reject a corrupt row's reference to another tenant's stored object."""
    return storage_key.startswith(f"tenants/{tenant_id}/")


async def cleanup_expired_call_artifacts(
    database: Database,
    storage: StorageProvider,
    tenant_id: UUID,
    retention_days: int,
    limit: int = MAX_ARTIFACTS_PER_TENANT_PER_RUN,
    delete_timeout_seconds: float = OBJECT_DELETE_TIMEOUT_SECONDS,
    max_consecutive_failures: int = MAX_CONSECUTIVE_OBJECT_FAILURES,
) -> ArtifactCleanupResult:
    """Delete a bounded batch without holding a transaction across storage I/O."""
    rows = await repository.find_expired_call_artifacts(database, tenant_id, retention_days, limit)
    rows_deleted = 0
    objects_failed = 0
    consecutive_failures = 0
    for row in rows:
        error_type = None
        if not storage_key_belongs_to_tenant(row["storage_key"], row["tenant_id"]):
            error_type = KEY_OUTSIDE_TENANT
        else:
            try:
                async with asyncio.timeout(delete_timeout_seconds):
                    await storage.delete_object(row["storage_key"])
            except Exception as error:  # noqa: BLE001 - job boundary: keep row, count, retry next run
                error_type = type(error).__name__
                consecutive_failures += 1
            else:
                consecutive_failures = 0

        if error_type is not None:
            objects_failed += 1
            logger.warning(
                "retention could not delete stored artifact",
                extra={
                    "tenant_id": str(tenant_id),
                    "artifact_id": str(row["id"]),
                    "error_type": error_type,
                },
            )
            if consecutive_failures >= max_consecutive_failures:
                logger.warning(
                    "retention stopped artifact cleanup: storage keeps failing",
                    extra={"tenant_id": str(tenant_id), "consecutive_failures": consecutive_failures},
                )
                return ArtifactCleanupResult(rows_deleted, objects_failed, True)
            continue

        if await repository.delete_call_artifact_row(database, tenant_id, row["id"], row["storage_key"]):
            rows_deleted += 1
    return ArtifactCleanupResult(rows_deleted, objects_failed, False)


def parse_deleted_count(status_text: str) -> int:
    """asyncpg returns a status like 'DELETE 42' or 'UPDATE 42'. Pure function."""
    last_word = status_text.split()[-1] if status_text else "0"
    return int(last_word) if last_word.isdigit() else 0


class RetentionCleanupJob(ScheduledJob):
    """Delete expired records and artifacts according to retention settings."""

    name = "retention_cleanup"
    interval_seconds = 3600
    kind = "local_sql"
    description = (
        "audit_log / inbox / processed_events / artifacts / e-mails / memories / tool results / job runs"
    )

    def __init__(self, storage_provider: StorageProvider | None = None):
        self._storage_provider = storage_provider

    def storage_provider(self, settings: Settings) -> StorageProvider:
        """Create storage only when artifacts exist and reuse it across runs."""
        if self._storage_provider is None:
            self._storage_provider = create_storage_provider(settings)
        return self._storage_provider

    async def run(self, context: JobContext) -> dict:
        database = context.database
        deleted_per_table = {
            "audit_log": 0,
            "inbox_events": 0,
            "processed_events": 0,
            "call_artifacts": 0,
            "customer_emails": 0,
            "customer_memories": 0,
            "tool_results": 0,
            "scheduled_job_runs": 0,
        }
        artifacts_table_ready = await repository.call_artifacts_table_is_ready(database)
        # Fail configuration before any deletion, including bookkeeping retention.
        storage = self.storage_provider(context.settings) if artifacts_table_ready else None
        objects_failed = 0
        cleanup_aborted = False

        with tracer.start_as_current_span("scheduler.retention_cleanup"):
            tenants = await repository.list_tenant_retention_settings(database)
            for tenant in tenants:
                tenant_id = tenant["id"]
                deleted_per_table["audit_log"] += parse_deleted_count(
                    await repository.delete_old_audit_log(database, tenant_id, tenant["audit_retention_days"])
                )
                deleted_per_table["inbox_events"] += parse_deleted_count(
                    await repository.delete_old_inbox_events(database, tenant_id, INBOX_RETENTION_DAYS)
                )
                deleted_per_table["processed_events"] += parse_deleted_count(
                    await repository.delete_old_processed_events(
                        database, tenant_id, PROCESSED_EVENTS_RETENTION_DAYS
                    )
                )
                deleted_per_table["customer_emails"] += parse_deleted_count(
                    await repository.delete_old_customer_emails(
                        database, tenant_id, tenant["artifact_retention_days"]
                    )
                )
                deleted_per_table["customer_memories"] += parse_deleted_count(
                    await repository.delete_old_customer_memories(
                        database, tenant_id, tenant["memory_retention_days"]
                    )
                )
                deleted_per_table["tool_results"] += parse_deleted_count(
                    await repository.clear_private_tool_results(
                        database,
                        tenant_id,
                        list(PRIVATE_RESULT_TOOL_NAMES),
                        PRIVATE_RESULT,
                        PRIVATE_TOOL_RESULT_HOURS,
                    )
                )
                if storage is not None and not cleanup_aborted:
                    result = await cleanup_expired_call_artifacts(
                        database, storage, tenant_id, tenant["artifact_retention_days"]
                    )
                    deleted_per_table["call_artifacts"] += result.rows_deleted
                    objects_failed += result.objects_failed
                    cleanup_aborted = result.aborted

            # Rows saved without a tenant (nullable tenant_id on the bookkeeping tables).
            deleted_per_table["inbox_events"] += parse_deleted_count(
                await repository.delete_old_inbox_events(database, None, INBOX_RETENTION_DAYS)
            )
            deleted_per_table["processed_events"] += parse_deleted_count(
                await repository.delete_old_processed_events(database, None, PROCESSED_EVENTS_RETENTION_DAYS)
            )
            deleted_per_table["scheduled_job_runs"] = parse_deleted_count(
                await repository.delete_old_job_runs(
                    database, JOB_RUNS_RETENTION_DAYS, DeadLetterAlertsJob.name
                )
            )

        for table_name, deleted_count in deleted_per_table.items():
            SCHEDULER_RETENTION_ROWS_DELETED.labels(table=table_name).inc(deleted_count)

        logger.info(
            "retention cleanup finished", extra={"deleted": deleted_per_table, "tenants": len(tenants)}
        )
        return {
            "tenants": len(tenants),
            "deleted": deleted_per_table,
            "call_artifacts_checked": artifacts_table_ready,
            "call_artifact_objects_failed": objects_failed,
            "call_artifact_cleanup_aborted": cleanup_aborted,
        }
