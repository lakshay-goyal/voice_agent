"""
AlertmanagerWebhookHandler - Prometheus alert -> `alert.raised` domain event.

Flow:  Prometheus rule fires -> Alertmanager -> POST /webhooks/alertmanager
       -> (this handler) inbox row + `alert.raised` in the outbox, ONE transaction
       -> notification service e-mails the tenant / platform operator.

Why go through the event bus instead of e-mailing from here?
    - The live API never waits for notification delivery (golden rule 9).
    - The alert becomes part of the audit trail and of the event telemetry.

Idempotency: Alertmanager re-sends a still-firing alert every `repeat_interval`.
The inbox key `alertmanager:{fingerprint}:{startsAt}` is the same for every
re-send of ONE firing, so we raise one event per firing, not one per re-send.
A new firing (new startsAt) is a new event.

Tenant: alerts are about OUR platform, so they belong to the platform tenant
(DEFAULT_TENANT_ID), unless the alert carries a `tenant_id` label that is a
real tenant. The label is trusted because the caller passed the internal token
(only our own Alertmanager has it).
"""

import hashlib
import json
from uuid import UUID

import asyncpg

from services.api_service.alerts import repository
from services.api_service.alerts.metrics import ALERTMANAGER_ALERTS_RECEIVED
from services.api_service.alerts.schemas import AlertmanagerAlert, AlertmanagerWebhookPayload
from services.api_service.webhooks.inbox import save_to_inbox
from shared.database.connection import Database
from shared.events import DomainEvent, EventType, save_event_to_outbox
from shared.telemetry.logging_setup import get_logger
from shared.telemetry.tracing import get_tracer
from shared.tenancy import DEFAULT_TENANT_ID

logger = get_logger(__name__)
tracer = get_tracer(__name__)

ALERTMANAGER_PROVIDER = "alertmanager"
KNOWN_SEVERITIES = {"warning", "critical"}


def alert_fingerprint(alert: AlertmanagerAlert) -> str:
    """Alertmanager always sends a fingerprint; if not, build one from the labels."""
    if alert.fingerprint:
        return alert.fingerprint
    labels_text = json.dumps(alert.labels, sort_keys=True)
    return hashlib.sha256(labels_text.encode()).hexdigest()[:16]


def build_dedupe_key(alert: AlertmanagerAlert) -> str:
    """Same key for every re-send of one firing (see module docstring)."""
    return f"alertmanager:{alert_fingerprint(alert)}:{alert.startsAt}"


def choose_severity(alert: AlertmanagerAlert) -> str:
    """The event contract allows only "warning" or "critical"."""
    severity = alert.labels.get("severity", "warning")
    if severity in KNOWN_SEVERITIES:
        return severity
    return "warning"


def parse_tenant_label(alert: AlertmanagerAlert) -> UUID | None:
    """The `tenant_id` label as a UUID, or None if it is missing / not a UUID."""
    raw_tenant_id = alert.labels.get("tenant_id", "")
    if not raw_tenant_id:
        return None
    try:
        return UUID(raw_tenant_id)
    except ValueError:
        return None


def build_alert_event(alert: AlertmanagerAlert, tenant_id: UUID) -> DomainEvent:
    """Create the `alert.raised` event (payload as in docs/CONTRACTS.md)."""
    alert_name = alert.labels.get("alertname", "unknown_alert")
    message = alert.annotations.get("summary") or alert.annotations.get("description") or alert_name
    return DomainEvent(
        event_type=EventType.ALERT_RAISED,
        source_service="api",
        tenant_id=str(tenant_id),
        payload={
            "alert_name": alert_name,
            "severity": choose_severity(alert),
            "message": message,
            "details": {
                "source": ALERTMANAGER_PROVIDER,
                "fingerprint": alert_fingerprint(alert),
                "starts_at": alert.startsAt,
                "labels": alert.labels,
                "annotations": alert.annotations,
                "generator_url": alert.generatorURL,
            },
        },
    )


class AlertmanagerWebhookHandler:
    """Handles one Alertmanager webhook request (logic only; the route stays thin)."""

    def __init__(self, database: Database):
        self.database = database

    async def handle(self, payload: AlertmanagerWebhookPayload) -> dict:
        raised_count = 0
        duplicate_count = 0
        resolved_count = 0

        with tracer.start_as_current_span("alertmanager webhook") as span:
            span.set_attribute("alerts.count", len(payload.alerts))

            # One transaction for the whole request: either every firing alert is
            # recorded (inbox + outbox), or none is and Alertmanager retries.
            async with self.database.transaction() as connection:
                for alert in payload.alerts:
                    if alert.status != "firing":
                        # Resolved alerts are not business events; Grafana shows them.
                        resolved_count += 1
                        ALERTMANAGER_ALERTS_RECEIVED.labels("resolved_ignored").inc()
                        continue

                    was_raised = await self._raise_one_alert(connection, alert)
                    if was_raised:
                        raised_count += 1
                        ALERTMANAGER_ALERTS_RECEIVED.labels("raised").inc()
                    else:
                        duplicate_count += 1
                        ALERTMANAGER_ALERTS_RECEIVED.labels("duplicate").inc()

            span.set_attribute("alerts.raised", raised_count)

        logger.info(
            "alertmanager webhook handled",
            extra={"raised": raised_count, "duplicates": duplicate_count, "resolved": resolved_count},
        )
        return {"received": len(payload.alerts), "raised": raised_count, "duplicates": duplicate_count}

    async def _raise_one_alert(self, connection: asyncpg.Connection, alert: AlertmanagerAlert) -> bool:
        """Inbox + `alert.raised` for one firing alert. False if we already raised it."""
        tenant_id = await self._resolve_tenant(connection, alert)

        is_new = await save_to_inbox(
            connection,
            provider_event_key=build_dedupe_key(alert),
            message_type="alert",
            raw_payload=alert.model_dump(),
            tenant_id=tenant_id,
            provider=ALERTMANAGER_PROVIDER,
        )
        if not is_new:
            return False

        event = build_alert_event(alert, tenant_id)
        await save_event_to_outbox(connection, event)
        logger.info(
            "alert raised",
            extra={
                "alert_name": event.payload["alert_name"],
                "severity": event.payload["severity"],
                "tenant_id": str(tenant_id),
                "event_id": event.event_id,
            },
        )
        return True

    async def _resolve_tenant(self, connection: asyncpg.Connection, alert: AlertmanagerAlert) -> UUID:
        """Label tenant if it is a real tenant, otherwise the platform tenant."""
        labelled_tenant = parse_tenant_label(alert)
        if labelled_tenant is not None and await repository.tenant_exists(connection, labelled_tenant):
            return labelled_tenant
        return UUID(DEFAULT_TENANT_ID)
