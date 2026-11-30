"""Classify provider answers and count bounded reconciliation polls."""

from dataclasses import dataclass
from prometheus_client import Counter
from services.call_dispatcher.voice_providers.base import (
    ProviderCallStatus,
    VoiceProvider,
    VoiceProviderUnavailableError,
)

ACTIVE_PROVIDER_STATUSES = frozenset({"scheduled", "queued", "ringing", "in-progress", "forwarding"})
ENDED_PROVIDER_STATUS = "ended"
POLL_ACTIVE, POLL_ENDED, POLL_UNKNOWN, POLL_UNAVAILABLE, POLL_DEFERRED = (
    "active",
    "ended",
    "unknown",
    "unavailable",
    "deferred",
)
PROVIDER_STATUS_POLLS = Counter(
    "call_dispatcher_provider_status_polls_total",
    "reconcile_calls provider status polls by result",
    ["provider", "result"],
)


@dataclass(frozen=True)
class PollResult:
    """A normalized reconciliation decision with its provider facts."""

    kind: str
    status: ProviderCallStatus | None


def classify_provider_status(status: ProviderCallStatus | None) -> str:
    """Keep unknown provider states on the existing timeout path."""
    if status is None:
        return POLL_UNKNOWN
    if status.status in ACTIVE_PROVIDER_STATUSES:
        return POLL_ACTIVE
    return POLL_ENDED if status.status == ENDED_PROVIDER_STATUS else POLL_UNKNOWN


async def poll_call_status(provider: VoiceProvider, provider_call_id: str) -> PollResult:
    """Only provider availability errors are safe to turn into timeout decisions."""
    try:
        status = await provider.get_call_status(provider_call_id)
        result = PollResult(classify_provider_status(status), status)
    except VoiceProviderUnavailableError:
        result = PollResult(POLL_UNAVAILABLE, None)
    PROVIDER_STATUS_POLLS.labels(provider=provider.name, result=result.kind).inc()
    return result
