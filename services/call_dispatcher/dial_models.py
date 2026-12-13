"""Describe the prepared dial and the outcomes shared by dispatch steps."""

from dataclasses import dataclass

# Outcomes returned to the HTTP route
OUTCOME_NOT_CLAIMABLE = "not_claimable"
OUTCOME_BLOCKED = "blocked"
OUTCOME_DEFERRED = "deferred"
OUTCOME_DIALED = "dialed"
OUTCOME_RETRY_SCHEDULED = "retry_scheduled"
OUTCOME_FAILED = "failed"
OUTCOME_UNCERTAIN = "uncertain"


@dataclass
class DialOutcome:
    """What happened to the job (the route turns this into the HTTP answer)."""

    outcome: str
    call_id: str | None = None
    detail: str | None = None


@dataclass
class DialPlan:
    """Everything step 4 needs, prepared (and committed) in step 3."""

    job: dict
    customer: dict
    call_id: str
    attempt: int
    dial_idempotency_key: str
    agent_config: dict | None
    provider_phone_number_id: str | None
    correlation_id: str


class NoAgentConfigError(RuntimeError):
    """The tenant has no agent config at all - dialing cannot work until one is created."""
