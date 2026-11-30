"""HTTP endpoints of the simulator. They mimic the parts of the Vapi API we use (docs/CONTRACTS.md)."""

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from services.voice_simulator.call_registry import CallRegistry, describe_call, describe_call_status
from services.voice_simulator.call_runner import start_call_in_background
from services.voice_simulator.call_session import (
    INBOUND_CALL_TYPE,
    OUTBOUND_CALL_TYPE,
    CallSession,
    new_provider_call_id,
)
from services.voice_simulator.metrics import duplicate_dials_total
from services.voice_simulator.phone_lines import (
    DEFAULT_INBOUND_LINE,
    number_for_phone_number_id,
    phone_number_id_for,
)
from services.voice_simulator.recordings import RECORDING_WAV_BYTES, WAV_CONTENT_TYPE
from services.voice_simulator.scenarios.no_answer import NoAnswerScenario
from shared.telemetry import get_logger

logger = get_logger(__name__)

router = APIRouter()


class OutboundCallRequest(BaseModel):
    """Body of POST /calls (see docs/CONTRACTS.md, "Voice simulator API")."""

    call_id: str | None = None
    customer_phone: str
    customer_name: str | None = None
    assistant: dict = Field(default_factory=dict)
    metadata: dict = Field(default_factory=dict)
    phone_number_id: str | None = None  # the tenant line used as caller id
    scenario: str | None = None


class InboundCallRequest(BaseModel):
    """Validate the caller, destination, and scenario for a simulated inbound call."""

    customer_phone: str
    to_phone_number: str = DEFAULT_INBOUND_LINE  # which tenant line the customer dials
    scenario: str | None = None
    order_id: str | None = None  # only for the order_status scenario


def _registry(request: Request) -> CallRegistry:
    return request.app.state.call_registry


@router.get("/health/live")
async def health_live() -> dict:
    return {"status": "ok"}


@router.post("/calls")
async def create_outbound_call(body: OutboundCallRequest, request: Request) -> dict:
    """
    Start a fake outbound call. Returns immediately; webhooks follow in the background.
    The same metadata.dial_idempotency_key twice returns the SAME call (no second dial).
    """
    registry = _registry(request)
    dial_key = body.metadata.get("dial_idempotency_key")
    existing_call = registry.find_by_dial_key(str(dial_key) if dial_key else None)
    if existing_call is not None:
        duplicate_dials_total.inc()
        logger.info("Duplicate dial ignored", extra={"provider_call_id": existing_call.provider_call_id})
        return {"id": existing_call.provider_call_id, "status": existing_call.status}

    metadata = dict(body.metadata)
    if body.call_id and "call_id" not in metadata:
        metadata["call_id"] = body.call_id  # so the api can match the call to its row

    call_session = CallSession(
        provider_call_id=new_provider_call_id(),
        call_type=OUTBOUND_CALL_TYPE,
        customer_phone=body.customer_phone,
        customer_name=body.customer_name,
        metadata=metadata,
        assistant=body.assistant,
        phone_number_id=body.phone_number_id,
        tenant_phone_number=number_for_phone_number_id(body.phone_number_id),
    )
    registry.register(call_session)
    start_call_in_background(call_session, request.app.state.webhook_client, body.scenario)
    return {"id": call_session.provider_call_id, "status": "queued"}


@router.get("/calls")
async def list_calls(request: Request, dial_idempotency_key: str = Query(min_length=1)) -> dict:
    """Dial reconciliation: "did you place a call for this key?" (empty list = no)."""
    calls = _registry(request).list_by_dial_key(dial_idempotency_key)
    return {"calls": [describe_call(call_session) for call_session in calls]}


@router.get("/calls/{provider_call_id}")
async def get_call_status(provider_call_id: str, request: Request) -> dict:
    """Return the registered call's current provider-shaped status."""
    call_session = _registry(request).get(provider_call_id)
    if call_session is None:
        raise HTTPException(status_code=404, detail="Call not found")
    return describe_call_status(call_session)


@router.post("/simulate/inbound")
async def simulate_inbound_call(body: InboundCallRequest, request: Request) -> dict:
    """Pretend a customer phoned a tenant line. The assistant is fetched with an assistant-request webhook."""
    call_session = CallSession(
        provider_call_id=new_provider_call_id(),
        call_type=INBOUND_CALL_TYPE,
        customer_phone=body.customer_phone,
        # Inbound calls have no call metadata (the api has never seen this call);
        # the only thing we pass is the order_status scenario's order id.
        metadata={"order_id": body.order_id} if body.order_id else {},
        phone_number_id=phone_number_id_for(body.to_phone_number),
        tenant_phone_number=body.to_phone_number,
    )
    _registry(request).register(call_session)
    start_call_in_background(call_session, request.app.state.webhook_client, body.scenario, is_inbound=True)
    return {"id": call_session.provider_call_id, "status": "queued"}


@router.get("/recordings/{provider_call_id}.wav")
async def get_recording(provider_call_id: str, request: Request) -> Response:
    """
    The recording of a finished call (what Vapi's recordingUrl points at).
    Only calls this simulator placed have one; a no-answer call has none.
    """
    call_session = _registry(request).get(provider_call_id)
    if call_session is None or call_session.scenario_name == NoAnswerScenario.name:
        raise HTTPException(status_code=404, detail="Recording not found")
    return Response(content=RECORDING_WAV_BYTES, media_type=WAV_CONTENT_TYPE)
