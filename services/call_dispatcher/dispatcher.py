"""
CallDispatcher - dials ONE call job when the task queue says it is due.

There is no polling loop any more. The task queue ("Cloud Tasks") calls
POST /tasks/dial-call-job at the job's scheduled time, and we do:

    1. ATOMIC CLAIM      pending -> claimed            (nothing to claim -> 409)
    2. ELIGIBILITY       consent, calling hours, quota, concurrency
                         blocked  -> job 'blocked'  + call_job.blocked
                         deferred -> job 'pending'  + call_job.deferred (task queue re-enqueues it)
    3. BEFORE DIALING    commit calls row + job 'dialing' + dial_idempotency_key
    4. DIAL              provider gets metadata {call_id, dial_idempotency_key}
    5. AFTER DIALING     commit provider_call_id + job 'dialed' + call_job.dialed

If we crash between 3 and 5, the job stays 'dialing'. The `reconcile-dials`
repair job then asks the provider about the idempotency key and either links
the existing call or schedules a redial - so a customer is never dialed twice
for the same attempt (README §7 "duplicate-dial risk").
"""

import time
from dataclasses import replace
from datetime import datetime, timezone

from shared.company_context import load_company_context_or_none
from shared.config import Settings
from shared.database.connection import Database
from shared.events.event_types import EventType
from shared.events.outbox import save_event_to_outbox
from shared.telemetry import get_logger, get_tracer
from shared.voice.permitted_tools import keep_permitted_tools
from services.call_dispatcher.dial_models import (
    DialOutcome,
    DialPlan,
    NoAgentConfigError,
    OUTCOME_NOT_CLAIMABLE,
    OUTCOME_BLOCKED as OUTCOME_BLOCKED,
    OUTCOME_DEFERRED as OUTCOME_DEFERRED,
    OUTCOME_DIALED,
    OUTCOME_RETRY_SCHEDULED,
    OUTCOME_FAILED,
    OUTCOME_UNCERTAIN,
)
from services.call_dispatcher.eligibility_refusals import EligibilityRefusalRecorder
from services.call_dispatcher.outbound_request import build_outbound_request
from services.call_dispatcher.eligibility import (
    ALLOWED,
    DialFacts,
    EligibilityDecision,
    check_eligibility,
    tenant_day_bounds,
)
from services.call_dispatcher.job_events import DialFailureRecorder, DispatchEvents
from services.call_dispatcher.metrics import (
    CALL_JOBS_CLAIMED,
    CALL_JOBS_DIALED,
    CLAIM_CONFLICTS,
    DIAL_LATENCY_SECONDS,
    ELIGIBILITY_DECISIONS,
    UNCERTAIN_DIALS,
)
from services.call_dispatcher.repository import DispatchRepository
from services.call_dispatcher.voice_providers.base import OutboundCallRequest, VoiceProvider

logger = get_logger(__name__)
tracer = get_tracer(__name__)

CLAIM_SLACK_SECONDS = 5  # accept a task up to 5s "early" (clocks on two machines differ a little)


