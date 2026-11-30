"""
Repair jobs - fix things that got stuck because something crashed or a
webhook never arrived. The scheduler ("Cloud Scheduler") triggers each one
every minute over HTTP (see routes.py). Each returns how many rows it repaired.

1. reconcile_dials     jobs stuck in 'dialing' (we don't know if the provider
                       placed the call) -> ask the provider by idempotency key:
                         found     -> link the call, job 'dialed'
                         not found -> redial (counts as a failed attempt)
2. recover_stuck_jobs  jobs stuck in 'claimed' (dispatcher died before dialing)
                       -> back to 'pending' + call_job.failed(will_retry) so the
                          task queue enqueues them again
3. reconcile_calls     calls that never got their webhooks -> 'failed' + call.failed
                       ended without a report -> marker + call.report.missing for lifecycle

Architecture note (RELIABILITY): "reconciliation of uncertain dial outcomes".
"""

from datetime import timezone

from shared.config import Settings
from shared.database.connection import Database
from shared.events.event_types import EventType
from shared.events.outbox import save_event_to_outbox
from shared.telemetry import get_logger, get_tracer
from services.call_dispatcher.job_events import DialFailureRecorder, DispatchEvents, iso_or_none
from services.call_dispatcher.metrics import REPAIRS
from services.call_dispatcher.repository import DispatchRepository
from services.call_dispatcher.voice_providers.base import VoiceProvider

logger = get_logger(__name__)
tracer = get_tracer(__name__)

DIALING_UNCERTAIN_AFTER_SECONDS = 60  # a dial request times out after 10s, so 60s is safely "stuck"
IN_PROGRESS_TIMEOUT_MINUTES = 60  # a real conversation may be long; only give up after an hour
MISSED_WEBHOOK_REASON = "missed_webhook_timeout"
REPORT_TIMEOUT_REASON = "report_timeout"
ROWS_PER_RUN = 100


