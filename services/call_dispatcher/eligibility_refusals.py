"""Record eligibility refusals and quota alerts inside the dispatch transaction."""

from datetime import datetime

from shared.events.event_types import EventType
from shared.events.outbox import save_event_to_outbox
from shared.telemetry import get_logger
from services.call_dispatcher.dial_models import DialOutcome, OUTCOME_BLOCKED, OUTCOME_DEFERRED
from services.call_dispatcher.eligibility import (
    BLOCKED,
    REASON_DAILY_QUOTA_REACHED,
    EligibilityDecision,
    load_timezone,
)
from services.call_dispatcher.job_events import DispatchEvents
from services.call_dispatcher.repository import DispatchRepository

logger = get_logger(__name__)


class EligibilityRefusalRecorder:
    """Keep refusal state and its event together, with one quota alert per day."""

    def __init__(self, repository: DispatchRepository, events: DispatchEvents):
        self.repository = repository
        self.events = events

    async def apply_refusal(
        self,
        connection,
        job: dict,
        customer: dict,
        tenant: dict,
        decision: EligibilityDecision,
        correlation_id: str,
        now: datetime,
    ) -> DialOutcome:
        """Save a BLOCKED or DEFERRED decision together with its event (same transaction)."""
        tenant_id = job["tenant_id"]
        log_fields = {"call_job_id": str(job["id"]), "tenant_id": str(tenant_id), "reason": decision.reason}

        if decision.outcome == BLOCKED:
            await self.repository.block_job(connection, tenant_id, job["id"], decision.reason)
            event = self.events.new_event(
                EventType.CALL_JOB_BLOCKED,
                tenant_id,
                None,
                correlation_id,
                {
                    "call_job_id": str(job["id"]),
                    "customer_id": str(customer["id"]),
                    "reason": decision.reason,
                },
            )
            await save_event_to_outbox(connection, event)
            logger.info("call job blocked", extra=log_fields)
            return DialOutcome(OUTCOME_BLOCKED, detail=decision.reason)

        await self.repository.defer_job(
            connection, tenant_id, job["id"], decision.reason, decision.next_attempt_at
        )
        event = self.events.new_event(
            EventType.CALL_JOB_DEFERRED,
            tenant_id,
            None,
            correlation_id,
            {
                "call_job_id": str(job["id"]),
                "reason": decision.reason,
                "next_attempt_at": decision.next_attempt_at.isoformat(),
            },
        )
        await save_event_to_outbox(connection, event)

        if decision.reason == REASON_DAILY_QUOTA_REACHED:
            await self.raise_quota_alert_once(connection, tenant, now, correlation_id)

        logger.info(
            "call job deferred", extra={**log_fields, "next_attempt_at": decision.next_attempt_at.isoformat()}
        )
        return DialOutcome(OUTCOME_DEFERRED, detail=decision.reason)

    async def raise_quota_alert_once(
        self, connection, tenant: dict, now: datetime, correlation_id: str
    ) -> None:
        """One `alert.raised` per tenant per (tenant-local) day, not one per deferred job."""
        quota_day = now.astimezone(load_timezone(tenant["timezone"])).date()
        is_first_today = await self.repository.remember_quota_alert(connection, tenant["id"], quota_day)
        if not is_first_today:
            return
        alert = self.events.new_event(
            EventType.ALERT_RAISED,
            tenant["id"],
            None,
            correlation_id,
            {
                "alert_name": "daily_call_quota_reached",
                "severity": "warning",
                "message": f"Tenant reached its daily outbound call quota ({tenant['daily_call_quota']} dials).",
                "details": {
                    "tenant_id": str(tenant["id"]),
                    "quota_day": quota_day.isoformat(),
                    "daily_call_quota": tenant["daily_call_quota"],
                },
            },
        )
        await save_event_to_outbox(connection, alert)