class CallDispatcher:
    """Coordinate claim, eligibility, dialing, and settlement without holding locks during I/O."""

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
        self.refusal_recorder = EligibilityRefusalRecorder(repository, events)

    # ------------------------------------------------------------------
    # Entry point (POST /tasks/dial-call-job)
    # ------------------------------------------------------------------
    async def dial_call_job(
        self, call_job_id: str, tenant_id: str, correlation_id: str | None
    ) -> DialOutcome:
        with tracer.start_as_current_span(
            "dispatcher.dial_call_job", attributes={"call_job.id": call_job_id, "tenant.id": tenant_id}
        ) as span:
            # Step 1: atomic claim
            job = await self.repository.claim_job(call_job_id, tenant_id, CLAIM_SLACK_SECONDS)
            if job is None:
                CLAIM_CONFLICTS.inc()
                logger.info(
                    "call job not claimable", extra={"call_job_id": call_job_id, "tenant_id": tenant_id}
                )
                return DialOutcome(OUTCOME_NOT_CLAIMABLE, detail="job is not pending or not due yet")
            CALL_JOBS_CLAIMED.inc()

            # Step 2 + 3: eligibility, then "about to dial" (one transaction)
            plan_or_outcome = await self.check_and_prepare(job, correlation_id or call_job_id)
            if isinstance(plan_or_outcome, DialOutcome):
                span.set_attribute("dial.outcome", plan_or_outcome.outcome)
                return plan_or_outcome

            # Step 4 + 5: dial and save the result
            outcome = await self.place_call(plan_or_outcome)
            span.set_attribute("dial.outcome", outcome.outcome)
            return outcome

    # ------------------------------------------------------------------
    # Steps 2 + 3
    # ------------------------------------------------------------------
    async def check_and_prepare(self, job: dict, correlation_id: str) -> DialPlan | DialOutcome:
        """Run the eligibility rules and, if allowed, commit the 'dialing' state. One transaction."""
        tenant_id = job["tenant_id"]
        agent_config = await self.repository.find_agent_config(tenant_id, job["agent_config_id"])
        now = datetime.now(timezone.utc)

        async with self.database.transaction() as connection:
            tenant = await self.repository.lock_tenant(connection, tenant_id)
            customer = await self.repository.find_customer(connection, tenant_id, job["customer_id"])
            if tenant is None or customer is None:
                # Data problem (customer deleted / wrong tenant): retrying will not help.
                await self.failure_recorder.record(
                    connection,
                    job,
                    None,
                    None,
                    self.settings.max_call_attempts,
                    "customer not found for tenant",
                )
                return DialOutcome(OUTCOME_FAILED, detail="customer not found for tenant")

            day_start, day_end = tenant_day_bounds(now, tenant["timezone"])
            facts = DialFacts(
                tenant_status=tenant["status"],
                tenant_timezone=tenant["timezone"],
                calling_hours_start=tenant["calling_hours_start"],
                calling_hours_end=tenant["calling_hours_end"],
                daily_call_quota=tenant["daily_call_quota"],
                max_concurrent_calls=tenant["max_concurrent_calls"],
                customer_do_not_call=customer["do_not_call"],
                customer_consent_status=customer["consent_status"],
                customer_timezone=customer["timezone"],
                dials_today=await self.repository.count_dials_between(
                    connection, tenant_id, day_start, day_end
                ),
                live_outbound_calls=await self.repository.count_live_outbound_calls(connection, tenant_id),
            )
            decision = check_eligibility(facts, now)
            ELIGIBILITY_DECISIONS.labels(outcome=decision.outcome, reason=decision.reason or "none").inc()

            if decision.outcome != ALLOWED:
                return await self.apply_refusal(
                    connection, job, customer, tenant, decision, correlation_id, now
                )

            # Allowed -> step 3: remember "we are about to dial" BEFORE calling the provider
            attempt = job["attempts"] + 1
            dial_idempotency_key = f"{job['id']}:{attempt}"
            phone_number = await self.repository.find_outbound_phone_number(connection, tenant_id)
            call_id = await self.repository.start_dialing(
                connection,
                job,
                attempt,
                dial_idempotency_key,
                customer_phone=customer["phone_number"],
                tenant_phone_number=phone_number["phone_number"] if phone_number else None,
                agent_config_id=agent_config["id"] if agent_config else None,
            )

        return DialPlan(
            job=job,
            customer=customer,
            call_id=call_id,
            attempt=attempt,
            dial_idempotency_key=dial_idempotency_key,
            agent_config=agent_config,
            provider_phone_number_id=phone_number["provider_phone_number_id"] if phone_number else None,
            correlation_id=call_id,  # from here on the story is about one call
        )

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
        """Record the refusal using the caller's open transaction."""
        return await self.refusal_recorder.apply_refusal(
            connection, job, customer, tenant, decision, correlation_id, now
        )

    async def raise_quota_alert_once(
        self, connection, tenant: dict, now: datetime, correlation_id: str
    ) -> None:
        """Record the tenant's first daily quota alert, if any."""
        await self.refusal_recorder.raise_quota_alert_once(connection, tenant, now, correlation_id)

    # ------------------------------------------------------------------
    # Steps 4 + 5
    # ------------------------------------------------------------------
    async def place_call(self, plan: DialPlan) -> DialOutcome:
        try:
            provider_call_id = await self.dial(plan)
        except NoAgentConfigError as error:
            return await self.record_failure(plan, str(error))
        except Exception as error:  # noqa: BLE001 - any provider problem is handled below
            return await self.handle_dial_error(plan, error)
        return await self.record_success(plan, provider_call_id)

    async def prepare_request(self, plan: DialPlan) -> OutboundCallRequest:
        """
        Read what the assistant needs: permitted tools, policies and caller memory.

        Here and not in check_and_prepare: that transaction locks the tenant row, and these reads
        must not make its other dials wait. Without the permissions there is no dial (it is
        retried, like any failed dial); without the company context the call still goes on.
        """
        tenant_id = plan.job["tenant_id"]
        if plan.agent_config is not None:
            permitted_config = await keep_permitted_tools(self.database, tenant_id, dict(plan.agent_config))
            plan = replace(plan, agent_config=permitted_config)
        company_context = await load_company_context_or_none(
            self.database, tenant_id, plan.job["customer_id"], self.settings.company_context_max_chars
        )
        return build_outbound_request(self.settings, plan, company_context)

    async def dial(self, plan: DialPlan) -> str:
        request = await self.prepare_request(plan)

        started_at = time.perf_counter()
        with tracer.start_as_current_span(
            "voice_provider.start_outbound_call",
            attributes={"call.id": plan.call_id, "dial.idempotency_key": plan.dial_idempotency_key},
        ):
            provider_call_id = await self.voice_provider.start_outbound_call(request)
        DIAL_LATENCY_SECONDS.labels(provider=self.voice_provider.name).observe(
            time.perf_counter() - started_at
        )
        return provider_call_id

    async def handle_dial_error(self, plan: DialPlan, error: Exception) -> DialOutcome:
        """
        The provider call raised. But did the dial REALLY fail? A timeout can
        happen after the provider already placed the call. So we ask first.
        """
        error_message = f"{type(error).__name__}: {error}"[:1000]
        try:
            existing_call = await self.voice_provider.find_call_by_idempotency_key(plan.dial_idempotency_key)
        except Exception:  # noqa: BLE001
            # We cannot tell. Leave the job in 'dialing'; reconcile-dials settles it later.
            UNCERTAIN_DIALS.inc()
            logger.warning(
                "dial outcome uncertain, leaving it to reconcile-dials",
                extra={"call_job_id": str(plan.job["id"]), "call_id": plan.call_id, "error": error_message},
            )
            return DialOutcome(OUTCOME_UNCERTAIN, plan.call_id, error_message)

        if existing_call is not None:
            logger.warning(
                "dial answer was lost but the provider has the call",
                extra={
                    "call_job_id": str(plan.job["id"]),
                    "provider_call_id": existing_call.provider_call_id,
                },
            )
            return await self.record_success(plan, existing_call.provider_call_id)

        return await self.record_failure(plan, error_message)

    async def record_success(self, plan: DialPlan, provider_call_id: str) -> DialOutcome:
        job = plan.job
        async with self.database.transaction() as connection:
            was_updated = await self.repository.mark_dialed(
                connection,
                job["tenant_id"],
                job["id"],
                plan.call_id,
                plan.dial_idempotency_key,
                provider_call_id,
            )
            if was_updated:
                event = self.events.new_event(
                    EventType.CALL_JOB_DIALED,
                    job["tenant_id"],
                    plan.call_id,
                    plan.correlation_id,
                    {
                        "call_job_id": str(job["id"]),
                        "provider_call_id": provider_call_id,
                        "attempt": plan.attempt,
                    },
                )
                await save_event_to_outbox(connection, event)

        if was_updated:
            CALL_JOBS_DIALED.labels(provider=self.voice_provider.name).inc()
        logger.info(
            "call dialed",
            extra={
                "call_job_id": str(job["id"]),
                "call_id": plan.call_id,
                "provider_call_id": provider_call_id,
                "tenant_id": str(job["tenant_id"]),
                "already_settled": not was_updated,
            },
        )
        return DialOutcome(OUTCOME_DIALED, plan.call_id)

    async def record_failure(self, plan: DialPlan, error_message: str) -> DialOutcome:
        async with self.database.transaction() as connection:
            will_retry = await self.failure_recorder.record(
                connection, plan.job, plan.call_id, plan.dial_idempotency_key, plan.attempt, error_message
            )
        logger.warning(
            "dial failed",
            extra={
                "call_job_id": str(plan.job["id"]),
                "call_id": plan.call_id,
                "attempt": plan.attempt,
                "will_retry": will_retry,
                "error": error_message,
            },
        )
        if will_retry:
            return DialOutcome(OUTCOME_RETRY_SCHEDULED, plan.call_id, error_message)
        return DialOutcome(OUTCOME_FAILED, plan.call_id, error_message)