class DispatchReconciler:
    """Repair uncertain dials, stuck call jobs, and calls missing provider updates."""

    def __init__(
        self,
        settings: Settings,
        database: Database,
        repository: DispatchRepository,
        voice_provider: VoiceProvider,
        events: DispatchEvents,
        failure_recorder: DialFailureRecorder,
    ):
        self.settings = settings
        self.database = database
        self.repository = repository
        self.voice_provider = voice_provider
        self.events = events
        self.failure_recorder = failure_recorder

    # ------------------------------------------------------------------
    # 1. Uncertain dials
    # ------------------------------------------------------------------
    async def reconcile_dials(self) -> int:
        with tracer.start_as_current_span("dispatcher.reconcile_dials"):
            stale_jobs = await self.repository.find_stale_dialing_jobs(
                DIALING_UNCERTAIN_AFTER_SECONDS, ROWS_PER_RUN
            )
            repaired_count = 0
            for stale_job in stale_jobs:
                try:
                    if await self.reconcile_one_dial(stale_job):
                        repaired_count += 1
                except Exception:  # noqa: BLE001 - one bad job must not stop the others
                    logger.exception("could not reconcile dial", extra={"call_job_id": str(stale_job["id"])})
            return repaired_count

    async def reconcile_one_dial(self, stale_job: dict) -> bool:
        key = stale_job["dial_idempotency_key"]
        tenant_id = stale_job["tenant_id"]
        call_id = str(stale_job["call_id"]) if stale_job["call_id"] else None

        # Ask the provider OUTSIDE the transaction (never hold DB locks during HTTP).
        # If the provider cannot answer, we simply try again on the next run.
        provider_call = await self.voice_provider.find_call_by_idempotency_key(key)

        async with self.database.transaction() as connection:
            job = await self.repository.lock_job_if_dialing(connection, tenant_id, stale_job["id"], key)
            if job is None:
                return False  # settled meanwhile (e.g. the dial answer arrived late)

            if provider_call is not None:
                await self.repository.mark_dialed(
                    connection, tenant_id, job["id"], call_id, key, provider_call.provider_call_id
                )
                await self.save_reconciled_event(
                    connection, job, call_id, "call_found", provider_call.provider_call_id
                )
                REPAIRS.labels(job="reconcile_dials", action="call_found").inc()
                logger.warning(
                    "reconciled dial: provider has the call",
                    extra={"call_job_id": str(job["id"]), "provider_call_id": provider_call.provider_call_id},
                )
                return True

            # The provider never placed the call -> this attempt failed; redial right away.
            will_retry = await self.failure_recorder.record(
                connection,
                job,
                call_id,
                key,
                job["attempts"],
                "dial not found at provider",
                retry_delay_seconds=0,
            )
            if will_retry:
                await self.save_reconciled_event(connection, job, call_id, "redial_scheduled", None)
            REPAIRS.labels(
                job="reconcile_dials", action="redial_scheduled" if will_retry else "gave_up"
            ).inc()
            logger.warning(
                "reconciled dial: provider never placed the call",
                extra={"call_job_id": str(job["id"]), "will_retry": will_retry},
            )
            return True

    async def save_reconciled_event(
        self, connection, job: dict, call_id: str | None, outcome: str, provider_call_id: str | None
    ) -> None:
        event = self.events.new_event(
            EventType.CALL_JOB_RECONCILED,
            job["tenant_id"],
            call_id,
            call_id or str(job["id"]),
            {"call_job_id": str(job["id"]), "outcome": outcome, "provider_call_id": provider_call_id},
        )
        await save_event_to_outbox(connection, event)

    # ------------------------------------------------------------------
    # 2. Jobs stuck in 'claimed'
    # ------------------------------------------------------------------
    async def recover_stuck_jobs(self) -> int:
        with tracer.start_as_current_span("dispatcher.recover_stuck_jobs"):
            async with self.database.transaction() as connection:
                reset_jobs = await self.repository.reset_stuck_claimed_jobs(
                    connection, self.settings.stuck_job_minutes, ROWS_PER_RUN
                )
                for job in reset_jobs:
                    # call_job.failed with will_retry=true -> the task queue enqueues the job again.
                    event = self.events.new_event(
                        EventType.CALL_JOB_FAILED,
                        job["tenant_id"],
                        None,
                        str(job["id"]),
                        {
                            "call_job_id": str(job["id"]),
                            "error": "stuck in claimed (dispatcher stopped before dialing)",
                            "attempt": job["attempts"],
                            "will_retry": True,
                            "next_attempt_at": job["scheduled_at"].astimezone(timezone.utc).isoformat(),
                        },
                    )
                    await save_event_to_outbox(connection, event)
                    REPAIRS.labels(job="recover_stuck_jobs", action="reset").inc()
                    logger.warning("reset stuck call job", extra={"call_job_id": str(job["id"])})
            return len(reset_jobs)

    # ------------------------------------------------------------------
    # 3. Calls that never got their webhooks
    # ------------------------------------------------------------------
    async def reconcile_calls(self) -> int:
        """
        Silent queued / ringing / in_progress / forwarding calls -> failed + call.failed.
        Ended calls without reports -> one marker + call.report.missing; lifecycle finalizes.
        A call whose call.started / call.ended the lifecycle has not read yet is not
        "silent": the query checks the API's inbox markers too (see the repository).

        (A provider status check per call could be added here; today the
        timeout alone decides, which is what the old recovery loop did too.)
        """
        with tracer.start_as_current_span("dispatcher.reconcile_calls"):
            async with self.database.transaction() as connection:
                timed_out_calls = await self.repository.fail_calls_missing_webhooks(
                    connection,
                    waiting_minutes=self.settings.missed_webhook_minutes,
                    in_progress_minutes=max(
                        IN_PROGRESS_TIMEOUT_MINUTES, self.settings.missed_webhook_minutes
                    ),
                    reason=MISSED_WEBHOOK_REASON,
                    limit=ROWS_PER_RUN,
                )
                for call in timed_out_calls:
                    call_id = str(call["id"])
                    event = self.events.new_event(
                        EventType.CALL_FAILED,
                        call["tenant_id"],
                        call_id,
                        call_id,  # one correlation id per call
                        {
                            "reason": MISSED_WEBHOOK_REASON,
                            "call_job_id": str(call["call_job_id"]) if call["call_job_id"] else None,
                            "provider_call_id": call["provider_call_id"],
                        },
                    )
                    await save_event_to_outbox(connection, event)
                    REPAIRS.labels(job="reconcile_calls", action="timed_out").inc()
                    logger.warning(
                        "call timed out waiting for webhooks",
                        extra={"call_id": call_id, "tenant_id": str(call["tenant_id"])},
                    )
                missing_reports = await self.repository.mark_reports_missing(
                    connection, self.settings.report_grace_minutes, ROWS_PER_RUN
                )
                for call in missing_reports:
                    call_id = str(call["id"])
                    event = self.events.new_event(
                        EventType.CALL_REPORT_MISSING,
                        call["tenant_id"],
                        call_id,
                        call_id,
                        {
                            "reason": REPORT_TIMEOUT_REASON,
                            "ended_at": iso_or_none(call["ended_at"]),
                            "started_at": iso_or_none(call["started_at"]),
                            "ended_reason": call["ended_reason"],
                            "call_job_id": str(call["call_job_id"]) if call["call_job_id"] else None,
                        },
                    )
                    await save_event_to_outbox(connection, event)
                    REPAIRS.labels(job="reconcile_calls", action="report_missing").inc()
            return len(timed_out_calls) + len(missing_reports)
