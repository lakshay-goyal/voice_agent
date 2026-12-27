"""
Repair jobs - fix things that got stuck because something crashed or a
webhook never arrived. The scheduler ("Cloud Scheduler") triggers each one
every minute over HTTP (see routes.py). Each returns how many rows it repaired.

1. reconcile_dials     jobs stuck in 'dialing' (we don't know if the provider
                       placed the call) -> ask the provider by idempotency key:
                         found     -> link the call, job 'dialed'
                         not found -> redial (counts as a failed attempt)
2. recover_stuck_jobs  jobs stuck in 'claimed' (dispatcher died before dialing)
                       -> counted reset to pending, then fail permanently at the cap
3. reconcile_calls     poll silent calls without locks; active -> new timeout, ended -> call.ended
                       unknown/unavailable -> timeout failure of call + job, call.failed
                       ended without a report -> marker + call.report.missing for lifecycle

Architecture note (RELIABILITY): "reconciliation of uncertain dial outcomes".
"""

import time
from datetime import datetime, timezone
from itertools import zip_longest

from shared.config import Settings
from shared.database.connection import Database
from shared.events.event_types import EventType
from shared.events.outbox import save_event_to_outbox
from shared.telemetry import get_logger, get_tracer
from services.call_dispatcher import call_job_repository, call_repository
from services.call_dispatcher.voice_providers.status_poll import (
    POLL_ACTIVE,
    POLL_ENDED,
    POLL_DEFERRED,
    PROVIDER_STATUS_POLLS,
    PollResult,
    poll_call_status,
)
from services.call_dispatcher.job_events import DialFailureRecorder, DispatchEvents, iso_or_none
from services.call_dispatcher.metrics import CALL_JOBS_FAILED, REPAIRS
from services.call_dispatcher.repository import DispatchRepository
from services.call_dispatcher.voice_providers.base import VoiceProvider

logger = get_logger(__name__)
tracer = get_tracer(__name__)

DIALING_UNCERTAIN_AFTER_SECONDS = 60  # a dial request times out after 10s, so 60s is safely "stuck"
IN_PROGRESS_TIMEOUT_MINUTES = 60  # a real conversation may be long; only give up after an hour
MISSED_WEBHOOK_REASON = "missed_webhook_timeout"
REPORT_TIMEOUT_REASON = "report_timeout"
STUCK_JOB_RESET_ERROR = "stuck in claimed (dispatcher stopped before dialing)"
ACTION_RESET_STUCK_JOB, ACTION_GIVE_UP_STUCK_JOB = "reset", "give_up"
ROWS_PER_RUN = 100
PROVIDER_POLLS_PER_RUN = 25
PROVIDER_POLL_BUDGET_SECONDS = 20.0
PROVIDER_ENDED_ACTION = "provider_ended"
ACTION_FAIL, ACTION_TOUCH, ACTION_SKIP, ACTION_EMIT_ENDED, ACTION_MARK_REPORT_MISSING = (
    "fail",
    "touch",
    "skip",
    "emit_ended",
    "mark_report_missing",
)


def decide_stuck_job_action(recovery_resets: int, max_resets: int) -> str:
    """Allow at most max_resets lifetime resets, then fail on the next detection."""
    return ACTION_GIVE_UP_STUCK_JOB if recovery_resets >= max_resets else ACTION_RESET_STUCK_JOB


def stuck_job_give_up_error(recovery_resets: int) -> str:
    """Describe the lifetime recovery count when abandoning a job."""
    return f"gave up: stuck in claimed after {recovery_resets} recovery resets"


def decide_silent_call_action(poll_kind: str | None) -> str:
    """A known live or ended call overrides the existing silent-call timeout."""
    return {POLL_ACTIVE: ACTION_TOUCH, POLL_ENDED: ACTION_EMIT_ENDED, POLL_DEFERRED: ACTION_SKIP}.get(
        poll_kind, ACTION_FAIL
    )


