"""Repair expired notification claims without risking an automatic duplicate send."""

from typing import Any

from shared.config import Settings
from shared.database.connection import Database
from shared.events import DomainEvent, EventType, save_event_to_outbox
from shared.telemetry.logging_setup import get_logger

from services.notification_service import repository
from services.notification_service.metrics import NOTIFICATIONS_SENT

DELIVERY_UNKNOWN_ERROR = "delivery_unknown"
DELIVERY_UNKNOWN_ALERT_NAME = "notification_delivery_unknown"
MAX_ROWS_PER_RUN = 200
MAX_IDS_IN_ALERT = 20

logger = get_logger(__name__)


def build_delivery_unknown_alert_payload(notification_ids: list[str], timeout_minutes: int) -> dict[str, Any]:
    """Summarize uncertain non-alert deliveries without exposing their recipients."""
    count = len(notification_ids)
    return {
        "alert_name": DELIVERY_UNKNOWN_ALERT_NAME,
        "severity": "warning",
        "message": f"{count} notification(s) stuck in sending for over {timeout_minutes} min were marked unknown and NOT resent",
        "details": {
            "count": count,
            "notification_ids": notification_ids[:MAX_IDS_IN_ALERT],
            "timeout_minutes": timeout_minutes,
        },
    }


class StuckNotificationSweeper:
    """Commit each tenant's repairs and one aggregate alert in the same transaction."""

    def __init__(self, database: Database, settings: Settings):
        self.database = database
        self.settings = settings

    async def sweep(self) -> int:
        timeout_minutes = self.settings.notification_sending_timeout_minutes
        candidates = await repository.find_stuck_sending_notifications(
            self.database, timeout_minutes, MAX_ROWS_PER_RUN
        )
        # Insertion order keeps the oldest tenant first without shuffling its rows.
        by_tenant: dict[str, list[str]] = {}
        for candidate in candidates:
            by_tenant.setdefault(str(candidate["tenant_id"]), []).append(str(candidate["id"]))
        repaired = 0
        for tenant_id, notification_ids in by_tenant.items():
            marked_rows = []
            non_alert_ids = []
            async with self.database.transaction() as connection:
                for notification_id in notification_ids:
                    stored = await repository.mark_notification_delivery_unknown(
                        connection, tenant_id, notification_id, timeout_minutes, DELIVERY_UNKNOWN_ERROR
                    )
                    if stored is None:
                        continue
                    marked_rows.append(stored)
                    call_id = str(stored["call_id"]) if stored["call_id"] else None
                    correlation = {"correlation_id": call_id} if call_id else {}
                    await save_event_to_outbox(
                        connection,
                        DomainEvent(
                            event_type=EventType.NOTIFICATION_FAILED,
                            tenant_id=tenant_id,
                            call_id=call_id,
                            causation_id=str(stored["source_event_id"]),
                            source_service=self.settings.service_name,
                            payload={
                                "notification_id": notification_id,
                                "channel": stored["channel"],
                                "recipient": stored["recipient"],
                                "error": DELIVERY_UNKNOWN_ERROR,
                            },
                            **correlation,
                        ),
                    )
                    if stored["source_event_type"] != EventType.ALERT_RAISED:
                        non_alert_ids.append(notification_id)
                if non_alert_ids:
                    await save_event_to_outbox(
                        connection,
                        DomainEvent(
                            event_type=EventType.ALERT_RAISED,
                            tenant_id=tenant_id,
                            source_service=self.settings.service_name,
                            payload=build_delivery_unknown_alert_payload(non_alert_ids, timeout_minutes),
                        ),
                    )
            for stored in marked_rows:
                NOTIFICATIONS_SENT.labels(stored["channel"], "unknown").inc()
            repaired += len(marked_rows)
            if marked_rows:
                logger.warning(
                    "expired notification claims marked unknown without resending",
                    extra={"tenant_id": tenant_id, "count": len(marked_rows)},
                )
        return repaired
