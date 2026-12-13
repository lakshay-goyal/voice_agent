"""
dead_letter_alerts - tell a human when events end up in the dead-letter table.

Dead letters are events a consumer could not handle after all retries, and
(since migration 007) poison outbox rows. Nobody notices a table quietly
growing, so every minute this job:
    1. sets the gauge `scheduler_dead_letter_events_unreplayed` (Grafana / alert rules)
    2. raises ONE `alert.raised` when the count is >= the threshold AND there
       are new dead letters since the last alert ("once per new batch").

"Since the last alert" is remembered in `scheduled_job_runs.details`
(`alerted_up_to_dead_letter_id`), so several scheduler replicas or a
restart never re-send the same alert.
"""

from shared.events import DomainEvent, EventType, save_event_to_outbox
from shared.telemetry import get_logger
from shared.tenancy import DEFAULT_TENANT_ID

from services.scheduler import repository
from services.scheduler.jobs.base import SOURCE_SERVICE_NAME, JobContext, ScheduledJob
from services.scheduler.metrics import SCHEDULER_ALERTS_RAISED, SCHEDULER_DEAD_LETTER_EVENTS_UNREPLAYED

logger = get_logger(__name__)

ALERT_NAME = "dead_letters_growing"


# ----------------------------------------------------------------------
# Pure helpers - unit tested in tests/test_scheduler_registry.py
# ----------------------------------------------------------------------
def should_raise_dead_letter_alert(
    unreplayed_count: int, threshold: int, newest_unreplayed_id: int | None, last_alerted_id: int | None
) -> bool:
    if newest_unreplayed_id is None or unreplayed_count < threshold:
        return False
    if last_alerted_id is None:
        return True
    return newest_unreplayed_id > last_alerted_id  # new dead letters arrived since the last alert


def choose_alert_tenant(tenant_ids: list[str | None]) -> str:
    """
    Every event needs a tenant. If all new dead letters belong to ONE tenant,
    the alert goes to that tenant; otherwise to the platform tenant (acme).
    """
    distinct_tenants = {tenant_id for tenant_id in tenant_ids if tenant_id}
    if len(distinct_tenants) == 1:
        return distinct_tenants.pop()
    return DEFAULT_TENANT_ID


class DeadLetterAlertsJob(ScheduledJob):
    """Raise alerts when failed events accumulate in the dead-letter table."""

    name = "dead_letter_alerts"
    interval_seconds = 60
    kind = "local_sql"
    description = "unreplayed dead letters >= threshold -> alert.raised (once per new batch) + gauge"

    async def run(self, context: JobContext) -> dict:
        stats = await repository.fetch_unreplayed_dead_letter_stats(context.database)
        unreplayed_count = stats["unreplayed_count"]
        newest_id = stats["newest_id"]
        SCHEDULER_DEAD_LETTER_EVENTS_UNREPLAYED.set(unreplayed_count)

        last_alerted_id = await repository.fetch_last_alerted_dead_letter_id(context.database, self.name)
        threshold = context.settings.dead_letter_alert_threshold
        details: dict = {"unreplayed_count": unreplayed_count, "threshold": threshold, "alert_raised": False}

        if not should_raise_dead_letter_alert(unreplayed_count, threshold, newest_id, last_alerted_id):
            return details

        new_batches = await repository.summarize_new_dead_letters(context.database, last_alerted_id or 0)
        tenant_id = choose_alert_tenant(
            [str(row["tenant_id"]) if row["tenant_id"] else None for row in new_batches]
        )
        new_by_consumer: dict[str, int] = {}
        for row in new_batches:
            new_by_consumer[row["consumer_name"]] = (
                new_by_consumer.get(row["consumer_name"], 0) + row["dead_letter_count"]
            )

        event = DomainEvent(
            event_type=EventType.ALERT_RAISED,
            source_service=SOURCE_SERVICE_NAME,
            tenant_id=tenant_id,
            payload={
                "alert_name": ALERT_NAME,
                "severity": "warning",
                "message": f"{unreplayed_count} dead-letter events are waiting for replay",
                "details": {
                    "unreplayed_count": unreplayed_count,
                    "threshold": threshold,
                    "newest_dead_letter_id": newest_id,
                    "new_dead_letters_by_consumer": new_by_consumer,
                },
            },
        )
        async with context.database.transaction() as connection:
            await save_event_to_outbox(connection, event)

        SCHEDULER_ALERTS_RAISED.labels(alert_name=ALERT_NAME).inc()
        logger.warning(
            "dead letters growing, alert raised",
            extra={"unreplayed_count": unreplayed_count, "newest_dead_letter_id": newest_id},
        )
        details["alert_raised"] = True
        # The runner stores this in scheduled_job_runs.details -> next run knows what we already reported.
        details["alerted_up_to_dead_letter_id"] = newest_id
        return details