def decide_missing_report_action(poll_kind: str | None) -> str:
    """Only a live or deferred provider answer delays report reconciliation."""
    return {POLL_ACTIVE: ACTION_TOUCH, POLL_DEFERRED: ACTION_SKIP}.get(poll_kind, ACTION_MARK_REPORT_MISSING)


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
        """Reset or give up on abandoned claims atomically, counting only committed repairs."""
        with tracer.start_as_current_span("dispatcher.recover_stuck_jobs"):
            reset_count = gave_up_count = 0
            async with self.database.transaction() as connection:
                jobs = await self.repository.lock_stuck_claimed_jobs(
                    connection, self.settings.stuck_job_minutes, ROWS_PER_RUN
                )
                for job in jobs:
                    action = decide_stuck_job_action(
                        job["recovery_resets"], self.settings.max_stuck_job_resets
                    )
                    if action == ACTION_GIVE_UP_STUCK_JOB:
                        await self._give_up_stuck_job(connection, job)
                        gave_up_count += 1
                        continue
                    reset = await self.repository.reset_claimed_job(connection, job["tenant_id"], job["id"])
                    if reset is None:
                        continue
                    event = self.events.new_event(
                        EventType.CALL_JOB_FAILED,
                        reset["tenant_id"],
                        None,
                        str(reset["id"]),
                        {
                            "call_job_id": str(reset["id"]),
                            "error": STUCK_JOB_RESET_ERROR,
                            "attempt": reset["attempts"],
                            "will_retry": True,
                            "next_attempt_at": reset["scheduled_at"].astimezone(timezone.utc).isoformat(),
                            "resets": reset["recovery_resets"],
                        },
                    )
                    await save_event_to_outbox(connection, event)
                    reset_count += 1
            # A failed write or commit rolls back the whole run, including all counts.
            REPAIRS.labels(job="recover_stuck_jobs", action="reset").inc(reset_count)
            REPAIRS.labels(job="recover_stuck_jobs", action="gave_up").inc(gave_up_count)
            CALL_JOBS_FAILED.labels(will_retry="false").inc(gave_up_count)
            return reset_count + gave_up_count

    async def _give_up_stuck_job(self, connection, job: dict) -> None:
        """Reuse job give-up SQL and emit call failure only when an undialed call changes."""
        tenant_id = job["tenant_id"]
        call_id = str(job["call_id"]) if job["call_id"] else None
        correlation_id = call_id or str(job["id"])
        error = stuck_job_give_up_error(job["recovery_resets"])
        await self.repository.mark_job_failed(connection, tenant_id, job["id"], None, None, error)
        event = self.events.new_event(
            EventType.CALL_JOB_FAILED,
            tenant_id,
            call_id,
            correlation_id,
            {
                "call_job_id": str(job["id"]),
                "error": error,
                "attempt": job["attempts"],
                "will_retry": False,
                "next_attempt_at": None,
                "resets": job["recovery_resets"],
            },
        )
        await save_event_to_outbox(connection, event)
        if call_id is not None and await self.repository.fail_undialed_call(
            connection, tenant_id, job["call_id"]
        ):
            event = self.events.new_event(
                EventType.CALL_FAILED,
                tenant_id,
                call_id,
                correlation_id,
                {"reason": error, "call_job_id": str(job["id"]), "provider_call_id": None},
            )
            await save_event_to_outbox(connection, event)

    # ------------------------------------------------------------------
    # 3. Calls that never got their webhooks
    # ------------------------------------------------------------------
    async def reconcile_calls(self) -> int:
        """Read, poll outside transactions, then re-check and repair each candidate atomically."""
        if not self.settings.provider_status_poll_enabled:
            return await self._reconcile_calls_by_timeout()
        with tracer.start_as_current_span("dispatcher.reconcile_calls"):
            silent = await call_repository.find_calls_missing_webhooks(
                self.database,
                self.settings.missed_webhook_minutes,
                max(IN_PROGRESS_TIMEOUT_MINUTES, self.settings.missed_webhook_minutes),
                ROWS_PER_RUN,
            )
            reports = await call_repository.find_reports_missing(
                self.database,
                self.settings.report_grace_minutes,
                ROWS_PER_RUN,
            )
            candidates = [
                (call, decide)
                for pair in zip_longest(silent, reports)
                for call, decide in zip(pair, (decide_silent_call_action, decide_missing_report_action))
                if call is not None
            ]
            started = time.monotonic()
            polls = 0
            decisions = []
            for call, decide in candidates:
                poll = None
                polled_at = datetime.now(timezone.utc)
                if call["provider_call_id"]:
                    if (
                        polls >= PROVIDER_POLLS_PER_RUN
                        or time.monotonic() - started >= PROVIDER_POLL_BUDGET_SECONDS
                    ):
                        poll = PollResult(POLL_DEFERRED, None)
                        PROVIDER_STATUS_POLLS.labels(
                            provider=self.voice_provider.name, result=POLL_DEFERRED
                        ).inc()
                    else:
                        poll = await poll_call_status(self.voice_provider, call["provider_call_id"])
                        polls += 1
                        polled_at = datetime.now(timezone.utc)
                decisions.append((call, decide(poll.kind if poll else None), poll, polled_at))
            repaired = 0
            for call, action, poll, polled_at in decisions:
                if action == ACTION_SKIP:
                    continue
                async with self.database.transaction() as connection:
                    repaired += await self._act_on_candidate(connection, call, action, poll, polled_at)
            return repaired

    async def _act_on_candidate(self, connection, call, action, poll, polled_at) -> int:
        """Re-check the selected call while keeping each action and its event together."""
        tenant_id, call_id = call["tenant_id"], call["id"]
        if action == ACTION_TOUCH:
            await call_repository.touch_active_call(tenant_id, connection, call_id, call["status"])
            return 0
        if action == ACTION_EMIT_ENDED:
            status = poll.status
            ended_at = (status.ended_at or polled_at).astimezone(timezone.utc).isoformat()
            payload = {
                "provider_call_id": call["provider_call_id"],
                "ended_reason": status.ended_reason,
                "ended_at": ended_at,
            }
            raw = {"source": "provider_status_poll", "status": "ended", **payload}
            if not await call_repository.insert_provider_ended_marker(tenant_id, connection, call_id, raw):
                return 0
            event = self.events.new_event(
                EventType.CALL_ENDED, tenant_id, str(call_id), str(call_id), payload
            )
            await save_event_to_outbox(connection, event)
            REPAIRS.labels(job="reconcile_calls", action=PROVIDER_ENDED_ACTION).inc()
            return 1
        if action == ACTION_FAIL:
            rows = await call_repository.fail_calls_missing_webhooks(
                connection,
                self.settings.missed_webhook_minutes,
                max(IN_PROGRESS_TIMEOUT_MINUTES, self.settings.missed_webhook_minutes),
                MISSED_WEBHOOK_REASON,
                1,
                tenant_id=tenant_id,
                call_id=call_id,
            )
            for row in rows:
                await self._settle_timed_out_call(connection, row)
        else:
            rows = await call_repository.mark_reports_missing(
                connection,
                self.settings.report_grace_minutes,
                1,
                tenant_id=tenant_id,
                call_id=call_id,
            )
            for row in rows:
                await self._save_report_missing_event(connection, row)
        return len(rows)

    async def _settle_timed_out_call(self, connection, call) -> None:
        """
        Finish the job of a call that just timed out and save call.failed.
        Used by bulk and per-candidate reconciliation, inside the transaction that failed the call.
        No other webhook will come, so nothing else would ever finish the job.
        """
        call_id = str(call["id"])
        if call["call_job_id"] is not None:
            await call_job_repository.fail_dialed_job(
                call["tenant_id"], connection, call["call_job_id"], call["id"], MISSED_WEBHOOK_REASON
            )
        event = self.events.new_event(
            EventType.CALL_FAILED,
            call["tenant_id"],
            call_id,
            call_id,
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

    async def _save_report_missing_event(self, connection, call) -> None:
        """Save a lifecycle request using the stored hang-up facts."""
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

    async def _reconcile_calls_by_timeout(self) -> int:
        """Retain T05 bulk reconciliation in one transaction when polling is disabled."""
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
                    await self._settle_timed_out_call(connection, call)
                missing_reports = await self.repository.mark_reports_missing(
                    connection, self.settings.report_grace_minutes, ROWS_PER_RUN
                )
                for call in missing_reports:
                    await self._save_report_missing_event(connection, call)
            return len(timed_out_calls) + len(missing_reports)
