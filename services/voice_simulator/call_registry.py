"""
CallRegistry - the simulator's in-memory list of calls it has started.

Why it exists: the dispatcher may retry a dial when it did not get our answer
(timeout, crash). Real providers de-duplicate with an idempotency key, so we do
the same: the same `metadata.dial_idempotency_key` returns the SAME call and no
second phone call is made. The dispatcher's reconciliation job can also ask
"did you place a call for this key?" (GET /calls?dial_idempotency_key=...).

Memory only: restarting the simulator forgets all calls (fine for a fake).
"""

from services.voice_simulator.call_session import CallSession


class CallRegistry:
    """Keep simulator calls in memory and find prior calls by their dial key."""

    def __init__(self) -> None:
        self._calls_by_id: dict[str, CallSession] = {}
        self._calls_by_dial_key: dict[str, CallSession] = {}

    def find_by_dial_key(self, dial_idempotency_key: str | None) -> CallSession | None:
        if not dial_idempotency_key:
            return None
        return self._calls_by_dial_key.get(dial_idempotency_key)

    def register(self, call_session: CallSession) -> None:
        """
        Remember a new call. Callers check find_by_dial_key() first; there is no
        `await` between that check and this call, so two requests cannot both register.
        """
        self._calls_by_id[call_session.provider_call_id] = call_session
        dial_key = call_session.dial_idempotency_key
        if dial_key:
            self._calls_by_dial_key[dial_key] = call_session

    def get(self, provider_call_id: str) -> CallSession | None:
        return self._calls_by_id.get(provider_call_id)

    def list_by_dial_key(self, dial_idempotency_key: str) -> list[CallSession]:
        call_session = self.find_by_dial_key(dial_idempotency_key)
        if call_session is None:
            return []
        return [call_session]


def describe_call(call_session: CallSession) -> dict:
    """The small public view of a call used by GET /calls (docs/CONTRACTS.md)."""
    return {
        "id": call_session.provider_call_id,
        "status": call_session.status,
        "metadata": dict(call_session.metadata),
    }


def describe_call_status(call_session: CallSession) -> dict:
    """Expose the simulator's available status facts without inventing end times."""
    return {
        **describe_call(call_session),
        "endedReason": None,
        "startedAt": call_session.started_at.isoformat()
        if call_session.status in {"in-progress", "forwarding", "ended"}
        else None,
        "endedAt": None,
    }
